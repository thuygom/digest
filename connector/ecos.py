"""ECOS series are industry/background evidence, not company observations."""
from urllib.parse import quote
from digest.support import secret_for_env
from .core import Unavailable, fields_text, record, require


async def fetch(ctx, options, key, http):
    key = key or secret_for_env("KSKILL_BOK_ECOS_API_KEY")
    table = options.get("stat_code")
    token = key or "sample"
    if table:
        cycle = require(options.get("cycle"), "ECOS cycle required")
        start, end = require(options.get("start"), "ECOS start required"), require(options.get("end"), "ECOS end required")
        segments = ["StatisticSearch", token, "json", "kr", "1", "10" if not key else "50", table, cycle, start, end]
        segments += options.get("items", [])
        operation = "StatisticSearch"
    else:
        operation = "KeyStatisticList"
        segments = [operation, token, "json", "kr", "1", "10"]
    payload = await http.get("https://ecos.bok.or.kr/api/" + "/".join(quote(str(v), safe="") for v in segments) + "/")
    if "RESULT" in payload:
        raise Unavailable("upstream_error", "ECOS code=" + str(payload["RESULT"].get("CODE", ""))[:20])
    fields = {"CLASS_NAME": "분류", "KEYSTAT_NAME": "지표", "DATA_VALUE": "통계값", "UNIT_NAME": "단위",
              "CYCLE": "자료시점", "STAT_NAME": "통계표", "ITEM_NAME1": "항목", "TIME": "자료시점"}
    return [record("한국은행 ECOS 통계", "https://ecos.bok.or.kr/", fields_text(row, fields),
                   as_of=row.get("TIME") or row.get("CYCLE"), identity="industry", kind="industry_statistics",
                   data={"scope": "industry", **{k: row[k] for k in fields if k in row}})
            for row in payload.get(operation, {}).get("row", [])]
