"""Render public JS pages: an optional crawl service first, else a local Chromium.

`DIGEST_CRAWLER_URL` names a crawl service that answers `POST /api/crawl` (Forage is one). With it set,
pages go through the service's engines (`ego_lite`, then its local chain, or Firecrawl when that connector is
on) and the managed company-site collection, site map and brand capture are available. Without it, pages are
rendered by a local Playwright Chromium whose every request passes the same IP-pinned fetcher, and the
service-only features report that they are off.
"""
import asyncio
import os

import httpx

HEADERS = {"X-LLM-Workflow": "digest", "X-LLM-Purpose": "official_company_research"}


def crawler_url():
    return os.getenv("DIGEST_CRAWLER_URL", "").strip().rstrip("/")


async def collect_company_site(company, context=None):
    """The crawl service owns page selection, paid credits and site reuse. Off without a service."""
    if os.getenv("DIGEST_SITE_MANAGER_ENABLED", "1").lower() in {"0", "false", "off"} or not crawler_url():
        return {"status": "disabled", "pages": []}
    from .sources import assert_public_url, homepage
    url = homepage(company.get("homepage"))
    if not url:
        return {"status": "homepage_missing", "pages": []}
    await assert_public_url(url)
    public = {k: company[k] for k in ("name", "industry", "employeeCount", "mainProducts") if k in company}
    context = context if isinstance(context, dict) else {}
    research = {k: context.get(k, company.get(k)) for k in ("milestones", "research_purpose")
                if context.get(k, company.get(k)) is not None}
    async with httpx.AsyncClient(timeout=httpx.Timeout(55, connect=3), trust_env=False) as client:
        response = await client.post(crawler_url() + "/api/crawl", json={"url": url, "company_site": True, "company": public,
                                                                     "research_context": research}, headers=HEADERS)
        response.raise_for_status()
        value = response.json().get("result", {})
    if not isinstance(value, dict) or not isinstance(value.get("pages"), list):
        raise ValueError("Invalid managed company-site result")
    return value


def paid_crawl_enabled():
    if not crawler_url():
        return False
    from connector.core import load_config
    return load_config()["connectors"]["firecrawl"]["enabled"]


async def capture_brand(url):
    if not crawler_url():
        raise ValueError("Browser brand capture needs DIGEST_CRAWLER_URL")
    from .sources import assert_public_url
    await assert_public_url(url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=5), trust_env=False) as client:
        response = await client.post(crawler_url() + "/api/crawl", json={"url": url, "brand_assets_only": True, "respect_robots": False})
        response.raise_for_status()
        value = response.json().get("result", {})
    if value.get("error"):
        raise ValueError("Browser brand capture failed")
    return value


async def discover_urls(url, *, force=False, search=None):
    if not crawler_url() or (not force and not paid_crawl_enabled()):
        return []
    from .sources import assert_public_url
    await assert_public_url(url)
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=5), trust_env=False) as client:
        body = {"url": url, "crawler": "firecrawl", "discovery_only": True, "respect_robots": False, **({"search": search} if search else {})}
        response = await client.post(crawler_url() + "/api/crawl", json=body, headers=HEADERS)
        response.raise_for_status()
        return response.json().get("result", {}).get("page_links", [])


def unusable(response):
    """A crawl answer that should go to the next engine rather than become a source."""
    if response.status_code != 200:
        return True
    value = response.json().get("result", {})
    return bool(value.get("error") or value.get("status_code", 200) in {403, 429, 503}
                or not (value.get("text") or value.get("markdown") or value.get("text_preview")))


