import unittest
from unittest.mock import AsyncMock

from connector import dart_company, dart_financial
from connector.core import Unavailable


class ReviewedDartTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ctx = {"company": {"name": "합성법인", "bizNo": "1234567890", "dartCorpCode": "00123456"},
                    "year": 2026, "quarter": 2, "period_end": "2026-06-30", "analysis_cutoff": "2026-10-29"}
        self.profile = {"status": "000", "corp_code": "00123456", "bizr_no": "1234567890",
                        "jurir_no": "1234567890123", "corp_name": "합성법인", "est_dt": "20000101"}

    async def test_name_match_cannot_override_business_number_or_corporate_identity(self):
        for invalid in ({"bizr_no": "9999999999"}, {"corp_code": "99999999"}, {"jurir_no": ""}):
            http = AsyncMock()
            http.get.return_value = {**self.profile, **invalid}
            with self.assertRaises(Unavailable):
                await dart_financial.fetch(self.ctx, {}, "fixture-key", http)
            self.assertEqual(http.get.await_count, 1)

    async def test_company_establishment_date_is_not_observation_date(self):
        http = AsyncMock()
        http.get.return_value = self.profile
        rows = await dart_company.fetch(self.ctx, {}, "fixture-key", http)
        self.assertIsNone(rows[0]["as_of"])
        self.assertEqual(rows[0]["data"]["est_dt"], "20000101")
        self.assertNotIn("fixture-key", str(rows))

    async def test_period_filing_scope_and_concept_remain_distinct(self):
        row = {"corp_code": "00123456", "rcept_no": "20260814000001", "account_id": "ifrs-full_Revenue",
               "account_nm": "매출액", "thstrm_nm": "제27기 반기", "thstrm_amount": "1000", "currency": "KRW"}
        http = AsyncMock()
        http.get.side_effect = [self.profile, {"status": "000", "list": [row,
            {**row, "corp_code": "99999999"}, {**row, "rcept_no": "20261030000001"},
            {**row, "account_id": "private-bank-account"}]}]
        rows = await dart_financial.fetch(self.ctx, {"fs_div": "OFS"}, "fixture-key", http)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["as_of"], "2026-06-30")
        self.assertEqual(rows[0]["data"]["published_at"], "2026-08-14")
        self.assertEqual(rows[0]["data"]["scope"], "separate")
        self.assertEqual(rows[0]["data"]["financial_concept_id"], "ifrs-full_Revenue")
        self.assertNotIn("account_id", rows[0]["data"])
        self.assertNotIn("financial_concept_id", rows[1]["data"])

    async def test_financial_comparison_fields_outside_three_year_window_are_not_kept(self):
        row = {'corp_code': '00123456', 'rcept_no': '20260316000001', 'account_nm': '자산총계',
               'thstrm_amount': '300', 'frmtrm_amount': '200', 'bfefrmtrm_amount': '100', 'currency': 'KRW'}
        http = AsyncMock()
        http.get.side_effect = [self.profile, {'status': '000', 'list': [row]}]
        ctx = {**self.ctx, 'year': 2025, 'quarter': 4, 'period_end': '2025-12-31'}
        result = await dart_financial.fetch(ctx, {}, 'fixture-key', http)
        self.assertIn('frmtrm_amount', result[0]['data'])
        self.assertNotIn('bfefrmtrm_amount', result[0]['data'])
        self.assertNotIn('bfefrmtrm_amount', result[0]['text'])


if __name__ == "__main__":
    unittest.main()
