from .core import require
from .web_common import normalize


async def fetch(ctx, options, key, http):
    query = options.get("query") or require(ctx["company"].get("name"), "company name required") + " 공식 회사소개 주요사업"
    payload = await http.get("https://api.exa.ai/search", method="POST", headers={"x-api-key": key},
                             json_body={"query": query, "type": "auto", "numResults": 5, "contents": {"text": True}})
    return normalize(ctx["company"], payload.get("results", []), "Exa")
