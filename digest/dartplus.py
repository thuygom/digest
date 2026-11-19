"""DART evidence beyond the key accounts: filing sections, governance tables and disclosure events.

The OpenDART structured endpoints and the filing outline are public regulatory data, so
every value here is copied as filed. Nothing is estimated, and a missing table is a gap,
not an empty claim."""
import asyncio
import json
import re
import threading
import time
import zipfile
from datetime import date, timedelta

from bs4 import BeautifulSoup

# One process-wide pace for OpenDART. The server IP is shared with other services, and an
# earlier burst got it blocked, so this module never fans requests out.
PACE_SECONDS = 0.25
_next_slot = [0.0]
_pace_lock = threading.Lock()


async def pace():
    with _pace_lock:
        now = time.monotonic()
        wait = max(0.0, _next_slot[0] - now)
        _next_slot[0] = max(now, _next_slot[0]) + PACE_SECONDS
    if wait:
        await asyncio.sleep(wait)


def _squash(text, cap):
    return " ".join(str(text or "").split())[:cap]


def _title(node):
    title = node.find("title")
    return _squash(title.get_text(" "), 120) if title else ""


# (source_id, label, level-1 title, level-2 titles or None for the whole part, characters)
# select_sources keeps 12,000 characters of a source, so no part is larger than that.
SECTION_PLAN = (
    ("dart-overview", "회사의 개요", r"회사의\s*개요", None, 7000),
    ("dart-filing", "사업의 내용", r"사업의\s*내용", r"사업의\s*개요|주요\s*제품|매출\s*및\s*수주", 12000),
    ("dart-supply", "원재료·설비·위험관리", r"사업의\s*내용", r"원재료|위험관리", 8000),
    ("dart-contracts", "주요계약 및 연구개발활동", r"사업의\s*내용", r"주요계약|연구개발", 12000),
    ("dart-other", "기타 참고사항", r"사업의\s*내용", r"기타\s*참고", 12000),
    ("dart-mdna", "이사의 경영진단 및 분석의견", r"경영진단", None, 12000),
    ("dart-related", "대주주 등과의 거래내용", r"대주주\s*등과의\s*거래", None, 5000),
)


def filing_sources(root, filing, url, *, only=None, skip=(), prefix="", min_chars=80):
    """Split one periodic report into the parts a reader needs, each inside the prompt limit.

    `only`/`skip` pick plan entries by source_id; `prefix` renames them ("dart-period-" gives
    "dart-period-mdna") so a newer quarterly report can sit beside the annual one."""
    found = []
    level_one = root.find_all("section-1")
    for source_id, label, part, children, cap in SECTION_PLAN:
        if (only is not None and source_id not in only) or source_id in skip:
            continue
        texts = []
        for section in level_one:
            if not re.search(part, _title(section)):
                continue
            if children is None:
                texts.append(_squash(section.get_text(" "), cap))
                continue
            picked = [s for s in section.find_all("section-2") if re.search(children, _title(s))]
            if not picked and source_id == "dart-filing":
                picked = [section]  # a filing without numbered sub-sections is read as a whole
            texts.extend(f"[{_title(s)}] {_squash(s.get_text(' '), cap)}" if s is not section else _squash(s.get_text(" "), cap)
                         for s in picked)
        text = "\n".join(t for t in texts if t)[:cap]
        if len(text) < min_chars:
            continue
        if prefix:
            source_id = prefix + source_id.removeprefix("dart-")
        found.append({"source_id": source_id, "part_id": source_id, "page_url": url, "title": f"{filing['report_nm']} {label}", "kind": "regulatory_filing",
                      "text": text, "report_year": filing["period_year"], "report_quarter": filing["period_quarter"],
                      "published_at": filing.get("rcept_dt")})
    return found


