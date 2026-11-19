import unittest
from unittest.mock import AsyncMock, patch
from digest import sources
from digest import browser
import httpx
import json


class BrowserCollectionTest(unittest.IsolatedAsyncioTestCase):
    def test_ir_download_button_is_discovered_without_executing_javascript(self):
        from bs4 import BeautifulSoup
        soup = BeautifulSoup('''<button onclick="window.location.href='/ir?action=file_download&amp;nonce=abc'">2025년 3분기 IR자료.pdf</button>
            <button onclick="steal(); location.href='/bad.pdf'">IR자료.pdf</button>''','html.parser')
        _, documents, _ = sources.page_assets(soup,'https://example.org/ir','https://example.org/')
        self.assertEqual(len(documents),1)
        self.assertEqual(documents[0]['kind'],'issuer_ir_pdf')
        self.assertFalse(sources.stable_link(documents[0]['url']))

    async def test_digest_browser_requests_explicitly_disable_robots(self):
        calls = []
        def handle(request):
            calls.append(json.loads(request.content))
            return httpx.Response(200,json={'result':{'url':'https://example.org/','text':'public content','page_links':[]}})
        real_client = httpx.AsyncClient
        with patch.object(sources,'assert_public_url',AsyncMock()), \
             patch.object(browser,'paid_crawl_enabled',return_value=True), \
             patch.object(browser.httpx,'AsyncClient',side_effect=lambda **kwargs:real_client(transport=httpx.MockTransport(handle),**kwargs)):
            await browser.capture_brand('https://example.org/')
            await browser.discover_urls('https://example.org/')
            await browser.render_page('https://example.org/')
        self.assertEqual(len(calls),3)
        self.assertTrue(all(call['respect_robots'] is False for call in calls))

    async def test_ego_lite_first_then_firecrawl_or_local_chain(self):
        # (paid connector on, server, ego answer) -> crawler calls in order
        cases = [
            (False, "new", "ok", ["ego_lite"]),
            (True, "new", "ok", ["ego_lite"]),
            (True, "new", "blocked", ["ego_lite", "firecrawl"]),
            (True, "new", "empty", ["ego_lite", "firecrawl"]),
            (False, "new", "blocked", ["ego_lite", "auto_local"]),
            (False, "old", None, ["ego_lite", "auto_local", "playwright_stealth"]),
            (True, "old", None, ["ego_lite", "firecrawl"]),
        ]
        for paid, server, ego, expected in cases:
            calls = []
            def handle(request):
                body = json.loads(request.content)
                calls.append(body['crawler'])
                if server == 'old' and body['crawler'] in {'ego_lite', 'auto_local'}:
                    return httpx.Response(400, json={'error': 'unsupported crawler'})
                if body['crawler'] == 'ego_lite' and ego == 'blocked':
                    return httpx.Response(200, json={'result': {'url': 'https://example.org/', 'status_code': 403, 'text': 'Forbidden'}})
                if body['crawler'] == 'ego_lite' and ego == 'empty':
                    return httpx.Response(200, json={'result': {'url': 'https://example.org/', 'status_code': 200, 'text': ''}})
                return httpx.Response(200, json={'result': {'url': 'https://example.org/', 'text': 'content', 'crawler': body['crawler']}})
            real_client = httpx.AsyncClient
            with self.subTest(paid=paid, server=server, ego=ego), patch.object(sources, 'assert_public_url', AsyncMock()), \
                 patch.object(browser, 'paid_crawl_enabled', return_value=paid), \
                 patch.object(browser.httpx, 'AsyncClient', side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw)):
                page = await browser.render_page('https://example.org/')
                self.assertEqual(calls, expected)
                self.assertEqual(page['text'], 'content')
                self.assertEqual([a['crawler'] for a in page['attempts']], expected[:1] if len(expected) > 1 else [])
        with patch.object(browser, 'paid_crawl_enabled', return_value=False), \
             patch.object(browser.httpx, 'AsyncClient', side_effect=lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})), **kw)):
            self.assertEqual(await browser.discover_urls('https://example.org/'), [])

    async def test_direct_fetch_skips_robots_and_still_checks_public_addresses(self):
        calls = []
        def handle(request):
            calls.append(request.url.path)
            return httpx.Response(200,text='public content')
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            with patch.object(sources,'assert_public_url',AsyncMock(return_value='93.184.215.14')) as validate:
                await sources.OfficialWeb(client).fetch('https://example.org/product')
        self.assertEqual(calls,['/product'])
        validate.assert_awaited_once_with('https://example.org/product')

    async def test_download_landing_page_resolves_pdf_with_query_and_parent(self):
        web=AsyncMock()
        web.fetch.side_effect=[('https://example.org/download',200,{'content-type':'text/html'},
            b'<header><a href="/unrelated.pdf">Company Profile</a></header><main><a href="/files/brochure.pdf?id=7">Company Profile</a></main>'),
            ('https://example.org/files/brochure.pdf?id=7',200,{'content-type':'application/pdf'},b'%PDF-complete')]
        *_,candidate=await sources.fetch_document(web,{'url':'https://example.org/download','kind':'company_brochure'},'https://example.org/')
        self.assertEqual(candidate['url'],'https://example.org/files/brochure.pdf?id=7')
        self.assertEqual(candidate['parent_url'],'https://example.org/download')
        self.assertEqual(web.fetch.call_count,2)

    async def test_rendered_product_navigation_is_followed_and_text_is_preserved(self):
        async def fetch(self, url, **kwargs):
            html = '<html><title>기업</title><script src="/app.js"></script><div id="app"></div></html>' if url.endswith('/') else '<html><p>'+('테스트기업 제품의 설계·구축·운영에 관한 상세 설명입니다. '*25)+'</p></html>'
            return url,200,{'content-type':'text/html'},html.encode()
        rendered = {'url':'https://example.org/','title':'기업 소개','text':'테스트기업 사업 제공 방식에 관한 상세 설명입니다. '*40,
                    'links':[{'url':'https://example.org/product','text':'제품 소개'}], 'crawler':'playwright','attempts':[]}
        result = {'sources':[],'ir_materials':[],'logo':None,'gaps':[]}
        with patch.object(sources.OfficialWeb,'fetch',new=fetch), patch('digest.browser.render_page',AsyncMock(return_value=rendered)):
            await sources.collect_website({'homepage':'https://example.org/'},result)
        self.assertEqual(len(result['sources']),2)
        self.assertEqual(result['browser_attempts'][0]['crawler'],'playwright')
        self.assertTrue(any(s['page_url'].endswith('/product') for s in result['sources']))

    async def test_disabled_firecrawl_never_calls_paid_site_map(self):
        async def fetch(self, url, **kwargs):
            html = '<html><p>' + ('회사의 현재 사업을 소개합니다. ' * 20) + '</p></html>'
            return url, 200, {'content-type': 'text/html'}, html.encode()
        result = {'sources': [], 'ir_materials': [], 'logo': None, 'gaps': []}
        with patch.object(sources.OfficialWeb, 'fetch', new=fetch), \
             patch.object(browser, 'paid_crawl_enabled', return_value=False), \
             patch.object(browser, 'discover_urls', AsyncMock(return_value=[])) as paid_map:
            await sources.collect_website({'homepage': 'https://example.org/'}, result)
        # The general map never runs; only the IR map (its own switch, DIGEST_IR_MAP) is asked.
        self.assertEqual([{'force': True, 'search': 'IR'}], [call.kwargs for call in paid_map.await_args_list])
        self.assertEqual(result['site_map']['status'], 'disabled')
        result = {'sources': [], 'ir_materials': [], 'logo': None, 'gaps': []}
        with patch.object(sources.OfficialWeb, 'fetch', new=fetch), patch.dict('os.environ', {'DIGEST_IR_MAP': '0'}), \
             patch.object(browser, 'paid_crawl_enabled', return_value=False), \
             patch.object(browser, 'discover_urls', AsyncMock()) as paid_map:
            await sources.collect_website({'homepage': 'https://example.org/'}, result)
        paid_map.assert_not_awaited()


import os as _os
from unittest.mock import patch as _patch

_CRAWLER = _patch.dict(_os.environ, {"DIGEST_CRAWLER_URL": "http://crawler.test"})


def setUpModule():
    _CRAWLER.start()


def tearDownModule():
    _CRAWLER.stop()
