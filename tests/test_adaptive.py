import asyncio
from io import BytesIO
import json
import os
import re
import unittest
from unittest.mock import patch
import zipfile

from digest import budget, metrics, profile, publication, report, sources
from test_publication import example

# OpenDART fnlttSinglAcnt rows as returned for an annual report (11011).
ANNUAL = [
    {"fs_div": "OFS", "sj_div": "IS", "account_nm": "매출액", "thstrm_amount": "9", "frmtrm_amount": "8", "bfefrmtrm_amount": "7"},
    {"fs_div": "CFS", "sj_div": "IS", "account_nm": "매출액", "thstrm_amount": "13,472,225,245", "frmtrm_amount": "13,252,818,490", "bfefrmtrm_amount": "12,723,597,799", "currency": "KRW"},
    {"fs_div": "CFS", "sj_div": "IS", "account_nm": "영업이익(손실)", "thstrm_amount": "-467,377,554", "frmtrm_amount": "5,074,253,584", "bfefrmtrm_amount": "6,433,406,838", "currency": "KRW"},
    {"fs_div": "CFS", "sj_div": "IS", "account_nm": "당기순이익(손실)", "thstrm_amount": "5,703,045,689", "frmtrm_amount": "5,990,121,681", "bfefrmtrm_amount": "-", "currency": "KRW"},
    {"fs_div": "CFS", "sj_div": "BS", "account_nm": "부채총계", "thstrm_amount": "2,363,447,599", "frmtrm_amount": "5,636,736,100", "bfefrmtrm_amount": "7,659,685,485", "currency": "KRW"},
    {"fs_div": "CFS", "sj_div": "BS", "account_nm": "자본총계", "thstrm_amount": "69,715,491,197", "frmtrm_amount": "64,022,017,860", "bfefrmtrm_amount": "33,365,599,424", "currency": "KRW"}]
HALF = [
    {"fs_div": "OFS", "sj_div": "IS", "account_nm": "매출액", "thstrm_amount": "2,862,388,220", "thstrm_add_amount": "6,300,863,942", "frmtrm_amount": "3,017,899,225", "frmtrm_add_amount": "5,849,856,032"},
    {"fs_div": "OFS", "sj_div": "BS", "account_nm": "자산총계", "thstrm_amount": "74,625,610,455", "frmtrm_amount": "72,078,938,796"}]


