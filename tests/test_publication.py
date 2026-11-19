from copy import deepcopy
import http.client
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from digest import freshness, publication, report, server
from datetime import date
from test_digest import profile, ACCOUNT, COMPANY
from test_quality import substantial_report


def example():
    value = profile(False)
    value['company']['name'] = '(주)테스트기업'
    value.update(substantial_report())
    return value


class PublicationTest(unittest.TestCase):
    def test_old_policy_public_link_is_not_served_after_year_window_changes(self):
        value = example()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'DIGEST_PUBLIC_DIR': directory, 'DIGEST_PUBLIC_BASE_URL': 'https://reports.example.org'}):
            published = publication.publish_report(value)
            path = urlsplit(published['report_url']).path
            self.assertTrue(publication.read_public_report(path))
            with patch.object(freshness, 'today', return_value=date(2027, 1, 1)), \
                 patch.object(publication, 'evidence_today', return_value=date(2027, 1, 1)):
                with self.assertRaises(FileNotFoundError):
                    publication.read_public_report(path)
            self.assertTrue((publication.public_root() / publication.report_path(value)).is_file())
    def test_context_only_brief_has_labeled_provenance_without_private_api_url(self):
        value = example()
        source = report.company_context_source({'name':'테스트기업','industry':'소프트웨어 개발','accountId':'PRIVATE_ACCOUNT'})
        value.update(report=report.context_report(source),sources=[source])
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{
                'DIGEST_PUBLIC_DIR':directory,'DIGEST_PUBLIC_BASE_URL':'https://reports.example.org'}):
            published = publication.publish_report(value)
        self.assertTrue(published['report_is_deliverable'])
        self.assertEqual(published['quality']['report_format'],'brief')
        html = publication.render_report(published)
        self.assertIn('등록된 기업 기본정보',html)
        self.assertNotIn('urn:digest',html)
        self.assertNotIn('PRIVATE_ACCOUNT',html)

    def test_html_has_both_logos_and_never_serializes_account_context(self):
        value = example()
        value['private_notes'] = 'PRIVATE_NOTE_MUST_NOT_APPEAR'
        value['company']['name'] += '<script>alert(1)</script>'
        value['report']['sections'][0]['claims'][0]['evidence'][0]['source_url'] = 'javascript:alert(1)'
        page = publication.render_report(value)
        for present in ('Digest 기업분석 리포트', 'Digest', 'https://example.org/logo.svg', 'font:15.5px/1.75', '&lt;script&gt;'):
            self.assertIn(present, page)
        for absent in (ACCOUNT, COMPANY, 'PRIVATE_NOTE_MUST_NOT_APPEAR', '<script>', 'javascript:', '미확인 항목', '<h2>IR 자료</h2>'):
            self.assertNotIn(absent, page)
        self.assertIn('사업과 주요상품', page)
        self.assertNotIn('<details class="full-report">', page)

    def test_print_mode_changes_only_the_source_list_initial_state(self):
        value = example()
        screen = publication.render_report(value)
        printed = publication.render_report(value, print_mode=True)
        self.assertIn('<details class="sources">', screen)
        self.assertIn('<details class="sources" open>', printed)
        self.assertEqual(printed, screen.replace('<details class="sources">', '<details class="sources" open>', 1))

    def test_publish_path_public_http_and_file_boundaries(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'DIGEST_PUBLIC_DIR': directory, 'DIGEST_PUBLIC_BASE_URL': 'http://reports.example.org:9123'}):
            value = example()
            value['logo']['image_url'] = None  # Browser capture has bytes, no original image URL.
            value['logo']['data_url'] = 'data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aG1sAAAAASUVORK5CYII='
            original = deepcopy(value)
            published = publication.publish_report(value)
            self.assertTrue(published['report_is_deliverable'])
            self.assertTrue(published['logo']['image_url'].endswith('/company-logo.png'))
            logo_path = urlsplit(published['logo']['image_url']).path
            self.assertEqual(publication.read_public_file(logo_path)[1], 'image/png')
            self.assertFalse(published['is_deliverable'])  # PDF availability is unchanged.
            path = urlsplit(published['report_url']).path
            self.assertTrue(path.startswith('/' + COMPANY + '/2025_q3/'))
            self.assertTrue(path.endswith('_2025_q3.html'))
            self.assertEqual(value, original)
            self.assertIn('기업 개요'.encode(), publication.read_public_report(path))
            self.assertIn('사업과 주요상품'.encode(), publication.read_public_report(path))
            self.assertIn('출처 보기'.encode(), publication.read_public_report(path))
            process = server.Server(('127.0.0.1', 0), 'fixture')
            worker = threading.Thread(target=process.serve_forever, daemon=True)
            worker.start()
            try:
                for method in ('GET', 'HEAD'):
                    client = http.client.HTTPConnection(*process.server_address, timeout=3)
                    client.request(method, path)  # public link has no account or API token
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertIn('text/html', response.getheader('Content-Type'))
                    self.assertEqual(response.getheader('Cache-Control'), 'no-store')
                    self.assertEqual(response.getheader('Content-Security-Policy'), publication.REPORT_CSP)
                    body = response.read()
                    self.assertEqual(bool(body), method == 'GET')
                    client.close()
                for forbidden in ('/../key/secret.html', '/%2e%2e/private.json', path.replace('.html','.json'), '/' + COMPANY + '/2025_q3/', '/health/../private'):
                    with self.assertRaises((FileNotFoundError, ValueError)):
                        publication.read_public_report(forbidden)
            finally:
                process.shutdown(); process.server_close(); worker.join(timeout=2)
            with patch.dict(os.environ, {'DIGEST_PUBLIC_BASE_URL': ''}):
                with self.assertRaises(FileNotFoundError):
                    publication.read_public_file(path)

    def test_empty_and_logo_only_results_are_not_published(self):
        with patch.dict(os.environ, {'DIGEST_PUBLIC_BASE_URL': 'https://reports.example.org'}):
            value = publication.publish_report(profile(False))
        self.assertFalse(value['report_is_deliverable'])
        self.assertIsNone(value['report_url'])

    def test_force_refresh_is_ignored_unless_the_operator_switch_is_on(self):
        from unittest.mock import AsyncMock
        cached = example()
        fresh = {**example(), 'cost': {'estimated_total_usd': 0}}
        with patch.object(report, 'read_report', return_value=cached), patch.object(report, 'save_report'), \
             patch.object(report, 'publish_report', side_effect=lambda value: value), \
             patch.object(report, 'build_report', AsyncMock(return_value=fresh)) as build:
            hit = report.complete_digest({'accountId': ACCOUNT, 'companyId': COMPANY})
            ignored = report.complete_digest({'accountId': ACCOUNT, 'companyId': COMPANY, 'force_refresh': True})
            build.assert_not_awaited()
            with patch.dict(os.environ, {'DIGEST_FORCE_REFRESH': '1'}):
                forced = report.complete_digest({'accountId': ACCOUNT, 'companyId': COMPANY, 'force_refresh': True})
        self.assertTrue(hit['cache']['hit'] and ignored['cache']['hit'])
        self.assertFalse(forced['cache']['hit'])
        build.assert_awaited_once()

    def test_a_partly_failed_refresh_keeps_the_complete_cached_report(self):
        from unittest.mock import AsyncMock
        cached = example()
        broken = {**example(), 'cost': {'estimated_total_usd': 0.01}, 'collected_at': 'later'}
        broken['report'] = {**broken['report'], 'analyses': {'news': {'status': 'generation_failed', 'sections': []}}}
        with patch.object(report, 'read_report', return_value=cached), patch.object(report, 'save_report') as save, \
             patch.object(report, 'publish_report', side_effect=lambda value: value), \
             patch.object(report, 'build_report', AsyncMock(return_value=broken)):
            with patch.dict(os.environ, {'DIGEST_FORCE_REFRESH': '1'}):
                kept = report.complete_digest({'accountId': ACCOUNT, 'companyId': COMPANY, 'force_refresh': True})
        save.assert_not_called()
        self.assertEqual('failed_kept_previous', kept['refresh']['status'])
        self.assertEqual(cached['report']['sections'], kept['report']['sections'])

    def test_existing_cache_gains_link_without_recollection_or_ttl_change(self):
        cached = example()
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            'DIGEST_PUBLIC_DIR': directory, 'DIGEST_PUBLIC_BASE_URL': 'https://reports.example.org'}), \
             patch.object(report, 'read_report', return_value=cached), patch.object(report, 'save_report') as save, \
             patch.object(report, 'build_report') as build:
            result = report.complete_digest({'accountId': ACCOUNT, 'companyId': COMPANY})
        self.assertTrue(result['cache']['hit'])
        self.assertTrue(result['report_is_deliverable'])
        self.assertEqual(result['expires_at'], cached['expires_at'])
        build.assert_not_called()
        save.assert_called_once()


class SharedFontTest(unittest.TestCase):
    def test_insight_page_links_the_shared_typeface_instead_of_embedding_it(self):
        from digest import design
        path = design.font_path()
        self.assertRegex(path, r"^/digest-assets/pretendard-[0-9a-f]{12}\.woff2$")
        css = design.font_css()
        self.assertIn(f"url({path})", css)
        self.assertNotIn("base64", css)
        self.assertLess(len(css), 400)

    @patch.dict(os.environ, {"DIGEST_PUBLIC_BASE_URL": "https://example.test"})
    def test_only_the_hashed_font_path_is_served(self):
        from digest import design
        body, media_type = publication.read_public_file(design.font_path())
        self.assertEqual(("font/woff2", design.FONT_FILE.read_bytes()), (media_type, body))
        for wrong in ("/digest-assets/pretendard.woff2", "/digest-assets/pretendard-000000000000.woff2",
                      "/digest-assets/../digest/server.py"):
            with self.assertRaises(FileNotFoundError):
                publication.read_public_file(wrong)
        self.assertIn("font-src 'self'", publication.INSIGHT_CSP_EXTRA)
