"""Search snippets remain candidates; full official text may support the report."""
from digest.sources import company_identity_matches, same_site
from .core import record


def normalize(company, rows, provider):
    out = []
    for row in rows:
        url = row.get("url") or ""
        text = row.get("text") or row.get("raw_content") or row.get("markdown") or ""
        full = bool(text)
        text = text or row.get("content") or "\n".join(row.get("excerpts") or []) or row.get("description") or ""
        identity = "verified" if full and same_site(url, company.get("homepage", "")) and company_identity_matches(company, text, row.get("title", "")) else "candidate"
        out.append(record(row.get("title") or provider, url, text,
                          as_of=row.get("publishedDate") or row.get("published_date") or row.get("publish_date") or row.get("published_at"),
                          identity=identity, quality="full_text" if full else "snippet", kind="official_website" if identity == "verified" else "web_search_page"))
    return out
