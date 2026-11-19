"""Relative years in quotes (올해/지난해) may be written as the year; every other number still needs the quote."""
import unittest

from digest import report

ARTICLE = ("SK하이닉스가 공시한 분기보고서에 따르면 올해 1~3분기 누적 지역별 매출 합계는 236조5105억원이다. "
           "이 가운데 미국 매출은 147조7392억원으로 전체의 62.5%를 차지했다. 지난해 같은 기간은 45조1802억원이었다.")
QUOTE = "올해 1~3분기 누적 지역별 매출 합계는 236조5105억원이다. 이 가운데 미국 매출은 147조7392억원으로 전체의 62.5%를 차지했다."
LAST = "지난해 같은 기간은 45조1802억원이었다."


def sources(published="2026-11-16"):
    return {"news-1": {"source_id": "news-1", "page_url": "https://news1.kr/a", "kind": "stored_news",
                       "text": ARTICLE, "published_at": published, "report_year": 2026, "report_quarter": 4}}


def claim(text, quote=QUOTE):
    return {"text": text, "evidence": [{"source_id": "news-1", "quote": quote}]}


def check(text, quote=QUOTE, published="2026-11-16"):
    return report.validate_claim(claim(text, quote), None, sources(published), 2026, 3)


class RelativeYearTest(unittest.TestCase):
    def test_kept_when_the_year_is_what_the_quote_calls_this_or_last_year(self):
        self.assertIsNotNone(check("2026년 3분기 누계 미국 매출은 147조7392억원으로 전체의 62.5%를 차지했습니다."))
        self.assertIsNotNone(check("2025년 같은 기간 매출은 45조1802억원이었습니다.", LAST))

    def test_still_blocked_numbers_the_quote_does_not_carry(self):
        blocked = {
            "sum not in the quote": "미국과 중국의 2026년 3분기 누계 매출 합계는 전체의 약 86.2%로 집계됐습니다.",
            "invented share": "2025년 매출 비중은 ITO 41.6%, SI 39.0%, 차량용 SW 19.5% 순입니다.",
            "wrong year for 올해": "2025년 3분기 누계 미국 매출은 147조7392억원입니다.",
            "wrong year for 지난해": None,
            "changed amount": "2026년 3분기 누계 미국 매출은 147조7393억원입니다.",
            "year as a bare number": "누계 미국 매출 비중은 2026 기준 62.5%입니다.",
        }
        for name, text in blocked.items():
            if text is None:
                self.assertIsNone(check("2026년 같은 기간 매출은 45조1802억원이었습니다.", LAST), name)
                continue
            self.assertIsNone(check(text), name)

    def test_no_relative_word_or_no_publication_date_gives_no_year(self):
        plain = "1~3분기 누적 지역별 매출 합계는 236조5105억원이다."
        self.assertIsNone(check("2026년 1~3분기 누적 매출 합계는 236조5105억원입니다.", plain))
        self.assertIsNone(check("2026년 3분기 누계 미국 매출은 147조7392억원입니다.", published=""))

    def test_published_year_decides_not_the_report_period(self):
        self.assertIsNone(check("2026년 3분기 누계 미국 매출은 147조7392억원입니다.", published="2025-11-16"))
        self.assertIsNotNone(check("2025년 3분기 누계 미국 매출은 147조7392억원입니다.", published="2025-11-16"))


if __name__ == "__main__":
    unittest.main()
