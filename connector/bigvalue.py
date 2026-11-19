"""BigValue catalog and documented residential POST products."""
from .core import Unavailable, record, require
from digest.support import secret_for_env


async def fetch(ctx, options, key, http):
    key = key or secret_for_env("BIGVALUE_API_KEY")
    base = "https://datamarket-api.bigvalue.ai"
    catalog = await http.get(base + "/api/v1/data-products")
    products = catalog.get("products", [])
    slug = options.get("product")
    if not slug:
        return [record("BigValue 제공상품", "https://datamarket.bigvalue.ai/reference", p.get("name", "") + "\n" + p.get("description", ""),
                       identity="candidate", quality="snippet", data={"slug": p.get("slug"), "scope": "catalog_only"}) for p in products]
    require(key, "BIGVALUE_API_KEY required for data products")
    product = next((p for p in products if p.get("slug") == slug), None)
    require(product, "product not found in live catalog")
    endpoint = product["endpoint"]
    if not endpoint.startswith("/api/v1/data-products/") or ".." in endpoint:
        raise ValueError("Invalid product endpoint")
    body = require(options.get("query"), "product query JSON required")
    payload = await http.get(base + endpoint, method="POST", headers={"X-API-KEY": key}, json_body=body)
    # Property data is background. It does not prove this company owns the property.
    import json
    return [record("BigValue " + product["name"], "https://datamarket.bigvalue.ai/reference",
                   json.dumps(payload, ensure_ascii=False), as_of=options.get("as_of"), identity="candidate",
                   data={"scope": "property_not_company", "product": slug})]
