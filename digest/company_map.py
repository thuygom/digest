"""Header map: company -> business lines -> product/technology names, drawn as inline SVG.

Built only from the validated first-screen business_lines; no collection or model call.
Two layouts share the data: a wide radial map and a narrow tree for phones.
"""
from __future__ import annotations

import html
import re

INK, MUTED, EDGE, PAPER = "#192d36", "#64756f", "#c9d6d2", "#f5f8f7"
CENTER = "#183c35"
# Same family as the chart series; every value keeps 3:1 against white for large text.
LINE_COLORS = ["#0f7a5c", "#5a48c9", "#1d67a6", "#b8522a"]
FONT = 'system-ui,-apple-system,&quot;Noto Sans KR&quot;,sans-serif'
MIN_LINES = 2


def escape(text):
    return html.escape(str(text or ""), quote=True)


def char_width(ch):
    if ord(ch) >= 0x1100:
        return 1.0
    if ch == " ":
        return 0.3
    if ch.isupper() or ch.isdigit():
        return 0.64
    if ch.isalpha():
        return 0.55
    return 0.42


def text_width(text, size):
    return sum(char_width(ch) for ch in text) * size


def fit(text, size, width, smallest):
    """Largest font size from size down to smallest that fits; truncate with an ellipsis otherwise."""
    while size > smallest and text_width(text, size) > width:
        size -= 1
    while len(text) > 1 and text_width(text, size) > width:
        text = text[:-2] + "…"
    return text, size


def short_name(name):
    name = re.sub(r"^\s*(?:\(주\)|㈜|주식회사)\s*|\s*(?:\(주\)|㈜|주식회사)\s*$", "", str(name or "")).strip()
    return name or str(name or "")


def pill(cx, cy, label, *, size, max_width, smallest, color, strong=False, height=None):
    text, size = fit(label, size, max_width - 36, smallest)
    width = min(max_width, text_width(text, size) + 40)
    height = height or size + 26
    fill, stroke, colour = ("#ffffff", color, color) if strong else ("#ffffff", EDGE, INK)
    weight = 700 if strong else 500
    return (width, f'<rect x="{cx - width / 2:.1f}" y="{cy - height / 2:.1f}" width="{width:.1f}" height="{height}" rx="{height / 2:.1f}" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{2.5 if strong else 1.5}"/>'
            f'<text x="{cx:.1f}" y="{cy:.1f}" dy="0.35em" text-anchor="middle" font-size="{size}" font-weight="{weight}" fill="{colour}">{escape(text)}</text>')


def curve(x1, y1, x2, y2, color, width):
    mid = (x1 + x2) / 2
    return f'<path d="M{x1:.1f},{y1:.1f} C{mid:.1f},{y1:.1f} {mid:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" fill="none" stroke="{color}" stroke-width="{width}"/>'


def wide_svg(name, lines):
    width, cx = 1040, 520
    # A long company name gets a larger circle and two lines instead of a tiny single line.
    radius = 90 if len(center_rows(name, 150)) == 1 else 108
    rows_ = center_rows(name, 2 * radius - 30)
    line_x, keyword_x = 292, 104  # distance from each edge mirrored on the right
    row, line_gap = 58, 34
    sides = [lines[0::2], lines[1::2]]

    def block(line):
        return max(len(line["keywords"]), 1) * row + line_gap

    body = max(sum(block(line) for line in side) for side in sides)
    height = max(body, 2 * radius + 60) + 40
    cy = height / 2
    edges, nodes = [], []
    for side_index, side in enumerate(sides):
        mirror = (lambda x: x) if side_index == 0 else (lambda x: width - x)
        top = cy - sum(block(line) for line in side) / 2
        for line in side:
            index = lines.index(line)
            color = LINE_COLORS[index % len(LINE_COLORS)]
            ly = top + block(line) / 2
            # Without keywords the line may also use the empty keyword column.
            room = 200 if line["keywords"] else cx - radius - 30 - 12
            if not line["keywords"]:
                line_width, _ = pill(0, 0, line["name"], size=28, max_width=room, smallest=18, color=color, strong=True, height=58)
                lx = mirror(cx - radius - 30 - line_width / 2)
            else:
                lx = mirror(line_x)
            line_width, node = pill(lx, ly, line["name"], size=28, max_width=room, smallest=18, color=color, strong=True, height=58)
            nodes.append(node)
            inner = lx + line_width / 2 if side_index == 0 else lx - line_width / 2
            outer = lx - line_width / 2 if side_index == 0 else lx + line_width / 2
            start = cx - radius if side_index == 0 else cx + radius
            edges.append(curve(start, cy, inner, ly, EDGE, 3))
            for k, keyword in enumerate(line["keywords"]):
                ky = ly + (k - (len(line["keywords"]) - 1) / 2) * row
                kx = mirror(keyword_x)
                keyword_width, node = pill(kx, ky, keyword, size=22, max_width=180, smallest=15, color=color, height=46)
                nodes.append(node)
                end = kx + keyword_width / 2 if side_index == 0 else kx - keyword_width / 2
                edges.append(curve(outer, ly, end, ky, color, 1.6))
            top += block(line)
    size = min(size for _, size in rows_)
    first = cy - (len(rows_) - 1) * size * 0.6
    labels = "".join(f'<text x="{cx}" y="{first + n * size * 1.2:.1f}" dy="0.35em" text-anchor="middle" font-size="{size}" font-weight="700" '
                     f'fill="#ffffff">{escape(text)}</text>' for n, (text, _) in enumerate(rows_))
    center = (f'<circle cx="{cx}" cy="{cy:.1f}" r="{radius + 12}" fill="#e6eeeb"/>'
              f'<circle cx="{cx}" cy="{cy:.1f}" r="{radius}" fill="{CENTER}"/>' + labels)
    return svg(width, height, edges + nodes + [center], "wide")


