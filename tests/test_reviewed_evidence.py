import os
os.environ.setdefault("DIGEST_ISOLATE", "0")  # server tests patch functions in this process
import unittest
from datetime import date, datetime, timezone
from unittest.mock import Mock

from digest.evidence import load_reviewed_sources
from digest.freshness import recent_source


class ReviewedEvidenceTest(unittest.TestCase):
    def test_requires_full_identifier_and_optional_table(self):
        conn = Mock()
        self.assertEqual(load_reviewed_sources(conn, {"name": "동명기업"}), [])
        conn.execute.assert_not_called()
        conn.execute.return_value.fetchone.return_value = (None,)
        self.assertEqual(load_reviewed_sources(conn, {"bizNo": "1234567890"}), [])

    def test_preserves_periods_and_only_exact_business_subject(self):
        conn = Mock()
        when = datetime.now(timezone.utc)
        conn.execute.side_effect = [Mock(fetchone=lambda: ("company_evidence",)), Mock(fetchall=lambda: [
            ("dart_staff", "https://dart.fss.or.kr/one", "2025", {"text": "직원 현황 120명"}, when, 1),
            ("dart_staff", "https://dart.fss.or.kr/one", "2026Q2", {"text": "직원 현황 130명"}, when, 1)])]
        sources = load_reviewed_sources(conn, {"bizNo": "123-45-67890"})
        self.assertEqual(len(sources), 2)
        query, params = conn.execute.call_args.args
        self.assertEqual(params, ("bizno:1234567890",))
        self.assertIn("subject_key=%s", query)
        self.assertEqual({s["as_of"] for s in sources}, {"2025", "2026Q2"})

    def test_old_financial_row_does_not_hide_current_account_rows(self):
        conn = Mock()
        when = datetime.now(timezone.utc)
        conn.execute.side_effect = [Mock(fetchone=lambda: ('company_evidence',)), Mock(fetchall=lambda: [
            ('dart_financial', 'https://dart.example/filing', '2025', {'text': '2023년 매출 10원'}, when, 1),
            ('dart_financial', 'https://dart.example/filing', '2025', {'text': '2025년 자산총계 20원'}, when, 1)])]
        source = load_reviewed_sources(conn, {'bizNo': '1234567890'})[0]
        filtered = recent_source(source, date(2026, 10, 29))
        self.assertNotIn('2023년 매출', filtered['text'])
        self.assertIn('2025년 자산총계', filtered['text'])


if __name__ == "__main__":
    unittest.main()
