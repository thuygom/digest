"""Heavy requests run in a fresh child process; the recycle guard waits for work in flight."""
import os
import unittest
from unittest.mock import patch

from digest import isolate
from digest.report import DigestError


def child_pid(payload):
    return {"pid": os.getpid(), "echo": payload["x"]}


def child_digest_error(payload):
    raise DigestError("COMPANY_NOT_FOUND", "회사를 찾을 수 없습니다.", 404)


def child_crash(payload):
    raise RuntimeError("private detail")


class IsolateTest(unittest.TestCase):
    def test_each_request_runs_in_its_own_child_and_errors_keep_their_meaning(self):
        with patch.dict(os.environ, {"DIGEST_ISOLATE": "1"}):
            first = isolate.call("test_is:child_pid", {"x": 1})
            second = isolate.call("test_is:child_pid", {"x": 2})
            self.assertEqual((1, 2), (first["echo"], second["echo"]))
            self.assertNotIn(os.getpid(), (first["pid"], second["pid"]))
            self.assertNotEqual(first["pid"], second["pid"])  # one task per child
            with self.assertRaises(DigestError) as caught:
                isolate.call("test_is:child_digest_error", {})
            self.assertEqual(("COMPANY_NOT_FOUND", 404), (caught.exception.code, caught.exception.status))
            with self.assertRaises(isolate.ChildError) as crashed:
                isolate.call("test_is:child_crash", {})
            self.assertNotIn("private detail", str(crashed.exception))

    def test_off_runs_in_process_through_the_callers_function(self):
        with patch.dict(os.environ, {"DIGEST_ISOLATE": "0"}):
            self.assertEqual("local", isolate.call("test_is:child_pid", {}, local=lambda payload: "local"))

    def test_guard_recycles_only_over_the_limit_with_nothing_in_flight(self):
        limit = 3 * 1024 ** 3
        self.assertTrue(isolate.should_recycle(limit + 1, limit, 0))
        self.assertFalse(isolate.should_recycle(limit + 1, limit, 1))
        self.assertFalse(isolate.should_recycle(limit - 1, limit, 0))
        self.assertFalse(isolate.should_recycle(None, limit, 0))
        self.assertFalse(isolate.should_recycle(limit + 1, 0, 0))
        with isolate.in_flight():
            self.assertEqual(1, isolate.running())
        self.assertEqual(0, isolate.running())

    def test_guard_thread_stops_the_server_then_exits(self):
        stopped, exits = [], []
        with patch.object(isolate, "memory_bytes", return_value=4 * 1024 ** 3), \
                patch.dict(os.environ, {"DIGEST_RECYCLE_BYTES": str(3 * 1024 ** 3)}):
            thread = isolate.start_recycle_guard(lambda: stopped.append(True), interval=0.01, exit=exits.append)
            thread.join(2)
        self.assertEqual(([True], [0]), (stopped, exits))


if __name__ == "__main__":
    unittest.main()
