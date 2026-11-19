# Digest 수집 커넥터


## 실행과 활성화

```bash
# 전체 / 활성 / 비활성 / 기본 1군 소스 목록. 조회 호출은 하지 않는다.
python -m connector list
python -m connector list --state enabled
python -m connector list --state disabled --tier 1

# 설정 파일의 enabled 값을 변경한다. 이 명령 자체는 수집하지 않는다.
python -m connector enable fsc_outline nps
python -m connector disable nps

# 사용자 설정 파일을 별도로 운용할 수 있다.
cp connector/config.json /path/to/connectors.json
python -m connector --config /path/to/connectors.json enable ecos

# 등록 회사정보 JSON으로 수집한다. --only도 disabled 소스를 강제로 켜지 않는다.
python -m connector --config /path/to/connectors.json collect \
  --company /path/to/company.json --year 2026 --quarter 3 \
  --only ecos --output outputs/connectors/company.json
```

설치 후에는 같은 명령을 `digest-connectors`로 실행할 수 있다. 운영 설정 경로는 `DIGEST_CONNECTOR_CONFIG`로 지정한다. `DIGEST_CONNECTOR_ENABLE=fsc_outline,nps`, `DIGEST_CONNECTOR_DISABLE=website`로 프로세스 단위 재정의도 가능하며 disable이 우선한다. 이름 오타는 설정 오류로 처리한다.

키는 표에 적힌 환경변수 또는 같은 이름의 `_FILE`로 제공한다. 키 값은 설정 JSON에 쓰지 않는다. 예를 들어 `DATA_GO_KR_API_KEY_FILE=/run/secrets/data_go_kr`를 사용한다. 목록에는 키 존재 여부만 표시한다.

기본 활성 소스는 `website`, `dart`, `dart_staff`다. DART 키가 없으면 `credentials_missing`이다. 다른 소스는 API 키·대상 식별자·조회 조건·계약/파일을 확인하고 활성화한다. ECOS는 무키 sample 조회가 가능하지만 업종에 맞는 통계표를 고른 뒤 사용하도록 기본 비활성으로 둔다. 유료 소스도 기본 비활성이다.

## 기본군과 실제 결과군

소스 설정의 `tier`는 올릴 수 있는 품질군의 하한이다. 실제 수집 결과는 별도로 판정하므로 기본 1군 소스에서도 오래되거나 기업 식별이 안 된 결과는 3군이 된다.

| 결과군 | 기준 | 용도 |
|---|---|---|
| 1군 | 확인된 기업/사업장 또는 명시적 산업통계, 구조화 자료·원문, 기준일 확인, 분석 기준일 이전 최근 18개월, 1차 출처 | 우선 분석 근거 |
| 2군 | 기업/통계 범위와 날짜가 확인된 현재 연도 포함 최근 3개 연도 자료. 2차 출처·유료 추정치의 기본 상한은 2군 | 보조·비교 근거 |
| 3군 | 식별 미확인, 검색 발췌, 원문 부족, 날짜 미상, 3개 연도 이전, 분석 기준일 이후 | 검토·후속 수집 후보 |

커넥터 단독 실행 기준일은 기본 실행일(UTC)이며 `--cutoff YYYY-MM-DD`로 재현할 수 있다. `--year/--quarter`는 요청 보고기간이다. 보고서의 3개 연도 경계는 한국 시각 기준이며 2026년에는 2024-01-01부터 작성일까지다. 수집 시각은 자료 기준일을 대신하지 않는다. 연도만 알려진 자료는 보수적으로 해당 연도 1월 1일로 판정한다. 금융위 재무는 자료 갱신일 대신 사업연도로 판정하며, 결산월이나 결산 말일을 임의로 만들지 않는다.

`identity=industry`는 산업·지역 통계임이 확인됐다는 의미다. 개별 회사 수치가 아니다. `identity=verified`인 국민연금도 법인 전체가 아닌 정확히 식별한 사업장 범위다. 이를 합쳐 100명 생성 대상 판정을 자동 수행하지 않는다.

결과에는 `as_of`, `collected_at`, `page_url`, `content_quality`, `identity`, `tier`, `tier_reason`, 구조화 `data`를 보존한다. 레코드는 군 순서→같은 군의 최신 날짜 순서로 정렬된다. 전체 응답은 `results`와 `tiers.1/2/3`을 제공한다.

## 제공자별 구현

26개 소스에 직접 API/MCP 또는 기존 수집 모듈 호출을 연결했다. 국민연금 원본 CSV 1개와 허용된 export용 12개 소스에는 로컬 파일 가져오기 경로를 제공한다. 2개는 접근 계약/명세 미확보 상태로 등록했다. CSV 가져오기를 해당 공급자의 HTTP API 구현으로 표시하지 않는다.

