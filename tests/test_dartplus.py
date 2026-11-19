import json
import unittest
from datetime import date
from io import BytesIO
from unittest.mock import patch
import zipfile

from bs4 import BeautifulSoup

from digest import dartplus, report, sources

FILING = {"report_nm": "반기보고서 (2026.06)", "rcept_no": "20260814000100", "rcept_dt": "20260814", "period_year": 2026, "period_quarter": 2}


def outline(**parts):
    # Shaped like a DART periodic report: level-1 parts, level-2 numbered items.
    def section(title, body):
        if isinstance(body, dict):
            body = "".join(f"<SECTION-2><TITLE>{k}</TITLE><P>{v}</P></SECTION-2>" for k, v in body.items())
        return f"<SECTION-1><TITLE>{title}</TITLE>{body}</SECTION-1>"
    html = "<DOCUMENT>" + "".join(section(t, b) for t, b in parts.items()) + "</DOCUMENT>"
    return BeautifulSoup(html, "html.parser")


class FilingSectionsTest(unittest.TestCase):
    def test_management_discussion_is_not_evicted_by_a_long_overview(self):
        root = outline(**{
            "I. 회사의 개요": "연혁 " * 20000,
            "II. 사업의 내용": {"1. 사업의 개요": "메모리 반도체를 만듭니다. " * 20, "2. 주요 제품 및 서비스": "DRAM과 NAND 제품입니다. " * 10,
                           "3. 원재료 및 생산설비": "웨이퍼와 가스를 매입합니다. " * 10, "4. 매출 및 수주상황": "제품별 매출 표입니다. " * 10,
                           "6. 주요계약 및 연구개발활동": "라이선스 계약을 맺고 있습니다. " * 10},
            "IV. 이사의 경영진단 및 분석의견": {"3. 재무상태 및 영업실적": "수요 증가로 매출이 늘었습니다. " * 20},
            "X. 대주주 등과의 거래내용": "특수관계자 거래 내역이 있습니다. " * 10})
        parts = {p["source_id"]: p for p in dartplus.filing_sources(root, FILING, "https://dart.fss.or.kr/x")}
        self.assertEqual(set(parts), {"dart-overview", "dart-filing", "dart-supply", "dart-contracts", "dart-mdna", "dart-related"})
        self.assertIn("수요 증가로 매출이", parts["dart-mdna"]["text"])
        self.assertIn("제품별 매출 표", parts["dart-filing"]["text"])
        self.assertNotIn("웨이퍼", parts["dart-filing"]["text"])
        self.assertIn("웨이퍼", parts["dart-supply"]["text"])
        self.assertIn("라이선스", parts["dart-contracts"]["text"])
        # select_sources keeps 12,000 characters of a source, so no part may be larger.
        self.assertTrue(all(len(p["text"]) <= 12000 for p in parts.values()))
        self.assertTrue(all(p["kind"] == "regulatory_filing" and p["report_quarter"] == 2 for p in parts.values()))

    def test_a_newer_report_can_contribute_only_chosen_parts_under_another_name(self):
        root = outline(**{"II. 사업의 내용": {"1. 사업의 개요": "사업 설명입니다. " * 20, "7. 기타 참고사항": "당분기 누적 투자집행 현황과 판매가격 변동을 적습니다. " * 20},
                          "IV. 이사의 경영진단 및 분석의견": {"1. 예측정보에 대한 주의사항": "해당 사항 없음"}})
        quarter = {**FILING, "report_nm": "분기보고서 (2026.09)", "period_quarter": 3}
        parts = dartplus.filing_sources(root, quarter, "u", only=("dart-other", "dart-mdna"), prefix="dart-period-", min_chars=400)
        self.assertEqual([p["source_id"] for p in parts], ["dart-period-other"])  # the placeholder discussion is too short
        self.assertEqual((parts[0]["part_id"], parts[0]["report_quarter"]), ("dart-period-other", 3))
        self.assertIn("누적 투자집행", parts[0]["text"])
        annual = dartplus.filing_sources(root, FILING, "u", skip=("dart-other",))
        self.assertNotIn("dart-other", [p["source_id"] for p in annual])

    def test_filing_without_numbered_items_is_read_as_a_whole_and_empty_parts_are_skipped(self):
        parts = dartplus.filing_sources(outline(**{"II. 사업의 내용": "번호 없는 사업 설명입니다. " * 20}), FILING, "u")
        self.assertEqual([p["source_id"] for p in parts], ["dart-filing"])
        self.assertEqual(dartplus.filing_sources(outline(**{"감사보고서": "짧음"}), FILING, "u"), [])


