"""SEC company facts for an explicit CIK; names and ticker guesses are not used."""
import re
from .core import Unavailable, record, require


async def fetch(ctx, options, key, http):
    cik = str(require(ctx["company"].get("cik"), "SEC CIK required"))
    if not cik.isdigit() or len(cik) > 10:
        raise ValueError("Invalid CIK")
    agent = require(options.get("user_agent"), "SEC user_agent with organization/contact required")
    if "@" not in agent:
        raise ValueError("SEC contact user-agent required")
    payload = await http.get("https://data.sec.gov/api/xbrl/companyfacts/CIK" + cik.zfill(10) + ".json", headers={"User-Agent": agent})
    if str(payload.get("cik", "")).lstrip("0") != cik.lstrip("0"):
        raise Unavailable("identity_unconfirmed", "SEC CIK mismatch")
    out = []
    tags = ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "NetIncomeLoss",
            "Assets", "Liabilities", "NetCashProvidedByUsedInOperatingActivities")
    for tag in tags:
        fact = payload.get("facts", {}).get("us-gaap", {}).get(tag, {})
        for unit, values in fact.get("units", {}).items():
            matching = [v for v in values if str(v.get("end", "")) <= ctx["period_end"] and str(v.get("filed", "")) <= ctx["analysis_cutoff"]]
            for value in sorted(matching, key=lambda v: (v.get("end", ""), v.get("filed", "")), reverse=True)[:3]:
                accession = re.sub(r"\D", "", value.get("accn", ""))
                if not accession:
                    continue
                data = {"company": payload.get("entityName"), "tag": tag, "unit": unit,
                        **{k: value[k] for k in ("start", "end", "val", "form", "filed", "fy", "fp") if k in value}}
                out.append(record("SEC XBRL " + tag, f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/",
                                  "\n".join(f"{k}: {v}" for k, v in data.items()), as_of=value.get("end"), identity="verified",
                                  kind="financial_statement", data=data))
    return out
