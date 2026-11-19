"""Mandatory report rules checked in code (no model call).

Official product names must appear in both the first-screen summary and business cards.
If official product-page evidence cannot establish any required names, coverage is recorded as
unknown: there is nothing to verify or to correct, so it neither fails the report nor triggers a
retry. Company definitions must not lead with the registered industry label.
"""
from __future__ import annotations

import re
from urllib.parse import urlsplit

OFFICIAL_KINDS = {"official_website", "cached_official_website"}
# A product family must hold at least this share of the official page text.
MAIN_SHARE = 0.05
BRAND = re.compile(r"[A-Za-z][A-Za-z0-9]{2,}")


def brand_like(segment):
    """URL path segments that name a product (CATIA, TeamAgent), not a section (solution, cloud)."""
    return bool(BRAND.fullmatch(segment)) and sum(ch.isupper() for ch in segment) >= 2


def main_brands(sources):
    """Significant product families in official page order, with their text share."""
    pages = [s for s in sources if s.get("kind") in OFFICIAL_KINDS and s.get("page_url") and s.get("text")]
    total = sum(len(s["text"]) for s in pages)
    if not total:
        return []
    weight, first_seen = {}, {}
    for page_index, page in enumerate(pages):
        segments = [part for part in urlsplit(page["page_url"]).path.split("/") if part]
        for segment_index, segment in enumerate(segments):
            # The name must also be printed on the page itself, not only in the URL.
            if brand_like(segment) and segment.casefold() in page["text"].casefold():
                first_seen.setdefault(segment, (page_index, segment_index))
                weight[segment] = weight.get(segment, 0) + len(page["text"])
    ranked = sorted(weight.items(), key=lambda item: first_seen[item[0]])
    return [(name, round(size / total, 3)) for name, size in ranked if size / total >= MAIN_SHARE]


def brand_parents(sources):
    """Menu path above each product page name (siblings share a parent on the company site)."""
    parents = {}
    for page in sources:
        if page.get("kind") not in OFFICIAL_KINDS or not page.get("page_url"):
            continue
        segments = [part for part in urlsplit(page["page_url"]).path.split("/") if part]
        for index, segment in enumerate(segments):
            if brand_like(segment) and index:
                parents.setdefault(segment, set()).add("/".join(segments[:index]))
    return parents


def complete_lines(report, sources):
    """Add a missing main product to the card that already lists its menu siblings.

    Names come from the company's own pages; a product with no sibling on any card is left
    for the corrective synthesis instead of being placed by guess.
    """
    parents = brand_parents(sources)
    lines = [dict(line, keywords=list(line.get("keywords") or [])) for line in report.get("business_lines") or []]
    added = []
    for name in missing_main_lines({**report, "business_lines": lines}, sources):
        siblings = {other for other, paths in parents.items() if other != name and paths & parents.get(name, set())}
        for line in lines:
            text = " ".join([str(line.get("name") or ""), str(line.get("text") or ""), *map(str, line["keywords"])]).casefold()
            if any(sibling.casefold() in text for sibling in siblings):
                line["keywords"].append(name)
                added.append(name)
                break
    return ({**report, "business_lines": lines} if added else report), added


def line_text(report):
    return " ".join(" ".join([str(line.get("name") or ""), str(line.get("text") or ""), *map(str, line.get("keywords") or [])])
                    for line in report.get("business_lines") or [])


def missing_main_lines(report, sources):
    cards = line_text(report).casefold()
    return [name for name, _ in main_brands(sources) if name.casefold() not in cards]


def summary_text(report):
    """Visible first-screen copy: the headline and its key-point bullets."""
    values = [report.get("headline"), *(report.get("key_points") or [])]
    parts = []
    for value in values:
        if isinstance(value, dict):
            value = value.get("text")
        if isinstance(value, str) and value.strip():
            parts.append(value)
    return " ".join(parts)


def missing_summary_lines(report, sources):
    visible = summary_text(report).casefold()
    return [name for name, _ in main_brands(sources) if name.casefold() not in visible]


def disclosed_revenue_shares(sources, names):
    """Read explicit product-line shares from the newest filing source; never derive them."""
    kinds = {"regulatory_filing", "financial_statement", "issuer_ir_pdf"}
    filings = [s for s in sources if s.get("kind") in kinds and s.get("text")]
    filings.sort(key=lambda s: (int(s.get("report_year") or 0), int(s.get("report_quarter") or 0),
                                str(s.get("published_at") or "")), reverse=True)
    for source in filings:
        text = str(source["text"])
        shares = {}
        for name in names:
            for match in re.finditer(re.escape(name), text, re.I):
                start, end = max(0, match.start() - 120), min(len(text), match.end() + 100)
                context = text[start:end]
                if not re.search(r"매출|비중|sales|revenue", context, re.I):
                    continue
                pct = re.search(r"(?<![\d.])(100(?:\.0+)?|[1-9]?\d(?:\.\d+)?)\s*%", text[match.end():end])
                if pct:
                    value = float(pct.group(1))
                    if 0 <= value <= 100:
                        shares[name] = value
                        break
        if shares:
            return shares
    return {}


