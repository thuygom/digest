"""Stream one official NPS CSV; keep corporate cohort matches, never the full archive."""
import argparse
import codecs
import csv
from datetime import datetime, timezone
import json
from itertools import chain
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from connector.core import digits, record
from connector.nps_csv import FIELDS
from digest.support import canonical_company_name

HEADERS = dict(zip(FIELDS, ("자료생성년월", "사업장명", "사업자등록번호", "사업장도로명상세주소",
                          "사업장형태구분코드 1 법인 2 개인", "가입자수", "신규취득자수", "상실가입자수")))


def collect(args):
    parsed = urlsplit(args.url)
    if parsed.scheme != "https" or parsed.netloc != "www.data.go.kr" or parsed.path != "/cmm/cmm/fileDownload.do":
        raise ValueError("Only the official public file-download endpoint is allowed")
    cohort = json.loads(args.cohort.read_text())
    bundles = json.loads(args.dart_bundles.read_text()) if args.dart_bundles else []
    profiles = {b["company"]["bizNo"]: b["records"][0]["data"] for b in bundles
                if b["records"][0]["data"].get("bizr_no") == b["company"].get("bizNo")}
    index = {}
    for company in cohort:
        profile = profiles.get(company.get("bizNo"), {})
        aliases = {canonical_company_name(company.get("name")), canonical_company_name(profile.get("corp_name"))} - {""}
        for alias in aliases:
            index.setdefault(alias, []).append(company)
    output, pending = [], []
    stats = {"rows": 0, "corporate_rows": 0, "name_candidates": 0, "prefix_candidates": 0, "bytes": 0}
    began = time.monotonic()
    collected_at = datetime.now(timezone.utc).isoformat()
    with httpx.stream("GET", args.url, timeout=20, follow_redirects=False) as response:
        response.raise_for_status()
        if int(response.headers.get("content-length") or 0) > 160 * 1024 * 1024:
            raise ValueError("Archive exceeds 160 MiB")
        chunks = response.iter_bytes()
        first = next(chunks)
        header = first.split(b"\n", 1)[0]
        try:
            header.decode("utf-8-sig")
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            header.decode("cp949")
            encoding = "cp949"
        stats["encoding"] = encoding

        def lines():
            decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
            buffer = ""
            def bounded(chunk):
                stats["bytes"] += len(chunk)
                if stats["bytes"] > 160 * 1024 * 1024 or time.monotonic() - began > 120:
                    raise ValueError("Download size/time bound exceeded")
                return decoder.decode(chunk)
            for chunk in chain((first,), chunks):
                buffer += bounded(chunk)
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    yield line + "\n"
                if len(buffer) > 1024 * 1024:
                    raise ValueError("CSV line exceeds 1 MiB")
            buffer += decoder.decode(b"", final=True)
            if buffer:
                yield buffer

        reader = csv.DictReader(lines())
        if not set(HEADERS.values()) <= set(reader.fieldnames or []):
            raise ValueError("Official CSV header mapping changed")
        for raw in reader:
            stats["rows"] += 1
            row = {field: raw.get(header, "") for field, header in HEADERS.items()}
            if str(row["WKPL_STYL_DVCD"]).strip() != "1":
                continue
            stats["corporate_rows"] += 1
            candidates = index.get(canonical_company_name(row["WKPL_NM"]), [])
            if not candidates:
                continue
            stats["name_candidates"] += 1
            disclosed = digits(row["BZOWR_RGST_NO"])
            verified = []
            considered = []
            for company in candidates:
                business = digits(company.get("bizNo"))
                if len(business) != 10 or len(disclosed) < 6 or disclosed[:6] != business[:6]:
                    continue
                stats["prefix_candidates"] += 1
                profile = profiles.get(business, {})
                address = "".join(str(company.get("address") or profile.get("adres") or "").split())
                exact_address = bool(address) and address == "".join(str(row["WKPL_ROAD_NM_DTL_ADDR"]).split())
                considered.append(company["name"])
                if disclosed == business or exact_address:
                    verified.append((company, "full_business_number_and_name" if disclosed == business else "masked_prefix_name_exact_verified_address"))
            if len(verified) == 1:
                company, basis = verified[0]
                data = {"scope": "workplace", **row, "bizr_no": company["bizNo"], "identity_match_basis": basis}
                item = record("국민연금 월간 공개자료", "https://www.data.go.kr/data/15083277/fileData.do",
                              "\n".join(f"{field}: {value}" for field, value in data.items()),
                              as_of=row["DATA_CRT_YM"], identity="verified", data=data)
                item.update(provider="nps_csv", collected_at=collected_at)
                output.append({"company": company, "record": item})
            else:
                pending.append({"candidate_company_names": considered or [c["name"] for c in candidates],
                                "reason": "ambiguous_exact_match" if len(verified) > 1 else "identity_not_exact", "public_workplace_fields": row})
    stats.update(exact_matches=len(output), pending_rows=len(pending), elapsed_seconds=round(time.monotonic()-began, 3),
                 collected_at=collected_at, download_url=args.url, full_csv_persisted=False)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for filename, obj in (("nps-exact-matches.json", output), ("nps-pending-candidates.json", pending), ("nps-stream-summary.json", stats)):
        (args.output_dir / filename).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--cohort", required=True, type=Path)
    parser.add_argument("--dart-bundles", type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    collect(parser.parse_args())
