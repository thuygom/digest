# Third-party notices

Digest's own source is MIT licensed. Its dependencies and external services retain their original terms and licenses. No external project's name, copyright or license is replaced by the Digest branding.

The architecture reference is [FinRpt](https://github.com/jinsong8/FinRpt), commit `55e0e8516245001ba5c45e6067db4739d6b1f038`; see [provenance](docs/architecture.md). No FinRpt source, model weights or datasets are distributed here, and this project's MIT license does not grant rights to that repository.

Direct dependencies include Beautiful Soup (MIT), HTTPX (BSD-3-Clause), Pydantic (MIT), Psycopg (LGPL-3.0), pypdf (BSD-3-Clause), pdfplumber (MIT), toon-format, and optional Playwright (Apache-2.0). Their installed distributions include license files and further dependency notices. `requirements.lock` records the versions used for verification. The Docker image also contains Python, Debian packages, Chromium and their respective notices; PostgreSQL is distributed as its separate upstream image. These components are not relicensed as MIT by Digest.

OpenAI and OpenDART are external services used only with the operator's credentials and subject to their service terms. Company pages, logos, articles and documents remain the property of their respective rights holders. The repository contains synthetic test fixtures rather than a redistributed company dataset.

`digest/assets/pretendard.woff2` is the Pretendard typeface by Kil Hyung-jin, distributed under the SIL Open Font License 1.1 (`digest/assets/OFL.txt`). It is served to the insight page and is not relicensed as MIT.

The public-data connectors in `connector/` call services such as OpenDART, data.go.kr, KOSIS, ECOS, KIPRIS, SEC EDGAR and GLEIF with the operator's own credentials; each service's terms apply to the data it returns.