def audit_sources(root, row, url):
    """An external-audit report carries the opinion and the notes (pledged assets, related-party deals,
    receivable sales), which is the only primary source for a company that files no annual report."""
    found = []
    base = {"page_url": url, "kind": "regulatory_filing", "report_year": int(row["period_year"]), "report_quarter": 4, "published_at": row.get("rcept_dt")}
    for section in root.find_all("section-1"):
        title = _title(section)
        if re.search(r"감사인의\s*감사보고서", title):
            text = _squash(section.get_text(" "), 4000)
            if len(text) > 80:
                found.append({**base, "source_id": "dart-audit-opinion", "part_id": "dart-audit-opinion", "title": f"{row['report_nm']} 감사의견", "text": text})
        elif re.search(r"재\s*무\s*제\s*표", title):
            whole = _squash(section.get_text(" "), 200000)
            # The notes start at the first numbered company overview, after the statements (consolidated notes come first).
            starts = [m.start() for m in re.finditer(r"1\.\s*회사의\s*개요", whole)]
            if starts:
                text = whole[starts[0]:][:12000]
                if len(text) > 200:
                    found.append({**base, "source_id": "dart-audit-notes", "part_id": "dart-audit-notes", "title": f"{row['report_nm']} 재무제표 주석", "text": text})
    return found


def _num(value):
    text = str(value or "").replace(",", "").strip()
    return text if re.fullmatch(r"-?\d+(\.\d+)?", text) else ""


def _line(value):
    return _squash(str(value or "").replace("\n", " "), 90)


async def _rows(request, endpoint, corp_code, filing, gaps):
    # 013 means the report has no such table (non-listed or small issuers); any other code is a failure.
    code = {1: "11013", 2: "11012", 3: "11014", 4: "11011"}[filing["period_quarter"]]
    body = json.loads(await request(endpoint + ".json", corp_code=corp_code, bsns_year=str(filing["period_year"]), reprt_code=code))
    if body.get("status") == "013":
        return []
    if body.get("status") != "000":
        gaps.append("dart_governance_incomplete")
        return []
    return body.get("list") or []


def holders_from(rows):
    kinds = [r.get("stock_knd") for r in rows if r.get("stock_knd")]
    kind = kinds[0] if kinds else None
    return [{"name": _line(r.get("nm")), "relation": _line(r.get("relate")), "stock_kind": _line(r.get("stock_knd")),
             "shares": _num(r.get("trmend_posesn_stock_co")), "ratio": _num(r.get("trmend_posesn_stock_qota_rt")),
             "ratio_begin": _num(r.get("bsis_posesn_stock_qota_rt"))}
            for r in rows if r.get("nm") and r.get("nm") != "계" and r.get("stock_knd") == kind]


def executives_from(rows):
    # The registry also publishes birth year and month; it is not copied.
    return [{"name": _line(r.get("nm")), "position": _line(r.get("ofcps")), "registered": _line(r.get("rgist_exctv_at")),
             "fulltime": _line(r.get("fte_at")), "duty": _line(r.get("chrg_job")), "career": _squash(str(r.get("main_career") or "").replace("\n", "; "), 140),
             "tenure": _line(r.get("hffc_pd")), "tenure_end": _line(r.get("tenure_end_on"))}
            for r in rows if r.get("nm")]


def investments_from(rows):
    def amount(row):
        digits = _num(row.get("trmend_blce_acntbk_amount"))
        return int(float(digits)) if digits else 0
    kept = sorted((r for r in rows if r.get("inv_prm")), key=amount, reverse=True)[:12]
    return [{"name": _line(r.get("inv_prm")), "ratio": _num(r.get("trmend_blce_qota_rt")), "book_value": amount(r),
             "acquired": _line(r.get("frst_acqs_de")), "purpose": _line(r.get("invstmnt_purps"))} for r in kept]


def audit_from(rows):
    seen, kept = set(), []
    for row in rows:
        period = _line(row.get("bsns_year"))
        if not period or period in seen:
            continue
        seen.add(period)
        kept.append({"period": period, "auditor": _line(row.get("adtor")), "opinion": _line(row.get("adt_opinion")),
                     "emphasis": _line(row.get("emphs_matter")), "key_matter": _squash(row.get("core_adt_matter"), 120)})
    return kept


