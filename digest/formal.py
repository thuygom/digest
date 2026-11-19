"""One continuous company report: numbered sections, static SVG charts, footnoted sources.

The same HTML serves the public page and the printed PDF. Only the source list folds on
screen; printing opens it. Charts are server-drawn SVG, so the page runs no script.
"""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

KST = timezone(timedelta(hours=9))
SERIES = ["#0f8a68", "#6250d6", "#eb6834"]
CONTEXT_URL = "urn:digest:company-context"

# Report topics grouped into the spec's sections, in reading order. Empty groups are skipped
# and the shown sections are numbered consecutively.
GROUPS = [
    ("overview", "기업 개요", ("company_overview",)),
    ("business", "사업과 주요상품", ("products_services", "business_model")),
    ("changes", "최근 변화와 이유", ("news_highlights", "quarter_changes")),
    ("finance", "규모와 재무", ("financial_position",)),
    ("stability", "거래 안정성", ("risks",)),
    ("peers", "경쟁 환경과 비슷한 기업", ("competitive_position",)),
    ("outlook", "사업 방향과 전망", ("strategy",)),
]

CSS = """<style>
:root{--ink:#1d2b33;--muted:#64757b;--line:#dfe5e7;--soft:#f3f6f7;--accent:#0f8a68}
*{box-sizing:border-box}
body{max-width:780px;margin:0 auto;padding:28px 24px 56px;font:15.5px/1.75 "Noto Sans KR","Noto Sans CJK KR",system-ui,-apple-system,sans-serif;color:var(--ink);background:#fff;word-break:keep-all;overflow-wrap:anywhere}
header{display:flex;align-items:center;justify-content:space-between;gap:20px;padding-bottom:14px;border-bottom:1px solid var(--line)}
.brand{color:#183c35;flex:0 0 auto}.brand svg{width:104px;height:auto;display:block}
.company-logo{max-width:132px;max-height:44px;object-fit:contain}
.eyebrow{font-size:12.5px;color:var(--muted);margin-top:22px;letter-spacing:.2px}
h1{font-size:28px;line-height:1.35;letter-spacing:-.6px;margin:4px 0 2px}
.period{font-size:13px;color:var(--muted)}
.lead{font-size:18px;line-height:1.6;font-weight:700;letter-spacing:-.3px;margin:22px 0 10px}
.points{margin:0 0 14px;padding-left:18px}.points li{margin:3px 0}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;margin:14px 0 4px}
.kpi{border:1px solid var(--line);border-radius:8px;padding:9px 11px}
.kpi .label{font-size:11.5px;color:var(--muted);line-height:1.4}.kpi .value{font-size:19px;font-weight:700;line-height:1.35;margin-top:3px}
.kpi .note{font-size:10.5px;color:var(--muted);line-height:1.35}
section{margin-top:30px}
h2{display:flex;align-items:baseline;gap:8px;font-size:18.5px;line-height:1.4;letter-spacing:-.3px;margin:0 0 10px;padding-bottom:6px;border-bottom:1.5px solid var(--accent)}
h2 .n{color:var(--accent);font-size:16px;font-weight:700;min-width:16px}
h3{font-size:13.5px;margin:14px 0 6px;color:var(--ink)}
p{margin:0 0 10px}
sup{font-size:10px;color:var(--accent);margin-left:1px}sup a{color:inherit;text-decoration:none}
table.facts{width:100%;border-collapse:collapse;table-layout:fixed;font-size:13.5px;margin:4px 0 12px}
.facts th,.facts td{border:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}
.facts th{background:var(--soft);color:var(--muted);font-weight:600;width:15%}
.facts .src{display:block;font-size:11px;color:var(--muted)}
.lines{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0 14px}
.line-card{border:1px solid var(--line);border-radius:8px;padding:10px 12px}
.line-card b{display:block;font-size:14px}.line-card span{display:block;font-size:13px;color:#3c4d54;line-height:1.55;margin-top:2px}
.line-card .kw{font-size:11.5px;color:var(--muted);margin-top:4px}
.company-map{margin:4px 0 12px}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:6px 0 12px}
figure{margin:0;border:1px solid var(--line);border-radius:8px;padding:10px 12px 6px;break-inside:avoid}
figcaption{font-size:12.5px;font-weight:600}figcaption .unit{font-weight:400;color:var(--muted);font-size:11px}
figure svg{display:block;width:100%;height:auto;margin-top:4px}
.legend{font-size:11px;color:var(--muted);margin-top:2px}.legend i{display:inline-block;width:8px;height:8px;border-radius:2px;margin:0 4px 0 8px}
.note-box{background:var(--soft);border-radius:8px;padding:10px 12px;margin:6px 0 12px;font-size:14px}
.note-box .tag{font-size:11.5px;color:var(--muted);display:block;margin-bottom:2px}
.ir a{display:block;padding:10px 12px;border:1px solid var(--line);border-radius:8px;text-decoration:none;color:var(--ink);margin-bottom:6px}
.sources{margin-top:30px;border-top:1px solid var(--line);padding-top:10px;font-size:12.5px;color:var(--muted)}
.sources summary{cursor:pointer;font-weight:600;color:var(--ink)}
.sources ol{margin:8px 0 0;padding-left:22px}.sources li{margin:3px 0}.sources a{color:#18745e}
.foot{font-size:11.5px;color:var(--muted);margin-top:18px}
@media(max-width:640px){body{padding:20px 16px 44px;font-size:15px}.kpis{grid-template-columns:1fr 1fr}.charts,.lines{grid-template-columns:1fr}h1{font-size:24px}}
@page{size:A4;margin:14mm 14mm 16mm}
@media print{body{max-width:none;padding:0;font-size:10.2pt}.lead{font-size:12.5pt}h1{font-size:19pt}h2{font-size:12.5pt}
figure,.kpi,.line-card,table.facts,.note-box{break-inside:avoid}h2{break-after:avoid}.sources summary{display:none}}
</style>"""


