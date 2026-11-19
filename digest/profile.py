"""Deterministic report type: company size x data character x data volume."""
from __future__ import annotations

import os
import re

from .metrics import series_count

TEXT_KINDS = {"official_website", "cached_official_website", "stored_news", "web_search_page", "cached_company_source",
              "cached_company_profile", "company_brochure", "product_document", "issuer_ir_pdf", "regulatory_filing"}


def setting(name, default):
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return float(default)


def employees(value):
    match = re.search(r"\d[\d,]*", str(value or ""))
    return int(match[0].replace(",", "")) if match else None


def data_profile(company, sources, metrics):
    revenue_floor = setting("DIGEST_LARGE_REVENUE_KRW", 100_000_000_000)
    staff_floor = setting("DIGEST_LARGE_EMPLOYEES", 300)
    annual = (metrics or {}).get("annual") or {}
    revenue = next((v for v in reversed(annual.get("series", {}).get("revenue", [])) if v is not None), None)
    staff = employees(company.get("employeeCount"))
    basis = []
    if revenue is not None and revenue >= revenue_floor: basis.append("revenue")
    if staff is not None and staff >= staff_floor: basis.append("employees")
    if company.get("companySize") == "대기업": basis.append("registered_size")
    # Stored article snippets run ~110-150 characters; twenty of them already support a full report.
    texts = [s for s in sources if s.get("kind") in TEXT_KINDS and len(s.get("text") or "") >= 80]
    characters = sum(len(s["text"]) for s in texts)
    series = series_count(metrics or {})
    quantitative = series >= int(setting("DIGEST_QUANT_MIN_SERIES", 3))
    rich = len(texts) >= int(setting("DIGEST_RICH_MIN_SOURCES", 10)) or characters >= setting("DIGEST_RICH_MIN_CHARACTERS", 30000)
    return {"size_tier": "large" if basis else "small", "size_basis": basis or ["no_large_signal"],
            "data_mode": "quantitative" if quantitative else "qualitative",
            "volume": "rich" if rich or quantitative else "sparse",
            "signals": {"revenue_krw": revenue, "employees": staff, "registered_size": company.get("companySize"),
                        "metric_series": series, "text_sources": len(texts), "text_characters": characters}}


def label(profile):
    return " · ".join(({"large": "대형", "small": "소형"}[profile["size_tier"]],
                       {"quantitative": "정량", "qualitative": "정성"}[profile["data_mode"]],
                       {"rich": "풍부", "sparse": "희소"}[profile["volume"]]))
