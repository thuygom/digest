"""Responsive company-report page from the web design handover (content model -> one HTML file).

Charts and diagrams are drawn by code from structured data (steps, inputs, outputs). No image
generation API is called: the design example's company-specific illustrations are imitated with
SVG templates (concentric scope, Venn, input -> centre -> output, step flows).
"""
from __future__ import annotations

import re
from html import escape

from pathlib import Path

from . import dsnicons as icons
from . import dsnres
from .dsncss import CSS

# 사업 방향과 전망 sits right above 재무 현황과 안정성 and carries 최근 변화 (2026-11-18).
ORDER = ("identity", "insight", "business", "product", "relations", "outlook", "scale",
         "similar", "trends", "industry", "governance")  # 지배구조와 계열 last (2026-11-18)
TITLES = {"identity": "기업 개요", "insight": "만나면 건넬 한마디", "business": "사업과 주요상품", "product": "주요상품 실적과 추이",
          "recent": "최근 변화", "relations": "주요 거래 관계", "scale": "재무 현황과 안정성",
          "stability": "거래 안정성", "governance": "지배구조와 계열", "similar": "경쟁 환경과 비슷한 기업",
          "outlook": "사업 방향과 전망", "industry": "업종 맥락", "trends": "업계 동향"}
# The design supplies icons for seven sections; the others borrow a neighbour's.
DISCLAIMER = "※ 이 콘텐츠는 인공지능 기반 언어 모델을 사용하여 생성되었으며, 정보의 정확성이나 완전성이 보장되지 않을 수 있습니다."
BRAND = '<span class="block" role="img" aria-label="Digest" style="height:26px;font-weight:700">Digest</span>'
ICON_OF = {"scale": "규모와 재무", "insight": "최근 변화와 이유", "recent": "최근 변화와 이유", "product": "규모와 재무", "relations": "사업과 주요상품", "governance": "기업 개요", "industry": "최근 변화와 이유", "trends": "최근 변화와 이유"}

SEC = "scroll-mt-20 rounded-2xl bg-card p-7 sm:p-8 print:break-before-auto print:rounded-none print:p-0 print:pt-6"
H2 = "flex break-after-avoid items-center gap-2.5 text-[24px] font-extrabold tracking-[-0.02em] sm:text-[26px]"
STACK = ("[&amp;&gt;*+*]:relative [&amp;&gt;*+*]:mt-20 [&amp;&gt;*+*]:before:absolute [&amp;&gt;*+*]:before:inset-x-0 "
         "[&amp;&gt;*+*]:before:-top-10 [&amp;&gt;*+*]:before:border-t [&amp;&gt;*+*]:before:border-border")
SUP = "ml-0.5 text-[12px] font-semibold text-link"
CAPTION = "text-[17px] font-bold tracking-[-0.01em] text-ink-2"
MUTED = "text-[14px] text-muted-foreground"
PRIMARY, SECOND = "#0099EE", "#85CDFF"
PRODUCT = "기업 인사이트"  # one place for the product name


def esc(value):
    return escape(str(value if value is not None else ""))


class Cites:
    """Source numbers: the same document once, numbered in order of first citation."""

    def __init__(self, sources, urls=None):
        self.sources = {str(k): v for k, v in (sources or {}).items()}
        self.urls = {str(k): v for k, v in (urls or {}).items() if str(v).startswith("https://")}
        self.titles, self.number, self.links = [], {}, {}

    def sup(self, cite):
        numbers = set()
        for key in cite or []:
            title = self.sources.get(str(key))
            if not title:
                continue
            folded = re.sub(r"\s+", " ", title).strip()
            if folded not in self.number:
                self.titles.append(title)
                self.number[folded] = len(self.titles)
            # One list entry per document: it links to the first cited source that has an address.
            if self.urls.get(str(key)):
                self.links.setdefault(self.number[folded], self.urls[str(key)])
            numbers.add(self.number[folded])
        if not numbers:
            return ""
        return f'<sup class="{SUP}"><a href="#sources" class="no-underline">{",".join(map(str, sorted(numbers)))}</a></sup>'


def number_text(value):
    match = re.match(r"^\s*([-+]?[\d.,]+)\s*(.*)$", str(value))
    return (esc(match.group(1)), esc(match.group(2))) if match else (esc(value), "")


def label(value):
    value = float(value)
    return f"{value:,.1f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:,.0f}"


def bar_svg(spec):
    """Bar / grouped bar / stacked bar as inline SVG. 332x200, the size the design uses."""
    kind, years, series = spec.get("type", "bar"), spec.get("years") or [], spec.get("series") or []
    width, height, left, right, top, base = 332, 200, 4, 328, 22, 170
    values = [[float(v or 0) for v in item["values"]] for item in series]
    if kind == "stack":
        totals = [sum(col) for col in zip(*values)]
        high, low = max(totals + [1e-9]), 0.0
    else:
        flat = [v for row in values for v in row]
        high, low = max(flat + [1e-9]), min(flat + [0.0])
    span = (high - low) or 1.0
    usable = 135.0
    zero = base - (0 - low) / span * usable

    def y_of(v):
        return base - (v - low) / span * usable

    parts = [f'<svg role="img" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
             f'style="width: 100%; height: 100%; display: block;" aria-label="{esc(spec.get("title"))}">']
    for k in range(5):
        y = base - k * (base - top) / 4
        parts.append(f'<line x1="{left}" y1="{y:.0f}" x2="{right}" y2="{y:.0f}" stroke="#e5e5e5" stroke-width="1"/>')
    count = max(len(years), 1)
    band = (right - left) / count
    colors = [PRIMARY, SECOND, "#005B91", "#C7E6FA"]
    for i, year in enumerate(years):
        cx = left + band * (i + 0.5)
        if kind == "stack":
            bar, acc = 58, 0.0
            for s, row in enumerate(values):
                v = row[i]
                y1, y0 = y_of(acc + v), y_of(acc)
                parts.append(f'<rect x="{cx - bar / 2:.1f}" y="{y1:.1f}" width="{bar}" height="{max(y0 - y1, 0):.1f}" '
                             f'fill="{colors[s % 4]}"/>')
                acc += v
            parts.append(f'<text x="{cx:.1f}" y="{y_of(acc) - 6:.1f}" text-anchor="middle" font-size="12" '
                         f'font-weight="600" fill="#171717">{label((spec.get("totals") or totals)[i])}</text>')
        else:
            n = len(values)
            bar = 58 if n == 1 else 34
            gap = 3
            start = cx - (n * bar + (n - 1) * gap) / 2
            for s, row in enumerate(values):
                v = row[i]
                x = start + s * (bar + gap)
                y1, y0 = (y_of(v), zero) if v >= 0 else (zero, y_of(v))
                parts.append(f'<rect x="{x:.1f}" y="{y1:.1f}" width="{bar}" height="{max(y0 - y1, 1):.1f}" rx="3" '
                             f'fill="{colors[s % 4]}"/>')
                ty = y1 - 6 if v >= 0 else y0 + 14
                parts.append(f'<text x="{x + bar / 2:.1f}" y="{ty:.1f}" text-anchor="middle" font-size="12" '
                             f'font-weight="600" fill="#171717">{label(v)}</text>')
        parts.append(f'<text x="{cx:.1f}" y="192" text-anchor="middle" font-size="12" fill="#737373">{esc(year)}</text>')
    parts.append("</svg>")
    return "".join(parts)


