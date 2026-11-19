"""Publish company-only HTML. Account context and API payloads stay private."""
from __future__ import annotations
from .tool_runtime import instrument

import html
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, unquote, urlsplit
from uuid import UUID
from .quality import assess
from .freshness import current_policy, start as evidence_start, today as evidence_today
from .quality import PIPELINE_REVISION
from .public import without_hidden_sources


def public_root():
    return Path(os.getenv("DIGEST_PUBLIC_DIR", "outputs/public")).resolve()


def report_path(value):
    company_id = str(UUID(value["companyId"]))
    year, quarter = int(value["report_year"]), int(value["report_quarter"])
    if not 2015 <= year <= 2100 or quarter not in range(1, 5):
        raise ValueError("invalid publication period")
    name = unicodedata.normalize("NFKC", value["company"].get("name") or "company")
    name = re.sub(r"[^\w(). -]", "_", name).strip(" .") or "company"
    name = name.encode()[:150].decode(errors="ignore")
    return f"{company_id}/{year}_q{quarter}/{name}_{year}_q{quarter}.html"


def safe_url(value):
    text = str(value or "")
    try:
        parsed = urlsplit(text)
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username and not parsed.password:
            return html.escape(text, quote=True)
    except ValueError:
        pass
    return ""


def escape(text):
    return html.escape(str(text or ""), quote=True)


def page_head(value, extra_css=""):
    company = escape(value["company"].get("name"))
    cutoff = value.get("analysis_cutoff")
    as_of = ""
    if cutoff:
        try: as_of = " · 작성 기준 " + datetime.fromisoformat(cutoff).astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d")
        except ValueError: pass
    brand = '<strong>Digest</strong>'
    logo = safe_url((value.get("logo") or {}).get("image_url"))
    company_logo = f'<img class="company-logo" src="{logo}" alt="{company} 로고">' if logo else f'<span class="company-name">{company}</span>'
    policy = escape(value.get("pipeline_revision") or "") + "|" + escape((value.get("evidence_window") or {}).get("start") or "")
    return [f'<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="digest-policy" content="{policy}"><meta name="viewport" content="width=device-width, initial-scale=1"><title>{company} | Digest 기업분석 리포트</title>',
        '<style>*{box-sizing:border-box}body{max-width:760px;margin:0 auto;padding:24px 22px 48px;font:19px/1.85 system-ui,-apple-system,"Noto Sans KR",sans-serif;color:#192d36;background:#fff;word-break:keep-all;overflow-wrap:anywhere}header{display:flex;align-items:center;justify-content:space-between;gap:24px;padding:14px 0 24px;border-bottom:1px solid #e3e9e8}.brand{color:#183c35;flex:0 0 auto}.brand svg{width:116px;height:auto}.company-logo{max-width:145px;max-height:58px;object-fit:contain}.company-name{font-size:17px;font-weight:700}.eyebrow{font-size:15px;color:#4e6c63;margin-top:30px}h1{font-size:32px;line-height:1.4;letter-spacing:-1px;margin:10px 0 8px}h2{font-size:24px;line-height:1.55;margin:34px 0 12px;letter-spacing:-.5px}p{margin:12px 0 18px}.period{font-size:16px;color:#667570;margin-bottom:30px}a{color:#18745e;text-underline-offset:4px}.sources{font-size:15px;margin:12px 0 24px;color:#64756f}.sources summary{cursor:pointer;padding:6px 0}.sources ul{margin:8px 0;padding-left:20px}.sources li{padding:5px 0}.ir a{display:block;padding:16px;border:1px solid #dde7e1;border-radius:12px;text-decoration:none;font-size:17px}@media(min-width:700px){body{padding:36px 40px 64px}h1{font-size:38px}}@media(max-width:360px){body{padding:20px 18px 40px}.brand svg{width:100px}.company-logo{max-width:120px}}</style>' + extra_css + '</head><body>',
        f'<header><span class="brand" aria-label="Digest">{brand}</span>{company_logo}</header>',
        '<div class="eyebrow">Digest 기업분석 리포트</div>', f'<h1>{company}</h1>',
        f'<div class="period">{value["report_year"]}년 {value["report_quarter"]}분기{as_of}</div>']


