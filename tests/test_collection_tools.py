import asyncio
import json
import os
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from digest import browser, sources
from digest.tools import available_tools


class CollectionToolsTest(unittest.IsolatedAsyncioTestCase):
    async def test_managed_product_pages_keep_the_local_homepage_catalog_without_deeper_recrawl(self):
        managed = {'status':'completed','pages':[{'url':'https://example.org/assistant/',
                    'title':'Assistant','text':'Assistant provides document answers with source references. '*3,'links':[]}]}
        html = ('<main>문서필터와 문서뷰어를 포함한 회사의 제품 목록입니다. '*5 +
                '<a href="/product-filter">문서필터 제품</a></main>').encode()
        result = {'sources':[],'ir_materials':[],'gaps':[],'logo':None,'_logo_managed_separately':True}
        with patch('digest.browser.collect_company_site',AsyncMock(return_value=managed)), \
             patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                 'https://example.org/',200,{'content-type':'text/html'},html))) as fetch:
            await sources.collect_website({'name':'Example','homepage':'https://example.org/'},result)
        self.assertEqual(fetch.await_count,1)
        self.assertIn('문서필터',' '.join(s['text'] for s in result['sources']))
        self.assertEqual({s['page_url'] for s in result['sources']},
                         {'https://example.org/assistant/','https://example.org/'})

    async def test_managed_homepage_does_not_add_a_duplicate_local_fetch(self):
        managed = {'status':'completed','pages':[{'url':'https://www.example.org/',
                    'title':'Company','text':'The company provides document filters and document viewers. '*3,'links':[]}]}
        result = {'sources':[],'ir_materials':[],'gaps':[],'logo':None,'_logo_managed_separately':True}
        with patch('digest.browser.collect_company_site',AsyncMock(return_value=managed)), \
             patch.object(sources.OfficialWeb,'fetch',AsyncMock()) as fetch:
            await sources.collect_website({'name':'Example','homepage':'https://example.org/'},result)
        fetch.assert_not_awaited()
        self.assertEqual(len(result['sources']),1)

    async def test_independent_collectors_overlap_and_partial_evidence_survives(self):
        entered = set()
        all_started = asyncio.Event()
        async def collect(name, result):
            entered.add(name)
            if len(entered) == 3:
                all_started.set()
            await asyncio.wait_for(all_started.wait(), .5)
            if name == "website":
                raise ValueError("fixture")
            if name == "logo":
                result["logo"] = {"image_url": "https://example.com/logo.png"}
            else:
                result["sources"].append({"source_id": "dart-test", "kind": "financial_statement", "text": "revenue=100"})
                result["metrics"] = {"revenue": {"value": 100, "source_id": "dart-test"}}
        async def logo(company, result):
            await collect("logo", result)
        async def website(company, result):
            await collect("website", result)
        async def dart(company, year, quarter, result):
            await collect("dart", result)
        async def connectors(company, year, quarter, **kwargs):
            self.assertEqual(kwargs["existing"]["metrics"]["revenue"]["value"], 100)
            self.assertEqual(kwargs["existing"]["sources"][0]["source_id"], "dart-test")
            return {"results": [], "tiers": {}}
        config = {"connectors": {"website": {"enabled": True}, "dart": {"enabled": True}}}
        with patch("digest.logos.collect_logo", logo), patch.object(sources, "collect_website", website), \
             patch.object(sources, "collect_dart", dart), patch("connector.core.load_config", return_value=config), \
             patch("connector.core.collect", connectors):
            result = await sources.collect({"name": "Example", "accountId": "private"}, 2026, 3)
        self.assertEqual(entered, {"logo", "website", "dart"})
        self.assertIn("website_collection_incomplete", result["gaps"])
        self.assertEqual(result["metrics"]["revenue"]["value"], 100)
        self.assertIsNotNone(result["logo"])
        self.assertNotIn("private", json.dumps(result["execution"]))
        self.assertEqual(result["execution"]["plans"][0]["concurrency"], 3)

    async def test_digest_sends_public_company_context_to_shared_manager_only(self):
        calls = []
        def handle(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200, json={"result": {"status": "completed", "pages": []}})
        real_client = httpx.AsyncClient
        with patch.dict(os.environ, {"DIGEST_SITE_MANAGER_ENABLED": "1"}), \
             patch.object(sources, "assert_public_url", AsyncMock()), \
             patch.object(browser.httpx, "AsyncClient", side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw)):
            await browser.collect_company_site({"name": "Example", "homepage": "https://example.com", "accountId": "private"},
                                               {"milestones": ["new factory"], "person": "private"})
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0]["company_site"])
        self.assertEqual(calls[0]["research_context"], {"milestones": ["new factory"]})
        self.assertNotIn("private", json.dumps(calls))

    def test_every_connector_is_a_server_bound_tool(self):
        tools = available_tools()
        connectors = [tool for tool in tools if tool["name"].startswith("connector.")]
        self.assertEqual(len(connectors), 42)
        self.assertEqual(len({tool["name"] for tool in tools}), len(tools))
        self.assertTrue(all(tool["inputSchema"]["additionalProperties"] is False for tool in tools))


if __name__ == "__main__":
    unittest.main()


import os as _os
from unittest.mock import patch as _patch

_CRAWLER = _patch.dict(_os.environ, {"DIGEST_CRAWLER_URL": "http://crawler.test", "DIGEST_SNAPSHOT": "0"})


def setUpModule():
    _CRAWLER.start()


def tearDownModule():
    _CRAWLER.stop()
