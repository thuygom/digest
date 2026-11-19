"""Normalize audited DART/ECOS collection exports, then use the shared review gate.

Dry run by default. This adapter does not collect data or create database objects.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re

from digest.support import secret_for_env
from .core import load_config
from .store import prepare_records, insert_records

_FINANCIAL_CONCEPT = re.compile(r"(?:ifrs-full|ifrs|dart|ias)_[A-Za-z][A-Za-z0-9_]{0,250}|-표준계정코드 미사용-")


def prepare_collection(company_bundles, industry_records, source_policies, cutoff, *, config=None):
    """Review an audited collector export; original source values stay unchanged.

    The DART API's public XBRL `account_id` is renamed financial_concept_id;
    private account identifiers never qualify for that narrow normalization.
    """
    config = config or load_config()
    policies = deepcopy(source_policies)
    financial = policies.get("dart_financial", {})
    if "account_id" in financial.get("public_data_fields", []):
        financial["public_data_fields"] = ["financial_concept_id" if field == "account_id" else field
                                           for field in financial["public_data_fields"]]
    batches = [(value["company"], value["records"]) for value in company_bundles]
    batches.append(({}, industry_records))
    rows, summaries, seen = [], [], set()
    cross_batch_duplicates = 0
    for company, records in batches:
        grouped = {}
        for original in records:
            record = deepcopy(original)
            source = record.pop("source", record.get("provider", ""))
            record["provider"] = source
            if source == "dart_financial":
                data = record.get("data", {})
                concept = data.get("account_id")
                if isinstance(concept, str) and _FINANCIAL_CONCEPT.fullmatch(concept):
                    data["financial_concept_id"] = data.pop("account_id")
                    record["text"] = re.sub(r"(?m)^account_id:", "financial_concept_id:", record.get("text", ""))
            digest = hashlib.sha256(json.dumps(record, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]
            record.setdefault("source_id", "connector-" + source + "-" + digest)
            grouped.setdefault(source, []).append(record)
        normalized = {"results": [{"provider": provider, "status": "ok", "records": values}
                                  for provider, values in grouped.items()]}
        accepted, review = prepare_records(company, normalized, policies, cutoff, config=config)
        summaries.append(review)
        for row in accepted:
            if row["record_key"] in seen:
                cross_batch_duplicates += 1
                continue
            seen.add(row["record_key"])
            rows.append(row)
    reasons = Counter()
    for summary in summaries:
        reasons.update(summary["reasons"])
    return rows, {"input_count": sum(summary["input_count"] for summary in summaries),
                  "accepted_count": len(rows), "rejected_count": sum(summary["rejected_count"] for summary in summaries),
                  "duplicate_count": cross_batch_duplicates + sum(summary["duplicate_count"] for summary in summaries),
                  "reasons": dict(reasons), "providers": dict(Counter(row["provider"] for row in rows)),
                  "subjects": dict(Counter(row["subject_key"] for row in rows)), "reviews": summaries}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True,
                        help="Audited dart-bundles.json, ecos-records.json and source-policies.json directory")
    parser.add_argument("--cutoff", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--review-output", type=Path)
    args = parser.parse_args()
    paths = [args.directory / name for name in ("dart-bundles.json", "ecos-records.json", "source-policies.json")]
    if any(path.stat().st_size > 64 * 1024 * 1024 for path in paths):
        parser.error("Input file exceeds 64 MiB")
    rows, review = prepare_collection(*(json.loads(path.read_text()) for path in paths), args.cutoff)
    if args.review_output:
        fd = os.open(args.review_output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as stream:
            os.fchmod(stream.fileno(), 0o600)
            json.dump({"review": review, "rows": rows}, stream, ensure_ascii=False, indent=2)
    if args.apply:
        import psycopg
        dsn = secret_for_env("COMPANY_EVIDENCE_DATABASE_URL")
        if not dsn:
            parser.error("COMPANY_EVIDENCE_DATABASE_URL or *_FILE is required for --apply")
        with psycopg.connect(dsn, connect_timeout=5, options="-c statement_timeout=5000") as conn:
            review["write"] = insert_records(conn, rows)
    print(json.dumps({"mode": "apply" if args.apply else "dry_run", **{k: v for k, v in review.items() if k != "reviews"}},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": "Evidence review/persistence failed"}))
        raise SystemExit(1) from None
