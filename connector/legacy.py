"""Reuse Digest's bounded website and DART collectors."""
from .core import record


async def fetch(ctx, options, key, http):
    from digest import sources
    provider = options["collector"]
    existing = ctx.get("existing")
    if existing is None:
        existing = {"sources": [], "ir_materials": [], "gaps": [], "logo": None}
        if provider == "dart":
            await sources.collect_dart(ctx["company"], ctx["year"], ctx["quarter"], existing)
        else:
            await sources.collect_website(ctx["company"], existing)
    result = []
    for source in existing["sources"]:
        if source.get("source_id", "").startswith("dart") != (provider == "dart"):
            continue
        item = record(source.get("title", provider), source.get("page_url", ""), source.get("text", ""),
                      as_of=source.get("published_at") or source.get("report_year"),
                      identity="verified", quality="full_text", kind=source.get("kind", "official_website"))
        item["legacy_source_id"] = source["source_id"]
        result.append(item)
    return result
