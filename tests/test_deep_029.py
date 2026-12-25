"""0.37.0 — Reliability + Integrations: tunnel named-token mode + public URL health probe/auto-retry, Computer
History local timeline (collector, private-window skip, search, summary, dashboard card), Deep MCP server (stdio
JSON-RPC tools), 50 features, portal-v29."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vani import always_on, computer_history as ch, dashboard, features, live, mcp_server, phone, providers, tunnel, vault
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
    tunnel.reset_for_tests()


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


class _Proc:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return None

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


# ---------------- tunnel: named token mode + health ----------------
def test_tunnel_named_command_and_secret_not_exposed():
    env = {"VANI_TUNNEL_TOKEN": "tok-secret-123", "VANI_TUNNEL_HOSTNAME": "deep.example.com"}
    cfg = tunnel.named_config(env)
    assert cfg == {"token": "tok-secret-123", "hostname": "https://deep.example.com"}
    cmd, meta = tunnel.command_for("cf.exe", 47830, env)
    assert cmd == ["cf.exe", "tunnel", "--no-autoupdate", "run", "--token", "tok-secret-123"] and "--url" not in cmd
    assert meta == {"provider": "cloudflare-named", "named": True, "url": "https://deep.example.com"}
    qcmd, qmeta = tunnel.command_for("cf.exe", 47830, {})
    assert qcmd[:2] == ["cf.exe", "tunnel"] and "--url" in qcmd and "http://127.0.0.1:47830" in qcmd
    assert qmeta["provider"] == "cloudflare-quick" and qmeta["named"] is False and qmeta["url"] == ""

    # token file fallback (conftest points TOKEN_FILE into tmp_path)
    tunnel.TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tunnel.TOKEN_FILE.write_text("file-token-xyz\n", encoding="utf-8")
    assert tunnel.named_config({})["token"] == "file-token-xyz"
    assert tunnel.named_config({"VANI_TUNNEL_HOSTNAME": "x.test"})["hostname"] == "https://x.test"
    assert tunnel.named_config({"VANI_TUNNEL_TOKEN": "env-wins"})["token"] == "env-wins"

    st = tunnel.status()
    blob = json.dumps(st)
    assert "file-token-xyz" not in blob and "tok-secret" not in blob and "token" not in blob.lower()
    for k in ("health", "dns_ok", "public_ok", "checked_at", "retries", "provider"):
        assert k in st, k


def test_tunnel_health_ok_and_unreachable(monkeypatch):
    monkeypatch.setattr(tunnel, "HEALTH_INTERVAL", 0.01)
    monkeypatch.setattr(tunnel, "HEALTH_ATTEMPTS", 2)
    proc = _Proc()
    tunnel._STATE.update(proc=proc, state="running", url="https://ok.trycloudflare.com", provider="cloudflare-quick",
                         health="unchecked", dns_ok=False, public_ok=False, error="", retries=0, port=0)
    seen = []
    monkeypatch.setattr(tunnel, "_resolve", lambda host: "1.2.3.4")
    monkeypatch.setattr(tunnel, "_public_ping", lambda url: seen.append(url) or True)
    tunnel._health_loop(proc, "https://ok.trycloudflare.com", 0)
    assert tunnel._STATE["health"] == "ok" and tunnel._STATE["public_ok"] is True and tunnel._STATE["dns_ok"] is True
    assert seen == ["https://ok.trycloudflare.com"]
    st = tunnel.status()
    assert st["state"] == "running" and st["health"] == "ok" and st["public_ok"] is True

    # DNS failing: no HTTPS probe, health=dns_waiting during loop → unreachable after attempts; retries exhausted → no restart
    dump = {"i": 0}

    def dns_down(host):
        dump["i"] += 1
        raise OSError("NXDOMAIN")

    pings = []
    monkeypatch.setattr(tunnel, "_resolve", dns_down)
    monkeypatch.setattr(tunnel, "_public_ping", lambda url: pings.append(url) or True)
    tunnel._STATE.update(proc=proc, state="running", url="https://bad.trycloudflare.com", health="unchecked",
                         dns_ok=False, public_ok=False, error="", retries=tunnel.MAX_AUTO_RETRIES)
    tunnel._health_loop(proc, "https://bad.trycloudflare.com", 0)
    assert dump["i"] == 2 and not pings
    assert tunnel._STATE["health"] == "unreachable" and tunnel._STATE["public_ok"] is False and tunnel._STATE["dns_ok"] is False
    assert "DNS" in tunnel._STATE["error"] and "LAN" in tunnel._STATE["error"]
    assert tunnel.status()["health"] == "unreachable" and tunnel.status()["state"] == "running"
    tunnel._STATE.update(proc=None, state="off", url="", error="", retries=0, health="", dns_ok=False, public_ok=False, checked_at=0.0)


# ---------------- computer history ----------------
def test_computer_history_timeline_search_private_skip_collector(monkeypatch):
    first = ch.record("chrome", "Example Page", ts=1000.0)
    assert first and first["id"] >= 1
    mid = ch.recent(5)[0]["id"]
    merged = ch.record("chrome", "Example Page", ts=1040.0)
    assert merged["id"] == mid and len(ch.recent(5)) == 1  # within 90 s → merged, not duplicated
    ch.record("chrome", "Example Page", ts=1200.0)  # gap > 90 s → new row
    assert len(ch.recent(5)) == 2
    assert ch.record("chrome", "Secret - Incognito", ts=1300.0) is None
    assert ch.record("Paytm", "Payments", ts=1300.0) is None
    assert ch.record("", "", ts=1300.0) is None
    ch.record("Code", "vani.py — Visual Studio Code", ts=1301.0)
    res = ch.search("example")
    assert len(res) == 2 and all(r["app"] == "chrome" for r in res)
    assert ch.search("vani.py") and ch.search("%") == [] and ch.search("") == []  # LIKE escaping

    now = time.time()
    ch.record("Spotify", "Song A", ts=now)
    ch.record("Spotify", "Song B", ts=now - 5)
    s = ch.summary(hours=24, limit=10)
    assert s["total"] >= 2 and any(a["app"] == "Spotify" for a in s["apps"]) and "Song A" in s["text"]
    assert s["hours"] == 24.0 and s["collector"] is False and "Spotify" in ch.timeline_text(hours=24)

    from vani import desktop
    monkeypatch.setattr(desktop, "_foreground_info", lambda: SimpleNamespace(exe=r"C:\Apps\Code.exe", title="deep.py — Editor"))
    it = ch.sample_once()
    assert it and it["app"] == "Code" and "deep.py" in it["title"]

    calls = {"n": 0}
    monkeypatch.setattr(ch, "sample_once", lambda: calls.__setitem__("n", calls["n"] + 1) or None)
    assert ch.start_collector(interval=0.02) is True and ch.running()
    time.sleep(0.14)
    ch.stop_collector()
    assert calls["n"] >= 1 and not ch.running()

    monkeypatch.setenv("VANI_COMPUTER_HISTORY", "false")
    assert ch.record("Chrome", "Feature off test") is None and ch.start_collector(0.05) is False
    monkeypatch.delenv("VANI_COMPUTER_HISTORY", raising=False)
    assert features.on("computer_history", env={"VANI_COMPUTER_HISTORY": "off"}) is False
    assert features.on("mcp_server", env={"VANI_MCP_SERVER": "off"}) is False


# ---------------- MCP server ----------------
def test_mcp_server_handlers_and_stdio_roundtrip(tmp_path):
    init = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"] == {"name": "deep-assistant", "version": "0.48.0"}
    assert init["result"]["protocolVersion"] == mcp_server.PROTOCOL and "tools" in init["result"]["capabilities"]
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    tools = mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"deep_status", "deep_memory_search", "deep_memory_add", "deep_computer_history", "deep_mcp_servers", "deep_mcp_call", "deep_connector_list", "deep_connector_call"} <= names
    assert all(t["inputSchema"]["type"] == "object" and t["description"] for t in tools)
    assert mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "ping"})["result"] == {}
    err = mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "nope"})
    assert err["error"]["code"] == -32601
    bad = mcp_server.handle({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "unknown_tool"}})
    assert bad["result"]["isError"] is True and "unknown_tool" in bad["result"]["content"][0]["text"]

    # deep_status falls back to local info when no dashboard is reachable
    call = mcp_server.handle({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "deep_status", "arguments": {}}},
                             base="http://127.0.0.1:1")
    payload = json.loads(call["result"]["content"][0]["text"])
    assert call["result"]["isError"] is False and payload["ok"] and payload["source"] == "local"
    assert payload["version"] == "0.48.0" and payload["features_on"] >= 1 and payload["features_total"] == 54

    # stdio JSON-RPC round-trip in a subprocess (same protocol an MCP client speaks)
    env = {k: v for k, v in os.environ.items() if not k.startswith("VANI_") and k not in ("PYTHONPATH",)}
    env.update({"VANI_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": str(Path.cwd()), "PYTHONUTF8": "1",
                "PYTHON_DOTENV_DISABLED": "1"})
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "deep_computer_history", "arguments": {"hours": 24}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "deep_status", "arguments": {}}},
    ]
    r = subprocess.run([sys.executable, "-m", "vani.mcp_server", "--portal", "http://127.0.0.1:1"],
                       input="\n".join(json.dumps(m) for m in msgs) + "\n", capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=60, env=env)
    assert r.returncode == 0, r.stderr[-300:]
    out = [json.loads(l) for l in r.stdout.splitlines() if l.strip()]
    assert [o.get("id") for o in out] == [1, 2, 3, 4] and all(o.get("jsonrpc") == "2.0" for o in out)
    assert out[0]["result"]["serverInfo"]["name"] == "deep-assistant"
    assert {t["name"] for t in out[1]["result"]["tools"]} >= {"deep_status", "deep_computer_history"}
    hist = json.loads(out[2]["result"]["content"][0]["text"])
    assert out[2]["result"]["isError"] is False and hist["ok"] and "items" in hist and "total" in hist
    status = json.loads(out[3]["result"]["content"][0]["text"])
    assert status["ok"] and status["source"] == "local" and status["version"] == "0.48.0"


# ---------------- live portal: 50 features, portal-v29, history card, tunnel health ----------------
def test_portal_v16_computer_history_card_50_features_and_version(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(tunnel, "HEALTH_INTERVAL", 0.01)
    phone.TOKEN_FILE.write_text("portal-029-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    ch.record("chrome", "Portal history test page", ts=time.time())
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.48.0" and data["portal"] == "portal-v29"
        assert len(data["features_detail"]) == 54 and len(features.FEATURES) == 54
        ids = {f["id"] for f in data["features_detail"]}
        assert {"computer_history", "mcp_server"} <= ids
        h = data["computer_history"]
        assert h["total"] >= 1 and any(a["app"] == "chrome" for a in h["apps"]) and "Portal history test page" in h["text"]
        t = data["remote"]["tunnel"]
        for k in ("health", "dns_ok", "public_ok", "checked_at", "retries", "provider"):
            assert k in t, k
        assert data["always_on"]["expected_args"] == "-m vani --supervise"
        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-portal-v29" in raw.decode() and "deep-portal-v15" not in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="histBox"', "Computer History", "renderHistory()", "deep_computer_history",
                       "Local SQLite only", "renderHistory();"):
            assert marker in html, marker
        # MCP deep_computer_history tool reads the same live timeline
        out = mcp_server.call_tool("deep_computer_history", {"query": "Portal history"}, base=base)
        assert out["ok"] and out["items"] and out["items"][0]["app"] == "chrome"
        st2 = mcp_server.call_tool("deep_status", {}, base=base)
        assert st2["ok"] and st2["source"] == "live portal" and st2["version"] == "0.48.0" and st2["features_total"] == 54
    finally:
        phone.stop()
        live.stop()


def test_version_bumped_029():
    assert vani.__version__ == "0.48.0" and providers.VERSION == "0.48.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.48.0"
    assert '#define AppVersion "0.48.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    # APK unchanged from 0.37.0 (code 8) — phone app not modified in 0.37.0
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.37.0" and meta["versionCode"] == "24"
    assert always_on.ARGS == "-m vani --supervise"
