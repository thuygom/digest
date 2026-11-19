"""Bounded, sequential official-source collection for one Digest company."""
from __future__ import annotations

import asyncio
import logging
from io import BytesIO
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
import warnings
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser
import xml.etree.ElementTree as ET
import zipfile

from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
import httpx

from .support import (_dart_candidates, _read_dart_index, canonicalize_url, soup_main_text,
                      soup_title, secret_for_env, canonical_company_name)
from . import dartplus
from .documents import document_kind, register_pdf
from .metrics import audit_accounts, key_accounts, source_text as metric_text
from .publication import atomic_write
from .tool_runtime import Tool, execute, instrument

DEFAULT_USER_AGENT = "Digest/0.1 (official public company research)"

# Official pages were refused above 1 MB (Neuromeka's home page is 1.57 MB). The page cap is lifted;
# 16 MB only guards the 1 GB container. Text and archive limits stay where they were.
MAX_HTML = 16 * 1024 * 1024
MAX_TEXT = 1024 * 1024
MAX_ARCHIVE = 64 * 1024 * 1024
MAX_FILE = 64 * 1024 * 1024
MAX_PAGES = 24
MAX_DOCUMENTS = 8
PAGE_HINT = re.compile(r"회사소개|기업소개|사업소개|주요사업|제품|서비스|투자정보|경영정보|실적|자료실|홍보|고객|사례|기술|파트너|솔루션|\bIR\b|investor|about|business|product|company|financial|report|brochure|solution|customer|case|partner|technology|reference", re.I)
IR_HINT = re.compile(r"\bIR\b|investor|earnings|실적|투자|기업설명|annual.report|사업보고|분기보고|반기보고", re.I)
IR_PROBE_PAGES = 4
DOWNLOAD_HINT = re.compile(r"\.pdf(?:$|[?#])|download|첨부|다운로드|자료받기|fileDown", re.I)


def clean(value, limit=1000):
    return " ".join(str(value or "").split())[:limit]


def homepage(value):
    text = clean(value, 2048)
    return (text if "://" in text else "https://" + text.lstrip("/")) if text else ""


def host(value):
    try:
        return (urlsplit(homepage(value)).hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def same_site(url, site):
    name, root = host(url), host(site)
    return bool(root and (name == root or name.endswith("." + root)))


def company_identity_matches(company, text, title=""):
    names = [canonical_company_name(company.get(k)) for k in ("name", "nameEn")]
    names = [name for name in names if len(name) >= 3]
    if not any(name in canonical_company_name(text) for name in names): return False
    business = re.sub(r"\D", "", str(company.get("bizNo") or ""))
    if business:
        numbers = re.findall(r"(?<!\d)\d{3}[\s-]?\d{2}[\s-]?\d{5}(?!\d)", text)
        return business in {re.sub(r"\D", "", number) for number in numbers}
    if company.get("ceo"): return clean(company["ceo"]) in text
    return any(name in canonical_company_name(title) for name in names) and bool(re.search(r"copyright|저작권|사업자등록", text, re.I))


def identity_text(body):
    # Company numbers and representatives often live outside <main>.
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "canvas"]): tag.decompose()
    return clean(soup.get_text(" "), MAX_TEXT)


def document_period(title):
    """Only explicit reporting periods, never infer a quarter from publication date."""
    title = unquote(title)
    match = re.search(r"(?P<year>20\d{2})\s*(?:년도?|[._/ -])?[\s._/-]*(?:[Qq](?P<q>[1-4])|(?P<k>[1-4])\s*분기)", title)
    if not match:
        match = re.search(r"(?P<q>[1-4])[Qq]\s*(?P<year>20\d{2})", title)
    if match:
        return int(match['year']), int(match.groupdict().get('q') or match['k'])
    return None, None


PERIOD_RANGE = re.compile(r"(20\d{2})\s*[.년/-]\s*(0?[1-9]|1[0-2])\s*[.월/-]\s*(\d{1,2})\s*일?\s*(?:부터|~|～|-|–)\s*"
                          r"(20\d{2})\s*[.년/-]\s*(0?[1-9]|1[0-2])\s*[.월/-]\s*(\d{1,2})")


def document_period_text(text):
    """The reporting period a filing states on its first pages: a range ending on a quarter end
    (2026.07.01 ~ 2026.09.30 -> 2026 Q3; 2025.01.01 ~ 2025.12.31 -> 2025 Q4), else 2026년 3분기."""
    head = unquote(text or "")[:30000]
    for match in PERIOD_RANGE.finditer(head):
        year, month = int(match[4]), int(match[5])
        if month in (3, 6, 9, 12):
            return year, month // 3
    return document_period(head)


async def assert_public_url(url):
    parts = urlsplit(url)
    if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username
            or parts.password or parts.port not in {None, 80, 443} or len(url) > 4096):
        raise ValueError("unsupported public URL")
    answers = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(
        parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM), 3)
    if not answers or any(not ipaddress.ip_address(item[4][0]).is_global for item in answers):
        raise ValueError("non-public address")
    return sorted({item[4][0] for item in answers}, key=lambda address: ipaddress.ip_address(address).version)[0]


def stable_link(url):
    private_parameters = {"token", "access_token", "signature", "sig", "expires", "authorization", "crtfc_key"}
    return not any(key.casefold() in private_parameters or key.casefold().startswith("x-amz-") or key.casefold().endswith("nonce")
                   for key, _ in parse_qsl(urlsplit(url).query))


class OfficialWeb:
    def __init__(self, client):
        self.client = client
        self.robots = {}
        self.next_request = {}
        self.blocked = set()

    async def fetch(self, url, *, limit=MAX_HTML, robots=False, site=None):
        for _ in range(4):
            address = await assert_public_url(url)
            if site and not same_site(url, site):
                raise ValueError("redirect left official site")
            origin = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
            if origin in self.blocked:
                raise ValueError("host cooling down")
            if robots and origin not in self.robots:
                self.robots[origin] = None
                try:
                    _, status, _, body = await self.fetch(origin + "/robots.txt", robots=False, limit=65536)
                    if status == 200:
                        parser = RobotFileParser()
                        parser.parse(body.decode("utf-8", errors="replace").splitlines())
                        self.robots[origin] = parser
                    elif status not in {404, 410}:
                        raise ValueError("robots unavailable")
                except (httpx.HTTPError, asyncio.TimeoutError, ValueError):
                    self.blocked.add(origin)
                    raise ValueError("robots unavailable") from None
            parser = self.robots.get(origin)
            if robots and parser and not parser.can_fetch(DEFAULT_USER_AGENT, url):
                raise ValueError("robots disallow")
            delay = max(2, (parser.crawl_delay(DEFAULT_USER_AGENT) or parser.crawl_delay("*") or 0) if parser else 0)
            await asyncio.sleep(max(0, self.next_request.get(origin, 0) - time.monotonic()))
            self.next_request[origin] = time.monotonic() + delay
            # Pin the validated address to prevent a second DNS lookup from rebinding
            # into the private network. Keep the original Host and TLS certificate name.
            original = httpx.URL(url)
            target = original.copy_with(host=address)
            authority = original.netloc.decode("ascii")
            async with self.client.stream("GET", target,
                    headers={"User-Agent": DEFAULT_USER_AGENT, "Host": authority, "Connection": "close"},
                    extensions={"sni_hostname": original.host}) as response:
                if response.status_code in {403, 429, 503}:
                    self.blocked.add(origin)
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk[:max(0, limit + 1 - len(body))])
                    if len(body) > limit:
                        break
                return url, response.status_code, dict(response.headers), bytes(body)
        raise ValueError("redirect limit")


