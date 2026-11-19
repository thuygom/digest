# API

One trusted owner controls this service. Account/company UUIDs partition stored reports; they are not tenant authentication. Every POST requires `Authorization: Bearer <service token>`. Do not put the token in URLs.

## Generate or reuse

`POST /v1/complete/digest`

```json
{
  "accountId": "00000000-0000-4000-8000-000000000001",
  "companyId": "00000000-0000-4000-8000-000000000002",
  "company": {
    "name": "Example Company",
    "homepage": "https://example.org/"
  },
  "report_year": 2025,
  "report_quarter": 3
}
```

Replace the fictional company. `company.name` is required for a new generation; include an official `homepage` to improve identity matching. Supported optional company fields are `nameEn`, `bizNo`, `industry`, `ksicName`, `mainProducts`, `ceo`, `companyType`, `companySize`, `market`, `employeeCount`, `foundedDate`. Values must be strings or integers of at most 2,048 characters. Unknown fields are discarded. Send public company information only.

Both IDs must be UUIDs. Years range from 2015 to 2100 and quarters from 1 to 4; the quarter must have ended. Omitted period values default to the most recently completed quarter in Korea time. A completed cached result can be read without company fields. `refresh_quality: true` regenerates only when the stored pipeline revision is older; it is not an unconditional force-refresh flag.

Example client that reads the credential from disk:

```python
import json
from pathlib import Path
from urllib.request import Request, urlopen

payload = json.loads(Path("examples/company.json").read_text())
token = Path(".secrets/api_token").read_text().strip()
request = Request("http://127.0.0.1:9104/v1/complete/digest",
    data=json.dumps(payload).encode(),
    headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
with urlopen(request, timeout=930) as response:
    result = json.load(response)
print(result["status"], result["cache"]["hit"])
```

The response includes `report.sections` (claims and verified quotations), `quality`, `sources`, `documents`, `reporting_period`, `analysis_cutoff`, `cost`, `cache`, `collected_at` and `expires_at`. This authenticated JSON includes internal evidence paths and account identifiers: do not publish it wholesale.

- `status`: `ok`, `partial`, `no_data` or `quality_rejected`.
- `report.status` distinguishes missing sources, unavailable models, failed generation and supported output.
- `is_deliverable`: matching issuer-provided IR material was found. This is separate from HTML publication.
- `report_is_deliverable` and `report_url`: quality-approved HTML was actually published. Publication must first be enabled.
- `insight_url`: the responsive insight page (diagrams, a reading of recent changes, similar companies) published beside the report when its optional parts were produced.
- `quality.report_format`: `full`, or `brief` when the evidence was too thin for a full report; `quality.depth_gaps` names what was missing.
- `cache.hit`: no new collection/model generation was needed. `cache.openai_request_cost_usd` is zero on a cache hit; a generation estimate can be `null` if pricing is unknown.

A 200 response can contain `no_data` or a rejected report; check these fields rather than treating every HTTP success as a publishable report. Generation has a 900-second overall limit. Each generation runs in its own child process (`DIGEST_WORKERS`, default 4, at once); a second request for the same company and quarter waits for the first instead of generating again.

## Cache only

`POST /v1/cache/company` accepts `accountId` and `companyId` (or a `company.name` lookup). It returns `{"profile": ...}` or `{"profile": null}`. It reads the latest fresh profile and never starts collection or generation. For a specific historical quarter use the generation endpoint, which reuses completed results.

## Errors and public routes

Errors have `{"error":{"code":"...","message":"..."}}`. Invalid input returns 400, missing/incorrect authentication 401, an oversized body 413, generation timeout 504, and unavailable processing/storage 503. POST bodies are limited to 65,536 bytes. A timeout or connection failure can occur after a paid call; first retry the same cache key or inspect service state.

`GET /health` is unauthenticated process health, not an upstream-service readiness check. When publication is enabled, the generated HTML and its logo support unauthenticated GET/HEAD. JSON, evidence files, directory listings and arbitrary filesystem paths are never served by those routes.
