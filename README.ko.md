# Digest

[English](README.md) · [API 사용법](docs/api.md) · [구조와 출처](docs/architecture.md)

근거를 소화해(digest) 보고서로 만듭니다. 공식 홈페이지·공시·PDF를 수집하고, 사업·뉴스·재무·위험 분석을 거쳐 출처가 붙은 한국어 기업 보고서를 작성합니다. 원문 인용과 수치를 검증하고, 내용이 부족한 결과는 발행하지 않습니다.

웹에서 근거를 찾아 모으는 [Forage](https://github.com/thuygom/forage)와 짝을 이룹니다. Forage 없이도 단독으로 동작하며, 연결하면 JS 페이지 렌더링과 기사·로고 캐시를 Forage에 맡깁니다.

[FinRpt](https://github.com/jinsong8/FinRpt)의 수집 → 분야별 분석 → 종합 작성 구조를 소스 분석으로 참고한 독립 구현입니다. FinRpt 소스·학습 모델·데이터셋을 포함하지 않습니다.

> [!IMPORTANT]
> **Digest는 데이터 거버넌스를 지키면서 쓰는 도구입니다.**
>
> [last30days](https://github.com/mvanhorn/last30days-skill)는 한 주제의 최근 30일을 여러 커뮤니티에서 모아 정리해 주는 훌륭한 리서치 스킬입니다. [Forage](https://github.com/thuygom/forage)와 Digest는 그 방식을 기업 조사(B2B)로 옮긴 것입니다.
>
> 다만 이런 수집 도구를 회사 망에서 통제 없이 돌리면 **회사 IP가 차단되고, 수집에 쓴 계정이 정지될 수 있습니다.** 피해는 실행한 한 사람에서 끝나지 않습니다. 같은 IP를 쓰는 동료 모두의 접속이 막히고, 정지된 계정은 되찾기 어렵습니다.
>
> 그래서 Digest는 공개 주소에만 접속하고, 요청 사이에 간격을 두고, 거절한 호스트는 쉬게 하고, 모든 주장에 출처를 남기고, 검사를 통과하지 못한 보고서는 발행하지 않습니다. 이 통제에도 한계가 있습니다. 한계는 [데이터 거버넌스와 위험](#데이터-거버넌스와-위험)에 그대로 적었습니다.

## 시작하기

Git, Python 3.11 이상, Docker Compose가 필요합니다.

```sh
git clone https://github.com/thuygom/digest.git
cd digest
python3 scripts/setup.py
```

`.secrets/openai_key` 파일에 본인의 OpenAI API 키를 넣습니다. OpenDART를 사용한다면 `.secrets/dart_key`에도 키를 넣으세요. DB 비밀번호와 서비스 토큰은 설치마다 생성하며, 기존 파일은 덮어쓰지 않습니다. 설정 스크립트는 키 값을 출력하지 않습니다.

```sh
docker compose up -d --build --wait
curl http://localhost:9104/health
```

자체 PostgreSQL과 앱이 함께 실행됩니다. 사내 회사 조회 API, 공유 DB, Java, 비공개 PDF 패키지, LLM 게이트웨이는 필요하지 않으며, 크롤 서비스는 선택 사항입니다. 처음에는 Chromium과 PDF 패키지를 설치하므로 수 분이 걸립니다.

## 보고서 생성

`examples/company.json`의 회사명·공식 홈페이지·UUID·분기를 수정합니다. 예시는 가상의 회사이므로 그대로 생성해 실제 분석 결과를 기대하면 안 됩니다. 같은 회사는 같은 `companyId`를 유지하세요. `accountId`는 캐시 분리용이며 별도 로그인 권한이 아닙니다.

```sh
docker compose cp examples/company.json app:/tmp/company.json
docker compose exec app digest --request /tmp/company.json --output /data/reports/company
docker compose cp app:/data/reports/. ./outputs/
```

JSON과 HTML을 함께 저장합니다. 실제 생성은 OpenAI 유료 호출을 사용합니다. 키 없이 서버와 테스트를 실행할 수 있지만 AI 분석은 제공되지 않습니다. 모델은 `.env`에서 바꿀 수 있고, 해당 모델을 사용할 수 있는 계정이 필요합니다.

완료된 같은 회사·분기 보고서는 신선도 기간(기본 1개월) 동안 재사용합니다. 회사 이름이나 홈페이지를 바꾸더라도 같은 캐시 키의 완료 결과가 자동 재생성되지는 않습니다. 다른 회사를 같은 UUID로 등록하지 마세요.

## 포함된 구성

- 공식 페이지·sitemap·회사 로고 수집, 선택적 OpenDART 수집(정기보고서 3개년)
- JS 페이지 렌더링: `DIGEST_CRAWLER_URL`을 설정하면 크롤 서비스(예: [Forage](https://github.com/thuygom/forage)), 없으면 로컬 Chromium
- 공공 데이터 커넥터(`connector/`): OpenDART·금융위·국민연금·국세청·KOSIS·ECOS 등, 키가 있는 것만 실행
- 인사이트 페이지: 근거로 그린 도식, 최근 변화 해석, 비슷한 기업
- PDF 원본·문서 종류·SHA-256·페이지·표 좌표 보존
- 근거가 있는 분야별 분석과 최종 종합, 원문 인용·수치·분기 검증
- 기업·연도·분기 캐시(신선도 1개월), 이전 버전과 근거 파일 보존, 재생성 시 수집 결과 재사용
- 인증된 생성·캐시 API, 명시적으로 켤 수 있는 HTML 발행
- 재시작 가능한 순차 배치

이미지 위주 PDF는 OCR 필요 상태로 남깁니다. 기본 이미지에 OCR 엔진은 없습니다. JS 수집은 로그인과 CAPTCHA를 우회하지 않습니다. robots.txt 확인과 크롤 서비스 연결의 한계는 [데이터 거버넌스와 위험](#데이터-거버넌스와-위험)을 보시기 바랍니다.

**HTML 공개는 기본적으로 꺼져 있습니다.** `.env`의 `DIGEST_PUBLIC_BASE_URL`을 설정하면 품질 검사를 통과한 HTML과 로고에 인증 없이 접근할 수 있습니다. 원본 JSON과 근거 파일은 공개 파일 경로에서 제공하지 않습니다.

## 데이터 거버넌스와 위험

기본 설정에서 코드가 지키는 것들입니다.

| 지키는 것 | 기본 동작 | 코드 |
| --- | --- | --- |
| 접속 대상 | 공개 주소에만 접속합니다. 사설·예약 IP와 인증 정보가 든 URL은 거부하고, 리다이렉트를 다시 검사하며, 검증한 주소로 요청을 고정합니다. | `digest/sources.py` |
| 요청 속도 | 같은 출처에는 2초 이상 간격을 둡니다. robots.txt를 읽은 경우에는 Crawl-delay를 따릅니다. | `digest/sources.py` |
| 거절한 사이트 | 403·429·503을 받으면 그 수집이 끝날 때까지 해당 출처에 다시 요청하지 않습니다. | `digest/sources.py` |
| 출처 | 모든 주장에 저장된 원문과 대조한 인용을 붙입니다. 수치·기간·출처 식별을 검증하고, 문서는 SHA-256과 함께 보존합니다. | `digest/quality.py`, `digest/documents.py` |
| 발행 | 기본으로 꺼져 있습니다. 검사를 통과하지 못한 보고서는 발행하지 않습니다. | `digest/report.py` |
| 모델 호출 | OpenAI에 저장하지 않도록 요청하고, 계정 식별자는 보내지 않습니다. | `digest/report.py` |
| 반복 수집 | 완료된 회사·분기는 한 달 동안 재사용하므로 같은 사이트를 다시 수집하지 않습니다. | `digest/storage.py` |
| 비밀값 | 설치마다 `.secrets/`에 생성하고 출력하지 않습니다. 추적되는 파일에는 없습니다. 앱은 localhost에만 열리고 DB는 호스트 포트가 없습니다. | `scripts/setup.py`, `compose.yaml` |

사용자가 책임져야 하는 것들입니다.

| 항목 | 상태 | 위험 |
| --- | --- | --- |
| robots.txt | 수집기에 확인 기능(`robots=True`)이 있지만, 홈페이지·sitemap·로고·문서 수집 경로는 이 확인을 끄고 호출합니다. | 사이트 운영자가 거부한 경로를 요청할 수 있습니다. 대상 사이트의 약관이 수집을 허용하는지 확인하시기 바랍니다. 모르는 사이트를 대상으로 할 때는 `OfficialWeb.fetch`에서 확인을 켜고 쓰시기 바랍니다. |
| 크롤 서비스 (`DIGEST_CRAWLER_URL`) | 기본으로 꺼져 있습니다. | 페이지를 `respect_robots: false`로 서비스에 보냅니다. 막히거나 빈 페이지는 다음 엔진으로 넘어갑니다. 순서는 `ego_lite`, Firecrawl 커넥터가 켜져 있으면 Firecrawl, 아니면 서비스의 로컬 순서와 `playwright_stealth`입니다. Forage와 연결하면 [Forage의 위험](https://github.com/thuygom/forage#위험과-책임-있는-사용)을 그대로 물려받으며, 사이트가 브라우저를 탐지하면 **IP 차단**으로 이어집니다. |
| OpenAI | 분석과 작성에 필요합니다. | 회사 정보와 수집한 공개 본문이 OpenAI로 전송되고 비용이 발생합니다. 외부 모델 사용에 대한 사내 기준을 확인하시기 바랍니다. |
| 공공 데이터 커넥터 | `website`, `dart`, `dart_staff`, `fsc_outline`, `fsc_finance`, `nps`, `nps_branches`, `nts`가 켜져 있고 키가 있을 때만 실행됩니다. 유료·제3자 커넥터는 꺼져 있습니다. | 출처마다 약관, 호출 한도, 키가 다릅니다. 한도를 넘기거나 약관을 어긴 키는 **정지**될 수 있습니다. |
| 발행된 HTML | `DIGEST_PUBLIC_BASE_URL`을 설정하면 인증 없이 열립니다. | 실제 회사에 대한 주장과 인용이 공개됩니다. 검사는 인용이 원문에 있는지를 확인할 뿐 주장이 사실인지 보증하지 않습니다. 발행 전에 사람이 검토하시기 바랍니다. |
| API JSON | 인증이 필요합니다. | 내부 경로와 계정 식별자가 들어 있습니다. 그대로 공개하지 마시기 바랍니다. |

## Claude 스킬

[last30days](https://github.com/mvanhorn/last30days-skill)처럼 에이전트가 바로 쓸 수 있도록 스킬을 함께 넣었습니다. 스킬은 위의 기본값을 벗어나지 않도록 에이전트에게 지시합니다([skills/digest/SKILL.md](skills/digest/SKILL.md)).

```text
/plugin marketplace add thuygom/digest
/plugin install digest@digest
```

설치한 뒤 `/digest 예시 회사 2025년 3분기`처럼 부르면, 에이전트가 요청 파일을 만들고 보고서를 생성한 뒤 주장과 인용을 함께 읽어 줍니다. 플러그인을 쓰지 않는다면 `skills/digest/`를 `~/.claude/skills/`에 복사하고 `DIGEST_HOME`에 이 저장소의 경로를 지정하면 됩니다. 공식 페이지 밖의 근거 수집은 [Forage의 스킬](https://github.com/thuygom/forage/tree/main/skills/forage)이 맡습니다.

## 검증·운영

```sh
docker compose exec -T app python -m unittest discover -s tests -v
```

PostgreSQL·PDF·Chromium을 포함하는 검증과 별도 설치 방법은 [운영 문서](docs/operations.md)를 참고하세요. 테스트는 가상 자료와 가짜 API 응답을 사용하며 유료 모델을 호출하지 않습니다. 실제 기업 분석 품질을 평가한 벤치마크 결과를 뜻하지 않습니다.

현재 검증 대상은 Linux x86-64입니다. Windows·macOS·ARM 실기기는 미검증이며 Windows에서는 Docker 사용을 권장합니다.

## 감사와 출처

Digest는 아래 프로젝트들 위에 서 있습니다. 만든 분들께 감사드립니다.

| 프로젝트 | Digest에서의 쓰임 |
| --- | --- |
| [FinRpt](https://github.com/jinsong8/FinRpt) | 수집, 분야별 분석, 종합 작성으로 이어지는 구조를 이 프로젝트를 읽고 배웠습니다. 소스·가중치·데이터셋은 포함하지 않았습니다. [출처 문서](docs/architecture.md)에 경계를 적었습니다. |
| [last30days](https://github.com/mvanhorn/last30days-skill) (Matt Van Horn, MIT) | 리서치를 에이전트 스킬로 묶는 방식을 여기서 배웠습니다. 코드는 가져오지 않았습니다. |
| [Forage](https://github.com/thuygom/forage) | JS 페이지와 기사·로고 캐시를 맡는 짝 프로젝트입니다. |
| [pypdf](https://github.com/py-pdf/pypdf), [pdfplumber](https://github.com/jsvine/pdfplumber) | PDF 페이지, 본문, 표 좌표를 읽습니다. |
| [Playwright](https://github.com/microsoft/playwright) | JS 페이지를 로컬에서 렌더링합니다. |
| [Pretendard](https://github.com/orioncactus/pretendard) (SIL OFL 1.1) | 보고서 글꼴입니다. `digest/assets/pretendard.woff2`로 포함했고 [라이선스](digest/assets/OFL.txt)를 함께 두었습니다. |
| [TOON](https://github.com/toon-format/toon) | 저장하는 자료의 형식입니다. |
| OpenDART와 [connector/README.md](connector/README.md)의 공공 데이터 포털 | 보고서가 인용하는 공시와 통계의 출처입니다. |

앱 코드는 [MIT](LICENSE), 외부 라이브러리는 각 원본 라이선스를 따릅니다. 기존 서비스의 데이터·키·로고·서버 설정·Git 이력은 포함하지 않았습니다.
