"""Review public connector evidence before append-only persistence.

No collection, schema creation, or database writes happen on import or dry run.
Policies are operator-reviewed source permissions, not model-provided metadata.
"""
from __future__ import annotations
from digest.tool_runtime import instrument

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
from urllib.parse import urlsplit

from digest.support import secret_for_env
from .core import digits, grade, load_config, parse_date, public_url

REVIEW_VERSION = "company_evidence/v1"
MAX_RECORDS = 5000
BUSINESS_FIELDS = ("bizNo", "biz_no", "bizr_no", "bzno", "business_number", "businessNumber")
_PRIVATE_KEY = re.compile(r"account.?id|user.?id|person.?id|contact.?id|memo|password|secret|credential|authorization|cookie|api.?key|service.?key|access.?token|refresh.?token", re.I)
_SECRET_TEXT = re.compile(r"\bBearer\s+\S+|\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}|[\"']?(?:accountId|account_id|password|api_key|serviceKey|access_token)[\"']?\s*[:=]", re.I)
_ALLOWED_RECORD = frozenset({"provider", "source_id", "page_url", "title", "text", "as_of", "identity",
    "content_quality", "kind", "data", "collected_at", "tier", "tier_reason", "legacy_source_id"})
_PAYLOAD_FIELDS = frozenset({"title", "text", "kind", "data", "provider", "source_id", "page_url", "as_of",
                             "identity", "content_quality", "identity_evidence"})
_INSERT_COLUMNS = ("record_key", "provider", "subject_key", "company_name", "source_id", "source_url", "title",
    "kind", "as_of_raw", "as_of", "as_of_precision", "collected_at", "tier", "tier_reason", "authority",
    "review_version", "content_hash", "policy_reference", "payload_json")
_INSERT_SQL = "INSERT INTO digest.company_evidence (" + ",".join((*_INSERT_COLUMNS[:-1],'payload_toon')) + ") VALUES (" + \
    ",".join(["%s"] * len(_INSERT_COLUMNS)) + ") ON CONFLICT (record_key) DO NOTHING RETURNING record_key"


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value):
    return hashlib.sha256(_json(value).encode()).hexdigest()


def _has_private(value):
    if isinstance(value, dict):
        return any(_PRIVATE_KEY.search(str(key)) or _has_private(item) for key, item in value.items())
    if isinstance(value, list):
        return any(_has_private(item) for item in value)
    return isinstance(value, str) and bool(_SECRET_TEXT.search(value))


def _source_date(value):
    """Accept an entire date/period value; do not truncate malformed suffixes."""
    if not isinstance(value, (str, int)) or isinstance(value, bool):
        return None, None
    raw = str(value).strip()
    patterns = ((r"\d{4}", "year"), (r"\d{4}[Qq][1-4]", "quarter"),
                (r"\d{6}|\d{4}[-./]\d{2}", "month"), (r"\d{8}|\d{4}[-./]\d{2}[-./]\d{2}", "day"))
    for pattern, precision in patterns:
        if re.fullmatch(pattern, raw):
            return parse_date(raw), precision
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?", raw):
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).date(), "instant"
        except ValueError:
            pass
    return None, None


