"""Content model for the responsive report design: stored result -> JSON that `design.render` draws.

Everything that already exists in the validated result is mapped without a model call (cover,
identity table, cards, charts, tables, ratios, prose). Only diagram data needs a model call, as
structured text (no image generation): `diagrams()` asks for steps / inputs / outputs / rings and
keeps a diagram only when it carries a quote copied from a supplied source.
"""
from __future__ import annotations

import asyncio
import json
import os
import re

import httpx

from . import dsnres
from .budget import usage_usd
from .public import partner_article
from .sources import clean
from .support import (extract_response_text, llm_usage_headers, openai_responses_url, parse_json_object,
                      post_once_more, secret_for_env)

# Sources that are shown as citations. Articles and web research are used but never named.
CITABLE = {"official_website", "cached_official_website", "financial_statement", "regulatory_filing",
           "issuer_ir_pdf", "public_record", "company_context"}
KINDS = ("flow", "ladder", "band", "scope", "aps", "twin", "venn")
SECTIONS = ("identity", "business", "recent", "similar", "outlook")
RAW_AMOUNT = re.compile(r"\d{1,3}(?:,\d{3}){3,}\s*원|\d{11,}\s*(?:KRW|원)?")
TOPIC_TO_SLOT = {"company_overview": "identity", "products_services": "business", "business_model": "business",
                 "news_highlights": "recent", "quarter_changes": "recent", "financial_position": "scale",
                 "risks": "stability", "competitive_position": "similar", "strategy": "outlook"}


def _won(value):
    """Amount in won -> '437.5억원' / '97.1조원'."""
    value = float(value)
    if abs(value) >= 1e12:
        return f"{value / 1e12:,.1f}", "조원"
    return f"{value / 1e8:,.1f}", "억원"


def _bizno(value):
    digits = re.sub(r"\D", "", str(value or ""))
    return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}" if len(digits) == 10 else str(value or "")


# A source row links to its original only for the public registries and the subject's own site.
LINK_HOSTS = {"dart": ("dart.fss.or.kr",), "dart_staff": ("dart.fss.or.kr",), "fsc_finance": ("data.go.kr",),
              "nps": ("data.go.kr",), "nps_branches": ("data.go.kr",), "nts": ("data.go.kr",)}


def source_link(source):
    """True when the shown source may carry a link: a disclosure, a public data set or the official site."""
    from urllib.parse import urlsplit
    parts = urlsplit(str(source.get("page_url") or ""))
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    if source.get("kind") in ("official_website", "cached_official_website") or partner_article(source):
        return True
    return any(host == d or host.endswith("." + d) for d in LINK_HOSTS.get(source.get("provider"), ()))


def _cites(evidence, by_id):
    """Source keys for the shown citations of one claim (articles excluded)."""
    out = []
    for ref in evidence or []:
        source = by_id.get(ref.get("source_id"))
        if source and (source.get("kind") in CITABLE or partner_article(source)) and source["source_id"] not in out:
            out.append(source["source_id"])
    return out


def _prose(claims, by_id):
    return [{"text": c["text"], "cite": _cites(c.get("evidence"), by_id)} for c in claims or [] if c.get("text")]


def representative(result):
    """The representative director from the filing's officer table, else the registered representative."""
    for row in (((result.get("dart_plus") or {}).get("governance") or {}).get("executives") or []):
        if "대표이사" in str(row.get("position") or "") and row.get("name"):
            return row["name"]
    return (result.get("company") or {}).get("ceo") or None


def _ok_amount(value):
    return f"{value / 1e8:,.1f}억원" if value is not None else "-"


