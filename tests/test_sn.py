"""Completed collectors are reused within the TTL; incomplete or expired ones run again."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from digest import snap

COMPANY = {"name": "(주)예시", "bizNo": "1234567890", "homepage": "www.example.co.kr"}
NOW = datetime(2026, 11, 18, tzinfo=timezone.utc)


class SnapshotTest(unittest.TestCase):
    def test_complete_buckets_come_back_and_incomplete_ones_do_not(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"DIGEST_SNAPSHOT_DIR": folder}):
            snap.save(COMPANY, 2026, 3, {
                "website": {"sources": [{"source_id": "web-1"}], "gaps": [], "_logo_candidates": [1]},
                "dart": {"sources": [], "gaps": ["dart_collection_incomplete"]}}, now=NOW)
            loaded = snap.load(COMPANY, 2026, 3, now=NOW + timedelta(days=3))
            self.assertEqual(["website"], list(loaded))
            self.assertNotIn("_logo_candidates", loaded["website"])
            self.assertEqual({}, snap.load(COMPANY, 2026, 4, now=NOW))  # another quarter
            self.assertEqual({}, snap.load(COMPANY, 2026, 3, now=NOW + timedelta(days=40)))  # past one month

    def test_a_later_run_replaces_only_the_collectors_it_ran(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"DIGEST_SNAPSHOT_DIR": folder}):
            snap.save(COMPANY, 2026, 3, {"website": {"sources": [{"source_id": "web-1"}], "gaps": []},
                                         "dart": {"sources": [], "gaps": ["dart_collection_incomplete"]}}, now=NOW)
            snap.save(COMPANY, 2026, 3, {"dart": {"sources": [{"source_id": "dart-1"}], "gaps": []}}, now=NOW)
            loaded = snap.load(COMPANY, 2026, 3, now=NOW)
            self.assertEqual({"website", "dart"}, set(loaded))
            self.assertEqual("dart-1", loaded["dart"]["sources"][0]["source_id"])

    def test_switch_off_and_unwritable_folder_never_break_collection(self):
        with patch.dict(os.environ, {"DIGEST_SNAPSHOT": "0"}):
            self.assertEqual({}, snap.load(COMPANY, 2026, 3))
        with patch.dict(os.environ, {"DIGEST_SNAPSHOT_DIR": "/proc/forbidden/snapshots"}):
            snap.save(COMPANY, 2026, 3, {"website": {"gaps": []}})


if __name__ == "__main__":
    unittest.main()
