"""0.24.0 Phone app 2.0: enhanced UI tabs, AnyDesk-style controls (trackpad precision mode, clipboard sync,
lock PC, more key combos, screen quality), file transfer, in-app APK update metadata/check, remote-only mode
(Deep UI hidden while phone still controls the PC) + supervisor full-quit flag."""
from __future__ import annotations

import base64
import inspect
import io
import json
import queue
import re
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import app as app_mod
from vani import dashboard, features, live, phone, remote_desktop, supervisor, vault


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
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
                         remote_only_state=None)
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    remote_desktop.reset_for_tests()
    remote_desktop.reset_for_tests()
    yield env_sandbox
    phone.stop()
    live.stop()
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


# ---------------- remote_desktop 0.24 additions ----------------
def test_remote_desktop_trackpad_relative_move_cursor_click_and_extra_keys(iso, monkeypatch):
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    monkeypatch.setattr(remote_desktop, "screen_size", lambda: (1920, 1080))
    pos = [(100, 100)]
    calls = []

    def fake_cursor():
        return pos[0]

    def fake_set(x, y):
        pos[0] = (int(x), int(y))
        calls.append(("cursor", int(x), int(y)))

    monkeypatch.setattr(remote_desktop, "_cursor_pos", fake_cursor)
    monkeypatch.setattr(remote_desktop, "_set_cursor", fake_set)
    monkeypatch.setattr(remote_desktop, "_mouse_event", lambda flags, dx=0, dy=0, data=0: calls.append(("mouse", flags, data)))
    monkeypatch.setattr(remote_desktop, "_key_event", lambda vk, flags: calls.append(("key", vk, flags)))

    r = remote_desktop.input_event("move_rel", {"dx": 0.25, "dy": -0.5})
    assert r["ok"] and r["action"] == "move_rel" and r["x"] == 580 and r["y"] == 0 and r["from"] == [100, 100]
    r = remote_desktop.input_event("move_rel", {"dx": 2.0, "dy": 2.0})
    assert r["ok"] and r["x"] == 1919 and r["y"] == 1079  # clamped to the screen
    r = remote_desktop.input_event("move_rel", {"dx": "nan", "dy": None})
    assert r["ok"] and r["x"] == 1919 and r["y"] == 1079
    assert remote_desktop.input_event("move_rel", {"dx": "bad"})["ok"] is False

    # clicking without coordinates clicks at the current cursor (trackpad mode) and does not move it first
    n = len(calls)
    r = remote_desktop.input_event("click", {"button": "left"})
    assert r["ok"] and r["x"] == 1919 and r["y"] == 1079 and calls[n:] == [("mouse", 2, 0), ("mouse", 4, 0)]
    n = len(calls)
    r = remote_desktop.input_event("click", {"button": "right", "double": True})
    assert r["ok"] and calls[n:] == [("mouse", 8, 0), ("mouse", 16, 0), ("mouse", 8, 0), ("mouse", 16, 0)]
    n = len(calls)
    r = remote_desktop.input_event("down", {"button": "left"})
    assert r["ok"] and calls[n:] == [("mouse", 2, 0)]

    n = len(calls)
    r = remote_desktop.input_event("key", {"key": "alt+tab"})
    assert r["ok"] and calls[n:] == [("key", 0x12, 0), ("key", 0x09, 0), ("key", 0x09, 2), ("key", 0x12, 2)]
    n = len(calls)
    r = remote_desktop.input_event("key", {"key": "win"})
    assert r["ok"] and r["vk"] == 0x5B and calls[n:] == [("key", 0x5B, 1), ("key", 0x5B, 3)]
    n = len(calls)
    r = remote_desktop.input_event("key", {"key": "ctrl+a"})
    assert r["ok"] and calls[n:] == [("key", 0x11, 0), ("key", ord("A"), 0), ("key", ord("A"), 2), ("key", 0x11, 2)]
    assert remote_desktop.input_event("key", {"key": "bogus+q"})["ok"] is False
    assert "move_rel" in remote_desktop.input_event("nope", {})["error"]