def governance_section(result):
    """Shareholders, officers and holdings exactly as filed (OpenDART tables); nothing is inferred."""
    data = ((result.get("dart_plus") or {}).get("governance")) or {}
    if not data:
        return None
    note = f"{data.get('report', '')} · 기준 {data.get('as_of', '')}".strip(" ·")
    kv, lines = [], []
    holders = data.get("holders") or []
    if holders:
        top = holders[0]
        kv.append(["최대주주", top["name"], f"{top['relation']} · 지분율 {top['ratio']}% · {note}" if top.get("ratio") else note])
        ratios = [float(h["ratio"]) for h in holders if h.get("ratio") not in (None, "")]
        if len(ratios) >= 2:
            kv.append(["최대주주·특수관계인 합계", f"{sum(ratios):.2f}%", "공시 표의 지분율을 더한 값(의결권 있는 주식)"])
    for row in (data.get("executives") or [])[:10]:
        who = f"{row['name']} · {row['position']}".strip(" ·")
        extra = " · ".join(x for x in (row.get("registered"), row.get("fulltime")) if x)
        duty = f" — {row['duty']}" if row.get("duty") else ""
        lines.append(f"임원 | {who}" + (f" ({extra})" if extra else "") + duty)
    for row in (data.get("investments") or [])[:8]:
        ratio = f"지분율 {row['ratio']}%, " if row.get("ratio") else ""
        lines.append(f"출자 | {row['name']} — {ratio}장부금액 {_ok_amount(row.get('book_value'))}")
    return {"kv": kv, "list": lines} if kv or lines else None


def stability_checks(result):
    rows = []
    audit = [a for a in (((result.get("dart_plus") or {}).get("governance")) or {}).get("audit") or []
             if a.get("opinion") and a["opinion"] != "-"]  # a half-year review carries no audit opinion
    if audit:
        latest = audit[0]
        rows.append(["감사의견", f"{latest['opinion']} ({latest['auditor']}, {latest['period'].splitlines()[0]})"])
        if latest.get("key_matter") and latest["key_matter"] not in ("-", "해당사항 없음"):
            rows.append(["핵심감사사항", latest["key_matter"]])
    for source in result.get("sources") or []:
        data = source.get("data") or {}
        if source.get("provider") == "nts" and data.get("b_stt"):
            rows.append(["사업자 상태(국세청)", f"{data['b_stt']} · {str(source.get('as_of') or '')[:10]} 조회"])
            break
    return rows


def merge_insight(model, insight=None, peers=None):
    """Attach the meeting reading and the similar companies built by `insight.build` / `peers.build`."""
    if insight:
        from .insight import KIND_LABEL
        model["sections"]["insight"] = {
            "summary": insight["summary"],
            "points": [{"kind": KIND_LABEL[p["kind"]], "text": p["text"], "ask": p["ask"]} for p in insight["points"]],
            "indicators": [[f["label"], f["value"], f["basis"]] for f in insight["indicators"]]}
    if peers:
        model["sections"].setdefault("similar", {})["peers"] = peers
    return model


def merge_trends(model, trends=None):
    """Attach industry trend articles supplied by a caller. Its own section, apart from similar companies."""
    if trends and trends.get("news"):
        model["sections"]["trends"] = {"news": trends["news"], "sections": trends.get("sections") or []}
    return model


