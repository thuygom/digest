"""Exercise public replacements with real parsers, Chromium and PostgreSQL."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from digest import browser, documents, report, server, sources
from scripts.setup import setup
from test_quality import substantial_report


class SetupTest(unittest.TestCase):
    def test_credentials_are_unique_private_and_preserved(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory)/'first', Path(directory)/'second'
            setup(first); setup(second)
            token = first/'.secrets/api_token'
            original = token.read_bytes()
            self.assertNotEqual(original, (second/'.secrets/api_token').read_bytes())
            (first/'.secrets/openai_key').write_text('fixture-user-key')
            setup(first)
            self.assertEqual(token.read_bytes(), original)
            self.assertEqual((first/'.secrets/openai_key').read_text(), 'fixture-user-key')
            if os.name == 'posix':
                self.assertEqual(token.stat().st_mode & 0o777, 0o600)
                self.assertEqual(token.parent.stat().st_mode & 0o777, 0o700)
            self.assertNotIn(original.decode().strip(), (first/'.env').read_text())


class RealPdfTest(unittest.IsolatedAsyncioTestCase):
    async def test_text_and_table_have_physical_page_coordinates(self):
        from pypdf import PdfWriter
        from pypdf.generic import DictionaryObject, NameObject, DecodedStreamObject
        writer = PdfWriter()
        page = writer.add_blank_page(width=300, height=300)
        font = DictionaryObject({NameObject('/Type'):NameObject('/Font'),
            NameObject('/Subtype'):NameObject('/Type1'),NameObject('/BaseFont'):NameObject('/Helvetica')})
        page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'):DictionaryObject({NameObject('/F1'):font})})
        content = DecodedStreamObject()
        content.set_data(b'10 100 m 210 100 l S 10 140 m 210 140 l S 10 180 m 210 180 l S '
            b'10 100 m 10 180 l S 110 100 m 110 180 l S 210 100 m 210 180 l S '
            b'BT /F1 12 Tf 20 155 Td (Item) Tj ET BT /F1 12 Tf 120 155 Td (Value) Tj ET '
            b'BT /F1 12 Tf 20 115 Td (Revenue) Tj ET BT /F1 12 Tf 120 115 Td (100) Tj ET')
        page[NameObject('/Contents')] = writer._add_object(content)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'fixture.pdf'
            writer.write(path)
            result = await documents.structured_parse(path)
            self.assertEqual(result['engine_used'], 'pdfplumber')
            self.assertIn('Revenue', result['markdown'])
            self.assertEqual(result['tables'][0]['rows'], [['Item','Value'],['Revenue','100']])
            self.assertEqual(result['tables'][0]['page'], 1)
            self.assertEqual(result['tables'][0]['bounding_box'], [10,120,210,200])
            self.assertEqual(await documents.structured_parse(path), result)
            pages = await documents.pdf_pages(path.read_bytes())
            self.assertEqual(pages[0]['page_no'], 1)
            self.assertIn('Revenue', pages[0]['text'])


@unittest.skipUnless(os.getenv('DIGEST_BROWSER_TEST') == '1', 'Chromium integration disabled')
class RealBrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_js_is_rendered_and_private_requests_are_blocked(self):
        fetched = []
        async def public(url):
            if not url.startswith('https://example.org/'):
                raise ValueError('private fixture target')
            return '93.184.215.14'
        async def fetch(web, url, **kwargs):
            await sources.assert_public_url(url)
            fetched.append(url)
            if url.endswith('/app.js'):
                body = b"document.querySelector('main').innerHTML='<p>Rendered company</p><a href=\"/product\">Product</a>';fetch('http://127.0.0.1:9104/health').catch(()=>{});"
                return url,200,{'content-type':'application/javascript'},body
            return url,200,{'content-type':'text/html'},b'<title>Fixture</title><main></main><script src="/app.js"></script>'
        with patch.object(sources,'assert_public_url',side_effect=public), patch.object(sources.OfficialWeb,'fetch',new=fetch):
            result = await browser.render_page('https://example.org/')
        self.assertIn('Rendered company',result['text'])
        self.assertEqual(result['links'][0]['url'],'https://example.org/product')
        self.assertIn('https://example.org/app.js',fetched)
        self.assertTrue(all(url.startswith('https://example.org/') for url in fetched))


@unittest.skipUnless(os.getenv('TEST_DIGEST_DATABASE_URL_FILE'), 'integration DSN not configured')
class ReportIntegrationTest(unittest.TestCase):
    def test_cli_generation_publication_and_cache_with_real_database(self):
        import psycopg
        dsn = Path(os.environ['TEST_DIGEST_DATABASE_URL_FILE']).read_text().strip()
        account, company = str(uuid4()), str(uuid4())
        fixture = substantial_report()
        for index, source in enumerate(fixture['sources']):
            source.update(source_id=f'fixture-{index}',title='Synthetic public company',text='')
        for section in fixture['report']['sections']:
            for index, claim in enumerate(section['claims']):
                fixture['sources'][index]['text'] += claim['text']+' '
                claim['evidence'] = [{'source_id':f'fixture-{index}','quote':claim['text']}]
        collected = {'sources':fixture['sources'],'logo':None,'gaps':[],'ir_materials':[]}
        requests = []
        def respond(request):
            self.assertEqual(str(request.url), 'https://api.openai.com/v1/responses')
            body = json.loads(request.content)
            self.assertNotIn(account, json.dumps(body))
            self.assertFalse(body['store'])
            requests.append(body)
            return httpx.Response(200,json={'output_text':json.dumps(fixture['report']),
                'usage':{'input_tokens':100,'output_tokens':100}})
        client_type = httpx.AsyncClient
        process = server.Server(('127.0.0.1',0),'fixture-service-token')
        worker = threading.Thread(target=process.serve_forever,daemon=True)
        worker.start()
        base = 'http://127.0.0.1:'+str(process.server_address[1])
        try:
            with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'DIGEST_DATABASE_URL':dsn,'OPENAI_API_KEY':'fixture-model-key',
                'DIGEST_API_TOKEN':'fixture-service-token','DIGEST_PUBLIC_BASE_URL':base,
                'DIGEST_EVIDENCE_DIR':directory+'/evidence','DIGEST_PUBLIC_DIR':directory+'/public',
                'DIGEST_ISOLATE':'0','DIGEST_INSIGHT':'0','DIGEST_SOURCE_SELECT':'0','DIGEST_SNAPSHOT':'0'
            }), patch.object(report,'collect',AsyncMock(return_value=deepcopy(collected))), \
                patch.object(report.httpx,'AsyncClient',side_effect=lambda **kw:client_type(transport=httpx.MockTransport(respond),**kw)):
                payload = {'accountId':account,'companyId':company,'report_year':2025,'report_quarter':3,
                    'company':{'name':'Synthetic Fixture Company','homepage':'https://company.example/'}}
                path = Path(directory)/'request.json'
                path.write_text(json.dumps(payload))
                output = Path(directory)/'result'
                run = subprocess.run([sys.executable,'-m','digest.cli','--request',str(path),'--url',base,'--output',str(output)],capture_output=True,text=True,timeout=30)
                self.assertEqual(run.returncode,0,run.stderr)
                result = json.loads(output.with_suffix('.json').read_text())
                self.assertFalse(result['cache']['hit'])
                self.assertTrue(result['quality']['passed'], result['quality'])
                self.assertTrue(result['report_is_deliverable'])
                self.assertEqual(len(requests),2)
                with httpx.Client(trust_env=False) as client:
                    cached = client.post(base+report.ENDPOINT,json=payload,headers={'Authorization':'Bearer fixture-service-token'})
                    self.assertEqual(cached.status_code,200)
                    self.assertTrue(cached.json()['cache']['hit'])
                    self.assertEqual(len(requests),2)
                    html = client.get(result['report_url'])
                    self.assertEqual(html.status_code,200)
                    for private in (account,'fixture-service-token','fixture-model-key','evidence_file'):
                        self.assertNotIn(private,html.text)
                    self.assertIn('Digest',html.text)
                    self.assertEqual(client.post(base+report.ENDPOINT,json=payload).status_code,401)
        finally:
            process.shutdown(); process.server_close(); worker.join(timeout=2)
            with psycopg.connect(dsn) as conn:
                conn.execute('DELETE FROM digest.ir_cache WHERE account_id=%s',(account,))
                conn.execute('DELETE FROM digest.ir_report_versions WHERE account_id=%s',(account,))