def page_assets(soup, page_url, site):
    pages, documents, logos = [], [], []
    for tag in soup.find_all(["iframe", "frame", "meta"]):
        destination = tag.get("src") if tag.name != "meta" else None
        if tag.name == "meta" and str(tag.get("http-equiv", "")).casefold() == "refresh":
            match = re.search(r"url\s*=\s*['\"]?([^'\"]+)", str(tag.get("content", "")), re.I)
            destination = match[1].strip() if match else None
        if destination:
            url = urljoin(page_url, destination)
            if urlsplit(url).scheme in {"http", "https"} and same_site(url, site):
                pages.append((4, url))
    from .logos import candidates as logo_candidates
    logos.extend(logo_candidates(soup,page_url))
    for a in soup.find_all(["a", "button"]):
        target = a.get("href", "")
        if a.name == "button":
            match = re.fullmatch(r"\s*(?:window\.)?location(?:\.href)?\s*=\s*(['\"])(.*?)\1\s*;?\s*", a.get("onclick", ""))
            target = match[2] if match else ""
        if not target: continue
        url = urljoin(page_url, target)
        if urlsplit(url).scheme not in {"http", "https"}:
            continue
        label = clean(a.get_text(" ", strip=True) or a.get("title") or a.get("download") or "", 300)
        descriptor = label + " " + unquote(url)
        if DOWNLOAD_HINT.search(descriptor):
            context = clean(a.parent.get_text(" ", strip=True), 500) if a.parent else label
            if not re.search(r"개인정보|이용약관|privacy|terms", descriptor, re.I):
                documents.append({"url": url, "title": label or unquote(urlsplit(url).path.rsplit("/", 1)[-1]),
                                  "source_url": page_url, "context": context, "kind":document_kind(label,url,context)})
        elif same_site(url, site) and PAGE_HINT.search(descriptor):
            pages.append((2 if IR_HINT.search(descriptor) else 1, url))
    return pages, documents, logos


