"""Deep MCP server (0.29.0): expose Deep to any MCP client (Claude Desktop, Cursor, OpenCode, ...) over stdio.

Run:  ``.venv\\Scripts\\python.exe -m vani.mcp_server``  (JSON-RPC 2.0 MCP over stdin/stdout; logs go to stderr only)

Tools:
- ``deep_status``             — Deep version, features on, phone/tunnel/Android-agent/always-on summary (live portal,
                                falls back to local config when the dashboard is not reachable)
- ``deep_memory_search``      — search Deep's Second Brain (local index)
- ``deep_memory_add``         — add a note to Deep's Second Brain
- ``deep_computer_history``   — search / summarize the local Computer History timeline (last N hours)

MCP config example:  {"mcpServers": {"deep": {"command": "<repo>\\.venv\\Scripts\\python.exe", "args": ["-m", "vani.mcp_server"]}}}
Feature switch: Settings -> Features -> "MCP server" (VANI_MCP_SERVER=false disables). Nothing is exposed to the
network — stdio only; secrets/env values are never returned by any tool.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request

from . import __version__, features

PROTOCOL = "2024-11-05"
SERVER_NAME = "deep-assistant"
DEFAULT_PORTAL = "http://127.0.0.1:47840"

TOOLS = [
    {
        "name": "deep_status",
        "description": "Deep assistant status: version, features on, phone app, Android agent, tunnel and always-on "
                       "background autostart. Uses the live local dashboard when Deep is running.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "deep_memory_search",
        "description": "Search Deep's local Second Brain (notes, documents, PDFs, indexed sites/memories) for a query.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to search for"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 20, "description": "Max results (default 6)"}},
            "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "deep_memory_add",
        "description": "Add a note to Deep's local Second Brain so it is available in future conversations/tasks.",
        "inputSchema": {"type": "object", "properties": {
            "title": {"type": "string", "description": "Short title"},
            "text": {"type": "string", "description": "Note text"}},
            "required": ["text"], "additionalProperties": False},
    },
    {
        "name": "deep_computer_history",
        "description": "Search or summarize Deep's local Computer History timeline (which app/window was in front, when). "
                       "Without query: summary of the last N hours with top apps and recent items.",
        "inputSchema": {"type": "object", "properties": {
            "query": {"type": "string", "description": "Optional text to search in app/title"},
            "hours": {"type": "integer", "minimum": 1, "maximum": 720, "description": "Hours to summarize (default 24)"},
            "limit": {"type": "integer", "minimum": 1, "maximum": 60, "description": "Max items (default 15)"}},
            "additionalProperties": False},
    },
    {
        "name": "deep_mcp_servers",
        "description": "List external MCP servers configured in mcp_servers.json with their tools (spawns each briefly). "
                       "Optional server name filters to one server.",
        "inputSchema": {"type": "object", "properties": {"server": {"type": "string"}}, "additionalProperties": False},
    },
    {
        "name": "deep_mcp_call",
        "description": "Call a tool on a configured external MCP server (see deep_mcp_servers).",
        "inputSchema": {"type": "object", "properties": {
            "server": {"type": "string"}, "tool": {"type": "string"}, "arguments": {"type": "object"}},
            "required": ["server", "tool"], "additionalProperties": False},
    },
    {
        "name": "deep_connector_list",
        "description": "List connectors (Slack, Notion, GitHub, Telegram) with configured status and available actions.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "deep_connector_call",
        "description": "Call a connector action: slack list_channels/post_message, notion search, github notifications, "
                       "telegram send_message. Arguments: {channel,text} / {query,limit} / {chat,text}.",
        "inputSchema": {"type": "object", "properties": {
            "connector": {"type": "string"}, "action": {"type": "string"}, "arguments": {"type": "object"}},
            "required": ["connector", "action"], "additionalProperties": False},
    },
]
_TOOL_NAMES = {t["name"] for t in TOOLS}


def _text_result(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": str(text)[:24000]}], "isError": bool(error)}


def _portal_summary(base: str) -> dict:
    req = urllib.request.Request(base.rstrip("/") + "/api/portal", headers={"User-Agent": f"Deep-MCP/{__version__}"})
    with urllib.request.urlopen(req, timeout=4) as r:
        d = json.loads(r.read().decode("utf-8"))
    rem = d.get("remote") or {}
    ph = rem.get("phone") or {}
    return {
        "ok": True, "source": "live portal", "version": d.get("version"), "portal": d.get("portal"),
        "features_on": sum(1 for f in (d.get("features_detail") or []) if f.get("enabled")),
        "features_total": len(d.get("features_detail") or []),
        "phone_running": bool(rem.get("phone_running")), "apk_version": ph.get("apk_version"),
        "android_agent": {k: (ph.get("agent") or {}).get(k) for k in ("connected", "state", "goal", "enabled")},
        "tunnel": {k: (rem.get("tunnel") or {}).get(k) for k in ("state", "url", "health")},
        "always_on": {k: (d.get("always_on") or {}).get(k) for k in ("autostart", "matches_current")},
        "computer_history": {k: (d.get("computer_history") or {}).get(k) for k in ("total", "collector")},
    }


def call_tool(name: str, args: dict | None, base: str = DEFAULT_PORTAL) -> dict:
    """Execute one tool and return a JSON-able dict (raises KeyError for unknown tools)."""
    args = args if isinstance(args, dict) else {}
    if name not in _TOOL_NAMES:
        raise KeyError(name)
    if name == "deep_status":
        try:
            return _portal_summary(base)
        except Exception:
            return {
                "ok": True, "source": "local", "version": __version__,
                "dashboard": f"not reachable at {base} (Deep may be starting or the live dashboard is off)",
                "features_on": sum(1 for f in features.FEATURES if features.on(f.id)), "features_total": len(features.FEATURES),
            }
    if name == "deep_memory_search":
        from . import second_brain
        q = str(args.get("query") or "").strip()
        if not q:
            return {"ok": False, "error": "query is required"}
        limit = max(1, min(20, int(args.get("limit") or 6)))
        return {"ok": True, "query": q, "results": second_brain.search(q, limit=limit)}
    if name == "deep_memory_add":
        from . import second_brain
        text = str(args.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "text is required"}
        title = str(args.get("title") or "MCP note").strip()[:120] or "MCP note"
        res = second_brain.ingest_text(title, text[:20000], kind="note", source="mcp")
        return {"ok": True, "title": title, "result": str(res)[:300]}
    if name == "deep_mcp_servers":
        from . import mcp_client
        if not features.on("mcp_client"):
            return {"ok": False, "error": "MCP client feature off hai (VANI_MCP_CLIENT=false)."}
        names = mcp_client.server_names()
        only = str(args.get("server") or "").strip()
        if only:
            names = [n for n in names if n == only]
        return {"ok": True, "servers": [mcp_client.list_server_tools(n) for n in names]}
    if name == "deep_mcp_call":
        from . import mcp_client
        if not features.on("mcp_client"):
            return {"ok": False, "error": "MCP client feature off hai (VANI_MCP_CLIENT=false)."}
        srv, tool = str(args.get("server") or "").strip(), str(args.get("tool") or "").strip()
        if not srv or not tool:
            return {"ok": False, "error": "server aur tool dono chahiye."}
        return mcp_client.call(srv, tool, args.get("arguments") if isinstance(args.get("arguments"), dict) else {})
    if name == "deep_connector_list":
        from . import connectors
        return {"ok": True, "feature": bool(features.on("connectors")), "connectors": connectors.status()}
    if name == "deep_connector_call":
        from . import connectors
        return connectors.call(str(args.get("connector") or ""), str(args.get("action") or ""),
                               args.get("arguments") if isinstance(args.get("arguments"), dict) else {})
    if name == "deep_computer_history":
        from . import computer_history
        q = str(args.get("query") or "").strip()
        if q:
            limit = max(1, min(60, int(args.get("limit") or 20)))
            return {"ok": True, "query": q, "items": computer_history.search(q, limit=limit)}
        hours = max(1, min(720, int(args.get("hours") or 24)))
        limit = max(1, min(60, int(args.get("limit") or 15)))
        return {"ok": True, **computer_history.summary(hours=hours, limit=limit)}
    raise KeyError(name)


def handle(msg: dict, base: str = DEFAULT_PORTAL) -> dict | None:
    """Handle one JSON-RPC message (MCP). Returns the response dict, or None for notifications."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    mid = msg.get("id")
    method = str(msg.get("method") or "")
    if method == "initialize":
        result = {"protocolVersion": PROTOCOL, "capabilities": {"tools": {"listChanged": False}},
                  "serverInfo": {"name": SERVER_NAME, "version": __version__}}
    elif method == "notifications/initialized":
        return None
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        name = str(params.get("name") or "")
        try:
            if name not in _TOOL_NAMES:
                raise KeyError(name)
            out = call_tool(name, params.get("arguments") or {}, base=base)
            result = _text_result(json.dumps(out, ensure_ascii=False, default=str))
        except Exception as e:  # noqa: BLE001 - report tool errors as MCP tool error content
            result = _text_result(f"Tool error: {type(e).__name__}: {str(e)[:180]}", error=True)
    else:
        if mid is None:
            return None
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Deep MCP server (stdio JSON-RPC 2.0)")
    ap.add_argument("--portal", default=DEFAULT_PORTAL, help="Local Deep dashboard URL (default http://127.0.0.1:47840)")
    a = ap.parse_args(argv)
    if not features.on("mcp_server"):
        print("[mcp] Deep MCP server is off (Settings -> Features -> MCP server / VANI_MCP_SERVER=false).", file=sys.stderr)
        return 1
    print(f"[mcp] Deep MCP server v{__version__} ready (stdio)", file=sys.stderr)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception as e:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {str(e)[:80]}"}}
        else:
            try:
                out = handle(msg, base=a.portal)
            except Exception as e:  # pragma: no cover - defensive
                out = {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None,
                       "error": {"code": -32603, "message": f"Internal error: {type(e).__name__}"}}
        if out is not None:
            sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
