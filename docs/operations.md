# Installation and operations

Docker Compose is the supported deployment path. Follow the README, then verify `docker compose ps` and `curl http://127.0.0.1:9104/health`.

## Configuration

`.env` configures Compose; native Python does not automatically load it. `scripts/setup.py` generates secrets once and preserves existing files. Keep `.secrets/` private and outside version control. The generated database DSN uses the Compose hostname `db`; native installations need their own DSN.

| Setting | Purpose |
| --- | --- |
| `DIGEST_PORT` | Host port in Compose, server port in native mode; default 9104 |
| `DIGEST_MODEL` | Model ID for analysis and writing |
| `DIGEST_CRAWLER_URL` | Optional crawl service for JS pages, site maps and brand capture; empty uses local Chromium |
| `DIGEST_TTL_MONTHS` | Report freshness in months (default 1) |
| `DIGEST_WORKERS`, `DIGEST_ISOLATE` | Child processes for generation (default 4, on) |
| `DIGEST_SNAPSHOT`, `DIGEST_SNAPSHOT_DIR` | Reuse of collector results on regeneration (default on) |
| `DIGEST_INSIGHT`, `DIGEST_SOURCE_SELECT` | Optional insight page and source-relevance selection (default on) |
| `OPENAI_API_KEY_FILE` | File containing your OpenAI key |
| `API_K_DART_FILE` | Optional OpenDART key file |
| `DIGEST_DATABASE_URL_FILE` | PostgreSQL DSN file |
| `DIGEST_API_TOKEN_FILE` | Service Bearer token file |
| `DIGEST_PUBLIC_BASE_URL` | Empty disables publication; otherwise use your HTTPS origin |
| `DIGEST_PUBLIC_DIR`, `DIGEST_DOCUMENT_DIR`, `DIGEST_EVIDENCE_DIR` | Persistent output directories |
| `DIGEST_DART_CACHE` | OpenDART corporation-index cache path |

Secrets can alternatively use the environment variable without `_FILE`; direct values take precedence. Files are preferable for local operations. `DIGEST_OPENAI_RESPONSES_URL` overrides the model endpoint for a compatible trusted provider; the API credential is sent to that URL, so leave the default unless you control the destination. Defaults are defined in `compose.yaml` and `digest/support.py`.

To enable publication, set the public origin in `.env` and run `docker compose up -d`. Put a TLS reverse proxy in front of the localhost app port. Published HTML is intentionally unauthenticated. To stop serving it, clear the origin and recreate the app. Existing output files remain in the volume.

## Native installation

Install the dependencies as in the README, create an isolated PostgreSQL database/user, and initialize that database using `scripts/sql/schema.sql`. Set the secret file variables above, using absolute paths and a DSN appropriate for your host. Start `.venv/bin/digest-server`, then call `.venv/bin/digest --request examples/company.json --output outputs/company`. The CLI requires the running server. Static collection does not need Playwright; JS rendering additionally needs `.[browser]` and Chromium.

## Storage and cache

Compose uses named `database` and `reports` volumes. Reports/evidence/PDFs live under `/data`; preserve both volumes. `docker compose down` preserves them. **`docker compose down -v` deletes them.** Do not run it against an installation whose data you need.

Example database backup (contains private account/evidence data):

```sh
mkdir -p backups
chmod 700 backups
(umask 077; docker compose exec -T db pg_dump -U digest -d digest -Fc > backups/digest.dump)
```

Back up the reports volume and `.secrets/` separately using your normal encrypted backup procedure. Pause generation while taking a coordinated backup. Restore only into a separate empty installation first and verify reports before switching. Container recreation is not a backup.

Results carry a one-month freshness timestamp (`DIGEST_TTL_MONTHS`); generation/model failures use a ten-minute retry interval. A fresh result is reused; once it has expired the next request regenerates it. Callers cannot force a rebuild unless `DIGEST_FORCE_REFRESH=1`; an operator expires a stored report with `python -m digest.expire`. Previous versions and evidence are retained, not deleted on expiry. `refresh_quality` only replaces an older pipeline revision, not a current completed result.

Reviewed public-data records are loaded into `digest.company_evidence` with `python -m connector.reviewed_import` (see [connector/README.md](../connector/README.md)).

## Sequential batches

`python -m digest.batch --help` documents CLI flags. The manifest is a JSON array of companies, each with `companyId`, `name` and optional public fields such as `homepage`. Supply `--account-id`, `--year`, `--quarter`, `--expected-count`, `--manifest` and `--state` separately. The client calls the running server, stores resumable state, and avoids concurrent runs using a POSIX file lock. Keep state and generated reports outside Git. Windows users should run it inside Docker.

## Verification

Run integration tests only against a disposable installation: they write synthetic fixtures and exercise schema projection.

```sh
DIGEST_PORT=19104 docker compose -p digest-test up -d --build --wait
DIGEST_PORT=19104 docker compose -p digest-test exec -T \
  -e TEST_DIGEST_DATABASE_URL_FILE=/run/secrets/db_url \
  -e DIGEST_BROWSER_TEST=1 app python -m unittest discover -s tests -v
DIGEST_PORT=19104 docker compose -p digest-test down -v
```

These tests exercise a fresh PostgreSQL schema, CLI-to-HTTP generation, publication, cache reuse, actual PDF text/tables and Chromium JS rendering. Source/model responses are synthetic; no paid API is contacted. Linux x86-64 is verified. Other hardware, live model access, live website compatibility and restoration of your own backups require your environment's checks.

Generation makes paid model/web-search calls. Cost fields are estimates for supported model IDs; consult provider billing for final cost and quotas. A failed or interrupted request can still incur charges. Run one app instance because the generation lock is process-local.