def squares_svg(units, equity=False):
    """Debt-to-equity as squares, the way the design draws it (40px squares, 8px gap)."""
    if equity:
        return '<svg viewBox="0 0 40 40" class="h-10 w-10" aria-hidden="true"><rect width="40" height="40" rx="5" class="fill-chart-2"></rect></svg>'
    full, rest = int(units), units - int(units)
    count = full + (1 if rest > 0.005 else 0)
    width = max(count, 1) * 48 - 8
    rects = [f'<rect x="{i * 48}" width="40" height="40" rx="5" class="fill-primary"></rect>' for i in range(full)]
    if rest > 0.005:
        x = full * 48
        rects.append(f'<rect x="{x}" width="40" height="40" rx="5" class="fill-none stroke-primary/40" stroke-width="1.5" stroke-dasharray="4 3"></rect>')
        rects.append(f'<rect x="{x}" width="{40 * rest:.2f}" height="40" rx="5" class="fill-primary"></rect>')
    return f'<svg viewBox="0 0 {width} 40" class="h-10" aria-hidden="true" style="width: {width}px; max-width: 100%;">{"".join(rects)}</svg>'


def merge_recent(sections):
    """최근 변화 is shown inside 사업 방향과 전망: direction first, then the recent changes."""
    recent = sections.get("recent")
    if not recent:
        return sections
    merged = {key: value for key, value in sections.items() if key != "recent"}
    outlook = dict(merged.get("outlook") or {})
    outlook["prose"] = list(outlook.get("prose") or []) + list(recent.get("prose") or [])
    for key, value in recent.items():
        if key != "prose" and value and not outlook.get(key):
            outlook[key] = value
    merged["outlook"] = outlook
    return merged


