"""IR discovery when the managed site collector replaces our own crawl."""
import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from digest import browser, documents, sources


class KindAndPeriodTest(unittest.TestCase):
    def test_spaced_filing_names_are_ir(self):
        for title in ("1분기 보고서", "반기 보고서", "사업 보고서", "3분기 실적 발표", "기업 설명회 자료", "분기보고서"):
            self.assertEqual("issuer_ir_pdf", documents.document_kind(title, "https://x.example/a.pdf"), title)
        self.assertEqual("product_document", documents.document_kind("제품 카탈로그", "https://x.example/a.pdf"))

    def test_period_comes_from_the_stated_range_not_the_upload_date(self):
        cover = "분 기 보 고 서 (제 53 기) 사업연도 2025년 01월 01일 부터 2025년 09월 30일 까지 금융위원회 귀중"
        self.assertEqual((2025, 3), sources.document_period_text(cover))
        self.assertEqual((2025, 4), sources.document_period_text("사업연도 2025.01.01 ~ 2025.12.31"))
        self.assertEqual((2026, 3), sources.document_period_text("2026년 3분기 실적발표"))
        self.assertEqual((None, None), sources.document_period_text("2025년 11월 20일 게시"))
        self.assertEqual((None, None), sources.document_period_text("2025.01.01 ~ 2025.08.15 이벤트"))


class ProbeTest(unittest.TestCase):
    def test_managed_site_still_gets_ir_pages_from_the_ir_map(self):
        managed = {"status": "ok", "pages": [{"url": "https://www.example.co.kr/", "title": "home",
                                              "text": "회사 소개 " * 20, "links": []}]}
        calls = []

        async def discover(url, *, force=False, search=None):
            calls.append(search)
            calls.append(force)
            return [{"url": "https://www.example.co.kr/en/invest/ir", "text": "IR"},
                    {"url": "https://www.example.co.kr/ru/invest/ir", "text": "IR"},
                    {"url": "https://www.example.co.kr/es/invest/ir", "text": "IR"},
                    {"url": "https://www.example.co.kr/zh/invest/ir", "text": "IR"},
                    {"url": "https://www.example.co.kr/ko/invest/ir", "text": "IR"},
                    {"url": "https://www.example.co.kr/ko/blog/1", "text": "blog"},
                    {"url": "https://other.example/ir", "text": "IR"}]

        visited = []

        class Web:
            def __init__(self, client): self.robots = {}

            async def fetch(self, url, site=None):
                visited.append(url)
                html = (b"<html><body><a href='/ko/invest/ir/reports'>reports</a><a href='/ko/news'>news</a>"
                        b"<p>" + "투자 정보 ".encode() * 40 + b"</p></body></html>")
                return url, 200, {"content-type": "text/html"}, html

        result = {"sources": [], "ir_materials": [], "logo": None, "gaps": [], "_logo_managed_separately": True}
        with patch.object(browser, "collect_company_site", AsyncMock(return_value=managed)), \
                patch.object(browser, "discover_urls", side_effect=discover), \
                patch.object(browser, "render_page", AsyncMock(side_effect=ValueError("no browser"))), \
                patch.object(sources, "OfficialWeb", Web):
            asyncio.run(sources.collect_website({"name": "예시", "homepage": "www.example.co.kr"}, result))
        self.assertEqual(["IR", True], calls)
        self.assertEqual("https://www.example.co.kr/ko/invest/ir", result["ir_probe"]["pages"][0])
        self.assertEqual(4, len(result["ir_probe"]["pages"]))
        self.assertIn("https://www.example.co.kr/ko/invest/ir/reports", visited)
        self.assertNotIn("https://www.example.co.kr/ko/news", visited)
        self.assertNotIn("https://www.example.co.kr/ko/blog/1", visited)

    def test_probe_also_runs_when_the_home_page_is_still_fetched(self):
        managed = {"status": "ok", "pages": [{"url": "https://www.example.co.kr/about", "title": "about",
                                              "text": "회사 소개 " * 20, "links": []}]}
        calls, visited = [], []

        async def discover(url, *, force=False, search=None):
            calls.append(search)
            return [{"url": "https://www.example.co.kr/ko/invest/ir", "text": "IR"}]

        class Web:
            def __init__(self, client): self.robots = {}

            async def fetch(self, url, site=None):
                visited.append(url)
                return url, 200, {"content-type": "text/html"}, b"<html><body><p>" + "소개 ".encode() * 60 + b"</p></body></html>"

        result = {"sources": [], "ir_materials": [], "logo": None, "gaps": [], "_logo_managed_separately": True}
        with patch.object(browser, "collect_company_site", AsyncMock(return_value=managed)), \
                patch.object(browser, "discover_urls", side_effect=discover), \
                patch.object(browser, "render_page", AsyncMock(side_effect=ValueError("no browser"))), \
                patch.object(sources, "OfficialWeb", Web):
            asyncio.run(sources.collect_website({"name": "예시", "homepage": "www.example.co.kr"}, result))
        self.assertEqual(["IR"], calls)
        self.assertIn("https://www.example.co.kr", [u.rstrip("/") for u in visited])
        self.assertIn("https://www.example.co.kr/ko/invest/ir", visited)


class ThreeYearTest(unittest.TestCase):
    def test_filings_within_three_years_stay_despite_history_years(self):
        from datetime import date
        from digest import freshness
        reference = date(2026, 11, 18)
        history = {"pages": [{"text": "1978년 설립. 2025년 01월 01일 부터 2025년 09월 30일 까지"}]}
        docs = [{"document_kind": "issuer_ir_pdf", "report_year": 2025, **history},
                {"document_kind": "issuer_ir_pdf", "report_year": 2023, **history},
                {"document_kind": "product_document", "report_year": 2025, **history}]
        kept = freshness.recent_documents(docs, reference)
        self.assertEqual([("issuer_ir_pdf", 2025)], [(d["document_kind"], d["report_year"]) for d in kept])


if __name__ == "__main__":
    unittest.main()
