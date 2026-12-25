"""0.49.0 — MCP everywhere + connectors + named-tunnel wizard + verified vision clicks:
token connectors (Slack/Notion/GitHub/Telegram), tunnel named config files/status/endpoint, MCP server proxy tools
(deep_mcp_servers/deep_mcp_call/deep_connector_list/deep_connector_call), vision_click verify wiring, 52 features,
portal-v30."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from vani import connectors, dashboard, features, live, mcp_server, phone, tunnel, vault, vision_control
import vani


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
                         remote_only_state=None)
    yield env_sandbox
    phone.stop()
    live.stop()
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


# ---------------- connectors ----------------
def test_connectors_status_and_calls_with_mocked_http(monkeypatch):
    st0 = connectors.status(env={})
    assert [c["id"] for c in st0] == ["slack", "notion", "github", "telegram"] and not any(c["configured"] for c in st0)
    env = {"SLACK_BOT_TOKEN": "xoxb-test", "VANI_TELEGRAM_TOKEN": "123:abc"}
    st = {c["id"]: c for c in connectors.status(env=env)}
    assert st["slack"]["configured"] and st["telegram"]["configured"] and not st["notion"]["configured"]
    assert set(st["slack"]["actions"]) == {"list_channels", "post_message"}
    assert connectors.configured(env=env) == ["slack", "telegram"]
    assert not any(connectors.status(env={"VANI_CONNECTORS": "false", "SLACK_BOT_TOKEN": "x"})[i]["configured"] for i in range(4))

    calls = []
    replies = {}

    def fake_http(method, url, *, token="", payload=None, headers=None, timeout=15):
        calls.append({"method": method, "url": url, "token": token, "payload": payload, "headers": headers or {}})
        nxt = replies.get(url, {})
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    monkeypatch.setattr(connectors, "_http_json", fake_http)
    replies["https://slack.com/api/chat.postMessage"] = {"ok": True, "channel": "C1", "ts": "111.222"}
    r = connectors.call("slack", "post_message", {"channel": "C1", "text": "hello"}, env={"SLACK_BOT_TOKEN": "s-tok"})
    assert r["ok"] and r["data"] == {"channel": "C1", "ts": "111.222"}
    assert calls[-1]["method"] == "POST" and calls[-1]["token"] == "s-tok"
    assert calls[-1]["payload"] == {"channel": "C1", "text": "hello"}
    replies["https://slack.com/api/chat.postMessage"] = {"ok": False, "error": "channel_not_found"}
    r = connectors.call("slack", "post_message", {"channel": "bad", "text": "x"}, env={"SLACK_BOT_TOKEN": "s-tok"})
    assert r["ok"] is False and "channel_not_found" in r["error"]
    replies["https://slack.com/api/conversations.list?limit=50&exclude_archived=true"] = {
        "ok": True, "channels": [{"id": "C1", "name": "general"}, {"id": "C2", "name": "random"}]}
    r = connectors.call("slack", "list_channels", {}, env={"SLACK_BOT_TOKEN": "s-tok"})
    assert r["ok"] and [c["name"] for c in r["data"]["channels"]] == ["general", "random"]

    replies["https://api.notion.com/v1/search"] = {"results": [
        {"object": "page", "id": "p1", "url": "https://notion.so/p1", "properties": {"Name": {"type": "title", "title": [{"plain_text": "Deep Roadmap"}]}}},
        {"object": "database", "id": "d1", "url": "https://notion.so/d1", "title": [{"plain_text": "Tasks DB"}]}]}
    r = connectors.call("notion", "search", {"query": "roadmap", "limit": 5}, env={"NOTION_TOKEN": "n-tok"})
    assert r["ok"] and [(x["type"], x["title"]) for x in r["data"]["results"]] == [("page", "Deep Roadmap"), ("database", "Tasks DB")]
    assert calls[-1]["headers"].get("Notion-Version") == "2022-06-28" and calls[-1]["payload"]["query"] == "roadmap"

    replies["https://api.github.com/notifications?all=false&per_page=20"] = [
        {"id": "1", "subject": {"title": "Fix bug", "type": "PullRequest"}, "repository": {"full_name": "a/b"}, "unread": True}]
    r = connectors.call("github", "notifications", {}, env={"GITHUB_TOKEN": "g-tok"})
    assert r["ok"] and r["data"]["notifications"][0]["title"] == "Fix bug" and r["data"]["notifications"][0]["repo"] == "a/b"

    replies["https://api.telegram.org/bot999:SECRET/sendMessage"] = {"ok": True, "result": {"message_id": 7}}
    r = connectors.call("telegram", "send_message", {"chat": "42", "text": "ping"}, env={"VANI_TELEGRAM_TOKEN": "999:SECRET"})
    assert r["ok"] and r["data"]["message_id"] == 7 and calls[-1]["payload"] == {"chat_id": "42", "text": "ping"}
    replies["https://api.telegram.org/bot999:SECRET/sendMessage"] = ConnectionError(
        "HTTPSConnectionPool: url: /bot999:SECRET/sendMessage failed")
    r = connectors.call("telegram", "send_message", {"text": "ping"}, env={"VANI_TELEGRAM_TOKEN": "999:SECRET", "VANI_TELEGRAM_CHAT": "42"})
    assert r["ok"] is False and "999:SECRET" not in r["error"] and "bot***" in r["error"]

    assert connectors.call("slack", "post_message", {"channel": "C", "text": "x"}, env={})["ok"] is False
    assert connectors.call("slack", "bogus", {}, env={"SLACK_BOT_TOKEN": "x"})["ok"] is False
    assert "Unknown connector" in connectors.call("myspace", "x", {}, env={})["error"]
    assert connectors.call("slack", "list_channels", {}, env={"SLACK_BOT_TOKEN": "x", "VANI_CONNECTORS": "false"})["ok"] is False
    assert features.on("connectors", env={"VANI_CONNECTORS": "off"}) is False


# ---------------- tunnel named config ----------------
def test_tunnel_named_save_clear_and_status_no_token_leak(env_sandbox):
    st = tunnel.save_named("tok-secret-abc", "https://deep.example.com/")
    assert st["ok"] and st["named_configured"] is True and st["hostname"] == "https://deep.example.com" and st["token_set"] is True
    assert tunnel.TOKEN_FILE.is_file() and tunnel.HOSTNAME_FILE.is_file()
    cfg = tunnel.named_config({})
    assert cfg["token"] == "tok-secret-abc" and cfg["hostname"] == "https://deep.example.com"
    s = tunnel.status()
    blob = json.dumps(s)
    assert s["named_configured"] is True and s["hostname"] == "https://deep.example.com"
    assert "tok-secret-abc" not in blob and "token" not in blob.lower()
    # token-only save keeps/clears hostname as instructed
    tunnel.clear_named()
    assert not tunnel.TOKEN_FILE.exists() and not tunnel.HOSTNAME_FILE.exists()
    assert tunnel.status()["named_configured"] is False and tunnel.status()["hostname"] == ""
    tunnel.save_named("t2", None)
    assert tunnel.named_config({}) == {"token": "t2", "hostname": ""}
    tunnel.save_named(None, "h2.test")
    assert tunnel.named_config({}) == {"token": "t2", "hostname": "https://h2.test"}
    assert tunnel.named_config({"VANI_TUNNEL_TOKEN": "envtok", "VANI_TUNNEL_HOSTNAME": "env.host"}) == {
        "token": "envtok", "hostname": "https://env.host"}
    tunnel.clear_named()


# ---------------- MCP server proxy tools ----------------
def test_mcp_server_proxy_tools(env_sandbox, monkeypatch):
    for k in ("SLACK_BOT_TOKEN", "NOTION_TOKEN", "GITHUB_TOKEN", "VANI_GITHUB_TOKEN", "VANI_TELEGRAM_TOKEN", "VANI_CONNECTORS", "VANI_MCP_CLIENT"):
        monkeypatch.delenv(k, raising=False)
    tools = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"deep_status", "deep_memory_search", "deep_memory_add", "deep_computer_history", "deep_mcp_servers",
            "deep_mcp_call", "deep_connector_list", "deep_connector_call"} <= names

    def call(name, args=None):
        r = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": name, "arguments": args or {}}}, base="http://127.0.0.1:1")
        assert r["result"]["isError"] is False, r
        return json.loads(r["result"]["content"][0]["text"])

    out = call("deep_connector_list")
    assert out["ok"] and out["feature"] is True and len(out["connectors"]) == 4 and not any(c["configured"] for c in out["connectors"])
    monkeypatch.setenv("SLACK_BOT_TOKEN", "xoxb-x")
    assert {c["id"]: c["configured"] for c in call("deep_connector_list")["connectors"]}["slack"] is True
    bad = call("deep_connector_call", {"connector": "slack", "action": "post_message", "arguments": {}})
    assert bad["ok"] is False and "channel" in bad["error"]
    monkeypatch.setenv("VANI_CONNECTORS", "false")
    assert call("deep_connector_call", {"connector": "slack", "action": "list_channels"})["ok"] is False
    monkeypatch.delenv("VANI_CONNECTORS", raising=False)
    srv = call("deep_mcp_servers")
    assert srv["ok"] and srv["servers"] == []  # CONFIG points at a tmp file with no servers
    monkeypatch.setenv("VANI_MCP_CLIENT", "false")
    assert call("deep_mcp_servers")["ok"] is False
    assert call("deep_mcp_call", {"server": "x", "tool": "y"})["ok"] is False
    monkeypatch.delenv("VANI_MCP_CLIENT", raising=False)


# ---------------- vision_click verify wiring ----------------
def test_vision_click_verify_wired_in_agent_and_schema():
    src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ('if bool(args.get("verify")):', "vision_control.click_verified(target", "screen update verified.",
                   "par screen change verify nahi hua"):
        assert marker in src, marker
    conv = Path("vani/conversation.py").read_text(encoding="utf-8")
    assert "verify=true: verify the screen changed after" in conv and "retry with fresh OCR targets once." in conv
    assert callable(vision_control.click_verified)


# ---------------- portal v18 + endpoint + UI ----------------
def test_portal_v18_connectors_named_tunnel_endpoint_and_version(iso, env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    for k in ("SLACK_BOT_TOKEN", "NOTION_TOKEN", "GITHUB_TOKEN", "VANI_GITHUB_TOKEN", "VANI_TELEGRAM_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    phone.TOKEN_FILE.write_text("portal-031-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.49.0" and data["portal"] == "portal-v30"
        assert len(data["features_detail"]) == 54 and len(features.FEATURES) == 54
        assert "connectors" in {f["id"] for f in data["features_detail"]}
        assert [c["id"] for c in data["connectors"]] == ["slack", "notion", "github", "telegram"]
        assert all(c["configured"] is False and "token" not in json.dumps(c).lower() for c in data["connectors"])
        t = data["remote"]["tunnel"]
        assert "named_configured" in t and "hostname" in t and t["named_configured"] is False
        assert data["mcp_client"]["enabled"] is True and isinstance(data["mcp_client"]["servers"], list)
        assert isinstance(data["displays"], list) and data["displays"]

        # named tunnel save via API (write-only token; never echoed) → snapshot reflects it → clear
        st, raw, _ = _http(base, "/api/portal/tunnel-named", "POST", {"action": "save", "token": "tok-secret-xyz", "hostname": "deep.example.com"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["named_configured"] is True and j["hostname"] == "https://deep.example.com" and j["token_set"] is True
        assert "tok-secret-xyz" not in raw.decode()
        snap = json.loads(_http(base, "/api/portal")[1])
        assert snap["remote"]["tunnel"]["named_configured"] is True and snap["remote"]["tunnel"]["hostname"] == "https://deep.example.com"
        assert "tok-secret-xyz" not in json.dumps(snap)
        st, raw, _ = _http(base, "/api/portal/tunnel-named", "POST", {"action": "clear"})
        j = json.loads(raw)
        assert st == 200 and j["named_configured"] is False and j["hostname"] == ""
        assert not tunnel.TOKEN_FILE.exists() and not tunnel.HOSTNAME_FILE.exists()
        assert _http(base, "/api/portal/tunnel-named", "POST", {"action": "bogus"})[0] == 400
        assert "tunnel_named" in json.dumps(json.loads(_http(base, "/api/portal")[1])["audit"])

        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-portal-v30" in raw.decode() and "deep-portal-v17" not in raw.decode()
        html = _http(base, "/")[1].decode("utf-8")
        for marker in ('id="connBox"', "MCP client &amp; Connectors", "renderConnectors", "renderConnectors();",
                       'id="tnToken"', 'id="tnHost"', 'id="tnSave"', 'id="tnClear"', "tunnelNamedAction",
                       "/api/portal/tunnel-named", "deep_connector_list", "deep_mcp_servers", "type=\"password\""):
            assert marker in html, marker
    finally:
        phone.stop()
        live.stop()
    call = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "deep_status", "arguments": {}}},
                             base="http://127.0.0.1:1")
    payload = json.loads(call["result"]["content"][0]["text"])
    assert payload["features_total"] == 54 and payload["version"] == "0.49.0"
    assert vani.__version__ == "0.49.0"
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.38.0" and meta["versionCode"] == "25"
