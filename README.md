# Digest

[한국어](README.ko.md) · [API](docs/api.md) · [Architecture and attribution](docs/architecture.md)

An independent quarterly company research service. Digest collects official company pages, public disclosures and PDFs, performs business/news/financial/risk analysis, then composes a Korean report with source quotations. Unsupported claims and reports that fail the publication checks are withheld.

Digest pairs with [Forage](https://github.com/thuygom/forage), which gathers evidence from the web. Digest runs on its own; when connected, it hands JS rendering and the article and logo caches to Forage.

The workflow is informed by source analysis of [FinRpt](https://github.com/jinsong8/FinRpt). This is a separate implementation, not a redistribution of its code, trained models or dataset.

## Quick start

Requires Git, Python 3.11+ for the setup script, and Docker Compose.

```sh
git clone https://github.com/thuygom/digest.git
cd digest
python3 scripts/setup.py
```

Put your own OpenAI API key in `.secrets/openai_key`. Optionally put an OpenDART key in `.secrets/dart_key`. Do not put keys in tracked source files. The setup script generates a fresh database password and service token, preserves existing files, and prints no secret values.

```sh
docker compose up -d --build --wait
curl http://localhost:9104/health
```

Compose starts the application and a dedicated PostgreSQL database with its own schema. No private CRM, shared database, Java runtime, private Python repository or LLM gateway is required; a crawl service is optional. The first build installs Chromium and PDF dependencies and takes several minutes. The database has no host port; the app binds to localhost.

Change the company and period in `examples/company.json`, then run:

```sh
docker compose exec app digest --request /app/examples/company.json --output /data/reports/company
```

The example is copied during the image build. If you edit it afterwards, copy it into the running container first:

```sh
docker compose cp examples/company.json app:/tmp/company.json
docker compose exec app digest --request /tmp/company.json --output /data/reports/company
mkdir -p outputs
docker compose cp app:/data/reports/. ./outputs/
```

The bundled company is fictional and demonstrates the request shape. Replace it with public information about a real company before generating a report. Choose a stable UUID for each company and an owner/account UUID; they partition the cache, not authenticate independent users. `python3 -c "import uuid; print(uuid.uuid4())"` generates a UUID.

Actual generation calls OpenAI and may incur charges. Without a key, the service and tests still start, but AI analysis is unavailable. The model is configurable through `.env`; your account must have access to the selected model.

## Workflow

1. Accept public company information directly in the request.
2. Collect official pages, declared sitemaps, rendered JS content, the company logo and verified PDF downloads. JS pages go to a crawl service when `DIGEST_CRAWLER_URL` is set (for example [Forage](https://github.com/thuygom/forage)) and to a local Chromium otherwise. Optional OpenDART collection checks company identity and reporting periods, including three years of periodic reports.
3. Combine official sources with public-data connectors and, when present, a collector's approved article cache. Business, news, financial and risk analysis run when the required evidence exists.
4. Validate quotes, numeric fidelity, periods and source identity; compose the report and apply publication quality checks.
5. Build the optional insight page: diagrams drawn from the evidence, a reading of recent changes, and similar companies.
6. Store company/year/quarter results, original evidence, document hashes and prior report versions. Completed reports are reused for one month without another model call, and a regeneration reuses the collector results already gathered.

PDF handling uses public `pypdf` and `pdfplumber` packages, retaining physical page numbers and table coordinates. Image-only documents are marked as needing OCR; no OCR service is bundled. Browser requests use the same robots-aware, IP-pinned fetcher as static collection. No CAPTCHA or login bypass is provided.

## API and publication

- `GET /health`: process health.
- `POST /v1/complete/digest`: generate or reuse one company/quarter report.
- `POST /v1/cache/company`: read a fresh cached result without generation.

POST routes require the token from `.secrets/api_token` as a Bearer token. [API examples](docs/api.md) load it from disk without embedding it in source. There is one trusted service owner; the token grants access to all account partitions.

**HTML publication is disabled by default.** Set `DIGEST_PUBLIC_BASE_URL` to your intended origin and recreate the app to enable it. Published report HTML and its logo can then be read without a token; source evidence, private JSON and credentials are not exposed by the file route. Use HTTPS and a reverse proxy for remote access. See [operations](docs/operations.md).

## Local development and tests

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m unittest discover -s tests -v
```

The lockfile includes the browser extra. For a smaller installation, `pip install -e .` omits Playwright; static HTML/PDF collection still works. To enable local JS rendering, install `.[browser]` and run `python -m playwright install chromium` (Linux may also need `--with-deps`). Configure your own PostgreSQL DSN and initialize it with `scripts/sql/schema.sql` before starting the native server; the CLI calls that running server. [Configuration details](docs/operations.md) cover native paths and secrets.

The tests use synthetic data and mocked paid APIs. The Docker verification additionally exercises a real PostgreSQL instance, PDF extraction and local Chromium. Linux x86-64 is the verified deployment target; other OS/architectures have not been tested on hardware. Native batch locking uses POSIX `fcntl`; use Docker on Windows.

## License

Digest code is [MIT](LICENSE). Dependencies retain their own licenses. Upstream research and implementation boundaries are documented in [attribution](docs/architecture.md). No original deployment data, credentials, proprietary branding or private Git history is included.
