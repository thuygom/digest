"""Which sources each analysis stage reads, judged with the Decisions API.

Collection grew (DART sections, public-data connectors, company pages, IR filings), and the stage inputs
used to be filled by source kind until the character budget ran out. Before the analyses, every source
is asked one predicate per stage; select_sources (report.py) then leaves out the sources a stage does not
need and reads the likely ones first. A source the Decisions call did not answer keeps the old rule, so a
failed call never drops evidence.

    DIGEST_SOURCE_SELECT  1 (default) asks Decisions; 0 keeps the kind-based fill only
"""
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor

from . import decisions

STAGES = ("business", "news", "financial", "risk")
THRESHOLD = 0.5
BATCH = 6
PARALLEL = 4
MAX_SOURCES = 150
EXCERPT = 1500
# Small structured facts (registered company data, key financial figures, DART headcount) are always read.
ALWAYS = {"company_context", "financial_statement", "company_data"}

QUESTIONS = {
    "business": "Does this source contain facts usable to describe {name}'s own company: overview, products, services, "
                "technology or R&D, major contracts or customers, how it delivers, its competitive position or business "
                "direction? Slogans without facts, other companies, hiring notices and event announcements do not count.",
    "news": "Does this source report a recent business development of {name} itself, such as a contract, launch, "
            "investment, partnership, result or organisational change?",
    "financial": "Does this source contain {name}'s financial figures (revenue, profit, assets, liabilities, cash "
                 "flow) or how they changed?",
    "risk": "Does this source state, or by its title is it a filing section that states, business risks, litigation, "
            "regulation or contingent liabilities that {name} itself discloses?",
}


def enabled() -> bool:
    return os.getenv("DIGEST_SOURCE_SELECT", "1") != "0"


def _excerpt(source):
    return {"kind": source.get("kind"), "title": (source.get("title") or "")[:200],
            "as_of": source.get("as_of") or source.get("published_at"),
            "excerpt": str(source.get("text") or "")[:EXCERPT]}


def _ask(company, batch):
    name = company.get("name") or "the company"
    state = {"company": {key: company.get(key) for key in ("name", "nameEn", "industry", "ksicName", "mainProducts")
                         if company.get(key)},
             "sources": [{"index": index, **_excerpt(source)} for index, source in enumerate(batch)]}
    questions = {f"s{index}_{stage}": f"Source index {index} in input.state.sources. " + QUESTIONS[stage].format(name=name)
                 for index in range(len(batch)) for stage in STAGES}
    return decisions.ask_predicates(state, questions, timeout=20.0)


def annotate(company, sources):
    """Set source['relevance'] = {stage: probability or None}; returns a summary with usage for the cost block."""
    summary = {"method": "decisions", "model": decisions.decision_model(), "threshold": THRESHOLD,
               "asked": 0, "unanswered": 0, "calls": 0, "failed_calls": 0, "usage": {}}
    pending = [s for s in sources if s.get("kind") not in ALWAYS][:MAX_SOURCES]
    batches = [pending[start:start + BATCH] for start in range(0, len(pending), BATCH)]

    def run(batch):
        try:
            return batch, _ask(company, batch)
        except decisions.DecisionError:
            return batch, None

    totals = {"input_tokens": 0, "output_tokens": 0}
    with ThreadPoolExecutor(max_workers=PARALLEL) as pool:
        for batch, answer in pool.map(run, batches):
            summary["calls"] += 1
            if answer is None:
                summary["failed_calls"] += 1
                continue
            probabilities, usage = answer
            for key in totals:
                totals[key] += int(usage.get(key) or 0)
            for index, source in enumerate(batch):
                relevance = {stage: probabilities.get(f"s{index}_{stage}") for stage in STAGES}
                source["relevance"] = {stage: (round(p, 4) if p is not None else None) for stage, p in relevance.items()}
                summary["asked"] += 1
                summary["unanswered"] += sum(p is None for p in relevance.values())
    summary["usage"] = totals
    summary["status"] = "error" if summary["calls"] and summary["failed_calls"] == summary["calls"] else (
        "partial" if summary["failed_calls"] or summary["unanswered"] else "ok")
    summary["relevant"] = {stage: sum(1 for s in sources if (s.get("relevance") or {}).get(stage) is not None
                                      and s["relevance"][stage] >= THRESHOLD) for stage in STAGES}
    return summary


def stage_score(source, stage):
    """Probability that the stage needs this source; None when Decisions gave none (old rule applies).
    The final write uses the best score over the analysis stages."""
    relevance = source.get("relevance") or {}
    if stage in STAGES:
        return relevance.get(stage)
    scores = [p for p in relevance.values() if p is not None]
    return max(scores) if scores else None