def deterministic(result, logo_data_uri=None):
    """Everything that needs no model call. Returns a content model without diagrams."""
    company, report = result.get("company") or {}, result.get("report") or {}
    by_id = {s["source_id"]: s for s in result.get("sources") or []}
    sections = {}
    metrics = ((result.get("metrics") or {}).get("annual") or {})
    series, periods = metrics.get("series") or {}, metrics.get("periods") or []
    year = f"{metrics.get('business_year')}년" if metrics.get("business_year") else ""

    # -- cover -----------------------------------------------------------------------------------
    headline = report.get("headline") or {}
    summary = {"lede": {"text": headline.get("text", ""), "cite": _cites(headline.get("evidence"), by_id)},
               "points": [k["text"] for k in (report.get("key_points") or [])[:3] if k.get("text")], "kpi": []}
    rev = (series.get("revenue") or [None])[-1]
    opi = (series.get("operating_income") or [None])[-1]
    liab = (series.get("liabilities") or [None])[-1]
    eq = (series.get("equity") or [None])[-1]
    if rev:
        value, unit = _won(rev)
        summary["kpi"].append({"label": "매출액", "when": year, "value": value + unit, "tag": "공시 원문"})
        if opi is not None:
            summary["kpi"].append({"label": "영업이익률", "when": year, "value": f"{opi / rev * 100:.1f}%", "tag": "공시 수치로 계산"})
    if liab is not None and eq:
        summary["kpi"].append({"label": "부채비율", "when": year, "value": f"{liab / eq * 100:.1f}%", "tag": "공시 수치로 계산"})
    nps = ((company.get("publicRecords") or {}).get("npsEmployees")) or {}
    if company.get("employeeCount") or nps.get("count"):
        summary["kpi"].append({"label": "인원", "when": (nps.get("month") or str(company.get("employeeCountAsOf") or "")[:7]),
                               "value": f"{company.get('employeeCount') or nps.get('count')}명", "tag": "국민연금 사업장 기준"})
    sections["summary"] = summary

    # -- identity --------------------------------------------------------------------------------
    kv = [["법인명", company.get("name")], ["대표자", company.get("ceo")], ["사업자번호", _bizno(company.get("bizNo"))],
          ["업종", company.get("industry") or company.get("ksicName")],
          ["시장·규모", " · ".join(x for x in (company.get("market"), company.get("companySize")) if x)],
          ["본사", company.get("address")], ["홈페이지", company.get("homepage")]]
    if company.get("employeeCount") or nps.get("count"):
        kv.append(["임직원 수", f"{company.get('employeeCount') or nps.get('count')}명",
                   f"{nps.get('source', '국민연금')} · {nps.get('month') or ''}".strip(" ·")])
    tax = (company.get("publicRecords") or {}).get("taxStatus") or {}
    if tax.get("value"):
        kv.append(["사업자 상태", tax["value"], f"{tax.get('source', '')} · {tax.get('collectedAt', '')} 조회".strip(" ·")])
    sections["identity"] = {"kv": [row for row in kv if row[1]]}

    # -- prose by slot ---------------------------------------------------------------------------
    prose = {}
    for section in report.get("sections") or []:
        slot = TOPIC_TO_SLOT.get(section.get("topic"))
        if slot:
            prose.setdefault(slot, []).extend(_prose(section.get("claims"), by_id))
    for slot in ("identity", "recent", "similar", "outlook"):
        if prose.get(slot):
            sections.setdefault(slot, {})["prose"] = prose[slot]
    lines = report.get("business_lines") or []
    sections["business"] = {
        "cards": [{"name": l["name"], "text": l["text"], "items": " · ".join(l.get("keywords") or []),
                   "cite": _cites(l.get("evidence"), by_id)} for l in lines[:4]],
        "prose": prose.get("business", [])}
    if not sections["business"]["cards"] and not sections["business"]["prose"]:
        sections.pop("business")

    # -- numbers ---------------------------------------------------------------------------------
    if series.get("revenue"):
        div = 1e12 if max(abs(v) for v in series["revenue"]) >= 1e12 else 1e8
        unit = "조원" if div == 1e12 else "억원"
        conv = lambda key: [round((v or 0) / div, 1) for v in series.get(key) or []]
        charts = [{"type": "bar", "title": "매출액 추이", "unit": unit, "years": periods, "series": [{"name": "매출액", "values": conv("revenue")}]}]
        if series.get("operating_income") and series.get("net_income"):
            charts.append({"type": "group", "title": "영업이익·당기순이익", "unit": unit, "years": periods,
                           "series": [{"name": "영업이익", "values": conv("operating_income")}, {"name": "당기순이익", "values": conv("net_income")}]})
        names = [("매출액", "revenue"), ("영업이익", "operating_income"), ("당기순이익", "net_income"),
                 ("자산총계", "assets"), ("부채총계", "liabilities"), ("자본총계", "equity")]
        dart = metrics.get("source_id")
        scale = {"charts": charts, "table": {"title": "재무 요약", "unit": "억 원", "years": periods,
                 "cite": [dart] if dart in by_id and by_id[dart].get("kind") in CITABLE else [],
                 "note": f"{year} {'감사보고서 별도' if metrics.get('basis') == 'OFS' else '연결'} 재무제표 기준 · 원 단위를 억 원으로 반올림",
                 "rows": [[label, *series[key]] for label, key in names if series.get(key)]}}
        interim = (result.get("metrics") or {}).get("interim") or {}
        i_series, i_periods = interim.get("series") or {}, interim.get("periods") or []
        i_rows = [[label, *i_series[key]] for label, key in names if i_series.get(key) and len(i_series[key]) == len(i_periods)]
        if i_rows and len(i_periods) >= 2:
            i_source = interim.get("source_id")
            scale["table_interim"] = {"title": "분기 재무 요약", "unit": "억 원", "years": i_periods,
                                      "cite": [i_source] if i_source in by_id and by_id[i_source].get("kind") in CITABLE else [],
                                      "note": "분기보고서 주요계정 기준 · 원 단위를 억 원으로 반올림", "rows": i_rows}
        # Sentences that only restate a raw won amount repeat the tables; the qualitative ones stay.
        keep = [p for p in prose.get("scale") or [] if not RAW_AMOUNT.search(p.get("text") or "")]
        if keep:
            scale["prose"] = keep
        sections["scale"] = scale
    if series.get("liabilities") and series.get("equity"):
        stack = {"type": "stack", "title": "자산 구성 (부채·자본)", "unit": "억원", "years": periods,
                 "series": [{"name": "부채총계", "values": [round(v / 1e8, 1) for v in series["liabilities"]]},
                            {"name": "자본총계", "values": [round(v / 1e8, 1) for v in series["equity"]]}]}
        ratio = {"title": "부채비율을 비례로", "debt": series["liabilities"][-1], "equity": series["equity"][-1], "year": year, "cite": []}
        # size, profit, asset composition and leverage read as one financial picture, in one section
        merged = sections.setdefault("scale", {})
        merged.setdefault("charts", []).append(stack)
        merged["ratio"] = ratio
        if prose.get("stability"):
            merged["prose"] = (merged.get("prose") or []) + prose["stability"]

    governance = governance_section(result)
    if governance:
        sections["governance"] = governance
    checks = stability_checks(result)
    if checks:
        sections.setdefault("scale", {})["checks"] = checks
    sources = {k: s.get("title") for k, s in by_id.items() if (s.get("kind") in CITABLE or partner_article(s)) and s.get("title")}
    source_urls = {k: by_id[k]["page_url"] for k in sources if source_link(by_id[k])}
    asof = str(result.get("collected_at") or "")[:10]
    branches = [s["data"] for s in result.get("sources") or [] if s.get("provider") == "nps_branches" and (s.get("data") or {}).get("scope") == "branch"]
    if branches and "identity" in sections:
        sections["identity"]["kv"].extend(
            ["지점", f"{b.get('wkplRoadNmDtlAddr')}", f"국민연금 사업장 기준 가입자 {b.get('jnngpCnt')}명 · {str(b.get('dataCrtYm') or '')[:4]}-{str(b.get('dataCrtYm') or '')[4:6]}"]
            for b in branches if b.get("wkplRoadNmDtlAddr"))
    from .company_map import map_data
    return {"head": {"map": map_data(result), "company": company.get("name"), "period": f"{result.get('report_year')}년 {result.get('report_quarter')}분기",
                     "asof": asof, "logo": logo_data_uri, "ceo": representative(result)}, "sources": sources, "source_urls": source_urls, "sections": sections,
            "footer": "공시·회사 공식자료·공공 데이터를 근거로 작성했습니다. 해석은 확인된 사실과 구분해 표시했습니다."}


