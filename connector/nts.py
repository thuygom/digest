"""NTS business registration status, using the supplied business number."""
from urllib.parse import unquote
from .core import Unavailable, digits, fields_text, record, require


async def fetch(ctx, options, key, http):
    number = require(digits(ctx["company"].get("bizNo")) or digits((ctx.get("existing") or {}).get("dart_biz_no")), "business number required")
    if len(number) != 10:
        raise ValueError("business number must have ten digits")
    payload = await http.get("https://api.odcloud.kr/api/nts-businessman/v1/status", method="POST",
                             params={"serviceKey": unquote(key)}, json_body={"b_no": [number]})
    if payload.get("status_code") not in {"OK", None}:
        raise Unavailable("upstream_error", "NTS status not OK")
    fields = {"b_no": "사업자번호", "b_stt": "사업자 상태", "tax_type": "과세유형", "end_dt": "폐업일"}
    return [record("국세청 사업자 상태", "https://www.data.go.kr/data/15081808/openapi.do", fields_text(row, fields),
                   as_of=ctx["analysis_cutoff"], identity="verified", data={"scope": "current_status", **{k: row[k] for k in fields if k in row}})
            for row in payload.get("data", []) if digits(row.get("b_no")) == number]
