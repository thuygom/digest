"""Gateway 502 retries, one generation across processes, and partial refreshes never replacing a full report."""
import asyncio
import multiprocessing
import os
import tempfile
import unittest
from unittest.mock import patch

import httpx

from digest import report, support


class Response:
    def __init__(self, status):
        self.status_code = status


class Client:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), 0

    async def post(self, url, **kwargs):
        self.calls += 1
        return Response(self.statuses.pop(0))


class RetryTest(unittest.TestCase):
    def run_with(self, statuses):
        client = Client(statuses)
        with patch.object(support, "GATEWAY_RETRY_DELAYS", (0, 0)):
            response = asyncio.run(support.post_once_more(client, "http://gateway"))
        return response.status_code, client.calls

    def test_502_and_503_are_retried_twice_504_never(self):
        self.assertEqual((200, 2), self.run_with([502, 200]))
        self.assertEqual((200, 3), self.run_with([503, 502, 200]))
        self.assertEqual((502, 3), self.run_with([502, 502, 502]))
        self.assertEqual((504, 1), self.run_with([504, 200]))
        self.assertEqual((429, 1), self.run_with([429, 200]))


def _try_lock(path, queue):
    os.environ["DIGEST_LOCK_FILE"] = path
    queue.put(report._GenerationLock(path).acquire(blocking=False))


class LockTest(unittest.TestCase):
    def test_a_second_process_cannot_start_while_one_generates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "generation.lock")
            with patch.dict(os.environ, {"DIGEST_LOCK_FILE": path}):
                held = report._GenerationLock(path)
                self.assertTrue(held.acquire(blocking=False))
                queue = multiprocessing.get_context("spawn").Queue()
                child = multiprocessing.get_context("spawn").Process(target=_try_lock, args=(path, queue))
                child.start(); child.join(20)
                self.assertFalse(queue.get(timeout=5))
                held.release()
                child = multiprocessing.get_context("spawn").Process(target=_try_lock, args=(path, queue))
                child.start(); child.join(20)
                self.assertTrue(queue.get(timeout=5))


class CompanyLockTest(unittest.TestCase):
    def test_one_lock_per_company_quarter_so_different_companies_run_together(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"DIGEST_LOCK_DIR": folder}):
            first = report.company_lock("a", "c1", 2026, 3)
            other = report.company_lock("a", "c2", 2026, 3)
            same = report.company_lock("a", "c1", 2026, 3)
            self.assertTrue(first.acquire(blocking=False))
            self.assertTrue(other.acquire(blocking=False))
            self.assertFalse(same.acquire(blocking=False))
            first.release(); other.release()
            self.assertTrue(same.acquire(blocking=False))
            same.release()


class DegradedTest(unittest.TestCase):
    def test_failed_final_or_stage_counts_as_degraded(self):
        ok = {"report": {"status": "ok", "sections": [{}], "analyses": {"business": {"status": "ok"}}}}
        self.assertFalse(report.degraded(ok))
        self.assertTrue(report.degraded({"report": {"status": "generation_failed"}}))
        self.assertTrue(report.degraded({"report": {"status": "ok", "analyses": {"news": {"status": "generation_failed"}}}}))
        self.assertFalse(report.degraded(None))


if __name__ == "__main__":
    unittest.main()