class Page:
    def __init__(self, model):
        self.model = model
        self.cites = Cites(model.get("sources"), model.get("source_urls"))

    # -- text blocks -------------------------------------------------------------------------
    def prose(self, items):
        paragraphs = "".join(f"<p>{esc(p['text'])}{self.cites.sup(p.get('cite'))}</p>" for p in items or [] if p.get("text"))
        return ('<div class="max-w-[70ch] space-y-3 text-[16px] text-ink-2 leading-[1.75]">' + paragraphs + "</div>") if paragraphs else ""

    def kv(self, rows):
        cells = []
        for row in rows or []:
            note = f'<span class="block text-[14px] font-normal text-muted-foreground">{esc(row[2])}</span>' if len(row) > 2 and row[2] else ""
            cells.append(f'<dt class="text-[15px] leading-[24px] text-muted-foreground">{esc(row[0])}</dt>'
                         f'<dd class="break-keep font-semibold">{esc(row[1])}{note}</dd>')
        return ('<dl class="grid break-inside-avoid sm:grid-cols-[110px_minmax(0,1fr)_110px_minmax(0,1fr)] gap-x-8 gap-y-5 text-[16px]">'
                + "".join(cells) + "</dl>") if cells else ""

    def caption(self, flow):
        return f'<figcaption class="{CAPTION}">{esc(flow.get("title"))}{self.cites.sup(flow.get("cite"))}</figcaption>'

    def note(self, flow):
        return f'<p class="{MUTED} mt-3">{esc(flow["caption"])}</p>' if flow.get("caption") else ""

    def flow(self, flow):
        kind, steps = flow.get("kind", "flow"), flow.get("steps") or []
        head = self.caption(flow)
        label_attr = esc(flow.get("title"))
        if kind == "ladder":
            heights, styles = [68, 92, 116, 140], ["bg-band", "bg-chart-2/45", "bg-primary text-primary-foreground", "bg-primary text-primary-foreground"]
            items = "".join(
                f'<li class="flex flex-col justify-end rounded-md px-4 py-3 {styles[min(i, 3)]}" style="height: {heights[min(i, 3)]}px;">'
                f'<span class="tabular text-[14px] {"text-primary-foreground/85" if i >= 2 else "text-muted-foreground"}">{i + 1}단계</span>'
                f'<span class="text-[15px] leading-snug font-semibold">{esc(s.get("t"))}</span></li>' for i, s in enumerate(steps))
            body = f'<ol class="mt-3 grid grid-cols-3 items-end gap-2" aria-label="{label_attr}">{items}</ol>'
        elif kind == "scope":
            return self.scope(flow)
        elif kind == "band":
            items = "".join(
                f'<li class="flex min-w-0 flex-1 flex-col justify-center px-4 py-3 bg-band sm:rounded-none sm:border-l sm:border-white">'
                f'<span class="text-[15px] font-semibold">{esc(s.get("t"))}</span>'
                + (f'<span class="{MUTED}">{esc(s["s"])}</span>' if s.get("s") else "") + "</li>" for s in steps)
            body = f'<ol class="mt-3 flex flex-col sm:flex-row sm:items-stretch gap-px sm:gap-0" aria-label="{label_attr}">{items}</ol>'
        else:
            items = []
            for i, s in enumerate(steps):
                items.append(f'<li class="flex min-w-0 flex-1 flex-col justify-center px-4 py-3 rounded-lg bg-muted"><span class="text-[15px] font-semibold">'
                             f'<span class="tabular mr-1.5 text-[14px] text-link">{i + 1}</span>{esc(s.get("t"))}</span></li>')
                if i < len(steps) - 1:
                    items.append(icons.CHEVRON)
            body = f'<ol class="mt-3 flex flex-col gap-2 sm:flex-row sm:items-stretch" aria-label="{label_attr}">{"".join(items)}</ol>'
        return f'<figure class="break-inside-avoid">{head}{body}{self.note(flow)}</figure>'

    def flows(self, section):
        return [self.flow(f) for f in section.get("flows") or [] if f.get("steps")]

    def scope(self, flow):
        """Concentric rings from the inside out (design geometry). steps[i].s labels ring i, steps[i].t is its legend."""
        steps = (flow.get("steps") or [])[:3]
        radii = [30, 56, 82]
        fills = ["fill-primary", "fill-band stroke-band-edge", "fill-background stroke-band-edge"]
        circles = "".join(f'<circle cx="90" cy="90" r="{radii[i]}" class="{fills[i]}" stroke-width="1.2"></circle>' for i in reversed(range(len(steps))))
        texts = []
        for i, step in enumerate(steps):
            inner = radii[i - 1] if i else 0
            y = 93.5 if i == 0 else 90 - (inner + radii[i]) / 2 + 3.5
            texts.append(f'<text x="90" y="{y}" text-anchor="middle" font-size="9.8" font-weight="600" class="{"fill-white" if i == 0 else "fill-band-ink"}">{esc(step.get("s") or step.get("t"))}</text>')
        dots = ["bg-primary", "bg-band border border-band-edge", "bg-background border border-band-edge"]
        legend = "".join(f'<li class="flex items-center gap-2"><span class="size-2.5 rounded-full {dots[i]}"></span>{esc(s.get("t"))}</li>' for i, s in enumerate(steps))
        return (f'<figure class="break-inside-avoid">{self.caption(flow)}<div class="flex flex-col items-center gap-4 pt-6">'
                f'<svg viewBox="0 0 180 180" class="h-[240px] w-[240px]" style="max-width: 100%;" aria-hidden="true">{circles}{"".join(texts)}</svg>'
                f'<ul class="flex flex-wrap justify-center gap-x-5 gap-y-1 text-[14px]">{legend}</ul></div>'
                f'<p class="{MUTED} mt-3 text-center">{esc(flow.get("caption"))}</p></figure>')

    def combine(self, block):
        """Two overlapping circles, the overlap named (a + b -> c). Design markup, unique clip id per figure."""
        if not block:
            return ""
        self.uid = getattr(self, "uid", 0) + 1
        cid = f"venn-{self.uid}"
        svg = (f'<svg viewBox="0 0 226 136" class="h-[136px] w-[226px] sm:h-[176px] sm:w-[292px]" aria-hidden="true"><defs><clipPath id="{cid}">'
               '<circle cx="68.2" cy="68" r="64"></circle></clipPath></defs><circle cx="68.2" cy="68" r="64" class="fill-ill-bar"></circle>'
               f'<circle cx="157.8" cy="68" r="64" class="fill-ill-c1"></circle><circle cx="157.8" cy="68" r="64" clip-path="url(#{cid})" class="fill-ill-c2"></circle></svg>')
        return (f'<figure class="break-inside-avoid"><figcaption class="{CAPTION}">{esc(block.get("title"))}{self.cites.sup(block.get("cite"))}</figcaption>'
                '<div class="py-8"><div class="grid items-center gap-x-6 gap-y-3 sm:grid-cols-[minmax(0,1fr)_292px_minmax(0,1fr)]">'
                f'<div class="order-2 break-keep sm:order-1 sm:text-right"><p class="text-[16px] font-bold">{esc(block.get("a"))}</p><p class="mt-1 text-[14px] text-muted-foreground">{esc(block.get("a_sub"))}</p></div>'
                f'<div class="order-1 flex flex-col items-center sm:order-2">{svg}<p class="mt-3 text-center leading-snug"><span class="block text-[16px] font-bold text-link">{esc(block.get("c"))}</span>'
                f'<span class="block text-[14px] text-muted-foreground">{esc(block.get("c_sub"))}</span></p></div>'
                f'<div class="order-3"><p class="text-[16px] font-bold">{esc(block.get("b"))}</p><p class="mt-1 text-[14px] text-muted-foreground">{esc(block.get("b_sub"))}</p></div></div></div></figure>')

    @staticmethod
    def chips(items, extra=""):
        """Labelled boxes. Short labels keep the design size; longer ones wrap on two lines."""
        out = []
        for text in items:
            short = len(str(text)) <= 7
            size = "text-[16px] whitespace-nowrap" if short else "text-[15px] leading-tight break-keep"
            out.append(f'<span class="flex h-11 items-center justify-center rounded-lg bg-band px-2 text-center font-semibold text-band-ink {size} {extra}">{esc(text)}</span>')
        return "".join(out)

    def converge(self, spec):
        """N inputs curve into one arrow and a schedule-window mock (the design's APS figure)."""
        inputs = (spec.get("inputs") or [])[:6]
        n = max(len(inputs), 1)
        height = 56 * n - 12
        mid = height / 2
        paths = []
        for i in range(n):
            cy = 22 + 56 * i
            paths.append(f"M0 {cy:g} H104" if abs(cy - mid) < 1 else f"M0 {cy:g} C62 {cy:g} 58 {mid:g} 104 {mid:g}")
        lines = (f'<svg viewBox="0 0 132 {height}" class="shrink-0" style="height:{height}px;width:132px" aria-hidden="true"><path d="{" ".join(paths)}" fill="none" '
                 f'class="stroke-primary/45" stroke-width="2"></path><path d="M102 {mid - 11:g} L126 {mid:g} L102 {mid + 11:g} Z" class="fill-primary"></path></svg>')
        window = dsnres.pick(spec.get("resource") or "schedule", "window")
        window = window.replace('class="h-[156px] w-[240px]"', 'class="h-[156px] w-[240px]" style="max-width:100%"') if window else ""
        centre = spec.get("center") or {}
        label = (f'<p class="mt-3 text-center leading-snug"><span class="block text-[16px] font-bold text-link">{esc(centre.get("title"))}</span>'
                 f'<span class="block text-[14px] text-muted-foreground">{esc(centre.get("sub"))}</span></p>')
        wide = "w-44" if any(len(str(t)) > 7 for t in inputs) else "w-32"
        desktop = (f'<div class="hidden items-center justify-center sm:flex"><div class="flex {wide} flex-col gap-3">{self.chips(inputs)}</div>{lines}'
                   f'<div class="ml-1.5 flex flex-col items-center">{window}{label}</div></div>')
        mobile = (f'<div class="flex flex-col items-center gap-3 sm:hidden"><div class="flex w-full max-w-[300px] flex-wrap gap-2">{self.chips(inputs, "min-w-[40%] flex-1")}</div>'
                  f'{icons.ARROW_DOWN}<div class="flex flex-col items-center">{window}{label}</div></div>')
        return f'<figure class="break-inside-avoid">{self.caption(spec)}<div class="pt-8 pb-6">{desktop}{mobile}</div>{self.note(spec)}</figure>'

    def twin(self, spec):
        """source -> dotted data link -> 3D copy -> outputs (the design's digital-twin figure)."""
        source, centre = spec.get("source") or "실제", spec.get("center") or {}
        outputs = (spec.get("outputs") or [])[:4]
        rid = spec.get("resource") or "factory"
        plain, outline = dsnres.pick(rid, "plain"), dsnres.pick(rid, "outline")
        # No picture for this resource: a labelled box keeps the flow readable.
        box = lambda text: f'<span class="flex h-[104px] w-[126px] items-center justify-center rounded-xl bg-band px-3 text-center text-[15px] font-semibold text-band-ink sm:h-[120px] sm:w-[145px]">{esc(text)}</span>'
        left = (f'<div class="flex flex-col items-center gap-2">{plain or box(source)}<p class="text-[16px] font-bold text-center">{esc(source)}</p></div>')
        link = (f'<div class="flex flex-col items-center"><p class="text-[14px] text-muted-foreground text-center">{esc(spec.get("link"))}</p>{icons.DOTS}</div>')
        mid = (f'<div class="flex flex-col items-center gap-2">{outline or box(centre.get("title"))}<p class="text-center leading-snug"><span class="block text-[16px] font-bold text-link">{esc(centre.get("title"))}</span>'
               f'<span class="block text-[14px] text-muted-foreground">{esc(centre.get("sub"))}</span></p></div>')
        out = f'{icons.ARROW_PLAIN}<div class="flex flex-col gap-3">{self.chips(outputs, "px-6")}</div>' if outputs else ""
        return (f'<figure class="break-inside-avoid">{self.caption(spec)}<div class="pt-8 pb-6"><div class="flex flex-col items-center justify-center gap-2 sm:flex-row sm:gap-4">'
                f'{left}{link}{mid}{out}</div></div>{self.note(spec)}</figure>')

    def illus(self, section):
        out = []
        for item in section.get("illus") or []:
            kind = item.get("kind")
            if kind in ("aps", "converge") and item.get("inputs") and item.get("center"):
                out.append(self.converge(item))
            elif kind == "twin" and item.get("center"):
                out.append(self.twin(item))
        return out

    # -- business ----------------------------------------------------------------------------
    def cards(self, cards):
        items = []
        for i, card in enumerate((cards or [])[:4]):
            items.append('<div class="flex flex-col p-5 break-inside-avoid rounded-xl border bg-card">'
                         '<p class="flex items-center gap-2 text-[16px] font-semibold">'
                         f'<span class="flex size-8 shrink-0 items-center justify-center rounded-md bg-band">{icons.CARD[i % len(icons.CARD)]}</span>'
                         f'<span>{esc(card.get("name"))}{self.cites.sup(card.get("cite"))}</span></p>'
                         f'<p class="mt-1 text-[15px] text-ink-2">{esc(card.get("text"))}</p>'
                         f'<p class="mt-auto pt-3 {MUTED}">{esc(card.get("items"))}</p></div>')
        return f'<div class="grid gap-3 sm:grid-cols-2">{"".join(items)}</div>' if items else ""

    def product_map(self, block):
        if not block or not block.get("groups"):
            return ""
        out = []
        for g, group in enumerate(block["groups"]):
            rows = "".join(
                '<li class="grid gap-x-4 gap-y-0.5 px-4 py-3 sm:grid-cols-[200px_minmax(0,1fr)]">'
                f'<p class="text-[15px] font-semibold">{esc(r.get("name"))}{self.cites.sup(r.get("cite"))}'
                + (f'<span class="ml-1.5 text-[14px] font-normal text-muted-foreground">{esc(r["kind"])}</span>' if r.get("kind") else "")
                + f'</p><p class="text-[15px] text-ink-2">{esc(r.get("does"))}</p></li>' for r in group.get("rows") or [])
            klass = "bg-muted/50" if g == 0 else "bg-band text-link"
            out.append(f'<div class="grid sm:grid-cols-[176px_minmax(0,1fr)]{"" if g == 0 else " border-t"}">'
                       f'<p class="border-b px-4 py-3 text-[15px] font-bold sm:border-r sm:border-b-0 {klass}">{esc(group.get("name"))}</p>'
                       f'<ul class="divide-y">{rows}</ul></div>')
        title = f'<p data-print-keep="true" class="{CAPTION}">{esc(block.get("title"))}</p>' if block.get("title") else ""
        table = f'<div class="break-inside-avoid overflow-hidden rounded-xl border bg-card">{"".join(out)}</div>'
        offer, extra = block.get("offer"), ""
        if offer and offer.get("items"):
            chips = "".join(f'<span class="rounded-md border bg-card px-3 py-1.5 text-[14px] font-medium">{esc(i)}</span>' for i in offer["items"])
            extra = (f'<div class="break-inside-avoid"><p class="text-[16px] font-bold">{esc(offer.get("title"))}{self.cites.sup(offer.get("cite"))}</p>'
                     f'<div class="mt-2 flex flex-wrap gap-2">{chips}</div>'
                     + (f'<p class="mt-2 {MUTED}">{esc(offer["note"])}</p>' if offer.get("note") else "") + "</div>")
        return f'<div class="space-y-3">{title}{table}{extra}</div>'

    # -- numbers -----------------------------------------------------------------------------
    def charts(self, charts, extra=""):
        figures = []
        for spec in charts or []:
            legend = ""
            if len(spec.get("series") or []) > 1:
                colours = [PRIMARY, SECOND, "#005B91", "#C7E6FA"]
                legend = ('<div class="mt-3 flex gap-4 text-[14px] text-muted-foreground">' + "".join(
                    f'<span class="inline-flex items-center gap-1.5"><i class="size-2.5 rounded-sm" style="background: {colours[i % 4]};"></i>{esc(s["name"])}</span>'
                    for i, s in enumerate(spec["series"])) + "</div>")
            figures.append('<figure class="p-5 break-inside-avoid rounded-xl border bg-card">'
                           f'<figcaption class="flex items-baseline justify-between {CAPTION}">{esc(spec.get("title"))}'
                           f'<span class="text-[13px] font-normal text-muted-foreground">단위 {esc(spec.get("unit"))}</span></figcaption>'
                           f'<div class="mt-3 h-[200px] w-full">{bar_svg(spec)}</div>{legend}</figure>')
        figures.append(f'<div style="grid-column:1/-1">{extra}</div>') if extra else None
        # as many columns as fit (at least 220px each), so three or four figures sit in one row on a wide screen
        return ('<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px">' + "".join(figures) + "</div>") if figures else ""

    def table(self, table):
        if not table or not table.get("rows"):
            return ""
        up, down = (icons.ARROWS if "m5 12 7-7" in icons.ARROWS[0] else icons.ARROWS[::-1])
        divisor = 1e8
        years = table["years"]
        head = "".join(f'<th class="px-4 py-3 text-right font-medium">{esc(y)}</th>' for y in years)
        rows = []
        for name, *values in table["rows"]:
            shown = [v / divisor if v is not None else None for v in values]
            change = ""
            if len(shown) >= 2 and shown[-1] is not None and shown[-2]:
                pct = (shown[-1] - shown[-2]) / abs(shown[-2]) * 100
                change = (f'<span class="inline-flex items-center gap-1 text-[14px] font-medium text-ink-2">'
                          f'{up if pct >= 0 else down}{abs(pct):.1f}%</span>')
            cells = "".join(
                f'<td class="px-4 py-3 text-right {"font-semibold" if k == len(shown) - 1 else "text-muted-foreground"}">'
                f'{"-" if v is None else f"{v:,.1f}"}</td>' for k, v in enumerate(shown))
            rows.append(f'<tr><td class="px-4 py-3 font-medium">{esc(name)}</td>{cells}<td class="px-4 py-3 text-right">{change}</td></tr>')
        note = f'<p class="border-t px-4 py-3 {MUTED}">{esc(table["note"])}</p>' if table.get("note") else ""
        return ('<figure class="break-inside-avoid overflow-hidden rounded-xl border bg-card">'
                f'<figcaption class="flex items-baseline justify-between border-b bg-muted/50 px-4 py-3 {CAPTION}">'
                f'<span>{esc(table.get("title"))}{self.cites.sup(table.get("cite"))}</span>'
                f'<span class="text-[13px] font-normal text-muted-foreground">단위 {esc(table.get("unit"))}</span></figcaption>'
                '<div class="overflow-x-auto"><table class="tabular w-full text-[15px]"><thead><tr class="text-[14px] text-muted-foreground">'
                f'<th class="px-4 py-3 text-left font-medium">항목</th>{head}<th class="px-4 py-3 text-right font-medium">증감</th></tr></thead>'
                f'<tbody class="divide-y border-t">{"".join(rows)}</tbody></table></div>{note}</figure>')

    def ratio(self, ratio):
        if not ratio or not ratio.get("equity"):
            return ""
        debt, equity = float(ratio["debt"]), float(ratio["equity"])
        times = debt / equity
        pct = times * 100
        return ('<figure class="flex break-inside-avoid flex-col p-5 rounded-xl border bg-card">'
                f'<figcaption class="{CAPTION}">{esc(ratio.get("title"))}{self.cites.sup(ratio.get("cite"))}</figcaption>'
                '<div class="mt-3 flex flex-1 flex-col justify-center"><div class="flex flex-col gap-4">'
                '<div class="flex flex-wrap items-end gap-x-8 gap-y-3">'
                f'<div>{squares_svg(1, True)}<p class="mt-2 text-[14px] text-muted-foreground">자본 {equity / 1e8:,.1f}억</p><p class="text-[16px] font-bold">1</p></div>'
                f'<div>{squares_svg(times)}<p class="mt-2 text-[14px] text-muted-foreground">부채 {debt / 1e8:,.1f}억</p>'
                f'<p class="tabular text-[16px] font-bold">{times:.1f}배</p></div></div>'
                f'<p class="{MUTED}">{esc(ratio.get("year"))} 부채비율 {pct:,.1f}% = 자본 1에 부채 {times:.1f}</p></div></div></figure>')

    # -- extra blocks (no design example; plain, inline-styled) ------------------------------
    def timeline(self, events):
        rows = "".join(f'<li style="display:grid;grid-template-columns:110px 1fr;gap:16px"><span class="tabular text-[15px] text-muted-foreground">{esc(e.get("date"))}</span>'
                       f'<p class="text-[16px] text-ink-2 leading-[1.75]">{esc(e.get("text"))}{self.cites.sup(e.get("cite"))}</p></li>' for e in (events or [])[:5])
        return f'<ol style="display:grid;gap:12px">{rows}</ol>' if rows else ""

    def three(self, block):
        if not block:
            return ""
        cells = "".join(f'<div class="p-5 rounded-xl border bg-card"><p class="text-[15px] font-bold">{esc(label_)}</p>'
                        f'<p class="mt-2 text-[15px] text-ink-2">{esc(item.get("text"))}{self.cites.sup(item.get("cite"))}</p></div>'
                        for label_, item in (("회사가 밝힌 이유", block.get("stated")), ("종합 해석", block.get("synthesis")), ("이후 확인", block.get("followup"))) if item and item.get("text"))
        return f'<div style="display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(220px,1fr))">{cells}</div>' if cells else ""

    def checks(self, rows):
        items = "".join(f'<li style="display:flex;justify-content:space-between;gap:16px" class="px-4 py-3 text-[15px]"><span>{esc(r[0])}</span><span class="font-semibold">{esc(r[1])}</span></li>' for r in rows or [])
        return f'<ul class="divide-y rounded-xl border bg-card">{items}</ul>' if items else ""

    def listing(self, items):
        rows = "".join(f'<li>{esc(i)}</li>' for i in items or [])
        return f'<ul class="space-y-1.5 text-[16px] text-ink-2">{rows}</ul>' if rows else ""

    def insight(self, s):
        if not s:
            return ""
        badge = {"변화": ("#e8f1ff", "#1d4ed8"), "기회": ("#e7f7ee", "#15803d"), "주의": ("#fff3e0", "#b45309")}
        cards = []
        for point in s.get("points") or []:
            bg, fg = badge.get(point["kind"], ("#eee", "#333"))
            ask = (f'<p class="mt-2 text-[15px] font-semibold" style="color:#1d4ed8">건네볼 질문 · {esc(point["ask"])}</p>' if point.get("ask") else "")
            cards.append(f'<li class="break-inside-avoid rounded-xl border bg-card p-4"><span style="display:inline-block;border-radius:999px;padding:2px 10px;'
                         f'font-size:13px;font-weight:700;background:{bg};color:{fg}">{esc(point["kind"])}</span>'
                         f'<p class="mt-2 text-[16px] leading-[1.7] text-ink-2">{esc(point["text"])}</p>{ask}</li>')
        summary = f'<p class="max-w-[70ch] text-[18px] font-bold leading-[1.6] break-keep">{esc(s["summary"])}</p>' if s.get("summary") else ""
        grid = f'<ul class="grid gap-3 sm:grid-cols-2">{"".join(cards)}</ul>' if cards else ""
        rows = "".join(f'<tr><td class="px-4 py-2.5">{esc(r[0])}</td><td class="px-4 py-2.5 text-right font-semibold tabular">{esc(r[1])}</td>'
                       f'<td class="px-4 py-2.5 text-right text-muted-foreground">{esc(r[2])}</td></tr>' for r in s.get("indicators") or [])
        table = ('<figure class="break-inside-avoid overflow-hidden rounded-xl border bg-card">'
                 f'<figcaption class="border-b bg-muted/50 px-4 py-3 {CAPTION}">이 이야기가 기대는 정량지표</figcaption>'
                 f'<div class="overflow-x-auto"><table class="w-full text-[15px]"><tbody class="divide-y">{rows}</tbody></table></div></figure>') if rows else ""
        return "".join(x for x in (summary, grid, table) if x)

    def peers(self, peers):
        if not peers:
            return ""

        def table(title, rows):
            body = "".join(
                f'<tr><td class="px-4 py-3 font-semibold">{esc(p["name"])}<span class="block text-[13px] font-normal text-muted-foreground">'
                f'{esc(p.get("country") or "")}{" · 상장" if p.get("listed") else (" · 비상장" if p.get("listed") is False else "")}</span></td>'
                f'<td class="px-4 py-3 text-ink-2">{esc(p["reason"])}</td>'
                f'<td class="px-4 py-3 text-[14px] text-muted-foreground">{esc(p["evidence"])}'
                f'{"<br>" + esc(p["industry_match"]) if p.get("industry_match") else ""}</td></tr>' for p in rows)
            return ('<figure class="break-inside-avoid overflow-hidden rounded-xl border bg-card">'
                    f'<figcaption class="border-b bg-muted/50 px-4 py-3 {CAPTION}">{esc(title)}</figcaption>'
                    '<div class="overflow-x-auto"><table class="w-full text-[15px]"><thead><tr class="text-[14px] text-muted-foreground">'
                    '<th class="px-4 py-3 text-left font-medium">회사</th><th class="px-4 py-3 text-left font-medium">닮은 점</th>'
                    f'<th class="px-4 py-3 text-left font-medium">확인</th></tr></thead><tbody class="divide-y border-t">{body}</tbody></table></div></figure>')
        blocks = [table("같은 산업군", peers["industry"])] if peers.get("industry") else []
        blocks += [table(f"같은 제품군 · {g['group']}", g["peers"]) for g in peers.get("products") or []]
        return "".join(blocks)

    def trends(self, s):
        """Partner articles as headline, link and summary. The publisher is credited on every item."""
        items = "".join(
            '<li class="break-inside-avoid rounded-xl border bg-card p-4">'
            f'<p class="tabular text-[13px] text-muted-foreground">{esc(n.get("date"))}{" · " + esc(n["section"]) if n.get("section") else ""}</p>'
            f'<a href="{esc(n.get("url"))}" target="_blank" rel="noopener noreferrer" class="mt-1 block text-[16px] font-semibold leading-[1.6]">{esc(n.get("title"))}</a>'
            + (f'<p class="mt-1.5 text-[15px] leading-[1.7] text-ink-2">{esc(n["snippet"])}</p>' if n.get("snippet") else "")
            + (f'<p class="mt-2 text-[13px] text-muted-foreground">{esc(n["publisher"])}</p>' if n.get("publisher") else "")
            + '</li>' for n in (s.get("news") or [])[:5] if n.get("title") and str(n.get("url") or "").startswith("https://"))
        if not items:
            return ""
        basis = " · ".join(s.get("sections") or [])
        note = (f'<p class="{MUTED}">이 회사의 산업과 맞는 기사 분류{"(" + esc(basis) + ")" if basis else ""}에서 AI가 고른 최근 업계 소식입니다. '
                '이 회사에 대한 기사가 아닙니다.</p>')
        return f'<div>{note}<ul class="mt-4 grid gap-3 sm:grid-cols-2">{items}</ul></div>'

    # -- sections ----------------------------------------------------------------------------
    def section_blocks(self, key, s):
        if key == "trends":
            return [self.trends(s)]
        if key == "insight":
            return [self.insight(s)]
        if key == "identity":
            return [self.kv(s.get("kv")), *self.flows(s), self.prose(s.get("prose"))]
        if key == "business":
            m = s.get("map") or {}
            return [self.cards(s.get("cards")), self.product_map(m), *self.illus(s), *self.flows(s), self.prose(s.get("prose"))]
        if key in ("recent", "outlook"):
            return [self.timeline(s.get("timeline")), self.three(s.get("three")), *self.flows(s), self.prose(s.get("prose"))]
        if key == "scale":
            return [self.charts(s.get("charts"), extra=self.ratio(s.get("ratio"))), self.table(s.get("table")),
                    self.table(s.get("table_interim")), self.checks(s.get("checks")), self.prose(s.get("prose"))]
        if key in ("product", "industry"):
            return [self.charts(s.get("charts")), self.table(s.get("table")), self.prose(s.get("prose"))]
        if key == "stability":
            grid = self.charts(s.get("charts")), self.ratio(s.get("ratio"))
            both = f'<div class="grid gap-3 sm:grid-cols-2">{grid[0][grid[0].find(">") + 1:-6] if grid[0] else ""}{grid[1]}</div>' if grid[0] and grid[1] else (grid[0] or grid[1])
            return [both, self.checks(s.get("checks")), self.prose(s.get("prose"))]
        if key in ("relations", "governance"):
            return [self.kv(s.get("kv")), self.listing(s.get("list")), self.prose(s.get("prose"))]
        if key == "similar":
            return [self.combine(s.get("combine")), self.peers(s.get("peers")), *self.flows(s), self.prose(s.get("prose"))]
        return [self.prose(s.get("prose")), *self.flows(s)]

    def section(self, key, s):
        blocks = [b for b in self.section_blocks(key, s) if b]
        if not blocks:
            return ""
        icon = icons.SECTION.get(TITLES[key]) or icons.SECTION[ICON_OF[key]]
        return (f'<section id="{key}" class="{SEC}"><h2 class="{H2}"><img alt="" aria-hidden="true" class="shrink-0" src="{icon}" '
                f'style="width: 24px; height: 24px;">{TITLES[key]}</h2><div class="mt-6"><div class="{STACK}">{"".join(blocks)}</div></div></section>')

    def cover(self):
        head, s = self.model["head"], (self.model.get("sections") or {}).get("summary") or {}
        logo = (f'<span class="flex h-[88px] w-[106px] shrink-0 items-center justify-center rounded-xl border bg-white sm:h-[112px] sm:w-[134px]">'
                f'<img alt="{esc(head["company"])} 로고" class="w-[54px] max-h-[60%] object-contain sm:w-[70px]" src="{esc(head["logo"])}"></span>') if head.get("logo") else ""
        lede = s.get("lede") or {}
        lede_html = (f'<p class="mt-6 max-w-[34em] break-keep tracking-[-0.01em] text-[22px] font-bold">{esc(lede.get("text"))}{self.cites.sup(lede.get("cite"))}</p>') if lede.get("text") else ""
        points = "".join('<li class="relative pl-4 before:absolute before:top-[0.7em] before:left-0 before:size-1 before:rounded-full before:bg-muted-foreground">'
                         f'{esc(p)}</li>' for p in s.get("points") or [])
        points_html = f'<ul class="mt-4 max-w-[70ch] space-y-1.5 break-keep text-[16px] text-ink-2">{points}</ul>' if points else ""
        kpis = []
        for i, k in enumerate((s.get("kpi") or [])[:4]):
            number, unit = number_text(k["value"])
            kpis.append(f'<div><div class="mb-3 text-band-ink">{icons.KPI[i % len(icons.KPI)]}</div>'
                        f'<dt class="text-[15px] font-semibold text-band-ink">{esc(k["label"])}</dt>'
                        f'<dd class="tabular mt-2 tracking-[-0.02em] whitespace-nowrap text-[40px] font-extrabold print:text-[32px]">{number}'
                        f'<span class="ml-0.5 whitespace-nowrap font-semibold tracking-normal text-[18px]">{unit}</span></dd>'
                        f'<dd class="mt-2.5 text-[14px] tabular text-band-ink/80">{esc(k["when"])} · {esc(k["tag"])}</dd></div>')
        graph = ""
        if head.get("map"):
            from .company_map import CSS as MAP_CSS, figure_html
            graph = '<div class="mt-8">' + MAP_CSS + figure_html(head["map"]["name"], head["map"]["lines"]) + "</div>"
        kpi_html = ('<dl class="mt-10 grid grid-cols-2 break-keep print:mt-auto gap-x-8 gap-y-7 sm:grid-cols-4 rounded-2xl bg-band px-6 py-6 sm:px-8 sm:py-7">'
                    + "".join(kpis) + "</dl>") if kpis else ""
        return ('<header class="bg-background print:break-after-page"><div class="mx-auto w-full max-w-[1120px] px-6 pt-8 pb-12 lg:px-8 print:flex print:h-[264mm] print:max-w-none print:flex-col print:p-0">'
                '<div data-print-keep="true" class="mb-8 flex flex-wrap items-end justify-between gap-x-6 gap-y-3 border-t-4 border-primary border-b pt-5 pb-5 print:mb-0 print:pt-8 print:pb-7">'
                f'<div class="min-w-0">{BRAND}<p class="mt-3 text-[28px] leading-tight font-extrabold tracking-[-0.03em] sm:text-[32px] print:text-[40px]">{PRODUCT}</p>'
                f'<p class="mt-1.5 text-[18px] font-semibold text-ink-2 tabular">{esc(head["period"])}</p></div>'
                f'<div class="flex flex-col items-start gap-3 sm:items-end">'
                f'<p class="text-[14px] text-muted-foreground tabular">작성 기준 {esc(head["asof"])}</p></div></div>'
                f'<div class="flex flex-col items-start gap-4 sm:flex-row sm:gap-8 print:mt-12">{logo}<div class="min-w-0 flex-1">'
                f'<div class="flex flex-wrap items-start justify-between gap-3"><div class="min-w-0"><h1 class="text-[32px] font-extrabold tracking-[-0.03em] sm:text-[40px] leading-[1.15]">{esc(head["company"])}</h1>' + (f'<p class="mt-2 text-[18px] font-semibold text-ink-2">대표 {esc(head["ceo"])}</p>' if head.get("ceo") else "") + f'</div></div>'
                f'{lede_html}{points_html}</div></div>{graph}{kpi_html}'
                '<p class="hidden print:mt-6 print:flex print:justify-between print:border-t print:pt-4 print:text-[13px] print:text-muted-foreground">'
                f'<span>공시 · 회사 공식자료 · 공공 데이터 기준 · 출처는 마지막 쪽</span><span>Digest {PRODUCT}</span></p></div></header>')

    def render(self, *, font_css="", policy=""):
        sections = merge_recent(self.model.get("sections") or {})
        cover = self.cover()
        bodies = [(key, self.section(key, sections[key])) for key in ORDER if sections.get(key)]
        bodies = [(k, h) for k, h in bodies if h]
        sources = ""
        if self.cites.titles:
            def entry(number, title):
                url = self.cites.links.get(number)
                if not url:
                    return f"<li>{esc(title)}</li>"
                return (f'<li><a href="{esc(url)}" target="_blank" rel="noopener noreferrer" class="underline underline-offset-2" '
                        f'style="color:#1d4ed8">{esc(title)}</a></li>')
            items = "".join(entry(n, t) for n, t in enumerate(self.cites.titles, 1))
            sources = ('<section id="sources" class="scroll-mt-20 rounded-2xl bg-card p-7 sm:p-8 print:break-inside-avoid print:rounded-none print:p-0 print:pt-6">'
                       f'<details open=""><summary class="cursor-pointer text-[17px] font-bold">출처 <span class="tabular text-muted-foreground">{len(self.cites.titles)}</span></summary>'
                       f'<ol class="mt-4 list-decimal space-y-1.5 pl-6 text-[14px] text-ink-2 marker:text-muted-foreground">{items}</ol></details>'
                       f'<p class="mt-5 {MUTED}">{esc(self.model.get("footer"))}</p></section>')
        sources += f'<p id="disclaimer" class="px-1 text-[13px] leading-[1.6] text-muted-foreground">{esc(DISCLAIMER)}</p>'
        nav = "".join(f'<li><a href="#{k}" class="flex items-center gap-2 rounded-md px-2 py-1.5 transition-colors text-muted-foreground hover:bg-card/60 hover:text-foreground">'
                      f'<span aria-hidden="true" class="shrink-0 bg-current" style="width: 20px; height: 20px; mask-image: url(&quot;{icons.TOC.get(k) or icons.SECTION[ICON_OF.get(k, TITLES[k])]}&quot;); mask-size: contain;"></span>{TITLES[k]}</a></li>'
                      for k, _ in bodies)
        return ('<!doctype html><html lang="ko" class=""><head><meta charset="utf-8">' + (f'<meta name="digest-policy" content="{esc(policy)}">' if policy else "") + '<meta name="viewport" content="width=device-width,initial-scale=1">'
                f'<title>{esc(self.model["head"]["company"])} | {PRODUCT}</title><style>{font_css}{CSS}html{{scroll-behavior:smooth}}</style></head>'
                '<body class=""><div class="flex min-h-[calc(100dvh-56px)] flex-col">' + cover +
                '<div class="flex-1 bg-muted print:bg-transparent"><div class="mx-auto grid w-full max-w-[1120px] gap-8 px-6 py-8 lg:grid-cols-[minmax(0,1fr)_200px] lg:px-8 print:block print:max-w-none print:p-0">'
                f'<article class="min-w-0 space-y-4 break-keep">{"".join(h for _, h in bodies)}{sources}</article>'
                f'<nav aria-label="목차" class="hidden lg:block print:hidden"><div class="sticky top-20"><p class="px-2 text-[14px] font-semibold text-muted-foreground">목차</p>'
                f'<ul class="mt-2 space-y-0.5 text-[14px]">{nav}</ul></div></nav></div></div></div></body></html>')


FONT_FILE = Path(__file__).with_name("assets").joinpath("pretendard.woff2")


def font_path():
    """The one public URL path of the shared typeface. The content hash in the name lets browsers cache it for good."""
    import hashlib
    if not FONT_FILE.is_file():
        return None
    return "/digest-assets/pretendard-" + hashlib.sha256(FONT_FILE.read_bytes()).hexdigest()[:12] + ".woff2"


def font_css():
    """@font-face that links the typeface this server publishes; the page does not embed it."""
    path = font_path()
    if not path:
        return ""
    return ("@font-face{font-family:'Pretendard Variable';font-weight:45 920;font-style:normal;font-display:swap;"
            f"src:url({path}) format('woff2-variations')}}")


def render(model, *, font_css="", policy=""):
    return Page(model).render(font_css=font_css, policy=policy)
