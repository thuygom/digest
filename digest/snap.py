"""Collector results kept per company and quarter, so a regeneration reuses what was already collected.

Regenerating a report (after its TTL or an operator expiry) used to collect the homepage, logo and DART
again. Each collector's result is now stored under DIGEST_SNAPSHOT_DIR; within DIGEST_TTL_MONTHS a
completed collector is reused and only the missing or incomplete ones run again (2026-11-18:
one company's DART collection timed out once while its homepage and logo were fine).

    DIGEST_SNAPSHOT      1 (default) reuses snapshots; 0 always collects
    DIGEST_SNAPSHOT_DIR  default .run/snapshots (the persistent state volume in Compose)
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

INCOMPLETE = {"logo": "logo_collection_incomplete", "website": "website_collection_incomplete",
              "dart": "dart_collection_incomplete"}


def enabled() -> bool:
    return os.getenv("DIGEST_SNAPSHOT", "1") != "0"


def _path(company, year, quarter) -> Path:
    identity = [company.get(key) for key in ("bizNo", "dartCorpCode", "name", "homepage")] + [year, quarter]
    key = hashlib.sha256(json.dumps(identity, ensure_ascii=False, default=str).encode()).hexdigest()[:32]
    return Path(os.getenv("DIGEST_SNAPSHOT_DIR", ".run/snapshots")) / f"{key}.json"


def load(company, year, quarter, now=None) -> dict:
    """Completed, unexpired collector buckets by name ('logo', 'website', 'dart')."""
    if not enabled():
        return {}
    from .report import months_after, ttl_months
    try:
        stored = json.loads(_path(company, year, quarter).read_text())
    except (OSError, ValueError):
        return {}
    now = now or datetime.now(timezone.utc)
    usable = {}
    for name, entry in (stored or {}).items():
        try:
            fresh = months_after(datetime.fromisoformat(entry["collected_at"]), ttl_months()) > now
        except (KeyError, TypeError, ValueError):
            continue
        bucket = entry.get("bucket") or {}
        if fresh and INCOMPLETE.get(name) not in (bucket.get("gaps") or []):
            usable[name] = bucket
    return usable


def save(company, year, quarter, buckets: dict, now=None) -> None:
    """Store the collectors that just ran (underscore keys are run-local and left out); keep the others."""
    if not enabled() or not buckets:
        return
    path = _path(company, year, quarter)
    try:
        stored = json.loads(path.read_text())
    except (OSError, ValueError):
        stored = {}
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    for name, bucket in buckets.items():
        stored[name] = {"collected_at": stamp, "bucket": {k: v for k, v in bucket.items() if not k.startswith("_")}}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(stored, ensure_ascii=False, default=str))
        temporary.replace(path)
    except OSError:
        import logging
        logging.getLogger(__name__).warning("Collection snapshot not saved")
