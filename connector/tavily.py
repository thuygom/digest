from .core import require
from .web_common import normalize


async def fetch(ctx, options, key, http):
    query = options.get("query") or require(ctx["company"].get("name"), "company name required") + " 공식 회사소개 주요사업"
    payload = await http.get("https://api.tavily.com/search", method="POST", headers={"Authorization": "Bearer " + key},
                             json_body={"query": query, "max_results": 5, "include_raw_content": True, "include_answer": False})
    return normalize(ctx["company"], payload.get("results", []), "Tavily")
