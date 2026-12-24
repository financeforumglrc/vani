"""0.34.0 — Vision reliability + MCP client: multi-monitor capture helpers + live vision uses all monitors,
click_verified (verify screen change + retry with fresh OCR), MCP client (stdio, external servers from
mcp_servers.json), snapshot displays + mcp_client, 51 features, portal-v26."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from vani import dashboard, features, live, mcp_client, mcp_server, phone, providers, vault, vision, vision_control, screen_stream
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


def test_vision_monitors_and_grab_live(monkeypatch):
    import PIL.ImageGrab as IG
    fake = [{"index": 0, "left": 0, "top": 0, "width": 1920, "height": 1080, "primary": True},
            {"index": 1, "left": -1280, "top": -200, "width": 1280, "height": 1024, "primary": False}]
    monkeypatch.setattr(vision, "_enum_monitors", lambda: [dict(x) for x in fake])
    assert vision.monitor_count() == 2 and vision.monitors()[1]["left"] == -1280
    assert vision.virtual_bounds() == (-1280, -200, 1920, 1080)
    calls = []
    monkeypatch.setattr(IG, "grab", lambda **kw: calls.append(kw) or {"kw": kw})
    assert vision.grab_live() == {"kw": {"all_screens": True}}
    assert vision.grab_monitor(0) == {"kw": {"bbox": (0, 0, 1920, 1080), "all_screens": True}}
    assert vision.grab_monitor(1) == {"kw": {"bbox": (-1280, -200, 0, 824), "all_screens": True}}
    with pytest.raises(RuntimeError):
        vision.grab_monitor(9)
    # single monitor → plain primary capture (no all_screens kw)
    monkeypatch.setattr(vision, "_enum_monitors", lambda: [fake[0]])
    calls.clear()
    assert vision.grab_live() == {"kw": {}} and calls == [{}]
    assert vision.virtual_bounds() == (0, 0, 1920, 1080)
    # real monitor enumeration returns well-formed entries on this PC
    real = vision._enum_monitors()
    assert real and all({"index", "left", "top", "width", "height", "primary"} <= set(m) for m in real)
    assert isinstance(vision.monitor_count(), int) and vision.monitor_count() >= 1


def test_screen_stream_uses_grab_live(monkeypatch):
    from PIL import Image
    called = {"n": 0}
    monkeypatch.setattr(vision, "grab_live",
                        lambda: (called.__setitem__("n", called["n"] + 1) or Image.new("RGB", (320, 180), "black")))
    s = screen_stream.ScreenStreamer(lambda: None, interval=1.5, max_width=320, quality=50)
    jpg = s.snapshot_jpeg()
    assert called["n"] == 1 and jpg and jpg[:2] == b"\xff\xd8"


def test_vision_click_verified_retry_and_failure(monkeypatch):
    targets = [{"n": 1, "label": "Save", "text": "Save", "x": 50, "y": 60, "cx": 50, "cy": 60}]
    state = {"waits": [False, True], "clicks": [], "reads": 0, "present": True}
    monkeypatch.setattr(vision_control, "recent_targets", lambda: targets if state["present"] else [])

    def fake_read(resume=True):
        state["reads"] += 1
        return {"ok": True, "targets": targets if state["present"] else []}

    monkeypatch.setattr(vision_control, "read_targets", fake_read)
    monkeypatch.setattr(vision_control, "screen_signature", lambda image=None, region=None: b"sig")
    monkeypatch.setattr(vision_control, "wait_for_change",
                        lambda region=None, before=None, timeout=1.5, interval=0.15: state["waits"].pop(0))
    monkeypatch.setattr(vision_control, "click_point",
                        lambda x, y, **kw: (state["clicks"].append((x, y, kw.get("label"), kw.get("dry_run"))) or
                                            {"ok": True, "message": f"Clicked ({x},{y})"}))
    # first click no change → fresh OCR targets + retry → second click changed → verified
    res = vision_control.click_verified(1, retries=1, verify_timeout=0.01)
    assert res["ok"] and res["verified"] is True and len(res["attempts"]) == 2
    assert res["attempts"][0]["changed"] is False and res["attempts"][1]["changed"] is True
    assert state["clicks"] == [(50, 60, "Save", False), (50, 60, "Save", False)] and state["reads"] == 1
    # never changes → ok but verified False, attempts == 1 + retries
    state.update(waits=[False, False, False], clicks=[], reads=0)
    res2 = vision_control.click_verified(1, retries=2, verify_timeout=0.01)
    assert res2["ok"] and res2["verified"] is False and len(res2["attempts"]) == 3 and state["reads"] == 2
    # target missing → honest error
    state.update(present=False)
    res3 = vision_control.click_verified("Nope")
    assert res3["ok"] is False and "nahi mila" in res3["error"] and res3["verified"] is False
    # dry-run: no wait, no verification, click flagged dry_run
    state.update(present=True, waits=[], clicks=[])
    res4 = vision_control.click_verified(1, dry_run=True)
    assert res4["ok"] and res4["dry_run"] is True and res4["verified"] is False and state["clicks"][-1][3] is True


def test_mcp_client_connects_to_mcp_server(tmp_path, monkeypatch):
    env = {"VANI_DATA_DIR": str(tmp_path / "data"), "PYTHONPATH": str(Path.cwd()), "PYTHON_DOTENV_DISABLED": "1"}
    cfg = tmp_path / "mcp_servers.json"
    cfg.write_text(json.dumps({"servers": {"deep": {"command": sys.executable, "args": ["-m", "vani.mcp_server", "--portal", "http://127.0.0.1:1"],
                                                     "env": env, "cwd": ""}}}), encoding="utf-8")
    monkeypatch.setattr(mcp_client, "CONFIG", cfg)
    assert mcp_client.server_names() == ["deep"] and mcp_client.enabled() is True
    tools = mcp_client.list_server_tools("deep")
    assert tools["ok"] is True and tools["server"] == "deep" and tools["server_info"].get("name") == "deep-assistant"
    names = {t["name"] for t in tools["tools"]}
    assert {"deep_status", "deep_memory_search", "deep_memory_add", "deep_computer_history"} <= names
    out = mcp_client.call("deep", "deep_status", {})
    assert out["ok"] and out["isError"] is False
    payload = json.loads(out["text"])
    assert payload["ok"] and payload["source"] == "local" and payload["version"] == "0.45.0"
    out2 = mcp_client.call("deep", "deep_computer_history", {"hours": 24})
    assert out2["ok"] and "items" in json.loads(out2["text"])
    bad = mcp_client.call("nope", "x")
    assert bad["ok"] is False and "nahi mila" in bad["error"]
    with mcp_client.McpClient(sys.executable, ["-m", "vani.mcp_server", "--portal", "http://127.0.0.1:1"], env=env) as c:
        assert c.server_info.get("name") == "deep-assistant" and any(t["name"] == "deep_status" for t in c.list_tools())
        r = c.call_tool("nope_tool", {})
        assert r["isError"] is True
    cfg.write_text("{not json", encoding="utf-8")
    assert mcp_client.load_config() == {} and mcp_client.server_names() == []
    assert features.on("mcp_client", env={"VANI_MCP_CLIENT": "off"}) is False


def test_portal_v17_displays_mcp_client_and_version(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.TOKEN_FILE.write_text("portal-030-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.45.0" and data["portal"] == "portal-v26"
        assert len(data["features_detail"]) == 54 and len(features.FEATURES) == 54
        ids = {f["id"] for f in data["features_detail"]}
        assert "mcp_client" in ids
        assert isinstance(data["displays"], list) and len(data["displays"]) >= 1 and "width" in data["displays"][0]
        assert data["mcp_client"] == {"enabled": True, "servers": []}
        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-portal-v26" in raw.decode() and "deep-portal-v16" not in raw.decode()
    finally:
        phone.stop()
        live.stop()
    call = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "deep_status", "arguments": {}}},
                             base="http://127.0.0.1:1")
    payload = json.loads(call["result"]["content"][0]["text"])
    assert payload["features_total"] == 54 and payload["version"] == "0.45.0"
    assert vani.__version__ == "0.45.0" and providers.USER_AGENT == "Deep-Assistant/0.45.0"
    assert '#define AppVersion "0.45.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.34.0" and meta["versionCode"] == "21"
