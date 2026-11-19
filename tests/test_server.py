"""Real HTTP checks for the independent service boundary; no paid calls."""
import os
os.environ.setdefault("DIGEST_ISOLATE", "0")  # server tests patch functions in this process
import http.client
import json
import threading
import unittest
from datetime import timedelta
from unittest.mock import patch

from digest import report, research, server, sources
from digest.freshness import today


BRIEF_PATH = "/v1/onboarding/company-evidence"
BRIEF_REQUEST = {"accountId": "00000000-0000-4000-8000-000000000001",
                 "companyId": "00000000-0000-4000-8000-000000000002"}


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = server.Server(("127.0.0.1", 0), "fixture-token")
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def request(self, path, body=None, *, token="fixture-token", method="POST"):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read())
        finally:
            connection.close()

    def test_http_health_auth_validation_and_cache_never_generates(self):
        status, value = self.request("/health", method="GET", token=None)
        self.assertEqual((status, value["service"]), (200, "digest"))
        for token in (None, "wrong-token"):
            self.assertEqual(self.request(server.ENDPOINT, "{}", token=token)[0], 401)
        for body in ("[]", "{", "null", ""):
            self.assertEqual(self.request(server.ENDPOINT, body)[0], 400)
        self.assertEqual(self.request(server.ENDPOINT, "x" * 65537)[0], 413)
        self.assertEqual(self.request("/unknown", "{}")[0], 404)
        self.assertEqual(self.request(server.ENDPOINT, "{}")[0], 400)
        with patch.object(server, "lookup_news_profile", return_value=None) as read, \
             patch.object(server, "complete_digest") as generate:
            status, value = self.request(server.CACHE_ENDPOINT, '{"accountId":"fixture"}')
            self.assertEqual((status, value), (200, {"profile": None}))
            read.assert_called_once()
            generate.assert_not_called()

    def test_generation_uses_its_own_route_and_sanitizes_failures(self):
        with patch.object(server, "complete_digest", return_value={"status": "ok"}) as generate:
            self.assertEqual(self.request(server.ENDPOINT, "{}")[0], 200)
            generate.assert_called_once_with({})
        with patch.object(server, "complete_digest", side_effect=RuntimeError("private upstream detail")):
            status, value = self.request(server.ENDPOINT, "{}")
            self.assertEqual(status, 503)
            self.assertNotIn("private", json.dumps(value))



    def test_storage_string_and_private_fields_are_blocked_at_real_http_boundary(self):
        for value in ('items[1]{id}:\n  PRIVATE_STORAGE',{'payload_toon':'PRIVATE_STORAGE'}):
            with patch.object(server,'lookup_news_profile',return_value=value):
                connection=http.client.HTTPConnection(*self.server.server_address,timeout=3)
                try:
                    connection.request('POST',server.CACHE_ENDPOINT,body='{}',headers={
                        'Content-Type':'application/json','Authorization':'Bearer fixture-token'})
                    response=connection.getresponse()
                    self.assertEqual(response.status,500)
                    self.assertTrue(response.getheader('Content-Type').startswith('application/json'))
                    body=response.read()
                    self.assertIsInstance(json.loads(body),dict)
                    self.assertNotIn(b'PRIVATE_STORAGE',body)
                finally:
                    connection.close()
