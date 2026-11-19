"""Calendar-year evidence boundary for company reports."""
from __future__ import annotations

import calendar
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
import json
import re

from connector.core import parse_date

KST = timezone(timedelta(hours=9))
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?=\s*(?:년|[./-]\d{1,2}\b|[Qq][1-4]|상반기|하반기|[1-4]분기))")
_PREFIX_YEAR = re.compile(r"(?<![A-Za-z0-9])(?:FY|[1-4]Q)\s*((?:19|20)\d{2})(?!\d)", re.I)
_BARE_YEAR = re.compile(r"(?<![A-Za-z0-9])((?:19|20)\d{2})(?![A-Za-z0-9]|\s*(?:원|억|만|명|개|건|대|%))")
_RELATIVE = re.compile(r"(?<!\d)(\d+)\s*년\s*(?:전|이전)")


def today():
    return datetime.now(KST).date()


def start(reference):
    return date(reference.year - 2, 1, 1)


def current_policy(value):
    from .quality import PIPELINE_REVISION
    reference = today()
    year = value.get("report_year") if isinstance(value, dict) else None
    window = value.get("evidence_window") if isinstance(value, dict) else None
    return (isinstance(year, int) and not isinstance(year, bool)
            and start(reference).year <= year <= reference.year
            and value.get("pipeline_revision") == PIPELINE_REVISION
            and isinstance(window, dict) and window.get("start") == start(reference).isoformat())


def in_window(value, reference):
    parsed = parse_date(value)
    return parsed is not None and start(reference) <= parsed <= reference


def has_outdated_year(text, reference, *, bare=False):
    pattern = _BARE_YEAR if bare else _YEAR
    return any(not start(reference).year <= int(match[1]) <= reference.year for match in pattern.finditer(str(text or ""))) \
        or any(not start(reference).year <= int(match[1]) <= reference.year for match in _PREFIX_YEAR.finditer(str(text or ""))) \
        or any(int(match[1]) >= 3 for match in _RELATIVE.finditer(str(text or "")))


def recent_text(text, reference, *, bare=False):
    # Omit whole dated sentences/rows; deleting only the year leaves its old
    # fact or amount available for the model to misattribute to the present.
    return "\n".join(part for part in re.split(r"(?<=[.!?。！？])\s+|\n+", str(text or ""))
                    if part.strip() and not has_outdated_year(part, reference, bare=bare)).strip()


def recent_article(article, reference):
    if not isinstance(article, dict) or not in_window(article.get("published_at"), reference):
        return None
    article = dict(article)
    for field in ("title", "snippet", "article_text_preview"):
        if field in article:
            article[field] = recent_text(article[field], reference, bare=True)
    return article if article.get("title") else None


def recent_company(company, reference):
    result = dict(company)
    if result.get("foundedDate") and not in_window(result["foundedDate"], reference):
        result.pop("foundedDate")
    if "employeeCount" in result and not in_window(result.get("employeeCountAsOf"), reference):
        result.pop("employeeCount")
        result.pop("employeeCountAsOf", None)
    records = result.get("publicRecords")
    if isinstance(records, dict):
        kept = {}
        tax = records.get("taxStatus")
        if isinstance(tax, dict) and in_window(str(tax.get("collectedAt") or "")[:10], reference):
            kept["taxStatus"] = tax
        nps = records.get("npsEmployees")
        if isinstance(nps, dict) and in_window(f"{nps.get('month')}-01", reference):
            history = [item for item in nps.get("history") or []
                       if isinstance(item, dict) and in_window(f"{item.get('month')}-01", reference)]
            kept["npsEmployees"] = {**nps, "history": history}
        if kept:
            result["publicRecords"] = kept
        else:
            result.pop("publicRecords")
    for field in ("industry", "ksicName", "mainProducts", "ceo", "companySize", "employeeCount", "address"):
        if isinstance(result.get(field), str):
            result[field] = recent_text(result[field], reference, bare=True)
        elif isinstance(result.get(field), list):
            result[field] = [value for item in result[field] if isinstance(item, str) and (value := recent_text(item, reference, bare=True))]
    return result


def recent_source(source, reference):
    source = dict(source)
    year = source.get("report_year")
    if year is not None and (isinstance(year, bool) or not str(year).isdigit()
                             or not start(reference).year <= int(year) <= reference.year):
        return None
    dates = [source[k] for k in ("as_of", "published_at") if source.get(k)]
    if dates and any(not in_window(value, reference) for value in dates):
        return None
    if year is None and not dates and source.get("kind") not in {"official_website", "company_context"}:
        return None
    if has_outdated_year(source.get("title"), reference, bare=True):
        return None
    text = str(source.get("text") or "")
    period_year = int(year) if year is not None else (parse_date(source.get("as_of")) or reference).year
    if source.get("kind") == "financial_statement":
        prefixes = []
        if period_year - 2 < start(reference).year: prefixes.append("bfefrmtrm")
        if period_year - 1 < start(reference).year: prefixes.append("frmtrm")
        for prefix in prefixes:
            text = re.sub(r"\b" + prefix + r"_[A-Za-z_]+\s*:\s*.*?(?=\s+[A-Za-z_][A-Za-z_0-9]*\s*:|\s*\||$)", "", text)
    source["text"] = recent_text(text, reference, bare=True)
    return source if source["text"] else None


def recent_metrics(metrics, reference):
    result = deepcopy(metrics or {})
    for key, block in list(result.items()):
        periods = block.get("periods") or []
        def allowed_period(period):
            match = re.search(r"(?<!\d)(20\d{2})(?!\d)", str(period))
            if not match:
                return False
            year = int(match[1])
            month = 6 if "상반기" in str(period) else 3 if "1분기" in str(period) else 9 if "3분기" in str(period) else 12
            return start(reference) <= date(year, month, calendar.monthrange(year, month)[1]) <= reference
        keep = [i for i, period in enumerate(periods) if allowed_period(period)]
        if not keep:
            result.pop(key)
            continue
        block["periods"] = [periods[i] for i in keep]
        for field in ("series", "raw"):
            for name, values in (block.get(field) or {}).items():
                block[field][name] = [values[i] if i < len(values) else None for i in keep]
    return result


def recent_documents(documents, reference):
    result = []
    for document in documents or []:
        year = document.get("report_year")
        if not isinstance(year, int) or isinstance(year, bool) or not start(reference).year <= year <= reference.year:
            continue
        # IR material and periodic filings (3 years) always carry history (연혁, prior-year columns); their period
        # decides. Their text reaches the model only through recent_source, which drops outdated sentences.
        if document.get("document_kind") == "issuer_ir_pdf":
            result.append(document)
        # Other documents contain full pages/tables, not just the selected excerpts.
        elif not has_outdated_year(json.dumps(document, ensure_ascii=False), reference, bare=True):
            result.append(document)
    return result