# ---- diagram data from the model --------------------------------------------------------------
def diagram_schema():
    ev = {"type": "object", "properties": {"source_id": {"type": "string"}, "quote": {"type": "string"}},
          "required": ["source_id", "quote"], "additionalProperties": False}
    step = {"type": "object", "properties": {"t": {"type": "string"}, "s": {"type": "string"}},
            "required": ["t", "s"], "additionalProperties": False}
    text, texts = {"type": "string"}, {"type": "array", "items": {"type": "string"}}
    props = {"section": {"type": "string", "enum": list(SECTIONS)}, "kind": {"type": "string", "enum": list(KINDS)},
             "title": text, "caption": text, "steps": {"type": "array", "items": step}, "inputs": texts, "outputs": texts,
             "source": text, "link": text, "center_title": text, "center_sub": text,
             "resource": {"type": "string", "enum": ["none", *dsnres.catalog()]},
             "a": text, "a_sub": text, "b": text, "b_sub": text, "c": text, "c_sub": text,
             "evidence": {"type": "array", "items": ev}}
    item = {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}
    return {"type": "object", "properties": {"diagrams": {"type": "array", "items": item}},
            "required": ["diagrams"], "additionalProperties": False}


DIAGRAM_BRIEF = """회사 소개서의 사업 구조를 한눈에 보여 주는 도식 데이터를 만든다. 이미지가 아니라 구조화된 텍스트다.
제공된 리포트 문장과 원문에 적힌 용어와 관계만 쓴다. 없는 단계·제품·수치를 만들지 않는다. 도식은 0~4개, 도식이 필요 없으면 비운다.
종류: flow=순서가 있는 과정(steps 2~5, t만), ladder=단계별로 범위가 넓어지는 모양(steps 2~4), band=한 틀을 이루는 구성 요소(steps 3~5),
scope=안쪽에서 바깥으로 넓어지는 영역(steps 최대 3, t=범례 s=원 안에 쓸 짧은 이름, 안쪽부터),
aps=여러 입력이 하나의 결과로 모이는 모양(inputs 2~4, center_title=결과, center_sub=결과를 만드는 도구),
twin=실제 대상을 데이터로 복제해 결과를 얻는 모양(source=실제 대상, link=연결되는 데이터, center_title=복제본, center_sub=제품명, outputs 1~3),
venn=두 역량의 결합이 만드는 강점(a·a_sub, b·b_sub, c=결합 결과, c_sub=한 줄 설명).
section은 도식이 들어갈 구역이다. 모든 도식에는 제공된 원문에서 그대로 복사한 12자 이상 인용(evidence)을 1~2개 붙인다. 쓰지 않는 필드는 빈 문자열이나 빈 배열로 둔다.
title은 20자 이내, caption은 한 문장이다. 도식 안의 라벨(steps의 t, inputs, outputs, center_title, source)은 16자 이내 명사구이고, 설명 문장은 caption에만 쓴다. steps의 s는 보조 이름이며 18자 이내다. 사용자와 회사를 존중하는 합니다체로 쓴다.
라벨은 제공된 원문에 쓰인 표현을 그대로 가져온다. 표현을 바꾸거나 합치거나 줄여 쓰지 않는다. 원문에 없는 단계·거래 방식·제품·수치는 쓰지 않는다. 마땅한 표현이 원문에 없으면 그 도식은 만들지 않는다.
그림은 만들지 않는다. aps·twin에는 resource에 아래 목록에서 알맞은 id를 고르고, 맞는 것이 없으면 none이다. 다른 종류는 none이다."""


