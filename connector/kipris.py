"""Patent search results are candidates until the applicant identity is corroborated."""
from urllib.parse import unquote
from .core import Unavailable, fields_text, record, require


async def fetch(ctx, options, key, http):
    query = require(options.get("query") or ctx["company"].get("name"), "patent search query required")
    root = await http.get("https://plus.kipris.or.kr/kipo-api/kipi/patUtiModInfoSearchSevice/getWordSearch",
                          params={"ServiceKey": unquote(key), "word": query, "numOfRows": 30, "pageNo": 1}, xml=True)
    if root.findtext(".//resultCode") not in {None, "00", "0", "000"}:
        raise Unavailable("upstream_error", "KIPRIS rejected search")
    fields = {"inventionTitle": "발명명칭", "applicantName": "출원인", "applicationNumber": "출원번호",
              "applicationDate": "출원일", "registerStatus": "등록상태", "abstract": "초록", "ipcNumber": "IPC"}
    return [record("KIPRIS 특허 검색", "https://www.kipris.or.kr/", fields_text(row, fields),
                   as_of=row.get("applicationDate"), identity="candidate", data={k: row[k] for k in fields if k in row})
            for row in ({e.tag: e.text or "" for e in node} for node in root.findall(".//item"))]
