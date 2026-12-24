"""0.23.0 Remote Everywhere: remote desktop frames/input, Cloudflare Quick Tunnel remote access,
phone remote endpoints + voice UI markers, portal remote-access endpoint/snapshot/QR, feature flags."""
from __future__ import annotations

import io
import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

from vani import dashboard, features, live, phone, remote_desktop, tunnel, vault


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None)
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    tunnel.reset_for_tests()
    remote_desktop.reset_for_tests()
    yield env_sandbox
    phone.stop()
    live.stop()
    tunnel.reset_for_tests()
    remote_desktop.reset_for_tests()
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, token=None, timeout=10):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _json(raw):
    return json.loads(raw.decode("utf-8"))


def _hdr(headers, name):
    for k, v in (headers or {}).items():
        if str(k).lower() == name.lower():
            return v
    return ""


# ---------------- features ----------------
def test_remote_features_flags(iso, monkeypatch):
    monkeypatch.delenv("VANI_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    assert len(features.FEATURES) == 53
    by_id = {f.id: f for f in features.FEATURES}
    assert by_id["remote_access"].env == "VANI_REMOTE_ACCESS" and by_id["remote_access"].default is True
    assert by_id["remote_desktop"].env == "VANI_REMOTE_DESKTOP" and by_id["remote_desktop"].default is True
    assert by_id["remote_access"].group == "Phone Companion & Sync" == by_id["remote_desktop"].group
    assert "Cloudflare" in by_id["remote_access"].help and "touch/mouse/keyboard" in by_id["remote_desktop"].help
    assert features.on("remote_access") is True and features.on("remote_desktop") is True
    monkeypatch.setenv("VANI_REMOTE_DESKTOP", "false")
    assert features.on("remote_desktop") is False and features.on("remote_access") is True
    monkeypatch.setenv("VANI_REMOTE_ACCESS", "false")
    assert features.on("remote_access") is False
    assert any(f.id == "remote_access" for f in features.FEATURES) and any(f.id == "remote_desktop" for f in features.FEATURES)


# ---------------- remote desktop ----------------
def test_remote_desktop_frames_privacy_and_input(iso, monkeypatch):
    from PIL import Image
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    monkeypatch.setenv("VANI_REMOTE_DESKTOP", "false")
    assert remote_desktop.enabled() is False
    with pytest.raises(PermissionError):
        remote_desktop.frame_jpeg()
    res = remote_desktop.input_event("move", {"nx": 0.5, "ny": 0.5})
    assert res["ok"] is False and "off" in res["error"].lower()
    monkeypatch.delenv("VANI_REMOTE_DESKTOP")
    assert remote_desktop.enabled() is True

    monkeypatch.setattr(remote_desktop, "screen_size", lambda: (1920, 1080))
    img = Image.new("RGB", (1920, 1080), (20, 40, 60))
    data, meta = remote_desktop.frame_jpeg(max_width=640, quality=50, grab_fn=lambda: img, private_fn=lambda: False)
    assert data[:3] == b"\xff\xd8\xff" and Image.open(io.BytesIO(data)).size == (640, 360)
    assert meta["ok"] and meta["private"] is False and meta["width"] == 640 and meta["height"] == 360
    assert meta["full_width"] == 1920 and meta["full_height"] == 1080 and meta["ts"] > 0
    assert remote_desktop.status()["frames"] == 1 and remote_desktop.status()["last_error"] == ""
    small = Image.new("RGB", (300, 200), (1, 2, 3))
    d2, m2 = remote_desktop.frame_jpeg(max_width=1999, quality=999, grab_fn=lambda: small, private_fn=lambda: False)
    assert Image.open(io.BytesIO(d2)).size == (300, 200) and m2["full_width"] == 300

    def boom_grab():
        raise AssertionError("grab must not be called for private windows")

    pdata, pmeta = remote_desktop.frame_jpeg(max_width=640, grab_fn=boom_grab, private_fn=lambda: True)
    assert pdata[:3] == b"\xff\xd8\xff" and pmeta["private"] is True and pmeta["full_width"] == 1920
    assert Image.open(io.BytesIO(pdata)).size == (640, 360)
    assert remote_desktop.status()["private_frames"] == 1 and remote_desktop.status()["frames"] == 2

    def bad_grab():
        raise OSError("no display")

    with pytest.raises(OSError):
        remote_desktop.frame_jpeg(grab_fn=bad_grab, private_fn=lambda: False)
    assert "no display" in remote_desktop.status()["last_error"]

    calls = []
    monkeypatch.setattr(remote_desktop, "_set_cursor", lambda x, y: calls.append(("cursor", x, y)))
    monkeypatch.setattr(remote_desktop, "_mouse_event", lambda flags, dx=0, dy=0, data=0: calls.append(("mouse", flags, data)))
    monkeypatch.setattr(remote_desktop, "_key_event", lambda vk, flags: calls.append(("key", vk, flags)))
    monkeypatch.setattr(remote_desktop, "_cursor_pos", lambda: (777, 333))
    monkeypatch.setattr(remote_desktop, "_paste", lambda text: calls.append(("paste", text)))

    r = remote_desktop.input_event("move", {"nx": 0.5, "ny": 0.25})
    assert r["ok"] and r["x"] == 960 and r["y"] == 270 and calls[-1] == ("cursor", 960, 270)
    r = remote_desktop.input_event("move", {"nx": -3, "ny": 9})
    assert r["x"] == 0 and r["y"] == 1079
    r = remote_desktop.input_event("click", {"nx": 0.1, "ny": 0.2, "button": "right"})
    assert r["ok"] and r["button"] == "right" and calls[-3:] == [("cursor", 192, 216), ("mouse", 0x0008, 0), ("mouse", 0x0010, 0)]
    n = len(calls)
    r = remote_desktop.input_event("click", {"nx": 0.1, "ny": 0.2, "double": True})
    assert r["double"] is True and calls[n + 1:] == [("mouse", 2, 0), ("mouse", 4, 0), ("mouse", 2, 0), ("mouse", 4, 0)]
    r = remote_desktop.input_event("down", {"nx": 0.2, "ny": 0.2, "button": "left"})
    assert r["ok"] and r["x"] == 384 and calls[-2:] == [("cursor", 384, 216), ("mouse", 2, 0)]
    r = remote_desktop.input_event("up", {"button": "left"})
    assert r["ok"] and r["x"] == 777 and calls[-1] == ("mouse", 4, 0)
    r = remote_desktop.input_event("scroll", {"delta": 3, "nx": 0.5, "ny": 0.5})
    assert r["ok"] and r["delta"] == 3 and calls[-1] == ("mouse", 0x0800, 360)
    r = remote_desktop.input_event("scroll", {"delta": 99})
    assert r["delta"] == 10 and calls[-1] == ("mouse", 0x0800, 1200)
    r = remote_desktop.input_event("key", {"key": "ctrl+c"})
    assert r["ok"] and r["vk"] == ord("C") and calls[-4:] == [("key", 0x11, 0), ("key", 67, 0), ("key", 67, 2), ("key", 0x11, 2)]
    r = remote_desktop.input_event("key", {"key": "enter"})
    assert r["ok"] and ("key", 0x0D, 0) in calls and ("key", 0x0D, 2) in calls
    r = remote_desktop.input_event("key", {"key": "nope+x"})
    assert r["ok"] is False and "Unknown" in r["error"]
    r = remote_desktop.input_event("text", {"text": "hello"})
    assert r["ok"] and r["chars"] == 5 and ("paste", "hello") in calls
    r = remote_desktop.input_event("text", {"text": "", "press_enter": True})
    assert r["ok"] and r["press_enter"] is True and ("key", 0x0D, 2) in calls
    r = remote_desktop.input_event("text", {"text": "  "})
    assert r["ok"] is False and "empty" in r["error"]
    assert remote_desktop.input_event("click", {"nx": 0.5, "ny": 0.5, "button": "weird"})["ok"] is False
    assert remote_desktop.input_event("bogus", {})["ok"] is False

    st = remote_desktop.status()
    assert st["enabled"] is True and st["screen"] == [1920, 1080]
    assert st["events"] == 12 and st["clicks"] >= 3 and st["keys"] == 2 and st["texts"] == 2 and st["last_event"] == "text"
    assert "hello" not in json.dumps(st)  # typed text is never stored in status
    remote_desktop.reset_for_tests()
    assert remote_desktop.status()["events"] == 0 and remote_desktop.status()["frames"] == 0


# ---------------- phone remote endpoints + page ----------------
def test_phone_remote_endpoints_frames_input_state_and_page(iso, monkeypatch):
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "Queued")
    base, tok = f"http://127.0.0.1:{info['port']}", info["token"]
    jpeg = b"\xff\xd8\xff\xe0fakejpeg"
    meta = {"ok": True, "private": True, "width": 640, "height": 360, "full_width": 1920, "full_height": 1080, "ts": 1.0}
    seen = {}

    def fake_frame(max_width=1024, quality=55):
        seen.update(w=max_width, q=quality)
        return jpeg, meta

    monkeypatch.setattr(remote_desktop, "frame_jpeg", fake_frame)
    inputs = []

    def fake_input(kind, data, env=None):
        inputs.append((kind, data))
        if kind == "bad":
            return {"ok": False, "error": "Unknown remote input kind"}
        if kind == "off":
            return {"ok": False, "error": "Remote desktop is off (Settings → Features → Remote desktop)."}
        return {"ok": True, "action": kind, "echo": data}

    monkeypatch.setattr(remote_desktop, "input_event", fake_input)
    monkeypatch.setattr(remote_desktop, "status", lambda env=None: {
        "enabled": True, "screen": [1920, 1080], "frames": 2, "events": 1, "private_frames": 1})
    monkeypatch.setattr(tunnel, "status", lambda: {"state": "running", "url": "https://abc.trycloudflare.com", "running": True})
    try:
        assert _http(base, "/api/screen/frame.jpg")[0] == 401
        assert _http(base, "/api/screen/frame.jpg", token="wrong")[0] == 401
        st, raw, hdr = _http(base, "/api/screen/frame.jpg?w=900&q=40", token=tok)
        assert st == 200 and raw == jpeg and _hdr(hdr, "Content-Type") == "image/jpeg"
        assert json.loads(_hdr(hdr, "X-Deep-Screen")) == meta and _hdr(hdr, "X-Deep-Screen-Private") == "1"
        assert _hdr(hdr, "Cache-Control") == "no-store" and seen == {"w": "900", "q": "40"}

        st, raw, _ = _http(base, "/api/remote/input", "POST", {"kind": "click", "nx": 0.5, "ny": 0.5}, token=tok)
        assert st == 200 and _json(raw)["ok"] and inputs[-1] == ("click", {"nx": 0.5, "ny": 0.5})
        assert _http(base, "/api/remote/input", "POST", {"kind": "bad"}, token=tok)[0] == 400
        assert _http(base, "/api/remote/input", "POST", {"kind": "off"}, token=tok)[0] == 403
        assert _http(base, "/api/remote/input", "POST", {"kind": "click"})[0] == 401

        def no_frame(**kw):
            raise PermissionError("Remote desktop is off (Settings → Features → Remote desktop).")

        monkeypatch.setattr(remote_desktop, "frame_jpeg", no_frame)
        st, raw, _ = _http(base, "/api/screen/frame.jpg?w=500&q=30", token=tok)
        assert st == 403 and _json(raw)["ok"] is False and "off" in _json(raw)["error"].lower()

        st, raw, _ = _http(base, "/api/state", token=tok)
        js = _json(raw)
        assert js["remote"]["enabled"] is True and js["remote"]["screen"] == [1920, 1080]
        assert js["tunnel"] == {"state": "running", "url": "https://abc.trycloudflare.com"}

        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="remoteSec"', 'id="screenToggle"', 'id="remoteScreen"', 'id="rRight"', 'id="remoteText"',
                       'id="remoteType"', 'id="remoteTypeEnter"', 'id="remoteInfo"', 'id="remoteOff"', 'id="voiceBtn"',
                       "window.DeepApp.startVoice", "webkitSpeechRecognition", "SpeechRecognition",
                       "/api/screen/frame.jpg", "/api/remote/input", "Remote desktop — laptop screen",
                       "Bol kar command", "loadFrame", "startView", "setVoiceUi"):
            assert marker in html, marker
    finally:
        phone.stop()


