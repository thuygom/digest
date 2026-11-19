"""SGIS regional industry totals, explicitly separate from company headcount."""
from digest.support import secret_for_env
from .core import Unavailable, fields_text, record, require


async def fetch(ctx, options, key, http):
    secret = require(secret_for_env("SGIS_CONSUMER_SECRET"), "SGIS_CONSUMER_SECRET required")
    year = require(options.get("year"), "SGIS source year required")
    region = require(options.get("adm_cd"), "SGIS administrative area required")
    auth = await http.get("https://sgisapi.kostat.go.kr/OpenAPI3/auth/authentication.json",
                          params={"consumer_key": key, "consumer_secret": secret})
    token = auth.get("result", {}).get("accessToken")
    if not token:
        raise Unavailable("auth_required", "SGIS access token unavailable")
    payload = await http.get("https://sgisapi.kostat.go.kr/OpenAPI3/stats/company.json", params={
        "accessToken": token, "year": year, "adm_cd": region, "low_search": "0",
        **{k: options[k] for k in ("class_code", "class_deg") if k in options}})
    if payload.get("errCd") != 0:
        raise Unavailable("upstream_error", "SGIS code=" + str(payload.get("errCd"))[:20])
    fields = {"adm_cd": "행정구역코드", "adm_nm": "지역", "company_cnt": "지역 사업체 수", "employee_cnt": "지역 종사자 수"}
    return [record("SGIS 지역 사업체통계", "https://sgis.kostat.go.kr/", f"기준연도: {year}\n" + fields_text(row, fields),
                   as_of=str(year), identity="industry", kind="industry_statistics",
                   data={"scope": "region", "year": year, **{k: row[k] for k in fields if k in row}}) for row in payload.get("result", [])]