def evidence_pack(result, source_text, heavy):
    """Model input: validated claims with their quotes; heavy adds the official page texts."""
    by_id = {s["source_id"]: s for s in result.get("sources") or []}
    report = result.get("report") or {}
    claims = []
    for section in report.get("sections") or []:
        for claim in section.get("claims") or []:
            claims.append({"topic": section.get("topic"), "text": claim.get("text"),
                           "evidence": [{"source_id": e["source_id"], "quote": e["quote"]} for e in claim.get("evidence") or []
                                        if by_id.get(e["source_id"], {}).get("kind") in CITABLE]})
    lines = [{"name": l["name"], "text": l["text"]} for l in report.get("business_lines") or []]
    pack = {"headline": (report.get("headline") or {}).get("text"), "claims": claims, "business_lines": lines,
            "sources": [{"source_id": k, "title": s.get("title")} for k, s in by_id.items() if s.get("kind") in CITABLE]}
    if heavy:
        pack["source_texts"] = [{"source_id": k, "title": s.get("title"), "text": clean(source_text.get(k, ""), 6000)}
                                for k, s in by_id.items() if s.get("kind") in {"official_website", "cached_official_website"}][:14]
    return pack


def _grounded(diagram, texts):
    corpus = "".join(re.sub(r"\s+", "", texts.get(e["source_id"], "")).casefold() for e in diagram["evidence"])
    labels = [s["t"] for s in diagram["steps"]] + diagram["inputs"] + diagram["outputs"] + [
        diagram[k] for k in ("source", "center_title", "center_sub", "a", "b", "c") if diagram.get(k)]
    labels = [re.sub(r"\s+", "", x).casefold() for x in labels if x.strip()]
    return (sum(1 for x in labels if x in corpus) / len(labels)) if labels else 1.0


