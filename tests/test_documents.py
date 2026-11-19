import tempfile
from pathlib import Path
import unittest
from unittest.mock import AsyncMock,patch
from digest.documents import document_kind,register_pdf


class DocumentRegistryTest(unittest.IsolatedAsyncioTestCase):
    def test_brochure_and_vendor_product_pdf_are_not_formal_ir(self):
        self.assertEqual(document_kind('회사소개서 다운로드','https://example.org/profile.pdf'),'company_brochure')
        self.assertEqual(document_kind('SIMULIA Introduction','https://example.org/SIMULIA_Introduction.pdf'),'product_document')
        self.assertEqual(document_kind('IR 2026년 3분기 실적발표','https://example.org/q3.pdf'),'issuer_ir_pdf')
        self.assertEqual(document_kind('증권사 기업분석 리서치','https://example.org/investor.pdf'),'analyst_report')

    async def test_bytes_versions_and_structured_table_provenance_are_preserved(self):
        candidate={'title':'회사소개서','source_url':'https://example.org/about'}
        structured={'engine_used':'pdfplumber','markdown':'회사 자료의 본문과 표입니다.',
                    'raw_json':{'pages':[]},'tables':[{'page':2,'bounding_box':[1,2,3,4],'rows':[['항목','금액'],['매출액','100']]}]}
        with tempfile.TemporaryDirectory() as directory,patch.dict('os.environ',{'DIGEST_DOCUMENT_DIR':directory}), \
             patch('digest.documents.structured_parse',AsyncMock(return_value=structured)), \
             patch('digest.documents.pdf_pages',AsyncMock(return_value=[{'page_no':1,'text':'회사소개 원문입니다.'}])):
            first=await register_pdf(b'%PDF-first',candidate,'https://example.org/file.pdf?id=1&year=2026')
            second=await register_pdf(b'%PDF-updated',candidate,'https://example.org/file.pdf?id=1&year=2026')
            self.assertNotEqual(first['content_sha256'],second['content_sha256'])
            self.assertTrue(Path(first['file_path']).exists())
            self.assertTrue(Path(second['file_path']).exists())
            self.assertEqual(first['structured']['tables'][0]['page'],2)
            self.assertEqual(first['structured']['tables'][0]['bounding_box'],[1,2,3,4])
            self.assertIn('id=1&year=2026',first['download_url'])

    async def test_sparse_image_pdf_is_not_reported_as_fully_readable(self):
        with tempfile.TemporaryDirectory() as directory,patch.dict('os.environ',{'DIGEST_DOCUMENT_DIR':directory}), \
             patch('digest.documents.structured_parse',AsyncMock(return_value={'engine_used':'pdfplumber','markdown':'● ●','tables':[],'raw_json':{}})), \
             patch('digest.documents.pdf_pages',AsyncMock(return_value=[{'page_no':n,'text':''} for n in range(1,4)])):
            document=await register_pdf(b'%PDF-image',{'title':'회사소개서','source_url':'https://example.org/'},'https://example.org/file.pdf')
        self.assertEqual(document['state'],'PARSED_PARTIAL_NEEDS_OCR')
        self.assertTrue(document['text_coverage']['requires_ocr'])
