import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from digest import design, designmodel, insight, peers, publication, report

SERIES = {"revenue": [3.0e11, 3.3e11], "operating_income": [1.0e10, 8.0e9], "net_income": [9e9, 7e9],
          "liabilities": [1.0e11, 1.2e11], "equity": [2.0e11, 2.1e11], "assets": [3.0e11, 3.3e11]}


def result(**extra):
    base = {"company": {"name": "테스트(주)", "industry": "소프트웨어", "ceo": "등록대표"}, "report_year": 2026, "report_quarter": 3,
            "collected_at": "2026-11-17T00:00:00", "accountId": "a",
            "metrics": {"annual": {"series": SERIES, "periods": ["2024년", "2025년"], "business_year": 2025, "source_id": "dart-key-annual", "basis": "CFS"}},
            "report": {"headline": {"text": "테스트는 소프트웨어를 만듭니다."}, "business_lines": [{"name": "문서 보안", "text": "문서를 보호합니다.", "keywords": ["DRM"], "evidence": []}, {"name": "클라우드", "text": "클라우드 보안입니다.", "keywords": [], "evidence": []}],
                       "sections": [{"topic": "quarter_changes", "claims": [{"text": "분기 중 보안 케어 서비스를 새로 선보였습니다."}]},
                                    {"topic": "news_highlights", "claims": [{"text": "협력사와 AI 플랫폼 구축을 시작했습니다."}]}]},
            "dart_plus": {"events": [{"rcept_dt": "20261028", "rcept_no": "1", "kind": "results", "title": "영업(잠정)실적(공정공시)"}]},
            "sources": [{"source_id": "n1", "provider": "nps", "as_of": "202510", "data": {"scope": "workplace", "jnngpCnt": "280"}},
                        {"source_id": "n2", "provider": "nps", "as_of": "202609", "data": {"scope": "workplace", "jnngpCnt": "285"}},
                        {"source_id": "t", "provider": "nts", "as_of": "2026-11-17", "data": {"b_stt": "계속사업자"}}],
            "cost": {"estimated_total_usd": 0.02, "stages": {}}}
    return {**base, **extra}


class IndicatorTest(unittest.TestCase):
    def test_figures_are_computed_in_code_from_the_filed_series(self):
        figures = {f["label"].split(" (")[0]: f["value"] for f in insight.indicators(result())}
        self.assertEqual(figures["매출액 증감"], "+10.0% (매출액 3,300.0억원)")
        self.assertEqual(figures["영업이익률"], "3.3%→2.4%")
        self.assertEqual(figures["부채비율"], "50.0%→57.1%")
        self.assertIn("280명→285명 (+1.8%)", figures["국민연금 가입자 수"])
        self.assertEqual([f["id"] for f in insight.indicators(result())][:2], ["i1", "i2"])

    def test_events_and_confirmed_claims_get_ids(self):
        events, claims = insight.events_and_claims(result())
        self.assertEqual(events[0]["date"], "2026-10-28")
        self.assertEqual([c["id"] for c in claims], ["c1", "c2"])


class ValidateTest(unittest.TestCase):
    KNOWN = {"i1": "매출액 증감 (2024년→2025년) +10.0% (매출액 3,300.0억원)", "e1": "2026-10-28 영업(잠정)실적(공정공시)", "c1": "분기 중 보안 케어 서비스를 새로 선보였습니다."}

    def test_numbers_must_come_from_the_named_basis(self):
        raw = {"summary": "매출이 10.0% 늘었습니다.", "points": [
            {"kind": "change", "text": "매출액이 +10.0% 늘어 3,300.0억원이 됐습니다.", "ask": "", "basis": ["i1"]},
            {"kind": "opportunity", "text": "영업이익이 777억원으로 읽힙니다 보여줍니다.", "ask": "", "basis": ["i1"]},
            {"kind": "watch", "text": "근거 없이 쓴 이야기를 길게 적어 봅니다.", "ask": "", "basis": ["zz"]},
            {"kind": "change", "text": "분기 중 보안 케어 서비스가 나왔습니다.", "ask": "어떤 고객에게 먼저 소개하셨나요?", "basis": ["c1", "e1"]}]}
        summary, points, rejected = insight.validate(raw, self.KNOWN)
        self.assertEqual(summary, "매출이 10.0% 늘었습니다.")
        self.assertEqual([p["kind"] for p in points], ["change", "change"])
        self.assertEqual(sorted(r["reason"] for r in rejected), ["no_basis", "number_not_in_basis"])

    def test_a_summary_with_a_foreign_number_is_blanked(self):
        summary, _, rejected = insight.validate({"summary": "매출이 99.9% 늘었습니다.", "points": []}, self.KNOWN)
        self.assertEqual(summary, "")
        self.assertEqual(rejected[0]["reason"], "summary_number_not_in_inputs")


