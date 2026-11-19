from copy import deepcopy
import unittest
from digest.quality import assess
from digest.evidence import public_text, load_cached_sources
from unittest.mock import patch, Mock
from contextlib import nullcontext
from datetime import datetime, timezone


def substantial_report():
    topics = ['company_overview','products_services','business_model','strategy']
    sources = [{'page_url': f'https://company.example/{i}', 'kind':'official_website'} for i in range(3)]
    sections = []
    for i, topic in enumerate(topics):
        claims = [{'text': f'제품{i}-{n}은 제조 고객의 설계 자료와 운영 정보를 연결하여 제품 개발과 양산 과정의 변경 이력을 관리합니다. '
                    '업무 분석부터 시스템 구축, 사용자 교육과 운영 지원까지 단계별로 제공하며, 고객 환경에 맞춘 연동과 권한 설정을 수행합니다.',
                   'evidence':[{'source_url':sources[n]['page_url'],'quote':'원문에 기록된 제품과 구축 범위에 관한 설명입니다.'}]} for n in range(3)]
        sections.append({'topic':topic,'title':'회사 소개' if i==0 else topic,'claims':claims})
    return {'report':{'sections':sections,'status':'ok'},'sources':sources}


class QualityTest(unittest.TestCase):
    def test_only_verified_official_documents_count_as_primary_but_are_optional(self):
        p = substantial_report()
        p['sources'] = [{'page_url':s['page_url'],'kind':'company_brochure',
                         'publisher_verified':True} for s in p['sources']]
        self.assertTrue(assess(p)['passed'])
        self.assertEqual(assess(p)['metrics']['primary_originals'],3)
        for source in p['sources']: source['publisher_verified'] = False
        self.assertTrue(assess(p)['passed'])
        self.assertEqual(assess(p)['metrics']['primary_originals'],0)
        p['sources'][0].update(kind='unverified_ir_document',publisher_verified=True)
        self.assertEqual(assess(p)['metrics']['primary_originals'],0)

    def test_news_or_dart_can_publish_without_homepage_or_ir(self):
        for kind in ['stored_news','regulatory_filing']:
            p = substantial_report()
            p.update(company={'name':'테스트기업','homepage':None},gaps=['official_page_fetch_failed'],ir_materials=[])
            for source in p['sources']: source['kind'] = kind
            self.assertTrue(assess(p)['passed'])
            p['web_research'] = {'summary':'팀플로우와 팀솔루션의 법인 동일성은 확인되지 않았습니다.'}
            self.assertIn('company_identity_unconfirmed',assess(p)['reasons'])

    def test_one_long_manual_does_not_evict_other_document_contents(self):
        from digest.report import select_sources
        sources=[{'source_id':f'doc-{doc}-p{page}','document_id':str(doc),'kind':'product_document',
                  'page_url':f'https://example.org/{doc}.pdf#page={page}','text':'문서 내용입니다.'}
                 for doc in range(3) for page in range(30)]
        sources.extend({'source_id':f'doc-{doc}-structured','document_id':str(doc),'kind':'product_document',
                        'page_url':f'https://example.org/{doc}.pdf','text':'문서의 구조화 본문입니다.'} for doc in range(3))
        selected=select_sources(sources,'business')
        self.assertEqual({s['document_id'] for s in selected},{'0','1','2'})
        self.assertEqual(sum(s['source_id'].endswith('-structured') for s in selected),3)

    def test_one_supported_news_paragraph_is_a_publishable_brief(self):
        p = substantial_report()
        self.assertTrue(assess(p)['passed'])
        p['report']['sections'] = [{'topic':'news_highlights','claims':[{'text':'협력 소식이 보도됐습니다.','evidence':[{'source_url':'https://news.example'}]}]}]
        p['sources'] = [{'page_url':'https://news.example','kind':'stored_news'}]
        verdict = assess(p)
        self.assertTrue(verdict['passed'])
        self.assertEqual(verdict['report_format'],'brief')
        self.assertIn('core_business_coverage_missing', verdict['depth_gaps'])
        self.assertIn('insufficient_analysis_depth', verdict['depth_gaps'])
        p['report']['sections'] = []
        self.assertFalse(assess(p)['passed'])

    def test_identity_uncertainty_and_unknown_references_cannot_publish(self):
        p = substantial_report()
        p['report']['sections'][0]['claims'][0]['text'] += ' 동일 법인인지는 확인할 수 없습니다.'
        self.assertFalse(assess(p)['passed'])
        p = substantial_report(); p['sources'] = []
        self.assertIn('unknown_cited_sources', assess(p)['reasons'])

    def test_cache_projection_never_passes_raw_private_payload_to_model(self):
        text = public_text({'title':'기업 자료','raw_payload_json':{'text':'공개 사업 설명', 'accountId':'PRIVATE_ACCOUNT', 'person':{'email':'PRIVATE_EMAIL'}},'request':'PRIVATE_REQUEST'})
        self.assertIn('공개 사업 설명', text)
        self.assertNotIn('PRIVATE', text)

    def test_generic_crawl_cannot_bypass_company_news_cache(self):
        when = datetime.now(timezone.utc)
        public = {'title':'테스트기업 회사 소개','snippet':'테스트기업의 제품·사업 제공 방식과 회사 규모에 관한 공개 설명입니다. '*5}
        rows = [[], [], [('https://news.example/article', public, when),
                        ('https://company.example/about', public, when)]]
        connection = Mock()
        connection.execute.side_effect = [Mock(fetchall=Mock(return_value=r)) for r in rows]
        with patch('digest.evidence.database_url',return_value='fixture'),patch('psycopg.connect',return_value=nullcontext(connection)):
            result, inventory = load_cached_sources({'name':'테스트기업', 'homepage':'https://company.example'})
        self.assertEqual([r['page_url'] for r in result], ['https://company.example/about'])
