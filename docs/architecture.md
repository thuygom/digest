# Architecture and provenance

Digest is an independent company-report implementation informed by analysis of [FinRpt](https://github.com/jinsong8/FinRpt), reference commit [`55e0e8516245001ba5c45e6067db4739d6b1f038`](https://github.com/jinsong8/FinRpt/tree/55e0e8516245001ba5c45e6067db4739d6b1f038). The reference informed the division of analysis roles and their dependency on report composition. This does not claim execution of an automated REA engine, reproduction of FinRpt's full system, or equivalence to its research results.

| Reference concept | Digest implementation |
| --- | --- |
| FinRpt orchestration and Advisor synthesis | `report.build_report`, domain analysis, final synthesis |
| NewsAnalyzer | Approved articles read from an optional collector cache in `research.py`; Digest itself does not search for news |
| FinancialsAnalyzer | Verified disclosure/financial sources and conditional financial analysis |
| RiskAssessor | Conditional risk analysis restricted to issuer disclosures/IR |

No FinRpt source files, trained weights or datasets are vendored. Its repository had no recognized license in GitHub metadata when checked; Digest's MIT license applies to Digest's own implementation, not to that external project. External names and attribution remain unchanged.

## Execution

```mermaid
flowchart LR
    A[Company and quarter] --> B{Completed cache?}
    B -->|Yes| H[Return stored result]
    B -->|No| C[Official pages, PDFs and disclosures]
    B -->|No| D[Public-data connectors and optional collector caches]
    C --> E[Business, news, financial and risk analysis]
    D --> E
    E --> F[Synthesis and quote / period / numeric checks]
    F --> G[Quality gate, versioned storage]
    G --> H
    G -->|Publication enabled and checks passed| I[Public HTML]
```

The specialist stages run only when relevant sources are available. Evidence is collected at generation time; a requested historical quarter is not a historical information cutoff. `analysis_cutoff` records when the review began, and quarter-change claims require sources explicitly matched to the quarter.

`documents.py` retains immutable PDF bytes by SHA-256 and extracts text/table coordinates with pdfplumber and physical pages with pypdf. Bounded subprocesses isolate expensive parsing. OCR is not included. `browser.py` renders JS pages through an optional crawl service (`DIGEST_CRAWLER_URL`, any server that answers `POST /api/crawl`, such as [Forage](https://github.com/thuygom/forage)) and otherwise through a local Chromium whose requests pass the same public-address validation, robots checking and IP-pinned HTTP fetcher used by static collection.

PostgreSQL owns the `digest` schema. `ir_cache` keeps quarterly results; `ir_report_versions` retains distinct prior versions; `ir_items` preserves first-seen URL payloads; `ir_documents` records document hashes. `company_evidence` holds reviewed public-data records. No external application database is required. When a news or page collector shares the database, Digest reads its `websearchagent` tables (`news_cache`, `company_news_history`, `company_logo`, `*_items`) if they exist and ignores them otherwise.

The HTTP server owns generation. CLI and batch clients call that server. Each report is built in a fresh child process so its memory is returned when it ends, and a file lock per company and quarter keeps two requests from generating the same report. Collector results are kept per company and quarter (`DIGEST_SNAPSHOT_DIR`) so a regeneration reuses what was already collected. Use one application instance: the locks and snapshots are local to its volume.

## Output checks

Quotations must occur in the supplied source, scalar numbers must appear in quotations, and financial/risk/quarter claims have source-type and period restrictions. A report with core business coverage, at least four sections, ten supported claims, 1,200 body characters and three cited source URLs is published as a full report; a thinner one is published as a brief with its gaps listed. Unreferenced claims, citations of unknown sources and a disputed company identity block publication. These are executable publication criteria, not proof of semantic correctness or investment suitability.

The standalone edition replaces private company lookup with request input, shared storage with its own PostgreSQL schema, a required hosted crawler with an optional crawl service or local Chromium, and the private PDF stack with public libraries.

## Public-data connectors

`connector/` collects from public registries and statistics (OpenDART, FSC, NPS, NTS, G2B, KIPRIS, KOSIS, ECOS, SEC, GLEIF and others). Each connector is switched in `connector/config.json` and reads its key from an environment variable or `*_FILE`; a connector without its key is skipped. See [connector/README.md](../connector/README.md). It calls the OpenAI Responses API directly by default. Private deployment identifiers, credentials, data, branding and history are not part of the distribution.
