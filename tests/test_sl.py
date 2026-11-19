"""Decisions decides which sources each analysis stage reads; unanswered sources keep the old rule."""
import unittest
from unittest.mock import patch

from digest import decisions, report, select


def source(source_id, kind="official_website", text="본문 " * 50, **extra):
    return {"source_id": source_id, "kind": kind, "title": source_id, "page_url": "https://x.example/" + source_id,
            "text": text, "tier": 2, **extra}


class AnnotateTest(unittest.TestCase):
    def test_each_source_gets_a_probability_per_stage_and_usage_is_summed(self):
        sources = [source(f"web-{i}") for i in range(8)] + [source("company-context", kind="company_context"),
                                                            source("dart-key-annual", kind="financial_statement")]
        seen = []

        def ask(state, questions, timeout):
            seen.append(len(state["sources"]))
            answers = {name: (0.9 if name.endswith("_business") else 0.1) for name in questions}
            return answers, {"input_tokens": 100, "output_tokens": 5}

        with patch.object(decisions, "ask_predicates", side_effect=ask):
            summary = select.annotate({"name": "예시"}, sources)
        self.assertEqual([6, 2], sorted(seen, reverse=True))  # structured facts are never asked
        self.assertEqual({"business": 0.9, "news": 0.1, "financial": 0.1, "risk": 0.1}, sources[0]["relevance"])
        self.assertNotIn("relevance", sources[-1])
        self.assertEqual(({"input_tokens": 200, "output_tokens": 10}, "ok", 8), (summary["usage"], summary["status"], summary["relevant"]["business"]))

    def test_a_failed_call_leaves_its_sources_unjudged(self):
        sources = [source(f"web-{i}") for i in range(3)]
        with patch.object(decisions, "ask_predicates", side_effect=decisions.DecisionError("down")):
            summary = select.annotate({"name": "예시"}, sources)
        self.assertEqual(("error", 1), (summary["status"], summary["failed_calls"]))
        self.assertTrue(all("relevance" not in s for s in sources))


class SelectTest(unittest.TestCase):
    def test_stage_reads_judged_sources_and_drops_unneeded_ones(self):
        relevant = source("web-1", relevance={"business": 0.95, "news": 0.2, "financial": 0.1, "risk": 0.1})
        weak = source("web-2", relevance={"business": 0.6, "news": 0.2, "financial": 0.1, "risk": 0.1})
        noise = source("web-3", relevance={"business": 0.05, "news": 0.05, "financial": 0.05, "risk": 0.05})
        unjudged = source("web-4")
        cited = source("web-5", relevance={"business": 0.1, "news": 0.1, "financial": 0.1, "risk": 0.1})
        analyses = {"news": {"sections": [{"claims": [{"evidence": [{"source_id": "web-5"}]}]}]}}
        picked = [s["source_id"] for s in report.select_sources([weak, noise, unjudged, relevant, cited], "business", analyses)]
        self.assertNotIn("web-3", picked)
        self.assertIn("web-4", picked)  # no answer: old rule
        self.assertIn("web-5", picked)  # cited by another stage
        self.assertLess(picked.index("web-1"), picked.index("web-2"))
        self.assertEqual(["web-1", "web-2", "web-4"], [s["source_id"] for s in report.select_sources([weak, noise, unjudged, relevant], "synthesis")])

    def test_without_relevance_nothing_changes(self):
        sources = [source(f"web-{i}") for i in range(5)]
        self.assertEqual([s["source_id"] for s in sources], [s["source_id"] for s in report.select_sources(sources, "business")])


if __name__ == "__main__":
    unittest.main()
