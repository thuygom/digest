"""A meeting-ready reading of one company: quantitative indicators plus recent changes and issues.

The indicators are computed in code from the filed figures. The model only connects them to the
company's recent events and writes what a salesperson could say when meeting someone from the
company. Every point must name the indicator, event or confirmed claim it stands on, and every
number in a point must appear in those inputs; points that fail are dropped."""
from __future__ import annotations

import json
import re

import httpx

from .budget import usage_usd
from .support import (extract_response_text, llm_usage_headers, openai_responses_url, parse_json_object,
                      post_once_more)

_CALL_ERRORS = (httpx.HTTPError, OSError, ValueError, KeyError, TypeError)
CLAIM_TOPICS = ("news_highlights", "quarter_changes", "strategy", "risks", "competitive_position")
KIND_LABEL = {"change": "변화", "opportunity": "기회", "watch": "주의"}


# ---- inputs -------------------------------------------------------------------------------------
def _pct(new, old):
    return (new / old - 1) * 100 if old else None


def _amount(value):
    magnitude = abs(value)
    return f"{value / 1e12:,.1f}조원" if magnitude >= 1e12 else f"{value / 1e8:,.1f}억원"


def indicators(result):
    """Figures the code can compute from the filings, with the basis stated. No model involved."""
    out = []

    def add(label, value, period, basis, source_id=None):
        out.append({"id": f"i{len(out) + 1}", "label": label, "value": value, "period": period, "basis": basis, "source_id": source_id})

    for key in ("annual", "interim"):
        block = (result.get("metrics") or {}).get(key) or {}
        series, periods = block.get("series") or {}, block.get("periods") or []
        if len(periods) < 2:
            continue

        def pair(name):
            values = series.get(name) or []
            return (values[-2], values[-1]) if len(values) >= 2 and None not in values[-2:] else None

        span = f"{periods[-2]}→{periods[-1]}"
        source = block.get("source_id")
        revenue, operating, net = pair("revenue"), pair("operating_income"), pair("net_income")
        if revenue and revenue[0]:
            add(f"매출액 증감 ({span})", f"{_pct(revenue[1], revenue[0]):+.1f}% (매출액 {_amount(revenue[1])})", periods[-1], "공시 수치로 계산", source)
        if revenue and operating and revenue[0] and revenue[1]:
            now, before = operating[1] / revenue[1] * 100, operating[0] / revenue[0] * 100
            add(f"영업이익률 ({span})", f"{before:.1f}%→{now:.1f}%", periods[-1], "공시 수치로 계산", source)
        if operating and operating[0] and operating[0] > 0:
            add(f"영업이익 증감 ({span})", f"{_pct(operating[1], operating[0]):+.1f}% (영업이익 {_amount(operating[1])})", periods[-1], "공시 수치로 계산", source)
        if net and net[1] is not None:
            add(f"당기순이익 ({periods[-1]})", _amount(net[1]), periods[-1], "공시 원문", source)
        liabilities, equity = pair("liabilities"), pair("equity")
        if liabilities and equity and equity[0] and equity[1]:
            add(f"부채비율 ({span})", f"{liabilities[0] / equity[0] * 100:.1f}%→{liabilities[1] / equity[1] * 100:.1f}%", periods[-1], "공시 수치로 계산", source)
        assets = pair("assets")
        if assets and assets[0]:
            add(f"자산총계 증감 ({span})", f"{_pct(assets[1], assets[0]):+.1f}% (자산총계 {_amount(assets[1])})", periods[-1], "공시 수치로 계산", source)
    months = sorted(((s.get("as_of") or "", (s.get("data") or {}).get("jnngpCnt")) for s in result.get("sources") or []
                     if s.get("provider") == "nps" and (s.get("data") or {}).get("scope") == "workplace"), key=lambda r: r[0])
    months = [(m, int(c)) for m, c in months if m and str(c).isdigit()]
    if len(months) >= 2 and months[0][1]:
        (m0, c0), (m1, c1) = months[0], months[-1]
        add(f"국민연금 가입자 수 ({m0[:4]}-{m0[4:6]}→{m1[:4]}-{m1[4:6]})", f"{c0:,}명→{c1:,}명 ({_pct(c1, c0):+.1f}%)", m1, "국민연금 사업장 기준(법인 전체 아님)", None)
    return out