def center_rows(name, width):
    """One line at a readable size, else two balanced lines split at a space when possible."""
    text, size = fit(name, 32, width, 22)
    if text == name:
        return [(text, size)]
    spaces = [i for i, ch in enumerate(name) if ch == " "]
    cut = min(spaces, key=lambda i: abs(i - len(name) / 2)) if spaces else len(name) // 2
    halves = [name[:cut].strip(), name[cut:].strip()]
    return [fit(half, 28, width - 8, 16) for half in halves]


def narrow_svg(name, lines):
    width, left, trunk = 640, 24, 56
    rows = []
    y = 110
    edges, nodes = [], []
    label, size = fit(name, 32, width - 2 * left - 40, 18)
    head_width = min(width - 2 * left, text_width(label, size) + 56)
    nodes.append(f'<rect x="{left}" y="24" width="{head_width:.1f}" height="64" rx="32" fill="{CENTER}"/>'
                 f'<text x="{left + head_width / 2:.1f}" y="56" dy="0.35em" text-anchor="middle" font-size="{size}" font-weight="700" fill="#ffffff">{escape(label)}</text>')
    last_branch = 88
    for index, line in enumerate(lines):
        color = LINE_COLORS[index % len(LINE_COLORS)]
        ly = y + 30
        line_width, node = pill(0, 0, line["name"], size=28, max_width=width - trunk - 40 - left, smallest=18, color=color, strong=True, height=58)
        lx = trunk + 28 + line_width / 2
        _, node = pill(lx, ly, line["name"], size=28, max_width=width - trunk - 40 - left, smallest=18, color=color, strong=True, height=58)
        nodes.append(node)
        edges.append(f'<path d="M{trunk},{ly - 26:.1f} Q{trunk},{ly:.1f} {trunk + 28},{ly:.1f}" fill="none" stroke="{EDGE}" stroke-width="3"/>')
        last_branch = ly - 26
        y = ly + 29 + 16
        # Keyword chips wrap under the line; a stem joins each chip row to the line.
        x, chip_rows = trunk + 56, []
        for keyword in line["keywords"]:
            chip_width, _ = pill(0, 0, keyword, size=23, max_width=width - trunk - 56 - left, smallest=15, color=color, height=46)
            if x + chip_width > width - left and x > trunk + 56:
                x, y = trunk + 56, y + 58
            chip_rows.append((x + chip_width / 2, y + 23, keyword))
            x += chip_width + 12
        for cx_, cy_, keyword in chip_rows:
            _, node = pill(cx_, cy_, keyword, size=23, max_width=width - trunk - 56 - left, smallest=15, color=color, height=46)
            nodes.append(node)
        if chip_rows:
            stem = trunk + 44
            edges.append(f'<path d="M{stem},{ly + 29:.1f} V{chip_rows[-1][1]:.1f}" fill="none" stroke="{color}" stroke-width="1.6"/>')
            for cx_, cy_, _ in chip_rows:
                if abs(cx_ - chip_rows[0][0]) < 1 or cx_ == min(c[0] for c in chip_rows if c[1] == cy_):
                    edges.append(f'<path d="M{stem},{cy_:.1f} H{trunk + 56}" fill="none" stroke="{color}" stroke-width="1.6"/>')
            y += 46
        y += 30
    edges.insert(0, f'<path d="M{trunk},88 V{last_branch:.1f}" fill="none" stroke="{EDGE}" stroke-width="3"/>')
    return svg(width, y + 4, edges + nodes, "narrow")


def svg(width, height, parts, layout):
    return (f'<svg class="{layout}" viewBox="0 0 {width} {height:.0f}" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false" '
            f'font-family="{FONT}"><rect width="{width}" height="{height:.0f}" rx="20" fill="{PAPER}"/>' + "".join(parts) + '</svg>')


CSS = ('<style>.company-map{margin:4px 0 26px}.company-map svg{display:block;width:100%;height:auto}.company-map .narrow{display:none}'
       '.company-map figcaption{font-size:13px;line-height:1.5;color:#64756f;margin-top:6px}'
       '@media(max-width:560px){.company-map .wide{display:none}.company-map .narrow{display:block}}</style>')


def map_data(value):
    """Company name and up to four validated business lines (with up to three keywords each), or None."""
    lines = [{"name": str(line.get("name") or "").strip(), "keywords": [str(k).strip() for k in line.get("keywords") or [] if str(k).strip()][:3]}
             for line in (value.get("report") or {}).get("business_lines") or [] if str(line.get("name") or "").strip()][:4]
    if len(lines) < MIN_LINES:
        return None
    return {"name": short_name((value.get("company") or {}).get("name")) or "회사", "lines": lines}


def figure_html(name, lines):
    """The wide radial map and the narrow tree in one figure; the stylesheet picks one by width."""
    label = name + " 사업 구성: " + "; ".join(
        line["name"] + (" (" + ", ".join(line["keywords"]) + ")" if line["keywords"] else "") for line in lines)
    return (f'<figure class="company-map" role="img" aria-label="{escape(label)}">' + wide_svg(name, lines) + narrow_svg(name, lines)
            + '<figcaption>공개 자료에서 정리한 사업·제품 구성</figcaption></figure>')


def company_map_html(value):
    """Header figure, or "" when fewer than two validated business lines exist."""
    data = map_data(value)
    return figure_html(data["name"], data["lines"]) if data else ""
