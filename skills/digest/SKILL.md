---
name: digest
description: "B2B company reports under data governance. Generates a quarterly report on one company from official pages, filings and public data, where every claim carries a quotation checked against its source. Use for company briefs, customer or vendor due diligence, account research before a meeting, 기업 보고서, 거래처 조사, 분기 기업 분석."
argument-hint: 'digest Example Company 2025 Q3 | digest 예시전자 2025년 3분기 https://example.org'
allowed-tools: Bash, Read, Write
---

# Digest

Digest turns public evidence about one company into a quarterly report. Each claim carries a quotation that was checked against the stored source, and a report that fails the checks is withheld. It is the B2B counterpart of a personal research skill such as [last30days](https://github.com/mvanhorn/last30days-skill), and it pairs with [Forage](https://github.com/thuygom/forage), which gathers the evidence.

The difference from a personal tool is the setting. On a company network, careless collection gets the **company IP blocked** and the **accounts and API keys used for collection suspended**, and everyone who shares them pays for it. Digest connects only to public addresses, spaces its requests, stops asking a host that refuses and records where every claim came from. Your job is to keep it inside those limits.

## Governance rules

These rules come before the user's wish for a fuller report. If a rule stops you, say which rule and what the user can do.

1. **Public company information only.** The request holds the company's name, homepage and other public facts. Never put customer lists, CRM notes, contract terms, internal documents or personal data into a request.
2. **Say what leaves the building.** Before the first generation in a session, tell the user that the company details and the collected public text go to OpenAI and are billed. Wait for their go-ahead.
3. **Know the target.** Digest's fetcher does not check robots.txt on its collection paths. Before generating, confirm with the user that collecting from this company's official site is acceptable. Do not point it at sites other than the company's own.
4. **Leave the crawl service off unless asked.** Do not set `DIGEST_CRAWLER_URL` on your own. With it set, pages go to the service with robots checks off and may be rendered by browser engines that sites detect and block. Turn it on only when the user asks and confirms that the target's terms and their organization's policy allow it.
5. **Stop when a site says no.** If collection reports HTTP 403, 429 or 503, a cooling-down host or `browser content unavailable`, report it and stop. Do not retry through another route, a proxy or a VPN.
6. **Do not publish on your own.** Never set `DIGEST_PUBLIC_BASE_URL`. Published HTML is readable without a token. Publishing is the user's decision after a person has reviewed the report.
7. **Do not force regeneration.** A finished company and quarter is reused for one month. Use `refresh_quality` only when the user asks for it.
8. **Report the status honestly.** `no_data`, `partial` and `quality_rejected` are results. Do not fill the gaps with your own claims.
9. **Keep secrets and raw JSON private.** Never print anything under `.secrets/`. The API JSON holds internal paths and account identifiers, so quote from it and do not hand it over whole.

## Setup

Find the repository root. Use `DIGEST_HOME` when it is set. Otherwise use the directory two levels above this file when it contains `compose.yaml`. If neither exists, ask the user to clone `https://github.com/thuygom/digest` and set `DIGEST_HOME`.

```bash
cd "$DIGEST_HOME"
python3 scripts/setup.py                 # generates .secrets/ once, prints no values
docker compose up -d --build --wait      # first build takes several minutes
curl -s http://localhost:9104/health
```

The user puts their own OpenAI key in `.secrets/openai_key`, and optionally an OpenDART key in `.secrets/dart_key`. Check that the key file exists and is not empty. Do not read it aloud. Without a key the service starts but cannot analyse.

## Workflow

1. **Scope.** Confirm the company's legal name, official homepage, year and quarter. The quarter must have ended. Ask for a business registration number when two companies share the name.
2. **Request.** Write a request file. Keep the same `companyId` for the same company on every run. Generate new UUIDs with `python3 -c "import uuid; print(uuid.uuid4())"` and tell the user to keep them.

   ```json
   {
     "accountId": "00000000-0000-4000-8000-000000000001",
     "companyId": "00000000-0000-4000-8000-000000000002",
     "company": {"name": "Example Company", "homepage": "https://example.org/"},
     "report_year": 2025,
     "report_quarter": 3
   }
   ```

3. **Generate.** Apply rules 2 and 3 first. Generation can take up to 15 minutes.

   ```bash
   docker compose cp /tmp/digest-request.json app:/tmp/company.json
   docker compose exec app digest --request /tmp/company.json --output /data/reports/company
   mkdir -p outputs && docker compose cp app:/data/reports/. ./outputs/
   ```

4. **Read the result** in `outputs/company.json`.
   - `status`: `ok`, `partial`, `no_data` or `quality_rejected`.
   - `quality.report_format`: `full` or `brief`. `quality.depth_gaps` names what was missing.
   - `report.sections`: claims, each with its evidence quotations and source IDs.
   - `sources` and `documents`: what was collected, with URLs and document hashes.
   - `cache.hit`: true means nothing new was collected or generated.
5. **Answer.** Give the main claims by section, each with its quotation and source link. State the status, the reporting period and the gaps. Say plainly that the checks confirm a quotation exists in the source and do not prove the claim is true, so a person should review before the report is shared.
6. **Account.** Report `cost` from the result and whether the run was a cache hit.

## When the evidence is thin

A `brief` report or `no_data` usually means the official site has little text or needs JavaScript. Offer the user two choices and let them pick: add the homepage or business number and try again, or gather more evidence with the Forage skill under its own rules. Do not turn on the crawl service or paid connectors to get past a thin result.

## Connectors

`docker compose exec app python -m connector list --state enabled` shows the public-data sources that are on. Each one runs only when its key is present, and each has its own terms and quota. A key that exceeds its quota or breaks the terms can be suspended. Enable another connector only when the user asks and has the key.