def governance_text(data, report_name):
    lines = [f"{report_name} 기준 지배구조·계열·감사 현황 (기준일 {data['as_of']})."]
    holders = data.get("holders") or []
    if holders:
        lines.append("최대주주 및 특수관계인 지분(의결권 있는 주식 기준):")
        lines += [f"- {h['name']} ({h['relation']}) {h['ratio']}%" + (f", 기초 {h['ratio_begin']}%" if h["ratio_begin"] else "") for h in holders[:8]]
    executives = data.get("executives") or []
    if executives:
        lines.append("임원 현황:")
        lines += [f"- {e['name']} {e['position']} ({e['registered']}, {e['fulltime']}) 담당 {e['duty']}. 경력: {e['career']}. 재직기간 {e['tenure']}"
                  for e in executives[:14]]
    investments = data.get("investments") or []
    if investments:
        lines.append("타법인 출자 현황(장부금액 큰 순):")
        lines += [f"- {i['name']} 지분율 {i['ratio']}%, 장부금액 {i['book_value']:,}원, 최초취득 {i['acquired']}" for i in investments]
    audit = data.get("audit") or []
    if audit:
        lines.append("회계감사인과 감사의견:")
        lines += [f"- {a['period']} {a['auditor']} {a['opinion']}" + (f", 강조사항 {a['emphasis']}" if a["emphasis"] and a["emphasis"] != "해당사항 없음" else "")
                  + (f", 핵심감사사항 {a['key_matter']}" if a["key_matter"] and a["key_matter"] != "-" else "") for a in audit]
    return "\n".join(lines)


async def governance(request, corp_code, filing, gaps):
    """Return (data, source). `filing` must be a half-year or annual report: quarterly ones list changes only."""
    holders = holders_from(await _rows(request, "hyslrSttus", corp_code, filing, gaps))
    executives = executives_from(await _rows(request, "exctvSttus", corp_code, filing, gaps))
    investments = investments_from(await _rows(request, "otrCprInvstmntSttus", corp_code, filing, gaps))
    audit = audit_from(await _rows(request, "accnutAdtorNmNdAdtOpinion", corp_code, filing, gaps))
    if not (holders or executives or investments or audit):
        return None, None
    month_day = "06-30" if filing["period_quarter"] == 2 else "12-31"
    as_of = f"{filing['period_year']}-{month_day}"
    data = {"as_of": as_of, "report": filing["report_nm"], "rcept_no": filing["rcept_no"], "holders": holders,
            "executives": executives, "investments": investments, "audit": audit}
    url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + filing["rcept_no"]
    source = {"source_id": "dart-governance", "part_id": "dart-governance", "page_url": url, "title": filing["report_nm"] + " 주주·임원·출자·감사 현황",
              "kind": "regulatory_filing", "text": governance_text(data, filing["report_nm"]),
              "report_year": filing["period_year"], "report_quarter": filing["period_quarter"], "published_at": filing.get("rcept_dt")}
    return data, source


# Official disclosure form names (report_nm) grouped by what a reader learns from them.
EVENT_KINDS = (
    ("results", r"영업\(잠정\)실적|손익구조\s*30|손익구조\s*15"),
    ("plan", r"장래사업|경영계획|기업가치\s*제고"),
    ("contract", r"단일판매|공급계약"),
    ("investment", r"신규시설투자|유형자산취득|유형자산처분|타법인주식및출자증권|금전대여"),
    ("restructure", r"영업양수|영업양도|합병|분할|주식교환|주식이전"),
    ("capital", r"유상증자|무상증자|감자|전환사채|신주인수권부사채|교환사채|증권예탁증권|해외증권시장주권"),
    ("risk", r"풍문또는보도|조회공시|중대재해|파생상품거래손실|횡령|배임|소송|부도|회생|영업정지|불성실공시"),
    ("ownership", r"최대주주변경|상호변경|대표이사.*변경"),
)
# Routine filings are counted, not listed one by one.
ROUTINE = re.compile(r"자기주식|배당|주주명부|주주총회|기업설명회|최대주주등소유주식변동|수시공시의무관련|감사보고서제출|지속가능경영|기업지배구조|정기주주")
KIND_LABEL = {"results": "실적", "plan": "계획", "contract": "계약", "investment": "투자", "restructure": "사업재편", "capital": "자금조달", "risk": "위험", "ownership": "소유·명칭"}
BODY_PRIORITY = ("results", "plan", "contract", "investment", "restructure", "capital", "risk")


def classify(report_name):
    name = re.sub(r"\[[^\]]*\]|\s", "", str(report_name or ""))
    for kind, pattern in EVENT_KINDS:
        if re.search(pattern, name):
            return kind
    return "routine" if ROUTINE.search(name) else None


