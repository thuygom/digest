from __future__ import annotations

import asyncio
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from io import BytesIO
import os
import importlib.util
from pathlib import Path
import socket
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4
import zipfile

from bs4 import BeautifulSoup
import httpx

from digest import publication, report as digest, sources

ACCOUNT = "00000000-0000-4000-8000-000000000001"
COMPANY = "00000000-0000-4000-8000-000000000002"


def profile(deliverable=True):
    now = datetime.now(timezone.utc)
    return {"schema_version": digest.SCHEMA_VERSION, "accountId": ACCOUNT, "companyId": COMPANY,
        "pipeline_revision": digest.PIPELINE_REVISION,
        "evidence_window": {"start": digest.evidence_start(digest.evidence_today()).isoformat()},
        "report_year": 2025, "report_quarter": 3, "company": {"name": "테스트기업"},
        "report": {"sections": [], "status": "ok"}, "is_deliverable": deliverable,
        "delivery_reason": "ir_available" if deliverable else "ir_not_found",
        "ir_materials": [{"title": "2025 3분기 실적", "url": "https://example.org/ir.pdf"}] if deliverable else [],
        "logo": {"image_url": "https://example.org/logo.svg"},
        "collected_at": now.isoformat(), "expires_at": (now+timedelta(days=80)).isoformat()}


