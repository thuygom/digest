"""Read public company evidence already collected into this server's AI RDB."""
from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from .support import database_url, company_search_name, canonical_company_name, canonicalize_url
from .sources import same_site, clean
from .storage import load_cached

TABLES = ("enterprise_items", "company_homepage_items", "crawl_items")
TEXT_FIELDS = ("title", "snippet", "description", "text", "markdown", "content", "text_preview", "article_text_preview")


def load_reviewed_sources(conn, company):
    """Read exact-identifier facts; macro statistics never become company facts."""
    number = re.sub(r"\D", "", str(company.get("bizNo") or ""))
    if len(number) != 10:
        return []
    if not conn.execute("SELECT to_regclass('digest.company_evidence')").fetchone()[0]:
        return []
    rows = conn.execute("""SELECT provider,source_url,as_of_raw,coalesce(payload_toon,payload_json::text),collected_at,tier
        FROM digest.company_evidence
        WHERE subject_key=%s AND tier IN (1,2) AND review_version='company_evidence/v1'
          AND as_of <= (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date
          AND as_of >= make_date(EXTRACT(YEAR FROM CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::int - 2, 1, 1)
        ORDER BY as_of DESC,collected_at DESC,record_key LIMIT 5000""", ("bizno:" + number,)).fetchall()
    grouped = {}
    for provider, url, period, payload, collected, tier in rows:
        payload = load_cached(payload)
        key = (provider, url, period)
        group = grouped.setdefault(key, {"texts": [], "tier": tier, "collected": collected})
        text = public_text(payload)
        if text and text not in group["texts"]:
            group["texts"].append(text)
    sources = []
    for (provider, url, period), group in grouped.items():
        sources.append({"source_id": "reviewed-" + str(len(sources) + 1), "page_url": url,
            "title": f"{provider} {period}",
            # Preserve record boundaries so an old comparison row can be
            # removed without discarding the other accounts in this filing.
            "text": (f"출처: {provider}; 자료 기준기간: {period}\n" + "\n".join(group["texts"]))[:24000],
            "kind": "financial_statement" if provider == "dart_financial" else "reviewed_company_facts",
            "provider": provider, "cache_table": "company_evidence",
            "stored_at": group["collected"].isoformat(), "as_of": period, "tier": group["tier"],
            "report_year": None, "report_quarter": None})
    return sources


def public_text(record):
    # Never serialize raw_payload_json: it can contain request/person/account data.
    parts = [str(record[k]) for k in TEXT_FIELDS if isinstance(record.get(k), str)]
    raw = record.get("raw_payload_json")
    if isinstance(raw, dict):
        parts.extend(str(raw[k]) for k in TEXT_FIELDS if isinstance(raw.get(k), str))
    return clean("\n".join(dict.fromkeys(parts)), 24000)


def load_cached_sources(company):
    import psycopg
    from psycopg import sql
    names = [company_search_name(company.get(k)) for k in ("name", "nameEn")]
    names = [n for n in names if len(n) >= 2]
    if not names or not database_url(): return [], {"status": "empty", "tables": {}}
    sources, seen = [], set()
    inventory = {"status": "ok", "tables": {}}
    with psycopg.connect(database_url(), connect_timeout=3, options="-c statement_timeout=5000") as conn:
        reviewed = load_reviewed_sources(conn, company)
        sources.extend(reviewed)
        inventory["tables"]["company_evidence"] = {"accepted_public_sources": len(reviewed)}
        for table in TABLES:
            predicates = sql.SQL(" OR ").join(sql.SQL("strpos(lower(coalesce(payload_toon,payload_json::text)),lower(%s))>0") for _ in names)
            try:
                rows = conn.execute(sql.SQL("SELECT link,coalesce(payload_toon,payload_json::text),created_at FROM websearchagent.{} WHERE ").format(
                    sql.Identifier(table)) + predicates + sql.SQL(" ORDER BY updated_at DESC LIMIT 60"), names).fetchall()
            except psycopg.errors.UndefinedTable:  # the collector that fills this cache is not installed
                conn.rollback()
                continue
            accepted = 0
            for url, payload, stored_at in rows:
                record = load_cached(payload)
                parsed = urlsplit(url)
                if parsed.scheme not in {"http", "https"} or not parsed.hostname: continue
                # Person profiles and personal social posts are not company evidence.
                if "linkedin.com" in parsed.hostname and not parsed.path.startswith("/company/"): continue
                if record.get("news_quality") or record.get("article_url"):
                    continue  # Company news is consumed only from its approved result cache.
                text = public_text(record)
                identity = any(canonical_company_name(n) in canonical_company_name(text) for n in names)
                official = same_site(url, company.get("homepage") or "")
                if table == "crawl_items" and not official: continue
                if len(text) < 80 or not (identity or official): continue
                link = canonicalize_url(url)
                if link in seen: continue
                seen.add(link)
                kind = "cached_official_website" if official else "cached_company_profile" if table == "enterprise_items" else "cached_company_source"
                source = {"source_id": "cache-" + str(len(sources)+1), "page_url": url,
                          "title": clean(record.get("title") or parsed.hostname, 300), "text": text, "kind": kind,
                          "cache_table": table, "stored_at": stored_at.isoformat(),
                          "report_year": None, "report_quarter": None}
                sources.append(source); accepted += 1
            inventory["tables"][table] = {"matched_rows": len(rows), "accepted_public_sources": accepted}
    # Prefer official content and structured/enterprise collection to generic snippets.
    sources.sort(key=lambda s: (s["cache_table"] != "company_evidence", s["kind"] != "cached_official_website", s["cache_table"] != "enterprise_items", -len(s["text"])))
    return sources[:40], inventory
