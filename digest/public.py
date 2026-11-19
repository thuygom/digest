"""What Digest shows outside: our report text, never the articles or web pages behind it.

Stored articles and pages found by web research may inform the report, but
they are not shown as its sources: no evidence entry, source list entry,
article list, research citation, headline section or usage count for them
leaves in HTML or JSON. First-party sources (company site, filings, IR) stay
with their quotes; quotes from unknown sources are emptied. Internal caches and
the evidence file are not changed.
"""
from __future__ import annotations

from copy import deepcopy
from urllib.parse import urlsplit

# Publishers whose articles may be shown as a titled link to the original (never a quote or body). None by default.
PARTNER_HOSTS = ()
ARTICLE_KINDS = frozenset({"stored_news"})
WEB_RESEARCH_KINDS = frozenset({"web_search_page"})
HIDDEN_SOURCE_KINDS = ARTICLE_KINDS | WEB_RESEARCH_KINDS
THIRD_PARTY_KINDS = HIDDEN_SOURCE_KINDS
HIDDEN_KEYS = ("db_articles", "news_cache", "research_page_results")
# Web research keeps only how it ran; its summary and citations name the pages it read.
PUBLIC_RESEARCH_KEYS = ("status", "model", "tool_calls", "usage", "policy")


def partner_article(source):
    """A stored article from a contract partner, with an https original link that carries no credentials."""
    if not isinstance(source, dict) or source.get("kind") not in ARTICLE_KINDS:
        return False
    parts = urlsplit(str(source.get("page_url") or ""))
    host = (parts.hostname or "").lower()
    return (parts.scheme == "https" and not parts.username and not parts.password and bool(source.get("title"))
            and any(host == h or host.endswith("." + h) for h in PARTNER_HOSTS))


def without_hidden_sources(value):
    """Copy of a result with every article and web-research attribution removed."""
    if not isinstance(value, dict):
        return value
    sources = [s for s in value.get("sources") or [] if isinstance(s, dict)]
    partners = [s for s in sources if partner_article(s)]
    partner_ids, partner_urls = {s.get("source_id") for s in partners}, {s.get("page_url") for s in partners}
    article_ids = {s.get("source_id") for s in sources if s.get("kind") in HIDDEN_SOURCE_KINDS} - partner_ids
    article_urls = {s.get("page_url") for s in sources if s.get("kind") in HIDDEN_SOURCE_KINDS}
    article_urls |= {a.get("url") for a in value.get("db_articles") or [] if isinstance(a, dict)}
    article_urls -= partner_urls
    research = value.get("web_research") if isinstance(value.get("web_research"), dict) else {}
    article_urls |= {c.get("url") for c in research.get("citations") or [] if isinstance(c, dict)}
    article_urls.discard(None)

    def is_article(evidence):
        if not isinstance(evidence, dict):
            return False
        source_id = evidence.get("source_id")
        if source_id in partner_ids:
            return False
        return (str(source_id).startswith("news-") or source_id in article_ids
                or evidence.get("source_url") in article_urls)

    def walk(node):
        if isinstance(node, dict):
            return {key: ([walk(e) for e in child if not is_article(e)] if key == "evidence" and isinstance(child, list)
                          else walk(child)) for key, child in node.items()}
        if isinstance(node, list):
            return [walk(child) for child in node]
        return node

    output = {key: walk(deepcopy(child)) for key, child in value.items() if key not in HIDDEN_KEYS and key != "sources"}
    if "sources" in value:
        output["sources"] = [deepcopy(s) for s in value["sources"]
                             if not (isinstance(s, dict) and s.get("kind") in HIDDEN_SOURCE_KINDS and not partner_article(s))]
    if "db_articles" in value:
        output["db_articles"] = []
    if isinstance(value.get("web_research"), dict):
        output["web_research"] = {k: deepcopy(v) for k, v in value["web_research"].items() if k in PUBLIC_RESEARCH_KEYS}
    report = output.get("report")
    if isinstance(report, dict) and report.get("news_summary_method") == "source_headlines":
        # Fallback section made only of article headlines.
        output["report"] = {**{k: v for k, v in report.items() if k != "news_summary_method"},
                            "sections": [s for s in report.get("sections", []) if s.get("topic") != "news_highlights"]}
    return output


def _scrub_quotes(node, kinds):
    if isinstance(node, dict):
        output = {key: _scrub_quotes(child, kinds) for key, child in node.items()}
        if isinstance(output.get("quote"), str) and "source_id" in output:
            # Unknown sources fail closed: the quote is dropped, the link stays.
            if kinds.get(output["source_id"], "stored_news") in THIRD_PARTY_KINDS:
                output["quote"] = ""
        return output
    if isinstance(node, list):
        return [_scrub_quotes(child, kinds) for child in node]
    return node


def public_result(value):
    """Return a copy safe to send; the input is not changed."""
    if not isinstance(value, dict):
        return value
    output = without_hidden_sources(value)
    kinds = {s.get("source_id"): s.get("kind") for s in output.get("sources") or [] if isinstance(s, dict)}
    return {key: (child if key == "sources" else _scrub_quotes(child, kinds)) for key, child in output.items()}
