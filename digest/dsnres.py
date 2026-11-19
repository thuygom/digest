"""Diagram resource library: pictures are picked by id, never generated.

A resource has named variants (e.g. a factory has `plain` for the real site and `outline` for its
digital copy). The built-ins come from the design handover. More resources are added without code
by dropping `<id>.<variant>.svg` files into the folder named by DIGEST_DIAGRAM_RESOURCES; an
optional `<id>.label.txt` holds the Korean name the model sees in the catalog.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import dsnicons as icons

_BUILTIN = {
    "factory": {"label": "공장·설비", "plain": icons.TWIN_SRC, "outline": icons.TWIN_3D},
    "schedule": {"label": "일정표·계획 화면", "window": icons.WINDOW},
}
_SAFE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")


def _folder():
    path = os.getenv("DIGEST_DIAGRAM_RESOURCES", "").strip()
    return Path(path) if path and Path(path).is_dir() else None


def _svg_ok(text):
    """Only a plain SVG document is accepted: no script, no external reference, no event handlers."""
    lowered = text.lower()
    return (lowered.lstrip().startswith("<svg") and "<script" not in lowered and "javascript:" not in lowered
            and not re.search(r"\son\w+\s*=", lowered) and not re.search(r"(?:href|src)\s*=\s*[\"']https?:", lowered))


def library():
    """{id: {"label": str, variant: svg}} - built-ins plus the optional folder."""
    found = {k: dict(v) for k, v in _BUILTIN.items()}
    folder = _folder()
    if folder:
        for file in sorted(folder.glob("*.svg")):
            parts = file.name[:-4].split(".")
            if len(parts) != 2 or not _SAFE.match(parts[0]) or not _SAFE.match(parts[1]):
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
            if _svg_ok(text):
                found.setdefault(parts[0], {"label": parts[0]})[parts[1]] = text
        for file in sorted(folder.glob("*.label.txt")):
            rid = file.name[: -len(".label.txt")]
            if rid in found:
                found[rid]["label"] = file.read_text(encoding="utf-8").strip()[:30] or rid
    return found


def catalog():
    """ids the model may choose from, with their Korean names."""
    return {rid: item["label"] for rid, item in library().items()}


def pick(resource_id, variant):
    item = library().get(resource_id or "")
    return (item or {}).get(variant) or ""
