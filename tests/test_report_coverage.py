import asyncio
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from digest import coverage, publication, report as pipeline
from digest.quality import assess
from test_quality import substantial_report


def official_product_pages():
    return [
        {"source_id": "catia", "kind": "official_website",
         "page_url": "https://company.example/products/dassault/CATIA",
         "title": "CATIA", "text": "CATIA 설계 제품군을 제공하고 지원합니다."},
        {"source_id": "enovia", "kind": "official_website",
         "page_url": "https://company.example/products/dassault/ENOVIA",
         "title": "ENOVIA", "text": "ENOVIA 제품 데이터 관리 제품군입니다."},
    ]


def generated_report(*, headline="다쏘시스템 제품을 공급합니다.", key_points=None,
                     card_keywords=("CATIA", "ENOVIA"), overview=None):
    overview = overview or "다쏘시스템 제품을 공급·구축하고 기술 지원을 합니다."
    return {
        "headline": {"text": headline, "evidence": []},
        "key_points": key_points or [{"text": "CATIA와 ENOVIA를 함께 제공합니다.", "evidence": []}],
        "sections": [{"topic": "company_overview", "claims": [{"text": overview, "evidence": []}]}],
        "business_lines": [{"name": "다쏘시스템 솔루션", "text": "설계·PLM 제품 공급과 구축", 
                            "keywords": list(card_keywords), "evidence": []}],
    }