def references_html(claims, titles):
    references = {}
    for claim in claims:
        for evidence in claim.get("evidence",[]):
            if evidence.get("source_url") == "urn:digest:company-context":
                references["company-context"] = titles.get("urn:digest:company-context") or "등록된 기업 기본정보"
                continue
            url = safe_url(evidence.get("source_url"))
            if url:
                references[url] = titles.get(evidence.get("source_url")) or urlsplit(evidence["source_url"]).hostname
    if not references:
        return []
    parts = ['<details class="sources"><summary>출처 보기</summary><ul>']
    for url,title in references.items():
        parts.append(f'<li>{escape(title)}</li>' if url == 'company-context' else f'<li><a href="{url}" rel="noopener noreferrer">{escape(title)}</a></li>')
    parts.append('</ul></details>')
    return parts


def sections_html(value, titles):
    parts = []
    for section in value.get("report", {}).get("sections", []):
        claims = [claim for claim in section.get("claims",[]) if str(claim.get("text") or "").strip()]
        if not claims:
            continue
        parts.append(f'<section><h2>{escape(section["title"])}</h2>')
        for claim in claims:
            parts.append(f'<p>{escape(claim["text"])}</p>')
        parts.extend(references_html(claims, titles))
        parts.append('</section>')
    materials = [(safe_url(item.get("url")), item) for item in value.get("ir_materials", [])]
    materials = [(url,item) for url,item in materials if url]
    if materials:
        parts.append('<section class="ir"><h2>IR 자료</h2>')
        for url,item in materials:
            parts.append(f'<p><a href="{url}" rel="noopener noreferrer">{escape(item["title"])}</a></p>')
        parts.append('</section>')
    return parts


@instrument("report.render", resource="io")
def render_report(value, *, print_mode=False):
    """One continuous report for both the public page and the printed PDF."""
    # Articles may inform the text but are never shown as its sources.
    value = without_hidden_sources(value)
    from .company_map import CSS as MAP_CSS, company_map_html
    from .formal import render
    from .metrics import charts
    header_map = company_map_html(value)
    logo = value.get("logo") or {}
    embedded = str(logo.get("data_url") or "")
    # Embedded logo: an absolute http asset URL is blocked as mixed content on the https page.
    logo_src = embedded if re.fullmatch(r"data:image/(?:png|jpeg|webp|gif|svg\+xml);base64,[A-Za-z0-9+/=]+", embedded) else safe_url(logo.get("image_url"))
    brand = '<strong>Digest</strong>'
    return render({**value, "_map": header_map}, brand_svg=brand, safe_url=safe_url, logo_src=logo_src,
                  print_mode=print_mode, charts=charts(value.get("metrics") or {}), extra_css=MAP_CSS if header_map else "")


def render_legacy(value):
    report = value.get("report", {})
    if value.get("data_profile") and report.get("headline"):
        return render_adaptive(value)
    titles = {source.get("page_url"):source.get("title") for source in value.get("sources",[])}
    # Validated business lines still draw the header map when the headline was rejected.
    from .company_map import CSS as MAP_CSS, company_map_html
    header_map = company_map_html(value)
    parts = page_head(value, MAP_CSS if header_map else "") + ([header_map] if header_map else []) + sections_html(value, titles)
    parts.append('</body></html>')
    return '\n'.join(parts)