class DigestTest(unittest.TestCase):
    def test_uncertain_external_company_is_excluded_but_registered_facts_remain(self):
        async def run():
            source={'source_id':'web','page_url':'https://example.org','kind':'web_search_page','published_at':'2026-09-01','text':'동명인 다른 회사의 사업 설명입니다. 동일 법인인지는 확인할 수 없습니다.'}
            draft={'status':'ok','model':'gpt-6-luna','usage':{'input_tokens':100},'sections':[
                {'topic':'company_overview','title':'회사 개요','claims':[{'text':source['text'],
                'evidence':[{'source_id':'web','source_url':source['page_url'],'quote':source['text']}]}]}]}
            disputed={'text':source['text'],'evidence':[{'source_id':'web','source_url':source['page_url'],'quote':source['text']}]}
            draft.update(headline=disputed,key_points=[disputed],insights=[disputed],business_lines=[{**disputed,'name':'다른 회사'}])
            research={'status':'ok','model':'gpt-6-luna','tool_calls':0,'usage':{},'citations':[{'url':source['page_url']}],
                      'summary':'다른 회사와의 법인 동일성은 확인되지 않았습니다.'}
            with patch.object(digest,'fetch_company',AsyncMock(return_value={'name':'테스트기업','industry':'소프트웨어 개발'})), \
                 patch.object(digest,'collect',AsyncMock(return_value={'sources':[source],'ir_materials':[],'logo':None,'gaps':[]})), \
                 patch.object(digest,'load_articles',return_value=[]),patch.object(digest,'load_cached_sources',return_value=([],{})), \
                 patch.object(digest,'analyze_domains',AsyncMock(return_value={})),patch.object(digest,'write_report',AsyncMock(return_value=draft)):
                return await digest.build_report(ACCOUNT,COMPANY,2025,3,{'_previous_research':research})
        result=asyncio.run(run())
        self.assertTrue(result['quality']['passed'])
        self.assertEqual(result['report']['method'],'registered_company_facts')
        self.assertIn('unverified_identity_or_missing_data_in_body',result['report']['excluded_analysis_reasons'])
        self.assertNotIn('동명인 다른 회사',str(result['report']['sections']))
        # The first-screen summary of the excluded analysis must not survive the fallback.
        self.assertNotIn('동명인 다른 회사',str(result['report']))
        self.assertNotIn('다른 회사',publication.render_report({**result,'report_is_deliverable':True}))
        self.assertAlmostEqual(result['cost']['estimated_total_usd'],.00001)

    def test_existing_news_or_company_context_prevents_paid_search(self):
        async def run(company, news):
            with patch.dict(os.environ,{'DIGEST_RESEARCH_POLICY':'existing_first'}), \
                 patch.object(digest,'fetch_company',AsyncMock(return_value=company)), \
                 patch.object(digest,'collect',AsyncMock(return_value={'sources':[],'ir_materials':[],'logo':None,'gaps':[]})), \
                 patch.object(digest,'load_articles',return_value=news),patch.object(digest,'load_cached_sources',return_value=([],{})), \
                 patch.object(httpx,'AsyncClient') as search, \
                 patch.object(digest,'analyze_domains',AsyncMock(return_value={})), \
                 patch.object(digest,'write_report',AsyncMock(return_value={'status':'no_supported_claims','sections':[],'model':'gpt-6-luna','usage':{'input_tokens':100}})):
                result = await digest.build_report(ACCOUNT,COMPANY,2025,3,{})
            search.assert_not_called()
            self.assertTrue(result['quality']['passed'])
            self.assertEqual(result['web_research']['status'],'not_needed')
            self.assertEqual(result['cost']['stages']['web_research']['estimated_usd'],0)
            return result
        context_only = asyncio.run(run({'name':'테스트기업','industry':'소프트웨어 개발'},[]))
        self.assertEqual(context_only['cost']['estimated_total_usd'],0)
        self.assertEqual(context_only['report']['method'],'registered_company_facts')
        asyncio.run(run({'name':'테스트기업'},[{'url':'https://news.example/one','title':'테스트기업의 공개된 협력 소식입니다.','snippet':'공개 기사 내용'}]))

    def test_completed_report_keeps_three_month_ttl_despite_optional_source_failure(self):
        async def build(result):
            with patch.object(digest,"fetch_company",AsyncMock(return_value={"name":"Fixture"})), \
                 patch.object(digest,"collect",AsyncMock(return_value={"sources":[{'source_id':'web','page_url':'https://example.org','kind':'official_website','text':'확인한 기업의 사업 내용입니다.'}],"ir_materials":[],"logo":None,"gaps":["official_page_fetch_failed"]})), \
                 patch.object(digest,"write_report",AsyncMock(return_value=result)), \
                 patch.object(digest,"load_articles",return_value=[]):
                return await digest.build_report(ACCOUNT,COMPANY,2025,3,{})
        for status,sections,days in (("ok",[{"topic":"company_overview","claims":[]}],True),
                                     ("generation_failed",[],False),("no_sources",[],True)):
            value=asyncio.run(build({"status":status,"sections":sections}))
            start=datetime.fromisoformat(value["collected_at"])
            expiry=datetime.fromisoformat(value["expires_at"])
            self.assertEqual(expiry,digest.months_after(start,1) if days else start+timedelta(minutes=10))

    def test_period_and_calendar_ttl(self):
        request = {"accountId": ACCOUNT, "companyId": COMPANY}
        self.assertEqual(digest.period(request, datetime(2026, 1, 3, tzinfo=digest.KST))[2:], (2025, 4))
        self.assertEqual(digest.three_months(datetime(2026, 1, 31, tzinfo=timezone.utc)).isoformat(), "2026-04-30T00:00:00+00:00")
        self.assertEqual(digest.months_after(datetime(2026, 1, 31, tzinfo=timezone.utc), 1).isoformat(), "2026-02-28T00:00:00+00:00")
        self.assertEqual(1, digest.ttl_months())
        for extra in ({"report_quarter": 5}, {"report_year": True}, {"companyId": "invalid"}, {"report_year": 2099}):
            with self.assertRaises(digest.DigestError):
                digest.period({**request, **extra})

    def test_cache_hit_has_no_collection_or_model_call(self):
        with patch.object(digest, "read_report", return_value=profile()), patch.object(digest, "build_report") as build, \
             patch.object(digest, "publish_report", side_effect=lambda value: value):
            self.assertTrue(digest.complete_digest({"accountId": ACCOUNT, "companyId": COMPANY})["cache"]["hit"])
            build.assert_not_called()

    def test_refresh_reuses_only_server_stored_research(self):
        stored = {**profile(False), 'pipeline_revision':'old',
                  'web_research':{'status':'ok','citations':[{'url':'https://example.org/ir'}]}}
        generated = {**profile(False),'cost':{'estimated_total_usd':0}}
        for previous, refresh in [(stored,True),(None,False)]:
            with patch.object(digest,'read_report',return_value=previous), \
                 patch.object(digest,'build_report',AsyncMock(return_value=generated)) as build, \
                 patch.object(digest,'publish_report',side_effect=lambda value:value),patch.object(digest,'save_report'):
                digest.complete_digest({'accountId':ACCOUNT,'companyId':COMPANY,'report_year':2025,'report_quarter':3,
                    'refresh_quality':refresh,'_previous_research':{'summary':'untrusted request field'}})
            self.assertEqual(build.await_args.args[4]['_previous_research'],previous['web_research'] if previous else None)

    def test_evidence_numeric_and_period_checks(self):
        evidence = [{"source_id": "web-1", "page_url": "https://example.org/", "text": "회사의 공식 발표에 따르면 매출은 100억원이다.", "report_year": None, "report_quarter": None}]
        claim = {"text": "매출은 100억원이다.", "evidence": [{"source_id": "web-1", "quote": evidence[0]["text"]}]}
        value = {"sections": [{"topic": "company_overview", "title": "회사 개요", "claims": [claim]}]}
        self.assertEqual(len(digest.validate_report(value, evidence, 2025, 3)["sections"]), 1)
        claim["text"] = "매출은 999억원이다."
        self.assertEqual(digest.validate_report(value, evidence, 2025, 3)["sections"], [])
        claim["text"] = "매출999억원이다."
        self.assertEqual(digest.validate_report(value, evidence, 2025, 3)["sections"], [])
        claim["text"] = "매출은 100억원이다."
        value["sections"][0]["topic"] = "quarter_changes"
        self.assertEqual(digest.validate_report(value, evidence, 2025, 3)["sections"], [])
        evidence[0].update(report_year=2025, report_quarter=3)
        self.assertEqual(len(digest.validate_report(value, evidence, 2025, 3)["sections"]), 1)
        claim["evidence"][0]["source_id"] = "invented"
        self.assertEqual(digest.validate_report(value, evidence, 2025, 3)["sections"], [])

    def test_missing_data_sentences_omit_only_absent_information(self):
        quote='샘플코프는 공급기업으로 선정되었습니다.'
        source={'source_id':'news-1','page_url':'https://example.org','text':quote}
        claim={'text':quote+' 기사 발췌만으로는 계약 규모를 확인할 수 없습니다.',
               'evidence':[{'source_id':'news-1','quote':quote}]}
        value={'sections':[{'topic':'news_highlights','claims':[claim]}]}
        result=digest.validate_report(value,[source],2026,3)
        self.assertEqual(result['sections'][0]['claims'][0]['text'],quote)
        claim['text']=quote+' 동일 법인인지는 확인할 수 없습니다.'
        result=digest.validate_report(value,[source],2026,3)
        self.assertIn('동일 법인',result['sections'][0]['claims'][0]['text'])

    def test_product_identifier_is_not_misread_as_an_unquoted_scalar(self):
        quote = '디지털 트윈은 공장 모델에 설비 데이터를 연결합니다.'
        source = {'source_id':'web-1','page_url':'https://example.org','text':'3DEXPERIENCE 제품입니다. '+quote}
        value = {'sections':[{'topic':'products_services','claims':[{'text':'3DEXPERIENCE 디지털 트윈은 설비 데이터를 연결합니다.',
            'evidence':[{'source_id':'web-1','quote':quote}]}]}]}
        self.assertEqual(len(digest.validate_report(value,[source],2026,3)['sections']),1)
        value['sections'][0]['claims'][0]['text']='설비 데이터 999개를 연결합니다.'
        self.assertEqual(digest.validate_report(value,[source],2026,3)['sections'],[])

    def test_customer_product_pain_is_not_issuer_risk(self):
        evidence=[{"source_id":"web-1","page_url":"https://example.org/","kind":"official_website",
                   "text":"고객사의 데이터가 흩어져 버전 혼선이 발생합니다."}]
        value={"sections":[{"topic":"risks","title":"위험","claims":[{"text":"버전 혼선이 발생합니다.",
            "evidence":[{"source_id":"web-1","quote":evidence[0]["text"]}]}]}]}
        self.assertEqual(digest.validate_report(value,evidence,2025,3)["sections"],[])



    def test_period_never_inferred_from_a_publication_date(self):
        self.assertEqual(sources.document_period("2025년 3분기 실적발표"), (2025,3))
        self.assertEqual(sources.document_period("3Q2025 earnings"), (2025,3))
        self.assertEqual(sources.document_period("2025-10-15 company brochure"), (None,None))

    def test_extract_downloads_and_brand_without_favicon_or_hero(self):
        html = '''<head><meta property="og:image" content="/hero.jpg"><link rel="icon" href="/favicon.ico"></head>
        <header><img src="/logo.svg" alt="회사 로고"></header><a href="/ir">IR</a>
        <a href="/2025_Q3.pdf">2025년 3분기 실적</a><a href="http://localhost/about">About</a>'''
        pages, docs, logos = sources.page_assets(BeautifulSoup(html,"html.parser"), "https://example.org/", "https://example.org/")
        self.assertEqual(len(docs), 1)
        self.assertEqual([item[1] for item in logos], ["https://example.org/logo.svg"])
        self.assertTrue(all("localhost" not in url for _,url in pages))

    def test_meta_refresh_is_a_scoped_page_link(self):
        soup=BeautifulSoup('<meta http-equiv="refresh" content="0; url=/main"><script type="application/ld+json">{"@type":null}</script>',"html.parser")
        pages,_,_=sources.page_assets(soup,"https://example.org/","https://example.org/")
        self.assertEqual(pages,[(4,"https://example.org/main")])

    def test_no_homepage_and_missing_ir_are_persistable_results(self):
        async def run():
            with patch.object(digest,"fetch_company",AsyncMock(return_value={"name":"Fixture"})), \
                 patch.object(digest,"collect",AsyncMock(return_value={"sources":[],"ir_materials":[],"logo":None,"gaps":["homepage_missing"]})), \
                 patch.object(httpx,"AsyncClient") as search, \
                 patch.object(digest,"load_articles",return_value=[]):
                value = await digest.build_report(ACCOUNT,COMPANY,2025,3,{})
                search.assert_not_called()
                return value
        value = asyncio.run(run())
        self.assertFalse(value["is_deliverable"])
        self.assertEqual(value["report"]["method"], "registered_company_facts")
        self.assertTrue(value["quality"]["passed"])
        self.assertEqual(value["quality"]["report_format"], "brief")
        self.assertEqual(value["delivery_reason"], "ir_not_found")
        self.assertGreater(datetime.fromisoformat(value["expires_at"])-datetime.fromisoformat(value["collected_at"]),timedelta(days=27))