def events_and_claims(result):
    events = [{"id": f"e{n}", "date": f"{e['rcept_dt'][:4]}-{e['rcept_dt'][4:6]}-{e['rcept_dt'][6:]}", "kind": e["kind"], "title": e["title"]}
              for n, e in enumerate(((result.get("dart_plus") or {}).get("events") or [])[:12], 1)]
    claims = []
    for section in (result.get("report") or {}).get("sections") or []:
        if section.get("topic") in CLAIM_TOPICS:
            for claim in section.get("claims") or []:
                claims.append({"id": f"c{len(claims) + 1}", "topic": section["topic"], "text": claim["text"]})
    return events, claims[:24]


def company_facts(result):
    company, report = result.get("company") or {}, result.get("report") or {}
    return {"이름": company.get("name"), "업종": company.get("industry") or company.get("ksicName"),
            "주요사업": [line.get("name") for line in (report.get("business_lines") or [])[:6] if line.get("name")],
            "소개": (report.get("headline") or {}).get("text")}


# ---- model call ---------------------------------------------------------------------------------
INSIGHT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["summary", "points"], "properties": {
    "summary": {"type": "string"},
    "points": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["kind", "text", "ask", "basis"], "properties": {
        "kind": {"type": "string", "enum": list(KIND_LABEL)}, "text": {"type": "string"}, "ask": {"type": "string"},
        "basis": {"type": "array", "items": {"type": "string"}}}}}}}

INSIGHT_BRIEF = """독자는 기업 소속 영업 담당자이고, 곧 이 회사의 사람을 만난다. 재무 보고서가 아니라, 만나서 대화를 여는 데 쓸 수 있는 읽을거리를 쓴다.
입력은 코드가 계산한 정량지표, 최근 12개월 공시 사건, 이미 검증된 변화·이슈 문장이다. 이 입력만 근거로 쓴다.
summary: 이 회사가 지금 어떤 국면인지 2~3문장. 지표 하나하나를 나열하지 말고 지표와 최근 사건을 하나의 흐름으로 묶는다.
points: 3~5개. 각각 만남에서 꺼낼 수 있는 구체적 이야깃거리다.
 - kind는 change(달라진 점), opportunity(제안·접근의 기회로 읽히는 점), watch(조심해서 다룰 점)이다. 세 종류가 모두 있을 필요는 없지만 근거가 있으면 기회와 주의를 구분한다.
 - 숫자가 줄어든 경우에도 사건과 함께 읽으면 어떤 기회가 되는지 말할 수 있으면 쓴다. 근거 없는 낙관은 쓰지 않는다.
 - text는 사실과 해석을 구분해 한두 문장으로 쓴다. 해석이 들어가면 해석이라는 점이 문장에서 드러나게 쓴다.
 - ask는 그 이야기를 상대에게 건네는 질문 한 문장이다. 상대가 자기 회사 일을 설명하게 만드는 열린 질문이고, 평가나 압박이 아니다. 어울리지 않으면 빈 문자열이다.
 - basis에는 근거가 되는 입력의 id(i1, e2, c3 같은 값)를 모두 적는다.
text와 summary에 쓰는 숫자·날짜는 입력에 있는 표기 그대로 쓴다. 계산·환산·반올림을 새로 하지 않는다.
입력에 없는 사실, 기사·보도·출처 언급, 투자 판단, 주가 전망, 상대 회사를 낮추는 표현은 쓰지 않는다.
정중한 합니다체로 쓴다. 같은 문장 틀을 반복하지 말고, 이 회사의 내용에서 문장을 만든다."""


