"""Structured DART key-account series. Charts use these values, never model text."""
from __future__ import annotations

import re

# OpenDART fnlttSinglAcnt (주요계정) account names -> metric keys.
ACCOUNTS = {
    "revenue": ("매출액", "영업수익", "수익(매출액)", "매출"),
    "operating_income": ("영업이익", "영업이익(손실)"),
    "net_income": ("당기순이익", "당기순이익(손실)"),
    "assets": ("자산총계",),
    "liabilities": ("부채총계",),
    "equity": ("자본총계",),
}
LABELS = {"revenue": "매출액", "operating_income": "영업이익", "net_income": "당기순이익",
          "assets": "자산총계", "liabilities": "부채총계", "equity": "자본총계"}
INTERIM = {"11013": "1분기", "11012": "상반기", "11014": "3분기"}


def amount(value):
    text = re.sub(r"[,\s]", "", str(value or ""))
    return int(text) if re.fullmatch(r"-?\d+", text) else None


def key_accounts(rows, report_code, business_year):
    """One fnlttSinglAcnt response -> {basis, periods, series, raw}; consolidated first."""
    rows = [row for row in rows or [] if isinstance(row, dict) and row.get("currency", "KRW") in {"KRW", None, ""}]
    for basis in ("CFS", "OFS"):
        selected = [row for row in rows if row.get("fs_div") == basis]
        if not selected:
            continue
        year = int(business_year)
        if report_code == "11011":
            periods = [f"{year-2}년", f"{year-1}년", f"{year}년"]
            columns = ("bfefrmtrm_amount", "frmtrm_amount", "thstrm_amount")
        else:
            # Income-statement interim values are cumulative (*_add_amount when
            # present); balance-sheet values are the period-end position.
            name = INTERIM[report_code]
            periods = [f"{year-1}년 {name}", f"{year}년 {name}"]
            columns = None
        series, raw = {}, {}
        for metric, names in ACCOUNTS.items():
            row = next((r for r in selected if r.get("account_nm") in names), None)
            if row is None:
                continue
            if columns is None:
                if row.get("sj_div") == "BS":
                    # Prior column is the previous fiscal year-end, not the same interim period.
                    continue
                cumulative = report_code != "11013" and row.get("thstrm_add_amount") not in (None, "", "-")
                fields = ("frmtrm_add_amount", "thstrm_add_amount") if cumulative else ("frmtrm_amount", "thstrm_amount")
            else:
                fields = columns
            values = [amount(row.get(field)) for field in fields]
            if sum(v is not None for v in values) < 2:
                continue
            series[metric] = values
            raw[metric] = [str(row.get(field) or "") for field in fields]
        if series:
            return {"basis": basis, "report_code": report_code, "business_year": year,
                    "periods": periods, "series": series, "raw": raw}
    return None


def source_text(block, title):
    """Citable text with DART's own number notation; the validator matches quotes to it."""
    basis = {"CFS": "연결", "OFS": "별도"}[block["basis"]]
    unit = block.get("unit_label", "원")
    lines = [f"{title} 주요계정({basis} 재무제표, 단위: {unit})."]
    for metric, values in block["raw"].items():
        for period, value in zip(block["periods"], values):
            if value and value != "-":
                lines.append(f"{LABELS[metric]} {period}: {value}{block.get('units', {}).get(metric, unit)}")
    return "\n".join(lines)


AUDIT_ROWS = {
    "revenue": ("매출액", "영업수익", "매출", "수익(매출액)", "매출액(영업수익)"),
    "operating_income": ("영업이익", "영업이익(손실)", "영업손실", "영업손익"),
    "net_income": ("당기순이익", "당기순이익(손실)", "당기순손실", "당기순손익"),
    "assets": ("자산총계",), "liabilities": ("부채총계",), "equity": ("자본총계",)}
UNITS = {"원": 1, "천원": 1000, "백만원": 10**6}