def esc(text):
    return html.escape(str(text or ""), quote=True)


def kst_date(value):
    try:
        return datetime.fromisoformat(value).astimezone(KST).strftime("%Y-%m-%d")
    except (TypeError, ValueError):
        return ""


class Notes:
    """Numbered source list in first-citation order; the company context is one entry."""

    def __init__(self, value, safe_url):
        self.safe_url = safe_url
        self.titles = {s.get("page_url"): s.get("title") for s in value.get("sources", [])}
        self.order = []

    def cite(self, claim):
        numbers = []
        for evidence in claim.get("evidence") or []:
            url = evidence.get("source_url")
            if url != CONTEXT_URL and not self.safe_url(url):
                continue
            if url not in self.order:
                self.order.append(url)
            number = self.order.index(url) + 1
            if number not in numbers:
                numbers.append(number)
        return ('<sup>' + ",".join(f'<a href="#src-{n}">{n}</a>' for n in numbers) + '</sup>') if numbers else ""

    def html(self, open_list):
        if not self.order:
            return []
        items = []
        for n, url in enumerate(self.order, 1):
            title = esc(self.titles.get(url) or ("등록된 기업 기본정보" if url == CONTEXT_URL else urlsplit(url).hostname))
            body = title if url == CONTEXT_URL else f'<a href="{self.safe_url(url)}" rel="noopener noreferrer">{title}</a>'
            items.append(f'<li id="src-{n}">{body}</li>')
        return [f'<details class="sources"{" open" if open_list else ""}><summary>출처 보기</summary><ol>', *items, '</ol></details>']


def bar_svg(spec):
    """Grouped (or stacked) bars with value labels; negatives hang below the zero line."""
    cats, series, stacked = spec["categories"], spec["series"], spec.get("kind") == "stack"
    width, height, left, right, top, bottom = 320, 168, 8, 8, 18, 26
    if stacked:
        totals = [sum(v or 0 for v in (s["values"][i] for s in series)) for i in range(len(cats))]
        high, low = max(totals + [0]), 0
    else:
        values = [v for s in series for v in s["values"] if v is not None]
        high, low = max(values + [0]), min(values + [0])
    span = (high - low) or 1
    plot = height - top - bottom
    y = lambda v: top + (high - v) / span * plot
    group = (width - left - right) / max(len(cats), 1)
    bar = min(28, group * (0.5 if stacked else 0.7) / (1 if stacked else max(len(series), 1)))
    fmt = lambda v: f"{v:,}"
    parts = [f'<line x1="{left}" x2="{width - right}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="#c9d2d5" stroke-width="1"/>']
    for i, cat in enumerate(cats):
        cx = left + group * (i + 0.5)
        if stacked:
            base = 0
            for n, s in enumerate(series):
                v = s["values"][i] or 0
                parts.append(f'<rect x="{cx - bar / 2:.1f}" y="{y(base + v):.1f}" width="{bar:.1f}" height="{abs(y(base) - y(base + v)):.1f}" fill="{SERIES[n % 3]}"/>')
                base += v
            parts.append(f'<text x="{cx:.1f}" y="{y(base) - 4:.1f}" text-anchor="middle" font-size="10" fill="#3c4d54">{fmt(round(base, 2))}</text>')
        else:
            start = cx - bar * len(series) / 2
            for n, s in enumerate(series):
                v = s["values"][i]
                if v is None:
                    continue
                x = start + n * bar
                top_y, bottom_y = (y(v), y(0)) if v >= 0 else (y(0), y(v))
                parts.append(f'<rect x="{x + 1:.1f}" y="{top_y:.1f}" width="{bar - 2:.1f}" height="{max(bottom_y - top_y, 1):.1f}" rx="2" fill="{SERIES[n % 3]}"/>')
                label_y = top_y - 4 if v >= 0 else bottom_y + 11
                parts.append(f'<text x="{x + bar / 2:.1f}" y="{label_y:.1f}" text-anchor="middle" font-size="10" fill="#3c4d54">{fmt(v)}</text>')
        parts.append(f'<text x="{cx:.1f}" y="{height - 8}" text-anchor="middle" font-size="10.5" fill="#64757b">{esc(cat)}</text>')
    label = ", ".join(f'{s["name"]} {cats[-1]} {fmt(s["values"][-1])}{spec["unit"]}' for s in series if s["values"] and s["values"][-1] is not None)
    return (f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="{esc(spec["title"])}: {esc(label)}" '
            f'font-family="Noto Sans KR, Noto Sans CJK KR, sans-serif">{"".join(parts)}</svg>')


