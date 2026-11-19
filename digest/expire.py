#!/usr/bin/env python3
"""Expire cached company insight reports so the next request generates them again.

Reports are cached for DIGEST_TTL_MONTHS (default 1). Callers cannot force a rebuild; an operator
expires a report here instead, and the next normal request regenerates it.

    python -m digest.expire --company-id <uuid> [--account-id <uuid>] [--year 2026 --quarter 3]
    python -m digest.expire --cap-ttl     # shorten stored expiries to collected_at + TTL (after a TTL change)

Without --account-id every account's copy of that company is expired. Prints what changed.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from uuid import UUID

from .report import _connect, months_after, ttl_months

QUARTERS = (1, 2, 3, 4)


def _rows(conn, company_id=None, account_id=None, year=None):
    where, params = [], []
    for column, value in (("company_id", company_id), ("account_id", account_id), ("report_year", year)):
        if value is not None:
            where.append(f"{column}=%s")
            params.append(value)
    query = ("SELECT account_id::text, company_id::text, report_year, company_name, "
             + ", ".join(f"q{q}_toon, q{q}::text" for q in QUARTERS)
             + " FROM digest.ir_cache" + (" WHERE " + " AND ".join(where) if where else "") + " FOR UPDATE")
    return conn.execute(query, params).fetchall()


def _update(conn, row, quarter, value, column_expiry):
    from psycopg import sql
    from .storage import dump_document
    conn.execute(sql.SQL("UPDATE digest.ir_cache SET {}=%s, {}=NULL, expires_at=%s, updated_at=clock_timestamp() "
                         "WHERE account_id=%s AND company_id=%s AND report_year=%s").format(
        sql.Identifier(f"q{quarter}_toon"), sql.Identifier(f"q{quarter}")),
        (dump_document(value), column_expiry, row[0], row[1], row[2]))


def change(*, company_id=None, account_id=None, year=None, quarter=None, cap_ttl=False, now=None):
    """Expire (or cap to the TTL) the matching quarter reports. Returns one line per changed report."""
    from .storage import load_document
    now = now or datetime.now(timezone.utc)
    changed = []
    with _connect() as conn:
        for row in _rows(conn, company_id, account_id, year):
            for index, q in enumerate(QUARTERS):
                if quarter is not None and q != quarter:
                    continue
                toon, legacy = row[4 + index * 2], row[5 + index * 2]
                if toon is None and legacy is None:
                    continue
                value = load_document(toon, json.loads(legacy) if legacy else None)
                old = datetime.fromisoformat(value["expires_at"])
                if cap_ttl:
                    new = min(old, months_after(datetime.fromisoformat(value["collected_at"]), ttl_months()))
                else:
                    new = min(old, now)
                if new == old:
                    continue
                value["expires_at"] = new.isoformat()
                _update(conn, row, q, value, new)
                changed.append({"account_id": row[0], "company_id": row[1], "company": row[3], "year": row[2],
                                "quarter": q, "expires_at": {"from": old.isoformat(), "to": new.isoformat()}})
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--company-id", type=UUID)
    parser.add_argument("--account-id", type=UUID)
    parser.add_argument("--year", type=int)
    parser.add_argument("--quarter", type=int, choices=QUARTERS)
    parser.add_argument("--cap-ttl", action="store_true", help="shorten expiries longer than collected_at + TTL")
    args = parser.parse_args()
    if not args.cap_ttl and args.company_id is None:
        parser.error("--company-id is required unless --cap-ttl")
    changed = change(company_id=str(args.company_id) if args.company_id else None,
                     account_id=str(args.account_id) if args.account_id else None,
                     year=args.year, quarter=args.quarter, cap_ttl=args.cap_ttl)
    print(json.dumps({"changed": len(changed), "reports": changed}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