async def _call(pack, brief, schema, name, *, model, key, context, effort, max_tokens=12000):
    request = {"model": model, "instructions": brief, "input": [{"role": "user", "content": json.dumps(pack, ensure_ascii=False)}],
               "max_output_tokens": max_tokens, "reasoning": {"effort": effort}, "store": False,
               "text": {"format": {"type": "json_schema", "name": name, "strict": True, "schema": schema}}}
    async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=5), trust_env=False) as client:
        response = await post_once_more(client, openai_responses_url(), json=request, headers={
            "Authorization": "Bearer " + key, **llm_usage_headers({**(context or {}), "llm_purpose": "digest_" + name, "workflow": "digest"})})
    response.raise_for_status()
    raw = response.json()
    if raw.get("status") == "incomplete":
        raise ValueError("incomplete response: " + str((raw.get("incomplete_details") or {}).get("reason")))
    return parse_json_object(extract_response_text(raw)), raw.get("usage") or {}


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _digits(text):
    return {n.replace(",", "") for n in NUMBER.findall(str(text or ""))}


def validate(raw, known):
    """Keep the points whose basis exists and whose numbers all come from that basis. Returns (summary, points, rejected)."""
    points, rejected = [], []
    for point in (raw or {}).get("points") or []:
        basis = [b for b in point.get("basis") or [] if b in known]
        text = str(point.get("text") or "").strip()
        ask = str(point.get("ask") or "").strip()
        allowed = set().union(*(_digits(known[b]) for b in basis)) if basis else set()
        loose = {n for n in _digits(text + " " + ask) if not (n.isdigit() and int(n) <= 10) and n not in allowed}
        if point.get("kind") not in KIND_LABEL or len(text) < 12 or not basis or loose:
            rejected.append({"text": text[:60], "reason": "no_basis" if not basis else "number_not_in_basis" if loose else "shape", "numbers": sorted(loose)})
            continue
        points.append({"kind": point["kind"], "text": text, "ask": ask, "basis": basis})
    summary = str((raw or {}).get("summary") or "").strip()
    summary_numbers = {n for n in _digits(summary) if not (n.isdigit() and int(n) <= 10)}
    corpus = set().union(*(_digits(v) for v in known.values())) if known else set()
    if summary_numbers - corpus:
        rejected.append({"text": summary[:60], "reason": "summary_number_not_in_inputs", "numbers": sorted(summary_numbers - corpus)})
        summary = ""
    return summary, points, rejected


async def build(result, *, model, key, context=None, effort="high"):
    """Returns ({"summary", "points", "indicators", "events"} | None, usage list, stats)."""
    figures = indicators(result)
    events, claims = events_and_claims(result)
    stats = {"indicators": len(figures), "events": len(events), "claims": len(claims), "calls": 0}
    if not figures and not events and not claims:
        stats["skipped"] = "no_inputs"
        return None, [], stats
    pack = {"회사": company_facts(result),
            "정량지표": [{k: f[k] for k in ("id", "label", "value", "period", "basis")} for f in figures],
            "공시사건": events, "확인된_변화와_이슈": claims}
    known = {**{f["id"]: f"{f['label']} {f['value']}" for f in figures}, **{e["id"]: f"{e['date']} {e['title']}" for e in events},
             **{c["id"]: c["text"] for c in claims}}
    usage, request = [], dict(pack)
    for attempt in (1, 2):
        try:
            raw, used = await _call(request, INSIGHT_BRIEF, INSIGHT_SCHEMA, "insight", model=model, key=key, context=context, effort=effort)
        except _CALL_ERRORS as exc:
            stats["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
            break
        stats["calls"] += 1
        usage.append(used)
        summary, points, rejected = validate(raw, known)
        stats["rejected"] = rejected
        if summary and len(points) >= 2:
            return {"summary": summary, "points": points, "indicators": figures, "events": events}, usage, stats
        # One correction: name what failed so the model repairs it from the same inputs.
        request = {**pack, "수정_요청": {"버린_항목": rejected, "설명": "근거 id가 없거나 근거에 없는 숫자가 들어간 항목입니다. 입력의 표기를 그대로 쓰고 근거 id를 모두 적어 다시 작성하세요."}}
    return None, usage, stats


def cost_usd(usage):
    return sum(usage_usd(u) for u in usage)
