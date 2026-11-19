"""Branches of a corporation from the NPS workplace list.

A branch of a corporation carries its own business number with the middle code 85 (a head office
uses 81 and the like), and the NPS workplace name is the corporation's own name. The API masks the
last four digits, so the match is the exact name plus the branch code, never the number itself."""
import re
from urllib.parse import unquote

from .core import digits, exact_name, fields_text, record, require
from .nps import BASE


def plain_names(ctx):
    found = []
    for candidate in (ctx["company"].get("name"), (ctx.get("existing") or {}).get("dart_corp_name")):
        plain = " ".join(re.sub(r"주식회사|유한회사|㈜|[\(\[（]\s*[주유]\s*[\)\]）]", " ", str(candidate or "")).split())
        if plain and plain not in found:
            found.append(plain)
    return found


async def fetch(ctx, options, key, http):
    names = require(plain_names(ctx), "company name required")
    own = digits(ctx["company"].get("bizNo")) or digits((ctx.get("existing") or {}).get("dart_biz_no"))

    async def query(operation, **params):
        root = await http.get(BASE + operation, params={"serviceKey": unquote(key), **params}, xml=True)
        return [{e.tag: e.text or "" for e in node} for node in root.findall(".//item")]

    rows = []
    for name in names:
        rows = await query("getBassInfoSearchV2", wkplNm=name, pageNo=1, numOfRows=100)
        if rows:
            break
    latest = {}
    for row in sorted(rows, key=lambda r: r.get("dataCrtYm", "")):
        number = digits(row.get("bzowrRgstNo"))
        if len(number) < 5 or number[3:5] != "85" or (own and number[:6] == own[:6]):
            continue
        if not any(exact_name(n, row.get("wkplNm")) for n in names):
            continue
        latest[(number[:6], row.get("wkplRoadNmDtlAddr"))] = row
    out = []
    for row in sorted(latest.values(), key=lambda r: r.get("dataCrtYm", ""), reverse=True)[:int(options.get("limit", 5))]:
        detail = await query("getDetailInfoSearchV2", seq=row["seq"], dataCrtYm=row.get("dataCrtYm", ""))
        merged = {**row, **(detail[0] if detail else {})}
        fields = {"wkplNm": "지점명", "wkplRoadNmDtlAddr": "지점 주소", "dataCrtYm": "자료생성년월",
                  "jnngpCnt": "국민연금 가입자 수(지점 사업장 기준)"}
        out.append(record("국민연금 지점 사업장", "https://www.data.go.kr/data/3046071/openapi.do", fields_text(merged, fields),
                          as_of=merged.get("dataCrtYm"), identity="verified",
                          data={"scope": "branch", **{k: v for k, v in merged.items() if k in fields}}))
    return out
