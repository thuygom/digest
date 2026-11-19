"""Financial Services Commission outline and statement operations."""
from urllib.parse import unquote
from .core import digits, exact_name, fields_text, public_items, record, require


async def fetch(ctx, options, key, http):
    c = ctx["company"]
    operation = options.get("operation", "outline")
    crno = digits(c.get("jurirNo") or c.get("jurir_no") or c.get("corporateNumber") or (ctx.get("existing") or {}).get("dart_jurir_no"))
    if operation == "outline":
        url = "https://apis.data.go.kr/1160100/service/GetCorpBasicInfoService_V2/getCorpOutline_V2"
        filters = {"crno": crno} if crno else {"corpNm": require(c.get("name"), "company name required")}
    else:
        if not crno:
            outlines = await fetch(ctx, {"operation": "outline"}, key, http)
            matches = {digits(r["data"].get("crno")) for r in outlines if r["identity"] == "verified" and r["data"].get("crno")}
            if len(matches) == 1:
                crno = matches.pop()
        require(crno, "corporateNumber required for financial statements")
        url = "https://apis.data.go.kr/1160100/service/GetFinaStatInfoService_V2/" + {
            "summary": "getSummFinaStat_V2", "balance": "getBs_V2", "income": "getIncoStat_V2"}[operation]
        filters = {"crno": crno, "bizYear": str(ctx["year"] - 1 if ctx["quarter"] < 4 else ctx["year"])}
    rows = []
    # The statements reach this API about a year late (a non-listed company's latest year can be missing),
    # so an empty year falls back to the two before it. The record keeps its own business year.
    for step in range(3 if operation != "outline" else 1):
        if step:
            filters = {**filters, "bizYear": str(int(filters["bizYear"]) - 1)}
        payload = await http.get(url, params={"serviceKey": unquote(key), "resultType": "json", "numOfRows": 50, "pageNo": 1, **filters})
        rows = public_items(payload)
        if rows:
            break
    fields = {"corpNm": "법인명", "crno": "법인등록번호", "bzno": "사업자번호", "basDt": "자료기준일",
              "enpRprFnm": "대표자", "enpEstbDt": "설립일", "enpEmpeCnt": "종업원 수", "enpMainBizNm": "주요사업",
              "sicNm": "업종", "bizYear": "사업연도", "fnclDcdNm": "재무제표 구분", "curSaleAmt": "당기 매출액",
              "curOpbizProfAmt": "당기 영업이익", "curCrtmNpfAmt": "당기순이익", "curTastAmt": "당기 자산총계",
              "curTlblAmt": "당기 부채총계", "curCptlAmt": "당기 자본금", "acnm": "계정명", "crtmAcitAmt": "당기 계정금액",
              "enpSaleAmt": "매출액", "enpBzopPft": "영업이익", "enpCrtmNpf": "당기순이익", "enpTastAmt": "자산총계",
              "enpTdbtAmt": "부채총계", "enpTcptAmt": "자본총계", "enpCptlAmt": "자본금", "acitNm": "계정과목명",
              "lastOpegDt": "자료갱신일", "enpHmpgUrl": "홈페이지", "enpBsadr": "본점주소"}
    out = []
    seen = set()
    for row in sorted(rows, key=lambda r: str(r.get("basDt") or r.get("lastOpegDt") or ""), reverse=True):
        number_match = bool(crno) and crno == digits(row.get("crno"))
        business_match = bool(digits(c.get("bizNo"))) and digits(c["bizNo"]) == digits(row.get("bzno"))
        if not (number_match or business_match or exact_name(c.get("name"), row.get("corpNm"))):
            continue
        identity = "verified" if number_match or business_match else "candidate"
        signature = (str(row.get("crno")), str(row.get("bizYear")), str(row.get("acitId") or row.get("acitNm") or row.get("acnm")), str(row.get("fnclDcdNm")))
        if signature in seen:
            continue
        seen.add(signature)
        values = {k: row[k] for k in fields if k in row}
        out.append(record("금융위 기업" + ("개요" if operation == "outline" else " 재무 " + operation),
                          "https://www.data.go.kr/data/" + ("15043184" if operation == "outline" else "15043459") + "/openapi.do",
                          fields_text(row, fields), as_of=(row.get("basDt") or row.get("lastOpegDt")) if operation == "outline" else
                          row.get("bizYear"), identity=identity,
                          kind="company_data" if operation == "outline" else "financial_statement", data=values))
    return out
