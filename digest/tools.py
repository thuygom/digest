"""Feature inventory; execution binds real callbacks to an authenticated request."""
from connector.core import load_config


def available_tools():
    stages = [
        ("report.complete", "report", []), ("company_cache.read", "postgres", []),
        ("company.fetch", "postgres", []), ("news_cache.read", "postgres", ["company.fetch"]),
        ("evidence_cache.read", "postgres", ["company.fetch"]),
        ("logo", "browser", ["company.fetch"]), ("website", "browser", ["company.fetch"]),
        ("dart", "http", ["company.fetch"]), ("connectors.collect", "http", ["website", "dart"]),
        ("analysis.business", "openai", ["connectors.collect", "news_cache.read", "evidence_cache.read"]),
        ("analysis.news", "openai", ["connectors.collect", "news_cache.read", "evidence_cache.read"]),
        ("analysis.financial", "openai", ["connectors.collect", "news_cache.read", "evidence_cache.read"]),
        ("analysis.risk", "openai", ["connectors.collect", "news_cache.read", "evidence_cache.read"]),
        ("report.write", "openai", ["analysis.business", "analysis.news", "analysis.financial", "analysis.risk"]),
        ("report.quality", "cpu", ["report.write"]),
        ("report.publish", "filesystem", ["report.quality"]),
        ("report.persist", "postgres", ["report.publish"]), ("batch.run", "io", []),
        ("evidence.review", "cpu", []), ("evidence.persist", "postgres", ["evidence.review"]),
    ]
    tools = [{"name": name, "resource": resource, "depends_on": after, "server_bound": True}
            for name, resource, after in stages] + [
        {"name": "connector." + name, "resource": "http" if spec.get("module") not in {"file_import", "nps_csv"} else "filesystem",
         "enabled": spec["enabled"], "depends_on": ["dart"] if name == "dart_staff" else [], "server_bound": True}
        for name, spec in load_config()["connectors"].items()]
    for tool in tools:
        tool["inputSchema"] = {"type": "object", "properties": {}, "additionalProperties": False}
        tool["description"] = "Execute the server-bound " + tool["name"] + " capability using the current authorized request."
    return tools


if __name__ == "__main__":
    import json
    print(json.dumps(available_tools(), ensure_ascii=False, indent=2))
