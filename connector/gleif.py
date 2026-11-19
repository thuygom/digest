"""GLEIF lookup requires an exact supplied LEI; names alone do not verify a company."""
from urllib.parse import quote
from .core import Unavailable, record, require


async def fetch(ctx, options, key, http):
    lei = str(require(ctx["company"].get("lei"), "LEI required"))
    if len(lei) != 20 or not lei.isalnum():
        raise ValueError("Invalid LEI")
    payload = await http.get("https://api.gleif.org/api/v1/lei-records/" + quote(lei, safe=""))
    attrs = payload.get("data", {}).get("attributes", {})
    if attrs.get("lei") != lei:
        raise Unavailable("identity_unconfirmed", "LEI did not match")
    entity, registration = attrs.get("entity", {}), attrs.get("registration", {})
    data = {"lei": lei, "legal_name": entity.get("legalName", {}).get("name"), "status": entity.get("status"),
            "jurisdiction": entity.get("jurisdiction"), "registration_status": registration.get("status")}
    return [record("GLEIF 법인 식별", "https://api.gleif.org/api/v1/lei-records/" + lei,
                   "\n".join(f"{k}: {v}" for k, v in data.items() if v), as_of=registration.get("lastUpdate"), identity="verified", data=data)]