class SelectionTest(unittest.TestCase):
    def test_parts_of_one_filing_are_all_selected_but_plain_duplicates_are_not(self):
        url = "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=20260317000635"
        def part(source_id, **extra):
            return {"source_id": source_id, "page_url": url, "kind": "regulatory_filing", "text": "본문 " * 50, **extra}
        parts = [part(i, part_id=i) for i in ("dart-overview", "dart-filing", "dart-mdna", "dart-contracts")]
        picked = [s["source_id"] for s in report.select_sources(parts, "business")]
        self.assertEqual(sorted(picked), sorted(p["source_id"] for p in parts))
        duplicates = [part("a"), part("b")]  # the same document twice, no part ids
        self.assertEqual(len(report.select_sources(duplicates, "business")), 1)
        # the dart parts built by the module all carry a part id
        built = dartplus.filing_sources(outline(**{"IV. 이사의 경영진단 및 분석의견": "수요 증가로 매출이 늘었습니다. " * 20}), FILING, url)
        self.assertTrue(all(s["part_id"] == s["source_id"] for s in built))


class AuditTextTest(unittest.TestCase):
    def test_opinion_and_notes_become_sources_for_a_company_without_an_annual_report(self):
        root = outline(**{
            "독립된 감사인의 감사보고서": "감사의견 재무제표는 중요성의 관점에서 공정하게 표시하고 있습니다. " * 4,
            "(첨부)재 무 제 표": "재무상태표 자산 1,000 부채 500 손익계산서 매출 4,000 " * 5
                              + "주석 1. 회사의 개요 주식회사입니다. 9. 우발상황과 약정사항 매출채권 양도 2,878,000,000 담보책임 존재함. " * 3
                              + "13. 특수관계자와의 주요거래내용 (주)케이베이스 매출 34,545,455",
            "외부감사 실시내용": "감사시간 100시간"})
        found = {s["source_id"]: s for s in dartplus.audit_sources(root, {"report_nm": "감사보고서 (2025.12)", "rcept_dt": "20260402", "period_year": 2025}, "u")}
        self.assertEqual(set(found), {"dart-audit-opinion", "dart-audit-notes"})
        self.assertIn("공정하게 표시", found["dart-audit-opinion"]["text"])
        self.assertTrue(found["dart-audit-notes"]["text"].startswith("1. 회사의 개요"))
        self.assertIn("케이베이스", found["dart-audit-notes"]["text"])
        self.assertNotIn("재무상태표 자산", found["dart-audit-notes"]["text"])  # the statements before the notes are left out
        self.assertTrue(all(s["kind"] == "regulatory_filing" and s["report_quarter"] == 4 for s in found.values()))
        self.assertEqual(dartplus.audit_sources(outline(**{"외부감사 실시내용": "짧음"}), {"report_nm": "r", "period_year": 2025}, "u"), [])