| 소스 | 모듈 | 키·조회 조건 |
|---|---|---|
| website / dart | legacy.py | 기존 홈페이지/PDF 수집 및 DART 수집 재사용. DART는 `API_K_DART` |
| dart_company / dart_financial | 각 제공자 모듈 | `API_K_DART`, 전체 사업자번호 대조. 기업개황은 날짜 미상 3군, 재무는 CFS/OFS·보고기간·원 계정 보존 |
| dart_staff | dart_staff.py | `API_K_DART`, 검증된 `dartCorpCode`(8자리) 또는 선행 DART 결과, 일치하는 사업자번호 |
| fsc_outline | fsc.py | `DATA_GO_KR_API_KEY`, 회사명·법인번호. 이름만 일치하면 후보(3군) |
| fsc_finance / fsc_balance / fsc_income | fsc.py | 같은 키, 법인번호·사업연도. 번호가 없으면 기업개요에서 사업자번호 일치를 먼저 확인 |
| nps | nps.py | 같은 키, 사업자번호 앞 6자리+회사명+정확한 사업장 주소 또는 `npsWorkplaceSeq` |
| nts | nts.py | 같은 키, 사업자번호 10자리 |
| g2b_contracts | g2b.py | 같은 키, `g2bContractNumbers` 목록 또는 설정의 `institution/start/end`. 첫 50행의 제한된 조회임을 결과에 표시 |
| kipris | kipris.py | `KIPRIS_PLUS_API_KEY`, 회사명/검색어. 출원인명만으로 법인 동일성을 확정하지 않음 |
| kosis | kosis.py | `KSKILL_KOSIS_API_KEY`, `orgId/tblId/itmId/prdSe/startPrdDe/endPrdDe/objL1` 및 추가 차원 |
| ecos | ecos.py | 키 없이 핵심지표 10행, `KSKILL_BOK_ECOS_API_KEY`로 정식 조회 가능. 표 선택은 `stat_code/cycle/start/end/items` |
| sgis | sgis.py | `SGIS_CONSUMER_KEY`와 `SGIS_CONSUMER_SECRET`, `year/adm_cd` |
| sec | sec.py | 명시적 `cik`, 설정의 조직/연락처를 포함한 `user_agent`. 보고기간 이후·cutoff 이후 공시 제외 |
| gleif | gleif.py | 명시적 LEI, 응답 LEI 일치 확인 |
| bigvalue | bigvalue.py | 무키 카탈로그 조회. 실제 상품은 `BIGVALUE_API_KEY` 환경변수와 `product/query`. 부동산 자료를 기업 소유 사실로 확정하지 않음 |
| similarweb | similarweb.py | `SIMILARWEB_API_KEY`, 등록 홈페이지, `start/end/country`. 방문 수는 매출이 아님 |
| firecrawl | firecrawl.py | 크롤 서비스(DIGEST_CRAWLER_URL)로 위임. 키·월 예산은 크롤 서비스가 관리하며 수집 결과를 재사용 |
| exa / tavily / parallel | 각 제공자 모듈 | 각각 `EXA_API_KEY` / `TAVILY_API_KEY` / `PARALLEL_API_KEY`. 발췌는 3군, 공식 도메인의 식별된 원문만 상향 가능 |
| apify | apify.py | `APIFY_API_TOKEN`, 기존 `dataset_id` 결과를 읽음. Actor를 새로 실행하지 않음 |
| hrdk | hrdk.py | 무키 공식 MCP. `tool/arguments/as_of` 설정. 도구 미설정 시 목록 조회만 하며 3군으로 기록 |

BigValue 상품 조회 키는 선택 입력이므로 `BIGVALUE_API_KEY`/`BIGVALUE_API_KEY_FILE`에서 별도로 읽는다. catalog 조회 성공을 상품 데이터 확보로 표시하지 않는다. HRDK는 현재 게시된 `search_`, `get_`, `find_` 도구만 호출한다.

13개 파일 소스(국민연금 원본 CSV는 `nps_csv.py`, 나머지는 `file_import.py`): `nps_csv`, `g2b_members`, `g2b_deliveries`, `g2b_sanctions`, `ftc`, `factory`, `ktnet`, `nice_info`, `nice_dnb`, `kodata`, `bigvalue_b2b`, `mobileindex_usage`, `mobileindex_consumption`.

미확보 소스: `ntis`, `deepsearch`. 활성화해도 가짜 성공이나 빈 결과 대신 `contract_required`를 반환한다.

### 파일 가져오기

