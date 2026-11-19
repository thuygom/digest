"""Bounded contract lookup by known contract numbers or contracting institution."""
import re
from urllib.parse import unquote
from .core import digits, fields_text, public_items, record, require


async def fetch(ctx, options, key, http):
    number = require(digits(ctx["company"].get("bizNo")), "business number required")
    suffix = {"goods": "Thng", "service": "Servc", "construction": "Cnstwk", "foreign": "Frgcpt"}[options.get("business_type", "service")]
    url = "https://apis.data.go.kr/1230000/ao/CntrctInfoService/getCntrctInfoList" + suffix
    contract_numbers = options.get("contract_numbers") or ctx["company"].get("g2bContractNumbers", [])
    institution = options.get("institution")
    require(contract_numbers or institution, "g2bContractNumbers or contracting institution required; unbounded national scan is not used")
    queries = [{"inqryDiv": "3", "cntrctNo": n} for n in contract_numbers[:5]]
    if not queries:
        queries = [{"inqryDiv": "1", "cntrctInsttNm": institution,
                    "inqryBgnDate": str(require(options.get("start"), "G2B start YYYYMMDD required")) + "0000",
                    "inqryEndDate": str(require(options.get("end"), "G2B end YYYYMMDD required")) + "2359"}]
    fields = {"untyCntrctNo": "통합계약번호", "cntrctNo": "계약번호", "cntrctNm": "계약명", "cntrctCnclsDate": "계약체결일",
              "cntrctInsttNm": "계약기관", "dmndInsttNm": "수요기관", "thtmCntrctAmt": "해당차수 계약금액(회계매출 아님)",
              "totCntrctAmt": "전체 계약금액(개별기업 귀속액 아님)", "corpList": "계약구성원 원문", "cntrctDtlInfoUrl": "계약 상세"}
    out = []
    for query in queries:
        payload = await http.get(url, params={"serviceKey": unquote(key), "type": "json", "pageNo": 1, "numOfRows": 50, **query})
        for row in public_items(payload):
            text = str(row.get("corpList") or "")
            matched = bool(re.search(r"(?<!\d)" + re.escape(number) + r"(?!\d)", re.sub(r"(?<=\d)-(?=\d)", "", text)))
            if not matched:
                continue
            out.append(record("나라장터 계약", row.get("cntrctDtlInfoUrl") or "https://www.g2b.go.kr/",
                              fields_text(row, fields), as_of=row.get("cntrctCnclsDate"), identity="verified",
                              data={"scope": "contract_total_not_company_revenue", "coverage": "bounded_query_first_50_rows",
                                    **{k: row[k] for k in fields if k in row}}))
    return out
