from .core import require
from .web_common import normalize


async def fetch(ctx, options, key, http):
    name = require(ctx["company"].get("name"), "company name required")
    payload = await http.get("https://api.parallel.ai/v1/search", method="POST", headers={"x-api-key": key},
                             json_body={"objective": options.get("query") or name + " 공식 사업 제품 회사소개 자료",
                                        "search_queries": [name + " 공식 홈페이지"], "max_chars_total": 12000})
    return normalize(ctx["company"], payload.get("results", []), "Parallel")