class BuildTest(unittest.IsolatedAsyncioTestCase):
    async def test_one_correction_then_the_valid_points_are_kept(self):
        usage = {"input_tokens": 1000, "output_tokens": 100}
        bad = {"summary": "요약입니다.", "points": [{"kind": "change", "text": "근거 없는 문장을 길게 적었습니다.", "ask": "", "basis": []}]}
        good = {"summary": "매출이 +10.0% 늘었습니다.", "points": [
            {"kind": "change", "text": "매출액이 +10.0% 늘었습니다.", "ask": "무엇이 가장 컸나요?", "basis": ["i1"]},
            {"kind": "watch", "text": "분기 중 새 서비스를 선보였습니다.", "ask": "", "basis": ["c1"]}]}
        call = AsyncMock(side_effect=[(bad, usage), (good, usage)])
        with patch.object(insight, "_call", call):
            data, used, stats = await insight.build(result(), model="m", key="k")
        self.assertEqual((len(data["points"]), stats["calls"], len(used)), (2, 2, 2))
        self.assertIn("수정_요청", call.await_args_list[1].args[0])
        self.assertTrue(data["indicators"])

    async def test_a_failed_call_gives_none_not_an_exception(self):
        with patch.object(insight, "_call", AsyncMock(side_effect=ValueError("incomplete"))):
            data, used, stats = await insight.build(result(), model="m", key="k")
        self.assertEqual((data, used), (None, []))
        self.assertIn("ValueError", stats["error"])

    async def test_nothing_to_read_skips_the_call(self):
        call = AsyncMock()
        with patch.object(insight, "_call", call):
            data, _, stats = await insight.build({"company": {}, "report": {}, "metrics": {}}, model="m", key="k")
        self.assertEqual((data, stats["skipped"], call.await_count), (None, "no_inputs", 0))


class PeersTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_candidate_stays_when_quoted_or_registered_and_never_otherwise(self):
        texts = {"dart-filing": "당사는 국내에서 마크애니와 소프트캠프 등과 경쟁하고 있습니다."}
        raw = {"industry": [
            {"name": "마크애니", "country": "한국", "reason": "같은 문서 보안 시장입니다.", "mentioned": True, "source_id": "dart-filing", "quote": "마크애니와 소프트캠프 등과 경쟁"},
            {"name": "가짜인용", "country": "한국", "reason": "r", "mentioned": True, "source_id": "dart-filing", "quote": "원문에 없는 구절입니다"},
            {"name": "등록회사", "country": "한국", "reason": "같은 업종입니다.", "mentioned": False, "source_id": "", "quote": ""},
            {"name": "Foreign Corp", "country": "미국", "reason": "r", "mentioned": False, "source_id": "", "quote": ""},
            {"name": "테스트", "country": "한국", "reason": "자기 자신", "mentioned": False, "source_id": "", "quote": ""}],
            "products": [{"group": "문서 보안", "peers": [{"name": "등록회사", "country": "한국", "reason": "중복", "mentioned": False, "source_id": "", "quote": ""}]}]}

        async def registry(name, client, key, index):
            return {"corp_code": "0001", "corp_name": "(주)등록회사", "listed": True, "ceo": "홍길동", "established": "20000101",
                    "homepage": "x.example", "induty_code": "58221"} if name == "등록회사" else None

        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder, "CORPCODE.xml")
            cache.write_text("<result></result>")
            with patch.object(peers, "_call", AsyncMock(return_value=(raw, {"input_tokens": 10, "output_tokens": 5}))), \
                 patch.object(peers, "registry_check", registry), patch.object(peers.dartplus, "PACE_SECONDS", 0), \
                 patch.object(peers, "_read_dart_index", return_value={"x": ()}):
                data, usage, stats = await peers.build(result(), texts, model="m", key="k", dart_key="d", cache_path=str(cache), target_code="58221")
        names = [p["name"] for p in data["industry"]]
        self.assertEqual(names, ["마크애니", "(주)등록회사"])
        mentioned = data["industry"][0]
        self.assertEqual((mentioned["evidence"], mentioned["source_id"]), ("공시 언급", "dart-filing"))
        registered = data["industry"][1]
        self.assertEqual((registered["evidence"], registered["industry_match"], registered["listed"]), ("공시 등록 법인 · 닮은 점은 AI 추정", "업종코드 일치", True))
        # the industry list and a product group answer different questions: the same company may be in both
        self.assertEqual([p["name"] for p in data["products"][0]["peers"]], ["(주)등록회사"])
        self.assertIn("Foreign Corp", stats["dropped"])
        self.assertIn("가짜인용", stats["dropped"])

    async def test_us_names_are_checked_against_the_sec_registrants_only(self):
        tickers = {"0": {"cik_str": 723125, "ticker": "MU", "title": "MICRON TECHNOLOGY INC"}, "1": {"cik_str": 1, "ticker": "AB", "title": "AB Corp"},
                   "2": {"cik_str": 2, "ticker": "AB2", "title": "AB Corporation"}}
        self.assertEqual((await peers.sec_check("Micron Technology, Inc.", None, tickers))["ticker"], "MU")
        self.assertIsNone(await peers.sec_check("AB", None, tickers))  # two registrants share the name: not decided
        self.assertIsNone(await peers.sec_check("Kioxia Corporation", None, tickers))

    def test_name_variants_cover_both_scripts_of_a_group_prefix(self):
        self.assertEqual(peers.name_variants("엘지이노텍 주식회사"), ["엘지이노텍", "LG이노텍"])
        self.assertEqual(peers.name_variants("SK쉴더스(주)"), ["SK쉴더스", "에스케이쉴더스"])
        self.assertEqual(peers.name_variants("(주)안랩"), ["안랩"])

    async def test_a_renamed_company_is_found_by_its_short_listed_name_only(self):
        class Client:
            async def get(self, url, params=None, headers=None):
                class R:
                    def raise_for_status(self): pass
                    def json(self): return {"status": "000", "corp_name": "이글루", "stock_code": "067920", "ceo_nm": "대표", "est_dt": "19990101", "hm_url": "x", "induty_code": "58222"}
                return R()
        def candidates(index, names):
            return {"이글루": [{"corp_code": "1", "corp_name": "이글루", "stock_code": "067920"}],
                    "에스케이쉴더스": [{"corp_code": "2", "corp_name": "에스케이쉴더스", "stock_code": ""}]}.get(names[0], [])
        with patch.object(peers, "_dart_candidates", candidates), patch.object(peers.dartplus, "PACE_SECONDS", 0):
            self.assertEqual((await peers.registry_check("주식회사 이글루코퍼레이션", Client(), "k", {}))["corp_name"], "이글루")
            self.assertEqual((await peers.registry_check("SK쉴더스", Client(), "k", {}))["corp_code"], "2")
            self.assertIsNone(await peers.registry_check("없는회사코리아", Client(), "k", {}))

    def test_industry_code_comparison(self):
        self.assertEqual(peers.industry_match("58221", "58221"), "업종코드 일치")
        self.assertEqual(peers.industry_match("58221", "58229"), "업종코드 앞 4자리 일치")
        self.assertEqual(peers.industry_match("58221", "26120"), "업종코드 다름")
        self.assertEqual(peers.industry_match("", "26120"), "")


