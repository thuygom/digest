import asyncio
from contextlib import nullcontext
from datetime import datetime, timezone
import json
import os
import unittest
from unittest.mock import patch, Mock

import httpx
from digest import research, report
from test_digest import ACCOUNT, COMPANY, profile


class ResearchTest(unittest.IsolatedAsyncioTestCase):
    async def test_final_generation_combines_all_inputs_without_search_tools(self):
        captured=[]
        def handle(request):
            captured.append(json.loads(request.content))
            return httpx.Response(200,json={'output_text':'{"sections":[]}','usage':{}})
        real_client=httpx.AsyncClient
        collected={'sources':[{'source_id':'news-1','page_url':'https://example.org/news','text':'회사의 공개 기사 본문입니다.'}],
            'db_articles':[{'title':'기업 기사'}], 'web_research':{'summary':'별도 조사 결과','citations':[{'url':'https://example.org'}],'status':'ok'}}
        with patch.object(report,'secret_for_env',return_value='fixture'),patch.object(report,'record_api_usage'), \
             patch.object(report.httpx,'AsyncClient',side_effect=lambda **kw:real_client(transport=httpx.MockTransport(handle),**kw)):
            await report.write_report({'name':'테스트기업'},collected,2025,3,{})
        value=captured[0]
        self.assertNotIn('tools',value)
        combined=json.loads(value['input'][0]['content'])
        self.assertEqual(combined['company']['name'],'테스트기업')
        self.assertEqual(combined['stored_articles'],collected['db_articles'])
        self.assertEqual(combined['web_research']['summary'],'별도 조사 결과')

    def test_observed_usage_cost_and_quarterly_reuse(self):
        skipped=research.cost_estimate({'model':'gpt-6-luna','tool_calls':1,'usage':{'input_tokens':100}},
                                      {'status':'no_sources','model':None})
        self.assertAlmostEqual(skipped['estimated_total_usd'],.01001)
        result=research.cost_estimate({'model':'gpt-6-luna','tool_calls':2,'usage':{
            'input_tokens':1200,'output_tokens':300,'input_tokens_details':{'cached_tokens':200,'cache_write_tokens':100}}},
            {'model':'gpt-6-luna','usage':{'input_tokens':10000,'output_tokens':2000}})
        self.assertAlmostEqual(result['estimated_total_usd'],.0222545)
        unknown=research.cost_estimate({'model':'gpt-6-luna','status':'unavailable'}, {'model':'gpt-6-luna','usage':{'input_tokens':100}})
        self.assertIsNone(unknown['estimated_total_usd'])
        cached=profile(False)
        cached['expires_at']='2020-01-01T00:00:00+00:00'
        conn=Mock()
        conn.execute.return_value.fetchone.return_value=(cached,)
        generated={**profile(False),'cost':{'estimated_total_usd':0}}
        from unittest.mock import AsyncMock
        with patch.object(report,'_connect',return_value=nullcontext(conn)), \
             patch.object(report,'publish_report',side_effect=lambda value:value), \
             patch.object(report,'build_report',AsyncMock(return_value=generated)) as build, patch.object(report,'save_report'):
            self.assertFalse(report.complete_digest({'accountId':ACCOUNT,'companyId':COMPANY})['cache']['hit'])
        build.assert_awaited_once()
