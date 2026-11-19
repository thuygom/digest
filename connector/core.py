"""Small collection runner: provider modules return records, this module grades them."""
from __future__ import annotations

import asyncio
import calendar
from copy import deepcopy
from datetime import date, datetime, timezone
import hashlib
import importlib
import ipaddress
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import httpx
from functools import partial
from digest.tool_runtime import Tool, execute, instrument
from digest.support import canonical_company_name, secret_for_env

CONFIG = Path(__file__).with_name("config.json")
HOSTS = {
    "opendart.fss.or.kr", "apis.data.go.kr", "api.odcloud.kr", "ecos.bok.or.kr", "kosis.kr",
    "plus.kipris.or.kr", "data.sec.gov", "api.gleif.org",
    "datamarket-api.bigvalue.ai", "api.similarweb.com", "api.firecrawl.dev",
    "api.exa.ai", "api.tavily.com", "api.apify.com", "api.parallel.ai",
    "openapi.hrdkorea.or.kr", "sgisapi.kostat.go.kr",
}


class Unavailable(Exception):
    def __init__(self, status, reason):
        self.status, self.reason = status, reason


def digits(value):
    return re.sub(r"\D", "", str(value or ""))


def require(value, reason):
    if value is None or value == "" or value == {} or value == []:
        raise Unavailable("not_applicable", reason)
    return value


def public_url(url):
    """Never retain signed links or credentials in evidence metadata."""
    try:
        p = urlsplit(str(url))
        if p.scheme not in {"https", "http"} or not p.hostname or p.username or p.password:
            return ""
        if p.hostname in {"localhost", "localhost.localdomain"} or p.hostname.endswith(".local"):
            return ""
        try:
            if not ipaddress.ip_address(p.hostname).is_global:
                return ""
        except ValueError:
            pass
        private = re.compile(r"key|token|secret|signature|authorization|credential", re.I)
        if any(private.search(k) or k.casefold() in {"sig", "nonce"} for k, _ in parse_qsl(p.query)):
            return ""
        return urlunsplit((p.scheme, p.netloc, p.path, p.query, ""))
    except ValueError:
        return ""


def parse_date(value):
    text = str(value or "").strip()
    quarter = re.fullmatch(r"(\d{4})[Qq]([1-4])", text)
    if quarter:
        year, month = int(quarter[1]), int(quarter[2]) * 3
        return date(year, month, calendar.monthrange(year, month)[1])
    if re.fullmatch(r"\d{4}", text):
        text += "-01-01"
    elif re.fullmatch(r"\d{6}", text):
        text = text[:4] + "-" + text[4:] + "-01"
    elif re.fullmatch(r"\d{8}", text):
        text = text[:4] + "-" + text[4:6] + "-" + text[6:]
    else:
        text = text[:10].replace(".", "-").replace("/", "-")
        if re.fullmatch(r"\d{4}-\d{2}", text):
            text += "-01"
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def grade(record, reference, authority):
    """1: recent primary source; 2: dated supporting source; 3: needs review."""
    as_of = parse_date(record.get("as_of"))
    if record.get("identity") not in {"verified", "industry"}:
        return 3, "identity_unconfirmed"
    if record.get("content_quality") not in {"structured", "full_text"}:
        return 3, "snippet_or_partial"
    if not as_of:
        return 3, "source_date_unknown"
    if as_of > reference:
        return 3, "after_analysis_cutoff"
    if as_of < date(reference.year - 2, 1, 1):
        return 3, "older_than_three_calendar_years"
    def within(months):
        index = reference.year * 12 + reference.month - 1 - months
        year, month = divmod(index, 12)
        month += 1
        return as_of >= date(year, month, min(reference.day, calendar.monthrange(year, month)[1]))
    if within(18) and authority == "primary":
        return 1, "primary_within_18_months"
    return 2, "supporting_or_within_three_calendar_years"