async def pdf_text(body):
    # Untrusted PDF parsing is isolated, with a hard CPU/memory/wall-clock bound.
    code = """import io,resource,sys
resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
resource.setrlimit(resource.RLIMIT_CPU,(6,6))
from pypdf import PdfReader
reader=PdfReader(io.BytesIO(sys.stdin.buffer.read()),strict=False)
parts=[]
for page in reader.pages[:20]:
 parts.append((page.extract_text() or '')[:10000])
 if sum(map(len,parts))>=40000: break
sys.stdout.write('\\n'.join(parts)[:40000])
"""
    process = await asyncio.create_subprocess_exec(sys.executable, "-c", code,
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        output, _ = await asyncio.wait_for(process.communicate(body), 8)
        return output.decode("utf-8", errors="replace") if process.returncode == 0 else ""
    finally:
        if process.returncode is None:
            process.kill()
            await process.communicate()


@instrument("website.collect", resource="browser")
async def collect_website(company, result, *, research_context=None):
    site = homepage(company.get("homepage"))
    if not site:
        result["gaps"].append("homepage_missing")
        return
    managed_pages = []
    from .browser import collect_company_site
    try:
        managed = await collect_company_site(company, research_context)
        result["managed_site"] = managed
        managed_pages = [p for p in managed.get("pages", []) if isinstance(p, dict)
                         and same_site(p.get("url", ""), site) and isinstance(p.get("text"), str)
                         and len(p["text"].strip()) >= 80][:30]
        for page in managed_pages:
            result["sources"].append({"source_id": f"web-{len(result['sources'])+1}", "page_url": page["url"],
                "title": clean(page.get("title"), 300), "kind": "official_website", "text": page["text"][:24000],
                "report_year": None, "report_quarter": None})
    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
        result["managed_site"] = {"status": "unavailable", "pages": []}
    async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
        web = OfficialWeb(client)
        pending, visited, candidates, logo_candidates = [(5, site)], set(), [], []
        missing_managed_homepage = bool(managed_pages) and not any(
            urlsplit(page['url']).path.rstrip('/') == urlsplit(site).path.rstrip('/') for page in managed_pages)
        if managed_pages:
            pending = [] if result.get("_logo_managed_separately") and not missing_managed_homepage else [(5, site)]
            for page in managed_pages:
                for link in page.get("links", [])[:100]:
                    if isinstance(link, str) and same_site(link, site) and DOWNLOAD_HINT.search(link):
                        candidates.append({"url": link, "title": unquote(urlsplit(link).path.rsplit('/', 1)[-1]),
                            "source_url": page["url"], "context": page.get("title", ""), "kind": document_kind("", link)})
        queued = {canonicalize_url(site)}
        # The managed pages replace our own crawl, and with it the site map that used to find IR sections.
        # IR only: ask the map for IR links, visit up to IR_PROBE_PAGES of them and follow IR links only.
        # Any managed run skips the site map (even when the home page itself is still fetched), so the probe
        # runs whenever managed pages exist. Only a run with no own crawl left follows IR links alone.
        ir_only = bool(managed_pages) and not pending
        ir_pages = set()
        from .browser import discover_urls, paid_crawl_enabled
        # The general map only runs on our own crawl with the Firecrawl connector on; every other run probes IR.
        # DIGEST_IR_MAP=0 turns the IR map off too (it costs 1 Firecrawl credit a company, cached 24 h).
        if os.getenv("DIGEST_IR_MAP", "1") != "0" and (managed_pages or not paid_crawl_enabled()):
            probe = result["ir_probe"] = {"status": "ok", "pages": [], "documents": 0}
            try:
                # The Firecrawl connector switch keeps Digest's general map off; the IR map is allowed on its own
                # (1 credit a company, cached for 24 h, under the crawl service's credit ledger). Korean pages first.
                found = (await discover_urls(site, force=True, search="IR"))[:30]
                found.sort(key=lambda entry: 0 if re.search(r"/(?:ko|kr|kor)(?:/|$)", entry.get("url", ""), re.I)
                           else 2 if re.search(r"/(?:en|eng|ru|es|zh|cn|jp|ja|de|fr|vn|vi)(?:/|$)", entry.get("url", ""), re.I) else 1)
                for entry in found:
                    link, label = entry.get("url", ""), entry.get("text", "")
                    if not same_site(link, site):
                        continue
                    if DOWNLOAD_HINT.search(link + " " + label) and IR_HINT.search(link + " " + label):
                        candidates.append({"url": link, "title": label or unquote(urlsplit(link).path.rsplit('/', 1)[-1]),
                            "source_url": site, "parent_url": None, "discovery_method": "firecrawl_map_ir",
                            "context": label, "kind": document_kind(label, link)})
                        probe["documents"] += 1
                    elif IR_HINT.search(link + " " + label) and len(probe["pages"]) < IR_PROBE_PAGES \
                            and canonicalize_url(link) not in queued:
                        pending.append((3, link)); queued.add(canonicalize_url(link)); probe["pages"].append(link)
                        ir_pages.add(canonicalize_url(link))
            except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
                probe["status"] = "unavailable"
        for _ in range(MAX_PAGES):
            if not pending:
                break
            pending.sort(key=lambda item: item[0], reverse=True)
            _, url = pending.pop(0)
            key = canonicalize_url(url)
            if key in visited:
                continue
            visited.add(key)
            try:
                try:
                    resolved, status, headers, body = await web.fetch(url, site=site)
                except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
                    if key not in ir_pages:
                        raise
                    status, headers, body = 0, {}, b""
                if status != 200 or len(body) > MAX_HTML or "html" not in headers.get("content-type", "").lower():
                    result["gaps"].append("official_page_unavailable")
                    if key in ir_pages:
                        await _rendered_ir_links(url, site, candidates, pending, queued, result)
                    continue
                soup = BeautifulSoup(body, "html.parser")
                pages, documents, logos = page_assets(soup, resolved, site)
                if not result.get('logo') and not result.get('_logo_managed_separately'):
                    from .logos import acquire
                    await acquire(web,logos,resolved,result)
                # Rendering recovers JS navigation/product content. The shared auto
                # chain is Playwright -> Stagehand DOM -> StealthBrowser -> Firecrawl.
                preliminary = clean(soup_main_text(BeautifulSoup(body, "html.parser")), 24000)
                browser_count = len(result.get("browser_attempts", []))
                # IR sections are often drawn by scripts (AhnLab): render them in the IR-only probe as well.
                if browser_count < 8 and (
                        (not managed_pages and (len(preliminary) < 500 or (not pages and soup.find("script") and len(visited) == 1)))
                        or (key in ir_pages and not documents and (len(preliminary) < 500 or soup.find("script")))):
                    from .browser import render_page
                    attempt = {"url": resolved}
                    result.setdefault("browser_attempts", []).append(attempt)
                    try:
                        rendered = await render_page(resolved)
                        if same_site(rendered["url"], site) and len(clean(rendered["text"], 24000)) > len(preliminary):
                            preliminary = clean(rendered["text"], 24000)
                            attempt.update(status="collected", crawler=rendered["crawler"], attempts=rendered["attempts"])
                            for link in rendered["links"]:
                                target, label = link.get("url", ""), link.get("text", "")
                                if not same_site(target, site): continue
                                if DOWNLOAD_HINT.search(target + " " + label):
                                    documents.append({"url":target,"title":label or target,"source_url":resolved,"context":label,"kind":document_kind(label,target)})
                                elif PAGE_HINT.search(target + " " + label): pages.append((3, target))
                        else: attempt["status"] = "no_additional_content"
                    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
                        attempt["status"] = "unavailable"
                # Supplement a missing product catalog with one local homepage fetch.
                # Existing managed pages already own the deeper paid collection.
                for item in ([] if missing_managed_homepage else pages[:30]):
                    if ir_only and not IR_HINT.search(unquote(item[1])):
                        continue
                    page_key = canonicalize_url(item[1])
                    if page_key not in queued:
                        pending.append(item)
                        queued.add(page_key)
                candidates.extend(documents)
                logo_candidates.extend((score, image, kind, resolved) for score, image, kind in logos)
                description = soup.find("meta", attrs={"name": "description"})
                description = clean(description.get("content")) if description else ""
                text = clean(description + " " + preliminary, 24000)
                if len(text) >= 80:
                    result["sources"].append({"source_id": f"web-{len(result['sources'])+1}", "page_url": resolved,
                        "title": clean(soup_title(soup), 300), "kind": "official_website", "text": text,
                        "report_year": None, "report_quarter": None})
                    # Follow declared sitemaps after the home page succeeds.
                    if len(visited) == 1 and not managed_pages:
                        from .browser import discover_urls, paid_crawl_enabled
                        try:
                            enabled = paid_crawl_enabled()
                            links = await discover_urls(site) if enabled else []
                            result["site_map"] = {"provider":"firecrawl", "status":"ok" if enabled else "disabled",
                                                  "discovered_urls":len(links)}
                            for entry in links:
                                link,label = entry.get("url",""),entry.get("text","")
                                if not same_site(link,site): continue
                                if DOWNLOAD_HINT.search(link+" "+label):
                                    candidates.append({"url":link,"title":label or unquote(urlsplit(link).path.rsplit('/',1)[-1]),
                                        "source_url":site,"parent_url":None,"discovery_method":"firecrawl_map","context":label,"kind":document_kind(label,link)})
                                elif PAGE_HINT.search(link+" "+label) and canonicalize_url(link) not in queued:
                                    pending.append((3 if IR_HINT.search(link) else 2,link));queued.add(canonicalize_url(link))
                        except (httpx.HTTPError,ValueError,OSError,asyncio.TimeoutError):
                            result["site_map"] = {"provider":"firecrawl","status":"unavailable"}
                        parser = web.robots.get(f"{urlsplit(site).scheme}://{urlsplit(site).netloc}")
                        for sitemap in (parser.site_maps() or [])[:2] if parser else []:
                            if not same_site(sitemap, site): continue
                            try:
                                _, code, _, xml = await web.fetch(sitemap, site=site)
                                if code != 200 or b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper(): continue
                                for node in ET.fromstring(xml).iter():
                                    link = clean(node.text, 2048) if node.tag.endswith("}loc") or node.tag == "loc" else ""
                                    if same_site(link, site) and PAGE_HINT.search(unquote(link)) and canonicalize_url(link) not in queued:
                                        pending.append((3 if IR_HINT.search(link) else 2, link)); queued.add(canonicalize_url(link))
                            except (httpx.HTTPError, ValueError, OSError, ET.ParseError, asyncio.TimeoutError):
                                continue
                else:
                    result["gaps"].append("official_page_no_readable_text")
            except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
                result["gaps"].append("official_page_fetch_failed")
        seen = set()
        documents = result.setdefault("documents", [])
        candidates.sort(key=lambda c: 0 if c.get("kind")=="issuer_ir_pdf" else 1 if c.get("kind")=="company_brochure" else 2)
        attempted = 0
        for candidate in candidates:
            key = canonicalize_url(candidate["url"])
            if key in seen:
                continue
            if attempted >= 16 or sum(bool(d.get("document_id")) for d in documents) >= MAX_DOCUMENTS: break
            attempted += 1
            seen.add(key)
            try:
                resolved, status, headers, body, candidate = await fetch_document(web, candidate, site)
                if status != 200 or not body.startswith(b"%PDF-") or len(body)>MAX_FILE:
                    documents.append({"download_url":candidate["url"],"parent_url":candidate["source_url"],"title":candidate["title"],"state":"DISCOVERED_FETCH_FAILED"})
                    continue
                await append_pdf_sources(company, result, body, candidate, resolved, site)
            except (httpx.HTTPError, asyncio.TimeoutError, ValueError, OSError):
                result["gaps"].append("ir_download_verification_failed")
        if not result.get('logo') and not result.get('_logo_managed_separately'):
            from .logos import acquire
            await acquire(web,[(score,image,kind) for score,image,kind,_ in logo_candidates],site,result)
        elif result.get('_logo_managed_separately'):
            result['_logo_candidates'] = logo_candidates


async def append_pdf_sources(company, result, body, candidate, resolved, site):
    """Share document parsing and evidence provenance across website/search discovery."""
    documents = result.setdefault("documents", [])
    document = await register_pdf(body,candidate,resolved)
    if any(d.get("document_id")==document["document_id"] for d in documents): return False
    documents.append(document)
    full_text = document["structured"].get("markdown") or " ".join(p["text"] for p in document["pages"])
    names = [canonical_company_name(company.get(k)) for k in ("name", "nameEn")]
    if not same_site(candidate["source_url"], site) and not any(len(name) >= 3 and name in canonical_company_name(full_text) for name in names):
        document["identity_verified"] = False
        if document.get("state") != "PARSED_PARTIAL_NEEDS_OCR": document["state"] = "PARSED_VALIDATION_FAILED"
        return False
    if document["document_kind"] == "issuer_ir_pdf":
        full_text = document["structured"].get("markdown") or " ".join(p["text"] for p in document["pages"])
        name = canonical_company_name(company.get("name"))
        business = re.sub(r"\D", "", str(company.get("bizNo") or ""))
        origin_verified = same_site(candidate["source_url"], site)
        issuer_matches = (len(name)>=3 and name in canonical_company_name(full_text)) or (business and business in re.sub(r"\D","",full_text)) or (
            origin_verified and len(name)>=3 and name in canonical_company_name(candidate["title"] + " " + candidate["context"]))
        if not issuer_matches or (not origin_verified and not same_site(resolved, site) and not company_identity_matches(company,full_text,candidate["title"])):
            document.update(candidate_kind="issuer_ir_pdf",document_kind="unverified_ir_document",state="PARSED_VALIDATION_FAILED")
    year, quarter = document_period(candidate["title"] + " " + candidate["context"] + " " + candidate["url"])
    if year is None:
        year, quarter = document_period_text(" ".join(page["text"] for page in document["pages"][:6]))
    document.update(report_year=year,report_quarter=quarter)
    publisher_verified = (same_site(resolved, site) or same_site(candidate["source_url"], site)) and company_identity_matches(
        company, document["structured"].get("markdown") or " ".join(p["text"] for p in document["pages"]), candidate["title"])
    material = {"title": candidate["title"], "url": resolved, "source_url": candidate["source_url"],
        "kind": "issuer_ir_pdf", "media_type": "application/pdf", "report_year": year,
        "report_quarter": quarter, "verified": True}
    text = document["structured"].get("markdown") or "\n".join(page["text"] for page in document["pages"])
    material["text_extraction"] = "ok" if clean(text) else "unavailable"
    if document["document_kind"] == "issuer_ir_pdf" and stable_link(resolved): result.setdefault("ir_materials", []).append(material)
    for page in document["pages"]:
        if len(clean(page["text"])) < 20: continue
        result["sources"].append({"source_id": f"doc-{document['document_id'][:16]}-p{page['page_no']}",
            "page_url":(resolved if stable_link(resolved) else candidate["source_url"]).split('#',1)[0]+"#page="+str(page["page_no"]),
            "title":candidate["title"],"kind":document["document_kind"],"text":clean(page["text"],12000),
            "document_id":document["document_id"],"page_no":page["page_no"],
            "publisher_verified":publisher_verified,
            "report_year":year,"report_quarter":quarter})
    if clean(document["structured"].get("markdown")):
        result["sources"].append({"source_id":f"doc-{document['document_id'][:16]}-structured",
            "page_url":resolved if stable_link(resolved) else candidate["source_url"],"title":candidate["title"],
            "kind":document["document_kind"],"text":clean(document["structured"]["markdown"],32000),
            "document_id":document["document_id"],"parser":document["parser"],"report_year":year,"report_quarter":quarter})
        result["sources"][-1]["publisher_verified"] = publisher_verified
    for i, table in enumerate(document["structured"].get("tables", []),1):
        if not table.get("rows"): continue
        page = table.get("page")
        table_text = "\n".join(" | ".join(map(str,row)) for row in table["rows"])
        page_context = next((p["text"][:800] for p in document["pages"] if p["page_no"]==page),"")
        result["sources"].append({"source_id":f"doc-{document['document_id'][:16]}-table-{i}",
            "page_url":(resolved if stable_link(resolved) else candidate["source_url"]).split('#',1)[0]+(f"#page={page}" if page else ""),
            "title":candidate["title"]+" 표 "+str(i),"kind":document["document_kind"],"text":clean(page_context+"\n"+table_text,16000),
            "document_id":document["document_id"],"table_id":str(i),"page_no":page,"bounding_box":table.get("bounding_box"),
            "publisher_verified":publisher_verified,
            "report_year":year,"report_quarter":quarter})
    return True


async def _rendered_ir_links(url, site, candidates, pending, queued, result):
    """An IR page the static fetch could not read: render it and keep only its IR documents and IR pages."""
    from .browser import render_page
    attempt = {"url": url, "reason": "ir_page_static_fetch_failed"}
    result.setdefault("browser_attempts", []).append(attempt)
    try:
        rendered = await render_page(url)
    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
        attempt["status"] = "unavailable"
        return
    attempt.update(status="collected", crawler=rendered.get("crawler"))
    for link in rendered.get("links") or []:
        target, label = link.get("url", ""), link.get("text", "")
        if not same_site(target, site):
            continue
        if DOWNLOAD_HINT.search(target + " " + label):
            candidates.append({"url": target, "title": label or target, "source_url": url, "context": label,
                               "kind": document_kind(label, target)})
        elif IR_HINT.search(unquote(target) + " " + label) and canonicalize_url(target) not in queued:
            pending.append((2, target)); queued.add(canonicalize_url(target))


async def fetch_document(web, candidate, site):
    """A download button may open a public landing page before the actual PDF."""
    candidate = dict(candidate)
    resolved, status, headers, body = await web.fetch(candidate["url"], limit=MAX_FILE)
    if status == 200 and len(body) <= MAX_HTML and "html" in headers.get("content-type", "").lower() and same_site(resolved, site):
        soup = BeautifulSoup(body,"html.parser")
        for tag in soup.select('header,nav,footer,script,style'): tag.decompose()
        _, links, _ = page_assets(soup,resolved,site)
        links = [link for link in links if re.search(r"\.pdf(?:$|[?#])", link["url"], re.I) and same_site(link["url"],site)]
        links.sort(key=lambda link: link.get("kind") != candidate.get("kind"))
        if links:
            candidate = {**links[0],"parent_url":resolved,"discovery_method":"official_download_landing_page"}
            resolved, status, headers, body = await web.fetch(candidate["url"],limit=MAX_FILE)
    return resolved,status,headers,body,candidate


def safe_archive(body, main=None):
    with zipfile.ZipFile(BytesIO(body)) as archive:
        candidates = [item for item in archive.infolist() if item.filename.lower().endswith(".xml")]
        if not candidates or sum(item.file_size for item in candidates) > MAX_ARCHIVE:
            raise ValueError("unsupported XML archive")
        # A DART filing archive also carries audit-report attachments ({rcept_no}_00760.xml).
        candidates.sort(key=lambda item: Path(item.filename).name != f"{main}.xml")
        data = archive.read(candidates[0])
    if b"<!ENTITY" in data.upper() or b"<!DOCTYPE" in data.upper():
        raise ValueError("XML entities prohibited")
    return data


@instrument("dart.collect", resource="dart")
async def collect_dart(company, year, quarter, result, *, recent_days=None):
    """k-dart's corp-code -> company -> filing flow, using a local registry."""
    from .freshness import recent_metrics, start, today
    earliest_year = start(today()).year
    api_key = secret_for_env("API_K_DART")
    cache_path = Path(os.getenv("DIGEST_DART_CACHE", ".run/cache/opendart/CORPCODE.xml"))
    if not api_key:
        result["gaps"].append("dart_key_missing")
        return
    async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
        async def request(endpoint, **params):
            # The host resolver intermittently stalls 5-10 s and a stalled TLS handshake surfaces as a raw
            # ssl.SSLError (an OSError httpx does not wrap; 2026-11-18 it dropped a whole DART collection).
            # These are idempotent GETs: retry any transport failure twice, after 1 s and 2 s.
            for attempt in (1, 2, 3):
                if attempt > 1:
                    await asyncio.sleep(attempt - 1)
                await dartplus.pace()
                try:
                    async with client.stream("GET", "https://opendart.fss.or.kr/api/" + endpoint,
                            params={"crtfc_key": api_key, **params}) as response:
                        response.raise_for_status()
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > MAX_FILE:
                                raise ValueError("DART response too large")
                        return bytes(body)
                except (httpx.TransportError, OSError) as exc:
                    if attempt == 3: raise
                    logging.getLogger(__name__).warning("DART %s retry %d after %s", endpoint, attempt, type(exc).__name__)
        if not cache_path.is_file():
            data = safe_archive(await request("corpCode.xml"))
            ET.fromstring(data)
            atomic_write(cache_path, data)
        index = _read_dart_index(str(cache_path), cache_path.stat().st_mtime_ns)
        candidates = _dart_candidates(index, [str(company.get("name") or ""), str(company.get("nameEn") or "")])
        if len(candidates) > 3:
            result["gaps"].append("dart_identity_ambiguous")
            return
        confirmed = []
        digits = lambda value: re.sub(r"\D", "", str(value or ""))
        for candidate in candidates:
            details = json.loads(await request("company.json", corp_code=candidate["corp_code"]))
            if details.get("status") != "000":
                continue
            if digits(company.get("bizNo")):
                match = digits(company["bizNo"]) == digits(details.get("bizr_no"))
            else:
                match = bool(host(company.get("homepage"))) and host(company["homepage"]) == host(details.get("hm_url"))
            if match:
                confirmed.append({**details, "identity_method": "biz_no" if digits(company.get("bizNo")) else "homepage"})
        listed = [c for c in candidates if c.get("stock_code", "").strip()]
        if not confirmed and not digits(company.get("bizNo")) and not host(company.get("homepage")) and len(listed) == 1:
            # KRX listed names are unique; the index already required an exact canonical name.
            details = json.loads(await request("company.json", corp_code=listed[0]["corp_code"]))
            if details.get("status") == "000":
                confirmed.append({**details, "identity_method": "listed_exact_name"})
        if len(confirmed) != 1:
            result["gaps"].append("dart_identity_unconfirmed")
            return
        details = confirmed[0]
        result["dart_corp_code"] = details["corp_code"]
        result["dart_jurir_no"] = re.sub(r"\D", "", details.get("jurir_no") or "")
        result["dart_biz_no"] = re.sub(r"\D", "", details.get("bizr_no") or "")
        result["dart_corp_name"] = details.get("corp_name") or ""
        result["dart_induty_code"] = details.get("induty_code") or ""
        result["dart_identity_method"] = details["identity_method"]
        result["dart_company"] = {"name": details.get("corp_name") or "", "ceo": details.get("ceo_nm") or "",
                                  "industryCode": details.get("induty_code") or "", "established": details.get("est_dt") or "",
                                  "homepage": details.get("hm_url") or "", "listed": bool((details.get("stock_code") or "").strip()),
                                  "url": "https://dart.fss.or.kr/dsab007/main.do"}
        if recent_days is not None:
            _, filings = await dartplus.events(request, details["corp_code"], today(), safe_archive, result["gaps"],
                                               days=recent_days, body_limit=3)
            result["sources"].extend(item for item in filings if item["source_id"].startswith("dart-event-"))
            return
        # Non-December fiscal years need an explicit period mapping, never guess.
        if details.get("acc_mt") not in {"12", "012"}:
            result["gaps"].append("dart_non_calendar_fiscal_year")
            return
        listing = json.loads(await request("list.json", corp_code=details["corp_code"],
            bgn_de=f"{max(year-1, earliest_year)}0101", end_de=today().strftime("%Y%m%d"),
            pblntf_ty="A", last_reprt_at="Y", page_count=100))
        # A newly completed quarter may not yet have a filing. Use the latest
        # available earlier reporting period, preserving its actual period.
        filings = []
        for row in listing.get("list", []):
            period = re.search(r"\((20\d{2})\.(03|06|09|12)\)", row.get("report_nm", ""))
            if period and earliest_year <= int(period[1]) and (int(period[1]), int(period[2])) <= (year, quarter*3):
                filings.append({**row, "period_year": int(period[1]), "period_quarter": int(period[2])//3})
        if not filings:
            result["gaps"].append("dart_period_filing_missing")
            await collect_audit_statements(request, details["corp_code"], year, result)
            return
        filings.sort(key=lambda row: (row["period_year"], row["period_quarter"], row.get("rcept_dt", "")), reverse=True)
        filing = filings[0]
        filing_url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + filing["rcept_no"]
        # k-dart: explicit report-code and consolidated/separate statement mapping.
        codes = {1:"11013", 2:"11012", 3:"11014", 4:"11011"}
        report_code = codes[filing["period_quarter"]]
        annual = next((row for row in filings if row["period_quarter"] == 4), None)
        for key, chosen in (("annual", annual), ("interim", filing if filing["period_quarter"] != 4 else None)):
            if chosen is None: continue
            code = codes[chosen["period_quarter"]]
            accounts = json.loads(await request("fnlttSinglAcnt.json", corp_code=details["corp_code"],
                bsns_year=str(chosen["period_year"]), reprt_code=code))
            block = key_accounts(accounts.get("list") if accounts.get("status") == "000" else [], code, chosen["period_year"])
            if not block: continue
            block = recent_metrics({key: block}, today()).get(key)
            if not block: continue
            url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + chosen["rcept_no"]
            block.update(source_id="dart-key-" + key, url=url, report=chosen["report_nm"])
            result.setdefault("metrics", {})[key] = block
            result["sources"].append({"source_id": block["source_id"], "page_url": url,
                "title": chosen["report_nm"] + " 주요계정", "kind": "financial_statement",
                "text": metric_text(block, chosen["report_nm"]),
                "report_year": chosen["period_year"], "report_quarter": chosen["period_quarter"], "published_at": chosen.get("rcept_dt")})
        for division in ("CFS", "OFS"):
            financial = json.loads(await request("fnlttSinglAcntAll.json", corp_code=details["corp_code"],
                bsns_year=str(filing["period_year"]), reprt_code=report_code, fs_div=division))
            if financial.get("status") != "000" or not financial.get("list"): continue
            rows = financial["list"][:100]
            text_rows = [f"보고기간: {filing['period_year']}년 {filing['period_quarter']}분기. 재무제표 구분: {division}."]
            for row in rows:
                text_rows.append(" | ".join(f"{key}: {row[key]}" for key in ("sj_nm", "account_nm", "thstrm_nm", "thstrm_amount", "thstrm_add_amount", "frmtrm_nm", "frmtrm_amount", "currency") if row.get(key)))
            result["sources"].append({"source_id":"dart-financial", "part_id":"dart-financial", "page_url":filing_url,
                "title":filing["report_nm"] + " 재무제표 " + division, "kind":"financial_statement", "text":"\n".join(text_rows),
                "report_year":filing["period_year"], "report_quarter":filing["period_quarter"], "published_at":filing.get("rcept_dt")})
            break
        # Quarterly and half-year reports defer the business description and management discussion to the
        # annual report, so the sections come from the latest annual report. Shareholder and officer lists
        # come from the latest half-year or annual one; the key accounts above stay as of the latest period.
        annual_row = next((row for row in filings if row["period_quarter"] == 4), None)
        full = next((row for row in filings if row["period_quarter"] in {2, 4}), None)
        async def filing_document(row):
            """The filing's XML, or None when DART has no downloadable file for it (status 014 and the like)."""
            body = await request("document.xml", rcept_no=row["rcept_no"])
            if body.lstrip()[:60].startswith(b"<?xml") and b"<status>" in body[:200]:
                return None
            try:
                return safe_archive(body, main=row["rcept_no"])
            except (zipfile.BadZipFile, ValueError):
                return None

        # Sections come from the annual report; when its file is unavailable the next candidates are tried.
        document, raw, tried = None, None, set()
        for candidate in (annual_row, full, filing):
            if candidate is None or candidate["rcept_no"] in tried:
                continue
            tried.add(candidate["rcept_no"])
            document = candidate
            raw = await filing_document(document)
            if raw is not None:
                break
            result["gaps"].append("dart_filing_document_unavailable")
        document = document or filing
        document_url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + document["rcept_no"]
        root = None
        if raw is not None:
            # DART filing XML is frequently not well-formed; a strict parser loses the
            # whole document, so read the sections with the tolerant HTML parser.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
                root = BeautifulSoup(raw, "html.parser")
        # The latest quarterly or half-year report is newer than the annual one: its other-reference notes
        # (investments made and price moves this period) and any management discussion carry the period.
        newer = filing if filing["rcept_no"] != document["rcept_no"] and filing.get("rcept_dt", "") > document.get("rcept_dt", "") else None
        parts = dartplus.filing_sources(root, document, document_url, skip=("dart-other",) if newer else ()) if root is not None else []
        if not parts:
            result["gaps"].append("dart_business_section_missing")
        result["sources"].extend(parts)
        if newer:
            try:
                newer_url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + newer["rcept_no"]
                newer_raw = await filing_document(newer)
                if newer_raw is None:
                    raise ValueError("period report file unavailable")
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
                    newer_root = BeautifulSoup(newer_raw, "html.parser")
                result["sources"].extend(dartplus.filing_sources(newer_root, newer, newer_url, only=("dart-other", "dart-mdna"),
                                                                 prefix="dart-period-", min_chars=400))
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                result["gaps"].append("dart_period_report_missing")
        # The governance tables and the disclosure timeline are extra evidence: a failure here
        # must never discard what was already collected.
        try:
            if full:
                data, source = await dartplus.governance(request, details["corp_code"], full, result["gaps"])
                if source:
                    result["sources"].append(source)
                    result.setdefault("dart_plus", {})["governance"] = data
            picked, found = await dartplus.events(request, details["corp_code"], today(), safe_archive, result["gaps"])
            if found:
                result["sources"].extend(found)
                result.setdefault("dart_plus", {})["events"] = [
                    {k: row[k] for k in ("rcept_dt", "rcept_no", "kind", "title")} for row in picked]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            result["gaps"].append("dart_plus_incomplete")


async def collect_audit_statements(request, corp_code, year, result):
    """Non-listed external-audit companies file audit reports only; their statements have
    no XBRL API, so read the separate statements of the latest two documents (three years)."""
    from .freshness import recent_metrics, start, today
    earliest_year = start(today()).year
    listing = json.loads(await request("list.json", corp_code=corp_code, bgn_de=f"{max(year-2, earliest_year)}0101",
        end_de=today().strftime("%Y%m%d"), pblntf_ty="F", page_count=20))
    reports = []
    for row in listing.get("list", []):
        period = re.fullmatch(r"(연결)?감사보고서\s*\((20\d{2})\.12\)", row.get("report_nm", "").strip())
        if period and earliest_year <= int(period[2]) <= year:
            reports.append({**row, "period_year": int(period[2]), "consolidated": bool(period[1])})
    # A group's consolidated statements describe the business; never mix the two bases.
    consolidated = any(row["consolidated"] for row in reports)
    reports = [row for row in reports if row["consolidated"] == consolidated]
    reports.sort(key=lambda row: (row["period_year"], row.get("rcept_dt", "")), reverse=True)
    blocks = []
    for row in reports[:2]:
        if blocks and blocks[0][0]["period_year"] - 2 < earliest_year:
            break  # The next filing can only add an out-of-window comparison year.
        raw = safe_archive(await request("document.xml", rcept_no=row["rcept_no"]), main=row["rcept_no"])
        block = audit_accounts(raw)
        if block: blocks.append((row, block, raw))
    if not blocks:
        result["gaps"].append("dart_audit_statements_missing")
        return
    row, block, newest = blocks[0]
    last = row["period_year"]
    block["basis"] = "CFS" if consolidated else "OFS"
    periods = [f"{last-1}년", f"{last}년"]
    if len(blocks) > 1 and blocks[1][0]["period_year"] == last - 1:
        older = blocks[1][1]
        for metric in block["series"]:
            # Raw strings keep the newer document's unit label, so a differing unit stays empty.
            same = older["units"].get(metric) == block["units"][metric]
            block["series"][metric].insert(0, older["series"][metric][0] if same else None)
            block["raw"][metric].insert(0, older["raw"][metric][0] if same else "")
        periods.insert(0, f"{last-2}년")
    url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + row["rcept_no"]
    block.update(report_code="audit", business_year=last, periods=periods, source_id="dart-key-annual", url=url, report=row["report_nm"])
    block = recent_metrics({"annual": block}, today()).get("annual")
    if not block:
        result["gaps"].append("dart_audit_statements_outside_window")
        return
    result.setdefault("metrics", {})["annual"] = block
    result["sources"].append({"source_id": "dart-key-annual", "page_url": url, "title": row["report_nm"] + " 재무제표",
        "kind": "financial_statement", "text": metric_text(block, row["report_nm"]),
        "report_year": last, "report_quarter": 4, "published_at": row.get("rcept_dt")})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        result["sources"].extend(dartplus.audit_sources(BeautifulSoup(newest, "html.parser"), {**row, "period_year": last}, url))


@instrument("evidence.collect", resource="io", root=True)
async def collect(company, year, quarter, *, research_context=None):
    result = {"sources": [], "ir_materials": [], "logo": None, "gaps": []}
    from connector.core import collect as collect_connectors, load_config
    from .freshness import today
    config = load_config()
    from .logos import collect_logo
    async def run_collector(collector, seconds, bucket):
        try:
            args = (company, year, quarter, bucket) if collector is collect_dart else (company, bucket)
            kwargs = {"research_context": research_context} if collector is collect_website and research_context else {}
            await asyncio.wait_for(collector(*args, **kwargs), seconds)
        except (asyncio.TimeoutError, httpx.HTTPError, ValueError, OSError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile) as exc:
            logging.getLogger(__name__).warning("Collector %s incomplete (%s)", getattr(collector, "__name__", collector), type(exc).__name__)
            bucket["gaps"].append("logo_collection_incomplete" if collector is collect_logo else "website_collection_incomplete" if collector is collect_website else "dart_collection_incomplete")
        return bucket
    from functools import partial
    from . import snap
    saved = snap.load(company, year, quarter)
    tools, names, reused = [], [], []
    # DART has 300 s (150 s timed out on 2026-11-18 while OpenDART was slow).
    for collector, seconds, name in ((collect_logo,60,"logo"),(collect_website,240,"website"),(collect_dart,300,"dart")):
        provider = "dart" if collector is collect_dart else "website" if collector is collect_website else None
        if provider and not config["connectors"][provider]["enabled"]:
            continue
        names.append(name)
        if name in saved:
            reused.append(name)
            continue
        bucket = {"sources": [], "ir_materials": [], "logo": None, "gaps": [], "_logo_managed_separately": True}
        tools.append(Tool(name, partial(run_collector, collector, seconds, bucket), resource="browser" if name != "dart" else "dart"))
    buckets = await execute(tools, concurrency=3) if tools else {}
    snap.save(company, year, quarter, {tool.name: buckets[tool.name] for tool in tools})
    buckets.update({name: saved[name] for name in reused})
    result["collection_reuse"] = {"reused": reused, "collected": [tool.name for tool in tools]}
    for name in names:
        bucket = buckets[name]
        for key, value in bucket.items():
            if key.startswith("_") or value is None:
                continue
            if isinstance(value, list):
                result.setdefault(key, []).extend(value)
            else:
                result[key] = value
    # Preserve the old secondary-page logo recovery when the independent homepage pass failed.
    candidates = buckets.get("website", {}).get("_logo_candidates", [])
    if not result.get("logo") and candidates:
        from .logos import acquire
        async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
            await acquire(OfficialWeb(client), [(score, image, kind) for score, image, kind, _ in candidates],
                          homepage(company.get("homepage")), result)
    # Existing website/DART work is annotated, not fetched for a second time.
    extra = await collect_connectors(company, year, quarter, config=config, existing=result, cutoff=today().isoformat())
    original = {s["source_id"]: s for s in result["sources"]}
    for outcome in extra["results"]:
        for row in outcome["records"]:
            if row.get("legacy_source_id") in original:
                original[row["legacy_source_id"]].update({k: row[k] for k in ("provider", "tier", "tier_reason", "as_of", "identity", "legacy_source_id")})
            elif row["tier"] <= 2 and row["identity"] in {"verified", "industry"}:
                result["sources"].append(row)
    result["connector_results"] = extra
    result["connector_summary"] = [{"provider": r["provider"], "status": r["status"], "enabled": r["enabled"],
        "reason": r["reason"], "cost": r["cost"], "tiers": {str(t): sum(s["tier"] == t for s in r["records"]) for t in (1, 2, 3)}}
        for r in extra["results"]]
    if not result["sources"]:
        result["gaps"].append("source_collection_incomplete")
    result["gaps"] = list(dict.fromkeys(result["gaps"]))
    return result


async def discover_official_homepage(company, research, result):
    """Use a researched site only after original-page identity corroboration."""
    from connector.core import load_config
    if not load_config()["connectors"]["website"]["enabled"]:
        return company
    if homepage(company.get("homepage")): return company
    match = re.search(r"공식홈페이지\s*:\s*(https?://[^\s)\]>]+)", research.get("summary", ""))
    if not match: return company
    site = match[1].rstrip(".,*")
    if not any(same_site(c.get("url", ""), site) for c in research.get("citations", [])): return company
    if any(domain in host(site) for domain in ("nicebiz", "linkedin.com", "naver.com", "daum.net", "wikipedia", "marketbz")): return company
    try:
        verified = next((s for s in result["sources"] if same_site(s["page_url"], site) and
            (s.get("company_identity_verified") is True or company_identity_matches(company,s.get("text",""),s.get("title","")))), None)
        url = site
        confirmed = verified is not None
        if not confirmed:
            async with httpx.AsyncClient(timeout=8, follow_redirects=False, trust_env=False) as client:
                url, status, _, body = await OfficialWeb(client).fetch(site, site=site)
            if status != 200: return company
            soup = BeautifulSoup(body, "html.parser")
            title = soup_title(soup)
            text = clean(soup_main_text(soup), 32000)
            confirmed = company_identity_matches(company, identity_text(body), title)
            if not confirmed and len(text) < 500:
                from .browser import render_page
                rendered = await render_page(url)
                if not same_site(rendered["url"], site): return company
                text, title = clean(rendered["text"], 32000), rendered["title"]
                confirmed = company_identity_matches(company, text, title)
            if confirmed and len(text) >= 80:
                result["sources"].append({"source_id": f"research-{len(result['sources'])+1}",
                    "page_url":url,"title":title,"text":text,"kind":"official_website",
                    "report_year":None,"report_quarter":None})
        if not confirmed:
            result["gaps"].append("discovered_homepage_identity_unconfirmed"); return company
    except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
        result["gaps"].append("discovered_homepage_fetch_failed")
        return company
    result["discovered_homepage"] = {"url":url,"verification":"original_company_identity",
        "evidence_url":verified["page_url"] if verified else url}
    enriched = {**company, "homepage":url}
    for source in result["sources"]:
        if same_site(source["page_url"], site) and source.get("kind") in {"web_search_page", "cached_company_profile", "cached_company_source"}:
            source["kind"] = "cached_official_website" if source.get("cache_table") else "official_website"
    # Keep the verified identity and already collected originals on partial failure.
    if not result.get('logo'):
        from .logos import collect_logo
        try: await asyncio.wait_for(collect_logo(enriched,result),60)
        except (httpx.HTTPError,ValueError,OSError,asyncio.TimeoutError): result['gaps'].append('logo_collection_incomplete')
    try: await asyncio.wait_for(collect_website(enriched, result), 180)
    except (httpx.HTTPError,ValueError,OSError,asyncio.TimeoutError): result['gaps'].append('website_collection_incomplete')
    return enriched


async def collect_research_pages(company, research, result):
    """Fetch cited original pages before the synthesis treats research as fact."""
    from connector.core import load_config
    if not load_config()["connectors"]["website"]["enabled"]:
        result.setdefault("gaps", []).append("research_page_collection_disabled")
        return
    seen = {canonicalize_url(source["page_url"]) for source in result["sources"]}
    names = [canonical_company_name(company.get(key)) for key in ("name", "nameEn")]
    names = [name for name in names if len(name) >= 2]
    site = homepage(company.get("homepage"))
    outcomes = result.setdefault("research_page_results", [])
    async def run():
        async with httpx.AsyncClient(timeout=7, follow_redirects=False, trust_env=False) as client:
            web = OfficialWeb(client)
            document_attempts = 0
            candidates = [item for item in research.get("citations", []) if canonicalize_url(item["url"]) not in seen]
            # Identity-bearing contact/about pages must not fall behind generic news.
            match = re.search(r"공식홈페이지\s*:\s*(https?://[^\s)\]>]+)", research.get("summary", ""))
            candidate_site = site or (match[1].rstrip(".,*") if match else "")
            candidates.sort(key=lambda item: (not bool(DOWNLOAD_HINT.search(item["url"])), not same_site(item["url"], candidate_site),
                not bool(re.search(r"contact|about|company|inquire|life/|소개|약관", item["url"], re.I))))
            candidates = candidates[:16]
            for item in candidates:
                if canonicalize_url(item["url"]) in seen: continue
                outcome = {"url": item["url"]}
                outcomes.append(outcome)
                try:
                    is_pdf = bool(DOWNLOAD_HINT.search(item["url"]))
                    limit = MAX_FILE if is_pdf else MAX_HTML
                    resolved, status, headers, body = await web.fetch(item["url"], limit=limit)
                    if status != 200 or len(body) > limit:
                        outcome["status"] = "fetch_failed"
                        continue
                    media_type = headers.get("content-type", "").casefold()
                    if "pdf" in media_type or body.startswith(b"%PDF-"):
                        if document_attempts >= 16 or sum(bool(d.get("document_id")) for d in result.get("documents",[])) >= MAX_DOCUMENTS:
                            outcome["status"] = "document_limit"
                            continue
                        document_attempts += 1
                        title = clean(item.get("title") or unquote(urlsplit(resolved).path.rsplit('/',1)[-1]),300)
                        candidate = {"url":resolved,"title":title,"source_url":item["url"],"context":"",
                            "kind":document_kind(title,resolved),"discovery_method":"web_research"}
                        accepted = await append_pdf_sources(company,result,body,candidate,resolved,site)
                        outcome["status"] = "collected" if accepted else "document_unverified_or_duplicate"
                        seen.add(canonicalize_url(resolved))
                        continue
                    elif "html" in media_type:
                        soup = BeautifulSoup(body, "html.parser")
                        title = clean(soup_title(soup), 300)
                        text = clean(soup_main_text(soup), 16000)
                        if len(text) < 500 and same_site(resolved, candidate_site):
                            from .browser import render_page
                            try:
                                rendered = await render_page(resolved)
                                if not same_site(rendered["url"], resolved):
                                    outcome["status"] = "identity_unconfirmed"
                                    continue
                                if len(clean(rendered["text"],16000)) > len(text):
                                    text, title = clean(rendered["text"],16000), clean(rendered["title"],300)
                                    outcome["crawler"] = rendered["crawler"]
                            except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError):
                                outcome["browser_status"] = "unavailable"
                    else:
                        outcome["status"] = "unsupported_content"
                        continue
                    # External IR repositories and download pages work without a homepage.
                    _, links, _ = page_assets(BeautifulSoup(body,"html.parser"),resolved,resolved)
                    for candidate in links[:2]:
                        if document_attempts >= 16 or sum(bool(d.get("document_id")) for d in result.get("documents",[])) >= MAX_DOCUMENTS: break
                        if canonicalize_url(candidate["url"]) in seen: continue
                        document_attempts += 1
                        seen.add(canonicalize_url(candidate["url"]))
                        doc_outcome = {"url":candidate["url"],"source_url":resolved}
                        outcomes.append(doc_outcome)
                        try:
                            doc_url, code, _, pdf, candidate = await fetch_document(web,candidate,resolved)
                            if code != 200 or len(pdf)>MAX_FILE or not pdf.startswith(b"%PDF-"):
                                doc_outcome["status"] = "fetch_failed"; continue
                            candidate["discovery_method"] = "web_research_download_page"
                            accepted = await append_pdf_sources(company,result,pdf,candidate,doc_url,site)
                            doc_outcome["status"] = "collected" if accepted else "document_unverified_or_duplicate"
                        except (httpx.HTTPError,ValueError,OSError,asyncio.TimeoutError):
                            doc_outcome["status"] = "fetch_failed"
                    if len(text) < 80:
                        outcome["status"] = "empty_content"
                        continue
                    identity_verified = company_identity_matches(company, identity_text(body) if "html" in media_type else text, title) or company_identity_matches(company,text,title)
                    if not same_site(resolved, site) and not identity_verified and not any(name in canonical_company_name(text) for name in names):
                        outcome["status"] = "identity_unconfirmed"
                        continue
                    if canonicalize_url(resolved) in seen:
                        outcome["status"] = "duplicate_original"
                        continue
                    seen.add(canonicalize_url(resolved))
                    regulatory = host(resolved) in {"dart.fss.or.kr","opendart.fss.or.kr","kind.krx.co.kr"}
                    result["sources"].append({"source_id": f"research-{len(result['sources'])+1}", "page_url": resolved,
                        "title": title, "kind": "regulatory_filing" if regulatory else "official_website" if same_site(resolved, site) else "web_search_page",
                        "company_identity_verified":identity_verified,
                        "text": text, "report_year": None, "report_quarter": None})
                    outcome["status"] = "collected"
                except (httpx.HTTPError, ValueError, OSError, asyncio.TimeoutError) as exc:
                    outcome["status"] = "access_restricted" if isinstance(exc, ValueError) and str(exc).startswith("robots") else "fetch_failed"
                    continue
    try:
        await asyncio.wait_for(run(), 120)
    except asyncio.TimeoutError:
        result["gaps"].append("research_page_collection_incomplete")