def figure(spec):
    legend = "" if len(spec["series"]) < 2 else '<div class="legend">' + "".join(
        f'<i style="background:{SERIES[n % 3]}"></i>{esc(s["name"])}' for n, s in enumerate(spec["series"])) + '</div>'
    return f'<figure><figcaption>{esc(spec["title"])} <span class="unit">(단위: {esc(spec["unit"])})</span></figcaption>{legend}{bar_svg(spec)}</figure>'


def business_number(value):
    digits = re.sub(r"\D", "", str(value or ""))
    return f"{digits[:3]}-{digits[3:5]}-{digits[5:]}" if len(digits) == 10 else str(value or "")


def fact_rows(company):
    """Registered identity facts; public-registry values carry their registry and date."""
    records = company.get("publicRecords") or {}
    nps = records.get("npsEmployees") or {}
    tax = records.get("taxStatus") or {}
    staff = ""
    if nps.get("count") and nps.get("month"):
        staff = f'{esc(nps["count"])}명<span class="src">국민연금 가입 사업장 기준 · {esc(nps["month"])}</span>'
    elif company.get("employeeCount"):
        staff = f'{esc(company["employeeCount"])}명<span class="src">등록 정보</span>'
    status = ""
    if tax.get("value"):
        checked = str(tax.get("collectedAt") or "")[:10]
        status = f'{esc(tax["value"])}<span class="src">국세청 사업자 상태{" · " + esc(checked) + " 조회" if checked else ""}</span>'
    homepage = str(company.get("homepage") or "")
    rows = [("법인명", esc(company.get("name"))), ("대표자", esc(company.get("ceo"))),
            ("사업자번호", esc(business_number(company.get("bizNo")))), ("설립일", esc(company.get("foundedDate"))),
            ("업종", esc(company.get("ksicName") if company.get("ksicName") not in (None, "", "None") else company.get("industry"))),
            ("시장·규모", esc(" · ".join(x for x in (company.get("market"), company.get("companySize")) if x and x != "None"))),
            ("본사", esc(company.get("address"))), ("홈페이지", esc(homepage)),
            ("임직원 수", staff), ("사업자 상태", status)]
    rows = [(k, v) for k, v in rows if v]
    if not rows:
        return []
    cells = []
    for i in range(0, len(rows), 2):
        pair = rows[i:i + 2]
        cells.append("<tr>" + "".join(f"<th>{k}</th><td>{v}</td>" for k, v in pair) + ("<th></th><td></td>" if len(pair) == 1 else "") + "</tr>")
    return ['<table class="facts">', *cells, '</table>']


def staff_tile(company):
    nps = (company.get("publicRecords") or {}).get("npsEmployees") or {}
    if nps.get("count") and nps.get("month"):
        return {"label": f"인원 ({nps['month']})", "value": f"{nps['count']}명", "note": "국민연금 사업장 기준"}
    return None


