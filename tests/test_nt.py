import unittest

from digest.quality import assess, drop_missing_data_notes

HEDGE = "확인된 자료는 회사가 제시한 파트너십 설명이며, 이를 경쟁사 대비 우위로 해석할 근거는 없습니다."
FACT = "다쏘시스템 플래티넘 파트너이며 자체 제품을 함께 제공합니다."
DISPUTE = "동일 법인인지는 확인할 수 없습니다."


def claim(text):
    return {"text": text, "evidence": [{"source_url": "https://a.example", "quote": "q"}]}


def report(*texts):
    return {"sections": [{"topic": "company_overview", "title": "t", "claims": [claim(t) for t in texts]}]}


def value(rep):
    return {"report": rep, "sources": [{"page_url": "https://a.example", "kind": "official_website"}]}


class MissingDataNotesTest(unittest.TestCase):
    def test_hedge_sentence_is_dropped_and_the_fact_stays(self):
        cleaned = drop_missing_data_notes(report(FACT + " " + HEDGE))
        self.assertEqual(cleaned["sections"][0]["claims"][0]["text"], FACT)
        self.assertEqual(assess(value(cleaned))["reasons"], [])

    def test_claim_made_only_of_a_hedge_disappears_with_its_empty_section(self):
        self.assertEqual(drop_missing_data_notes(report(HEDGE))["sections"], [])

    def test_identity_dispute_is_kept_so_the_whole_analysis_is_still_excluded(self):
        cleaned = drop_missing_data_notes(report(FACT + " " + DISPUTE))
        self.assertIn("unverified_identity_or_missing_data_in_body", assess(value(cleaned))["reasons"])

    def test_summary_items_lose_hedges_too(self):
        cleaned = drop_missing_data_notes({**report(FACT), "key_points": [claim(FACT + " " + HEDGE), claim(HEDGE)], "headline": claim(HEDGE)})
        self.assertEqual([k["text"] for k in cleaned["key_points"]], [FACT])
        self.assertIsNone(cleaned["headline"])


if __name__ == "__main__":
    unittest.main()