class ModelTest(unittest.TestCase):
    GOV = {"as_of": "2026-06-30", "report": "반기보고서 (2026.06)",
           "holders": [{"name": "대주주(주)", "relation": "최대주주", "ratio": "20.07"}, {"name": "임원갑", "relation": "특수관계인", "ratio": "0.10"}],
           "executives": [{"name": "홍길동", "position": "대표이사", "registered": "사내이사", "fulltime": "상근", "duty": "경영 총괄"}],
           "investments": [{"name": "자회사(주)", "ratio": "100.0", "book_value": 5.238e10}],
           "audit": [{"period": "제78기\n(당기)", "auditor": "삼정회계법인", "opinion": "적정의견", "key_matter": "감가상각 검토"}]}

    def test_governance_and_stability_come_straight_from_the_filing_tables(self):
        model = designmodel.deterministic(result(dart_plus={"governance": self.GOV, "events": []}), None)
        governance = model["sections"]["governance"]
        self.assertEqual(governance["kv"][0][:2], ["최대주주", "대주주(주)"])
        self.assertEqual(governance["kv"][1][1], "20.17%")
        self.assertIn("임원 | 홍길동 · 대표이사 (사내이사 · 상근) — 경영 총괄", governance["list"])
        self.assertIn("출자 | 자회사(주) — 지분율 100.0%, 장부금액 523.8억원", governance["list"])
        checks = dict(model["sections"]["scale"]["checks"])
        self.assertEqual(checks["감사의견"], "적정의견 (삼정회계법인, 제78기)")
        self.assertEqual(checks["사업자 상태(국세청)"], "계속사업자 · 2026-11-17 조회")

    def test_a_row_without_an_opinion_is_not_shown_as_the_audit_opinion(self):
        gov = {**self.GOV, "audit": [{"period": "제27기 반기\n(당반기)", "auditor": "안진회계법인", "opinion": "", "key_matter": "해당사항 없음"}] + self.GOV["audit"]}
        checks = dict(designmodel.stability_checks(result(dart_plus={"governance": gov, "events": []})))
        self.assertEqual(checks["감사의견"], "적정의견 (삼정회계법인, 제78기)")
        self.assertEqual(checks["핵심감사사항"], "감가상각 검토")

    def test_merge_and_render_the_reading_and_the_peers(self):
        model = designmodel.deterministic(result(), None)
        reading = {"summary": "매출이 +10.0% 늘었습니다.", "indicators": insight.indicators(result()),
                   "points": [{"kind": "change", "text": "새 서비스를 선보였습니다.", "ask": "어떤 반응이 있었나요?", "basis": ["c1"]}]}
        similar = {"industry": [{"name": "마크애니", "country": "한국", "reason": "같은 시장입니다.", "evidence": "공시 언급", "listed": True, "industry_match": "업종코드 일치"}],
                   "products": [{"group": "문서 보안", "peers": [{"name": "소프트캠프", "country": "한국", "reason": "보안 제품입니다.", "evidence": "공시 등록 법인 확인"}]}]}
        designmodel.merge_insight(model, reading, similar)
        html = design.render(model)
        self.assertLess(html.index('id="identity"'), html.index('id="insight"'))
        self.assertLess(html.index('id="insight"'), html.index('id="business"') if 'id="business"' in html else len(html))
        for text in ("만나면 건넬 한마디", "건네볼 질문 · 어떤 반응이 있었나요?", "이 이야기가 기대는 정량지표", "같은 산업군", "같은 제품군 · 문서 보안", "업종코드 일치"):
            self.assertIn(text, html)


class CompanyMapTest(unittest.TestCase):
    def test_the_company_map_is_at_the_top_in_a_wide_and_a_narrow_layout(self):
        html = design.render(designmodel.deterministic(result(), None))
        self.assertEqual((html.count('class="wide"'), html.count('class="narrow"')), (1, 1))
        self.assertLess(html.index('class="company-map"'), html.index('id="insight"') if 'id="insight"' in html else html.index('id="identity"'))
        self.assertIn("@media(max-width:560px)", html)
        self.assertIn("문서 보안", html)

    def test_fewer_than_two_business_lines_draw_no_map(self):
        one = result()
        one["report"] = {**one["report"], "business_lines": one["report"]["business_lines"][:1]}
        self.assertNotIn("company-map", design.render(designmodel.deterministic(one, None)))


