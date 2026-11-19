"""Articles and web research may inform a report but are never shown as its sources."""
from copy import deepcopy
import json
import unittest

from digest import publication
from digest.public import public_result, without_hidden_sources
from test_publication import example

BODY = "샘플코프 기사 본문 문장입니다. " * 80
ARTICLE_URL = "https://news.example.com/20261109000001"
ARTICLE_TITLE = "샘플코프, 제조 AI 신사업 발표"


def news_evidence(index=1):
    return {"source_id": f"news-{index}", "quote": BODY[:300], "source_url": ARTICLE_URL}


def with_articles(value):
    value["sources"] = [*value["sources"],
                        {"source_id": "news-1", "page_url": ARTICLE_URL, "kind": "stored_news", "title": ARTICLE_TITLE},
                        {"source_id": "research-9", "page_url": "https://blog.example/post", "kind": "web_search_page", "title": "블로그"}]
    claims = value["report"]["sections"][0]["claims"]
    claims[0]["evidence"] = [*claims[0]["evidence"], news_evidence(),
                             {"source_id": "research-9", "quote": "외부 웹페이지 원문", "source_url": "https://blog.example/post"}]
    claims.append({"text": "샘플코프는 제조 AI 사업을 확대했습니다.", "evidence": [news_evidence()]})
    value["report"]["sections"].append({"topic": "news_highlights", "title": "주요 사업 동향", "claims": [
        {"text": f"“{ARTICLE_TITLE}”라는 소식이 보도되었습니다.", "evidence": [news_evidence()]}]})
    value["report"]["news_summary_method"] = "source_headlines"
    value["db_articles"] = [{"title": ARTICLE_TITLE, "url": ARTICLE_URL, "publisher": "예시신문", "published_at": "2026-11-09",
                             "snippet": "요약", "article_text_preview": BODY, "news_review": {"status": "accepted"}}]
    value["news_cache"] = {"status": "hit", "accepted_count": 1}
    value["web_research"] = {"status": "ok", "model": "gpt-6-luna", "summary": "블로그와 예시신문 보도에 따르면 샘플코프는",
                             "citations": [{"url": "https://blog.example/post", "title": "블로그"}], "tool_calls": 2,
                             "usage": {"input_tokens": 10}, "policy": "gap"}
    value["research_page_results"] = [{"url": "https://blog.example/post", "status": "collected"}]
    return value


class ArticleAttributionTest(unittest.TestCase):
    def test_json_keeps_our_text_but_no_article_trace(self):
        source = with_articles(example())
        original = deepcopy(source)
        public = public_result(source)
        dumped = json.dumps(public, ensure_ascii=False)
        for absent in (ARTICLE_URL, ARTICLE_TITLE, "기사 본문 문장", "news-1", "외부 웹페이지 원문", "research-9", "blog.example", "보도에 따르면"):
            self.assertNotIn(absent, dumped)
        self.assertEqual(public["web_research"], {"status": "ok", "model": "gpt-6-luna", "tool_calls": 2,
                                                  "usage": {"input_tokens": 10}, "policy": "gap"})
        self.assertNotIn("research_page_results", public)
        self.assertNotIn("web_search_page", [s.get("kind") for s in public["sources"]])
        self.assertEqual(public["db_articles"], [])
        self.assertNotIn("news_cache", public)
        self.assertNotIn("news_summary_method", public["report"])
        self.assertNotIn("news_highlights", [s["topic"] for s in public["report"]["sections"]])
        claims = public["report"]["sections"][0]["claims"]
        self.assertIn("샘플코프는 제조 AI 사업을 확대했습니다.", [c["text"] for c in claims])
        self.assertEqual(claims[-1]["evidence"], [])
        official = claims[0]["evidence"][0]
        self.assertEqual(official["quote"], "원문에 기록된 제품과 구축 범위에 관한 설명입니다.")
        self.assertEqual(claims[0]["evidence"], [official])
        self.assertEqual(source, original)

    def test_model_written_news_section_stays_without_its_article_sources(self):
        value = with_articles(example())
        value["report"].pop("news_summary_method")
        public = public_result(value)
        section = next(s for s in public["report"]["sections"] if s["topic"] == "news_highlights")
        self.assertEqual(section["claims"][0]["evidence"], [])

    def test_html_shows_no_article_source_list_count_or_headlines(self):
        value = with_articles(example())
        plain = publication.render_report(value)
        adaptive = with_articles(example())
        adaptive.update(data_profile={"data_mode": "qualitative", "volume": "sparse"})
        adaptive["report"].update(headline={"text": "샘플코프는 제조 AI 기업입니다.", "evidence": [news_evidence()]},
                                  key_points=[{"text": "제조 AI 사업을 확대했습니다.", "evidence": [news_evidence()]}])
        rich = publication.render_report(adaptive)
        for page in (plain, rich):
            for absent in (ARTICLE_URL, ARTICLE_TITLE, "기사 1건", "최근 소식", "예시신문", "웹 조사", "blog.example"):
                self.assertNotIn(absent, page)
            self.assertIn("https://company.example/0", page)
        self.assertIn("샘플코프는 제조 AI 기업입니다.", rich)

    def test_non_objects_pass_through(self):
        self.assertIsNone(public_result(None))
        self.assertIsNone(without_hidden_sources(None))


if __name__ == "__main__":
    unittest.main()