async def render_page(url, *, crawler=None):
    """With a crawl service: ego-lite first (no credits), then Firecrawl when its connector is on, else the
    service's local chain; an explicit crawler is used alone. Without a service: the local Chromium."""
    if crawler is not None and crawler not in {"ego_lite", "auto", "auto_local", "firecrawl", "playwright_stealth"}:
        raise ValueError("Unsupported crawler")
    from .sources import assert_public_url
    await assert_public_url(url)
    if not crawler_url():
        return await render_local(url)
    attempts = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(75, connect=5), trust_env=False) as client:
        payload = {"url": url, "respect_robots": False, "include_page_links": True, "llm_confidence": False}
        response = await client.post(crawler_url() + "/api/crawl", json={**payload, "crawler": crawler or "ego_lite"}, headers=HEADERS)
        if crawler is None and unusable(response):
            # A service without ego_lite answers 400; a blocked or empty page also falls through.
            attempts.append({"crawler": "ego_lite", "http_status": response.status_code,
                             "status_code": (response.json().get("result") or {}).get("status_code") if response.status_code == 200 else None})
            crawler = "firecrawl" if paid_crawl_enabled() else "auto_local"
            response = await client.post(crawler_url() + "/api/crawl", json={**payload, "crawler": crawler}, headers=HEADERS)
            if crawler == "auto_local" and response.status_code == 400:
                # A service without auto_local: a direct local browser is safe; its auto mode could buy credits.
                response = await client.post(crawler_url() + "/api/crawl", json={**payload, "crawler": "playwright_stealth"}, headers=HEADERS)
    response.raise_for_status()
    value = response.json().get("result", {})
    if value.get("error") or value.get("status_code", 200) in {403, 429, 503}:
        raise ValueError("browser content unavailable")
    return {"url": value.get("canonical_url") or value.get("url") or url,
            "text": value.get("text") or value.get("markdown") or value.get("text_preview") or "",
            "title": value.get("title") or "", "links": value.get("page_links", []),
            "crawler": value.get("crawler") or "auto",
            "attempts": attempts + list((value.get("raw_payload") or {}).get("attempts", []))}


async def render_local(url):
    """Local Chromium; Chromium never fetches directly, every request is fulfilled through the pinned fetcher."""
    from .sources import OfficialWeb, assert_public_url, DEFAULT_USER_AGENT
    try:
        from playwright.async_api import async_playwright, Error
    except ImportError:
        raise ValueError("Install digest[browser] and Chromium for JS rendering, or set DIGEST_CRAWLER_URL") from None
    async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
        web = OfficialWeb(client)
        count = 0
        semaphore = asyncio.Semaphore(3)

        async def route_request(route):
            nonlocal count
            request = route.request
            count += 1
            if count > 60 or request.method != 'GET' or request.resource_type in {'image', 'media', 'font'}:
                await route.abort(); return
            try:
                async with semaphore:
                    resolved, status, headers, body = await web.fetch(request.url, limit=2 * 1024 * 1024)
                if len(body) > 2 * 1024 * 1024 or status != 200:
                    await route.abort(); return
                await route.fulfill(status=status, body=body, headers={
                    'content-type': headers.get('content-type', 'application/octet-stream')})
            except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
                await route.abort()

        try:
            async with async_playwright() as playwright:
                browser = await playwright.chromium.launch(headless=True,
                    proxy={'server': 'http://127.0.0.1:9'},
                    args=['--disable-quic', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
                try:
                    context = await browser.new_context(service_workers='block', accept_downloads=False, user_agent=DEFAULT_USER_AGENT)
                    await context.route('**/*', route_request)
                    await context.route_web_socket('**/*', lambda route: route.close())
                    page = await context.new_page()
                    await page.goto(url, wait_until='domcontentloaded', timeout=45000)
                    try: await page.wait_for_load_state('networkidle', timeout=5000)
                    except Error: pass
                    await assert_public_url(page.url)
                    return {'url': page.url, 'title': await page.title(),
                            'text': (await page.locator('body').inner_text())[:40000],
                            'links': await page.locator('a[href]').evaluate_all(
                                '(items)=>items.slice(0,120).map(a=>({url:a.href,text:a.innerText.slice(0,300)}))'),
                            'crawler': 'playwright', 'attempts': []}
                finally: await browser.close()
        except Error:
            raise ValueError('Local browser rendering unavailable') from None
