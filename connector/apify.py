"""Read an existing Actor dataset. Collection job execution remains explicitly operator-controlled."""
from urllib.parse import quote
from .core import require
from .web_common import normalize


async def fetch(ctx, options, key, http):
    dataset = require(options.get("dataset_id"), "existing Apify dataset_id required")
    payload = await http.get("https://api.apify.com/v2/datasets/" + quote(str(dataset), safe="") + "/items",
                             headers={"Authorization": "Bearer " + key}, params={"clean": "true", "limit": 50, "format": "json"})
    if not isinstance(payload, list):
        raise ValueError("Invalid Apify dataset")
    return normalize(ctx["company"], payload, "Apify")