def record(title, url, text, *, as_of=None, identity="candidate", quality="structured",
           kind="company_data", data=None):
    return {"title": str(title)[:300], "page_url": public_url(url), "text": str(text)[:24000],
            "as_of": as_of, "identity": identity, "content_quality": quality,
            "kind": kind, "data": data or {}}


def fields_text(row, fields):
    return "\n".join(f"{label}: {row[key]}" for key, label in fields.items()
                     if row.get(key) not in (None, "", "-"))


def exact_name(left, right):
    return bool(canonical_company_name(left)) and canonical_company_name(left) == canonical_company_name(right)


def load_config(path=None):
    config = json.loads(Path(path or os.getenv("DIGEST_CONNECTOR_CONFIG") or CONFIG).read_text())
    for name, spec in config["connectors"].items():
        if not isinstance(spec.get("enabled"), bool) or spec.get("tier") not in {1, 2, 3}:
            raise ValueError(f"Invalid connector config: {name}")
    for variable, enabled in (("DIGEST_CONNECTOR_ENABLE", True), ("DIGEST_CONNECTOR_DISABLE", False)):
        for name in filter(None, (x.strip() for x in os.getenv(variable, "").split(","))):
            if name not in config["connectors"]:
                raise ValueError(f"Unknown connector: {name}")
            config["connectors"][name]["enabled"] = enabled
    return config


def inventory(config=None):
    config = config or load_config()
    return [{"name": name, **deepcopy(spec), "credential_present":
             bool(secret_for_env(spec["credential"])) if spec.get("credential") else None}
            for name, spec in config["connectors"].items()]


class HTTP:
    """Fixed provider hosts only; no redirects, bounded bodies, no credential-bearing errors."""
    def __init__(self, client):
        self.client, self.calls, self.mcp_headers = client, 0, {}

    async def get(self, url, *, method="GET", params=None, headers=None, json_body=None, xml=False):
        p = urlsplit(url)
        if p.scheme != "https" or p.hostname not in HOSTS or p.username or p.password or p.port not in {None, 443}:
            raise ValueError("Unsupported provider URL")
        self.calls += 1
        async with self.client.stream(method, url, params=params, headers=headers, json=json_body) as response:
            if response.status_code in {401, 403}:
                raise Unavailable("auth_required", f"HTTP {response.status_code}")
            if response.status_code == 402:
                raise Unavailable("payment_required", "HTTP 402")
            if response.status_code == 429:
                raise Unavailable("rate_limited", "HTTP 429")
            response.raise_for_status()
            if response.headers.get("mcp-session-id"):
                self.mcp_headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body.extend(chunk)
                if len(body) > 4 * 1024 * 1024:
                    raise ValueError("Provider response too large")
        if xml:
            if b"<!ENTITY" in body.upper() or b"<!DOCTYPE" in body.upper():
                raise ValueError("XML declarations prohibited")
            return ET.fromstring(body)
        if not body:
            return {}
        if body.lstrip().startswith((b"event:", b"data:")):
            events = [json.loads(line[5:].strip()) for line in body.decode().splitlines() if line.startswith("data:")]
            return next((event for event in reversed(events) if event.get("id") == (json_body or {}).get("id")), {})
        return json.loads(body)


def public_items(payload):
    """data.go.kr JSON envelope, including error replies delivered with HTTP 200."""
    response = payload["response"]
    code = str(response["header"]["resultCode"])
    if code not in {"00", "0", "000", "NORMAL_SERVICE"}:
        raise Unavailable("upstream_error", "data.go.kr resultCode=" + code[:20])
    body = response.get("body", {})
    rows = body.get("items", {}) or {}
    if isinstance(rows, dict):
        rows = rows.get("item", []) or []
    return rows if isinstance(rows, list) else [rows]