# Pinned, integrity-checked chart runtime. Without it the same values remain as tables.
ECHARTS_URL = "https://cdn.jsdelivr.net/npm/echarts@5.6.0/dist/echarts.simple.min.js"
ECHARTS_SRI = "sha384-MNiRmo9jv0mx+mw8UeDOqUkqhLk3e9K1eT5u+Pc8WerzmPjq1pboLtMSKDCPRHq3"
# Detail longer than about one mobile screen folds even when the evidence profile was sparse.
FOLD_CHARACTERS = 900
# Series slots validated for adjacent CVD separation and 3:1 contrast on #fff.
SERIES = ["#0f8a68", "#6250d6", "#eb6834"]
ADAPTIVE_CSS = ('<style>.basis{font-size:15px;color:#64756f;margin:-18px 0 22px}.headline{font-size:22px;line-height:1.6;font-weight:700;margin:0 0 22px;letter-spacing:-.4px}'
    '.kpis{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:0 0 8px}.kpi{border:1px solid #e3e9e8;border-radius:12px;padding:12px 14px}'
    '.kpi .label{font-size:14px;line-height:1.45;color:#64756f}.kpi .value{font-size:24px;font-weight:700;line-height:1.4;margin-top:4px}.kpi .note{font-size:12px;color:#7a8a85}'
    'figure{margin:26px 0 8px}figcaption{font-size:17px;font-weight:700;margin-bottom:2px}.unit{font-size:13px;color:#64756f}.chart{width:100%;height:230px}'
    '.table-view{font-size:14px;color:#52514e}.table-view summary{cursor:pointer;padding:4px 0}.table-view table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}'
    '.table-view th,.table-view td{border-bottom:1px solid #e3e9e8;padding:6px 4px;text-align:right}.table-view th:first-child,.table-view td:first-child{text-align:left}'
    '.points ul,.insights ul{margin:8px 0 0;padding-left:22px}.points li,.insights li{margin:0 0 10px}.insights .note{font-size:15px;color:#64756f;margin:4px 0 8px}'
    '.timeline ol{list-style:none;margin:8px 0;padding:0}.timeline li{display:flex;gap:12px;padding:8px 0;border-bottom:1px solid #eef2f1;font-size:17px;line-height:1.55}'
    '.timeline time{flex:0 0 auto;font-size:14px;color:#64756f;padding-top:2px;font-variant-numeric:tabular-nums}'
    '.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:14px;color:#52514e;margin:4px 0 0}.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}'
    '.lines{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:8px 0 4px}.line{border:1px solid #e3e9e8;border-radius:12px;padding:12px 14px}'
    '.line b{display:block;font-size:17px;line-height:1.45}.line span{display:block;font-size:15px;line-height:1.55;color:#52514e;margin-top:4px}'
    '.timeline .by{flex:0 0 auto;font-size:14px;color:#64756f;padding-top:2px;max-width:6.5em;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}'
    '.full-report{margin-top:28px;border-top:1px solid #e3e9e8;padding-top:20px}.full-report>summary{cursor:pointer;list-style:none;text-align:center;padding:14px;border:1px solid #cbded7;border-radius:12px;font-size:18px;font-weight:600;background:#f4f8f6}'
    '.full-report>summary::-webkit-details-marker{display:none}.full-report[open]>summary{margin-bottom:12px}</style>')
CHART_SCRIPT = """document.addEventListener('DOMContentLoaded',function(){if(!window.echarts)return;var specs=JSON.parse(document.getElementById('digest-charts').textContent);
var colors=%s,ink='#52514e',muted='#64756f',grid='#e3e9e8',fmt=function(v){return v==null?'-':v.toLocaleString('ko-KR')};
specs.forEach(function(s){var el=document.getElementById('chart-'+s.id);if(!el)return;var last=s.categories.length-1;
var chart=echarts.init(el,null,{renderer:'canvas'});chart.setOption({animation:false,color:colors,textStyle:{fontFamily:'system-ui,-apple-system,"Noto Sans KR",sans-serif',color:ink},
grid:{left:4,right:8,top:18,bottom:4,containLabel:true},
tooltip:{trigger:'axis',axisPointer:{type:'shadow'},valueFormatter:function(v){return fmt(v)+s.unit}},
xAxis:{type:'category',data:s.categories,axisTick:{show:false},axisLine:{lineStyle:{color:'#c3c2b7'}},axisLabel:{color:muted,fontSize:12}},
yAxis:{type:'value',splitLine:{lineStyle:{color:grid,width:1,type:'solid'}},axisLabel:{color:muted,fontSize:12,formatter:fmt}},
series:s.series.map(function(x,n){return{name:x.name,type:'bar',stack:s.kind==='stack'?'total':undefined,barMaxWidth:24,barGap:'20%%',
itemStyle:{borderColor:'#fff',borderWidth:s.kind==='stack'?1:0},
data:x.values.map(function(v,i){return{value:v,itemStyle:{borderRadius:s.kind==='stack'?0:(v<0?[0,0,4,4]:[4,4,0,0])},
label:{show:i===last&&n===0&&s.kind!=='stack',position:v<0?'bottom':'top',color:ink,fontSize:12,formatter:function(p){return fmt(p.value)}}}})}})});
var view=el.parentNode.querySelector('.table-view');if(view)view.removeAttribute('open');window.addEventListener('resize',function(){chart.resize()})})});"""