def pick_events(rows, today, limit=30, *, days=365):
    cutoff = (today - timedelta(days=days)).strftime("%Y%m%d")
    events, routine = [], {}
    for row in sorted(rows, key=lambda r: (r.get("rcept_dt", ""), r.get("rcept_no", "")), reverse=True):
        if row.get("rcept_dt", "") < cutoff:
            continue
        kind = classify(row.get("report_nm"))
        if kind == "routine":
            label = re.sub(r"\[[^\]]*\]|\(.*?\)|\s", "", row["report_nm"])[:14]
            routine.setdefault(label, [0, row["rcept_dt"]])[0] += 1
        elif kind:
            events.append({**row, "kind": kind, "title": re.sub(r"\s+", " ", row["report_nm"]).strip()})
    return events[:limit], routine


def timeline_text(events, routine):
    def day(value):
        return f"{value[:4]}-{value[4:6]}-{value[6:]}"
    lines = ["최근 12개월 공시 사건(공시일 순서. 공시일은 사건 발생일과 다를 수 있다):"]
    lines += [f"- {day(e['rcept_dt'])} [{KIND_LABEL[e['kind']]}] {e['title']} (접수번호 {e['rcept_no']})" for e in events]
    if routine:
        lines.append("그 밖의 정례 공시 건수: " + ", ".join(f"{k} {n}건(최근 {day(d)})" for k, (n, d) in sorted(routine.items(), key=lambda kv: -kv[1][0])[:6]))
    return "\n".join(lines)


def body_choices(events, limit=5):
    chosen, seen = [], set()
    for kind in BODY_PRIORITY:
        for event in events:
            if event["kind"] == kind and kind not in seen:
                chosen.append(event)
                seen.add(kind)
                break
        if len(chosen) >= limit:
            break
    return chosen


def result_period(text):
    """A provisional-results filing states its own period ("당기실적 2026-07-01 ~ 2026-09-30")."""
    match = re.search(r"당기실적\s*(\d{4})-(\d{2})-(\d{2})\s*~\s*(\d{4})-(\d{2})-(\d{2})", text)
    if not match:
        return None
    start_year, start_month, _, end_year, end_month, _ = map(int, match.groups())
    # Only a calendar quarter counts; a half-year or year-to-date period is not a quarter's change.
    if end_year == start_year and end_month in {3, 6, 9, 12} and end_month - start_month == 2:
        return end_year, end_month // 3
    return None


def event_body(raw_xml):
    root = BeautifulSoup(raw_xml, "html.parser")
    return _squash(root.get_text(" "), 2200)


async def events(request, corp_code, today, safe_archive, gaps, *, days=365, body_limit=5):
    """Return (event rows, sources): a dated timeline plus the text of the most informative filings."""
    begin = (today - timedelta(days=days)).strftime("%Y%m%d")
    rows = []
    for ty in ("B", "I"):
        body = json.loads(await request("list.json", corp_code=corp_code, bgn_de=begin, end_de=today.strftime("%Y%m%d"),
                                        pblntf_ty=ty, page_count=100, sort="date", sort_mth="desc"))
        if body.get("status") not in {"000", "013"}:
            gaps.append("dart_events_incomplete")
            continue
        rows += body.get("list") or []
    picked, routine = pick_events(rows, today, days=days)
    if not picked:
        return [], []
    first = picked[0]
    found = [{"source_id": "dart-events", "part_id": "dart-events", "page_url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + first["rcept_no"],
              "title": "최근 12개월 공시 사건 목록", "kind": "regulatory_filing", "text": timeline_text(picked, routine),
              "published_at": first["rcept_dt"]}]
    for event in body_choices(picked, limit=body_limit):
        try:
            text = event_body(safe_archive(await request("document.xml", rcept_no=event["rcept_no"]), main=event["rcept_no"]))
        except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile):
            gaps.append("dart_event_body_missing")
            continue
        if len(text) > 80:
            source = {"source_id": "dart-event-" + event["rcept_no"], "part_id": "dart-event-" + event["rcept_no"], "page_url": "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + event["rcept_no"],
                      "title": event["title"], "kind": "regulatory_filing", "text": text, "published_at": event["rcept_dt"]}
            period = result_period(text) if event["kind"] == "results" else None
            if period:
                source["report_year"], source["report_quarter"] = period
            found.append(source)
    return picked, found