def _collected_at(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if moment.tzinfo is not None and moment <= datetime.now(timezone.utc) + timedelta(minutes=5):
            return moment.astimezone(timezone.utc).isoformat()
    except (ValueError, TypeError):
        pass
    return None


def _public_scalar(value):
    return value is None or isinstance(value, (str, bool, int)) or isinstance(value, float) and math.isfinite(value)


@instrument("evidence.review", resource="io")
def prepare_records(company, bundle, source_policies, cutoff, *, config=None):
    """Return (accepted_rows, review_summary), without touching any database.

    source_policies[provider] requires allow_persist, reference, source_hosts,
    public_data_fields, and (for industry records) an explicit industry_key.
    Full business numbers must match the requested company and the source row.
    Company names and the input `tier`/`identity` label never verify identity.
    """
    if not isinstance(company, dict) or not isinstance(bundle, dict) or not isinstance(source_policies, dict):
        raise ValueError("company, bundle and source policies must be objects")
    reference = cutoff if isinstance(cutoff, date) and not isinstance(cutoff, datetime) else _source_date(cutoff)[0]
    if reference is None or reference > datetime.now(timezone.utc).date():
        raise ValueError("Invalid review cutoff")
    config = config or load_config()
    results = bundle.get("results")
    if not isinstance(results, list):
        raise ValueError("Connector bundle results must be a list")
    if any(not isinstance(result, dict) or not isinstance(result.get("records"), list) for result in results):
        raise ValueError("Malformed connector result")
    if sum(len(result["records"]) for result in results) > MAX_RECORDS:
        raise ValueError("Connector bundle exceeds review record limit")
    requested_numbers = {digits(company.get(key)) for key in BUSINESS_FIELDS if company.get(key)}
    company_number = next(iter(requested_numbers)) if len(requested_numbers) == 1 else ""
    company_number = company_number if len(company_number) == 10 else ""
    accepted, rejected, seen = [], [], set()
    duplicates, total = 0, 0

    def reject(provider, reason):
        rejected.append({"provider": provider, "reason": reason})

    for result in results:
        if not isinstance(result, dict) or not isinstance(result.get("records"), list):
            raise ValueError("Malformed connector result")
        provider = str(result.get("provider") or "")
        spec = config.get("connectors", {}).get(provider, {})
        policy = source_policies.get(provider, {})
        for record in result["records"]:
            total += 1
            if not spec or not isinstance(policy, dict) or policy.get("allow_persist") is not True:
                reject(provider, "persistence_not_permitted"); continue
            policy_reference = public_url(policy.get("reference", ""))
            hosts = policy.get("source_hosts")
            fields = policy.get("public_data_fields")
            if (not policy_reference or not isinstance(hosts, list) or not hosts
                    or not all(isinstance(host, str) and host and "/" not in host for host in hosts)
                    or not isinstance(fields, list) or not all(isinstance(field, str) for field in fields)
                    or spec.get("authority") not in {"primary", "secondary"} or spec.get("tier") not in {1, 2, 3}):
                reject(provider, "invalid_source_policy"); continue
            if (not isinstance(record, dict) or record.get("provider") != provider
                    or result.get("status") != "ok"):
                reject(provider, "invalid_connector_record"); continue
            if _has_private(record):
                reject(provider, "private_or_secret_fields"); continue
            if set(record) - _ALLOWED_RECORD:
                reject(provider, "unreviewed_record_fields"); continue
            source_url = public_url(record.get("page_url", ""))
            try:
                permitted_url = bool(source_url and urlsplit(source_url).hostname in hosts
                                     and urlsplit(source_url).port in {None, 80, 443})
            except ValueError:
                permitted_url = False
            if not permitted_url:
                reject(provider, "source_url_not_permitted"); continue
            title, text = record.get("title"), record.get("text")
            if (not isinstance(title, str) or not title.strip() or len(title) > 300
                    or not isinstance(text, str) or not text.strip() or len(text) > 24000):
                reject(provider, "invalid_public_content"); continue
            source_id, kind = record.get("source_id"), record.get("kind")
            if (not isinstance(source_id, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,200}", source_id)
                    or not isinstance(kind, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", kind)):
                reject(provider, "invalid_source_metadata"); continue
            raw_date = record.get("as_of")
            as_of, precision = _source_date(raw_date)
            collected_at = _collected_at(record.get("collected_at") or result.get("collected_at"))
            if as_of is None or not collected_at:
                reject(provider, "invalid_source_date"); continue
            if as_of > reference:
                reject(provider, "after_analysis_cutoff"); continue
            data = record.get("data", {})
            if not isinstance(data, dict) or any(not _public_scalar(value) for value in data.values()):
                reject(provider, "invalid_structured_data"); continue
            if set(data) - set(fields):
                reject(provider, "unreviewed_data_fields"); continue
            identity = record.get("identity")
            identity_evidence = {}
            if identity == "industry":
                subject_key = policy.get("industry_key", "")
                if (not isinstance(subject_key, str) or not re.fullmatch(r"industry:[a-z0-9][a-z0-9._:-]{0,199}", subject_key)
                        or any(data.get(key) for key in BUSINESS_FIELDS)):
                    reject(provider, "industry_scope_not_explicit"); continue
                company_name = None
            elif identity == "verified":
                numbers = {digits(data.get(key)) for key in BUSINESS_FIELDS if data.get(key)}
                if not company_number or numbers != {company_number}:
                    reject(provider, "company_identifier_mismatch_or_missing"); continue
                if data.get("scope") == "industry" or kind == "industry_statistics":
                    reject(provider, "company_industry_scope_conflict"); continue
                subject_key = "bizno:" + company_number
                company_name = str(company.get("name") or "")[:300] or None
                if _has_private(company_name):
                    reject(provider, "private_or_secret_fields"); continue
                identity_evidence = {"bizno": company_number, "source_fields": [key for key in BUSINESS_FIELDS if data.get(key)]}
            else:
                reject(provider, "identity_unconfirmed"); continue
            tier, tier_reason = grade(record, reference, spec["authority"])
            if tier < spec["tier"]:
                tier, tier_reason = spec["tier"], "configured_source_tier_floor"
            if tier == 3:
                reject(provider, tier_reason); continue
            content = {"title": title, "text": text, "kind": kind, "data": data}
            content_hash = _digest(content)
            record_key = _digest([provider, subject_key, str(raw_date), source_url, content_hash])
            if record_key in seen:
                duplicates += 1; continue
            seen.add(record_key)
            payload = {**content, "provider": provider, "source_id": source_id, "page_url": source_url,
                       "as_of": str(raw_date), "identity": identity, "content_quality": record["content_quality"],
                       "identity_evidence": identity_evidence}
            accepted.append({"record_key": record_key, "provider": provider, "subject_key": subject_key,
                "company_name": company_name, "source_id": source_id, "source_url": source_url, "title": title,
                "kind": kind, "as_of_raw": str(raw_date), "as_of": as_of.isoformat(), "as_of_precision": precision,
                "collected_at": collected_at, "tier": tier, "tier_reason": tier_reason, "authority": spec["authority"],
                "review_version": REVIEW_VERSION, "content_hash": content_hash,
                "policy_reference": policy_reference, "payload_json": payload})
    return accepted, {"review_version": REVIEW_VERSION, "analysis_cutoff": reference.isoformat(),
        "input_count": total, "accepted_count": len(accepted), "rejected_count": len(rejected),
        "duplicate_count": duplicates, "reasons": dict(Counter(row["reason"] for row in rejected)),
        "subjects": dict(Counter(row["subject_key"] for row in accepted)), "rejected": rejected}


@instrument("evidence.persist", resource="io")
def insert_records(conn, rows):
    """Parameterized append-only inserts; caller owns transaction/commit and DDL."""
    if len(rows) > MAX_RECORDS:
        raise ValueError("Too many reviewed rows")
    for row in rows:
        if set(row) != set(_INSERT_COLUMNS) or row["review_version"] != REVIEW_VERSION or row["tier"] not in {1, 2}:
            raise ValueError("Expected reviewed persistence rows")
        payload = row["payload_json"]
        if not isinstance(payload, dict) or set(payload) != _PAYLOAD_FIELDS or _has_private(row):
            raise ValueError("Expected public whitelisted evidence payload")
        for column, key in (("title", "title"), ("kind", "kind"), ("provider", "provider"),
                            ("source_id", "source_id"), ("source_url", "page_url"), ("as_of_raw", "as_of")):
            if row[column] != payload[key]:
                raise ValueError("Reviewed row metadata changed")
        content_hash = _digest({key: payload[key] for key in ("title", "text", "kind", "data")})
        if (content_hash != row["content_hash"] or row["record_key"] != _digest(
                [row["provider"], row["subject_key"], row["as_of_raw"], row["source_url"], content_hash])):
            raise ValueError("Reviewed row content changed")
    inserted = 0
    for row in rows:
        from digest.storage import dump_document
        values = [row[key] for key in _INSERT_COLUMNS[:-1]] + [dump_document(row["payload_json"])]
        inserted += conn.execute(_INSERT_SQL, values).fetchone() is not None
    return {"attempted": len(rows), "inserted": inserted, "duplicates": len(rows) - inserted}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("company", "bundle", "policies"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--cutoff", required=True, help="Review cutoff YYYY-MM-DD")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--apply", action="store_true", help="Insert approved rows using COMPANY_EVIDENCE_DATABASE_URL[_FILE]")
    args = parser.parse_args()
    files = [args.company, args.bundle, args.policies]
    if any(path.stat().st_size > 64 * 1024 * 1024 for path in files):
        parser.error("Input file exceeds 64 MiB")
    company, bundle, policies = [json.loads(path.read_text()) for path in files]
    rows, review = prepare_records(company, bundle, policies, args.cutoff, config=load_config(args.config))
    if args.apply:
        import psycopg
        dsn = secret_for_env("COMPANY_EVIDENCE_DATABASE_URL")
        if not dsn:
            parser.error("COMPANY_EVIDENCE_DATABASE_URL or *_FILE is required for --apply")
        with psycopg.connect(dsn, connect_timeout=5, options="-c statement_timeout=5000") as conn:
            review["write"] = insert_records(conn, rows)
    print(json.dumps({"mode": "apply" if args.apply else "dry_run", **review}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # Driver exceptions may include connection details; only expose the type.
        print(json.dumps({"error": type(exc).__name__, "message": "Evidence review/persistence failed"}))
        raise SystemExit(1) from None