class GovernanceTest(unittest.IsolatedAsyncioTestCase):
    ROWS = {
        "hyslrSttus": [{"nm": "SK스퀘어(주)", "relate": "최대주주", "stock_knd": "의결권 있는 주식", "trmend_posesn_stock_co": "146,100,000",
                         "trmend_posesn_stock_qota_rt": "20.07", "bsis_posesn_stock_qota_rt": "20.07"},
                        {"nm": "곽노정", "relate": "특수관계인", "stock_knd": "의결권 있는 주식", "trmend_posesn_stock_co": "4,820",
                         "trmend_posesn_stock_qota_rt": "0.00", "bsis_posesn_stock_qota_rt": "0.00"},
                        {"nm": "SK스퀘어(주)", "relate": "최대주주", "stock_knd": "의결권 없는 주식", "trmend_posesn_stock_co": "1",
                         "trmend_posesn_stock_qota_rt": "-", "bsis_posesn_stock_qota_rt": "-"}],
        "exctvSttus": [{"nm": "곽노정", "ofcps": "대표이사\n사장", "rgist_exctv_at": "사내이사", "fte_at": "상근", "chrg_job": "미래전략위원회 위원",
                         "main_career": "고려대학교 대학원 박사\nSK하이닉스 상무", "hffc_pd": "3년 10개월", "tenure_end_on": "-", "birth_ym": "1965년 05월"}],
        "otrCprInvstmntSttus": [{"inv_prm": "작은회사", "trmend_blce_qota_rt": "5", "trmend_blce_acntbk_amount": "1,000,000", "frst_acqs_de": "2020.01.01"},
                                {"inv_prm": "큰 자회사", "trmend_blce_qota_rt": "100.0", "trmend_blce_acntbk_amount": "52,380,000,000", "frst_acqs_de": "1991.09.12"}],
        "accnutAdtorNmNdAdtOpinion": [{"bsns_year": "제78기\n(당기)", "adtor": "삼정회계법인", "adt_opinion": "적정의견", "emphs_matter": "해당사항 없음", "core_adt_matter": "기계장치 감가상각개시시점"},
                                       {"bsns_year": "제78기\n(당기)", "adtor": "삼정회계법인", "adt_opinion": "적정의견", "emphs_matter": "해당사항 없음", "core_adt_matter": "별도"}],
    }

    def request(self, missing=(), failing=()):
        async def call(endpoint, **params):
            name = endpoint.removesuffix(".json")
            status = "013" if name in missing else "900" if name in failing else "000"
            return json.dumps({"status": status, "list": [] if status != "000" else self.ROWS[name]}).encode()
        return call

    async def test_tables_are_copied_without_birth_dates_and_the_largest_investment_comes_first(self):
        gaps = []
        data, source = await dartplus.governance(self.request(), "00164779", FILING, gaps)
        self.assertEqual(gaps, [])
        self.assertEqual(data["as_of"], "2026-06-30")
        self.assertEqual([h["name"] for h in data["holders"]], ["SK스퀘어(주)", "곽노정"])  # one stock kind only
        self.assertEqual(data["holders"][0]["ratio"], "20.07")
        self.assertEqual(data["investments"][0]["name"], "큰 자회사")
        self.assertEqual(len(data["audit"]), 1)
        self.assertNotIn("1965", json.dumps(data, ensure_ascii=False))
        self.assertNotIn("birth", json.dumps(data))
        self.assertEqual(source["source_id"], "dart-governance")
        self.assertIn("52,380,000,000원", source["text"])
        self.assertIn("삼정회계법인 적정의견", source["text"])
        self.assertTrue(source["page_url"].endswith("rcpNo=20260814000100"))

    async def test_no_tables_is_not_an_error_but_a_failed_call_is_a_gap(self):
        gaps = []
        none = await dartplus.governance(self.request(missing=self.ROWS), "x", FILING, gaps)
        self.assertEqual((none, gaps), ((None, None), []))
        data, source = await dartplus.governance(self.request(failing={"hyslrSttus"}), "x", FILING, gaps)
        self.assertEqual(gaps, ["dart_governance_incomplete"])
        self.assertEqual(data["holders"], [])
        self.assertIsNotNone(source)


