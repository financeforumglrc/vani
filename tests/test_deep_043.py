"""0.43.0 — Live Task Mirror + fast phone mode: phone auto-streams its screen to the PC dashboard while a task
runs (source=phone_task, mirror=true, screen kept on with Deep:mirror wake lock), stops when the task ends,
PC/user can take over; faster PC-loop/local action pacing; APK 0.32.3 (19); 53 features, portal-v24.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import vani
from vani import android_agent, app as app_mod, dashboard, features, live, phone, providers, task_journal as tj, vault

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 220 + b"\xff\xd9"
ROOT = Path(".")


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    phone._screen_reset()
    old = dict(live._CONTROL)
    yield env_sandbox
    phone.stop()
    live.stop()
    phone._screen_reset()
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdrs = {"Content-Type": "application/json"}
    if token:
        hdrs["X-Deep-Token"] = token
    req = urllib.request.Request(base + path, method=method, data=body, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


# ---------------- version + artifacts + source markers ----------------
def test_version_0390_apk_0323_and_mirror_markers():
    assert vani.__version__ == "0.43.0" and providers.VERSION == "0.43.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.43.0"
    assert '#define AppVersion "0.43.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.3" and meta["versionCode"] == "19"
    assert meta["size"] == apk.stat().st_size == 484651 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.3" and phone.apk_meta()["versionCode"] == "19"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"taskStart", b"taskEnd", b"autoOwned", b"Deep:mirror", b"isMirroring",
                       b"phone_task", b"ScreenStreamer", b"DeepKeepAliveService"):
            assert needle in dex, needle
        for perm in (b"WAKE_LOCK", b"FOREGROUND_SERVICE_SPECIAL_USE"):
            assert (perm in man) or (perm.decode().encode("utf-16le") in man), perm
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.3"' in build and 'VERSION_CODE = "19"' in build


def test_screen_streamer_task_mirror_and_fast_runner_source():
    java = ROOT / "android/app/src/main/java/com/deep/phone"
    ss = (java / "ScreenStreamer.java").read_text(encoding="utf-8")
    for marker in ("static void taskStart(Context ctx)", "static void taskEnd(Context ctx)",
                   "static boolean isMirroring()", "autoWant", "autoOwned", "autoSince",
                   "acquireMirrorLock(Context ctx)", "releaseMirrorLock()", "Deep:mirror",
                   "SCREEN_BRIGHT_WAKE_LOCK", "ACQUIRE_CAUSES_WAKEUP",
                   "if (pcWatch || localWant || autoWant) {", "if (pcWatch || localWant || autoWant || stopPending || !running) continue;",
                   "if (!running || pcWatch || localWant || autoWant || stopPending) return;",
                   'if (localStart) body.put("local", true);', 'if (autoOwned) body.put("mirror", true);',
                   'String src = res.optString("source", "");', '!"phone_task".equals(src)',
                   'o.put("mirror", autoOwned)', 'o.put("mirror_since", autoSince)',
                   "autoOwned = true;", "autoWant = true;", "stopPending = true;", "releaseMirrorLock();",
                   "localStart = false;", "pcWatch = true;"):
        assert marker in ss, marker
    ar = (java / "AgentRunner.java").read_text(encoding="utf-8")
    for marker in ("ScreenStreamer.taskStart(ctx);", "ScreenStreamer.taskEnd(ctx);",
                   'o.put("fast", true);', 'o.put("mirror", ScreenStreamer.isMirroring());',
                   "sleep(70);", "sleep(50);", "long pause = 160;", "pause = 1150;", "pause = 270;",
                   "pause = 220;", "pause = 200;", "pause = 230;", "sleep(40);", "sleep(30);",
                   "sleep(110);", "sleep(150);", "sleep(90);", "sleep(170);", "sleep(650);", "sleep(1050);",
                   "sleep(ok ? 750 : 100);"):
        assert marker in ar, marker
    assert ar.count("ScreenStreamer.taskEnd(ctx);") >= 5
    assert "long pause = 260;" not in ar and "pause = 1500;" not in ar and "pause = 420;" not in ar
    page = phone._PAGE
    for marker in ('id="agentMirrorPill"', "Task mirror: auto", "Task mirror: LIVE", "a.mirror",
                   "Live Task Mirror", "fast mode", "0.39.0 Live Task Mirror"):
        assert marker in page, marker
    lv = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ("LIVE - TASK MIRROR", "task mirror ON", "Live task mirror", '"frames": 0, "mirror": False'):
        assert marker in lv, marker
    app_src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ("on_mirror=self._phone_mirror_notice", "def _phone_mirror_notice(self)",
                   "[mirror] phone task live mirror started", "Phone task live"):
        assert marker in app_src, marker


# ---------------- phone server: task mirror flow ----------------
def test_phone_server_task_mirror_flow_and_callbacks(iso):
    phone._screen_reset()
    calls = []
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok",
                       on_mirror=lambda: calls.append(time.time()))
    base = f"http://127.0.0.1:{info['port']}"
    tok = phone.token()
    b64 = base64.b64encode(JPEG).decode()
    st = phone.screen_watch_status()
    assert st["mirror"] is False and st["mirror_since"] == 0.0 and st["source"] == ""
    # 1) task start: first mirror frame with local=true auto-enables watch, source phone_task, mirror true, callback once
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 1, "local": True, "mirror": True}, token=tok)
    j = json.loads(raw)
    assert st == 200 and j["ok"] and j["watch"] is True and j["source"] == "phone_task" and j["mirror"] is True
    s = phone.screen_watch_status()
    assert s["watch"] is True and s["mirror"] is True and s["source"] == "phone_task" and s["open_seq"] == 1
    assert s["frames"] == 1 and s["mirror_since"] > 0 and len(calls) == 1
    # 2) subsequent mirror frames (no local flag) keep source/mirror and do not re-notify
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 2, "mirror": True}, token=tok)
    j = json.loads(raw)
    assert j["source"] == "phone_task" and j["mirror"] is True
    s = phone.screen_watch_status()
    assert s["frames"] == 2 and s["mirror"] is True and s["open_seq"] == 1 and len(calls) == 1
    # 3) task end: phone sends state stop → watch off, mirror cleared, source cleared
    st, raw, _ = _http(base, "/api/phone/screen/state", "POST", {"stop": True, "streaming": False}, token=tok)
    j = json.loads(raw)
    assert st == 200 and j["watch"] is False and j["mirror"] is False and j["streaming"] is False
    s = phone.screen_watch_status()
    assert s["watch"] is False and s["mirror"] is False and s["source"] == "" and s["mirror_since"] == 0.0
    # stale non-local mirror frame after stop is refused (doesn't resurrect watch/mirror)
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 3, "mirror": True}, token=tok)
    j = json.loads(raw)
    assert j["watch"] is False and j.get("stopped") is True and j["mirror"] is False
    assert phone.screen_watch_status()["watch"] is False
    # 4) next task mirror starts again with new open_seq + callback
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 1, "local": True, "mirror": True}, token=tok)
    s = phone.screen_watch_status()
    assert s["open_seq"] == 2 and s["mirror"] is True and len(calls) == 2
    # 5) PC/user takes over watch (dashboard) → source dashboard, mirror false; mirror frames don't hijack it
    phone.screen_watch_on("dashboard")
    s = phone.screen_watch_status()
    assert s["watch"] is True and s["mirror"] is False and s["source"] == "dashboard" and s["open_seq"] == 3
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 2, "mirror": True}, token=tok)
    j = json.loads(raw)
    assert j["source"] == "dashboard" and j["mirror"] is False
    s = phone.screen_watch_status()
    assert s["source"] == "dashboard" and s["mirror"] is False and len(calls) == 2
    # 6) PC stop + phone mirror starts fresh again
    phone.screen_watch_off()
    st, raw, _ = _http(base, "/api/phone/screen", "POST",
                       {"jpeg_b64": b64, "seq": 1, "local": True, "mirror": True}, token=tok)
    s = phone.screen_watch_status()
    assert s["watch"] is True and s["source"] == "phone_task" and s["mirror"] is True and len(calls) == 3


def test_phone_manual_local_start_is_not_mirror(iso):
    phone._screen_reset()
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok",
                       on_mirror=lambda: (_ for _ in ()).throw(AssertionError("mirror callback must not fire")))
    base = f"http://127.0.0.1:{info['port']}"
    tok = phone.token()
    b64 = base64.b64encode(JPEG).decode()
    st, raw, _ = _http(base, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 1, "local": True}, token=tok)
    j = json.loads(raw)
    s = phone.screen_watch_status()
    assert j["watch"] is True and j["source"] == "phone" and j["mirror"] is False
    assert s["source"] == "phone" and s["mirror"] is False and s["mirror_since"] == 0.0


# ---------------- PC snapshot / dashboard / worker notice ----------------
def test_live_portal_snapshot_and_ui_mirror(iso):
    calls = []
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok",
                on_mirror=lambda: calls.append(1))
    tok = phone.token()
    b64 = base64.b64encode(JPEG).decode()
    base_phone = f"http://127.0.0.1:{phone._STATE['port']}"
    _http(base_phone, "/api/phone/screen", "POST",
          {"jpeg_b64": b64, "seq": 1, "local": True, "mirror": True, "device": "Test Phone"}, token=tok)
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.43.0" and data["portal"] == "portal-v24"
        sw = data["remote"]["phone"]["screen_watch"]
        assert sw["watch"] is True and sw["mirror"] is True and sw["source"] == "phone_task"
        assert sw["frames"] == 1 and sw["device"] == "Test Phone" and "mirror_since" in sw
        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-portal-v24" in raw.decode() and "deep-portal-v20" not in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ("LIVE - TASK MIRROR", "task mirror ON", "Live task mirror", "psMeta(sw)"):
            assert marker in html, marker
        # portal phone-screen stop clears watch + mirror
        st, raw, _ = _http(base, "/api/portal/phone-screen", "POST", {"action": "stop"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["screen_watch"]["watch"] is False and j["screen_watch"]["mirror"] is False
    finally:
        phone.stop()
        live.stop()


def test_worker_phone_mirror_notice_is_throttled(monkeypatch):
    monkeypatch.setattr("vani.activity.note", lambda s: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    notes = []
    w.bridge = SimpleNamespace(notice=SimpleNamespace(emit=lambda *a, **k: notes.append(a)))
    w._phone_mirror_notice()
    w._phone_mirror_notice()
    assert len(notes) == 1 and "Phone task live" in notes[0][0]
    w._mirror_notice_at = time.time() - 30
    w._phone_mirror_notice()
    assert len(notes) == 2


def test_public_phone_url_never_blocks_on_tunnel_dns_probe(monkeypatch):
    from vani import live as lv, tunnel as tn, phone as ph
    import threading
    started = threading.Event()
    release = threading.Event()

    def slow_refresh(max_age=15.0, timeout=3.0):
        started.set()
        release.wait(5)
        return "ok"

    monkeypatch.setattr(tn, "refresh_health", slow_refresh)
    monkeypatch.setattr(tn, "status", lambda: {"state": "running", "health": "ok",
                                               "url": "https://slow-probe.trycloudflare.com"})
    monkeypatch.setattr(ph, "running", lambda: True)
    monkeypatch.setattr(ph, "token", lambda: "tok")
    t0 = time.time()
    url = lv.public_phone_url()
    dt = time.time() - t0
    assert url == "https://slow-probe.trycloudflare.com/?token=tok" and dt < 0.8, (url, dt)
    assert started.wait(1.0)
    release.set()


def test_android_agent_status_still_clean_with_mirror_absent():
    android_agent.reset_for_tests()
    try:
        st = android_agent.update_status({"state": "acting", "goal": "Reels chalao", "steps": 3, "session": "s"})
        assert st["goal"] == "Reels chalao" and st["steps"] == 3 and st["resumable"] is None
    finally:
        android_agent.reset_for_tests()
    assert len(features.FEATURES) == 54