# ---------------- phone 2.0 endpoints ----------------
def test_phone_new_endpoints_clipboard_files_lock_ping_and_ui(iso, monkeypatch):
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    tok0 = "test-phone-token-0123456789"
    phone.TOKEN_FILE.write_text(tok0, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": [], "remote_only": False},
                       on_command=lambda t: "Queued")
    base, tok = f"http://127.0.0.1:{info['port']}", info["token"]
    clip = {"text": "clipboard from pc"}
    clip_set = []
    monkeypatch.setattr(remote_desktop, "clipboard_get", lambda: clip["text"])
    monkeypatch.setattr(remote_desktop, "clipboard_set",
                        lambda text: (clip_set.append(text), clip.update(text=text), True)[2])
    monkeypatch.setattr(remote_desktop, "lock_screen", lambda: True)
    try:
        # ping metadata for in-app update checks
        st, raw, _ = _http(base, "/api/ping")
        pj = _json(raw)
        meta = phone.apk_meta()
        assert st == 200 and pj["ok"] and pj["app"] == "Deep Phone" and pj["version"] == phone.PHONE_VERSION
        assert pj["apk"] is True and pj["apk_version"] == "0.38.0" and pj["apk_code"] == "25"
        assert pj["apk_sha256"] == meta["sha256"][:16] and pj["apk_size"] > 100_000
        assert meta["versionName"] == "0.38.0" and meta["versionCode"] == "25"

        # clipboard sync
        assert _http(base, "/api/clipboard")[0] == 401
        st, raw, _ = _http(base, "/api/clipboard", token=tok)
        assert st == 200 and _json(raw) == {"ok": True, "text": "clipboard from pc"}
        st, raw, _ = _http(base, "/api/clipboard", "POST", {"text": "hello from phone नमस्ते"}, token=tok)
        assert st == 200 and _json(raw)["ok"] and clip_set == ["hello from phone नमस्ते"]
        assert _http(base, "/api/clipboard", "POST", {"text": "x"})[0] == 401

        # file transfer (phone ⇄ laptop folder)
        assert _http(base, "/api/files")[0] == 401
        assert _http(base, "/api/files/upload", "POST", {"name": "a.txt", "data_b64": "eA=="})[0] == 401
        st, raw, _ = _http(base, "/api/files", token=tok)
        assert st == 200 and _json(raw)["files"] == [] and str(Path(phone.FILES_DIR)) in _json(raw)["folder"]
        blob = b"hello file contents"
        st, raw, _ = _http(base, "/api/files/upload", "POST",
                           {"name": "report.txt", "data_b64": base64.b64encode(blob).decode()}, token=tok)
        j = _json(raw)
        assert st == 200 and j["ok"] and j["file"]["name"] == "report.txt" and j["file"]["size"] == len(blob)
        assert (Path(phone.FILES_DIR) / "report.txt").read_bytes() == blob
        st, raw, _ = _http(base, "/api/files/upload", "POST",
                           {"name": "report.txt", "data_b64": base64.b64encode(b"second").decode()}, token=tok)
        assert st == 200 and _json(raw)["file"]["name"] == "report-1.txt"
        st, raw, _ = _http(base, "/api/files/upload", "POST",
                           {"name": "data:ignored.csv", "data_b64": "data:text/plain;base64," + base64.b64encode(b"a,b\n1,2\n").decode()},
                           token=tok)
        assert st == 200 and _json(raw)["file"]["name"] == "data_ignored.csv"
        st, raw, _ = _http(base, "/api/files/upload", "POST", {"name": "evil.txt", "data_b64": "!!!notbase64"}, token=tok)
        assert st == 400 and _json(raw)["ok"] is False
        st, raw, _ = _http(base, "/api/files/upload", "POST", {"name": "empty.txt", "data_b64": ""}, token=tok)
        assert st == 400
        st, raw, _ = _http(base, "/api/files/upload", "POST",
                           {"name": "../../escape.txt", "data_b64": base64.b64encode(b"safe").decode()}, token=tok)
        assert st == 200 and _json(raw)["file"]["name"] == "escape.txt" and not (iso / "escape.txt").exists()
        assert (Path(phone.FILES_DIR) / "escape.txt").is_file()
        monkeypatch.setattr(phone, "MAX_UPLOAD_BYTES", 8)
        st, raw, _ = _http(base, "/api/files/upload", "POST",
                           {"name": "big.bin", "data_b64": base64.b64encode(b"0123456789").decode()}, token=tok)
        assert st == 413 and "too large" in _json(raw)["error"]
        monkeypatch.setattr(phone, "MAX_UPLOAD_BYTES", 8_000_000)

        st, raw, _ = _http(base, "/api/files", token=tok)
        names = [f["name"] for f in _json(raw)["files"]]
        assert {"report.txt", "report-1.txt", "data_ignored.csv", "escape.txt"} <= set(names)
        assert all(isinstance(f["size"], int) and f["mtime"] > 0 for f in _json(raw)["files"])
        # download with query token (works for browser/WebView download links) + path traversal rejected
        st, raw, hdr = _http(base, "/api/files/download?name=report.txt&token=" + tok)
        assert st == 200 and raw == blob and "attachment" in hdr.get("Content-Disposition", "")
        assert _http(base, "/api/files/download?name=report.txt")[0] == 401
        assert _http(base, "/api/files/download?name=..%2F..%2Fsecret.txt&token=" + tok)[0] in (401, 404)
        assert _http(base, "/api/files/download?name=nope.txt&token=" + tok)[0] == 404
        st, raw, _ = _http(base, "/api/files/delete", "POST", {"name": "escape.txt"}, token=tok)
        assert st == 200 and not (Path(phone.FILES_DIR) / "escape.txt").exists()
        assert _http(base, "/api/files/delete", "POST", {"name": "escape.txt"}, token=tok)[0] == 404
        assert _http(base, "/api/files/delete", "POST", {"name": "../report.txt"}, token=tok)[0] == 404

        # lock PC
        assert _http(base, "/api/remote/lock", "POST", {}, token=tok)[0] == 200
        monkeypatch.setenv("VANI_REMOTE_DESKTOP", "false")
        assert _http(base, "/api/remote/lock", "POST", {}, token=tok)[0] == 403
        monkeypatch.delenv("VANI_REMOTE_DESKTOP")

        # redesigned UI markers (tabs, remote controls, clipboard, files, updates)
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="bottomNav"', 'id="pane-control"', 'id="pane-screen"', 'id="pane-files"', 'id="pane-more"',
                       'data-tab="control"', 'data-tab="screen"', 'data-tab="files"', 'data-tab="more"',
                       'id="remoteQuality"', 'id="remoteMode"', 'trackpad', "move_rel", 'id="rAltTab"', 'id="rWin"',
                       'id="rCtrlA"', 'id="rCtrlZ"', 'id="rCtrlS"', 'id="rLock"', 'id="clipGet"', 'id="clipSend"',
                       'id="remoteMsg"', 'id="fileInput"', 'id="fileUpload"', 'id="fileList"', 'id="fileRefresh"',
                       'id="fileMsg"', 'id="updateBox"', "appVersion", "Download update", "function setPane",
                       "function loadFiles", "function fmtSize", "Laptop clipboard lao", "Laptop par bhejo",
                       "File transfer", "App &amp; updates", "Remote desktop — laptop screen", "Bol kar command"):
            assert marker in html, marker
        assert _http(base, "/sw.js")[1].decode().find("deep-phone-v9") >= 0
        man = _json(_http(base, "/manifest.webmanifest")[1])
        assert len(man["shortcuts"]) == 2 and man["shortcuts"][1]["url"] == "/shortcut?tab=screen"
    finally:
        phone.stop()


