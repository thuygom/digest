"""One company's original financial statement rows, with separate period and filing dates."""
import re

from .core import Unavailable, record
from .dart_company import verified_profile

FIELDS = ("rcept_no", "corp_code", "corp_name", "corp_cls", "bsns_year", "reprt_code", "sj_div", "sj_nm",
          "account_nm", "account_detail", "thstrm_nm", "thstrm_amount", "thstrm_add_amount",
          "frmtrm_nm", "frmtrm_amount", "frmtrm_q_nm", "frmtrm_q_amount", "frmtrm_add_amount",
          "bfefrmtrm_nm", "bfefrmtrm_amount", "ord", "currency")


async def fetch(ctx, options, key, http):
    division = options.get("fs_div", "CFS")
    if division not in {"CFS", "OFS"}:
        raise ValueError("fs_div must be CFS or OFS")
    profile = await verified_profile(ctx, key, http)
    code = profile["corp_code"]
    report = {1: "11013", 2: "11012", 3: "11014", 4: "11011"}[ctx["quarter"]]
    result = await http.get("https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json", params={
        "crtfc_key": key, "corp_code": code, "bsns_year": ctx["year"], "reprt_code": report, "fs_div": division})
    if result.get("status") == "013":
        return []
    if result.get("status") != "000":
        raise Unavailable("upstream_error", "DART financial status=" + str(result.get("status", ""))[:10])
    records = []
    for index, row in enumerate(result.get("list", [])):
        receipt = str(row.get("rcept_no") or "")
        if (row.get("corp_code") != code or not re.fullmatch(r"\d{14}", receipt)
                or receipt[:8] > ctx["analysis_cutoff"].replace("-", "")):
            continue
        data = {field: row[field] for field in FIELDS if field in row
                and isinstance(row[field], (str, int, float, bool, type(None)))}
        earliest_year = int(ctx["analysis_cutoff"][:4]) - 2
        for field in list(data):
            if (field.startswith("bfefrmtrm_") and ctx["year"] - 2 < earliest_year
                    or field.startswith("frmtrm_") and ctx["year"] - 1 < earliest_year):
                del data[field]
        concept = str(row.get("account_id") or "")
        if re.fullmatch(r"(?:ifrs-full|dart)_[A-Za-z0-9_]+", concept) or concept == "-표준계정코드 미사용-":
            data["financial_concept_id"] = concept
        data.update({field: profile[field] for field in ("bizr_no", "corp_code", "jurir_no")})
        data.update(bsns_year=str(ctx["year"]), reprt_code=report, fs_div=division,
                    scope="consolidated" if division == "CFS" else "separate",
                    period_end_basis="requested_report_period_end", source_row_index=index,
                    published_at=f"{receipt[:4]}-{receipt[4:6]}-{receipt[6:8]}")
        records.append(record("DART 재무제표", "https://dart.fss.or.kr/dsaf001/main.do?rcpNo=" + receipt,
                              "\n".join(f"{k}: {v}" for k, v in data.items() if v not in (None, "")),
                              as_of=ctx["period_end"], identity="verified", data=data))
    return records
