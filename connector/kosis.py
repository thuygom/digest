"""KOSIS parameter-based data retrieval; table dimensions must be supplied explicitly."""
from .core import Unavailable, fields_text, record, require


async def fetch(ctx, options, key, http):
    params = {"method": "getList", "apiKey": key, "format": "json", "jsonVD": "Y"}
    for name in ("orgId", "tblId", "itmId", "prdSe", "startPrdDe", "endPrdDe", "objL1"):
        params[name] = require(options.get(name), "KOSIS option required: " + name)
    params.update({k: v for k, v in options.items() if k in {"objL2", "objL3", "objL4", "objL5", "objL6", "objL7", "objL8"}})
    payload = await http.get("https://kosis.kr/openapi/Param/statisticsParameterData.do", params=params)
    if not isinstance(payload, list):
        raise Unavailable("upstream_error", "KOSIS code=" + str(payload.get("err", "unknown"))[:20])
    fields = {"TBL_NM": "통계표", "ITM_NM": "항목", "C1_NM": "분류1", "C2_NM": "분류2", "C3_NM": "분류3",
              "PRD_DE": "기간", "DT": "값", "UNIT_NM": "단위"}
    return [record("KOSIS 산업통계", "https://kosis.kr/statHtml/statHtml.do?orgId=" + str(params["orgId"]) + "&tblId=" + str(params["tblId"]),
                   fields_text(row, fields), as_of=row.get("PRD_DE"), identity="industry", kind="industry_statistics",
                   data={"scope": "industry", **{k: row[k] for k in fields if k in row}}) for row in payload[:50]]