def collected_metrics():
    annual = metrics.key_accounts(ANNUAL, "11011", 2025)
    annual.update(source_id="dart-key-annual", url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=1", report="사업보고서 (2025.12)")
    interim = metrics.key_accounts(HALF, "11012", 2026)
    interim.update(source_id="dart-key-interim", url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=2", report="반기보고서 (2026.06)")
    return {"annual": annual, "interim": interim}


class FinancialRoutingTest(unittest.IsolatedAsyncioTestCase):
    async def test_balance_sheet_accounts_trigger_financial_analysis(self):
        from unittest.mock import AsyncMock
        for label in ("자산총계", "부채총계", "자본총계"):
            collected = {"sources": [{"source_id": "s1", "kind": "financial_statement", "text": label + " 100원"}]}
            with self.subTest(label=label), patch.object(report, "write_report", AsyncMock(return_value={"status": "ok", "sections": []})) as write:
                stages = await report.analyze_domains({"name": "회사"}, collected, 2025, 4, {})
            self.assertIn("financial", stages)
            self.assertEqual({c.kwargs["stage"] for c in write.await_args_list}, {"business", "financial"})


class MetricsTest(unittest.TestCase):
    def test_balance_sheet_fallback_uses_exact_source_accounts_only(self):
        blocks = collected_metrics()
        annual = blocks['annual']
        source = {'source_id': annual['source_id'], 'page_url': annual['url'], 'kind': 'financial_statement',
                  'text': metrics.source_text(annual, annual['report']), 'report_year': 2025, 'report_quarter': 4}
        source = report.recent_source(source, report.evidence_today())
        final = {'status': 'ok', 'sections': []}
        result = report.include_financial_facts(final, {'metrics': blocks, 'sources': [source]}, 2025, 4)
        claims = result['sections'][0]['claims']
        self.assertEqual(result['financial_fallback'], 'source_accounts')
        self.assertEqual(len(claims), 2)
        self.assertIn('2025년 부채총계는 2,363,447,599원', claims[0]['text'])
        self.assertIn('연결 재무제표', claims[0]['evidence'][0]['quote'])
        self.assertTrue(all(c['evidence'][0]['quote'] in report.clean(source['text'], 50000) for c in claims))
        altered = {**annual, 'raw': {**annual['raw'], 'liabilities': ['7', '8', '999']}}
        bad = report.include_financial_facts(final, {'metrics': {'annual': altered}, 'sources': [source]}, 2025, 4)
        self.assertEqual(len(bad['sections'][0]['claims']), 1)
        self.assertIn('자본총계', bad['sections'][0]['claims'][0]['text'])
        self.assertEqual(report.include_financial_facts(result, {'metrics': blocks, 'sources': [source]}, 2025, 4), result)

    def test_consolidated_rows_win_and_text_keeps_dart_notation(self):
        block = metrics.key_accounts(ANNUAL, "11011", 2025)
        self.assertEqual(block["basis"], "CFS")
        self.assertEqual(block["periods"], ["2023년", "2024년", "2025년"])
        self.assertEqual(block["series"]["operating_income"], [6433406838, 5074253584, -467377554])
        self.assertEqual(block["series"]["net_income"], [None, 5990121681, 5703045689])
        text = metrics.source_text(block, "사업보고서 (2025.12)")
        self.assertIn("매출액 2025년: 13,472,225,245원", text)
        self.assertNotIn("당기순이익 2023년", text)

    def test_interim_uses_cumulative_income_and_skips_balance_sheet(self):
        block = metrics.key_accounts(HALF, "11012", 2026)
        self.assertEqual(block["periods"], ["2025년 상반기", "2026년 상반기"])
        self.assertEqual(block["series"], {"revenue": [5849856032, 6300863942]})
        first = metrics.key_accounts([{**HALF[0], "thstrm_add_amount": None}], "11013", 2026)
        self.assertEqual(first["series"]["revenue"], [3017899225, 2862388220])

    def test_chart_values_are_the_cited_amounts_scaled(self):
        visuals = metrics.charts(collected_metrics())
        revenue = next(c for c in visuals["charts"] if c["id"] == "revenue")
        self.assertEqual(revenue["unit"], "억원")
        self.assertEqual(revenue["series"][0]["values"], [round(v / 1e8, 1) for v in (12723597799, 13252818490, 13472225245)])
        profit = next(c for c in visuals["charts"] if c["id"] == "profit")
        self.assertEqual(profit["series"][0]["values"][-1], -4.7)
        tiles = {t["label"]: t for t in visuals["tiles"]}
        self.assertFalse(tiles["매출액 (2025년)"]["computed"])
        self.assertEqual(tiles["영업이익률 (2025년)"]["value"], "-3.5%")
        self.assertTrue(tiles["영업이익률 (2025년)"]["computed"])
        self.assertEqual(tiles["매출 증감 (2026년 상반기 누적)"]["value"], "+7.7%")
        self.assertEqual(tiles["매출 증감 (2026년 상반기 누적)"]["note"], "전년 동기 대비")
        self.assertEqual(metrics.series_count(collected_metrics()), 6)


AUDIT = """<DOCUMENT><TABLE><TR><TD>재 무 상 태 표</TD></TR><TR><TD>테스트 주식회사</TD><TD>(단위 : 천원)</TD></TR></TABLE>
<TABLE><TR><TD>과 목</TD><TD>주석</TD><TD>제 9 (당) 기</TD><TD>제 8 (전) 기</TD></TR>
<TR><TD>현금및현금성자산</TD><TD>4,5,6</TD><TD>1,000</TD><TD>900</TD></TR>
<TR><TD>자 산 총 계</TD><TD></TD><TD>12,345</TD><TD>11,000</TD></TR>
<TR><TD>부채총계</TD><TD>7</TD><TD>2,345</TD><TD>3,000</TD></TR></TABLE>
<TABLE><TR><TD>포 괄 손 익 계 산 서</TD></TR><TR><TD>(단위 : 천원)</TD></TR></TABLE>
<TABLE><TR><TD>Ⅰ. 매출액</TD><TD>20</TD><TD>5,000</TD><TD>4,000</TD></TR>
<TR><TD>Ⅱ. 매출원가(주석17)</TD><TD>3</TD><TD>4,000</TD><TD>3,000</TD></TR>
<TR><TD>Ⅲ. 영업이익(손실)</TD><TD></TD><TD>(120)</TD><TD>300</TD></TR>
<TR><TD>당기순손실</TD><TD></TD><TD>80</TD><TD>(10)</TD></TR></TABLE>
<TABLE><TR><TD>자 본 변 동 표</TD><TD>(단위 : 원)</TD></TR><TR><TD>과 목</TD><TD>당 기</TD><TD>전 기</TD></TR>
<TR><TD>영업수익(주석5)</TD><TD>9,999</TD><TD>8,888</TD></TR>
<TR><TD>자본총계(주석9)</TD><TD>700</TD><TD>600</TD></TR></TABLE></DOCUMENT>"""


class AuditStatementTest(unittest.TestCase):
    def test_audit_tables_read_unit_sign_and_skip_note_column(self):
        block = metrics.audit_accounts(AUDIT.encode())
        self.assertEqual(block["unit_label"], "천원")
        self.assertEqual(block["series"]["assets"], [11000000, 12345000])
        self.assertEqual(block["series"]["revenue"], [4000000, 5000000])
        self.assertEqual(block["series"]["operating_income"], [300000, -120000])
        self.assertEqual(block["series"]["net_income"], [10000, -80000])
        self.assertEqual(block["raw"]["assets"], ["11,000", "12,345"])
        # A header without 주석 resets the note column; captions drop "(주석…)"; units are per table.
        self.assertEqual(block["series"]["equity"], [600, 700])
        self.assertEqual(block["units"]["equity"], "원")
        block.update(periods=["2024년", "2025년"])
        self.assertIn("자산총계 2025년: 12,345천원", metrics.source_text(block, "감사보고서 (2025.12)"))
        self.assertIsNone(metrics.audit_accounts("<DOCUMENT><TABLE><TR><TD>주석</TD></TR></TABLE></DOCUMENT>".encode()))


class ProfileTest(unittest.TestCase):
    def test_size_character_and_volume(self):
        snippets = [{"kind": "stored_news", "text": "기사 제목과 요약" * 12}] * 10
        self.assertEqual(profile.data_profile({}, snippets, {})["volume"], "rich")
        self.assertEqual(profile.data_profile({}, [{"kind": "stored_news", "text": "짧은 글"}] * 20, {})["volume"], "sparse")
        news = [{"kind": "stored_news", "text": "기사 본문" * 60}] * 3
        small = profile.data_profile({"employeeCount": "85명", "companySize": "중견기업"}, news, {})
        self.assertEqual((small["size_tier"], small["data_mode"], small["volume"]), ("small", "qualitative", "sparse"))
        large = profile.data_profile({"employeeCount": "1,871"}, news * 4, {})
        self.assertEqual((large["size_tier"], large["size_basis"], large["volume"]), ("large", ["employees"], "rich"))
        listed = profile.data_profile({}, [], collected_metrics())
        self.assertEqual((listed["size_tier"], listed["data_mode"], listed["volume"]), ("small", "quantitative", "rich"))
        with patch.dict(os.environ, {"DIGEST_LARGE_REVENUE_KRW": "10000000000"}):
            self.assertEqual(profile.data_profile({}, [], collected_metrics())["size_basis"], ["revenue"])
        self.assertEqual(profile.data_profile({"companySize": "대기업"}, [], {})["size_tier"], "large")


class BudgetTest(unittest.TestCase):
    def test_source_cap_shrinks_with_spend_and_band_is_reported(self):
        plan = budget.Budget()
        self.assertEqual((plan.target_krw, plan.band_krw), (150, (135.0, 165.0)))
        first = plan.source_chars(5, 38000)
        plan.charge({"input_tokens": 300000, "output_tokens": 8000})
        self.assertLess(plan.source_chars(4, 30000), first)
        plan.charge({"input_tokens": 900000})
        self.assertEqual(plan.source_chars(1, 12000), budget.MIN_SOURCE_CHARS)
        self.assertFalse(plan.can_research(20000, 2))
        self.assertTrue(budget.Budget().can_research(20000, 2))
        summary = plan.summary(.12)
        self.assertTrue(summary["within_band"])
        self.assertEqual(summary["estimated_total_krw"], 159.0)
        self.assertEqual(plan.summary(.05)["under_band_reason"], "all_available_evidence_used")
        self.assertTrue(plan.summary(.2)["over_band"])

    def test_exchange_rate_and_target_are_settings(self):
        with patch.dict(os.environ, {"DIGEST_USD_KRW": "1400", "DIGEST_COST_TARGET_KRW": "200"}):
            plan = budget.Budget()
        self.assertEqual(plan.summary(.1)["estimated_total_krw"], 140.0)
        self.assertEqual(plan.band_krw, (180.0, 220.0))


class SummaryValidationTest(unittest.TestCase):
    def test_financial_claim_requires_each_mentioned_concept_in_its_quotes(self):
        source = {"source_id": "liabilities", "page_url": "https://example.org/filing", "kind": "financial_statement",
                  "text": "부채총계 2025년: 18,188,589,873원"}
        quote = {"source_id": "liabilities", "quote": source["text"]}
        unsupported = {"text": "자산과 자본과 함께 부채가 증가했습니다.", "evidence": [quote]}
        supported = {"text": "부채총계는 18,188,589,873원입니다.", "evidence": [quote]}
        self.assertIsNone(report.validate_claim(unsupported, "financial_position", {"liabilities": source}, 2025, 4))
        self.assertIsNotNone(report.validate_claim(supported, "financial_position", {"liabilities": source}, 2025, 4))
        # First-screen summaries use topic=None, but financial evidence still
        # must cover every financial account named in the claim.
        self.assertIsNone(report.validate_claim(unsupported, None, {"liabilities": source}, 2025, 4))
        self.assertIsNotNone(report.validate_claim(supported, None, {"liabilities": source}, 2025, 4))

    def test_first_screen_items_need_quotes_numbers_and_length(self):
        source = {"source_id": "s1", "page_url": "https://example.org/a", "kind": "official_website",
                  "text": "테스트기업은 금융권 문서 보안 솔루션을 2025년부터 공급하고 있습니다."}
        quote = {"source_id": "s1", "quote": "금융권 문서 보안 솔루션을 2025년부터 공급"}
        value = {"sections": [], "headline": {"text": "금융권 문서 보안 솔루션을 2025년부터 공급하는 회사입니다.", "evidence": [quote]},
                 "key_points": [{"text": "2026년부터 공급했습니다.", "evidence": [quote]},
                                {"text": "가" * 141, "evidence": [quote]},
                                {"text": "금융권이 주요 고객입니다.", "evidence": [quote]}],
                 "insights": [{"text": "보안 규제 변화가 대화 주제가 될 수 있습니다.", "evidence": []}],
                 "business_lines": [{"name": "문서 보안", "text": "금융권에 문서 보안 솔루션을 공급합니다.", "evidence": [quote]},
                                    {"name": "문서 보안 솔루션과 뷰어 사업부문 전체 묶음", "text": "이름이 너무 깁니다.", "evidence": [quote]},
                                    {"name": "뷰어", "text": "2020년부터 공급합니다.", "evidence": [quote]}]}
        result = report.validate_report(value, [source], 2026, 3)
        self.assertEqual(result["headline"]["text"], value["headline"]["text"])
        self.assertEqual([p["text"] for p in result["key_points"]], ["금융권이 주요 고객입니다."])
        self.assertEqual(result["insights"], [])
        self.assertEqual([(l["name"], l["text"]) for l in result["business_lines"]], [("문서 보안", "금융권에 문서 보안 솔루션을 공급합니다.")])
        self.assertEqual(result["rejected_claims"], 5)
        self.assertEqual([(r["field"], r["reason"]) for r in result["summary_rejections"]], [
            ("key_points", "unsupported_quote_or_number"), ("key_points", "too_long"), ("insights", "unsupported_quote_or_number"),
            ("business_lines", "name_missing_or_too_long"), ("business_lines", "unsupported_quote_or_number")])
        self.assertNotIn("headline", report.validate_report({"sections": []}, [source], 2026, 3))
        schema = report.report_schema(synthesis=True)
        self.assertEqual(schema["required"], ["sections", "headline", "key_points", "insights", "business_lines"])
        self.assertNotIn("headline", report.report_schema()["properties"])


    def test_line_keywords_are_names_spelled_in_cited_sources(self):
        source = {"source_id": "s1", "page_url": "https://example.org/a", "kind": "official_website",
                  "text": "문서 보안 사업은 SecuDoc과 DocViewer Pro를 금융권에 공급합니다."}
        quote = {"source_id": "s1", "quote": "SecuDoc과 DocViewer Pro를 금융권에 공급"}
        line = {"name": "문서 보안", "text": "금융권에 문서 보안 제품을 공급합니다.", "evidence": [quote],
                "keywords": ["SecuDoc", "secudoc", "문서 보안", "AI 보안 플랫폼", "docviewer pro", "가" * 21]}
        result = report.validate_report({"sections": [], "headline": {"text": "금융권에 공급합니다.", "evidence": [quote]},
                                         "key_points": [], "insights": [], "business_lines": [line]}, [source], 2026, 3)
        self.assertEqual(result["business_lines"][0]["keywords"], ["SecuDoc", "docviewer pro"])
        schema = report.report_schema(synthesis=True)["properties"]["business_lines"]["items"]
        self.assertIn("keywords", schema["required"])


def adaptive(mode, volume):
    value = example()
    value["data_profile"] = {"size_tier": "small", "data_mode": mode, "volume": volume}
    claim = value["report"]["sections"][0]["claims"][0]
    value["report"].update(headline=claim, key_points=[claim], insights=[claim] if volume == "sparse" else [])
    value["metrics"] = collected_metrics() if mode == "quantitative" else {}
    return value


class AdaptiveRenderTest(unittest.TestCase):
    def test_quantitative_page_uses_cited_static_svg_charts_in_the_continuous_report(self):
        page = publication.render_report(adaptive("quantitative", "rich"))
        for present in ('class="lead"', 'class="charts"', '<figcaption>매출액 추이',
                        'class="kpi"', '134.7', '당기순이익', 'class="sources"'):
            self.assertIn(present, page)
        self.assertEqual(page.count('class="legend"'), 2)
        self.assertIn('<details class="sources">', page)
        self.assertNotIn('<details class="full-report">', page)
        self.assertNotIn("echarts", page.casefold())
        self.assertNotIn("<script", page.casefold())

    def test_qualitative_report_keeps_sections_open_and_shows_supported_insights(self):
        rich = publication.render_report(adaptive("qualitative", "rich"))
        self.assertNotIn('<details class="full-report">', rich)
        self.assertEqual(rich.count("<details"), 1)  # the source list only
        self.assertNotIn("시사점", rich)
        short = adaptive("qualitative", "sparse")
        first = short["report"]["sections"][0]
        short["report"]["sections"] = [{**first, "claims": first["claims"][:1]}]
        sparse = publication.render_report(short)
        self.assertNotIn('<details class="full-report">', sparse)
        long = adaptive("qualitative", "sparse")
        long["report"]["sections"][0]["claims"][0]["text"] = "가" * (publication.FOLD_CHARACTERS + 1)
        self.assertNotIn('<details class="full-report">', publication.render_report(long))
        self.assertIn('<span class="tag">해석</span>', sparse)

    def test_article_headlines_are_never_listed(self):
        value = adaptive("qualitative", "rich")
        cited, other = "https://news.example/cited", "https://news.example/other"
        value["report"]["sections"].append({"topic": "news_highlights", "title": "주요 사업 동향", "claims": [
            {"text": "협력 소식입니다.", "evidence": [{"source_url": cited, "quote": "협력 소식"}]}]})
        value["db_articles"] = [{"url": cited, "title": "인용된 협력 기사", "published_at": "2026-09-02"},
                                {"url": other, "title": "인용되지 않은 기사", "published_at": "2026-09-03"}]
        value["db_articles"].append({"url": cited + "2", "title": "날짜 없는 인용 기사", "publisher": "테스트일보", "date_hint": "1주 전"})
        value["report"]["sections"][-1]["claims"][0]["evidence"].append({"source_url": cited + "2", "quote": "협력 소식"})
        value["report"]["business_lines"] = [{"name": "문서 보안", "text": "금융권에 공급합니다.", "evidence": []}]
        html = publication.render_report(value)
        # Articles inform the text only: no headline list, dates, publishers or links.
        for absent in ("최근 소식", "인용된 협력 기사", "인용되지 않은 기사", "2026.09.02", "테스트일보", "1주 전", "news.example"):
            self.assertNotIn(absent, html)
        self.assertIn("협력 소식입니다.", html)
        self.assertIn("사업과 주요상품", html)
        self.assertNotIn("핵심 요약", html)

    def test_header_map_draws_lines_and_keywords_for_both_widths(self):
        value = adaptive("qualitative", "sparse")
        value["company"]["name"] = "(주)테스트<기업>"
        value["report"]["business_lines"] = [
            {"name": "문서 보안", "text": "t", "keywords": ["SecuDoc", "R&D <뷰어>"], "evidence": []},
            {"name": "클라우드", "text": "t", "keywords": [], "evidence": []},
            {"name": "아주 길게 늘어지는 반도체 후공정 장비 유지보수", "text": "t", "keywords": [], "evidence": []}]
        html = publication.render_report(value)
        figure = html[html.index('<figure class="company-map"'):html.index("</figure>", html.index('<figure class="company-map"'))]
        self.assertEqual(figure.count("<svg"), 2)
        self.assertIn('class="wide"', figure)
        self.assertIn('class="narrow"', figure)
        self.assertIn("R&amp;D &lt;뷰어&gt;", figure)
        self.assertNotIn("<뷰어>", figure)
        self.assertIn('aria-label="테스트&lt;기업&gt; 사업 구성: 문서 보안 (SecuDoc, R&amp;D &lt;뷰어&gt;); 클라우드;', figure)
        business_heading = '<h2><span class="n">2</span>사업과 주요상품</h2>'
        self.assertLess(html.index('class="lead"'), html.index('class="company-map"'))
        self.assertLess(html.index(business_heading), html.index('class="company-map"'))
        self.assertLess(html.index('class="company-map"'), html.index('</section>', html.index('class="company-map"')))
        for match in re.finditer(r'<rect x="(-?[\d.]+)" y="[\d.]+" width="([\d.]+)"', figure):
            x, width = float(match[1]), float(match[2])
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x + width, 1040)
        value["report"]["business_lines"] = value["report"]["business_lines"][:1]
        self.assertNotIn('<figure class="company-map"', publication.render_report(value))
        # A rejected headline falls back to the plain layout but keeps the map.
        value["report"]["business_lines"] = [{"name": "문서 보안", "text": "t", "keywords": ["SecuDoc"], "evidence": []},
                                             {"name": "클라우드", "text": "t", "keywords": [], "evidence": []}]
        del value["report"]["headline"]
        plain = publication.render_report(value)
        self.assertNotIn('class="lead"', plain)
        self.assertIn('class="company-map"', plain)
        self.assertLess(plain.index(business_heading), plain.index('class="company-map"'))

    def test_reports_without_profile_use_the_same_continuous_layout(self):
        page = publication.render_report(example())
        self.assertIn("기업 개요", page)
        self.assertIn("사업과 주요상품", page)
        self.assertIn('<details class="sources">', page)
        self.assertNotIn('<details class="full-report">', page)
        self.assertNotIn("echarts", page.casefold())




class DartDocumentTest(unittest.TestCase):
    def test_main_filing_is_read_and_malformed_xml_still_yields_business_section(self):
        body = BytesIO()
        with zipfile.ZipFile(body, "w") as archive:
            archive.writestr("20260323000976_00760.xml", "<DOCUMENT><SECTION-1><TITLE>감사보고서</TITLE></SECTION-1></DOCUMENT>")
            archive.writestr("20260323000976.xml", "<DOCUMENT><SECTION-1><TITLE>II. 사업의 내용</TITLE><P>문서 보안 & 뷰어 사업</P></SECTION-1></DOCUMENT>")
        data = sources.safe_archive(body.getvalue(), main="20260323000976")
        self.assertIn("사업의 내용".encode(), data)
        root = sources.BeautifulSoup(data, "html.parser")
        titles = [s.find("title").get_text() for s in root.find_all("section-1")]
        self.assertEqual(titles, ["II. 사업의 내용"])


class AuditMergeTest(unittest.IsolatedAsyncioTestCase):
    async def test_audit_report_excludes_old_year_and_avoids_unneeded_older_fetch(self):
        newer = AUDIT.replace("제 9", "제 10")
        older = AUDIT.replace("(단위 : 원)", "(단위 : 천원)")
        documents = {"2": newer, "1": older}
        requested = []
        async def request(endpoint, **params):
            if endpoint == "list.json":
                return json.dumps({"list": [
                    {"report_nm": "감사보고서 (2025.12)", "rcept_no": "2", "rcept_dt": "20260330"},
                    {"report_nm": "감사보고서 (2024.12)", "rcept_no": "1", "rcept_dt": "20250330"},
                    {"report_nm": "[기재정정]감사보고서 (2023.12)", "rcept_no": "0", "rcept_dt": "20240330"}]}).encode()
            body = BytesIO()
            requested.append(params['rcept_no'])
            with zipfile.ZipFile(body, "w") as archive:
                archive.writestr(params["rcept_no"] + ".xml", documents[params["rcept_no"]])
            return body.getvalue()
        result = {"sources": [], "gaps": []}
        await sources.collect_audit_statements(request, "00000001", 2026, result)
        block = result["metrics"]["annual"]
        self.assertEqual((block["periods"], block["basis"]), (["2024년", "2025년"], "OFS"))
        self.assertEqual(block["series"]["revenue"], [4000000, 5000000])
        # The third year is outside the current three-calendar-year window.
        self.assertEqual(block["series"]["equity"], [600, 700])
        self.assertNotIn("매출액 2023년", result["sources"][0]["text"])
        self.assertEqual(requested, ['2'])


class DartIdentityTest(unittest.IsolatedAsyncioTestCase):
    async def run_dart(self, company, candidates, **options):
        calls = []
        class Response:
            def __init__(self, body): self.body = body
            def raise_for_status(self): pass
            async def aiter_bytes(self): yield self.body
        class Stream:
            def __init__(self, body): self.response = Response(body)
            async def __aenter__(self): return self.response
            async def __aexit__(self, *args): return False
        failures = list(options.pop("_fail_first", []))
        def stream(method, url, params):
            endpoint = url.rsplit("/", 1)[1]
            calls.append((endpoint, params.get("pblntf_ty")))
            if failures:
                raise failures.pop(0)
            body = {"company.json": {"status": "000", "corp_code": params.get("corp_code"), "bizr_no": "", "hm_url": "", "acc_mt": "12"},
                    "list.json": {"status": "013", "list": []}}[endpoint]
            return Stream(json.dumps(body).encode())
        result = {"sources": [], "gaps": []}
        real_sleep = asyncio.sleep
        with patch.object(sources, "secret_for_env", return_value="key"), \
             patch.object(sources.Path, "is_file", return_value=True), patch.object(sources.Path, "stat"), \
             patch.object(sources, "_read_dart_index", return_value={}), \
             patch.object(sources, "_dart_candidates", return_value=candidates), \
             patch.object(sources.httpx.AsyncClient, "stream", side_effect=stream), \
             patch.object(sources.asyncio, "sleep", new=lambda *_: real_sleep(0)):
            await sources.collect_dart(company, 2026, 3, result, **options)
        return result, calls

    async def test_a_stalled_tls_handshake_is_retried_instead_of_dropping_dart(self):
        import ssl
        listed = [{"corp_code": "00139834", "stock_code": "064400"}]
        result, calls = await self.run_dart({"name": "LGCNS"}, listed,
                                            _fail_first=[ssl.SSLError("handshake"), sources.httpx.ReadTimeout("slow")])
        self.assertEqual(result["dart_identity_method"], "listed_exact_name")
        self.assertEqual(["company.json"] * 3, [c[0] for c in calls[:3]])
        with self.assertRaises(ssl.SSLError):
            await self.run_dart({"name": "LGCNS"}, listed, _fail_first=[ssl.SSLError("down")] * 3)

    async def test_listed_exact_name_is_used_only_without_registered_identity(self):
        listed = [{"corp_code": "00139834", "stock_code": "064400"}]
        result, _ = await self.run_dart({"name": "LGCNS"}, listed)
        self.assertEqual(result["dart_identity_method"], "listed_exact_name")
        self.assertIn("dart_period_filing_missing", result["gaps"])
        blocked, _ = await self.run_dart({"name": "LGCNS", "homepage": "https://other.example"}, listed)
        self.assertIn("dart_identity_unconfirmed", blocked["gaps"])
        unlisted, _ = await self.run_dart({"name": "LGCNS"}, [{"corp_code": "1", "stock_code": " "}])
        self.assertIn("dart_identity_unconfirmed", unlisted["gaps"])

    async def test_onboarding_dart_queries_disclosures_without_periodic_reports(self):
        result, calls = await self.run_dart({"name": "LGCNS"},
                                            [{"corp_code": "00139834", "stock_code": "064400"}], recent_days=30)
        self.assertEqual([kind for endpoint, kind in calls if endpoint == "list.json"], ["B", "I"])
        self.assertEqual(result["gaps"], [])