def audit_accounts(document):
    """Statements of a non-listed audit report (감사보고서): current and prior year.

    A unit marker "(단위: 원)" precedes or opens each statement table of 과목 | 주석 | 당기 | 전기;
    the statement title may sit outside the tables. Statements precede the notes, so the
    first row per account wins. Note references such as "4,5,6,7" are never amounts.
    """
    import warnings
    from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", XMLParsedAsHTMLWarning)
        tables = BeautifulSoup(document, "html.parser").find_all("table")
    found, unit, note = {}, None, None
    for data in tables:
        marker = re.search(r"단위:?(백만원|천원|원)", re.sub(r"\s", "", data.get_text(" ")))
        unit = marker or unit
        if not unit:
            continue
        # One document keeps one layout; a header-less continuation table reuses the note column.
        for row in data.find_all("tr"):
            cells = [c.get_text(" ", strip=True) for c in row.find_all(["td", "th", "te", "tu"])]
            header = [re.sub(r"\s", "", c) for c in cells]
            if "과목" in header:
                note = header.index("주석") if "주석" in header else None
            if len(cells) < 3:
                continue
            name = re.sub(r"^[\dⅠ-Ⅻivxl]+\.|\(주석[^)]*\)|\s", "", cells[0], flags=re.I)
            metric = next((m for m, names in AUDIT_ROWS.items() if name in names), None)
            if metric is None or metric in found:
                continue
            raw = [c for i, c in enumerate(cells) if i and i != note and re.fullmatch(r"\(?-?\d{1,3}(?:,\d{3})*\)?", c)]
            # Parentheses negate; a loss-only caption (당기순손실) negates again, so "(10)" there is a profit.
            loss = name.endswith("손실") and "이익" not in name
            values = [v * (-1 if c.startswith("(") else 1) * (-1 if loss else 1) for v, c in ((amount(c.strip("()")), c) for c in raw)]
            if len(values) >= 2:
                found[metric] = (values[:2], raw[:2], unit[1])
    if not found:
        return None
    units = {m: label for m, (_, _, label) in found.items()}
    # Document order is current then prior; series run oldest -> newest.
    return {"basis": "OFS", "unit_label": next(iter(units.values())), "units": units,
            "series": {m: [v[1] * UNITS[label], v[0] * UNITS[label]] for m, (v, _, label) in found.items()},
            "raw": {m: [r[1], r[0]] for m, (_, r, _) in found.items()}}


def unit_for(values):
    peak = max((abs(v) for v in values if v is not None), default=0)
    if peak >= 10**12:
        return "조원", 10**12, 2
    if peak >= 10**8:
        return "억원", 10**8, 1
    return "백만원", 10**6, 1


def scaled(values, divisor, digits):
    return [None if v is None else round(v / divisor, digits) for v in values]


def ratio(numerator, denominator):
    if numerator is None or not denominator:
        return None
    return round(numerator / denominator * 100, 1)


def charts(metrics):
    """Chart and KPI specs. Ratios are labelled as computed from the cited values."""
    annual, interim = metrics.get("annual"), metrics.get("interim")
    specs, tiles = [], []
    if annual:
        s, periods = annual["series"], annual["periods"]
        if "revenue" in s:
            unit, divisor, digits = unit_for(s["revenue"])
            specs.append({"id": "revenue", "kind": "bar", "title": "매출액 추이", "unit": unit, "categories": periods,
                          "series": [{"name": "매출액", "values": scaled(s["revenue"], divisor, digits)}],
                          "source_id": annual["source_id"]})
        profit = [m for m in ("operating_income", "net_income") if m in s]
        if profit:
            unit, divisor, digits = unit_for([v for m in profit for v in s[m]])
            specs.append({"id": "profit", "kind": "bar", "title": "영업이익·당기순이익", "unit": unit, "categories": periods,
                          "series": [{"name": LABELS[m], "values": scaled(s[m], divisor, digits)} for m in profit],
                          "source_id": annual["source_id"]})
        if "liabilities" in s and "equity" in s:
            unit, divisor, digits = unit_for(s["liabilities"] + s["equity"])
            specs.append({"id": "structure", "kind": "stack", "title": "자산 구성 (부채·자본)", "unit": unit, "categories": periods,
                          "series": [{"name": "부채총계", "values": scaled(s["liabilities"], divisor, digits)},
                                     {"name": "자본총계", "values": scaled(s["equity"], divisor, digits)}],
                          "source_id": annual["source_id"]})
        last = len(periods) - 1
        revenue = s.get("revenue", [None])[last] if "revenue" in s else None
        if revenue is not None:
            unit, divisor, digits = unit_for([revenue])
            tiles.append({"label": f"매출액 ({periods[last]})", "value": f"{round(revenue / divisor, digits):,}{unit}", "computed": False})
        margin = ratio(s.get("operating_income", [None] * len(periods))[last], revenue)
        if margin is not None:
            tiles.append({"label": f"영업이익률 ({periods[last]})", "value": f"{margin}%", "computed": True})
        debt = ratio(s.get("liabilities", [None] * len(periods))[last], s.get("equity", [None] * len(periods))[last])
        if debt is not None:
            tiles.append({"label": f"부채비율 ({periods[last]})", "value": f"{debt}%", "computed": True})
    if interim and "revenue" in interim["series"] and len(interim["series"]["revenue"]) == 2 and len(interim["periods"]) == 2:
        before, after = interim["series"]["revenue"]
        growth = None if not before else round((after - before) / abs(before) * 100, 1)
        if growth is not None:
            tiles.append({"label": f"매출 증감 ({interim['periods'][1]} 누적)", "value": f"{growth:+}%",
                          "computed": True, "note": "전년 동기 대비"})
    return {"charts": specs, "tiles": tiles[:4]}


def series_count(metrics):
    return sum(len([v for v in values if v is not None]) >= 2
               for block in (metrics.get("annual"), metrics.get("interim")) if block
               for values in block["series"].values())