def accept(raw, source_text):
    """Keep a diagram only with a quote that is really in a supplied source. Returns (kept, stats)."""
    kept, stats = [], {"proposed": 0, "no_quote": 0, "bad_shape": 0, "kept": 0, "label_grounded": []}
    for item in (raw or {}).get("diagrams", []):
        stats["proposed"] += 1
        good = [e for e in item.get("evidence", []) if len(clean(e["quote"], 1800)) >= 12
                and clean(e["quote"], 1800) in clean(source_text.get(e["source_id"], ""), 60000)]
        if not good:
            stats["no_quote"] += 1
            continue
        item = {**item, "evidence": good}
        kind = item["kind"]
        labels = [x["t"] for x in item["steps"]] + item["inputs"] + item["outputs"] + [item["source"], item["center_title"]]
        if any(len(x) > 16 for x in labels) or any(len(x["s"]) > 18 for x in item["steps"]):
            stats["too_long"] = stats.get("too_long", 0) + 1
            continue
        shape = {"flow": len(item["steps"]) >= 2, "ladder": len(item["steps"]) >= 2, "band": len(item["steps"]) >= 2,
                 "scope": len(item["steps"]) >= 2, "aps": len(item["inputs"]) >= 2 and item["center_title"],
                 "twin": item["source"] and item["center_title"], "venn": item["a"] and item["b"] and item["c"]}.get(kind)
        if not shape:
            stats["bad_shape"] += 1
            continue
        item["_grounded"] = round(_grounded(item, source_text), 2)
        stats["label_grounded"].append(item["_grounded"])
        stats["kept"] += 1
        kept.append(item)
    return kept, stats


def _norm(text):
    return re.sub(r"[\s·,./()\-]+", "", str(text or "")).casefold()


def missing_labels(item, corpus):
    """Labels that are not written in the supplied sources (spacing and punctuation ignored).
    venn and the centre title are the model's own summary and are not checked; names are."""
    labels = [x["t"] for x in item["steps"]] + item["inputs"] + item["outputs"] + ([item["source"]] if item["source"] else [])
    if item["kind"] in ("aps", "twin") and item["center_sub"]:
        labels.append(item["center_sub"])
    return [x for x in labels if x.strip() and _norm(x) not in corpus]


async def _call(pack, brief, *, model, key, context, effort, max_tokens=8000):
    request = {"model": model, "instructions": brief, "input": [{"role": "user", "content": json.dumps(pack, ensure_ascii=False)}],
               "max_output_tokens": max_tokens, "reasoning": {"effort": effort}, "store": False,
               "text": {"format": {"type": "json_schema", "name": "diagrams", "strict": True, "schema": diagram_schema()}}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5), trust_env=False) as client:
        response = await post_once_more(client, openai_responses_url(), json=request, headers={
            "Authorization": "Bearer " + key, **llm_usage_headers({**(context or {}), "llm_purpose": "digest_diagrams", "workflow": "digest"})})
    response.raise_for_status()
    raw = response.json()
    if raw.get("status") == "incomplete":
        # Reasoning ate the output budget: the JSON is cut off. Treat it as a failed call, not as data.
        raise ValueError("incomplete response: " + str((raw.get("incomplete_details") or {}).get("reason")))
    return parse_json_object(extract_response_text(raw)), raw.get("usage") or {}


_CALL_ERRORS = (httpx.HTTPError, OSError, ValueError, KeyError, TypeError)


async def _call_resilient(pack, brief, *, model, key, context, effort):
    """One retry with low reasoning when the first answer is cut off or unreadable."""
    try:
        return await _call(pack, brief, model=model, key=key, context=context, effort=effort)
    except _CALL_ERRORS:
        return await _call(pack, brief, model=model, key=key, context=context, effort="low")