# ---------------- portal remote-only + APK metadata ----------------
def test_portal_remote_only_endpoint_snapshot_apk_meta_and_ui(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.delenv("VANI_REMOTE_DESKTOP", raising=False)
    tok0 = "portal-token-0123456789abcdef"
    phone.TOKEN_FILE.write_text(tok0, encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = _json(raw)
        assert st == 200 and data["portal"] == "portal-v30" and data["remote_only"] is False
        ph = data["remote"]["phone"]
        assert ph["apk_version"] == "0.38.0" and len(ph["apk_sha256"]) >= 16
        # without a connected app the endpoint says remote-only is unavailable
        st, raw, _ = _http(base, "/api/portal/remote-only", "POST", {"action": "enter"})
        assert st == 503 and _json(raw)["ok"] is False

        ro = {"on": False}
        calls = []

        def handler(action):
            a = str(action or "").lower()
            if a == "enter":
                ro["on"] = True
                calls.append("enter")
                return {"ok": True, "message": "Remote-only ON"}
            if a == "exit":
                ro["on"] = False
                calls.append("exit")
                return {"ok": True, "message": "Deep UI restored"}
            raise ValueError("action 'enter' ya 'exit' bhejo.")

        live.configure(remote_only=handler, remote_only_state=lambda: ro["on"])
        st, raw, _ = _http(base, "/api/portal/remote-only", "POST", {"action": "enter"})
        j = _json(raw)
        assert st == 200 and j["ok"] and j["remote_only"] is True and j["action"] == "enter" and calls == ["enter"]
        assert _json(_http(base, "/api/portal")[1])["remote_only"] is True
        st, raw, _ = _http(base, "/api/portal/remote-only", "POST", {"action": "exit"})
        j = _json(raw)
        assert st == 200 and j["remote_only"] is False and calls == ["enter", "exit"]
        assert _json(_http(base, "/api/portal")[1])["remote_only"] is False
        assert _http(base, "/api/portal/remote-only", "POST", {"action": "bogus"})[0] == 400
        audit = json.dumps(_json(_http(base, "/api/portal")[1])["audit"])
        assert "remote_only" in audit and "Remote-only ON" in audit

        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="roPill"', 'id="roEnter"', 'id="roExit"', 'id="roMsg"', "remoteOnlyAction",
                       "/api/portal/remote-only", "Hide Deep UI (remote-only mode)", "Show Deep UI",
                       "Remote-only mode", "Deep UI: active", "Remote-only mode ON", "Download Android APK"):
            assert marker in html, marker
    finally:
        phone.stop()
        live.stop()


# ---------------- supervisor flags + worker remote-only state + APK assets ----------------
def test_remote_only_flags_worker_state_and_apk_update_metadata(iso, monkeypatch, tmp_path):
    monkeypatch.setattr(supervisor, "DIR", tmp_path)
    monkeypatch.setattr(supervisor, "QUIT_FLAG", tmp_path / "quit.flag")
    monkeypatch.setattr(supervisor, "QUIT_ALL_FLAG", tmp_path / "quit_all.flag")
    assert supervisor.quit_all_requested() is False
    supervisor.mark_quit_all()
    assert supervisor.quit_all_requested() is True and (tmp_path / "quit_all.flag").is_file()
    (tmp_path / "quit_all.flag").unlink()
    supervisor.mark_quit()
    assert (tmp_path / "quit.flag").is_file() and supervisor.quit_all_requested() is False
    src = inspect.getsource(supervisor.main)
    assert "QUIT_ALL_FLAG" in src and "quit completely" in src

    w = app_mod.Worker.__new__(app_mod.Worker)
    w.jobs = queue.Queue()
    w.bridge = Mock()
    w._tasks_lock = threading.Lock()
    w.tasks = {}
    w.busy = threading.Event()
    w.cfg = SimpleNamespace(provider="opencode", model="deepseek-v4.1-flash")
    assert w._phone_state()["remote_only"] is False
    w.remote_only = True
    st = w._phone_state()
    assert st["remote_only"] is True and st["version"] == "0.49.0"
    asrc = inspect.getsource(app_mod)
    for marker in ("def enter_remote_only", "def resume_deep", "def _quit_all", "mark_quit_all",
                   "remote_only=remote_mode_handler", "[remote] Deep app quit", 'remote_only["on"] = True',
                   "pill.show_status(s, t)", "if getattr(self, \"remote_only\", False):"):
        assert marker in asrc, marker

    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert apk.is_file() and meta["versionName"] == "0.38.0" and meta["versionCode"] == "25"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"startVoice", b"appVersion"):
            assert needle in dex, needle
    assert phone.apk_meta()["versionName"] == "0.38.0"