@instrument("connectors.collect", resource="io")
async def collect(company, year, quarter, *, only=None, config=None, client=None, existing=None, cutoff=None):
    config = config or load_config()
    if not isinstance(company, dict):
        raise ValueError("Company must be a JSON object")
    if not 2015 <= year <= 2100 or quarter not in {1, 2, 3, 4}:
        raise ValueError("Invalid reporting period")
    reference = parse_date(cutoff) if cutoff else datetime.now(timezone.utc).date()
    if reference is None:
        raise ValueError("Invalid analysis cutoff")
    names = list(only) if only is not None else list(config["connectors"])
    unknown = set(names) - config["connectors"].keys()
    if unknown:
        raise ValueError("Unknown connectors: " + ",".join(sorted(unknown)))
    month = quarter * 3
    context = {"company": deepcopy(company), "year": year, "quarter": quarter,
               "period_end": f"{year}-{month:02}-{calendar.monthrange(year, month)[1]}",
               "analysis_cutoff": reference.isoformat(), "existing": existing}
    semaphore = asyncio.Semaphore(3)

    async def run(name, shared_client):
        spec = config["connectors"][name]
        result = {"provider": name, "enabled": spec["enabled"], "configured_tier": spec["tier"],
                  "records": [], "status": "disabled", "reason": spec.get("disabled_reason", ""),
                  "cost": {"requests": 0, "paid": spec.get("paid", False), "amount": None,
                           "note": "No price estimate; see paid-upgrades.md"},
                  "collected_at": datetime.now(timezone.utc).isoformat()}
        if not spec["enabled"]:
            return result
        if not spec.get("module"):
            result.update(status="contract_required", reason=spec.get("disabled_reason", "API contract not available"))
            return result
        key = secret_for_env(spec["credential"]) if spec.get("credential") else None
        if spec.get("credential") and not key:
            result.update(status="credentials_missing", reason=spec["credential"] + " or *_FILE required")
            return result
        http = HTTP(shared_client)
        try:
            async with semaphore:
                module = importlib.import_module("connector." + spec["module"])
                rows = await asyncio.wait_for(module.fetch(context, spec.get("options", {}), key, http),
                                               min(float(spec.get("timeout", 30)), 300))
            seen, normalized = set(), []
            for row in rows[:50]:
                if not row.get("text") or not public_url(row.get("page_url", "")):
                    continue
                fingerprint = hashlib.sha256((row["page_url"] + row["text"]).encode()).hexdigest()[:16]
                if fingerprint in seen:
                    continue
                seen.add(fingerprint)
                tier, reason = grade(row, reference, spec.get("authority", "secondary"))
                if tier < spec["tier"]:
                    tier, reason = spec["tier"], "configured_source_tier_floor"
                normalized.append({**row, "source_id": f"connector-{name}-{fingerprint}",
                                   "provider": name, "tier": tier, "tier_reason": reason,
                                   "collected_at": result["collected_at"]})
            normalized.sort(key=lambda row: (row["tier"], -(parse_date(row.get("as_of")) or date.min).toordinal()))
            result.update(records=normalized, status="ok" if normalized else "no_data", reason="")
        except Unavailable as exc:
            result.update(status=exc.status, reason=exc.reason)
        except asyncio.TimeoutError:
            result.update(status="timeout", reason="connector deadline exceeded")
        except Exception as exc:
            # A malformed provider reply must not discard other collectors' evidence.
            result.update(status="failed", reason=type(exc).__name__)
        result["cost"]["requests"] = http.calls if spec["module"] != "legacy" else None
        if spec["module"] == "legacy":
            result["cost"].update(paid=None, note="Existing collector requests/costs are not measured by this runner")
        return result

    async def run_all(shared_client):
        completed = await execute([Tool("connector." + name, partial(run, name, shared_client), resource="http")
                                   for name in names], concurrency=3)
        results = [completed["connector." + name] for name in names]
        return {"analysis_cutoff": reference.isoformat(), "results": results,
                "tiers": {str(tier): [r for result in results for r in result["records"] if r["tier"] == tier]
                          for tier in (1, 2, 3)}}

    if client is not None:
        return await run_all(client)
    async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False,
                                 headers={"User-Agent": "Digest/0.1 company data collection"}) as shared_client:
        return await run_all(shared_client)