class CoverageTest(unittest.TestCase):
    def test_main_product_names_are_required_in_first_screen_summary(self):
        report = generated_report(
            headline="다쏘시스템 제품을 공급합니다.",
            key_points=[{"text": "CATIA와 ENOVIA를 함께 제공합니다."}],
        )
        result = coverage.check(report, official_product_pages(), {})
        self.assertTrue(result["passed"])

        report["key_points"] = [{"text": "제품 설계와 운영을 지원합니다."}]
        result = coverage.check(report, official_product_pages(), {})
        self.assertFalse(result["passed"])
        self.assertEqual(result["missing_summary_lines"], ["CATIA", "ENOVIA"])

    def test_main_product_names_are_required_in_business_cards(self):
        report = generated_report(
            headline="CATIA와 ENOVIA 제품을 공급합니다.",
            key_points=[{"text": "CATIA와 ENOVIA 설계·PLM 제품군입니다."}],
            card_keywords=("CATIA",),
        )
        result = coverage.check(report, official_product_pages(), {})
        self.assertFalse(result["passed"])
        self.assertEqual(result.get("missing_business_lines", result.get("missing_main_lines")), ["ENOVIA"])

    def test_disclosed_revenue_mix_orders_cards_before_company_fronted_order(self):
        sources = official_product_pages() + [{
            "source_id": "filing-mix", "kind": "financial_statement",
            "page_url": "https://company.example/filing/2025",
            "report_year": 2025, "text": "제품별 매출 비중\nENOVIA 70%\nCATIA 30%",
        }]
        report = generated_report(card_keywords=("CATIA", "ENOVIA"))
        result = coverage.check(report, sources, {})
        self.assertFalse(result["passed"])
        self.assertEqual(result["ordering_basis"], "filing_revenue_then_official_page_order")
        self.assertEqual(result["business_line_order"], ["CATIA", "ENOVIA"])
        self.assertEqual(result["expected_business_line_order"], ["ENOVIA", "CATIA"])
        self.assertIn("사업 카드를", coverage.retry_instruction(result))

        report["business_lines"][0]["keywords"] = ["ENOVIA", "CATIA"]
        result = coverage.check(report, sources, {})
        self.assertTrue(result["passed"])

    def test_official_page_order_is_used_when_no_revenue_mix_is_disclosed(self):
        sources = official_product_pages()
        sources[0]["text"] = "CATIA " * 10
        sources[1]["text"] = "ENOVIA " + ("제품 정보 " * 50)
        report = generated_report(card_keywords=("ENOVIA", "CATIA"))
        result = coverage.check(report, sources, {})
        self.assertFalse(result["passed"])
        self.assertEqual(result["ordering_basis"], "official_page_order")
        self.assertEqual(result["expected_business_line_order"], ["CATIA", "ENOVIA"])

    def test_sibling_product_completion_is_visible_in_the_rendered_card(self):
        report = generated_report(card_keywords=("CATIA",))
        completed, added = coverage.complete_lines(report, official_product_pages())
        self.assertEqual(added, ["ENOVIA"])
        value = {"company": {"name": "테스트기업"}, "report": completed,
                 "sources": official_product_pages()}
        page = publication.render_report(value)
        self.assertIn("CATIA · ENOVIA", page)
        self.assertTrue(coverage.check(completed, official_product_pages(), {})["passed"])

    def test_industry_led_definition_reaches_quality_rejection(self):
        sources = official_product_pages()
        report = generated_report(
            headline="시스템 소프트웨어 개발업을 영위합니다.",
            overview="시스템 소프트웨어 개발업을 영위합니다.",
        )
        rules = coverage.check(report, sources, {"ksicName": "시스템 소프트웨어 개발업"})
        self.assertTrue(rules["industry_led_definition"])
        self.assertFalse(rules["passed"])

        value = substantial_report()
        value["company"] = {"name": "테스트기업"}
        value["report"]["method"] = "generated"
        value["report_rules"] = rules
        verdict = assess(value)
        self.assertFalse(verdict["passed"])
        self.assertIn("mandatory_report_rules", verdict["reasons"])

    def test_missing_product_evidence_is_recorded_as_unknown_without_failing(self):
        # Nothing can be fixed when no required product names exist, so it must neither fail nor retry.
        result = coverage.check(generated_report(), [], {"name": "테스트기업"})
        self.assertTrue(result["passed"])
        self.assertEqual(result["evidence_status"], "unknown")
        self.assertTrue(result["coverage_unknown"])
        self.assertEqual(coverage.retry_instruction(result), "")

    def test_unknown_coverage_still_fails_on_other_actionable_violations(self):
        report = generated_report(headline="시스템 소프트웨어 개발업을 영위합니다.",
                                  overview="시스템 소프트웨어 개발업을 영위합니다.")
        result = coverage.check(report, [], {"ksicName": "시스템 소프트웨어 개발업"})
        self.assertTrue(result["coverage_unknown"])
        self.assertTrue(result["industry_led_definition"])
        self.assertFalse(result["passed"])

    def test_required_rules_are_given_to_the_first_synthesis(self):
        text = coverage.required_instruction(official_product_pages(), {"name": "테스트기업"})
        self.assertIn("CATIA", text)
        self.assertIn("ENOVIA", text)
        self.assertIn("headline 또는 key_points", text)
        self.assertIn("business_lines", text)
        # Without product evidence there is nothing to name, but the definition rule remains.
        text = coverage.required_instruction([], {"name": "테스트기업"})
        self.assertNotIn("필수 제품군", text)
        self.assertIn("등록 업종", text)

    def test_one_corrective_synthesis_records_attempt_and_result(self):
        sources = official_product_pages()
        first = generated_report(key_points=[{"text": "제품 설계와 운영을 지원합니다."}])
        second = generated_report(key_points=[{"text": "CATIA와 ENOVIA를 함께 제공합니다."}])
        for draft in (first, second):
            draft.update(status="ok", model="fixture", usage={})
            draft["sections"][0]["claims"][0]["evidence"] = [
                {"source_url": sources[0]["page_url"], "quote": sources[0]["text"]}]

        async def build(evidence_dir):
            company = {"name": "테스트기업", "homepage": "https://company.example",
                       "industry": "시스템 소프트웨어 개발업", "mainProducts": "CATIA·ENOVIA"}
            collected = {"sources": sources, "ir_materials": [], "logo": None,
                         "gaps": [], "metrics": {}, "documents": []}
            with patch.dict(os.environ, {"DIGEST_EVIDENCE_DIR": evidence_dir}), \
                 patch.object(pipeline, "fetch_company", AsyncMock(return_value=company)), \
                 patch.object(pipeline, "collect", AsyncMock(return_value=collected)), \
                 patch.object(pipeline, "load_articles", return_value=[]), \
                 patch.object(pipeline, "load_cached_sources", return_value=([], {})), \
                 patch.object(pipeline, "analyze_domains", AsyncMock(return_value={})), \
                 patch.object(pipeline, "write_report", AsyncMock(side_effect=[first, second])) as write:
                result = await pipeline.build_report("account", "company", 2025, 3, {})
                self.assertEqual(write.await_count, 2)
                return result

        with tempfile.TemporaryDirectory() as evidence_dir:
            result = asyncio.run(build(evidence_dir))
        self.assertTrue(result["report_rules"]["retry_attempted"])
        self.assertEqual(result["report_rules"]["retry_result"], "generated")
        self.assertTrue(result["report_rules"]["retried"])

    def build_with(self, drafts, sources):
        async def build(evidence_dir):
            company = {"name": "테스트기업", "homepage": "https://company.example",
                       "industry": "시스템 소프트웨어 개발업", "mainProducts": "CATIA·ENOVIA"}
            collected = {"sources": sources, "ir_materials": [], "logo": None,
                         "gaps": [], "metrics": {}, "documents": []}
            with patch.dict(os.environ, {"DIGEST_EVIDENCE_DIR": evidence_dir}), \
                 patch.object(pipeline, "fetch_company", AsyncMock(return_value=company)), \
                 patch.object(pipeline, "collect", AsyncMock(return_value=collected)), \
                 patch.object(pipeline, "load_articles", return_value=[]), \
                 patch.object(pipeline, "load_cached_sources", return_value=([], {})), \
                 patch.object(pipeline, "analyze_domains", AsyncMock(return_value={})), \
                 patch.object(pipeline, "write_report", AsyncMock(side_effect=drafts)) as write:
                result = await pipeline.build_report("account", "company", 2025, 3, {})
                return result, write

        with tempfile.TemporaryDirectory() as evidence_dir:
            return asyncio.run(build(evidence_dir))

    def test_unknown_coverage_is_generated_once_with_no_retry(self):
        # An official page without a product-name path: no required names can be established.
        about = [{"source_id": "about", "kind": "official_website",
                  "page_url": "https://company.example/about", "title": "회사 소개",
                  "text": "회사 소개 페이지입니다. 사업 내용을 안내합니다."}]
        draft = generated_report()
        draft.update(status="ok", model="fixture", usage={})
        draft["sections"][0]["claims"][0]["evidence"] = [
            {"source_url": about[0]["page_url"], "quote": about[0]["text"]}]
        result, write = self.build_with([draft], about)
        self.assertEqual(write.await_count, 1)
        self.assertFalse(result["report_rules"]["retry_attempted"])
        self.assertEqual(result["report_rules"]["retry_result"], "not_needed")
        self.assertTrue(result["report_rules"]["coverage_unknown"])
        self.assertTrue(result["report_rules"]["passed"])

    def test_first_synthesis_carries_required_names_so_a_passing_draft_needs_no_retry(self):
        sources = official_product_pages()
        draft = generated_report()
        draft.update(status="ok", model="fixture", usage={})
        draft["sections"][0]["claims"][0]["evidence"] = [
            {"source_url": sources[0]["page_url"], "quote": sources[0]["text"]}]
        result, write = self.build_with([draft], sources)
        self.assertEqual(write.await_count, 1)
        rules = write.await_args.kwargs["required_rules"]
        self.assertIn("CATIA", rules)
        self.assertIn("ENOVIA", rules)
        self.assertFalse(result["report_rules"]["retry_attempted"])


if __name__ == "__main__":
    unittest.main()