class SourceBoundaryTest(unittest.IsolatedAsyncioTestCase):
    async def test_report_defaults_to_luna_and_keeps_an_explicit_override(self):
        calls=[]
        def handle(request):
            import json
            calls.append(json.loads(request.content))
            return httpx.Response(200,json={'output_text':'{"sections":[]}', 'usage':{}})
        real_client=httpx.AsyncClient
        collected={'sources':[{'source_id':'web-1','page_url':'https://example.org/','text':'Fixture official company description.'}]}
        with patch.object(digest,'secret_for_env',return_value='fixture'), \
             patch.object(digest,'record_api_usage'), \
             patch.object(digest.httpx,'AsyncClient',side_effect=lambda **kw:real_client(transport=httpx.MockTransport(handle),**kw)):
            for setting,expected in [('', 'gpt-6-luna'),('explicit-model','explicit-model')]:
                with patch.dict(os.environ,{'DIGEST_MODEL':setting}):
                    result=await digest.write_report({'name':'Fixture'},collected,2025,3,{})
                self.assertEqual(result['model'],expected)
                self.assertEqual(calls[-1]['model'],expected)
                self.assertEqual(calls[-1]['reasoning']['effort'],'medium')

    async def run_stage(self, answers, stage="financial"):
        """write_report against scripted model answers; returns (result, requests seen)."""
        seen = []
        def handle(request):
            import json
            seen.append(json.loads(request.content))
            return httpx.Response(200, json=answers[len(seen) - 1])
        real_client = httpx.AsyncClient
        collected = {'sources': [{'source_id': 'web-1', 'page_url': 'https://example.org/', 'text': 'Fixture official company description.'}]}
        with patch.object(digest, 'secret_for_env', return_value='fixture'), patch.object(digest, 'record_api_usage'), \
             patch.object(digest.httpx, 'AsyncClient', side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw)):
            return await digest.write_report({'name': 'Fixture'}, collected, 2025, 3, {}, stage=stage), seen

    async def test_a_draft_cut_off_by_reasoning_is_retried_once_with_low_reasoning_and_both_calls_are_counted(self):
        cut = {'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'}, 'output_text': '{"sections": [',
               'usage': {'input_tokens': 1000, 'output_tokens': 6000}}
        good = {'output_text': '{"sections":[]}', 'usage': {'input_tokens': 1000, 'output_tokens': 800}}
        result, seen = await self.run_stage([cut, good])
        self.assertEqual([s['reasoning']['effort'] for s in seen], ['medium', 'low'])
        self.assertEqual((result['usage']['input_tokens'], result['usage']['output_tokens']), (2000, 6800))

    async def test_a_second_cut_off_fails_the_stage_but_keeps_the_billed_usage(self):
        cut = {'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'}, 'output_text': '{"sections": [',
               'usage': {'input_tokens': 1000, 'output_tokens': 6000}}
        result, seen = await self.run_stage([cut, cut])
        self.assertEqual(len(seen), 2)
        self.assertEqual(result['status'], 'generation_failed')
        self.assertEqual(result['usage']['output_tokens'], 12000)
        from digest.research import cost_estimate
        total = cost_estimate({'status': 'not_needed', 'model': None}, {'model': 'gpt-6-luna', 'usage': {}, 'analyses': {'financial': result}})
        self.assertIsNotNone(total['stages']['analysis_financial']['estimated_usd'])

    async def test_a_call_that_never_answered_still_has_no_usage_and_an_unknown_cost(self):
        def handle(request):
            raise httpx.ConnectError('down')
        real_client = httpx.AsyncClient
        collected = {'sources': [{'source_id': 'web-1', 'page_url': 'https://example.org/', 'text': 'Fixture official company description.'}]}
        with patch.object(digest, 'secret_for_env', return_value='fixture'), patch.object(digest, 'record_api_usage'), \
             patch.object(digest.httpx, 'AsyncClient', side_effect=lambda **kw: real_client(transport=httpx.MockTransport(handle), **kw)):
            result = await digest.write_report({'name': 'Fixture'}, collected, 2025, 3, {}, stage='financial')
        self.assertEqual((result['status'], result['usage']), ('generation_failed', {}))

    def test_analyst_stage_caps_leave_room_for_reasoning_without_starving_the_input(self):
        from digest.budget import Budget
        caps = digest.OUTPUT_TOKENS
        self.assertTrue(all(caps[s] >= 10000 for s in ("business", "news", "financial", "risk")))
        plan = (5, sum(caps[s] for s in ("business", "news", "financial", "risk")) + caps["synthesis"])
        # Under the 150 KRW target the caps cost about 4% of the per-stage source budget (320k -> ~307k characters).
        # Measured inputs are ~85k tokens (~160k characters), so the ceiling stays far above what is used.
        self.assertGreater(Budget().source_chars(*plan, 20000), 300000)

    def test_merge_usage_adds_calls_and_leaves_a_single_call_alone(self):
        one = {'input_tokens': 5, 'output_tokens': 2, 'input_tokens_details': {'cached_tokens': 1}}
        self.assertIs(digest.merge_usage([one]), one)
        self.assertEqual(digest.merge_usage([]), {})
        merged = digest.merge_usage([one, one])
        self.assertEqual((merged['input_tokens'], merged['output_tokens'], merged['input_tokens_details']['cached_tokens']), (10, 4, 2))

    @unittest.skipUnless(importlib.util.find_spec("pypdf"),"PDF dependency not installed")
    async def test_official_pdf_logo_and_text_collection_without_forwarding_auth(self):
        from pypdf import PdfWriter
        from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        writer=PdfWriter()
        page=writer.add_blank_page(width=300,height=150)
        font=DictionaryObject({NameObject('/Type'):NameObject('/Font'),NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')]=DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
        content=DecodedStreamObject();content.set_data(b'BT /F1 12 Tf 10 20 Td (Fixture company revenue 100) Tj ET')
        page[NameObject('/Contents')]=writer._add_object(content)
        stream=BytesIO();writer.write(stream)
        html='<header><img src="/logo.png" alt="company logo"></header><p>'+('Official company product description. '*5)+'</p><a href="/2025_Q3.pdf">IR 2025년 3분기 실적</a>'
        calls=[]
        def handle(req):
            calls.append(req)
            path=req.url.path
            if path=='/robots.txt': return httpx.Response(200,text='User-agent: *\nAllow: /')
            if path=='/2025_Q3.pdf': return httpx.Response(200,content=stream.getvalue(),headers={'content-type':'application/pdf'})
            if path=='/logo.png': return httpx.Response(200,content=b'\x89PNG\r\n\x1a\nfixture',headers={'content-type':'image/png'})
            return httpx.Response(200,text=html,headers={'content-type':'text/html'})
        real_client=httpx.AsyncClient
        result={'sources':[],'ir_materials':[],'logo':None,'gaps':[]}
        with patch('digest.browser.collect_company_site',AsyncMock(return_value={'status':'local','pages':[]})), \
             patch('digest.browser.discover_urls',AsyncMock(return_value=[])), \
             patch('digest.browser.render_page',AsyncMock(side_effect=ValueError('fixture has no JS content'))), \
             patch.object(sources.httpx,'AsyncClient',side_effect=lambda **kw:real_client(transport=httpx.MockTransport(handle),**kw)), \
             patch.object(sources,'assert_public_url',AsyncMock(return_value='93.184.215.14')),patch.object(sources.asyncio,'sleep',AsyncMock()):
            await sources.collect_website({'name':'Fixture','homepage':'https://example.org/'},result)
        self.assertEqual(len(result['ir_materials']),1)
        self.assertEqual(result['ir_materials'][0]['text_extraction'],'ok')
        self.assertEqual(result['ir_materials'][0]['report_quarter'],3)
        self.assertTrue(any('Fixture company revenue 100' in s['text'] for s in result['sources']))
        self.assertTrue(result['logo'])
        self.assertTrue(all('authorization' not in request.headers for request in calls))
        self.assertTrue(all(request.headers['host']=='example.org' for request in calls))
        self.assertTrue(all(str(request.url.host)=='93.184.215.14' for request in calls))
        self.assertFalse(sources.stable_link('https://example.org/ir.pdf?X-Amz-Signature=fixture'))

    async def test_private_dns_and_credentials_are_rejected(self):
        answer = [(socket.AF_INET,socket.SOCK_STREAM,6,"",("127.0.0.1",443))]
        with patch.object(asyncio.get_running_loop(),"getaddrinfo",AsyncMock(return_value=answer)):
            with self.assertRaises(ValueError): await sources.assert_public_url("https://example.org/")
        with self.assertRaises(ValueError): await sources.assert_public_url("https://user:secret@example.org/")

    async def test_redirect_is_checked_against_official_host(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(302,headers={"location":"http://127.0.0.1/"}))) as client:
            with patch.object(sources,"assert_public_url",AsyncMock(return_value='93.184.215.14')):
                with self.assertRaisesRegex(ValueError,"official site"):
                    await sources.OfficialWeb(client).fetch("https://example.org/",robots=False,site="https://example.org/")

    async def test_company_input_is_required_and_private_fields_are_excluded(self):
        with self.assertRaises(digest.DigestError):
            await digest.fetch_company(ACCOUNT,COMPANY)
        with self.assertRaises(digest.DigestError):
            await digest.fetch_company(ACCOUNT,COMPANY,{'name':'   '})
        value=await digest.fetch_company(ACCOUNT,COMPANY,{'name':' Fixture ',
            'homepage':'https://example.org','token':'PRIVATE_TOKEN','person':{'email':'PRIVATE_EMAIL'}})
        self.assertEqual(value,{'name':'Fixture','homepage':'https://example.org'})
        self.assertNotIn('PRIVATE',str(value))

    async def test_archive_refuses_entity_definitions(self):
        body=BytesIO()
        with zipfile.ZipFile(body,"w") as archive: archive.writestr("report.xml",'<!DOCTYPE x [<!ENTITY x "test">]><DOCUMENT/>')
        with self.assertRaises(ValueError): sources.safe_archive(body.getvalue())


@unittest.skipUnless(os.getenv("TEST_DIGEST_DATABASE_URL_FILE"),"integration DSN not configured")
class QuarterlyPostgresTest(unittest.TestCase):
    def test_quarter_preservation_expiry_retention_link_dedup_and_account_scope(self):
        import psycopg
        from digest.storage import load_document
        dsn=Path(os.environ["TEST_DIGEST_DATABASE_URL_FILE"]).read_text().strip()
        value=profile()
        value.update(accountId=str(uuid4()),companyId=str(uuid4()))
        value["ir_materials"][0]["url"]=f"https://example.org/{uuid4()}.pdf"
        with psycopg.connect(dsn) as conn:
            try:
                digest.save_report(value,conn)
                value.update(report_url='https://reports.example.org/fixture.html',report_is_deliverable=True)
                digest.save_report(value,conn)
                publication=conn.execute("SELECT report_url,report_is_deliverable,q3_toon,q3 FROM digest.ir_cache WHERE account_id=%s AND company_id=%s",(value['accountId'],value['companyId'])).fetchone()
                self.assertEqual(publication[:2],(value['report_url'],True))
                self.assertEqual(load_document(publication[2],publication[3])['report_url'],value['report_url'])
                value["report_quarter"]=4
                value["ir_materials"][0]["title"]="changed title"
                digest.save_report(value,conn)
                row=conn.execute("SELECT q3_toon,q3,q4_toon,q4 FROM digest.ir_cache WHERE account_id=%s AND company_id=%s",(value["accountId"],value["companyId"])).fetchone()
                self.assertEqual(load_document(row[0],row[1])["ir_materials"][0]["title"],"2025 3분기 실적")
                self.assertEqual(load_document(row[2],row[3])["ir_materials"][0]["title"],"changed title")
                raw=conn.execute("SELECT payload_toon,payload_json FROM digest.ir_items WHERE link=%s",(value["ir_materials"][0]["url"],)).fetchone()
                self.assertEqual(load_document(raw[0],raw[1])["title"],"2025 3분기 실적")
                value.update(report_quarter=1,is_deliverable=False,delivery_reason="ir_not_found",ir_materials=[])
                digest.save_report(value,conn)
                self.assertFalse(conn.execute("SELECT is_deliverable FROM digest.ir_cache WHERE account_id=%s AND company_id=%s",(value["accountId"],value["companyId"])).fetchone()[0])
                self.assertEqual(conn.execute("SELECT count(*) FROM digest.ir_cache WHERE account_id=%s AND expires_at<now()",(value["accountId"],)).fetchone()[0],0)
                self.assertEqual(conn.execute("SELECT count(*) FROM digest.ir_cache WHERE account_id=%s AND company_id=%s",(ACCOUNT,value["companyId"])).fetchone()[0],0)
                with patch.object(digest,'_connect',side_effect=lambda:nullcontext(conn)):
                    self.assertIsNotNone(digest.read_report(value['accountId'],value['companyId'],2025,3))
                    self.assertIsNone(digest.lookup_news_profile({'accountId':ACCOUNT,'companyId':value['companyId']}))
                    selected=digest.lookup_news_profile({'accountId':value['accountId'],'companyId':value['companyId']})
                    self.assertEqual(selected['report_quarter'],4)
                value.update(report_quarter=2,collected_at=(datetime.now(timezone.utc)-timedelta(days=100)).isoformat(),
                             expires_at=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat())
                digest.save_report(value,conn)
                with patch.object(digest,'_connect',side_effect=lambda:nullcontext(conn)):
                    self.assertIsNone(digest.read_report(value['accountId'],value['companyId'],2025,2))
                self.assertEqual(conn.execute("SELECT count(*) FROM digest.ir_cache WHERE account_id=%s AND expires_at<now()",(value['accountId'],)).fetchone()[0],1)
            finally:
                conn.rollback()  # fixtures and projected columns never enter the dataset


if __name__ == "__main__": unittest.main()