class EventsTest(unittest.IsolatedAsyncioTestCase):
    TODAY = date(2026, 11, 17)
    ROWS = {
        "B": [{"report_nm": "주요사항보고서(자기주식처분결정)", "rcept_no": "20261028000014", "rcept_dt": "20261028"},
              {"report_nm": "[기재정정]주요사항보고서(유상증자결정)", "rcept_no": "20260710000008", "rcept_dt": "20260710"},
              {"report_nm": "주요사항보고서(영업양수결정)", "rcept_no": "20250328000083", "rcept_dt": "20250328"}],
        "I": [{"report_nm": "연결재무제표기준영업(잠정)실적(공정공시)", "rcept_no": "20261028800036", "rcept_dt": "20261028"},
              {"report_nm": "기업설명회(IR)개최", "rcept_no": "20261028800052", "rcept_dt": "20261028"},
              {"report_nm": "현금ㆍ현물배당결정", "rcept_no": "20261028800045", "rcept_dt": "20261028"},
              {"report_nm": "신규시설투자등", "rcept_no": "20260807800613", "rcept_dt": "20260807"},
              {"report_nm": "풍문또는보도에대한해명(미확정)", "rcept_no": "20261029800130", "rcept_dt": "20261029"},
              {"report_nm": "단일판매ㆍ공급계약체결", "rcept_no": "20260901800001", "rcept_dt": "20260901"}]}

    def test_titles_are_classified_by_form_name_and_routine_filings_are_counted(self):
        self.assertEqual(dartplus.classify("[기재정정]증권예탁증권(DR)발행결정"), "capital")
        self.assertEqual(dartplus.classify("연결재무제표기준영업(잠정)실적(공정공시)"), "results")
        self.assertEqual(dartplus.classify("매출액또는손익구조30%(대규모법인은15%)이상변경"), "results")
        self.assertEqual(dartplus.classify("현금ㆍ현물배당결정"), "routine")
        self.assertIsNone(dartplus.classify("알 수 없는 서식"))
        picked, routine = dartplus.pick_events(self.ROWS["B"] + self.ROWS["I"], self.TODAY)
        titles = [e["title"] for e in picked]
        self.assertNotIn("주요사항보고서(영업양수결정)", titles)  # older than twelve months
        self.assertNotIn("기업설명회(IR)개최", titles)
        self.assertEqual(picked[0]["rcept_dt"], "20261029")  # newest first
        self.assertEqual(sum(n for n, _ in routine.values()), 3)  # treasury shares, IR, dividend
        text = dartplus.timeline_text(picked, routine)
        self.assertIn("2026-07-10 [자금조달]", text)
        self.assertIn("그 밖의 정례 공시 건수", text)

    async def test_timeline_and_one_body_per_kind_are_returned(self):
        requested = []

        async def request(endpoint, **params):
            requested.append((endpoint, params.get("pblntf_ty"), params.get("rcept_no")))
            if endpoint == "list.json":
                return json.dumps({"status": "000", "list": self.ROWS[params["pblntf_ty"]]}).encode()
            return b"zip"

        def safe_archive(body, main=None):
            return f"<DOCUMENT><P>{main} 공시 본문입니다. 투자 목적과 금액과 기간을 적습니다. 여기에 충분한 길이의 설명이 이어지며 회사가 밝힌 이유와 일정도 함께 적혀 있습니다.</P></DOCUMENT>".encode()

        gaps = []
        picked, found = await dartplus.events(request, "00164779", self.TODAY, safe_archive, gaps)
        self.assertEqual(gaps, [])
        self.assertEqual(found[0]["source_id"], "dart-events")
        bodies = [s for s in found if s["source_id"].startswith("dart-event-")]
        self.assertEqual([s["source_id"] for s in bodies][0], "dart-event-20261028800036")  # results come first
        self.assertEqual(len({s["source_id"] for s in bodies}), len(bodies))
        self.assertLessEqual(len(bodies), 5)
        documents = [r for r in requested if r[0] == "document.xml"]
        self.assertEqual(len(documents), len(bodies))
        self.assertEqual([r[1] for r in requested if r[0] == "list.json"], ["B", "I"])

    def test_a_results_filing_carries_the_quarter_it_states(self):
        quarter = "실적기간 당기실적 2026-07-01 ~ 2026-09-30 전기실적 2026-04-01 ~ 2026-06-30 당기누계실적 2026-01-01 ~ 2026-09-30"
        self.assertEqual(dartplus.result_period(quarter), (2026, 3))
        self.assertEqual(dartplus.result_period("당기실적 2026-01-01 ~ 2026-06-30"), None)  # half year
        self.assertEqual(dartplus.result_period("당기실적 2026-01-01 ~ 2026-12-31"), None)  # full year
        self.assertIsNone(dartplus.result_period("실적 기간 없음"))

    async def test_results_body_gets_year_and_quarter_so_it_can_support_quarter_changes(self):
        async def request(endpoint, **params):
            if endpoint == "list.json":
                return json.dumps({"status": "000", "list": self.ROWS[params["pblntf_ty"]]}).encode()
            return b"zip"

        def safe_archive(body, main=None):
            return ("<DOCUMENT><P>영업(잠정)실적 당기실적 2026-07-01 ~ 2026-09-30 매출액 당해실적 104,615,483 전년동기실적 24,448,929 "
                    "증감율 327.9 영업이익 당해실적 83,333,818 투자판단과 관련한 중요사항입니다.</P></DOCUMENT>").encode()

        _, found = await dartplus.events(request, "x", self.TODAY, safe_archive, [])
        results = next(s for s in found if s["source_id"] == "dart-event-20261028800036")
        self.assertEqual((results["report_year"], results["report_quarter"]), (2026, 3))
        others = [s for s in found if s["source_id"].startswith("dart-event-") and s is not results]
        self.assertTrue(all("report_quarter" not in s for s in others))

    async def test_unreadable_event_body_is_a_gap_and_the_timeline_stays(self):
        async def request(endpoint, **params):
            if endpoint == "list.json":
                return json.dumps({"status": "000", "list": self.ROWS[params["pblntf_ty"]]}).encode()
            return b"not a zip"

        def broken(body, main=None):
            raise ValueError("unsupported XML archive")

        gaps = []
        _, found = await dartplus.events(request, "x", self.TODAY, broken, gaps)
        self.assertEqual([s["source_id"] for s in found], ["dart-events"])
        self.assertIn("dart_event_body_missing", gaps)

    async def test_failed_list_is_a_gap(self):
        async def request(endpoint, **params):
            return json.dumps({"status": "020", "message": "limit"}).encode()

        gaps = []
        self.assertEqual(await dartplus.events(request, "x", self.TODAY, None, gaps), ([], []))
        self.assertEqual(gaps, ["dart_events_incomplete", "dart_events_incomplete"])


