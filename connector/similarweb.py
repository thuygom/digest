"""Estimated website visits; not company revenue or audited activity."""
from urllib.parse import quote
from digest.sources import host
from .core import Unavailable, record, require


async def fetch(ctx, options, key, http):
    domain = require(host(ctx["company"].get("homepage")), "registered homepage required")
    url = "https://api.similarweb.com/v1/website/" + quote(domain, safe="") + "/total-traffic-and-engagement/visits"
    payload = await http.get(url, params={"api_key": key, "start_date": options.get("start", f"{ctx['year']}-01"),
        "end_date": options.get("end", ctx["period_end"][:7]), "country": options.get("country", "world"),
        "granularity": "monthly", "format": "json", "main_domain_only": "false"})
    if payload.get("meta", {}).get("status", "Success") != "Success":
        raise Unavailable("upstream_error", "Similarweb status not Success")
    return [record("Similarweb 추정 웹 방문", "https://" + domain + "/",
                   f"등록 홈페이지: {domain}\n기준월: {row.get('date')}\n추정 웹 방문 수: {row.get('visits')} (매출 아님)",
                   as_of=row.get("date"), identity="verified", data={"scope": "website_estimate", **row}) for row in payload.get("visits", [])]
