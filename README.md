# Digest

[한국어](README.ko.md) · [API](docs/api.md) · [Architecture and attribution](docs/architecture.md)

An independent quarterly company research service. Digest collects official company pages, public disclosures and PDFs, performs business/news/financial/risk analysis, then composes a Korean report with source quotations. Unsupported claims and reports that fail the publication checks are withheld.

Digest pairs with [Forage](https://github.com/thuygom/forage), which gathers evidence from the web. Digest runs on its own; when connected, it hands JS rendering and the article and logo caches to Forage.

The workflow is informed by source analysis of [FinRpt](https://github.com/jinsong8/FinRpt). This is a separate implementation, not a redistribution of its code, trained models or dataset.

> [!IMPORTANT]
> **Digest is meant to be used under data governance.**
>
> [last30days](https://github.com/mvanhorn/last30days-skill) is an excellent research skill that gathers the last 30 days of a topic from many communities. [Forage](https://github.com/thuygom/forage) and Digest carry that idea into company research (B2B).
>
> Run a collection tool carelessly on a company network and **the company IP gets blocked and the accounts used for collection get suspended.** The damage does not stop with the person who ran it. Everyone behind that IP loses access, and a suspended account is hard to get back.
>
> Digest therefore connects only to public addresses, spaces its requests, rests a host that refuses it, records where every claim came from and withholds a report that fails its checks. Those controls have limits. They are listed under [Data governance and risks](#data-governance-and-risks).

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

PDF handling uses public `pypdf` and `pdfplumber` packages, retaining physical page numbers and table coordinates. Image-only documents are marked as needing OCR; no OCR service is bundled. Browser requests go through the same IP-pinned fetcher as static collection. The fetcher can check robots.txt, but the collection paths currently call it with that check off (see [Data governance and risks](#data-governance-and-risks)). No CAPTCHA or login bypass is provided.

## API and publication

- `GET /health`: process health.
- `POST /v1/complete/digest`: generate or reuse one company/quarter report.
- `POST /v1/cache/company`: read a fresh cached result without generation.

POST routes require the token from `.secrets/api_token` as a Bearer token. [API examples](docs/api.md) load it from disk without embedding it in source. There is one trusted service owner; the token grants access to all account partitions.

**HTML publication is disabled by default.** Set `DIGEST_PUBLIC_BASE_URL` to your intended origin and recreate the app to enable it. Published report HTML and its logo can then be read without a token; source evidence, private JSON and credentials are not exposed by the file route. Use HTTPS and a reverse proxy for remote access. See [operations](docs/operations.md).

## Data governance and risks

What the code does by default:

| Concern | Default behaviour | Code |
| --- | --- | --- |
| Where requests go | Only public addresses. Private and reserved IPs and URLs with credentials are rejected, redirects are rechecked, and each request is pinned to the validated address. | `digest/sources.py` |
| Request rate | At least 2 seconds between requests to one origin, or the site's Crawl-delay once its robots.txt has been read. | `digest/sources.py` |
| A site that refuses | After HTTP 403, 429 or 503 the origin is not requested again for the rest of that collection. | `digest/sources.py` |
| Provenance | Every claim carries a quotation checked against the stored source text. Numbers, periods and source identity are validated. Documents are kept with their SHA-256. | `digest/quality.py`, `digest/documents.py` |
| Publication | Off by default. A report that fails the checks is withheld. | `digest/report.py` |
| Model calls | Requests ask OpenAI not to store them, and account identifiers are not sent. | `digest/report.py` |
| Repeat work | A completed company and quarter is reused for one month, so the same sites are not collected again. | `digest/storage.py` |
| Secrets | Generated per installation into `.secrets/`, never printed, never in tracked files. The app binds to localhost and the database has no host port. | `scripts/setup.py`, `compose.yaml` |

What remains your responsibility:

| Item | State | Risk |
| --- | --- | --- |
| robots.txt | The fetcher implements the check (`robots=True`), but the website, sitemap, logo and document paths call it with the check off. | Digest may request paths a site operator has disallowed. Confirm that the target's terms permit collection, or turn the check on in `OfficialWeb.fetch` before you point it at sites you do not know. |
| Crawl service (`DIGEST_CRAWLER_URL`) | Off by default. | Pages are sent to the service with `respect_robots: false`. A blocked or empty page falls through to the next engine: `ego_lite`, then Firecrawl when that connector is on, otherwise the service's local chain and `playwright_stealth`. With Forage this inherits [Forage's risks](https://github.com/thuygom/forage#위험과-책임-있는-사용), including an **IP block** when a site detects the browser. |
| OpenAI | Needed for analysis and writing. | Company details and collected public text are sent to OpenAI and are billed. Check your organization's rules for external model use. |
| Public-data connectors | `website`, `dart`, `dart_staff`, `fsc_outline`, `fsc_finance`, `nps`, `nps_branches` and `nts` are on and run only when their key is present. Paid and third-party connectors are off. | Each source has its own terms, quota and key. A key that exceeds its quota or breaks the terms can be **suspended**. |
| Published HTML | Unauthenticated once you set `DIGEST_PUBLIC_BASE_URL`. | Claims and quotations about a real company become public. The checks confirm that a quotation exists, not that the claim is true. Have a person review before publishing. |
| API JSON | Authenticated. | It contains internal paths and account identifiers. Do not publish it as is. |

## Claude skill

Like [last30days](https://github.com/mvanhorn/last30days-skill), Digest ships a skill so an agent can use it directly. The skill tells the agent to stay inside the defaults above ([skills/digest/SKILL.md](skills/digest/SKILL.md)).

```text
/plugin marketplace add thuygom/digest
/plugin install digest@digest
```

Then `/digest Example Company 2025 Q3` has the agent write the request, run the report and read back the claims with their quotations. Without the plugin system, copy `skills/digest/` into `~/.claude/skills/` and set `DIGEST_HOME` to this repository. Evidence gathering beyond official pages belongs to the [Forage skill](https://github.com/thuygom/forage/tree/main/skills/forage).

## Local development and tests

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install --no-deps -e .
.venv/bin/python -m unittest discover -s tests -v
```

The lockfile includes the browser extra. For a smaller installation, `pip install -e .` omits Playwright; static HTML/PDF collection still works. To enable local JS rendering, install `.[browser]` and run `python -m playwright install chromium` (Linux may also need `--with-deps`). Configure your own PostgreSQL DSN and initialize it with `scripts/sql/schema.sql` before starting the native server; the CLI calls that running server. [Configuration details](docs/operations.md) cover native paths and secrets.

The tests use synthetic data and mocked paid APIs. The Docker verification additionally exercises a real PostgreSQL instance, PDF extraction and local Chromium. Linux x86-64 is the verified deployment target; other OS/architectures have not been tested on hardware. Native batch locking uses POSIX `fcntl`; use Docker on Windows.

## Acknowledgements

Digest stands on the work of others. Thank you to the people who built these.

| Project | Role in Digest |
| --- | --- |
| [FinRpt](https://github.com/jinsong8/FinRpt) | The collect, analyse by domain, then synthesise structure was learned from reading this project. No source, weights or dataset are included. See [attribution](docs/architecture.md). |
| [last30days](https://github.com/mvanhorn/last30days-skill) (Matt Van Horn, MIT) | The idea of packaging research as an agent skill. No code is taken from it. |
| [Forage](https://github.com/thuygom/forage) | The companion collector for JS pages, article and logo caches. |
| [pypdf](https://github.com/py-pdf/pypdf), [pdfplumber](https://github.com/jsvine/pdfplumber) | PDF pages, text and table coordinates. |
| [Playwright](https://github.com/microsoft/playwright) | Local rendering of JS pages. |
| [Pretendard](https://github.com/orioncactus/pretendard) (SIL OFL 1.1) | The report typeface, bundled as `digest/assets/pretendard.woff2` with [its license](digest/assets/OFL.txt). |
| [TOON](https://github.com/toon-format/toon) | The stored payload format. |
| OpenDART and the public-data portals listed in [connector/README.md](connector/README.md) | The filings and statistics the reports cite. |

## License

Digest code is [MIT](LICENSE). Dependencies retain their own licenses. Upstream research and implementation boundaries are documented in [attribution](docs/architecture.md). No original deployment data, credentials, proprietary branding or private Git history is included.
