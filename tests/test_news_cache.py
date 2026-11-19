import asyncio
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from digest import research, report
from test_digest import ACCOUNT, COMPANY


def cached_row(**changes):
    now = datetime.now(timezone.utc)
    identity = {'회사명': '테스트기업', '사업자번호': '1234567890'}
    item = {'title': '공동연구 협약 체결 소식입니다', 'article_url': 'https://news.example/one',
            'snippet': '공개 내용', 'article_text_preview': 'Official Example 공동연구',
            'published_at': '2026-10-29', 'accountId': 'PRIVATE',
            'raw_payload_json': {'secret': 'PRIVATE'}, 'cluster_id': 'event-one', 'article_id': 'a0',
            'news_quality': {'value_intents': ['conversation_topic'], 'target_relevance': {
                'status': 'confirmed', 'policy': research.LEGACY_NEWS_POLICY,
                'target_role': 'target_professional_event', 'confidence': .95}}}
    value = {'identity': identity, 'items': [item], 'quality': {
        'analysis_version': research.LEGACY_CACHE_VERSION, 'value_llm': {'status': 'ok'}},
        'stored_at': now, 'expires_at': now + timedelta(hours=1)}
    value.update(changes)
    return tuple(value[k] for k in ('identity', 'items', 'quality', 'stored_at', 'expires_at'))


class NewsCacheTest(unittest.TestCase):
    def read(self, rows, company=None):
        conn = Mock()
        from digest.storage import dump_document
        conn.execute.return_value.fetchall.return_value = [
            (dump_document({'company_identity':identity,'items':items,'search_metadata':{'quality':quality}}),None,stored,expires)
            for identity,items,quality,stored,expires in rows]
        meta = {}
        conn.transaction.return_value = nullcontext()
        with patch.object(research, 'database_url', return_value='fixture'), \
             patch.object(research, '_read_history', return_value=([], 'not_installed')), \
             patch('psycopg.connect', return_value=nullcontext(conn)), patch.object(httpx, 'AsyncClient') as http:
            articles = research.load_articles(company or {'name': '(주)테스트기업', 'bizNo': '123-45-67890'}, diagnostics=meta)
        http.assert_not_called()
        sql, params = conn.execute.call_args.args
        self.assertIn("cache_layer='result'", sql)
        self.assertIn('expires_at>CURRENT_TIMESTAMP', sql)
        self.assertNotIn('news_items', sql)
        self.assertEqual(params[0], list(research.SUPPORTED_RESULT_VERSIONS))
        return articles, meta

    def test_read_preserves_upstream_approval_body_cluster_and_strips_private_fields(self):
        rows, meta = self.read([cached_row()])
        self.assertEqual(meta['status'], 'hit')
        self.assertEqual((meta['model_calls'], meta['search_calls']), (0, 0))
        self.assertEqual(rows[0]['cluster_id'], 'event-one')
        self.assertEqual(rows[0]['news_review']['owner'], 'news_collector')
        self.assertIn('Official Example', research.article_sources(rows)[0]['text'])
        self.assertNotIn('PRIVATE', str(rows))
        self.assertEqual(len(report.include_news_highlights({'status': 'ok', 'sections': []}, rows, '테스트기업')['sections']), 1)

    def test_expired_missing_old_version_and_unreviewed_cache_do_not_return_articles(self):
        variants = [[], [cached_row(expires_at=datetime.now(timezone.utc)-timedelta(seconds=1))],
                    [cached_row(quality={'analysis_version': 'old', 'value_llm': {'status': 'ok'}})],
                    [cached_row(quality={'analysis_version': research.NEWS_CACHE_VERSION, 'value_llm': {'status': 'failed'}})]]
        for rows in variants:
            with self.subTest(rows=bool(rows)):
                articles, meta = self.read(rows)
                self.assertEqual(articles, [])
                self.assertEqual(meta['model_calls'], 0)

    def test_wrong_company_and_ambiguous_name_do_not_share_cache(self):
        wrong = cached_row(identity={'회사명': '테스트기업', '사업자번호': '9999999999'})
        self.assertEqual(self.read([wrong])[0], [])
        self.assertEqual(self.read([cached_row(), wrong], {'name': '테스트기업'})[1]['status'], 'ambiguous_identity')
        self.assertEqual(len(self.read([cached_row(), wrong])[0]), 1)
        self.assertEqual(self.read([cached_row(identity={'회사명': '테스트기업'})])[0], [])

    def test_rejected_pending_and_invalid_article_contracts_stay_out(self):
        for updates in ({'status': 'pending'}, {'target_role': 'historical_comparison'},
                        {'confidence': True}, {'confidence': float('nan')}, {'policy': 'old'}):
            row = cached_row()
            row[1][0]['news_quality']['target_relevance'].update(updates)
            articles, meta = self.read([row])
            self.assertEqual(articles, [])
            self.assertEqual(meta['skipped_count'], 1)
        row = cached_row()
        row[1][0]['published_at'] = '15개월 전'
        rows, _ = self.read([row])
        self.assertEqual(rows, [])
        row = cached_row()
        row[1][0]['news_quality']['value_intents'] = [{'invalid': 'intent'}]
        self.assertEqual(self.read([row])[0], [])

    def test_empty_approved_cache_is_a_hit(self):
        articles, meta = self.read([cached_row(items=[])])
        self.assertEqual(articles, [])
        self.assertEqual(meta['status'], 'hit')

    def test_report_hit_miss_and_cache_failure_never_call_search_or_review_api(self):
        async def run(mode):
            rows, _ = self.read([cached_row()])
            def load(company, *, diagnostics):
                if mode == 'failure': raise OSError('fixture')
                diagnostics.update(status='hit' if mode == 'hit' else 'miss', model_calls=0, search_calls=0)
                return rows if mode == 'hit' else []
            with tempfile.TemporaryDirectory() as out, patch.dict(os.environ, {'DIGEST_EVIDENCE_DIR': out, 'DIGEST_RESEARCH_POLICY': 'budget'}), \
                 patch.object(report, 'fetch_company', AsyncMock(return_value={'name': '테스트기업'})), \
                 patch.object(report, 'load_articles', side_effect=load), \
                 patch.object(report, 'load_cached_sources', return_value=([], {})), \
                 patch.object(report, 'collect', AsyncMock(return_value={'sources': [], 'ir_materials': [], 'gaps': [], 'logo': None})), \
                 patch.object(report, 'analyze_domains', AsyncMock(return_value={})), \
                 patch.object(report, 'write_report', AsyncMock(return_value={'status': 'no_sources', 'sections': []})), \
                 patch.object(httpx, 'AsyncClient') as http:
                value = await report.build_report(ACCOUNT, COMPANY, 2026, 3, {})
            http.assert_not_called()
            self.assertEqual(value['cost']['stages']['web_research']['estimated_usd'], 0)
            self.assertNotIn('news_review', value['cost']['stages'])
            self.assertFalse(value['data_profile']['budget_research'])
            self.assertEqual(len(value['db_articles']), 1 if mode == 'hit' else 0)
        for mode in ('hit', 'miss', 'failure'):
            asyncio.run(run(mode))