def render(value, *, brand_svg, safe_url, logo_src=None, print_mode=False, charts=None, extra_css=""):
    company = value.get("company") or {}
    report = value.get("report") or {}
    name = esc(company.get("name"))
    notes = Notes(value, safe_url)
    visuals = charts or {"charts": [], "tiles": []}
    as_of = kst_date(value.get("analysis_cutoff"))
    policy = esc(value.get("pipeline_revision") or "") + "|" + esc((value.get("evidence_window") or {}).get("start") or "")
    logo = f'<img class="company-logo" src="{esc(logo_src)}" alt="{name} 로고">' if logo_src else ""
    parts = [f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="digest-policy" content="{policy}">'
             f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{name} | Digest 기업분석 리포트</title>{CSS}{extra_css}</head><body>',
             f'<header><span class="brand" aria-label="Digest">{brand_svg}</span>{logo}</header>',
             '<div class="eyebrow">Digest 기업분석 리포트</div>', f'<h1>{name}</h1>',
             f'<div class="period">{esc(value.get("report_year"))}년 {esc(value.get("report_quarter"))}분기{" · 작성 기준 " + as_of if as_of else ""}</div>']

    headline = report.get("headline") or {}
    if headline.get("text"):
        parts.append(f'<p class="lead">{esc(headline["text"])}{notes.cite(headline)}</p>')
    points = [p for p in report.get("key_points") or [] if str(p.get("text") or "").strip()]
    if points:
        parts.append('<ul class="points">' + "".join(f'<li>{esc(p["text"])}{notes.cite(p)}</li>' for p in points) + '</ul>')
    tiles = list(visuals["tiles"][:3])
    staff = staff_tile(company)
    if staff:
        tiles.append(staff)
    if tiles:
        parts.append('<div class="kpis">')
        for tile in tiles[:4]:
            note = tile.get("note") or ("공시 수치로 계산" if tile.get("computed") else "공시 원문")
            parts.append(f'<div class="kpi"><div class="label">{esc(tile["label"])}</div><div class="value">{esc(tile["value"])}</div><div class="note">{esc(note)}</div></div>')
        parts.append('</div>')

    by_topic = {}
    for section in report.get("sections") or []:
        claims = [c for c in section.get("claims") or [] if str(c.get("text") or "").strip()]
        if claims:
            by_topic.setdefault(section.get("topic"), []).extend(claims)
    number = 0
    chart_by_id = {c["id"]: c for c in visuals["charts"]}

    def open_section(title):
        nonlocal number
        number += 1
        parts.append(f'<section><h2><span class="n">{number}</span>{esc(title)}</h2>')

    def paragraphs(topics):
        for topic in topics:
            for claim in by_topic.get(topic, []):
                parts.append(f'<p>{esc(claim["text"])}{notes.cite(claim)}</p>')

    for key, title, topics in GROUPS:
        has_text = any(by_topic.get(t) for t in topics)
        if key == "overview":
            rows = fact_rows(company)
            if not (rows or has_text):
                continue
            open_section(title)
            parts.extend(rows)
            paragraphs(topics)
        elif key == "business":
            lines = [l for l in report.get("business_lines") or [] if l.get("name")]
            if not (lines or has_text or value.get("_map")):
                continue
            open_section(title)
            if value.get("_map"):
                parts.append(value["_map"])
            if lines:
                parts.append('<div class="lines">')
                for line in lines:
                    keywords = " · ".join(esc(k) for k in line.get("keywords") or [])
                    parts.append(f'<div class="line-card"><b>{esc(line["name"])}{notes.cite(line)}</b><span>{esc(line.get("text"))}</span>'
                                 + (f'<div class="kw">{keywords}</div>' if keywords else "") + '</div>')
                parts.append('</div>')
            paragraphs(topics)
        elif key == "changes":
            insights = [i for i in report.get("insights") or [] if str(i.get("text") or "").strip()]
            if not (has_text or insights):
                continue
            open_section(title)
            paragraphs(topics)
            for item in insights:
                parts.append(f'<div class="note-box"><span class="tag">해석</span>{esc(item["text"])}{notes.cite(item)}</div>')
        elif key == "finance":
            figures = [chart_by_id[i] for i in ("revenue", "profit") if i in chart_by_id]
            if not (has_text or figures):
                continue
            open_section(title)
            if figures:
                parts.append('<div class="charts">' + "".join(figure(f) for f in figures) + '</div>')
            paragraphs(topics)
        elif key == "stability":
            figures = [chart_by_id[i] for i in ("structure",) if i in chart_by_id]
            if not (has_text or figures):
                continue
            open_section(title)
            if figures:
                parts.append('<div class="charts">' + "".join(figure(f) for f in figures) + '</div>')
            paragraphs(topics)
        else:
            if not has_text:
                continue
            open_section(title)
            paragraphs(topics)
        parts.append('</section>')

    materials = [(safe_url(item.get("url")), item) for item in value.get("ir_materials") or []]
    materials = [(url, item) for url, item in materials if url]
    if materials:
        open_section("IR 자료")
        parts.extend(f'<p class="ir"><a href="{url}" rel="noopener noreferrer">{esc(item.get("title"))}</a></p>' for url, item in materials)
        parts.append('</section>')
    parts.extend(notes.html(print_mode))
    parts.append('<p class="foot">공시·회사 공식자료·공공 데이터를 근거로 작성했습니다. 해석은 확인된 사실과 구분해 표시했습니다.</p>')
    parts.append('</body></html>')
    return "\n".join(parts)
