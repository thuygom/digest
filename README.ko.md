# Digest

[English](README.md) · [API 사용법](docs/api.md) · [구조와 출처](docs/architecture.md)

근거를 소화해(digest) 보고서로 만듭니다. 공식 홈페이지·공시·PDF를 수집하고, 사업·뉴스·재무·위험 분석을 거쳐 출처가 붙은 한국어 기업 보고서를 작성합니다. 원문 인용과 수치를 검증하고, 내용이 부족한 결과는 발행하지 않습니다.

웹에서 근거를 찾아 모으는 [Forage](https://github.com/thuygom/forage)와 짝을 이룹니다. Forage 없이도 단독으로 동작하며, 연결하면 JS 페이지 렌더링과 기사·로고 캐시를 Forage에 맡깁니다.

[FinRpt](https://github.com/jinsong8/FinRpt)의 수집 → 분야별 분석 → 종합 작성 구조를 소스 분석으로 참고한 독립 구현입니다. FinRpt 소스·학습 모델·데이터셋을 포함하지 않습니다.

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

이미지 위주 PDF는 OCR 필요 상태로 남깁니다. 기본 이미지에 OCR 엔진은 없습니다. JS 수집은 로그인·CAPTCHA·차단을 우회하지 않습니다.

**HTML 공개는 기본적으로 꺼져 있습니다.** `.env`의 `DIGEST_PUBLIC_BASE_URL`을 설정하면 품질 검사를 통과한 HTML과 로고에 인증 없이 접근할 수 있습니다. 원본 JSON과 근거 파일은 공개 파일 경로에서 제공하지 않습니다.

## 검증·운영

```sh
docker compose exec -T app python -m unittest discover -s tests -v
```

PostgreSQL·PDF·Chromium을 포함하는 검증과 별도 설치 방법은 [운영 문서](docs/operations.md)를 참고하세요. 테스트는 가상 자료와 가짜 API 응답을 사용하며 유료 모델을 호출하지 않습니다. 실제 기업 분석 품질을 평가한 벤치마크 결과를 뜻하지 않습니다.

현재 검증 대상은 Linux x86-64입니다. Windows·macOS·ARM 실기기는 미검증이며 Windows에서는 Docker 사용을 권장합니다.

앱 코드는 [MIT](LICENSE), 외부 라이브러리는 각 원본 라이선스를 따릅니다. 기존 서비스의 데이터·키·로고·서버 설정·Git 이력은 포함하지 않았습니다.
