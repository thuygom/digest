"""Read licensed exports using an explicit, documented column mapping."""
import csv
import json
from pathlib import Path
from .core import digits, fields_text, record, require


def read_export(options):
    path = Path(require(options.get("path"), "local export path and field mapping required"))
    if path.stat().st_size > 10 * 1024 * 1024:
        raise ValueError("Import exceeds 10 MiB")
    if path.suffix.lower() == ".csv":
        with path.open(encoding=options.get("encoding", "utf-8-sig"), newline="") as stream:
            rows = list(csv.DictReader(stream))
    elif path.suffix.lower() == ".json":
        payload = json.loads(path.read_text())
        rows = payload.get("records", []) if isinstance(payload, dict) else payload
    else:
        raise ValueError("Only CSV and JSON exports are supported")
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError("Invalid export row list")
    return rows


async def fetch(ctx, options, key, http):
    rows = read_export(options)
    mapping = options.get("fields", {})
    def value(row, name):
        return row.get(mapping.get(name, name))
    company_number = require(digits(ctx["company"].get("bizNo")), "business number required for imports")
    out = []
    for row in rows:
        if not isinstance(row, dict) or digits(value(row, "bizNo")) != company_number:
            continue
        text = value(row, "text") or fields_text(row, options.get("data_fields", {}))
        if not text:
            continue
        out.append(record(value(row, "title") or "기업 자료", value(row, "url") or options.get("source_url", ""), text,
                          as_of=value(row, "as_of"), identity="verified", quality=options.get("quality", "full_text"),
                          kind=options.get("kind", "company_data"), data={"scope": options.get("scope", "company")}))
    return out