# The served reports run exactly this inline renderer and the pinned chart runtime;
# the response CSP allows only those two scripts by hash and URL.
CHART_SCRIPT_TEXT = CHART_SCRIPT % json.dumps(SERIES)
CHART_SCRIPT_HASH = "sha256-" + base64.b64encode(hashlib.sha256(CHART_SCRIPT_TEXT.encode()).digest()).decode()
INSIGHT_CSP_EXTRA = "; font-src 'self'"  # the responsive page links the typeface this server publishes
REPORT_CSP = ("default-src 'none'; img-src https: http: data:; style-src 'unsafe-inline'; "
              f"script-src {ECHARTS_URL} '{CHART_SCRIPT_HASH}'; base-uri 'none'")


def data_basis(value):
    sources = value.get("sources", [])
    count = lambda kinds: len({s.get("page_url") for s in sources if s.get("kind") in kinds})
    annual = (value.get("metrics") or {}).get("annual")
    items = [f"공시 재무 {len(annual['periods'])}개년" if annual else "",
             f"기사 {count({'stored_news'})}건" if count({"stored_news"}) else "",
             f"공식 자료 {count({'official_website','cached_official_website','company_brochure','product_document','issuer_ir_pdf'})}건"
             if count({"official_website","cached_official_website","company_brochure","product_document","issuer_ir_pdf"}) else "",
             "사업보고서" if count({"regulatory_filing"}) else "",
             f"웹 조사 {count({'web_search_page'})}건" if count({"web_search_page"}) else ""]
    items = [item for item in items if item]
    return " · ".join(items) + " 기반" if items else ""


def chart_html(spec):
    title = escape(spec["title"])
    cell = lambda v: "-" if v is None else f"{v:,}"
    rows = "".join('<tr><td>' + escape(c) + '</td>' + "".join('<td>' + cell(s["values"][i]) + '</td>' for s in spec["series"]) + '</tr>'
                   for i, c in enumerate(spec["categories"]))
    summary = ", ".join(f'{s["name"]} {spec["categories"][-1]} {s["values"][-1]:,}{spec["unit"]}' for s in spec["series"] if s["values"][-1] is not None)
    # The simple ECharts bundle has no legend component; an HTML key names every series.
    legend = "" if len(spec["series"]) < 2 else '<div class="legend">' + "".join(
        f'<span><i style="background:{SERIES[n]}"></i>{escape(s["name"])}</span>' for n, s in enumerate(spec["series"])) + '</div>'
    return (f'<figure><figcaption>{title} <span class="unit">(단위: {escape(spec["unit"])})</span></figcaption>{legend}'
            f'<div class="chart" id="chart-{escape(spec["id"])}" role="img" aria-label="{title}: {escape(summary)}"></div>'
            f'<details class="table-view" open><summary>표로 보기</summary><table><thead><tr><th>기간</th>'
            + "".join(f'<th>{escape(s["name"])}</th>' for s in spec["series"]) + f'</tr></thead><tbody>{rows}</tbody></table></details></figure>')