async def diagrams_checked(result, source_text, *, model, key, context=None, effort="medium", more=True):
    """Diagram data whose names are all written in the supplied sources: one corrective retry, then drop."""
    citable = {s["source_id"] for s in result.get("sources") or [] if s.get("kind") in CITABLE}
    texts = {k: v for k, v in source_text.items() if k in citable}
    corpus = _norm("".join(texts.values()))
    pack = evidence_pack(result, texts, True)
    pack["resource_catalog"] = dsnres.catalog()
    brief = DIAGRAM_BRIEF + ("\n근거가 있는 한 서로 다른 종류의 도식을 3~5개 만든다." if more else "")
    stats = {"calls": 1, "usd": 0.0, "input_tokens": 0, "output_tokens": 0}

    def charge(usage):
        stats["usd"] += usage_usd(usage)
        stats["input_tokens"] += int(usage.get("input_tokens") or 0)
        stats["output_tokens"] += int(usage.get("output_tokens") or 0)

    try:
        raw, usage = await _call_resilient(pack, brief, model=model, key=key, context=context, effort=effort)
    except _CALL_ERRORS as exc:
        # Diagrams are an addition: the page is drawn without them and the report is not failed.
        stats.update(kept=0, dropped_after_retry=0, kinds=[], usd=0.0, error=f"{type(exc).__name__}: {str(exc)[:120]}")
        return [], stats
    charge(usage)
    kept, first = accept(raw, texts)
    bad = [(i, missing_labels(k, corpus)) for i, k in enumerate(kept)]
    stats["first_pass"] = {"kept": len(kept), "with_missing_labels": sum(1 for _, m in bad if m),
                           "missing": [m for _, m in bad if m]}
    if any(m for _, m in bad):
        note = [{"title": kept[i]["title"], "kind": kept[i]["kind"], "원문에 없는 라벨": m} for i, m in bad if m]
        retry_pack = {**pack, "이전_결과": [{"title": k["title"], "kind": k["kind"]} for k in kept],
                      "수정_요청": note}
        retry_brief = brief + "\n수정_요청에 적힌 라벨은 원문에 없다. 원문에 쓰인 표현으로 바꾸어 도식 전체를 다시 낸다. 바꿀 표현이 없으면 그 도식은 뺀다."
        try:
            raw, usage = await _call_resilient(retry_pack, retry_brief, model=model, key=key, context=context, effort=effort)
            charge(usage)
            stats["calls"] = 2
            kept, _ = accept(raw, texts)
        except _CALL_ERRORS as exc:
            stats["retry_error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            kept = [k for k in kept if not missing_labels(k, corpus)]
    final = [k for k in kept if not missing_labels(k, corpus)]
    stats.update(kept=len(final), dropped_after_retry=len(kept) - len(final), kinds=[k["kind"] for k in final],
                 usd=round(stats["usd"], 5), label_check="every step/input/output/source name is written in a supplied source")
    return final, stats


async def diagrams(result, source_text, *, heavy, model, key, context=None, effort="low", more=False):
    pack = evidence_pack(result, source_text, heavy)
    pack["resource_catalog"] = dsnres.catalog()
    brief = DIAGRAM_BRIEF + ("\n근거가 있는 한 서로 다른 종류의 도식을 3~5개 만든다." if more else "")
    request = {"model": model, "instructions": brief, "input": [{"role": "user", "content": json.dumps(pack, ensure_ascii=False)}],
               "max_output_tokens": 4000, "reasoning": {"effort": effort}, "store": False,
               "text": {"format": {"type": "json_schema", "name": "diagrams", "strict": True, "schema": diagram_schema()}}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=5), trust_env=False) as client:
        response = await post_once_more(client, openai_responses_url(), json=request, headers={
            "Authorization": "Bearer " + key, **llm_usage_headers({**(context or {}), "llm_purpose": "digest_diagrams", "workflow": "digest"})})
    response.raise_for_status()
    raw = response.json()
    usage = raw.get("usage") or {}
    parsed = parse_json_object(extract_response_text(raw))
    kept, stats = accept(parsed, source_text)
    stats.update(input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"), usd=round(usage_usd(usage), 5),
                 prompt_chars=len(json.dumps(pack, ensure_ascii=False)))
    return kept, stats


def merge(model, kept):
    """Put accepted diagrams into the content model: venn -> similar.combine, others -> section flows / illus."""
    sections = model["sections"]
    for item in kept:
        slot = item["section"]
        section = sections.setdefault(slot, {})
        cite = [e["source_id"] for e in item["evidence"]]
        if item["kind"] == "venn":
            section.setdefault("combine", {"title": item["title"], "a": item["a"], "a_sub": item["a_sub"], "b": item["b"],
                                           "b_sub": item["b_sub"], "c": item["c"], "c_sub": item["c_sub"], "cite": cite})
        elif item["kind"] in ("aps", "twin"):
            section.setdefault("illus", []).append({"kind": item["kind"], "title": item["title"], "caption": item["caption"], "cite": cite,
                "inputs": item["inputs"], "outputs": item["outputs"], "source": item["source"], "link": item["link"],
                "resource": item["resource"] if item["resource"] != "none" else "",
                "center": {"title": item["center_title"], "sub": item["center_sub"]}})
        else:
            section.setdefault("flows", []).append({"kind": item["kind"], "title": item["title"], "caption": item["caption"], "cite": cite,
                                                    "steps": [{"t": s["t"], **({"s": s["s"]} if s["s"] else {})} for s in item["steps"]]})
    return model
