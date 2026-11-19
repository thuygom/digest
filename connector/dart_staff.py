"""DART staff rows retain sex/division subtotals; never sum overlapping totals."""
from .core import Unavailable, digits, fields_text, record, require


async def fetch(ctx, options, key, http):
    c = ctx["company"]
    code = require((ctx.get("existing") or {}).get("dart_corp_code") or c.get("dartCorpCode"), "dartCorpCode required")
    if len(digits(code)) != 8:
        raise ValueError("DART code must be eight digits")
    details = await http.get("https://opendart.fss.or.kr/api/company.json", params={"crtfc_key": key, "corp_code": code})
    if details.get("status") != "000":
        raise Unavailable("upstream_error", "DART company lookup rejected")
    if not digits(c.get("bizNo")) or digits(c["bizNo"]) != digits(details.get("bizr_no")):
        raise Unavailable("identity_unconfirmed", "business number must match DART registry")
    rows = await http.get("https://opendart.fss.or.kr/api/empSttus.json", params={
        "crtfc_key": key, "corp_code": code, "bsns_year": ctx["year"],
        "reprt_code": {1: "11013", 2: "11012", 3: "11014", 4: "11011"}[ctx["quarter"]]})
    if rows.get("status") == "013":
        return []
    if rows.get("status") != "000":
        raise Unavailable("upstream_error", "DART staff status=" + str(rows.get("status", ""))[:10])
    fields = {"corp_name": "법인명", "fo_bbm": "사업부문", "sexdstn": "성별", "rgllbr_co": "정규직 수",
              "cnttk_co": "계약직 수", "sm": "행 합계(다른 합계행과 합산 금지)", "stlm_dt": "결산기준일"}
    return [record("DART 직원 현황", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + row["rcept_no"],
                   fields_text(row, fields), as_of=row.get("stlm_dt"), identity="verified",
                   data={**{k: row[k] for k in fields if k in row},
                         "bizr_no": digits(details.get("bizr_no")), "corp_code": code,
                         "jurir_no": digits(details.get("jurir_no"))}) for row in rows.get("list", [])
            if row.get("rcept_no") and row.get("corp_code") == code]
