from .core import Unavailable, require
from .web_common import normalize


async def fetch(ctx, options, key, http):
    from digest.browser import collect_company_site
    require(ctx["company"].get("homepage"), "registered homepage required")
    existing = (ctx.get("existing") or {}).get("managed_site")
    payload = existing if existing is not None else await collect_company_site(ctx["company"])
    return normalize(ctx["company"], [{"url": page["url"], "title": page.get("title"),
                                      "markdown": page["text"]} for page in payload.get("pages", [])], "Firecrawl")
