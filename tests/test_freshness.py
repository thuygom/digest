import unittest
from datetime import date, datetime, timezone
from unittest.mock import AsyncMock, Mock, patch
from contextlib import nullcontext

from digest import freshness, report, research
from test_digest import ACCOUNT, COMPANY, profile


class FreshnessTest(unittest.TestCase):
    def test_public_profile_rejects_old_policy_and_window(self):
        value = profile(False)
        conn = Mock()
        conn.execute.return_value.fetchall.side_effect = lambda: [
            (COMPANY,value['report_year'],datetime.now(timezone.utc),None,None,None,None,None,value,None,None)]
        with patch.object(report, '_connect', return_value=nullcontext(conn)):
            self.assertIsNotNone(report.lookup_news_profile({'accountId': ACCOUNT, 'companyId': COMPANY}))
            value['pipeline_revision'] = 'older-policy'
            self.assertIsNone(report.lookup_news_profile({'accountId': ACCOUNT, 'companyId': COMPANY}))
        sql, params = conn.execute.call_args.args
        self.assertIn('account_id=%s',sql)
        self.assertIn('report_year >= %s',sql)
        self.assertEqual(params[:2],(ACCOUNT,COMPANY))
        with patch.object(freshness, 'today', return_value=date(2027, 1, 1)):
            self.assertFalse(freshness.current_policy(profile(False)))
        self.assertFalse(freshness.current_policy({**profile(False), 'evidence_window': 'invalid'}))

    def test_calendar_window_and_undated_sources(self):
        now = date(2026, 10, 29)
        self.assertEqual(freshness.start(now), date(2024, 1, 1))
        for value, expected in [('2023-12-31', False), ('2024-01-01', True),
                                ('2026-10-29', True), ('2026-10-30', False), ('', False)]:
            with self.subTest(value=value):
                self.assertEqual(freshness.in_window(value, now), expected)
        self.assertIsNone(freshness.recent_source({'kind': 'stored_news', 'text': '기사'}, now))
        self.assertIsNotNone(freshness.recent_source({'kind': 'official_website', 'text': '현재 회사 소개'}, now))
        text = freshness.recent_text('2023년 매출은 100원입니다. 2025년 매출은 200원입니다.', now)
        self.assertNotIn('100원', text)
        self.assertIn('2025년 매출은 200원', text)
        self.assertTrue(freshness.has_outdated_year('FY2023 실적', now))
        self.assertTrue(freshness.has_outdated_year('2023 상반기 실적', now))
        self.assertIsNone(freshness.recent_article({'title': '2023 서비스 출시', 'published_at': '2025-01-01'}, now))
        self.assertNotIn('2023 서비스', freshness.recent_source({'kind': 'official_website', 'text': '2023 서비스 출시. 2025 사업 진행.'}, now)['text'])
        self.assertFalse(freshness.has_outdated_year('매출 2023억원', now, bare=True))
        company = freshness.recent_company({'name': '회사', 'foundedDate': '1998-01-01', 'employeeCount': 130,
                                            'mainProducts': '2023년 출시한 A. 2025년 출시한 B.'}, now)
        self.assertNotIn('foundedDate', company)
        self.assertNotIn('employeeCount', company)
        self.assertEqual(freshness.recent_company({'employeeCount': 130, 'employeeCountAsOf': '2025-12-31'}, now)['employeeCount'], 130)
        self.assertNotIn('2023', company['mainProducts'])
        self.assertIn('2025', company['mainProducts'])
        listed = freshness.recent_company({'mainProducts': ['2023년 출시 A', '2025년 출시 B']}, now)
        self.assertEqual(listed['mainProducts'], ['2025년 출시 B'])

    def test_public_records_keep_registry_facts_inside_the_window(self):
        now = date(2026, 11, 13)
        records = {'taxStatus': {'value': '부가가치세 일반과세자', 'source': '국세청', 'collectedAt': '2026-09-22'},
                   'npsEmployees': {'count': '52', 'month': '2026-09', 'scope': 'workplace', 'source': '국민연금공단_가입사업장',
                                    'history': [{'month': '2026-09', 'count': '52'}, {'month': '2025-12', 'count': '51'},
                                                {'month': '2023-12', 'count': '40'}]}}
        company = freshness.recent_company({'name': '회사', 'employeeCount': '52', 'employeeCountAsOf': '2026-09-01',
                                            'publicRecords': records}, now)
        self.assertEqual('52', company['employeeCount'])
        self.assertEqual(['2026-09', '2025-12'], [item['month'] for item in company['publicRecords']['npsEmployees']['history']])
        source = report.company_context_source(company)
        self.assertIn('국세청 사업자 상태(2026-09-22 조회)는 부가가치세 일반과세자입니다.', source['text'])
        self.assertIn('국민연금 가입 사업장 기준 가입자 수는 2026-09 52명입니다.', source['text'])
        self.assertIn('2025-12에 51명', source['text'])
        self.assertNotIn('등록된 직원 수', source['text'])
        self.assertIn('국세청·국민연금', source['title'])
        stale = freshness.recent_company({'publicRecords': {'taxStatus': {'value': '폐업자', 'collectedAt': '2023-05-01'}}}, now)
        self.assertNotIn('publicRecords', stale)
        self.assertEqual('등록된 기업 기본정보', report.company_context_source({'name': '회사'})['title'])

    def test_financial_previous_year_fields_and_series_cannot_cross_boundary(self):
        now = date(2026, 10, 29)
        source = {'kind': 'financial_statement', 'report_year': 2025,
                  'text': 'account_nm: 자산총계 thstrm_amount: 30 frmtrm_amount: 20 bfefrmtrm_amount: 10 currency: KRW'}
        filtered = freshness.recent_source(source, now)
        self.assertIn('thstrm_amount: 30', filtered['text'])
        self.assertIn('frmtrm_amount: 20', filtered['text'])
        self.assertNotIn('bfefrmtrm_amount', filtered['text'])
        block = {'annual': {'periods': ['2023년', '2024년', '2025년'],
                            'series': {'assets': [10, 20, 30]}, 'raw': {'assets': ['10', '20', '30']}}}
        result = freshness.recent_metrics(block, now)['annual']
        self.assertEqual(result['periods'], ['2024년', '2025년'])
        self.assertEqual(result['series']['assets'], [20, 30])
        self.assertEqual(result['raw']['assets'], ['20', '30'])

    def test_stale_policy_report_is_not_reused_and_old_period_is_rejected(self):
        request = {'accountId': ACCOUNT, 'companyId': COMPANY}
        with self.assertRaises(report.DigestError) as error:
            report.period({**request, 'report_year': 2023, 'report_quarter': 4},
                          datetime(2026, 10, 29, tzinfo=report.KST))
        self.assertEqual(error.exception.code, 'REPORT_PERIOD_TOO_OLD')
        old = {**profile(False), 'pipeline_revision': 'older-policy'}
        generated = {**profile(False), 'cost': {'estimated_total_usd': 0}}
        with patch.object(report, 'read_report', return_value=old), \
             patch.object(report, 'build_report', AsyncMock(return_value=generated)) as build, \
             patch.object(report, 'publish_report', side_effect=lambda v: v), patch.object(report, 'save_report'):
            result = report.complete_digest(request)
        self.assertFalse(result['cache']['hit'])
        build.assert_awaited_once()

    def test_approved_history_is_used_after_fresh_search_result_expires(self):
        row = {'title': '장기 공시 협약', 'article_url': 'https://news.example/old',
               'published_at': '2024-01-03', 'snippet': '회사의 협약입니다.',
               'news_quality': {'value_intents': ['conversation_topic'], 'value_status': 'contextual',
                                'target_relevance': {'status': 'confirmed', 'policy': research.LEGACY_NEWS_POLICY,
                                    'target_role': 'target_professional_event', 'confidence': .95}}}
        identity = {'회사명': '테스트기업', '사업자번호': '1234567890'}
        conn = Mock()
        conn.transaction.return_value = nullcontext()
        conn.execute.return_value.fetchall.return_value = []
        with patch.object(research, 'database_url', return_value='fixture'), \
             patch.object(research, 'evidence_today', return_value=date(2026, 10, 29)), \
             patch.object(research, '_read_history', return_value=([(identity, row, datetime(2026, 10, 29, tzinfo=timezone.utc), 'v5.2-company-news-cache')], 'available')), \
             patch('psycopg.connect', return_value=nullcontext(conn)):
            meta = {}
            items = research.load_articles({'name': '테스트기업', 'bizNo': '1234567890'}, diagnostics=meta)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]['news_review']['source'], 'company_news_history')
        self.assertEqual(items[0]['news_review']['analysis_version'], 'v5.2-company-news-cache')
        self.assertEqual((meta['status'], meta['search_calls'], meta['model_calls']), ('hit', 0, 0))

    def test_report_generation_filters_old_sources_metrics_and_news_before_model(self):
        import asyncio
        import os
        import tempfile
        old = {'title': '2023년 이전 사건', 'url': 'https://news.example/old', 'published_at': '2023-12-31'}
        recent = {'title': '2025년 협약', 'url': 'https://news.example/new', 'published_at': '2025-02-01',
                  'snippet': '2023년에는 별도 사건이 있었습니다. 2025년 협약을 체결했습니다.'}
        collected = {'sources': [{'source_id': 's1', 'page_url': 'https://example.org', 'kind': 'official_website',
                                  'text': '2023년 옛 사업. 2025년 신사업을 운영합니다.'},
                                 {'source_id': 'finance', 'page_url': 'https://dart.example', 'kind': 'financial_statement',
                                  'report_year': 2025, 'text': '2025년 자산총계는 3원입니다.'}],
                     'metrics': {'annual': {'source_id': 'finance', 'periods': ['2023년', '2024년', '2025년'],
                                'series': {'assets': [1, 2, 3]}, 'raw': {'assets': ['1', '2', '3']}}},
                     'documents': [], 'ir_materials': [], 'gaps': [], 'logo': None}
        async def run():
            with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'DIGEST_EVIDENCE_DIR': temp}), \
                 patch.object(report, 'evidence_today', return_value=date(2026, 10, 29)), \
                 patch.object(report, 'fetch_company', AsyncMock(return_value={'name': '회사', 'foundedDate': '1999-01-01'})), \
                 patch.object(report, 'load_articles', return_value=[old, recent]), \
                 patch.object(report, 'load_cached_sources', return_value=([], {})), \
                 patch.object(report, 'collect', AsyncMock(return_value=collected)), \
                 patch.object(report, 'analyze_domains', AsyncMock(return_value={})) as analyze, \
                 patch.object(report, 'write_report', AsyncMock(return_value={'status': 'no_supported_claims', 'sections': []})):
                value = await report.build_report(ACCOUNT, COMPANY, 2026, 3, {})
            return value, analyze.await_args.args[1]
        value, passed = asyncio.run(run())
        self.assertNotIn('foundedDate', value['company'])
        self.assertEqual([a['published_at'] for a in value['db_articles']], ['2025-02-01'])
        self.assertNotIn('2023', str(passed['sources']))
        self.assertNotIn('2023', str(passed['db_articles']))
        self.assertEqual(passed['metrics']['annual']['periods'], ['2024년', '2025년'])
        self.assertEqual(value['evidence_window']['start'], '2024-01-01')
