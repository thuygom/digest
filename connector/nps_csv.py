"""Official monthly NPS CSV: preserve workplace scope and original disclosure fields."""
from .file_import import read_export
from .core import Unavailable, digits, exact_name, fields_text, record, require

FIELDS = {"DATA_CRT_YM": "자료생성년월", "WKPL_NM": "사업장명", "BZOWR_RGST_NO": "공개 사업자번호",
          "WKPL_ROAD_NM_DTL_ADDR": "사업장 주소", "WKPL_STYL_DVCD": "사업장형태(1 법인/2 개인)",
          "JNNGP_CNT": "국민연금 가입자 수(전체 종업원 수 아님)", "NW_ACQZR_CNT": "신규취득",
          "LSS_JNNGP_CNT": "상실가입"}


async def fetch(ctx, options, key, http):
    c = ctx["company"]
    number = require(digits(c.get("bizNo")), "business number required")
    if len(number) != 10:
        raise Unavailable("identity_unconfirmed", "full business number required")
    rows, addresses = [], set()
    for raw in read_export(options):
        # fields maps normalized field names to source CSV column names, including Korean headers.
        row = {name: raw.get(options.get("fields", {}).get(name, name), "") for name in FIELDS}
        if str(row["WKPL_STYL_DVCD"]).strip() != "1":
            continue
        if not exact_name(c.get("name"), row["WKPL_NM"]) or digits(row["BZOWR_RGST_NO"])[:6] != number[:6]:
            continue
        address = "".join(row["WKPL_ROAD_NM_DTL_ADDR"].split())
        if digits(row["BZOWR_RGST_NO"]) != number and (not c.get("address") or address != "".join(str(c["address"]).split())):
            continue
        addresses.add(address)
        rows.append(row)
    if len(addresses) > 1:
        raise Unavailable("identity_unconfirmed", "export includes multiple workplaces; exact address required")
    return [record("국민연금 월간 공개자료", "https://www.data.go.kr/data/15083277/fileData.do", fields_text(row, FIELDS),
                   as_of=row["DATA_CRT_YM"], identity="verified", data={"scope": "workplace", **row}) for row in rows]
