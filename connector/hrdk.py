"""Official HRDK MCP discovery and an explicitly configured read-only tool."""
import json
from .core import Unavailable, record

URL = "https://openapi.hrdkorea.or.kr/mcp"


async def fetch(ctx, options, key, http):
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    async def rpc(method, params, ident=None):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if ident is not None:
            body["id"] = ident
        payload = await http.get(URL, method="POST", headers={**headers, **http.mcp_headers}, json_body=body)
        if "error" in payload:
            raise Unavailable("upstream_error", "HRDK MCP error")
        return payload.get("result", {})

    init = await rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {},
                                  "clientInfo": {"name": "digest", "version": "0.1"}}, 1)
    headers["MCP-Protocol-Version"] = init["protocolVersion"]
    await rpc("notifications/initialized", {})
    listing = await rpc("tools/list", {}, 2)
    tool = options.get("tool")
    if not tool:
        return [record("HRDK 조회 도구", "https://openapi.hrdkorea.or.kr/mcp.html",
                       "\n".join(t["name"] + ": " + t.get("description", "") for t in listing.get("tools", [])),
                       identity="candidate", quality="snippet", data={"scope": "tool_catalog_only"})]
    descriptor = next((t for t in listing.get("tools", []) if t["name"] == tool), None)
    if not descriptor or not tool.startswith(("search_", "get_", "find_")):
        raise ValueError("Only published HRDK read tools may be called")
    args = options.get("arguments", {})
    if set(descriptor.get("inputSchema", {}).get("required", [])) - args.keys():
        raise ValueError("Required HRDK tool arguments missing")
    result = await rpc("tools/call", {"name": tool, "arguments": args}, 3)
    if result.get("isError"):
        raise Unavailable("upstream_error", "HRDK tool error")
    return [record("HRDK " + tool, "https://openapi.hrdkorea.or.kr/mcp.html", json.dumps(result, ensure_ascii=False),
                   as_of=options.get("as_of"), identity="industry", data={"scope": "industry", "tool": tool})]
