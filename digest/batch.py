"""Explicit, resumable one-at-a-time company generation over the internal API."""
from __future__ import annotations
from .tool_runtime import instrument

import argparse
from collections import Counter
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import time
from uuid import UUID

import httpx

from .support import secret_for_env


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, state):
    state["updated_at"] = now()
    state["counts"] = dict(Counter(row["status"] for row in state["results"].values()))
    costs = [row.get("request_cost_usd") for row in state["results"].values()]
    state["known_request_cost_usd"] = round(sum(x for x in costs if isinstance(x, (int, float))), 8)
    state["unknown_cost_count"] = sum(x is None for x in costs)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        os.chmod(temporary, 0o600)
        json.dump(state, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)


def request_company(client, payload, *, sleep=time.sleep):
    # BUSY means no work started. Transport failures may have completed server-side;
    # the same quarter key reuses committed results, or BUSY waits for the old call.
    uncertain = False
    for attempt in range(61):
        try:
            response = client.post("/v1/complete/digest", json=payload)
        except httpx.TransportError:
            uncertain = True
            if attempt >= 2:
                return {"status": "failed", "error": "TRANSPORT_OUTCOME_UNKNOWN", "request_cost_usd": None}
            sleep(30)
            continue
        if response.status_code == 409:
            if attempt == 60:
                return {"status": "failed", "error": "BUSY_RETRY_EXHAUSTED", "request_cost_usd": 0}
            sleep(30)
            continue
        try:
            value = response.json()
        except ValueError:
            return {"status": "failed", "error": "INVALID_RESPONSE", "request_cost_usd": None}
        if response.status_code != 200:
            code = value.get("error", {}).get("code", "HTTP_ERROR")
            # Retry only failures that occur before generation. Other errors can
            # follow a paid call and are retained for explicit reconciliation.
            if code in {"CACHE_UNAVAILABLE", "CONTEXT_UNAVAILABLE"} and attempt < 2:
                sleep(30)
                continue
            return {"status": "failed", "http_status": response.status_code,
                    "error": code, "request_cost_usd": None}
        cache = value.get("cache", {})
        model_status = value.get("report", {}).get("status")
        status = ("failed" if model_status in {"generation_failed", "model_unavailable"}
                  else "published" if value.get("report_is_deliverable")
                  else "quality_rejected" if value.get("quality", {}).get("passed") is False and value.get("report", {}).get("sections")
                  else "collection_failed" if model_status == "no_sources" and value.get("web_research", {}).get("citations")
                  else "no_data")
        return {"status": status, "cache_hit": bool(cache.get("hit")),
                "report_status": model_status, "report_url": value.get("report_url"),
                "ir_is_deliverable": bool(value.get("is_deliverable")),
                "collection_gaps": value.get("gaps", []),
                "source_outcomes": value.get("research_page_results", []),
                "quality": value.get("quality"),
                "request_cost_usd": None if uncertain else cache.get("openai_request_cost_usd"),
                "generation_cost_usd": value.get("cost", {}).get("estimated_total_usd")}


@instrument("batch.run", resource="io")
def run(client, companies, account, year, quarter, state_path, *, refresh_quality=False):
    identity = {"accountId": account, "report_year": year, "report_quarter": quarter,
                "companies": companies}
    if refresh_quality: identity["refresh_quality"] = True
    if state_path.exists():
        state = json.loads(state_path.read_text())
        if state["manifest"] != identity:
            raise ValueError("Existing checkpoint belongs to a different manifest")
    else:
        state = {"manifest": identity, "started_at": now(), "results": {}}
    state["phase"] = "running"
    save(state_path, state)
    for company in companies:
        company_id = company["companyId"]
        if company_id in state["results"]:
            continue
        interrupted = state.get("current", {}) == company
        state["current"] = company
        save(state_path, state)
        request = {"accountId": account, "companyId": company_id, "company": company,
                   "report_year": year, "report_quarter": quarter}
        if refresh_quality: request["refresh_quality"] = True
        result = request_company(client, request)
        if interrupted:
            result["request_cost_usd"] = None
        state["results"][company_id] = {**result, "name": company["name"], "finished_at": now()}
        state["current"] = None
        save(state_path, state)
        print(json.dumps({"completed": len(state["results"]), "total": len(companies),
                          "companyId": company_id, "name": company["name"], **result}, ensure_ascii=False), flush=True)
    state.update(phase="finished", finished_at=now(), current=None)
    save(state_path, state)
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--account-id", required=True)
    parser.add_argument("--year", required=True, type=int)
    parser.add_argument("--quarter", required=True, type=int, choices=range(1, 5))
    parser.add_argument("--expected-count", required=True, type=int)
    parser.add_argument("--url", default="http://127.0.0.1:9104")
    parser.add_argument("--refresh-quality", action="store_true", help="Repair reports from an older pipeline once")
    args = parser.parse_args()
    account = str(UUID(args.account_id))
    companies = json.loads(args.manifest.read_text())
    if len(companies) != args.expected_count or len({x["companyId"] for x in companies}) != len(companies):
        raise ValueError("Manifest count or company uniqueness mismatch")
    for company in companies:
        UUID(company["companyId"])
    token = secret_for_env("DIGEST_API_TOKEN")
    if not token:
        raise ValueError("DIGEST_API_TOKEN_FILE is required")
    args.state.parent.mkdir(parents=True, exist_ok=True)
    with args.state.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with httpx.Client(base_url=args.url, headers={"Authorization": "Bearer " + token},
                          timeout=httpx.Timeout(930, connect=5), trust_env=False) as client:
            run(client, companies, account, args.year, args.quarter, args.state, refresh_quality=args.refresh_quality)


if __name__ == "__main__":
    main()