def timeline_html(value):
    """Dated headlines that the verified news section cites; no model text."""
    cited = {e.get("source_url") for s in value.get("report", {}).get("sections", []) if s.get("topic") in {"news_highlights", "quarter_changes"}
             for c in s.get("claims", []) for e in c.get("evidence", [])}
    # Relative hints ("1주 전") never become dates; such items show the publisher instead.
    items = [a for a in value.get("db_articles", []) if a.get("url") in cited and safe_url(a.get("url"))]
    items = sorted(items, key=lambda a: a.get("published_at") or "", reverse=True)[:3]
    if not items:
        return []
    parts = ['<section class="timeline"><h2>최근 소식</h2><ol>']
    for a in items:
        when = (f'<time datetime="{escape(a["published_at"])}">{escape(a["published_at"].replace("-", "."))}</time>' if a.get("published_at")
                else f'<span class="by">{escape(a.get("publisher") or urlsplit(a["url"]).hostname)}</span>')
        parts.append(f'<li>{when}<a href="{safe_url(a["url"])}" rel="noopener noreferrer">{escape(a["title"])}</a></li>')
    parts.append('</ol></section>')
    return parts


def render_adaptive(value):
    """First screen by type: headline -> KPI/charts (quantitative) -> key points -> insights; detail folds when rich."""
    from .metrics import charts
    report, profile = value["report"], value["data_profile"]
    titles = {source.get("page_url"):source.get("title") for source in value.get("sources",[])}
    visuals = charts(value.get("metrics") or {})
    from .company_map import CSS as MAP_CSS, company_map_html
    header_map = company_map_html(value)
    parts = page_head(value, ADAPTIVE_CSS + (MAP_CSS if header_map else ""))
    if header_map: parts.append(header_map)
    basis = data_basis(value)
    if basis: parts.append(f'<p class="basis">{escape(basis)}</p>')
    parts.append(f'<p class="headline">{escape(report["headline"]["text"])}</p>')
    if visuals["tiles"]:
        parts.append('<div class="kpis">')
        for tile in visuals["tiles"]:
            note = " · ".join(filter(None, (tile.get("note"), "공시 수치로 계산" if tile["computed"] else "공시 원문")))
            note = f'<div class="note">{escape(note)}</div>'
            parts.append(f'<div class="kpi"><div class="label">{escape(tile["label"])}</div><div class="value">{escape(tile["value"])}</div>{note}</div>')
        parts.append('</div>')
    for spec in visuals["charts"]:
        parts.append(chart_html(spec))
    if report.get("business_lines"):
        parts.append('<section class="business"><h2>사업 구성</h2><div class="lines">')
        parts.extend(f'<div class="line"><b>{escape(line["name"])}</b><span>{escape(line["text"])}</span></div>' for line in report["business_lines"])
        parts.append('</div></section>')
    summary_claims = [report["headline"], *report.get("business_lines", []), *report.get("key_points", [])]
    if report.get("key_points"):
        parts.append('<section class="points"><h2>핵심 요약</h2><ul>')
        parts.extend(f'<li>{escape(point["text"])}</li>' for point in report["key_points"])
        parts.append('</ul>')
        parts.extend(references_html(summary_claims, titles))
        parts.append('</section>')
    if report.get("insights"):
        parts.append('<section class="insights"><h2>시사점</h2><p class="note">확인된 사실을 바탕으로 한 해석입니다.</p><ul>')
        parts.extend(f'<li>{escape(item["text"])}</li>' for item in report["insights"])
        parts.append('</ul>')
        parts.extend(references_html(report["insights"], titles))
        parts.append('</section>')
    if profile.get("data_mode") == "qualitative":
        parts.extend(timeline_html(value))
    detail = sections_html(value, titles)
    body = sum(len(c.get("text") or "") for s in report.get("sections", []) for c in s.get("claims", []))
    if detail and (profile.get("volume") == "rich" or body > FOLD_CHARACTERS):
        parts.append('<details class="full-report"><summary>자세히 보기</summary>')
        parts.extend(detail)
        parts.append('</details>')
    else:
        parts.extend(detail)
    if visuals["charts"]:
        data = json.dumps(visuals["charts"], ensure_ascii=False).replace("<", "\\u003c")
        parts.append(f'<script type="application/json" id="digest-charts">{data}</script>')
        parts.append(f'<script src="{ECHARTS_URL}" integrity="{ECHARTS_SRI}" crossorigin="anonymous" defer></script>')
        parts.append('<script>' + CHART_SCRIPT_TEXT + '</script>')
    parts.append('</body></html>')
    return '\n'.join(parts)


def atomic_write(target, body):
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(body)
        temporary.replace(target)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


