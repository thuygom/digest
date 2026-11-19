"""Consumer contract tests: no search and no repeated semantic judgment."""
import hashlib
import json
import math
import unittest
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

from digest import research
from digest.storage import dump_document


def modern_payload(*, relative=False):
    company={'회사명':'테스트기업','사업자번호':'1234567890'}
    article={'title':'테스트기업 신기술 발표','snippet':'테스트기업이 신기술을 개발했다.',
             'body_lead':'테스트기업이 신기술을 개발했다.', 'mention_contexts':[],
             'dates':{'published_at':'2026-10-29','event_at':'','reference_time':'2026-11-09T01:00:00+00:00'}}
    evidence={'scope':'supplied_context_not_model_citation',
              'sha256':hashlib.sha256(json.dumps(article,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
              'source_ids':['title','snippet','body_lead'],'body_available':True,**article['dates']}
    choice={'policy':'business_value/v3-company-relative' if relative else 'business_value/v2',
            'status':'approved','choice':'show','confidence':.66 if relative else .95,'evidence':evidence}
    if relative:choice['threshold_context']={'reason':'single_candidate','eligible_count':1,'clear_count':0,'minimum':.66,'maximum':.66}
    verdict={'status':'confirmed','policy':'target_context/v8-company-relative' if relative else 'target_context/v7',
             'target_role':'target_professional_event','confidence':.71 if relative else .95,
             'role_confidence':.71 if relative else .95,'evidence':deepcopy(evidence)}
    item={'title':'테스트기업 신기술 발표','article_url':'https://news.example/story','published_at':'2026-10-29',
          'snippet':'새 기술','news_quality':{'value_status':'valuable','value_intents':[],
          'value_selection':choice,'target_relevance':verdict,
          'decision_input':{'target':{'company':deepcopy(company),'news_target_mode':'company'},'article':article}}}
    return {'company_identity':company,'items':[item],'search_metadata':{'quality':{
        'analysis_version':'v5.7-company-relative-news' if relative else 'v5.6-company-news',
        'value_llm':{'status':'ok'}}}}

class ModernNewsContractTest(unittest.TestCase):
    def read(self,payload,history=None):
        now=datetime.now(timezone.utc);conn=Mock();conn.transaction.return_value=nullcontext()
        conn.execute.return_value.fetchall.return_value=[(dump_document(payload),None,now,now+timedelta(hours=1))]
        with patch.object(research,'database_url',return_value='fixture'), \
             patch.object(research,'_read_history',return_value=(history or [],'available')), \
             patch('psycopg.connect',return_value=nullcontext(conn)):
            meta={}; rows=research.load_articles({'name':'테스트기업','bizNo':'1234567890'},diagnostics=meta)
        return rows,meta,conn

    def test_current_producer_approval_no_longer_needs_relationship_intent(self):
        rows,meta,conn=self.read(modern_payload())
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['news_review']['policy'],'target_context/v7')
        self.assertEqual((meta['search_calls'],meta['model_calls']),(0,0))
        sql,params=conn.execute.call_args.args
        self.assertIn('v5.6-company-news',str(params))

    def test_future_relative_approval_uses_its_own_recorded_threshold(self):
        rows,meta,_=self.read(modern_payload(relative=True))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['news_review']['policy'],'target_context/v8-company-relative')
        self.assertEqual(rows[0]['news_review']['analysis_version'],'v5.7-company-relative-news')

    def test_future_version_accepts_unchanged_strict_policy(self):
        data=modern_payload()
        data['search_metadata']['quality']['analysis_version']='v5.7-company-relative-news'
        self.assertEqual(len(self.read(data)[0]),1)

    def test_producer_versions_after_v5_7_accept_the_unchanged_strict_approval(self):
        # The collector moved to v5.7..v6.0 (section/sentiment, prominence, focus, overflow selection)
        # without changing the approval record this consumer validates.
        for version in ('v5.7-section-sentiment', 'v5.8-target-prominence',
                        'v5.9-target-focus', 'v6.0-overflow-selection'):
            data=modern_payload()
            data['search_metadata']['quality']['analysis_version']=version
            rows,meta,_=self.read(data)
            self.assertEqual(len(rows),1,version)
            self.assertEqual(rows[0]['news_review']['analysis_version'],version)
            self.assertEqual((meta['search_calls'],meta['model_calls']),(0,0))

    def test_newer_producer_version_still_needs_the_strict_approval_record(self):
        data=modern_payload()
        data['search_metadata']['quality']['analysis_version']='v6.0-overflow-selection'
        data['items'][0]['news_quality']['value_selection']['policy']='business_value/v9'
        self.assertEqual(len(self.read(data)[0]),0)
        data=modern_payload()
        data['search_metadata']['quality']['analysis_version']='v6.0-overflow-selection'
        data['items'][0]['news_quality']['value_selection']['confidence']=.5
        self.assertEqual(len(self.read(data)[0]),0)
        # A version this consumer has not been taught stays withheld.
        data=modern_payload()
        data['search_metadata']['quality']['analysis_version']='v9.9-unknown'
        self.assertEqual(len(self.read(data)[0]),0)

    def test_relative_multi_candidate_threshold_and_tampering(self):
        data=modern_payload(relative=True);q=data['items'][0]['news_quality']
        q['target_relevance'].update(confidence=.75,role_confidence=.75)
        q['value_selection']['confidence']=.72
        context={'reason':'relative_selection','eligible_count':3,'clear_count':0,
                 'minimum':.60,'maximum':.75,'normalized_threshold':.6}
        q['value_selection']['threshold_context']=context
        self.assertEqual(len(self.read(data)[0]),1)
        for change in ['threshold','score','conflict','bool_role_confidence']:
            altered=deepcopy(data);aq=altered['items'][0]['news_quality']
            if change=='threshold':aq['value_selection']['threshold_context']['normalized_threshold']=.1
            if change=='score':aq['value_selection']['confidence']=.61
            if change=='conflict':aq['target_relevance']['role_confidence']=.71
            if change=='bool_role_confidence':
                aq['target_relevance']['confidence']=1.0
                aq['target_relevance']['role_confidence']=True
            self.assertEqual(self.read(altered)[0],[])

    def test_bad_or_incompatible_contract_is_withheld(self):
        for change in ['pending','no_value','role_mismatch','tampered_input','wrong_owner','low_confidence','wrong_version','relative_policy_in_old_version','bad_threshold','malformed_role']:
            with self.subTest(change=change):
                data=modern_payload(relative=change in {'relative_policy_in_old_version','bad_threshold'})
                q=data['items'][0]['news_quality']
                if change=='pending':q['value_selection']['status']='insufficient'
                if change=='no_value':q['value_selection']['choice']='no_value'
                if change=='role_mismatch':q['target_relevance']['target_role']='different_entity'
                if change=='malformed_role':q['target_relevance']['target_role']=['invalid']
                if change=='tampered_input':q['decision_input']['article']['snippet']='바뀐 근거'
                if change=='wrong_owner':q['decision_input']['target']['company']['회사명']='다른기업'
                if change=='low_confidence':q['target_relevance']['confidence']=.79
                if change=='wrong_version':data['search_metadata']['quality']['analysis_version']='v999'
                if change=='relative_policy_in_old_version':data['search_metadata']['quality']['analysis_version']='v5.6-company-news'
                if change=='bad_threshold':q['value_selection']['threshold_context']['clear_count']=1
                self.assertEqual(self.read(data)[0],[])

    def test_modern_approved_article_reaches_report_without_search_or_rejudgment(self):
        import asyncio, os, tempfile
        from unittest.mock import AsyncMock
        from digest import report
        from test_digest import ACCOUNT, COMPANY
        articles, _, _ = self.read(modern_payload())
        def load(company, *, diagnostics):
            diagnostics.update(status='hit', model_calls=0, search_calls=0)
            return articles
        async def run():
            with tempfile.TemporaryDirectory() as out, patch.dict(os.environ, {'DIGEST_EVIDENCE_DIR': out, 'DIGEST_RESEARCH_POLICY': 'budget'}), \
                 patch.object(report, 'fetch_company', AsyncMock(return_value={'name': '테스트기업'})), \
                 patch.object(report, 'load_articles', side_effect=load), \
                 patch.object(report, 'load_cached_sources', return_value=([], {})), \
                 patch.object(report, 'collect', AsyncMock(return_value={'sources': [], 'ir_materials': [], 'gaps': [], 'logo': None})), \
                 patch.object(report, 'analyze_domains', AsyncMock(return_value={})), \
                 patch.object(report, 'write_report', AsyncMock(return_value={'status': 'no_sources', 'sections': []})):
                value=await report.build_report(ACCOUNT, COMPANY, 2026, 3, {})
            self.assertEqual(len(value['db_articles']),1)
            self.assertEqual(value['db_articles'][0]['news_review']['policy'],'target_context/v7')
            self.assertNotIn('news_review',value['cost']['stages'])
        asyncio.run(run())

    def test_same_business_with_added_homepage_is_not_ambiguous(self):
        first=modern_payload();second=deepcopy(first)
        second['company_identity']['홈페이지']='https://test.example'
        second['items'][0]['news_quality']['decision_input']['target']['company']['홈페이지']='https://test.example'
        second['items'][0]['article_url']='https://news.example/second'
        now=datetime.now(timezone.utc);conn=Mock();conn.transaction.return_value=nullcontext()
        conn.execute.return_value.fetchall.return_value=[(dump_document(data),None,now,now+timedelta(hours=1)) for data in (first,second)]
        with patch.object(research,'database_url',return_value='fixture'), \
             patch.object(research,'_read_history',return_value=([],'not_installed')), \
             patch('psycopg.connect',return_value=nullcontext(conn)):
            meta={};rows=research.load_articles({'name':'테스트기업'},diagnostics=meta)
        self.assertEqual(len(rows),2)
        self.assertNotEqual(meta['status'],'ambiguous_identity')

    def test_history_accepts_matching_current_and_relative_contracts(self):
        now=datetime.now(timezone.utc)
        for relative in [False,True]:
            data=modern_payload(relative=relative);item=data['items'][0];identity=data['company_identity']
            hist=[(identity,item,now,data['search_metadata']['quality']['analysis_version'])]
            rows,_,_=self.read({**data,'items':[]},history=hist)
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['news_review']['source'],'company_news_history')

if __name__=='__main__':unittest.main()