# ---------------- tunnel core ----------------
def test_tunnel_quick_tunnel_start_url_stop_download_and_errors(iso, monkeypatch, tmp_path):
    monkeypatch.delenv("VANI_TUNNEL", raising=False)
    monkeypatch.delenv("VANI_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("VANI_CLOUDFLARED_BIN", raising=False)
    assert tunnel.auto_enabled() is True
    assert tunnel.auto_enabled({"VANI_TUNNEL": "off"}) is False
    assert tunnel.auto_enabled({"VANI_TUNNEL": "manual"}) is False
    assert tunnel.auto_enabled({"VANI_TUNNEL": "auto"}) is True
    assert tunnel.auto_enabled({"VANI_REMOTE_ACCESS": "false"}) is False

    binf = tmp_path / "cloudflared.exe"
    binf.write_bytes(b"MZ" + b"0" * 200_000)
    monkeypatch.setattr(tunnel, "BIN", binf)
    assert tunnel.binary_ready() is True and tunnel.binary_path() == binf

    class FakeProc:
        def __init__(self, lines=None, rc=None, hang=False, block=False):
            self.lines = lines or []
            self._rc = rc
            self.hang = hang
            self.block = block
            self.terminated = False
            self.killed = False
            self.pid = 4242
            self.stdout = self._iter()

        def _iter(self):
            if self.block:
                time.sleep(4)
            for line in self.lines:
                yield line

        def poll(self):
            if self.hang and not self.terminated and not self.killed:
                return None
            return self._rc if self._rc is not None else (0 if (self.terminated or self.killed) else self._rc)

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True

    procs = []

    def spawn(cmd):
        p = FakeProc(lines=["INF Thank you for trying Cloudflare Tunnel.",
                            "INF |  https://deep-test-abc.trycloudflare.com  |",
                            "INF Registered tunnel connection"], hang=True)
        procs.append((cmd, p))
        return p

    monkeypatch.setattr(tunnel, "_spawn", spawn)
    first = tunnel.start_async(47830, wait_s=3.0)
    assert first["state"] == "starting"
    tunnel._STATE["thread"].join(timeout=5)
    st = tunnel.status()
    assert st["state"] == "running" and st["running"] is True and st["url"] == "https://deep-test-abc.trycloudflare.com"
    assert st["port"] == 47830 and st["provider"] == "cloudflare-quick" and st["binary_ready"] is True
    assert procs and procs[0][0][1:5] == ["tunnel", "--url", "http://127.0.0.1:47830", "--no-autoupdate"]
    assert tunnel.start_async(47830)["state"] == "running" and len(procs) == 1
    st2 = tunnel.stop()
    assert st2["state"] == "off" and st2["url"] == "" and procs[0][1].terminated is True
    assert tunnel.status()["running"] is False

    monkeypatch.setattr(tunnel, "_spawn", lambda cmd: FakeProc(lines=["ERR failed to request quick Tunnel"], rc=1))
    tunnel.start_async(47830, wait_s=0.4)
    tunnel._STATE["thread"].join(timeout=5)
    st = tunnel.status()
    assert st["state"] == "error" and "exited before a URL" in st["error"] and "ERR" in st["tail"]
    tunnel.reset_for_tests()

    hangp = FakeProc(block=True, hang=True)
    monkeypatch.setattr(tunnel, "_spawn", lambda cmd: hangp)
    res = tunnel._start_sync(47831, wait_s=0.2)
    assert res["state"] == "error" and "timed out" in res["error"] and hangp.terminated is True
    tunnel.reset_for_tests()

    monkeypatch.setattr(tunnel, "BIN", tmp_path / "bin" / "cloudflared.exe")

    def fake_dl(url, dest):
        assert url == tunnel.DOWNLOAD_URL
        Path(dest).write_bytes(b"MZ" + b"1" * 150_000)

    p = tunnel.ensure_binary(download_fn=fake_dl)
    assert p.is_file() and p.stat().st_size > 100_000 and tunnel.binary_ready() is True
    monkeypatch.setattr(tunnel, "BIN", tmp_path / "bin2" / "cloudflared.exe")
    with pytest.raises(RuntimeError, match="download failed"):
        tunnel.ensure_binary(download_fn=lambda u, d: (_ for _ in ()).throw(OSError("offline")))
    assert tunnel.status()["binary_ready"] is False
    monkeypatch.setattr(tunnel, "_spawn", lambda cmd: (_ for _ in ()).throw(OSError("no exec")))
    res = tunnel._start_sync(47832, wait_s=0.2, download_fn=fake_dl)
    assert res["state"] == "error" and "could not start cloudflared" in res["error"]
    tunnel.reset_for_tests()


# ---------------- portal remote access ----------------
def test_portal_remote_access_tunnel_snapshot_qr_and_endpoint(iso, monkeypatch):
    monkeypatch.delenv("VANI_TUNNEL", raising=False)
    monkeypatch.delenv("VANI_REMOTE_ACCESS", raising=False)
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    tok0 = "remote-token-1234567890abcdef"
    phone.TOKEN_FILE.write_text(tok0, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    port = live._STATE["port"]
    base = f"http://127.0.0.1:{port}"
    tstate = {"state": "off", "running": False, "url": "", "error": "", "port": info["port"]}
    started, stopped = [], []

    def fake_start(port=47830, **kw):
        started.append(port)
        tstate.update(state="running", running=True, url="https://deep-remote-xyz.trycloudflare.com", error="", health="ok")
        return dict(tstate)

    def fake_stop():
        stopped.append(1)
        tstate.update(state="off", running=False, url="", error="")
        return dict(tstate)

    monkeypatch.setattr(tunnel, "start_async", fake_start)
    monkeypatch.setattr(tunnel, "stop", fake_stop)
    monkeypatch.setattr(tunnel, "status", lambda: dict(tstate))
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = _json(raw)
        assert st == 200 and data["portal"] == "portal-v21"
        rem = data["remote"]
        assert rem["phone_url"].endswith("?token=" + tok0) and rem["public_url"] == ""
        assert rem["tunnel"]["state"] == "off" and rem["remote_desktop"]["enabled"] is True
        assert "screen" in rem["remote_desktop"] and "frames" in rem["remote_desktop"]

        import vani.remote as remote_mod
        qrs = []
        monkeypatch.setattr(remote_mod, "qr_png", lambda d: (qrs.append(d), b"\x89PNG\r\n\x1a\nX")[1])
        assert _http(base, "/api/portal/qr.png?target=phone")[0] == 200 and qrs[-1] == rem["phone_url"]
        assert _http(base, "/api/portal/qr.png?target=phone_lan")[0] == 200 and qrs[-1] == rem["phone_url"]
        assert _http(base, "/api/portal/qr.png?target=phone_public")[0] == 404

        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        j = _json(raw)
        pub = "https://deep-remote-xyz.trycloudflare.com/?token=" + tok0
        assert st == 200 and j["ok"] and started == [info["port"]] and j["tunnel"]["state"] == "running"
        assert j["public_url"] == pub and j["tunnel"]["public_pair_url"] == pub
        assert "VANI_TUNNEL=auto" in (iso / ".env").read_text(encoding="utf-8")

        st, raw, _ = _http(base, "/api/portal")
        rem = _json(raw)["remote"]
        assert rem["public_url"] == pub and rem["tunnel"]["state"] == "running"
        assert rem["phone_url"] == f"http://{phone._lan_ip()}:{info['port']}/?token={tok0}" or f":{info['port']}/?token={tok0}" in rem["phone_url"]
        assert _http(base, "/api/portal/qr.png?target=phone")[0] == 200 and qrs[-1] == rem["phone_url"]  # 0.39.0: default QR = LAN
        assert _http(base, "/api/portal/qr.png?target=phone_lan")[0] == 200 and qrs[-1] == rem["phone_url"]
        assert _http(base, "/api/portal/qr.png?target=phone_public")[0] == 200 and qrs[-1] == pub

        st, raw, _ = _http(f"http://127.0.0.1:{info['port']}", "/api/state", token=info["token"])
        js = _json(raw)
        assert js["tunnel"] == {"state": "running", "url": "https://deep-remote-xyz.trycloudflare.com"}
        assert js["remote"]["enabled"] is True

        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="raBox"', 'id="raPill"', 'id="raInfo"', 'id="raStart"', 'id="raStop"', 'id="raCheck"',
                       'id="raMsg"', 'id="remoteDeskInfo"', "remoteAccessAction", "/api/portal/remote-access",
                       "From anywhere — Remote access", "Start remote access (HTTPS)", "Remote desktop (phone)",
                       "Public HTTPS (anywhere)"):
            assert marker in html, marker

        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "stop"})
        j = _json(raw)
        assert st == 200 and stopped == [1] and j["tunnel"]["state"] == "off" and j["public_url"] == ""
        assert "VANI_TUNNEL=off" in (iso / ".env").read_text(encoding="utf-8")
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "status"})
        assert st == 200 and _json(raw)["tunnel"]["state"] == "off" and _json(raw)["action"] == "status"
        assert _http(base, "/api/portal/remote-access", "POST", {"action": "bogus"})[0] == 400

        monkeypatch.setenv("VANI_REMOTE_ACCESS", "false")
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        assert st == 400 and "Remote access off" in _json(raw)["error"]
        monkeypatch.delenv("VANI_REMOTE_ACCESS")

        phone.stop()
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        assert st == 400 and "Phone app server band" in _json(raw)["error"]
    finally:
        phone.stop()
        live.stop()