class FinanceProseTest(unittest.TestCase):
    def test_raw_amount_sentences_are_dropped_and_the_quarter_gets_its_own_table(self):
        r = result()
        r["metrics"]["interim"] = {"series": {"revenue": [2.9e11, 3.4e11], "operating_income": [1.8e10, 1.9e10]}, "periods": ["2025년 3분기", "2026년 3분기"], "source_id": "dart-key-interim"}
        r["report"]["sections"].append({"topic": "financial_position", "claims": [
            {"text": "분기보고서 주요계정상 매출액은 2025년 3분기 2,929,320,474,000원입니다.", "evidence": []},
            {"text": "연결 재무상태표상 자산 총계는 제 27 기 3분기말 3773836419000 KRW입니다.", "evidence": []},
            {"text": "회사는 완성차 수요에 영향을 받는다고 공시했습니다.", "evidence": []}]})
        model = designmodel.deterministic(r, None)
        texts = [p["text"] for p in model["sections"]["scale"].get("prose", [])]
        self.assertFalse(any("2,929,320,474,000" in t or "3773836419000" in t for t in texts))
        self.assertEqual(model["sections"]["scale"]["table_interim"]["years"], ["2025년 3분기", "2026년 3분기"])
        html = design.render(model)
        self.assertIn("분기 재무 요약", html)
        self.assertNotIn("3773836419000", html)


class CspTest(unittest.TestCase):
    def test_the_page_has_no_inline_script_the_report_csp_would_block(self):
        html = design.render(designmodel.deterministic(result(), None))
        self.assertNotIn("<script", html)
        self.assertIn("scroll-behavior:smooth", html)
        self.assertIn('href="#identity"', html)  # the table of contents still jumps by plain anchors


class DisclaimerTest(unittest.TestCase):
    def test_the_ai_notice_is_always_on_the_page_even_without_citations(self):
        html = design.render(designmodel.deterministic(result(), None))
        self.assertEqual(html.count("이 콘텐츠는 인공지능 기반 언어 모델을 사용하여 생성되었으며, 정보의 정확성이나 완전성이 보장되지 않을 수 있습니다."), 1)
        self.assertNotIn("Serper", html)
        self.assertNotIn("Firecrawl", html)


class PublishTest(unittest.TestCase):
    def test_the_responsive_page_is_published_beside_the_legacy_one_and_never_blocks_it(self):
        value = {**result(), "companyId": "00000000-0000-4000-8000-000000000003", "ir_materials": [], "logo": {},
                 "pipeline_revision": publication.PIPELINE_REVISION, "evidence_window": {"start": publication.evidence_start(publication.evidence_today()).isoformat()},
                 "insight_model": designmodel.deterministic(result(), None)}
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"DIGEST_PUBLIC_DIR": folder, "DIGEST_PUBLIC_BASE_URL": "https://example.test"}), \
             patch.object(publication, "assess", return_value={"passed": True, "reasons": []}), patch.object(publication, "current_policy", return_value=True):
            out = publication.publish_report(value)
            self.assertTrue(out["report_url"].endswith("_2026_q3.html") and out["insight_url"].endswith("_insight_2026_q3.html"))
            from urllib.parse import unquote
            page = Path(folder, unquote(out["insight_url"].removeprefix("https://example.test/")))
            # The typeface is linked from this server, not embedded, so the page stays small.
            self.assertTrue(page.is_file() and page.stat().st_size < 1_000_000)
            self.assertIn("/digest-assets/pretendard-", page.read_text(encoding="utf-8"))
            # the same file the server would hand out: right name pattern and the policy marker in the first KB
            body, media = publication.read_public_file("/" + unquote(out["insight_url"].removeprefix("https://example.test/")))
            self.assertTrue(media.startswith("text/html") and b"digest-policy" in body[:1024])
            with patch.object(design, "render", side_effect=RuntimeError("x")):
                again = publication.publish_report(value)
            self.assertTrue(again["report_is_deliverable"] and "insight_url" not in again)


class AddCostTest(unittest.TestCase):
    def test_a_stage_is_added_to_the_total(self):
        r = {"cost": {"estimated_total_usd": 0.02, "stages": {}}}
        usd = report.add_cost(r, "insight_reading", "m", [{"input_tokens": 100000, "output_tokens": 10000}])
        self.assertAlmostEqual(usd, 100000 * .10e-6 + 10000 * .50e-6, places=7)
        self.assertAlmostEqual(r["cost"]["estimated_total_usd"], 0.02 + usd, places=7)


if __name__ == "__main__":
    unittest.main()
