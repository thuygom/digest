import unittest
from unittest.mock import AsyncMock, patch
from digest import report, research


class DomainAnalysisTest(unittest.IsolatedAsyncioTestCase):
    def test_official_ai_product_pages_are_not_evicted_after_the_first_eighteen_pages(self):
        sources = [{'source_id':f'web-{i}','kind':'official_website','title':f'Product {i}',
                    'page_url':f'https://example.org/product/{i}','text':'공식 제품 설명'} for i in range(29)]
        selected = report.select_sources(sources,'business')
        self.assertEqual(len(selected),29)
        self.assertIn('web-28',{s['source_id'] for s in selected})

    def test_editor_cannot_silently_erase_verified_finance_or_products(self):
        claim = {'text':'검증한 제품의 상세 사업 내용입니다.','evidence':[{'source_id':'web-1','quote':'상세 사업 내용에 관한 원문입니다.','source_url':'https://example.org'}]}
        analyses = {'business':{'status':'ok','sections':[{'topic':'products_services','claims':[claim,claim]}]},
                    'financial':{'status':'ok','sections':[{'topic':'financial_position','claims':[claim]}]}}
        edited = {'status':'ok','sections':[{'topic':'products_services','claims':[claim]}]}
        result = report.retain_analyst_coverage(edited,analyses)
        self.assertEqual([s['topic'] for s in result['sections']],['products_services','financial_position'])
        self.assertEqual(len(result['sections'][0]['claims']),2)
        self.assertEqual(report.retain_analyst_coverage({'status':'generation_failed','sections':[]},analyses)['sections'],[])

    async def test_specialists_run_before_synthesis_and_keep_originals(self):
        collected = {'sources':[
            {'source_id':'official','kind':'official_website','page_url':'https://example.org/products','text':'제품과 사업 설명'},
            {'source_id':'news','kind':'stored_news','page_url':'https://news.example','text':'협력 소식'},
            {'source_id':'finance','kind':'financial_statement','page_url':'https://dart.example','text':'매출액 100원'},
            {'source_id':'risk','kind':'regulatory_filing','page_url':'https://dart.example','text':'원문에 명시된 위험'}]}
        called=[]
        async def writer(company, evidence, year, quarter, context, *, stage, budget=None, plan=None):
            called.append(stage)
            self.assertIs(evidence,collected)
            return {'sections':[], 'status':'no_supported_claims','model':'gpt-6-luna','usage':{'input_tokens':100,'output_tokens':20}}
        with patch.object(report,'write_report',side_effect=writer):
            analyses=await report.analyze_domains({'name':'회사'},collected,2026,3,{})
        self.assertEqual(set(called),{'business','news','financial','risk'})
        cost=research.cost_estimate({'model':'gpt-6-luna','tool_calls':1,'usage':{'input_tokens':100}},
            {'model':'gpt-6-luna','usage':{'input_tokens':100},'analyses':analyses})
        self.assertEqual(len(cost['stages']),6)
        self.assertAlmostEqual(cost['estimated_total_usd'],.0101)
