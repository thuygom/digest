import asyncio
import unittest
from unittest.mock import AsyncMock,patch
from bs4 import BeautifulSoup

from digest import sources,logos


class LogoStoreTest(unittest.IsolatedAsyncioTestCase):
    def test_store_keys_match_the_store(self):
        self.assertEqual(logos.store_keys({'bizNo':'123-45-67890','homepage':'https://www.example.co.kr/about','name':'(주) 예시 상사'}),
                         ['biz:1234567890','host:example.co.kr','name:예시상사'])

    async def test_stored_logo_skips_collection(self):
        stored={'image_url':'https://example.org/logo.svg','data_url':'data:image/svg+xml;base64,AA==','source_url':'https://example.org/',
                'method':'official_brand_image','store_key':'biz','store_homepage':'https://example.org/'}
        result={'logo':None}
        with patch.object(logos,'stored_logo',return_value=stored),patch.object(sources.OfficialWeb,'fetch',AsyncMock(side_effect=AssertionError)):
            await logos.collect_logo({'homepage':'https://example.org/','bizNo':'1234567890'},result)
        self.assertEqual(('official_brand_image','logo_store'),(result['logo']['method'],result['logo_collection']['source']))
        self.assertNotIn('store_key',result['logo'])

    async def test_missing_store_row_falls_back_to_own_collection(self):
        result={'logo':None}
        with patch.object(logos,'stored_logo',return_value=None),patch.object(sources.OfficialWeb,'fetch',AsyncMock(side_effect=OSError)), \
                patch('digest.browser.capture_brand',AsyncMock(side_effect=OSError)):
            await logos.collect_logo({'homepage':'https://example.org/'},result)
        self.assertEqual('not_found',result['logo_collection']['status'])


class LogoTest(unittest.IsolatedAsyncioTestCase):
    def test_company_logo_lazy_image_without_favicon_partner_or_hero(self):
        html='''<header><img data-src="/brand.png" alt="company logo"><img src="/partner-logo.png"></header>
        <meta property="og:image" content="/hero.jpg"><link rel="shortcut icon" href="/icon.png">'''
        found=logos.candidates(BeautifulSoup(html,'html.parser'),'https://example.org/')
        self.assertEqual({x[1] for x in found},{'https://example.org/brand.png'})

    def test_client_grid_logos_are_not_the_company_logo(self):
        html='''<header><h1 class="branding"><a class="branding__link" href="/"></a></h1></header>
        <div class="main-client__logo"><img class="main-client__img" alt="프로젝트명 로고 이미지" src="/file/logo/a_로고.png"></div>
        <ul class="partners"><li><img src="/img/b-logo.png" alt="B"></li></ul>'''
        found=logos.candidates(BeautifulSoup(html,'html.parser'),'https://example.org/')
        self.assertEqual(found,[])

    async def test_header_logo_painted_by_site_css_beats_state_variants(self):
        html=b'''<link rel="stylesheet" href="/js/plugin/slick.css"><link rel="stylesheet" href="/css/style.css">
        <header><h1 class="branding"><a class="branding__link" href="/"></a></h1></header>'''
        css=(b'.header.floating .branding__link{background:url("../images/logo_gray.svg") no-repeat}'
             b'.branding__link{display:block;background:url("../images/logo.svg") no-repeat center}')
        fetched=[]
        async def fetch(self,url,**kwargs):
            fetched.append(url)
            if url.endswith('style.css'):return url,200,{'content-type':'text/css'},css
            if url.endswith('logo.svg'):return url,200,{'content-type':'image/svg+xml'},b'<svg xmlns="http://www.w3.org/2000/svg"/>'
            if url.endswith('slick.css'):return url,200,{'content-type':'text/css'},b'.slick{}'
            return url,200,{'content-type':'text/html'},html
        result={'logo':None}
        with patch.object(sources.OfficialWeb,'fetch',fetch),patch('digest.browser.capture_brand',AsyncMock(side_effect=OSError)):
            await logos.collect_logo({'homepage':'https://example.org/'},result)
        self.assertEqual(result['logo']['method'],'header_brand_css')
        self.assertEqual(result['logo']['image_url'],'https://example.org/images/logo.svg')
        self.assertLess(fetched.index('https://example.org/css/style.css'),
                        fetched.index('https://example.org/js/plugin/slick.css') if 'https://example.org/js/plugin/slick.css' in fetched else len(fetched))

    async def test_white_logo_for_dark_headers_falls_back_to_the_gray_variant(self):
        html=b'''<link rel="stylesheet" href="/css/style.css"><header><h1 class="branding"><a class="branding__link" href="/"></a></h1></header>'''
        css=(b'.branding__link{background:url("../images/logo.svg")}'
             b'.header.floating .branding__link{background:url("../images/logo_gray.svg")}')
        white=b'<svg><style>.st0{fill:#1268B3;}.st1{fill:#FFFFFF;}</style><path class="st0"/><path class="st1"/><path class="st1"/></svg>'
        gray=white.replace(b'#FFFFFF',b'#69747A')
        async def fetch(self,url,**kwargs):
            if url.endswith('style.css'):return url,200,{'content-type':'text/css'},css
            if url.endswith('logo.svg'):return url,200,{'content-type':'image/svg+xml'},white
            if url.endswith('logo_gray.svg'):return url,200,{'content-type':'image/svg+xml'},gray
            return url,200,{'content-type':'text/html'},html
        result={'logo':None}
        with patch.object(sources.OfficialWeb,'fetch',fetch),patch('digest.browser.capture_brand',AsyncMock(side_effect=OSError)):
            await logos.collect_logo({'homepage':'https://example.org/'},result)
        self.assertEqual(result['logo']['image_url'],'https://example.org/images/logo_gray.svg')
        self.assertEqual(result['logo_collection']['skipped_light_svg'],['https://example.org/images/logo.svg'])

    async def test_logo_is_saved_before_long_document_collection_times_out(self):
        async def fetch(self,url,**kwargs):
            if url.endswith('brand.png'):return url,200,{'content-type':'image/png'},b'\x89PNG\r\n\x1a\nfixture'
            return url,200,{'content-type':'text/html'},b'<header><img src="/brand.png" alt="logo"></header>'
        with patch.object(sources.OfficialWeb,'fetch',fetch), \
             patch.object(sources,'collect_website',AsyncMock(side_effect=asyncio.TimeoutError)), \
             patch.object(sources,'collect_dart',AsyncMock()):
            result=await sources.collect({'homepage':'https://example.org/'},2026,3)
        self.assertTrue(result['logo']['data_url'].startswith('data:image/png;base64,'))
        self.assertIn('website_collection_incomplete',result['gaps'])

    async def test_css_svg_browser_capture_is_acquired_when_static_images_missing(self):
        async def fetch(self,url,**kwargs):return url,200,{'content-type':'text/html'},b'<html></html>'
        captured={'url':'https://example.org/','status_code':200,'brand_assets':[{
            'method':'browser_brand_capture','data_url':'data:image/png;base64,iVBORw0KGgpmaXh0dXJl'}]}
        result={'logo':None}
        with patch.object(sources.OfficialWeb,'fetch',fetch),patch('digest.browser.capture_brand',AsyncMock(return_value=captured)):
            await logos.collect_logo({'homepage':'https://example.org/'},result)
        self.assertEqual(result['logo']['method'],'browser_brand_capture')
        self.assertEqual(result['logo_collection']['status'],'acquired')