@instrument("report.publish", resource="io")
def publish_report(value):
    """Publish before advertising a URL. No collection, model call or TTL reset."""
    base = os.getenv("DIGEST_PUBLIC_BASE_URL", "").rstrip("/")
    quality = assess(value)
    value = {**value, "quality": quality}
    supported = bool(value.get("report", {}).get("sections") or value.get("ir_materials"))
    if not base or not safe_url(base) or not supported or not quality["passed"] or not current_policy(value):
        return {**value, "report_url": None, "report_is_deliverable": False}
    relative = report_path(value)
    target = public_root() / relative
    result = {**value, "report_url": base + '/' + quote(relative, safe='/'), "report_is_deliverable": True}
    logo = dict(value.get("logo") or {})
    embedded = logo.get("data_url") or ""
    match = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif|svg\+xml));base64,([A-Za-z0-9+/=]+)", embedded)
    if match:
        extension = {"image/png":"png","image/jpeg":"jpg","image/webp":"webp","image/gif":"gif","image/svg+xml":"svg"}[match[1]]
        image = base64.b64decode(match[2], validate=True)
        if len(image) <= 2*1024*1024:
            asset = target.parent / ("company-logo." + extension)
            atomic_write(asset, image)
            logo.setdefault("origin_image_url", logo.get("image_url"))
            logo["image_url"] = base + '/' + quote(str(asset.relative_to(public_root())), safe='/')
            result["logo"] = logo
    atomic_write(target, render_report(result).encode('utf-8'))
    if value.get("insight_model"):
        # The responsive report (one self-contained file, typeface embedded) beside the legacy page. It is additive:
        # a rendering failure keeps the legacy page and its URL.
        try:
            from . import design
            year, quarter = int(value["report_year"]), int(value["report_quarter"])
            # The server only serves names ending _<year>_q<quarter>.html whose head carries the policy marker.
            insight_relative = relative[:-len(f"_{year}_q{quarter}.html")] + f"_insight_{year}_q{quarter}.html"
            policy = (value.get("pipeline_revision") or "") + "|" + ((value.get("evidence_window") or {}).get("start") or "")
            atomic_write(public_root() / insight_relative,
                         design.render(value["insight_model"], font_css=design.font_css(), policy=policy).encode("utf-8"))
            result["insight_url"] = base + '/' + quote(insight_relative, safe='/')
        except Exception as exc:
            import logging
            logging.getLogger(__name__).warning("Insight page not published (%s)", type(exc).__name__)
    return result


def read_public_file(url_path):
    """Only report HTML, the verified company logo and the shared typeface; no JSON or directories."""
    if not safe_url(os.getenv("DIGEST_PUBLIC_BASE_URL", "")):
        raise FileNotFoundError
    path = unquote(urlsplit(url_path).path)
    from . import design
    if path == design.font_path():
        return design.FONT_FILE.read_bytes(), 'font/woff2'
    match = re.fullmatch(r"/([0-9a-f-]{36})/(20\d{2})_q([1-4])/([^/]+)", path)
    if not match or str(UUID(match[1])) != match[1]:
        raise FileNotFoundError
    filename = match[4]
    if filename.endswith(f'_{match[2]}_q{match[3]}.html'):
        media_type = 'text/html; charset=utf-8'
    elif re.fullmatch(r'company-logo\.(png|jpg|webp|gif|svg)',filename):
        media_type = {'png':'image/png','jpg':'image/jpeg','webp':'image/webp','gif':'image/gif','svg':'image/svg+xml'}[filename.rsplit('.',1)[1]]
    else:
        raise FileNotFoundError
    root = public_root()
    target = (root / path.lstrip('/')).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        raise FileNotFoundError
    body = target.read_bytes()
    if media_type.startswith('text/html'):
        marker = f'<meta name="digest-policy" content="{PIPELINE_REVISION}|{evidence_start(evidence_today()).isoformat()}">'.encode()
        if marker not in body[:1024]:
            raise FileNotFoundError
    return body, media_type


def read_public_report(url_path):
    body, media_type = read_public_file(url_path)
    if not media_type.startswith('text/html'):
        raise FileNotFoundError
    return body