def business_line_order(report, names):
    """Product names in the visible business-card order, preserving keyword order."""
    found = []
    for line in report.get("business_lines") or []:
        content = " ".join([str(line.get("name") or ""), str(line.get("text") or ""),
                            *map(str, line.get("keywords") or [])]).casefold()
        positions = [(content.find(name.casefold()), index, name) for index, name in enumerate(names)
                     if name.casefold() in content]
        for _, _, name in sorted(positions):
            if name not in found:
                found.append(name)
    return found


def compact(text):
    return re.sub(r"[\s·,및()\-]", "", str(text or ""))


def industry_led(report, company):
    """True when the headline or first overview sentence is built on the registered industry name."""
    labels = [company.get(key) for key in ("ksicName", "industry")]
    cores = [compact(label)[:-1] if compact(label).endswith("업") else compact(label)
             for label in labels if label and str(label) != "None"]
    cores = [core[:8] for core in cores if len(core) >= 6]
    if not cores:
        return False
    overview = next((s for s in report.get("sections") or [] if s.get("topic") == "company_overview"), {})
    first = (overview.get("claims") or [{}])[0].get("text") if overview.get("claims") else ""
    texts = [compact((report.get("headline") or {}).get("text")), compact(first)]
    return any(core in text for core in cores for text in texts if text)


def expected_order(required_names, shares):
    """Disclosed filing revenue share first, then the official page order."""
    return sorted(required_names,
                  key=lambda name: (0, -shares[name]) if name in shares else (1, required_names.index(name)))


def check(report, sources, company):
    required = main_brands(sources)
    required_names = [name for name, _ in required]
    shares = disclosed_revenue_shares(sources, required_names)
    expected_order_names = expected_order(required_names, shares)
    cards = line_text(report).casefold()
    missing_cards = [name for name in required_names if name.casefold() not in cards]
    card_order = business_line_order(report, expected_order_names)
    expected_present_order = [name for name in expected_order_names if name.casefold() in cards]
    order_mismatch = card_order != expected_present_order
    summary = summary_text(report).casefold()
    missing_summary = [name for name in required_names if name.casefold() not in summary]
    unknown = not required_names
    led = industry_led(report, company)
    return {"main_brands": required, "required_main_lines": required_names,
            "disclosed_revenue_shares": shares,
            "ordering_basis": "filing_revenue_then_official_page_order" if shares else "official_page_order",
            "expected_business_line_order": expected_order_names, "business_line_order": card_order,
            "business_lines_out_of_order": order_mismatch,
            "missing_main_lines": missing_cards, "missing_business_lines": missing_cards,
            "missing_summary_lines": missing_summary, "coverage_unknown": unknown,
            "evidence_status": "unknown" if unknown else "verified",
            "industry_led_definition": led,
            "passed": not missing_cards and not missing_summary and not order_mismatch and not led}


def required_instruction(sources, company):
    """Rules stated before the first synthesis, so that the first draft can already pass."""
    required = [name for name, _ in main_brands(sources)]
    notes = []
    if required:
        order = expected_order(required, disclosed_revenue_shares(sources, required))
        notes.append("공식 홈페이지 제품 페이지에서 확인한 필수 제품군 " + ", ".join(required)
                     + "은 첫 화면 요약(headline 또는 key_points)과 business_lines 카드의 keywords에 모두 원문 표기 그대로 넣는다.")
        notes.append("사업 카드는 공시 매출 비중이 큰 제품군부터, 비중 자료가 없는 제품군은 회사 공식 페이지 순서로 배치한다. 이 자료 기준 순서: "
                     + ", ".join(order) + ".")
    notes.append("headline과 회사 개요 첫 문장은 등록 업종명으로 시작하지 않고, 회사가 홈페이지·공시 사업의 내용에서 스스로 밝힌 정의로 시작한다.")
    return "\n".join(notes)


def retry_instruction(result):
    notes = []
    if result.get("missing_summary_lines"):
        notes.append("공식 홈페이지 제품 페이지에서 확인한 필수 제품군 " + ", ".join(result["missing_summary_lines"])
                     + "이 첫 화면 요약에 없다. headline 또는 key_points에 원문 표기 그대로 포함한다.")
    missing_cards = result.get("missing_business_lines", result.get("missing_main_lines", []))
    if missing_cards:
        notes.append("공식 홈페이지 제품 페이지에서 확인한 필수 제품군 " + ", ".join(missing_cards)
                     + "이 business_lines 카드에 없다. 해당 사업 라인을 카드에 넣고, 원문 표기 그대로 keywords에 넣는다.")
    if result.get("business_lines_out_of_order"):
        notes.append("사업 카드를 공시 매출 비중이 큰 제품군부터 배치하고, 비중 자료가 없는 제품군은 회사 공식 페이지 순서로 배치한다.")
    if result["industry_led_definition"]:
        notes.append("headline과 회사 개요 첫 문장이 등록 업종명으로 회사를 정의했다. 회사가 홈페이지·공시 사업의 내용에서 스스로 밝힌 정의로 다시 쓴다.")
    return "\n".join(notes)
