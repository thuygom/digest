import json
from pathlib import Path
import tempfile
import unittest

import httpx

from digest.batch import run, request_company


class BatchTest(unittest.TestCase):
    def test_search_citations_without_original_are_collection_failure(self):
        with httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(lambda request: httpx.Response(
                200, json={"report": {"status": "no_sources"}, "web_research": {"citations": [{"url": "https://example.org"}]}}))) as client:
            self.assertEqual(request_company(client, {})["status"], "collection_failed")

    def test_transport_recovery_keeps_cost_unknown(self):
        calls = []
        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                raise httpx.ReadTimeout("interrupted", request=request)
            return httpx.Response(200, json={"cache": {"hit": True, "openai_request_cost_usd": 0}})
        with httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(handler)) as client:
            result = request_company(client, {}, sleep=lambda _: None)
        self.assertEqual(len(calls), 2)
        self.assertIsNone(result["request_cost_usd"])

    def test_busy_wait_and_cached_cost(self):
        calls = []
        def handler(request):
            calls.append(request)
            if len(calls) == 1:
                return httpx.Response(409, json={"error": {"code": "DIGEST_BUSY"}})
            return httpx.Response(200, json={"report_is_deliverable": True,
                "cache": {"hit": True, "openai_request_cost_usd": 0}, "cost": {"estimated_total_usd": 99}})
        sleeps = []
        with httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(handler)) as client:
            result = request_company(client, {}, sleep=sleeps.append)
        self.assertEqual((len(calls), sleeps), (2, [30]))
        self.assertEqual((result["status"], result["request_cost_usd"]), ("published", 0))

    def test_failure_continues_and_restart_skips_completed_companies(self):
        companies = [{"companyId": "a", "name": "A"}, {"companyId": "b", "name": "B"}]
        calls = []
        def handler(request):
            company = json.loads(request.content)["companyId"]
            calls.append(company)
            return httpx.Response(503, json={"error": {"code": "CACHE_WRITE_FAILED"}}) if company == "a" else httpx.Response(
                200, json={"report_is_deliverable": False, "cache": {"openai_request_cost_usd": .02}})
        with tempfile.TemporaryDirectory() as directory, httpx.Client(base_url="http://fixture", transport=httpx.MockTransport(handler)) as client:
            path = Path(directory) / "state.json"
            run(client, companies, "account", 2026, 3, path)
            state = run(client, companies, "account", 2026, 3, path)
            self.assertEqual(calls, ["a", "b"])
            self.assertEqual(state["counts"], {"failed": 1, "no_data": 1})
            self.assertEqual(state["unknown_cost_count"], 1)
            self.assertEqual(state["known_request_cost_usd"], .02)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(ValueError):
                run(client, companies, "different-account", 2026, 3, path)