class PaceTest(unittest.IsolatedAsyncioTestCase):
    async def test_requests_are_spaced_by_the_shared_pace(self):
        slept = []

        async def fake_sleep(seconds):
            slept.append(seconds)

        with patch.object(dartplus.asyncio, "sleep", fake_sleep), patch.object(dartplus, "_next_slot", [0.0]):
            for _ in range(4):
                await dartplus.pace()
        self.assertEqual(len(slept), 3)  # the first call goes straight out
        self.assertTrue(all(0 < s <= dartplus.PACE_SECONDS * 4 for s in slept))
        self.assertGreater(slept[-1], slept[0])  # a queue of callers is spread, not released together


class WiringTest(unittest.IsolatedAsyncioTestCase):
    """collect_dart with canned OpenDART replies: the new parts arrive, and a failing extra call keeps the rest."""

    def filing_zip(self):
        body = BytesIO()
        with zipfile.ZipFile(body, "w") as archive:
            archive.writestr("20260814000100.xml", "<DOCUMENT><SECTION-1><TITLE>II. 사업의 내용</TITLE>"
                             + "<SECTION-2><TITLE>1. 사업의 개요</TITLE><P>" + "반도체 사업을 합니다. " * 20 + "</P></SECTION-2>"
                             + "<SECTION-2><TITLE>7. 기타 참고사항</TITLE><P>" + "당분기 누적 투자집행 현황을 적습니다. " * 30 + "</P></SECTION-2></SECTION-1>"
                             + "<SECTION-1><TITLE>IV. 이사의 경영진단 및 분석의견</TITLE><P>" + "수요 증가로 매출이 늘었습니다. " * 20 + "</P></SECTION-1></DOCUMENT>")
            archive.writestr("20260814000100_00760.xml", "<DOCUMENT><SECTION-1><TITLE>감사보고서</TITLE></SECTION-1></DOCUMENT>")
        return body.getvalue()

    async def run_dart(self, fail=(), periodic=None, document=None):
        calls, documents = [], []
        self.documents = documents

        class Response:
            def __init__(self, body): self.body = body
            def raise_for_status(self): pass
            async def aiter_bytes(self): yield self.body

        class Stream:
            def __init__(self, body): self.response = Response(body)
            async def __aenter__(self): return self.response
            async def __aexit__(self, *args): return False

        def stream(method, url, params):
            endpoint = url.rsplit("/", 1)[1]
            calls.append(endpoint)
            if endpoint in fail:
                raise sources.httpx.ReadError("boom")
            rows = periodic or [{"report_nm": "반기보고서 (2026.06)", "rcept_no": "20260814000100", "rcept_dt": "20260814"}]
            documents.append(params.get("rcept_no")) if endpoint == "document.xml" else None
            body = {"company.json": {"status": "000", "corp_code": params.get("corp_code"), "bizr_no": "1268103725", "hm_url": "", "acc_mt": "12"},
                    "list.json": {"status": "000", "list": rows if params.get("pblntf_ty") == "A" else []},
                    "document.xml": document if document is not None else self.filing_zip(),
                    "hyslrSttus.json": {"status": "000", "list": GovernanceTest.ROWS["hyslrSttus"]}}.get(endpoint, {"status": "013", "list": []})
            return Stream(body if isinstance(body, bytes) else json.dumps(body).encode())

        result = {"sources": [], "gaps": []}
        with patch.object(sources, "secret_for_env", return_value="key"), patch.object(sources.Path, "is_file", return_value=True), \
             patch.object(sources.Path, "stat"), patch.object(sources, "_read_dart_index", return_value={}), \
             patch.object(sources, "_dart_candidates", return_value=[{"corp_code": "00164779", "stock_code": "000660"}]), \
             patch.object(dartplus, "PACE_SECONDS", 0), patch.object(sources.httpx.AsyncClient, "stream", side_effect=stream):
            await sources.collect_dart({"name": "에스케이하이닉스", "bizNo": "126-81-03725"}, 2026, 3, result)
        return result, calls

    async def test_filing_parts_governance_and_events_are_collected(self):
        result, calls = await self.run_dart()
        ids = [s["source_id"] for s in result["sources"]]
        self.assertIn("dart-filing", ids)
        self.assertIn("dart-mdna", ids)
        self.assertIn("dart-governance", ids)
        self.assertEqual(result["dart_plus"]["governance"]["holders"][0]["name"], "SK스퀘어(주)")
        self.assertEqual(calls.count("list.json"), 3)  # periodic reports, then major reports and exchange disclosures
        self.assertEqual(result["gaps"], [])

    async def test_a_newer_quarterly_report_adds_its_period_notes_beside_the_annual_sections(self):
        periodic = [{"report_nm": "사업보고서 (2025.12)", "rcept_no": "20260320000001", "rcept_dt": "20260320"},
                    {"report_nm": "분기보고서 (2026.09)", "rcept_no": "20261116000002", "rcept_dt": "20261116"}]
        result, _ = await self.run_dart(periodic=periodic)
        by_id = {s["source_id"]: s for s in result["sources"]}
        self.assertIn("dart-filing", by_id)
        self.assertNotIn("dart-other", by_id)  # the annual one is replaced by the newer report's
        self.assertEqual((by_id["dart-period-other"]["report_year"], by_id["dart-period-other"]["report_quarter"]), (2026, 3))
        self.assertIn("누적 투자집행", by_id["dart-period-other"]["text"])
        self.assertEqual(sorted(set(self.documents)), ["20260320000001", "20261116000002"])
        self.assertEqual(result["gaps"], [])

    async def test_the_annual_report_alone_keeps_its_other_reference_notes(self):
        periodic = [{"report_nm": "사업보고서 (2025.12)", "rcept_no": "20260320000001", "rcept_dt": "20260320"}]
        result, _ = await self.run_dart(periodic=periodic)
        ids = [s["source_id"] for s in result["sources"]]
        self.assertIn("dart-other", ids)
        self.assertNotIn("dart-period-other", ids)
        self.assertEqual(self.documents, ["20260320000001"])

    async def test_a_filing_without_a_downloadable_file_keeps_the_tables_and_events(self):
        missing = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><result><status>014</status><message>파일이 존재하지 않습니다.</message></result>".encode()
        periodic = [{"report_nm": "사업보고서 (2025.12)", "rcept_no": "20260320000001", "rcept_dt": "20260320"},
                    {"report_nm": "반기보고서 (2026.06)", "rcept_no": "20260814000100", "rcept_dt": "20260814"}]
        result, _ = await self.run_dart(periodic=periodic, document=missing)
        ids = [s["source_id"] for s in result["sources"]]
        self.assertIn("dart-governance", ids)            # the structured tables do not need the file
        self.assertNotIn("dart-filing", ids)
        self.assertIn("dart_filing_document_unavailable", result["gaps"])
        self.assertIn("dart_business_section_missing", result["gaps"])
        self.assertNotIn("dart_collection_incomplete", result["gaps"])
        self.assertEqual(result["gaps"].count("dart_filing_document_unavailable"), 2)  # the annual and then the half-year report

    async def test_a_failing_extra_call_keeps_the_filing_parts(self):
        result, _ = await self.run_dart(fail={"exctvSttus.json"})
        ids = [s["source_id"] for s in result["sources"]]
        self.assertIn("dart-mdna", ids)
        self.assertIn("dart_plus_incomplete", result["gaps"])


if __name__ == "__main__":
    unittest.main()
