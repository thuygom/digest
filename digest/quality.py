"""Executable publication criteria, independent of a model's self-rating."""
from .tool_runtime import instrument
from urllib.parse import urlsplit
import re

PIPELINE_REVISION = "adaptive-v8-managed-tools"
CORE_TOPICS = {"company_overview", "products_services", "business_model"}
PRIMARY_KINDS = {"official_website", "issuer_ir_pdf", "regulatory_filing", "financial_statement", "cached_official_website"}


# Two different things the model may write. A dispute over which company the evidence is about makes the whole
# analysis unusable. A note that some data is missing is an honest hedge: only that sentence is removed.
IDENTITY_DISPUTE = re.compile(r"동일\s*(?:기업|법인|회사).*?(?:확인.*?없|불명)")
MISSING_DATA_NOTE = re.compile(r"확인(?:할|된)\s*(?:수\s*없|자료.*?없)|미확인\s*항목")
_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+")


def _without_notes(text):
    kept = [part for part in _SENTENCE_END.split(str(text or "").strip())
            if IDENTITY_DISPUTE.search(part) or not MISSING_DATA_NOTE.search(part)]
    return " ".join(kept).strip()


def drop_missing_data_notes(report):
    """The report without its missing-data sentences; claims and summary items left empty disappear with them."""
    def trim(item):
        text = _without_notes(item.get("text"))
        return {**item, "text": text} if text else None
    result = dict(report)
    sections = []
    for section in report.get("sections") or []:
        claims = [c for c in (trim(claim) for claim in section.get("claims") or []) if c]
        if claims:
            sections.append({**section, "claims": claims})
    result["sections"] = sections
    for key in ("key_points", "insights", "business_lines"):
        if isinstance(report.get(key), list):
            result[key] = [c for c in (trim(item) for item in report[key] if isinstance(item, dict)) if c]
    if isinstance(report.get("headline"), dict):
        result["headline"] = trim(report["headline"])
    return result


@instrument("report.quality", resource="io")
def assess(value):
    report = value.get("report", {})
    sections = [s for s in report.get("sections", []) if s.get("claims")]
    claims = [c for s in sections for c in s["claims"]]
    body = "\n".join(c.get("text", "") for c in claims)
    references = {e.get("source_url") for c in claims for e in c.get("evidence", []) if e.get("source_url")}
    source_urls = {s.get("page_url") for s in value.get("sources", [])}
    primary = {s.get("page_url") for s in value.get("sources", []) if s.get("kind") in PRIMARY_KINDS
               or (s.get("kind") in {"company_brochure", "product_document"} and s.get("publisher_verified") is True)}
    reasons, depth_gaps = [], []
    if not CORE_TOPICS.issubset({s.get("topic") for s in sections}): depth_gaps.append("core_business_coverage_missing")
    if len(sections) < 4: depth_gaps.append("too_few_substantive_sections")
    if len(claims) < 10: depth_gaps.append("too_few_supported_claims")
    if len(body) < 1200: depth_gaps.append("insufficient_analysis_depth")
    if len(references) < 3: depth_gaps.append("too_few_cited_originals")
    if not body.strip(): reasons.append("no_supported_claims")
    if references - source_urls: reasons.append("unknown_cited_sources")
    if IDENTITY_DISPUTE.search(body):
        reasons.append("unverified_identity_or_missing_data_in_body")
    identity_notes = re.sub(r"[*`]", "", value.get("web_research", {}).get("summary", ""))
    registered_only = bool(claims) and all(e.get("source_url") == "urn:digest:company-context" for c in claims for e in c.get("evidence",[]))
    if not registered_only and re.search(r"(?:법인|사업자)[^\n.!?]{0,100}동일성[^\n.!?]{0,100}(?:확인되지\s*않|확정하지\s*못|확인된\s*것은\s*아)", identity_notes):
        reasons.append("company_identity_unconfirmed")
    if any(not c.get("evidence") or not any(e.get("source_url") for e in c["evidence"]) for c in claims): reasons.append("unreferenced_claim")
    rules = value.get("report_rules") or {}
    if rules and rules.get("passed") is False and report.get("method") != "registered_company_facts":
        reasons.append("mandatory_report_rules")
    return {"version": PIPELINE_REVISION, "passed": not reasons, "reasons": reasons,
            "report_format":"brief" if depth_gaps else "full", "depth_gaps":depth_gaps,
            "metrics": {"sections": len(sections), "supported_claims": len(claims), "body_characters": len(body),
                        "cited_originals": len(references), "primary_originals": len(references.intersection(primary)),
                        "source_domains": len({urlsplit(u).hostname for u in references if urlsplit(u).hostname})}}
