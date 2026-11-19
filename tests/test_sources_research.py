import unittest
from unittest.mock import AsyncMock, patch

from digest import sources


def parsed_document(text='테스트기업 회사소개 원문입니다. ' * 20, kind='company_brochure'):
    return {'document_id':'a'*64,'document_kind':kind,'structured':{'markdown':'','tables':[]},
            'pages':[{'page_no':1,'text':text}],'parser':{'engine':'fixture'}}


class ResearchSourcesTest(unittest.IsolatedAsyncioTestCase):
    async def test_cited_footer_confirms_homepage_and_survives_followup_timeout(self):
        company = {'name':'테스트기업','bizNo':'1234567890'}
        body = ('<title>테스트기업</title><main>' + '제품과 사업의 상세 설명입니다. '*40 +
                '</main><footer>테스트기업 사업자등록번호 123-45-67890</footer>').encode()
        research = {'summary':'공식홈페이지: https://example.org/',
                    'citations':[{'url':'https://example.org/contact'}]}
        result = {'sources':[],'gaps':[],'logo':{'image_url':'fixture'}}
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                'https://example.org/contact',200,{'content-type':'text/html'},body))):
            await sources.collect_research_pages(company,research,result)
        self.assertTrue(result['sources'][0]['company_identity_verified'])
        self.assertNotIn('123-45-67890',result['sources'][0]['text'])
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock()) as fetch, \
             patch.object(sources,'collect_website',AsyncMock(side_effect=TimeoutError)):
            enriched = await sources.discover_official_homepage(company,research,result)
        fetch.assert_not_awaited()
        self.assertEqual(enriched['homepage'],'https://example.org/')
        self.assertEqual(result['sources'][0]['kind'],'official_website')
        self.assertIn('website_collection_incomplete',result['gaps'])

    async def test_wrong_business_number_cannot_promote_same_name_site(self):
        company = {'name':'테스트기업','bizNo':'1234567890'}
        body = ('<title>테스트기업</title><main>'+'테스트기업 사업 설명입니다. '*50+
                '</main><footer>사업자등록번호 999-99-99999 copyright</footer>').encode()
        result = {'sources':[],'gaps':[]}
        research = {'summary':'공식홈페이지: https://example.org/','citations':[{'url':'https://example.org/'}]}
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                'https://example.org/',200,{'content-type':'text/html'},body))):
            enriched = await sources.discover_official_homepage(company,research,result)
        self.assertNotIn('homepage',enriched)
        self.assertIn('discovered_homepage_identity_unconfirmed',result['gaps'])

    async def test_browser_recovers_cited_js_original_without_promoting_wrong_host(self):
        company = {'name':'테스트기업','bizNo':'1234567890'}
        research = {'summary':'공식홈페이지: https://example.org/',
                    'citations':[{'url':'https://example.org/products'}]}
        rendered = {'url':'https://example.org/products','title':'테스트기업',
                    'text':'테스트기업 사업자등록번호 123-45-67890 제품 설명입니다. '*20,'crawler':'stealth_browser'}
        async def collect(rendered_value):
            result = {'sources':[],'gaps':[]}
            with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                    'https://example.org/products',200,{'content-type':'text/html'},b'<main id="app"></main>'))), \
                 patch('digest.browser.render_page',AsyncMock(return_value=rendered_value)):
                await sources.collect_research_pages(company,research,result)
            return result
        recovered = await collect(rendered)
        self.assertTrue(recovered['sources'][0]['company_identity_verified'])
        self.assertEqual(recovered['research_page_results'][0]['crawler'],'stealth_browser')
        rejected = await collect({**rendered,'url':'https://other.example/products'})
        self.assertEqual(rejected['sources'],[])
        self.assertEqual(rejected['research_page_results'][0]['status'],'identity_unconfirmed')

    async def test_browser_failure_retains_readable_static_original(self):
        result = {'sources':[],'gaps':[]}
        body = ('<main>'+'테스트기업 제품에 관한 설명입니다. '*8+'</main>').encode()
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                'https://example.org/products',200,{'content-type':'text/html'},body))), \
             patch('digest.browser.render_page',AsyncMock(side_effect=ValueError('unavailable'))):
            await sources.collect_research_pages({'name':'테스트기업','homepage':'https://example.org/'},
                {'citations':[{'url':'https://example.org/products'}]},result)
        self.assertEqual(len(result['sources']),1)
        self.assertEqual(result['research_page_results'][0]['browser_status'],'unavailable')

    async def test_tracking_variants_do_not_duplicate_originals_or_source_ids(self):
        result = {"sources": [], "gaps": []}
        fetch = AsyncMock(return_value=('https://example.org/about',200,{'content-type':'text/html'},('테스트기업 공식 사업 설명입니다. '*20).encode()))
        with patch.object(sources.OfficialWeb,'fetch',new=fetch):
            await sources.collect_research_pages({'name':'테스트기업'}, {'citations':[
                {'url':'https://example.org/about?utm_source=one'},
                {'url':'https://example.org/about?utm_source=two'}]},result)
        self.assertEqual(len(result['sources']),1)
        self.assertEqual(fetch.await_count,1)

    async def test_registered_english_name_matches_original_partner_page(self):
        result = {"sources": [], "gaps": []}
        text = 'ASPENS CO LTD provides product lifecycle management implementation and training services. ' * 2
        with patch.object(sources.OfficialWeb, 'fetch', new=AsyncMock(return_value=(
                'https://partner.example/aspens', 200, {'content-type': 'text/html'}, text.encode()))):
            await sources.collect_research_pages({'name': '아스펜스 주식회사', 'nameEn': 'ASPENS Co.,Ltd.'},
                {'citations': [{'url': 'https://partner.example/aspens'}]}, result)
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual(result['research_page_results'][0]['status'], 'collected')

    async def test_one_character_name_never_confirms_another_company(self):
        result = {"sources": [], "gaps": []}
        with patch.object(sources.OfficialWeb, 'fetch', new=AsyncMock(return_value=(
                'https://example.org', 200, {'content-type': 'text/html'}, ('홍천그룹 회사 소개입니다. ' * 20).encode()))):
            await sources.collect_research_pages({'name': '홍'}, {'citations': [{'url': 'https://example.org'}]}, result)
        self.assertEqual(result['sources'], [])
        self.assertEqual(result['research_page_results'][0]['status'], 'identity_unconfirmed')

    async def test_pdf_original_and_access_failure_are_distinguished(self):
        result = {"sources": [], "gaps": []}
        with patch.object(sources.OfficialWeb, 'fetch', new=AsyncMock(side_effect=[
                ('https://example.org/report.pdf', 200, {'content-type': 'application/pdf'}, b'%PDF-fixture'),
                ValueError('robots disallow')])), patch.object(sources, 'register_pdf', new=AsyncMock(return_value=parsed_document())):
            await sources.collect_research_pages({'name': '테스트기업'}, {'citations': [
                {'url': 'https://example.org/report.pdf'}, {'url': 'https://example.org/blocked'}]}, result)
        self.assertEqual(len(result['sources']), 1)
        self.assertEqual([x['status'] for x in result['research_page_results']], ['collected', 'access_restricted'])

    async def test_external_download_page_supplies_brochure_without_homepage(self):
        result = {'sources':[],'gaps':[]}
        html = b'<main><a href="/download?id=17">Company Profile PDF</a></main>'
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(side_effect=[
                ('https://university.example/jobs',200,{'content-type':'text/html'},html),
                ('https://university.example/download?id=17',200,{'content-type':'application/pdf'},b'%PDF-fixture')])), \
             patch.object(sources,'register_pdf',AsyncMock(return_value=parsed_document())):
            await sources.collect_research_pages({'name':'테스트기업'},
                {'citations':[{'url':'https://university.example/jobs'}]},result)
        self.assertEqual(result['sources'][0]['kind'],'company_brochure')
        self.assertEqual(result['sources'][0]['page_no'],1)
        self.assertEqual(result['documents'][0]['report_year'],None)
        self.assertFalse(result.get('ir_materials'))

    async def test_external_pdf_of_a_different_company_is_not_evidence(self):
        result = {'sources':[],'gaps':[]}
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                'https://files.example/ir.pdf',200,{'content-type':'application/pdf'},b'%PDF-fixture'))), \
             patch.object(sources,'register_pdf',AsyncMock(return_value=parsed_document('다른기업의 원문입니다. '*30,'issuer_ir_pdf'))):
            await sources.collect_research_pages({'name':'테스트기업'},
                {'citations':[{'url':'https://files.example/ir.pdf'}]},result)
        self.assertEqual(result['sources'],[])
        self.assertEqual(result['documents'][0]['state'],'PARSED_VALIDATION_FAILED')

    async def test_verified_external_ir_keeps_its_actual_reporting_period(self):
        result = {'sources':[],'gaps':[]}
        with patch.object(sources.OfficialWeb,'fetch',AsyncMock(return_value=(
                'https://files.example/ir.pdf',200,{'content-type':'application/pdf'},b'%PDF-fixture'))), \
             patch.object(sources,'register_pdf',AsyncMock(return_value=parsed_document('테스트기업 사업자등록번호 123-45-67890 실적 자료입니다. '*20,'issuer_ir_pdf'))):
            await sources.collect_research_pages({'name':'테스트기업','bizNo':'1234567890'},
                {'citations':[{'url':'https://files.example/ir.pdf','title':'IR 2025년 3분기'}]},result)
        self.assertTrue(result['ir_materials'][0]['verified'])
        self.assertEqual(result['ir_materials'][0]['report_year'],2025)
        self.assertEqual(result['sources'][0]['report_quarter'],3)

    async def test_official_ir_download_uses_notice_identity_when_cover_is_an_image(self):
        result = {'sources':[],'gaps':[]}
        candidate = {'url':'https://company.example/download?nonce=abc','source_url':'https://company.example/ir',
                     'title':'테스트기업-2025년도-3분기-IR자료.pdf','context':'기업설명회 IR 자료','kind':'issuer_ir_pdf'}
        with patch.object(sources,'register_pdf',AsyncMock(return_value=parsed_document('매출액과 영업이익 원문입니다. '*20,'issuer_ir_pdf'))):
            await sources.append_pdf_sources({'name':'테스트기업','homepage':'https://company.example/'},result,
                b'%PDF-fixture',candidate,candidate['url'],'https://company.example/')
        self.assertEqual(result['sources'][0]['kind'],'issuer_ir_pdf')
        self.assertEqual(result['sources'][0]['page_url'],'https://company.example/ir#page=1')
        self.assertEqual(result['sources'][0]['report_year'],2025)
        self.assertEqual(result['sources'][0]['report_quarter'],3)
        self.assertFalse(result.get('ir_materials'))  # Do not publish an expiring nonce URL.
