"""Operator expiry: a stored report expires now (or is capped to the TTL) and nothing else changes."""
import unittest
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest.mock import patch

from digest import expire
from digest.storage import dump_document, load_document

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=timezone.utc)


def stored(collected, expires):
    return {"report_quarter": 3, "collected_at": collected, "expires_at": expires, "report": {"sections": [{"topic": "x"}]}}


class Conn:
    def __init__(self, rows):
        self.rows, self.updates = rows, []

    def execute(self, query, params=()):
        if str(query).startswith("SELECT"):
            class Result:
                def __init__(self, rows): self.rows = rows
                def fetchall(self): return self.rows
            return Result(self.rows)
        self.updates.append(params)


def row(value):
    quarters = [None, None, None, None, None, None, None, None]
    quarters[4] = dump_document(value)  # q3_toon
    return ("acc", "com", 2026, "예시") + tuple(quarters)


class ExpireTest(unittest.TestCase):
    def run_change(self, value, **kwargs):
        conn = Conn([row(value)])

        @contextmanager
        def connect():
            yield conn
        with patch.object(expire, "_connect", connect), patch("psycopg.sql.SQL.format", lambda self, *a: "UPDATE"):
            changed = expire.change(now=NOW, **kwargs)
        return changed, conn.updates

    def test_expire_sets_the_quarter_to_now(self):
        changed, updates = self.run_change(stored("2026-11-01T00:00:00+00:00", "2027-02-01T00:00:00+00:00"), company_id="com")
        self.assertEqual(1, len(changed))
        self.assertEqual(NOW.isoformat(), load_document(updates[0][0])["expires_at"])
        self.assertEqual(NOW, updates[0][1])

    def test_already_expired_is_left_alone(self):
        changed, updates = self.run_change(stored("2026-08-01T00:00:00+00:00", "2026-11-01T00:00:00+00:00"), company_id="com")
        self.assertEqual(([], []), (changed, updates))

    def test_cap_ttl_shortens_three_months_to_one(self):
        changed, updates = self.run_change(stored("2026-11-10T00:00:00+00:00", "2027-02-10T00:00:00+00:00"), cap_ttl=True)
        self.assertEqual("2026-12-10T00:00:00+00:00", load_document(updates[0][0])["expires_at"])

    def test_other_quarter_filter_changes_nothing(self):
        changed, _ = self.run_change(stored("2026-11-01T00:00:00+00:00", "2027-02-01T00:00:00+00:00"), company_id="com", quarter=2)
        self.assertEqual([], changed)


if __name__ == "__main__":
    unittest.main()