공급자의 사용 허용된 export를 로컬에 두고 `options.path`와 `options.fields`를 설정한다. URL에는 공식 원문 또는 계약 공급자 출처 페이지를 지정한다. 입력은 최대 10MiB·10,000행이고, 회사 사업자번호 정확 일치로 필터링한다. 한 번의 커넥터 결과는 최대 50개다.

```json
{
  "path": "/path/to/licensed-company-export.csv",
  "encoding": "utf-8-sig",
  "source_url": "https://provider.example/company-data",
  "fields": {
    "bizNo": "사업자번호",
    "title": "문서제목",
    "text": "분석에 사용할 원문",
    "as_of": "자료기준일",
    "url": "원문URL"
  }
}
```

JSON은 `{"records": [...]}` 또는 레코드 배열을 받는다. 입력 필드명이 `bizNo/title/text/as_of/url`이면 매핑은 생략 가능하다. `options.data_fields`에 `{원천열: 표시명}`을 지정하면 해당 열만 원문 텍스트로 구성한다. 회사명 일치만으로 다른 사업자의 행을 받아들이지 않는다. 구조화 CSV는 기간·단위·기업/사업장 범위를 포함한 `text` 열 또는 `data_fields`를 지정한다. 국민연금 원본 CSV는 `DATA_CRT_YM/WKPL_NM/BZOWR_RGST_NO/WKPL_ROAD_NM_DTL_ADDR/JNNGP_CNT` 등 공개 열을 직접 읽으며 이름·번호 앞 6자리·정확한 사업장 주소로 대조한다. 한글 열명은 `fields`에 해당 영문 필드와 매핑한다. API 상품 명세를 확보하면 이 가져오기 모듈과 별개로 실제 API 어댑터를 추가할 수 있다.

## 보고서 연결과 실패 처리

`digest.sources.collect`가 같은 설정으로 홈페이지·DART 실행 여부를 확인한다. 이 결과는 커넥터가 다시 수집하지 않고 군 정보만 붙인다. 새 소스에서 받은 식별된 1·2군 자료는 보고서 근거 목록에 추가한다. 새 3군 결과는 개인 evidence 파일의 `connectors`에 보존하며 자동 모델 입력에는 넣지 않는다. 기존 홈페이지·DART의 발행 규칙은 기존 검증을 따르며 군 정보를 함께 남긴다.

보고서 응답의 `connector_summary`에는 소스별 상태·군별 건수·호출 정보가 들어간다. `disabled`, `credentials_missing`, `not_applicable`, `identity_unconfirmed`, `auth_required`, `payment_required`, `rate_limited`, `upstream_error`, `timeout`, `failed`, `no_data`, `ok`, `contract_required`를 구분한다. 장애가 난 소스 하나가 다른 소스의 자료를 버리게 하지 않는다. 신규 HTTP/MCP 조회는 동시 3개, 기본 커넥터 전체 제한 30초, HTTP 요청 15초·응답 4MiB로 제한한다. 기존 홈페이지/DART 수집의 한도는 기존 코드에 따른다.

추가 수집은 신규 보고서 생성 단계에서만 실행된다. 완료 리포트 캐시 재사용과 뉴스용 읽기 전용 조회에는 추가 수집을 붙이지 않았다. 외부 데이터 비용은 `connector_summary[].cost`로 별도 표시하며, 알 수 없는 가격을 0원으로 계산하지 않는다. 기존 홈페이지/DART 내부 호출은 이 실행기의 HTTP 횟수로 계측하지 못하므로 `requests=null`로 기록한다.

## 검증

```bash
.venv/bin/python -m unittest discover -s tests -p test_connectors.py -v
.venv/bin/python -m unittest discover -s tests -q
```



## 검수 후 DB 적재


```bash
python -m connector.reviewed_import --directory /path/to/audited-export --cutoff 2026-10-29
# 관리자가 scripts/sql/company_evidence.sql을 먼저 적용한 뒤, 승인 자료만 적재
COMPANY_EVIDENCE_DATABASE_URL_FILE=/run/secrets/database_url \
python -m connector.reviewed_import --directory /path/to/audited-export --cutoff 2026-10-29 --apply
```

`digest.company_evidence`는 공급자·기업 식별자·기준기간·내용 해시로 이력을 보존한다. 동일 자료 재실행은 중복 삽입하지 않는다. 3군·미승인 출처·날짜 미상·비공개 필드는 적재하지 않는다. 경제지표는 `industry:` 범위이며 회사별 자료 조회에 섞지 않는다. Digest는 전체 사업자번호가 일치하는 검수 자료만 보고서 근거로 읽는다.
