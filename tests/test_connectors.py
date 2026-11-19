import asyncio
from copy import deepcopy
from datetime import date
import importlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

import httpx
from connector import core

COMPANY = {"name": "테스트기업", "bizNo": "1234567890", "homepage": "https://company.example/",
           "corporateNumber": "1234567890123", "address": "서울시 테스트로 10"}


def config_for(name, *, options=None):
    config = core.load_config()
    for value in config["connectors"].values():
        value["enabled"] = False
    config["connectors"][name]["enabled"] = True
    if options is not None:
        config["connectors"][name]["options"] = options
    return config


def envelope(rows):
    return {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": rows}}}}


class GradingTest(unittest.TestCase):
    def test_dates_identity_and_content_are_independent(self):
        row = core.record("회사", "https://company.example/", "원문", as_of="2025-12-31", identity="verified")
        cases = [({}, "primary", 1), ({"as_of": "2024-01-01"}, "primary", 2),
                 ({"as_of": "2019-01-01"}, "primary", 3), ({"as_of": None}, "primary", 3),
                 ({"as_of": "2027-01-01"}, "primary", 3), ({"identity": "candidate"}, "primary", 3),
                 ({"content_quality": "snippet"}, "primary", 3), ({}, "secondary", 2)]
        for changes, authority, expected in cases:
            with self.subTest(changes=changes, authority=authority):
                self.assertEqual(core.grade({**row, **changes}, date(2026, 10, 28), authority)[0], expected)
        self.assertIsNone(core.parse_date("2025-99-99"))
        self.assertEqual(core.parse_date("202609"), date(2026, 9, 1))
        self.assertEqual(core.parse_date("2026Q2"), date(2026, 6, 30))
        self.assertEqual(core.grade({**row, "as_of": "2025-04-27"}, date(2026, 10, 28), "primary")[0], 2)

    def test_every_active_handler_imports_and_keys_are_never_listed(self):
        for spec in core.load_config()["connectors"].values():
            if spec.get("module"):
                self.assertTrue(callable(importlib.import_module("connector." + spec["module"]).fetch))
        with patch.dict(os.environ, {"DATA_GO_KR_API_KEY": "do-not-print-this"}):
            self.assertNotIn("do-not-print-this", json.dumps(core.inventory()))

    def test_disable_override_wins_and_unknown_names_fail(self):
        with patch.dict(os.environ, {"DIGEST_CONNECTOR_ENABLE": "ecos", "DIGEST_CONNECTOR_DISABLE": "ecos"}):
            self.assertFalse(core.load_config()["connectors"]["ecos"]["enabled"])
        with patch.dict(os.environ, {"DIGEST_CONNECTOR_DISABLE": "typo"}):
            with self.assertRaises(ValueError):
                core.load_config()

    def test_private_and_signed_urls_are_not_published(self):
        for url in ["https://u:p@example.com/", "https://example.com/?serviceKey=secret", "https://example.com/?sig=private"]:
            self.assertEqual(core.public_url(url), "")

    def test_monthly_connector_records_sharing_a_url_are_not_dropped(self):
        from digest.report import select_sources
        rows = [{**core.record("가입 현황", "https://www.data.go.kr/data/3046071/openapi.do", f"기준월 20260{month} 가입자 수 100명"),
                 "provider": "nps", "source_id": "nps-" + str(month), "tier": 1} for month in (8, 9)]
        self.assertEqual(len(select_sources(rows, "business")), 2)


class CollectionTest(unittest.IsolatedAsyncioTestCase):
    async def run_provider(self, name, responder, options=None, company=None):
        client = httpx.AsyncClient(transport=httpx.MockTransport(responder))
        config = config_for(name, options=options)
        credential = config["connectors"][name].get("credential")
        env = {credential: "fixture-key"} if credential else {}
        try:
            with patch.dict(os.environ, env):
                return await core.collect(company or COMPANY, 2026, 3, only=[name], config=config, client=client, cutoff="2026-10-28")
        finally:
            await client.aclose()

    async def test_disabled_and_missing_key_make_zero_calls(self):
        def no_network(request):
            self.fail("Unexpected network request")
        async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as client:
            config = config_for("fsc_outline")
            with patch("connector.core.secret_for_env", return_value=None):
                data = await core.collect(COMPANY, 2026, 3, config=config, client=client)
            statuses = {r["provider"]: r["status"] for r in data["results"]}
            self.assertEqual(statuses["fsc_outline"], "credentials_missing")
            self.assertEqual(statuses["nps"], "disabled")

    async def test_fsc_filters_company_and_retains_only_latest_matching_snapshot(self):
        rows = [{"corpNm": COMPANY["name"], "crno": COMPANY["corporateNumber"], "bzno": COMPANY["bizNo"],
                 "lastOpegDt": "20250101", "enpEmpeCnt": "99"},
                {"corpNm": COMPANY["name"], "crno": COMPANY["corporateNumber"], "bzno": COMPANY["bizNo"],
                 "lastOpegDt": "20260901", "enpEmpeCnt": "101"},
                {"corpNm": "다른기업", "crno": "9999999999999", "bzno": "9999999999", "basDt": "20261001"}]
        result = await self.run_provider("fsc_outline", lambda r: httpx.Response(200, json=envelope(rows)))
        self.assertEqual(len(result["tiers"]["1"]), 1)
        self.assertIn("101", result["tiers"]["1"][0]["text"])
        self.assertNotIn("fixture-key", json.dumps(result))

    async def test_same_name_without_identifier_is_third_tier(self):
        result = await self.run_provider("fsc_outline", lambda r: httpx.Response(200, json=envelope([
            {"corpNm": COMPANY["name"], "lastOpegDt": "20260901", "enpEmpeCnt": "100"}])))
        self.assertEqual(result["tiers"]["3"][0]["identity"], "candidate")

    async def test_financial_data_uses_fiscal_year_not_refresh_date(self):
        rows = [{"crno": COMPANY["corporateNumber"], "corpNm": COMPANY["name"], "bizYear": "2020",
                 "basDt": "20261001", "enpSaleAmt": "12345"}]
        result = await self.run_provider("fsc_finance", lambda r: httpx.Response(200, json=envelope(rows)))
        self.assertEqual(result["tiers"]["3"][0]["as_of"], "2020")
        self.assertIn("12345", result["tiers"]["3"][0]["text"])

    async def test_upstream_http_200_error_is_not_empty_success(self):
        result = await self.run_provider("fsc_outline", lambda r: httpx.Response(200, json={"response": {"header": {"resultCode": "30"}}}))
        self.assertEqual(result["results"][0]["status"], "upstream_error")

    async def test_429_is_rate_limit_and_error_cannot_leak_credentials(self):
        result = await self.run_provider("fsc_outline", lambda r: httpx.Response(429, text="fixture-key"))
        self.assertEqual(result["results"][0]["status"], "rate_limited")
        self.assertNotIn("fixture-key", json.dumps(result))

    async def test_malformed_provider_does_not_abort_other_collectors(self):
        config = config_for("fsc_outline")
        config["connectors"]["ecos"]["enabled"] = True
        def responder(request):
            return httpx.Response(200, json=[] if request.url.host == "apis.data.go.kr" else {"KeyStatisticList": {"row": []}})
        async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
            with patch.dict(os.environ, {"DATA_GO_KR_API_KEY": "fixture"}):
                result = await core.collect(COMPANY, 2026, 3, only=["fsc_outline", "ecos"], config=config, client=client)
        self.assertEqual([r["status"] for r in result["results"]], ["failed", "no_data"])

    async def test_fsc_statements_fall_back_to_the_year_before_when_the_latest_is_not_loaded(self):
        years = []
        def responder(request):
            years.append(request.url.params.get("bizYear"))
            rows = [] if request.url.params.get("bizYear") == "2025" else [
                {"crno": COMPANY["corporateNumber"], "bizYear": "2024", "fnclDcdNm": "별도요약재무제표", "enpSaleAmt": "37479802000", "corpNm": COMPANY["name"]}]
            return httpx.Response(200, json=envelope(rows))
        result = await self.run_provider("fsc_finance", responder)
        self.assertEqual(years, ["2025", "2024"])
        self.assertEqual(result["tiers"]["2"][0]["data"]["bizYear"], "2024")

    async def test_fsc_and_nts_take_numbers_from_the_confirmed_dart_record(self):
        seen = []
        def responder(request):
            seen.append(dict(request.url.params))
            if request.url.host == "api.odcloud.kr":
                return httpx.Response(200, json={"status_code": "OK", "data": [{"b_no": "1268103725", "b_stt": "계속사업자"}]})
            return httpx.Response(200, json=envelope([{"crno": "1344110001387", "corpNm": "에스케이하이닉스(주)", "enpRprFnm": "곽노정"}]))
        company = {"name": "SK 하이닉스"}
        existing = {"dart_jurir_no": "134411-0001387", "dart_biz_no": "126-81-03725"}
        for name in ("fsc_outline", "nts"):
            config = config_for(name)
            async with httpx.AsyncClient(transport=httpx.MockTransport(responder)) as client:
                with patch.dict(os.environ, {"DATA_GO_KR_API_KEY": "fixture"}):
                    result = await core.collect(company, 2026, 3, only=[name], config=config, client=client, existing=existing)
            self.assertEqual(result["results"][0]["status"], "ok", name)
        self.assertEqual(seen[0]["crno"], "1344110001387")

    async def test_nps_reads_three_months_and_keeps_workplace_scope(self):
        calls = []
        def responder(request):
            op = request.url.path.rsplit("/", 1)[-1]
            calls.append((op, request.url.params.get("wkplNm"), request.url.params.get("seq")))
            if op == "getBassInfoSearchV2":
                items = "".join(f'<item><wkplNm>테스트기업</wkplNm><bzowrRgstNo>123456</bzowrRgstNo><seq>{n}</seq><dataCrtYm>2026{m:02}</dataCrtYm>'
                                '<wkplRoadNmDtlAddr>서울시 테스트로 10</wkplRoadNmDtlAddr></item>' for n, m in ((1, 9), (2, 8), (3, 7), (4, 6), (5, 5), (6, 4)))
            else:
                items = f'<item><jnngpCnt>{100 + int(request.url.params.get("seq"))}</jnngpCnt></item>'
            return httpx.Response(200, text='<response><header><resultCode>00</resultCode></header><body><items>' + items + '</items></body></response>')
        result = await self.run_provider("nps", responder)
        rows = result["tiers"]["1"]
        self.assertEqual(sorted(r["as_of"] for r in rows), ["202604", "202606", "202609"])
        self.assertEqual(rows[0]["data"]["scope"], "workplace")
        self.assertIn("전체 종업원 수 아님", rows[0]["text"])
        self.assertIn("가입자 수", rows[0]["text"])
        self.assertEqual(len([c for c in calls if c[0] == "getDetailInfoSearchV2"]), 3)
        # the legal-form words are dropped from the searched workplace name
        self.assertTrue(all(c[1] == "테스트기업" for c in calls if c[0] == "getBassInfoSearchV2"))

    async def test_nps_branches_are_found_by_name_and_the_branch_code_only(self):
        def responder(request):
            op = request.url.path.rsplit("/", 1)[-1]
            def item(name, number, seq, address):
                return (f"<item><wkplNm>{name}</wkplNm><bzowrRgstNo>{number}</bzowrRgstNo><seq>{seq}</seq><dataCrtYm>202609</dataCrtYm>"
                        f"<wkplRoadNmDtlAddr>{address}</wkplRoadNmDtlAddr></item>")
            if op == "getBassInfoSearchV2":
                items = (item("(주)테스트기업", "123810****", 1, "서울시 본점로 1")       # head office: same prefix, code 81
                         + item("(주)테스트기업", "119852****", 2, "서울시 가산로 2")     # branch: code 85
                         + item("테스트기업 구내식당", "119852****", 3, "서울시 가산로 2")  # another name
                         + item("(주)테스트기업", "119751****", 4, "서울시 다른로 3"))     # same name, middle code 75: not a branch
            else:
                items = "<item><jnngpCnt>147</jnngpCnt></item>"
            return httpx.Response(200, text="<response><header><resultCode>00</resultCode></header><body><items>" + items + "</items></body></response>")
        result = await self.run_provider("nps_branches", responder)
        rows = result["tiers"]["1"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["data"]["scope"], rows[0]["data"]["wkplRoadNmDtlAddr"], rows[0]["data"]["jnngpCnt"]), ("branch", "서울시 가산로 2", "147"))
        self.assertIn("지점 사업장 기준", rows[0]["text"])

    async def test_nps_with_two_workplaces_needs_the_exact_address(self):
        def responder(request):
            op = request.url.path.rsplit("/", 1)[-1]
            items = ('<item><wkplNm>테스트기업</wkplNm><bzowrRgstNo>123456</bzowrRgstNo><seq>7</seq><dataCrtYm>202609</dataCrtYm><wkplRoadNmDtlAddr>서울시 테스트로 10</wkplRoadNmDtlAddr></item>'
                     '<item><wkplNm>테스트기업</wkplNm><bzowrRgstNo>123456</bzowrRgstNo><seq>8</seq><dataCrtYm>202609</dataCrtYm><wkplRoadNmDtlAddr>부산시 지점로 3</wkplRoadNmDtlAddr></item>'
                     if op == "getBassInfoSearchV2" else '<item><jnngpCnt>100</jnngpCnt></item>')
            return httpx.Response(200, text='<response><header><resultCode>00</resultCode></header><body><items>' + items + '</items></body></response>')
        no_address = {k: v for k, v in COMPANY.items() if k != "address"}
        self.assertEqual((await self.run_provider("nps", responder, company=no_address))["results"][0]["status"], "identity_unconfirmed")
        self.assertEqual((await self.run_provider("nps", responder))["results"][0]["status"], "ok")

    async def test_dart_staff_business_number_validation_and_no_total_summing(self):
        def responder(request):
            if request.url.path.endswith("company.json"):
                return httpx.Response(200, json={"status": "000", "bizr_no": COMPANY["bizNo"]})
            return httpx.Response(200, json={"status": "000", "list": [
                {"corp_code": "00123456", "corp_name": COMPANY["name"], "rcept_no": "20261001000001", "sm": "100", "stlm_dt": "2026-09-30", "sexdstn": "합계"}]})
        result = await self.run_provider("dart_staff", responder, company={**COMPANY, "dartCorpCode": "00123456"})
        self.assertEqual(result["tiers"]["1"][0]["data"]["sm"], "100")

    async def test_search_results_cannot_become_first_tier_company_facts(self):
        payloads = {
            "exa": {"results": [{"url": "https://other.example/", "title": COMPANY["name"], "text": "원문", "publishedDate": "2026-09-01"}]},
            "tavily": {"results": [{"url": "https://other.example/", "title": COMPANY["name"], "content": "짧은 검색 발췌", "published_date": "2026-09-01"}]},
            "parallel": {"results": [{"url": "https://other.example/", "excerpts": ["검색 발췌"], "publish_date": "2026-09-01"}]},
        }
        for provider, payload in payloads.items():
            with self.subTest(provider=provider):
                result = await self.run_provider(provider, lambda r: httpx.Response(200, json=payload))
                self.assertEqual(len(result["tiers"]["3"]), 1)

    async def test_gleif_and_sec_require_explicit_identity(self):
        for provider in ("gleif", "sec"):
            result = await self.run_provider(provider, lambda r: self.fail("must not query guessed identifiers"))
            self.assertEqual(result["results"][0]["status"], "not_applicable")

    async def test_bigvalue_catalog_does_not_claim_property_or_company_facts(self):
        result = await self.run_provider("bigvalue", lambda r: httpx.Response(200, json={"products": [{"name": "실거래", "slug": "realdeal"}]}))
        self.assertEqual(result["tiers"]["3"][0]["data"]["scope"], "catalog_only")

    async def test_similarweb_retains_estimate_scope_and_source_tier_floor(self):
        result = await self.run_provider("similarweb", lambda r: httpx.Response(200, json={"meta": {"status": "Success"}, "visits": [{"date": "2026-09-01", "visits": 1234}]}))
        self.assertEqual(result["tiers"]["2"][0]["data"]["scope"], "website_estimate")

    async def test_export_mapping_filters_other_companies_and_keeps_old_data_third_tier(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "licensed.json"
            path.write_text(json.dumps({"records": [
                {"bizNo": COMPANY["bizNo"], "title": "원문", "url": "https://provider.example/report/1", "text": "공식 원문 123", "as_of": "2020"},
                {"bizNo": "9999999999", "title": "다른 기업", "url": "https://provider.example/report/2", "text": "무관"}]}))
            result = await self.run_provider("nice_info", lambda r: self.fail("file imports must not call network"), options={"path": str(path)})
            self.assertEqual(len(result["tiers"]["3"]), 1)

    async def test_legacy_collection_is_not_called_again_when_existing_sources_are_supplied(self):
        existing = {"sources": [{"source_id": "dart-1", "page_url": "https://dart.fss.or.kr/filing/1", "title": "공시",
                                  "text": "2025년 매출액은 100원", "published_at": "20260331", "kind": "regulatory_filing"}]}
        with patch("digest.sources.collect_dart", new=AsyncMock()) as fetch, patch.dict(os.environ, {"API_K_DART": "fixture"}):
            result = await core.collect(COMPANY, 2026, 3, only=["dart"], config=config_for("dart"), existing=existing)
        fetch.assert_not_called()
        self.assertEqual(result["results"][0]["records"][0]["legacy_source_id"], "dart-1")

    async def test_unconfigured_contract_source_is_not_reported_as_success(self):
        config = config_for("deepsearch")
        result = await core.collect(COMPANY, 2026, 3, only=["deepsearch"], config=config)
        self.assertEqual(result["results"][0]["status"], "contract_required")

    async def test_private_endpoint_and_oversized_response_are_rejected(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * (4 * 1024 * 1024 + 1)))) as client:
            http = core.HTTP(client)
            for endpoint in ("https://127.0.0.1/", "https://api.exa.ai.evil.example/", "http://api.exa.ai/search"):
                with self.assertRaises(ValueError):
                    await http.get(endpoint)
            with self.assertRaises(ValueError):
                await http.get("https://api.exa.ai/search")

    async def test_ecos_kosis_and_kipris_keep_their_actual_periods(self):
        cases = [
            ("ecos", {}, {"KeyStatisticList": {"row": [{"KEYSTAT_NAME": "지표", "DATA_VALUE": "1", "CYCLE": "202609"}]}}, 1),
            ("kosis", {"orgId": "101", "tblId": "T", "itmId": "I", "prdSe": "Y", "startPrdDe": "2020", "endPrdDe": "2020", "objL1": "ALL"},
             [{"TBL_NM": "산업", "PRD_DE": "2020", "DT": "2"}], 3),
        ]
        for provider, options, payload, tier in cases:
            with self.subTest(provider=provider):
                result = await self.run_provider(provider, lambda r: httpx.Response(200, json=payload), options)
                self.assertEqual(len(result["tiers"][str(tier)]), 1)
        xml = '<response><resultCode>00</resultCode><items><item><inventionTitle>특허</inventionTitle><applicantName>테스트기업</applicantName><applicationDate>20260101</applicationDate></item></items></response>'
        result = await self.run_provider("kipris", lambda r: httpx.Response(200, text=xml))
        self.assertEqual(result["tiers"]["3"][0]["identity"], "candidate")

    async def test_g2b_only_accepts_the_exact_business_number(self):
        rows = [{"cntrctNo": "1", "cntrctNm": "계약", "corpList": "1^테스트기업^1234567890", "cntrctCnclsDate": "2026-09-01", "totCntrctAmt": "10000"},
                {"cntrctNo": "2", "cntrctNm": "동명기업", "corpList": "1^테스트기업^9999999999", "cntrctCnclsDate": "2026-09-01"}]
        result = await self.run_provider("g2b_contracts", lambda r: httpx.Response(200, json=envelope(rows)), {"contract_numbers": ["1"]})
        self.assertEqual(len(result["tiers"]["1"]), 1)
        self.assertEqual(result["tiers"]["1"][0]["data"]["scope"], "contract_total_not_company_revenue")

    async def test_gleif_and_sec_response_identity_checks(self):
        lei = "5493001KJTIIGC8Y1R12"
        payload = {"data": {"attributes": {"lei": lei, "entity": {"legalName": {"name": "회사"}, "status": "ACTIVE"},
                    "registration": {"lastUpdate": "2026-09-01"}}}}
        result = await self.run_provider("gleif", lambda r: httpx.Response(200, json=payload), company={**COMPANY, "lei": lei})
        self.assertEqual(len(result["tiers"]["1"]), 1)
        payload = {"cik": 1, "entityName": "회사", "facts": {"us-gaap": {"Revenues": {"units": {"USD": [
            {"end": "2025-12-31", "val": 100, "filed": "2026-03-01", "accn": "0000000001-26-000001", "form": "10-K"},
            {"end": "2025-12-31", "val": 200, "filed": "2027-03-01", "accn": "0000000001-27-000001", "form": "10-K"}]}}}}}
        result = await self.run_provider("sec", lambda r: httpx.Response(200, json=payload),
                                         {"user_agent": "Test Research contact@example.org"}, {**COMPANY, "cik": "1"})
        self.assertEqual(len(result["tiers"]["1"]), 1)
        self.assertEqual(result["tiers"]["1"][0]["data"]["val"], 100)

    async def test_undated_scrape_and_actor_results_are_not_marked_recent(self):
        text = "테스트기업 사업자등록번호 123-45-67890 제품을 제공합니다."
        apify = [{"url": COMPANY["homepage"], "text": text}]
        result = await self.run_provider("apify", lambda r: httpx.Response(200, json=apify), {"dataset_id": "test"})
        self.assertEqual(result["tiers"]["3"][0]["tier_reason"], "source_date_unknown")
        with patch("digest.browser.collect_company_site", new=AsyncMock(return_value={"pages": [
            {"url": COMPANY["homepage"], "text": text, "title": "회사 소개"}]})):
            result = await self.run_provider("firecrawl", lambda r: httpx.Response(200, json={"success": True, "data": {"markdown": text, "metadata": {"sourceURL": COMPANY["homepage"]}}}))
        self.assertEqual(result["tiers"]["3"][0]["tier_reason"], "source_date_unknown")

    async def test_hrdk_sse_tools_and_remote_errors(self):
        def responder(request):
            body = json.loads(request.content)
            result = {"initialize": {"protocolVersion": "2024-11-05"},
                      "notifications/initialized": {},
                      "tools/list": {"tools": [{"name": "search_ncs", "description": "직무", "inputSchema": {"required": ["query"]}}]},
                      "tools/call": {"content": [{"type": "text", "text": "직무 설명"}]}}[body["method"]]
            return httpx.Response(200, text="event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": result}) + "\n\n",
                                  headers={"Mcp-Session-Id": "test-session"})
        result = await self.run_provider("hrdk", responder, {"tool": "search_ncs", "arguments": {"query": "제조"}, "as_of": "2026-09-01"})
        self.assertEqual(len(result["tiers"]["2"]), 1)
        self.assertEqual(result["results"][0]["cost"]["requests"], 4)

    async def test_sgis_token_and_area_statistics(self):
        def responder(request):
            if "authentication" in request.url.path:
                return httpx.Response(200, json={"result": {"accessToken": "token-never-returned"}})
            return httpx.Response(200, json={"errCd": 0, "result": [{"adm_nm": "서울", "company_cnt": "100", "employee_cnt": "1000"}]})
        with patch.dict(os.environ, {"SGIS_CONSUMER_SECRET": "fixture"}):
            result = await self.run_provider("sgis", responder, {"year": "2025", "adm_cd": "11"})
        self.assertEqual(result["results"][0]["records"][0]["data"]["scope"], "region")
        self.assertNotIn("token-never-returned", json.dumps(result))

    async def test_legacy_toggles_and_new_evidence_enter_real_collection(self):
        from digest import sources
        config = config_for("fsc_outline")
        row = core.record("등록회사", "https://data.example/1", "회사 원문", as_of="2026-09-01", identity="verified")
        row.update(tier=1, tier_reason="primary_within_18_months", provider="fsc_outline", source_id="extra-1")
        supplemental = {"results": [{"provider": "fsc_outline", "status": "ok", "enabled": True, "reason": "", "cost": {}, "records": [row]}]}
        with patch("connector.core.load_config", return_value=config), \
             patch("connector.core.collect", new=AsyncMock(return_value=supplemental)), \
             patch("digest.logos.collect_logo", new=AsyncMock()), \
             patch.object(sources, "collect_website", new=AsyncMock()) as website, \
             patch.object(sources, "collect_dart", new=AsyncMock()) as dart:
            result = await sources.collect(COMPANY, 2026, 3)
        website.assert_not_called()
        dart.assert_not_called()
        self.assertEqual(result["sources"][0]["source_id"], "extra-1")

    async def test_disabled_website_cannot_be_reenabled_by_research_fallback(self):
        from digest import sources
        config = config_for("ecos")
        with patch("connector.core.load_config", return_value=config), \
             patch.object(sources.OfficialWeb, "fetch", new=AsyncMock()) as fetch:
            result = {"sources": [], "gaps": []}
            await sources.collect_research_pages(COMPANY, {"citations": [{"url": COMPANY["homepage"]}]}, result)
            company = await sources.discover_official_homepage({"name": "회사"}, {"summary": "공식홈페이지: https://company.example/"}, result)
        fetch.assert_not_called()
        self.assertNotIn("homepage", company)

    async def test_official_nps_csv_reads_masked_number_and_month_without_manual_text(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nps.csv"
            path.write_text("DATA_CRT_YM,WKPL_NM,BZOWR_RGST_NO,WKPL_ROAD_NM_DTL_ADDR,JNNGP_CNT,WKPL_STYL_DVCD\n202609,테스트기업,123456****,서울시 테스트로 10,100,1\n202609,테스트기업,123456****,서울시 테스트로 10,999,2\n202609,테스트기업,123456****,서울시 테스트로 10,888,\n", encoding="utf-8")
            result = await self.run_provider("nps_csv", lambda r: self.fail("CSV must not make network calls"), {"path": str(path)})
        self.assertEqual(result["tiers"]["1"][0]["data"]["JNNGP_CNT"], "100")
        self.assertEqual(len(result["tiers"]["1"]), 1)

    async def test_nts_keeps_current_status_and_does_not_accept_other_businesses(self):
        rows = [{"b_no": COMPANY["bizNo"], "b_stt": "계속사업자"}, {"b_no": "9999999999", "b_stt": "폐업자"}]
        result = await self.run_provider("nts", lambda r: httpx.Response(200, json={"status_code": "OK", "data": rows}))
        self.assertEqual(len(result["tiers"]["1"]), 1)
        self.assertEqual(result["tiers"]["1"][0]["data"]["scope"], "current_status")


if __name__ == "__main__":
    unittest.main()
