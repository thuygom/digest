from contextlib import nullcontext
from datetime import datetime, timezone
import unittest
from unittest.mock import Mock, patch

from digest import decisions, research

COMPANY = {'name': '(주)테스트기업', 'bizNo': '123-45-67890', 'homepage': 'https://test.example',
           'industry': '응용 소프트웨어 개발', 'mainProducts': '영업 관리 SaaS'}


def history_article(index=0, title='테스트기업, 영업 관리 SaaS 신규 버전 출시'):
    return {'title': title, 'article_url': f'https://news.example/{index}', 'snippet': '신규 버전 공개',
            'article_text_preview': '본문', 'published_at': '2026-10-20', 'source': 'news.example',
            'news_quality': {'value_intents': ['conversation_topic'], 'target_relevance': {
                'status': 'confirmed', 'policy': research.LEGACY_NEWS_POLICY,
                'target_role': 'target_professional_event', 'confidence': .95}}}


def history_row(identity, index=0, **article_changes):
    # Legacy approval rows pass the versioned contract with only target_relevance and intents.
    return (identity, {**history_article(index), **article_changes}, datetime.now(timezone.utc), research.LEGACY_CACHE_VERSION)


class NewsIdentityTest(unittest.TestCase):
    def load(self, history, *, answers=None, error=None, company=COMPANY, **options):
        conn = Mock()
        conn.execute.return_value.fetchall.return_value = []
        conn.transaction.return_value = nullcontext()
        calls = []

        def ask(state, questions, **_kwargs):
            calls.append((state, questions))
            if error is not None:
                raise error
            return ({name: (answers or {}).get(name) for name in questions}, {'input_tokens': 30, 'output_tokens': 4})

        meta = {}
        with patch.object(research, 'database_url', return_value='fixture'), \
                patch.object(research, '_read_history', return_value=(history, 'available')), \
                patch('psycopg.connect', return_value=nullcontext(conn)), \
                patch.object(decisions, 'ask_predicates', side_effect=ask):
            articles = research.load_articles(company, diagnostics=meta, **options)
        return articles, meta, calls

    def test_identity_status_separates_conflict_from_missing_identifiers(self):
        self.assertEqual('match', research._identity_status(COMPANY, {'회사명': '테스트기업', '사업자번호': '1234567890'}))
        self.assertEqual('conflict', research._identity_status(COMPANY, {'회사명': '테스트기업', '사업자번호': '9999999999'}))
        self.assertEqual('conflict', research._identity_status(COMPANY, {'회사명': '다른기업'}))
        self.assertEqual('unverified', research._identity_status(COMPANY, {'회사명': '테스트기업'}))
        self.assertEqual('match', research._identity_status({'name': '테스트기업'}, {'회사명': '테스트기업'}))

    def test_name_spacing_is_not_a_different_company(self):
        # The app registers 'SK 하이닉스'; the news side stores 'SK하이닉스'. Spacing is not identity.
        company = {'name': 'SK 하이닉스'}
        self.assertNotEqual(research._identity_status(company, {'회사명': 'SK하이닉스'}), 'conflict')
        self.assertNotEqual(research._identity_status({'name': 'SK하이닉스'}, {'회사명': 'SK 하이닉스'}), 'conflict')
        self.assertEqual(research._identity_status(company, {'회사명': 'SK텔레콤'}), 'conflict')
        self.assertEqual(research._identity_status(company, {'회사명': 'SK하이닉스 시스템IC'}), 'conflict')

    def test_search_names_cover_spaced_and_joined_spellings(self):
        names = research.search_names({'name': 'SK 하이닉스'})
        self.assertIn('sk 하이닉스', names)
        self.assertIn('sk하이닉스', names)
        self.assertEqual(research.search_names({'name': '샘플코프'}), ['샘플코프'])
        self.assertEqual(research.search_names({}), [])

    def test_name_only_article_is_kept_when_decisions_confirms_the_company(self):
        articles, meta, calls = self.load([history_row({'회사명': '테스트기업'})], answers={'article_0': 0.9})
        self.assertEqual(1, len(articles))
        self.assertEqual('decisions', articles[0]['news_review']['identity']['method'])
        self.assertNotIn('_unverified', articles[0])
        self.assertEqual({'checked': 1, 'accepted': 1, 'rejected': 0, 'undecided': 0},
                         {k: meta['identity_check'][k] for k in ('checked', 'accepted', 'rejected', 'undecided')})
        self.assertEqual(1, len(calls))
        self.assertEqual('영업 관리 SaaS', calls[0][0]['company']['mainProducts'])

    def test_namesake_and_undecided_articles_are_dropped(self):
        history = [history_row({'회사명': '테스트기업'}, 0), history_row({'회사명': '테스트기업'}, 1)]
        articles, meta, _ = self.load(history, answers={'article_0': 0.1, 'article_1': 0.5})
        self.assertEqual([], articles)
        self.assertEqual((1, 1), (meta['identity_check']['rejected'], meta['identity_check']['undecided']))
        self.assertEqual('identity_unconfirmed', meta['status'])

    def test_decisions_failure_drops_only_unverified_articles(self):
        history = [history_row({'회사명': '테스트기업', '사업자번호': '1234567890'}, 0), history_row({'회사명': '테스트기업'}, 1)]
        articles, meta, _ = self.load(history, error=decisions.DecisionError('decisions -> HTTP 503'))
        self.assertEqual(['https://news.example/0'], [a['url'] for a in articles])
        self.assertEqual('error', meta['identity_check']['status'])

    def test_identifier_conflicts_never_reach_decisions(self):
        history = [history_row({'회사명': '테스트기업', '사업자번호': '9999999999'})]
        articles, _, calls = self.load(history, answers={'article_0': 1.0})
        self.assertEqual([], articles)
        self.assertEqual([], calls)

    def test_onboarding_keeps_confirmed_article_without_identity_model_call(self):
        history = [history_row({'회사명': '테스트기업', '사업자번호': '1234567890'}, 0), history_row({'회사명': '테스트기업'}, 1)]
        articles, _, calls = self.load(history, verify_uncertain=False)
        self.assertEqual(['https://news.example/0'], [article['url'] for article in articles])
        self.assertEqual([], calls)

    def test_matched_and_name_only_rows_mix_without_ambiguity(self):
        history = [history_row({'회사명': '테스트기업', '사업자번호': '1234567890'}, 0), history_row({'회사명': '테스트기업'}, 1)]
        articles, meta, calls = self.load(history, answers={'article_0': 0.95})
        self.assertEqual(2, len(articles))
        self.assertEqual(1, meta['identity_check']['checked'])
        self.assertEqual(1, len(calls[0][1]))

    def test_identity_check_usage_is_a_cost_stage(self):
        cost = research.cost_estimate({'status': 'not_needed', 'usage': {}}, {'model': 'gpt-6-luna', 'usage': {}, 'analyses': {}},
                                      identity_usage={'input_tokens': 1000, 'output_tokens': 10})
        self.assertIn('news_identity', cost['stages'])
        self.assertGreater(cost['stages']['news_identity']['estimated_usd'], 0)


if __name__ == '__main__':
    unittest.main()
