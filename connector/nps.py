"""Direct official NPS API; identify an explicit workplace, never infer legal-entity headcount."""
import re
from urllib.parse import unquote
from .core import Unavailable, digits, exact_name, fields_text, record, require

BASE = "https://apis.data.go.kr/B552015/NpsBplcInfoInqireServiceV2/"


async def fetch(ctx, options, key, http):
    c = ctx["company"]
    name = require(c.get("name"), "company name required")
    prefix = require(digits(c.get("bizNo")) or digits((ctx.get("existing") or {}).get("dart_biz_no")), "business number required")[:6]

    async def query(operation, **params):
        root = await http.get(BASE + operation, params={"serviceKey": unquote(key), **params}, xml=True)
        code = root.findtext(".//resultCode") or root.findtext(".//returnReasonCode")
        if code and code not in {"00", "0", "000"}:
            raise Unavailable("upstream_error", "NPS code=" + code[:20])
        return [{e.tag: e.text or "" for e in node} for node in root.findall(".//item")]

    # The search matches on the registered workplace name, which drops the legal-form words
    # ("(주)" / "주식회사"); DART's registered name covers companies the app stores in another script.
    names = []
    for candidate in (name, (ctx.get("existing") or {}).get("dart_corp_name")):
        plain = " ".join(re.sub(r"주식회사|유한회사|㈜|[\(\[]\s*[주유]\s*[\)\]]", " ", str(candidate or "")).split())
        if plain and plain not in names:
            names.append(plain)
    rows = []
    for query_name in names:
        rows = await query("getBassInfoSearchV2", wkplNm=query_name, bzowrRgstNo=prefix, pageNo=1, numOfRows=100)
        if rows:
            break
    # Deduplicate monthly rows for the same address, without merging different workplaces.
    latest = {}
    for row in sorted(rows, key=lambda r: r.get("dataCrtYm", "")):
        if digits(row.get("bzowrRgstNo"))[:6] != prefix or not any(exact_name(n, row.get("wkplNm")) for n in names):
            continue
        latest[(row.get("wkplNm"), row.get("wkplRoadNmDtlAddr"))] = row
    selected = [r for r in latest.values() if c.get("npsWorkplaceSeq") and str(c["npsWorkplaceSeq"]) == r.get("seq")]
    if not selected and c.get("address"):
        address = "".join(str(c["address"]).split())
        selected = [r for r in latest.values() if "".join(r.get("wkplRoadNmDtlAddr", "").split()) == address]
    if not selected and len(latest) == 1:
        # One workplace with the exact name and the same business-number prefix: the search is already narrowed
        # to this company. The scope stays "workplace", never the legal entity's headcount.
        selected = list(latest.values())
    if len(selected) != 1:
        if not latest:
            return []
        raise Unavailable("identity_unconfirmed", f"{len(latest)} workplaces; exact address or npsWorkplaceSeq required")
    chosen = selected[0]
    # Every month of the search result is its own record (own seq); the member count is in the detail
    # operation only. Three points keep the calls few: newest, middle and oldest month.
    months = sorted((r for r in rows if (r.get("wkplNm"), r.get("wkplRoadNmDtlAddr")) == (chosen.get("wkplNm"), chosen.get("wkplRoadNmDtlAddr"))
                     and r.get("seq") and r.get("dataCrtYm")), key=lambda r: r["dataCrtYm"], reverse=True)
    picks = [months[i] for i in sorted({0, len(months) // 2, len(months) - 1})] if months else [chosen]
    fields = {"wkplNm": "사업장명", "dataCrtYm": "자료생성년월", "seq": "사업장 식별번호",
              "wkplRoadNmDtlAddr": "사업장 주소", "wkplStylDvcd": "사업장형태 코드(1 법인/2 개인)",
              "jnngpCnt": "국민연금 가입자 수(전체 종업원 수 아님)"}
    out = []
    for month in picks:
        detail = await query("getDetailInfoSearchV2", seq=month["seq"], dataCrtYm=month.get("dataCrtYm", ""))
        row = {**month, **(detail[0] if detail else {})}
        if not row.get("jnngpCnt"):
            continue
        out.append(record("국민연금 사업장 가입 현황", "https://www.data.go.kr/data/3046071/openapi.do",
                          fields_text(row, fields), as_of=row.get("dataCrtYm"), identity="verified",
                          data={"scope": "workplace", **{k: v for k, v in row.items() if k in fields}}))
    return out
