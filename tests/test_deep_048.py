# -*- coding: utf-8 -*-
"""0.49.0 — six-phase power release: Phone reliability + cutout Dynamic Island, voice (Piper/PTT/onboarding),
Brain (OpenAlex/PubMed/fact-check/delta titles/Task Scheduler/receipts/reminders), Security (app lock, devices, rate
limit, mesh guide, encrypted files), Agent extras (Arena manual copilot, docops compress/images/OCR, patch loop),
Polish (activity stats) — APK 0.38.0/22 (509,227 bytes), portal-v30."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from vani import (activity_stats, arena_copilot, codepair, deskflow as df, devices, docops, meeting, meshvpn, phone,
                  piper_tts, ptt, quick, receipts, research, research_schedule as rs, secure_store, taskrunner,
                  voice, voice_onboard)


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("VANI_QUIET_HOURS", raising=False)
    monkeypatch.delenv("VANI_LOCAL_PASSPHRASE", raising=False)
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    rs.reset_for_tests()
    activity_stats.reset_for_tests()
    yield tmp_path
    rs.reset_for_tests()
    activity_stats.reset_for_tests()


def _http(base, path, method="GET", data=None, headers=None, timeout=15):
    body = json.dumps(data).encode() if data is not None else None
    hdr = {"Content-Type": "application/json"}
    hdr.update(headers or {})
    req = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


# ---------------- Phase 1 + 4 APK: cutout island, app lock, 24x7 sync, notification actions, device header ----------------
def test_apk_035_cutout_island_app_lock_sync_service_and_dex_markers():
    root = Path("android/app/src/main/java/com/deep/phone")
    ov = (root / "AgentOverlay.java").read_text(encoding="utf-8")
    for marker in ("computeIsland", "DisplayCutout", "getDisplayCutout", "WindowInsets", "WindowMetrics",
                   "LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS", "FLAG_LAYOUT_NO_LIMITS", "applyIsland", "applyBubble",
                   "dragFromIsland", "islandCutW", "islandMode", "islandLeftW", "islandRightW", "leftW / 2f",
                   "w - rightW / 2f", "cutCx", "0.49.0 island wings",
                   "camera cutout", "island geometry"):
        assert marker in ov, marker
    assert 'if ("island".equals(dock))' in ov and "applyIsland(appCtx)" in ov
    assert "wasIsland" in ov and "dragFromIsland(getContext()" in ov
    # 0.49.0 realme GT 7 fix: asymmetric island wings (wide left glyph wing + compact right status wing) so the pill
    # ends before the realme status-bar icons; cutout stays at the real cutout centre, not view centre
    assert "int rightWing = cut != null ? Math.round(d * 16f) : leftWing;" in ov
    assert "float leftW = islandLeftW > 0 ? islandLeftW : (w - cutW) / 2f;" in ov
    assert "float rightW = islandRightW > 0 ? islandRightW : (w - cutW) / 2f;" in ov
    main = (root / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("K_LOCK_HASH", "app_lock_hash", "lockHash", "verifyAppLock", "setAppLockPin", "clearAppLockPin",
                   "showLockOverlay", "unlockNow", "REQ_UNLOCK", "KeyguardManager", "createConfirmDeviceCredentialIntent",
                   "Unlock with PIN", "DeepSyncService.start", "DeepSyncService.stop", "syncDiagnostics", "setFgSync",
                   "appLockEnabled", "setAppLock", "clearAppLock", "POST_NOTIFICATIONS"):
        assert marker in main, marker
    sync = (root / "DeepFileSync.java").read_text(encoding="utf-8")
    for marker in ("K_FG_SYNC", "fg_sync", "K_DEVICE_ID", "deviceId", "X-Deep-Device", "X-Deep-Device-Name",
                   "diagnosticsJson", "notificationAllowed", "job_scheduled", "Preview latest", "Files tab",
                   "deep-tmp-", "media rename", "DISPLAY_NAME", "addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP)"):
        assert marker in sync, marker
    svc = (root / "DeepSyncService.java").read_text(encoding="utf-8")
    for marker in ("extends Service", "startForeground", "deep_sync", "ACTION_STOP", "DeepFileSync.doSync",
                   "postSavedNotification", "40000L", "isRunning", "startForegroundService"):
        assert marker in svc, marker
    manifest = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android:name=".DeepSyncService"', 'android:foregroundServiceType="dataSync"',
                   'android.permission.FOREGROUND_SERVICE_DATA_SYNC', 'android.permission.ACCESS_NETWORK_STATE',
                   'android:name=".DeepFileJob"', 'android:name=".DeepFilePreviewActivity"'.replace("Deep", "")):
        assert marker in manifest, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.38.0"' in build and 'VERSION_CODE = "25"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.38.0" and str(meta["versionCode"]) == "25"
    assert meta["size"] == apk.stat().st_size == 517419 and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        assert {"AndroidManifest.xml", "classes.dex", "resources.arsc", "META-INF/MANIFEST.MF"} <= set(z.namelist())
        dex = z.read("classes.dex")
        for needle in (b"DeepSyncService", b"computeIsland", b"X-Deep-Device",
                       b"Preview latest", b"deep_sync", b"app_lock_hash", b"DeepFileJob", b"FilePreviewActivity"):
            assert needle in dex, needle


def test_phone_page_046_controls_markers():
    src = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ("pfFgBtn", "pfDiag", "pfNotifBtn", "24×7 Sync", "refreshNativeDiag", "syncDiagnostics",
                   "setFgSync", "notification_allowed", "job_scheduled", "App lock", "lockPin", "lockSet", "lockClear",
                   "renderLockUi", "appLockEnabled", "setAppLock", "clearAppLock", "APK 0.38.0+"):
        assert marker in src, marker
    html = phone._PAGE if isinstance(getattr(phone, "_PAGE", None), str) else ""
    if html:
        for marker in ('id="pfFgBtn"', 'id="pfDiag"', 'id="lockPin"', 'id="lockSet"'):
            assert marker in html, marker


# ---------------- Phase 4 security: devices, revoke, auth rate limit ----------------
def test_devices_store_and_phone_server_revoke_and_auth_lockout(tmp_path, monkeypatch):
    monkeypatch.setattr(devices, "FILE", tmp_path / "devices.json")
    devices.reset_for_tests(tmp_path / "devices.json")
    r1 = devices.touch("dev-aaaa1111", "realme GT 7", "192.168.1.7")
    assert r1["id"] == "dev-aaaa1111" and r1["name"] == "realme GT 7" and r1["seen_count"] == 1 and not r1["revoked"]
    time.sleep(0.02)
    first_seen = devices.get("dev-aaaa1111")["first_seen"]
    r2 = devices.touch("dev-aaaa1111", "", "192.168.1.8")
    assert r2["seen_count"] == 2 and r2["last_ip"] == "192.168.1.8" and r2["first_seen"] == first_seen and r2["name"] == "realme GT 7"
    # throttled touch does not bump count / write
    r3 = devices.touch("dev-aaaa1111", "realme GT 7", "192.168.1.8", throttle_s=60.0)
    assert r3["seen_count"] == 2
    devices.touch("dev-bbbb2222", "Pixel <b>8</b>", "10.0.0.2")
    assert devices.get("dev-bbbb2222")["name"] == "Pixel b 8 b"  # html-ish chars stripped
    assert [d["id"] for d in devices.list_devices()] == ["dev-bbbb2222", "dev-aaaa1111"]  # newest last_seen first
    rev = devices.revoke("dev-aaaa1111")
    assert rev["revoked"] is True and devices.is_revoked("dev-aaaa1111") and not devices.is_revoked("dev-bbbb2222")
    assert devices.restore("dev-aaaa1111")["revoked"] is False
    assert devices.remove("dev-bbbb2222") is True and devices.remove("nope") is False
    s = devices.summary()
    assert s["count"] == 1 and s["devices"][0]["id"] == "dev-aaaa1111"
    with pytest.raises(ValueError):
        devices.touch("", "", "")

    # ---- real phone server: device header tracking, revoked device 401, per-IP token lockout ----
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "phone_files")
    (tmp_path / "phone_files").mkdir()
    (tmp_path / "phone_files" / "hello.txt").write_text("hi", encoding="utf-8")
    devices.reset_for_tests(tmp_path / "devices.json")
    phone.stop(); phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    base = f"http://127.0.0.1:{info['port']}"
    tok = info["token"]
    try:
        st, raw = _http(base, "/api/files", headers={"X-Deep-Token": tok, "X-Deep-Device": "dev-realme-001",
                                                     "X-Deep-Device-Name": "realme GT 7"})
        assert st == 200 and json.loads(raw)["files"][0]["name"] == "hello.txt"
        d = devices.get("dev-realme-001")
        assert d and d["name"] == "realme GT 7" and d["seen_count"] == 1 and d["last_ip"] == "127.0.0.1"
        devices.revoke("dev-realme-001")
        st, _ = _http(base, "/api/files", headers={"X-Deep-Token": tok, "X-Deep-Device": "dev-realme-001"})
        assert st == 401  # revoked device refused even with the valid pairing token
        st, _ = _http(base, "/api/files", headers={"X-Deep-Token": tok, "X-Deep-Device": "dev-other-002"})
        assert st == 200 and devices.get("dev-other-002") is not None
        devices.restore("dev-realme-001")
        st, _ = _http(base, "/api/files", headers={"X-Deep-Token": tok, "X-Deep-Device": "dev-realme-001"})
        assert st == 200
        # rate limit / lockout after 8 wrong tokens in 5 min: even the correct token is refused until restart/window
        phone.clear_auth_fails()
        for i in range(phone.AUTH_MAX_FAILS):
            st, _ = _http(base, "/api/files", headers={"X-Deep-Token": "wrong-token-xyz"})
            assert st == 401
        assert phone.auth_fail_count("127.0.0.1") == phone.AUTH_MAX_FAILS and phone.auth_blocked("127.0.0.1")
        st, _ = _http(base, "/api/files", headers={"X-Deep-Token": tok})
        assert st == 401  # locked out despite correct token
        phone.stop()
        phone._STATE["token"] = ""
        info2 = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
        base2 = f"http://127.0.0.1:{info2['port']}"
        st, _ = _http(base2, "/api/files", headers={"X-Deep-Token": info2["token"]})
        assert st == 200 and not phone.auth_blocked("127.0.0.1")
    finally:
        phone.stop()


# ---------------- Phase 3: task runner (Task Scheduler) ----------------
def test_taskrunner_build_install_remove_status_and_run_due(monkeypatch, tmp_path):
    cmd = taskrunner.build_command(python_exe=r"C:\Python\python.exe", root=r"C:\Deep App")
    assert "--schedule-once" in cmd and "-m vani" in cmd and "python" in cmd.lower()
    calls = []

    def runner(args, timeout=25.0):
        calls.append(args)
        if args[0] == "/Create":
            return 0, "SUCCESS: The scheduled task was created.", ""
        if args[0] == "/Query":
            return 0, "TaskName: DeepAutoResearchSchedules\nStatus: Ready", ""
        if args[0] == "/Delete":
            return 0, "SUCCESS", ""
        return 1, "", "unknown"

    res = taskrunner.install(python_exe=r"C:\Py\pythonw.exe", root=r"C:\Deep App", runner=runner)
    assert res["ok"] and res["task"] == "DeepAutoResearchSchedules" and res["minutes"] == 15
    assert calls[-1][0] == "/Create" and "/F" in calls[-1] and "/SC" in calls[-1] and "MINUTE" in calls[-1]
    assert calls[-1][calls[-1].index("/MO") + 1] == "15" and calls[-1][calls[-1].index("/TN") + 1] == taskrunner.TASK_NAME
    tr = calls[-1][calls[-1].index("/TR") + 1]
    assert "--schedule-once" in tr and "Deep App" in tr
    st = taskrunner.status(runner=runner)
    assert st["installed"] is True and st["task"] == taskrunner.TASK_NAME and "installed" in taskrunner.summary(runner=runner)
    rem = taskrunner.remove(runner=runner)
    assert rem["ok"] and calls[-1][0] == "/Delete"
    # already-missing task counts as removed; missing query -> not installed summary
    assert taskrunner.remove(runner=lambda a, timeout=25: (1, "", "ERROR: The system cannot find the file specified."))["ok"]
    not_inst = taskrunner.status(runner=lambda a, timeout=25: (1, "", "ERROR: cannot find"))
    assert not_inst["installed"] is False and "installed nahi" in taskrunner.summary(runner=lambda a, timeout=25: (1, "", "x"))
    # run_due_now uses the shared claim_due + run_schedule_job
    monkeypatch.setattr(rs, "claim_due", lambda now=None: [{"id": 7, "topic": "t"}, {"id": 8, "topic": "u"}])
    monkeypatch.setattr(rs, "get_schedule", lambda sid: {"id": sid, "topic": "t"})
    ran = []
    monkeypatch.setattr(rs, "run_schedule_job", lambda s, worker=None: (ran.append(s["id"]) or {"ok": True, "status": "completed", "message": "done"}))
    out = taskrunner.run_due_now()
    assert ran == [7, 8] and [x["status"] for x in out] == ["completed", "completed"]
    main_src = Path("vani/__main__.py").read_text(encoding="utf-8")
    assert "--schedule-once" in main_src and "taskrunner.run_due_now()" in main_src
    assert "schedule-once" in Path("vani/taskrunner.py").read_text(encoding="utf-8")


# ---------------- Phase 3: research v3 sources, fact-check, delta titles ----------------
class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)
        self._body = body

    def json(self):
        return self._body if not isinstance(self._body, str) else json.loads(self._body)


def test_openalex_pubmed_and_fact_check_lane(monkeypatch):
    oa = {"results": [{
        "display_name": "Climate finance flows in emerging markets",
        "doi": "https://doi.org/10.5555/oa.2026",
        "publication_year": 2026,
        "abstract_inverted_index": {"We": [0], "analyze": [1], "climate": [4], "finance": [5], "flows": [6],
                                    "across": [2], "markets": [3], "in": [7], "2026": [8], "percent": [9]},
        "primary_location": {"source": {"display_name": "Journal of Green Finance"}},
    }]}
    pub_es = {"esearchresult": {"idlist": ["39123456"]}}
    pub_sum = {"result": {"39123456": {"title": "Heat action and health financing in Asia.", "source": "Lancet Planet Health",
                                        "pubdate": "2026 Nov"}}}
    seen = []

    def fake_get(url, params=None, headers=None, timeout=None):
        seen.append(url)
        if "api.openalex.org" in url:
            return _Resp(200, oa)
        if "esearch.fcgi" in url:
            return _Resp(200, pub_es)
        if "esummary.fcgi" in url:
            return _Resp(200, pub_sum)
        raise AssertionError(url)

    monkeypatch.setattr("requests.get", fake_get)
    oa_res = research.search_openalex("climate finance", limit=2)
    assert len(oa_res) == 1 and oa_res[0]["title"] == "Climate finance flows in emerging markets"
    assert oa_res[0]["url"] == "https://doi.org/10.5555/oa.2026" and oa_res[0]["credibility"] == "high"
    assert oa_res[0]["source"] == "Journal of Green Finance"
    assert "analyze across markets climate finance flows" in oa_res[0]["snippet"] and "2026 percent" in oa_res[0]["snippet"]
    assert oa_res[0]["snippet"].startswith("We analyze across markets")
    pm = research.search_pubmed("heat health", limit=2)
    assert len(pm) == 1 and pm[0]["url"] == "https://pubmed.ncbi.nlm.nih.gov/39123456/"
    assert "Lancet Planet Health" in pm[0]["snippet"] and pm[0]["credibility"] == "high" and pm[0]["source"] == "Lancet Planet Health"
    monkeypatch.setattr("requests.get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert research.search_openalex("x") == [] and research.search_pubmed("x") == []

    # fact-check: numbers in claims vs cited source snippets (not semantic truth)
    sources = [{"title": "Climate finance", "snippet": "Climate finance reached 1.3 trillion dollars in 2026 with 30% growth."},
               {"title": "Other", "snippet": "Unrelated text without figures."}]
    md = ("- Climate finance reached 1.3 trillion dollars in 2026 with 30% growth [1].\n"
          "- A claim with 77% growth and 9 billion dollars [1].\n"
          "- Uncited 2026 statement with 42 widgets [2].\n"
          "- No numbers here at all, only words about policy.\n\n## References\n1. Climate finance — https://x\n2. Other\n")
    fc = research.fact_check(md, sources)
    assert fc["checked"] >= 2 and fc["supported"] >= 1 and fc["unsupported"]
    un = " ".join(x["claim"] for x in fc["unsupported"])
    assert "77%" in un and "42 widgets" in un and "1.3 trillion" not in un
    assert any("77" in x["missing"] for x in fc["unsupported"])
    fmd = research.fact_check_markdown(fc)
    assert "Automatic number check" in fmd and "Check karo" in fmd and "semantic truth verify nahi" in fmd
    # the supported claim's numbers are recognized against cited snippet 1 even without citation on sentence 3
    fc2 = research.fact_check("- Report 2026 me 30% growth [1].\n", sources)
    assert fc2["checked"] == 1 and fc2["supported"] == 1 and fc2["unsupported"] == []


# ---------------- Phase 2: Piper local TTS, PTT, voice onboarding ----------------
def test_piper_local_tts_discovery_synthesize_and_voice_engine(tmp_path, monkeypatch):
    import wave
    piper_dir = tmp_path / "piper"
    piper_dir.mkdir()
    wav_bytes = tmp_path / "sample.wav"
    with wave.open(str(wav_bytes), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(22050)
        w.writeframes(b"\x00\x10" * 2205)
    # fake piper binary (.bat on Windows) that writes the sample wav to --output_file regardless of stdin
    binp = tmp_path / "fake_piper.bat"
    binp.write_text(f'@echo off\r\nset "out=\\"\\0"\r\n:loop\r\nif "%~1"=="" goto done\r\nif "%~1"=="--output_file" (set "out=%~2")\r\nshift\r\ngoto loop\r\n:done\r\ncopy /Y "{wav_bytes}" "%out%" >nul\r\n', encoding="utf-8")
    model = piper_dir / "hi_IN-pratham-medium.onnx"; model.write_bytes(b"fake-model")
    monkeypatch.setattr(piper_tts, "piper_dir", lambda: piper_dir)
    monkeypatch.delenv("VANI_PIPER_BIN", raising=False); monkeypatch.delenv("VANI_PIPER_VOICE", raising=False)
    a0 = piper_tts.available()
    assert not a0["ok"] and "setup" in piper_tts.summary().lower() or "not set up" in piper_tts.summary()
    monkeypatch.setenv("VANI_PIPER_BIN", str(binp)); monkeypatch.setenv("VANI_PIPER_VOICE", "hi_IN-pratham-medium")
    a1 = piper_tts.available()
    assert a1["ok"] and a1["voice"] == str(model)
    assert "ready" in piper_tts.summary().lower()
    out_wav = piper_tts.synthesize("Namaste Deep", out_wav=tmp_path / "out.wav")
    assert out_wav.is_file() and out_wav.stat().st_size > 100
    audio, sr = piper_tts.read_wav(out_wav)
    assert sr == 22050 and abs(len(audio) - 2205) <= 2 and 0.0 < float(np.abs(audio).max()) <= 1.0
    # voice.Mouth: piper flag + _speak_piper plays via sounddevice and deletes the temp wav
    calls = []
    monkeypatch.setattr(voice.sd, "play", lambda a, s: calls.append((len(a), s)))
    wav2 = tmp_path / "tmp-say.wav"; wav2.write_bytes(wav_bytes.read_bytes())
    monkeypatch.setattr(piper_tts, "synthesize", lambda text, out_wav=None: wav2)
    m = voice.Mouth(engine="piper")
    assert m.piper is True
    assert m._speak_piper("Hello") is True and calls and calls[0][1] == 22050 and not wav2.exists()
    # missing piper: _speak_piper reports error and returns False
    monkeypatch.setattr(piper_tts, "synthesize", lambda text, out_wav=None: (_ for _ in ()).throw(RuntimeError("piper missing — setup")))
    errs = []
    m2 = voice.Mouth(engine="piper", on_error=lambda e: errs.append(e))
    assert m2._speak_piper("Hi") is False and errs and "Piper TTS" in errs[0]
    # env VANI_TTS=piper switches windows engine to piper path; explicit gemini engine stays untouched
    monkeypatch.setenv("VANI_TTS", "piper")
    assert voice.Mouth(engine="windows").piper is True and voice.Mouth(engine="gemini").piper is True
    monkeypatch.delenv("VANI_TTS", raising=False)
    assert quick.parse("piper tts status") == ("tts_status", None)
    assert "Local neural TTS" in quick.run(("tts_status", None), None)


def test_push_to_talk_controller_and_voice_onboarding(monkeypatch):
    assert ptt.parse_ptt("ctrl+shift+space") == (["ctrl", "shift"], "space")
    assert ptt.parse_ptt("shift+alt+d") == (["shift", "alt"], "d")
    assert ptt.parse_ptt("space") is None and ptt.parse_ptt("ctrl+shift") is None and ptt.parse_ptt("nope+space") is None
    with pytest.raises(ValueError):
        ptt.PttController(on_text=lambda t: None, transcribe=lambda a: "", hotkey="bad hotkey")

    class FakeKb:
        def __init__(self):
            self.down = set(); self.handlers = {}; self.unhooked = []
        def is_pressed(self, k): return k in self.down
        def on_press_key(self, key, cb, suppress=False):
            self.handlers[("press", key)] = cb; return ("p", key)
        def on_release_key(self, key, cb, suppress=False):
            self.handlers[("release", key)] = cb; return ("r", key)
        def unhook(self, h): self.unhooked.append(h)

    class FakeRec:
        def __init__(self): self.started = threading.Event(); self.release_seen = False
        def record(self, is_down, max_seconds=20.0, min_seconds=0.2):
            self.started.set()
            for _ in range(100):
                if not is_down():
                    self.release_seen = True
                    break
                time.sleep(0.01)
            return np.zeros(1600, dtype=np.float32) + 0.1

    kb = FakeKb(); rec = FakeRec(); texts = []; events = []
    ctrl = ptt.PttController(on_text=texts.append, transcribe=lambda a: "  open youtube  ",
                             hotkey="ctrl+shift+space", recorder=rec, kb=kb, announce=events.append)
    ctrl.start()
    assert kb.handlers[("press", "space")] and kb.handlers[("release", "space")]
    # key down without modifiers: ignored
    ctrl.on_press(); assert not rec.started.is_set()
    # with modifiers held: starts recording; release ends it; transcript goes to on_text
    kb.down = {"ctrl", "shift"}
    kb.handlers[("press", "space")](SimpleNamespace())
    assert rec.started.wait(2.0)
    ctrl.on_release()
    ctrl.wait_idle(3.0)
    assert texts == ["open youtube"] and rec.release_seen and events[0] == "listening"
    ctrl.stop()
    assert kb.unhooked == [("p", "space"), ("r", "space")] and not ctrl.started
    # no speech → no on_text
    rec2 = FakeRec(); texts2 = []
    c2 = ptt.PttController(on_text=texts2.append, transcribe=lambda a: "", recorder=rec2, kb=FakeKb())
    c2.start(); c2.kb.down = {"ctrl", "shift"}; c2.on_press(); c2.on_release(); c2.wait_idle(2.0)
    assert texts2 == []
    st = ptt.status_text(False, "")
    assert "VANI_PTT_HOTKEY" in st and "Barge-in" in st and "ON" in ptt.status_text(True, "ctrl+shift+space")
    app_src = Path("vani/app.py").read_text(encoding="utf-8")
    assert "VANI_PTT_HOTKEY" in app_src and "PttController(" in app_src and "ptt_ctrl.stop()" in app_src

    # voice onboarding: guided two samples → voiceprint.enroll
    enrolled = []
    monkeypatch.setattr(voiceprint := __import__("vani.voiceprint", fromlist=["x"]), "enroll", lambda samples: (enrolled.append(samples) or {"enrolled": True, "samples": len(samples)}))
    caps = iter([np.ones(100, dtype=np.float32) * 0.1, np.ones(120, dtype=np.float32) * 0.2])
    said = []
    res = voice_onboard.enroll_with(lambda sec: next(caps), announce=said.append)
    assert res["ok"] and res["samples"] == 2 and len(enrolled) == 1 and len(enrolled[0]) == 2
    assert any("Sample 1/2" in s for s in said) and "Voice onboarding complete" in res["message"]
    bad = voice_onboard.enroll_with(lambda sec: None)
    assert bad["ok"] is False and "aawaz nahi mili" in bad["error"]
    assert quick.parse("apni aawaz sikhao") == ("voice_enroll", None)


# ---------------- Phase 3: receipts upgrade + meeting reminders ----------------
def test_receipts_category_gstin_summary_and_quick(monkeypatch, tmp_path):
    monkeypatch.setattr(receipts, "data_dir", lambda: tmp_path)
    bill = tmp_path / "bill.png"; bill.write_bytes(b"x")
    med = ("SHARMA MEDICAL STORE\nGSTIN 22AAAAA0000A1Z5\nDate: 25/12/2026\nInvoice No 1234\n"
           "Paracetamol 2 x 50.00  100.00\nGrand Total  INR 250.00\nThank you")
    cafe = "Blue Tokai Coffee Cafe\nDate: 24/12/2026\nCold Brew 200.00\nTotal Rs. 200.00"
    from vani import vision
    monkeypatch.setattr(vision, "ocr_image", lambda p: {"text": med if "med" in str(p) or True else ""})
    r1 = receipts.add_receipt(str(bill), ocr_fn=lambda p: {"text": med})
    assert r1["ok"] and r1["category"] == "Health" and r1["gstin"] == "22AAAAA0000A1Z5" and r1["month"] == "2026-12"
    r2 = receipts.add_receipt(str(bill), ocr_fn=lambda p: {"text": cafe})
    assert r2["ok"] and r2["category"] == "Food" and r2["gstin"] == "" and r2["rows"] == 2
    rows = receipts.list_receipts()
    assert rows[0]["Category"] == "Health" and rows[1]["Category"] == "Food" and rows[0]["GSTIN"] == "22AAAAA0000A1Z5"
    assert receipts.category_for("Uber India", "trip") == "Travel" and receipts.category_for("Jio recharge", "") == "Bills"
    sm = receipts.summarize()
    assert sm["count"] == 2 and sm["categories"]["Health INR"] == 250.0 and sm["categories"]["Food INR"] == 200.0
    assert sm["months"]["2026-12 INR"] == 450.0
    stext = receipts.summary_text()
    assert "Receipts summary (2 rows)" in stext and "Health INR = 250.00" in stext
    from openpyxl import load_workbook
    wb = load_workbook(tmp_path / "receipts.xlsx")
    assert "Summary" in wb.sheetnames and wb["Receipts"]["E1"].value == "Category" and wb["Receipts"]["F1"].value == "GSTIN"
    assert quick.parse("receipts summary") == ("receipts", ("summary", None, None))
    assert "Receipts summary (2 rows)" in quick.run(("receipts", ("summary", None, None)), None)


def test_meeting_parse_due_actions_to_reminders_and_quick(monkeypatch, tmp_path):
    now = datetime(2026, 12, 25, 12, 0)  # Friday noon
    def due_of(text):
        return datetime.fromtimestamp(meeting.parse_due(text, now=now))
    assert due_of("kal subah 9 baje report bhejna hai") == datetime(2026, 12, 26, 9, 0)
    assert due_of("aaj shaam 6 baje call karna hai") == datetime(2026, 12, 25, 18, 0)
    assert due_of("by friday 5 pm submit karo") == datetime(2026, 12, 25, 17, 0)
    assert due_of("parso 10:30 am meeting") == datetime(2026, 12, 27, 10, 30)
    assert due_of("sunday 11 am") == datetime(2026, 12, 27, 11, 0)
    assert due_of("no time words") == datetime(2026, 12, 26, 9, 0)
    notes = tmp_path / "meetings"; notes.mkdir()
    (notes / "meeting-20261225-1000.md").write_text(
        "# Notes\n- [ ] Kal subah 9 baje report bhejna hai\n- **00:10** Action: aaj shaam 6 baje client ko call karna hai\n- Normal chat line\n",
        encoding="utf-8")
    added = []
    res = meeting.actions_to_reminders(notes_dir=str(notes), add_fn=lambda text, due: (added.append((text, due)) or {"id": len(added)}), now=now)
    assert res["ok"] and len(res["reminders"]) == 2 and len(added) == 2
    assert added[0][0].startswith("Meeting action: Kal subah 9 baje") and abs(added[0][1] - datetime(2026, 12, 26, 9, 0).timestamp()) < 1
    assert abs(added[1][1] - datetime(2026, 12, 25, 18, 0).timestamp()) < 1
    assert quick.parse("meeting action items se reminders banao") == ("meeting_reminders", None)
    assert quick.parse("meeting action items nikaalo") == ("meeting_actions", None)
    monkeypatch.setattr(meeting, "actions_to_reminders", lambda *a, **k: res)
    out = quick.run(("meeting_reminders", None), None)
    assert "2 reminder(s) set" in out and "26 Dec 09:00" in out and "report bhejna" in out


# ---------------- Phase 4/5: secure files, mesh guide, arena copilot, docops extras, patch loop, activity stats ----------------
def test_secure_store_files_passphrase_and_quick(tmp_path, monkeypatch):
    monkeypatch.setattr(secure_store, "KEY_FILE", tmp_path / "local.key")
    monkeypatch.delenv("VANI_LOCAL_PASSPHRASE", raising=False)
    blob = secure_store.encrypt_bytes(b"secret data 123")
    assert blob.startswith(secure_store.MAGIC) and b"secret data" not in blob
    assert secure_store.decrypt_bytes(blob) == b"secret data 123"
    blob2 = secure_store.encrypt_bytes(b"hello", passphrase="kite-pass")
    assert secure_store.decrypt_bytes(blob2, passphrase="kite-pass") == b"hello"
    with pytest.raises(ValueError):
        secure_store.decrypt_bytes(blob2, passphrase="wrong")
    with pytest.raises(ValueError):
        secure_store.decrypt_bytes(b"not encrypted at all")
    # passphrase via env
    monkeypatch.setenv("VANI_LOCAL_PASSPHRASE", "kite-pass")
    assert secure_store.decrypt_bytes(blob2) == b"hello"
    monkeypatch.delenv("VANI_LOCAL_PASSPHRASE", raising=False)
    f = tmp_path / "notes.txt"; f.write_text("mera data", encoding="utf-8")
    enc = secure_store.encrypt_path(str(f))
    assert enc["ok"] and enc["mode"] == "device-key" and Path(enc["path"]).name == "notes.txt.enc" and f.is_file()
    assert secure_store.is_encrypted(enc["path"]) and not secure_store.is_encrypted(f)
    r2 = secure_store.encrypt_path(enc["path"])
    assert r2["ok"] is False and "pehle se encrypted" in r2["error"]
    dec = secure_store.decrypt_path(enc["path"], out_path=tmp_path / "copy.txt")
    assert dec["ok"] and Path(dec["path"]).read_text(encoding="utf-8") == "mera data"
    dec2 = secure_store.decrypt_path(enc["path"])
    assert dec2["ok"] is False and "Output pehle se hai" in dec2["error"]  # notes.txt exists
    enc2 = secure_store.encrypt_path(str(f), remove_original=True)
    assert enc2["ok"] and enc2["removed_original"] and not f.exists()
    dec3 = secure_store.decrypt_path(enc2["path"])
    assert dec3["ok"] and f.read_text(encoding="utf-8") == "mera data"
    assert secure_store.decrypt_path(str(f))["ok"] is False
    assert quick.parse('encrypt file "C:\\x\\a.pdf"') == ("securefile", ("encrypt", r"C:\x\a.pdf", None))
    assert quick.parse("decrypt file notes.txt.enc") == ("securefile", ("decrypt", "notes.txt.enc", None))
    assert "device key" in secure_store.summary().lower()


def test_meshvpn_guided_setup_status_and_quick(monkeypatch):
    monkeypatch.setattr(meshvpn, "detect", lambda: {"tailscale": {"installed": False, "ips": [], "online": False},
                                                     "zerotier": {"installed": False, "ips": []}, "recommended": ""})
    monkeypatch.setattr(meshvpn, "urls", lambda port=47830: [])
    s0 = meshvpn.status(47830)
    assert s0["any_installed"] is False and s0["urls"] == [] and s0["guide"]["links"]["tailscale"].startswith("https://tailscale.com")
    g = s0["guide"]
    assert len(g["steps"]) >= 5 and any("same account" in x or "SAME account" in x for x in g["steps"]) and "VPN on" in g["vpn_only_tip"]
    txt = meshvpn.summary()
    assert "Mesh VPN detect nahi hua" in txt and "tailscale.com/download" in txt and "Jio" not in txt
    monkeypatch.setattr(meshvpn, "detect", lambda: {"tailscale": {"installed": True, "ips": ["100.64.0.5"], "online": True},
                                                     "zerotier": {"installed": False, "ips": []}, "recommended": "tailscale"})
    monkeypatch.setattr(meshvpn, "urls", lambda port=47830: [{"provider": "tailscale", "url": f"http://100.64.0.5:{port}/"}])
    s1 = meshvpn.status()
    assert s1["any_installed"] and s1["urls"][0]["url"] == "http://100.64.0.5:47830/"
    assert "http://100.64.0.5:47830/" in meshvpn.summary()
    assert quick.parse("mesh vpn") == ("meshvpn", None)


def test_arena_manual_copilot_and_docops_extras_and_patch_loop(monkeypatch, tmp_path):
    captured = {}
    res = arena_copilot.prepare("climate finance 2026", files=["report.pdf", "notes.docx"],
                               copy_fn=lambda t: (captured.setdefault("q", t) and True))
    assert res["ok"] and res["copied"] is True and "climate finance 2026" in res["query"]
    assert "report.pdf, notes.docx" in res["query"] and "downloadable document" in res["query"]
    assert res["guide_path"] and Path(res["guide_path"]).is_file()
    body = Path(res["guide_path"]).read_text(encoding="utf-8")
    assert "MANUAL" in body.upper() and "lmarena.ai" in body and "Downloads\\DeepPhone" in body and "koi auto" not in body.lower()
    assert "MANUAL only" in res["text"] and "submit" in res["text"].lower() and "koi auto upload/submit nahi" in res["text"]
    r2 = arena_copilot.prepare("topic", copy=False, copy_fn=lambda t: False)
    assert r2["ok"] and r2["copied"] is False and "copy nahi hua" in r2["text"]
    assert arena_copilot.prepare("  ")[0] if isinstance(arena_copilot.prepare("  "), tuple) else arena_copilot.prepare("  ")["ok"] is False
    src = Path("vani/arena_copilot.py").read_text(encoding="utf-8")
    assert "playwright" not in src.lower() and "requests" not in src.lower() and "click(" not in src
    assert quick.parse("arena copilot climate finance 2026") == ("arena_copilot", "climate finance 2026")
    monkeypatch.setattr(arena_copilot, "prepare", lambda topic, **k: {"ok": True, "text": "Arena guided copilot (MANUAL only) ✓"})
    assert "MANUAL only" in quick.run(("arena_copilot", ("x",)), None)

    # docops: images → PDF, compress PDF, OCR PDF (injectable OCR), quick parsers
    from PIL import Image, ImageDraw
    from reportlab.pdfgen import canvas as rl_canvas
    img1 = tmp_path / "a.png"; img2 = tmp_path / "b.jpg"
    for i, p in enumerate((img1, img2), 1):
        im = Image.new("RGB", (400, 300), "white"); ImageDraw.Draw(im).text((20, 20), f"PAGE {i}", fill="black"); im.save(p)
    ip = docops.images_to_pdf([img1, img2], tmp_path / "imgs.pdf")
    assert ip["ok"] and ip["images"] == 2 and ip["size"] > 500
    from pypdf import PdfReader
    assert len(PdfReader(str(tmp_path / "imgs.pdf")).pages) == 2 and len(PdfReader(ip["path"]).pages) == 2
    cp = docops.compress_pdf(str(tmp_path / "imgs.pdf"))
    assert cp["ok"] and cp["pages"] == 2 and Path(cp["path"]).is_file() and cp["before"] > 0 and cp["after"] > 0
    seen_imgs = []
    def fake_ocr(p):
        seen_imgs.append(Path(p).name)
        return {"text": f"recognized page {len(seen_imgs)}"}
    oc = docops.ocr_pdf(ip["path"], ocr_fn=fake_ocr)
    assert oc["ok"] and oc["pages"] == 2 and oc["ocr_pages"] == 2 and len(seen_imgs) == 2
    txt = Path(oc["path"]).read_text(encoding="utf-8")
    assert "## Page 1" in txt and "recognized page 1" in txt and "## Page 2" in txt and "recognized page 2" in txt
    assert quick.parse(f'compress pdf "{ip["path"]}"') == ("docops", ("compress", ip["path"], None))
    q2 = quick.parse(f'images to pdf "{img1}", "{img2}"')
    assert q2[0] == "docops" and q2[1][0] == "images2pdf" and q2[1][1] == [str(img1), str(img2)]
    assert quick.parse(f'ocr pdf "{ip["path"]}"') == ("docops", ("ocrpdf", ip["path"], None))
    assert "Images → PDF: 2 image(s)" in quick.run(q2, None)
    assert "PDF compressed" in docops.run("compress", ip["path"])
    assert "OCR PDF: 2/2 page(s)" in docops.run("ocrpdf", ip["path"])

    # codepair loop helper: fails → reverts (simulated), next candidate passes
    seq = iter([{"ok": False, "applied": True, "reverted": True, "message": "tests failed"},
                {"ok": True, "applied": True, "reverted": False, "message": "tests pass"}])
    seen_p = []
    monkeypatch.setattr(codepair, "apply_patch_and_test", lambda patch, root=None, timeout=120.0, test_cmd=None: (seen_p.append(patch) or next(seq)))
    attempts = []
    loop = codepair.loop_patch_and_test(["p1", "p2", "p3"], root=tmp_path, on_attempt=lambda i, r: attempts.append((i, r["ok"])))
    assert loop["ok"] and loop["attempts"] == 2 and seen_p == ["p1", "p2"] and attempts == [(1, False), (2, True)]
    assert loop["tried"][0]["reverted"] is True and loop["tried"][1]["ok"] is True
    assert codepair.loop_patch_and_test([])["ok"] is False
    monkeypatch.setattr(codepair, "apply_patch_and_test", lambda patch, root=None, timeout=120.0, test_cmd=None: {"ok": False, "applied": True, "reverted": True})
    bad = codepair.loop_patch_and_test(["x", "y"])
    assert bad["ok"] is False and bad["attempts"] == 2 and "pass nahi" in bad["error"]


def test_activity_stats_local_only_cache_and_quick(monkeypatch, tmp_path):
    flows = tmp_path / "flows"; flows.mkdir()
    now = 1_800_000_000.0
    def wf(name, obj, mtime):
        p = flows / name; p.write_text(json.dumps(obj), encoding="utf-8"); os.utime(p, (mtime, mtime))
    wf("flow-1.json", {"id": "flow-1", "recipe_id": "auto_research_document", "status": "completed", "created_at": now - 3600,
                       "title": "climate finance 2026", "outputs": {"docx": "a.docx", "pdf": "a.pdf", "xlsx": "a.xlsx", "onepager": "a-one.pdf", "phone_files": ["a.docx", "a.pdf"]}}, now - 3600)
    wf("flow-2.json", {"id": "flow-2", "recipe_id": "esg_report", "status": "failed", "created": now - 7200, "title": "bad flow",
                       "outputs": {}}, now - 7200)
    wf("flow-old.json", {"id": "flow-old", "recipe_id": "auto_research_document", "status": "completed", "created_at": now - 10 * 86400,
                         "outputs": {"docx": "old.docx"}}, now - 10 * 86400)
    monkeypatch.setattr(rs, "list_schedules", lambda: [{"id": 1, "enabled": True, "run_count": 3}, {"id": 2, "enabled": False, "run_count": 0}])
    monkeypatch.setattr(receipts, "list_receipts", lambda: [{"Vendor": "x"}])
    s = activity_stats.stats(now=now, flows_dir=flows)
    assert s["flows"] == 2 and s["completed"] == 1 and s["failed"] == 1 and s["research_runs"] == 1
    assert s["docs"] == 4 and s["phone_files"] == 2 and s["schedules"] == 2 and s["schedules_enabled"] == 1 and s["scheduled_runs"] == 3
    assert s["receipts"] == 1 and s["recent_errors"] and "flow-2" in s["recent_errors"][0]["id"]
    txt = activity_stats.text(now=now, flows_dir=flows)
    assert "Deep activity (last 7 days, local-only stats)" in txt and "1 completed, 1 failed" in txt and "research_runs: 1" in txt.replace("Auto Research runs", "research_runs")
    assert quick.parse("deep stats") == ("activity_stats", None)
    assert quick.parse("hafte ka report") == ("activity_stats", None)
    monkeypatch.setattr(activity_stats, "text", lambda: "Deep activity ✓")
    assert quick.run(("activity_stats", None), None) == "Deep activity ✓"


# ---------------- Portal API + UI markers + version/env/docs ----------------
def test_portal_046_devices_task_mesh_ui_and_api(monkeypatch, tmp_path, env_sandbox):
    from vani import dashboard, live, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(devices, "FILE", tmp_path / "devices.json")
    devices.reset_for_tests(tmp_path / "devices.json")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    live.stop(); phone.stop(); live._STATE["token"] = ""

    installed = {"on": False}

    def _sch(args, timeout=25.0):
        if args[0] == "/Create":
            installed["on"] = True
            return 0, "SUCCESS: The scheduled task was created.", ""
        if args[0] == "/Delete":
            installed["on"] = False
            return 0, "SUCCESS", ""
        if installed["on"]:
            return 0, "TaskName: DeepAutoResearchSchedules\nStatus: Ready", ""
        return 1, "", "ERROR: cannot find"

    monkeypatch.setattr(taskrunner, "_run_schtasks", _sch)
    devices.touch("dev-ui-1234", "realme GT 7", "192.168.1.50")
    live.start(port=0); base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        d = json.loads(raw)
        assert st == 200 and d["version"] == "0.49.0" and d["portal"] == "portal-v30"
        assert "phone_devices" in d and d["phone_devices"]["count"] == 1 and d["phone_devices"]["devices"][0]["name"] == "realme GT 7"
        assert "activity" in d and "flows" in d["activity"]
        assert "mesh_vpn" in d and d["mesh_vpn"]["guide"]["links"]["tailscale"].startswith("https://")
        st, raw = _http(base, "/api/portal/phone-devices", "POST", {"action": "list"})
        assert st == 200 and json.loads(raw)["devices"]["devices"][0]["id"] == "dev-ui-1234"
        st, raw = _http(base, "/api/portal/phone-devices", "POST", {"action": "revoke", "id": "dev-ui-1234"})
        j = json.loads(raw); assert st == 200 and j["ok"] and j["devices"]["revoked"] == 1 and "revoke" in j["message"]
        assert devices.is_revoked("dev-ui-1234")
        st, raw = _http(base, "/api/portal/phone-devices", "POST", {"action": "restore", "id": "dev-ui-1234"})
        assert st == 200 and json.loads(raw)["devices"]["revoked"] == 0
        st, raw = _http(base, "/api/portal/phone-devices", "POST", {"action": "remove", "id": "dev-ui-1234"})
        assert st == 200 and json.loads(raw)["devices"]["count"] == 0
        st, raw = _http(base, "/api/portal/phone-devices", "POST", {"action": "revoke", "id": "nope"})
        assert st == 400 and json.loads(raw)["ok"] is False
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "task_status"})
        j = json.loads(raw); assert st == 200 and j["ok"] and j["task"]["status"]["installed"] is False and "Task Scheduler" in j["message"]
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "install_task"})
        j = json.loads(raw); assert st == 200 and j["ok"] and j["task"]["status"]["installed"] is True and "install" in j["message"]
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "remove_task"})
        assert st == 200 and json.loads(raw)["ok"] and "hata" in json.loads(raw)["message"]
        st, html = _http(base, "/")
        for marker in ('id="meshVpnBox"', 'id="phoneDevicesBox"', 'id="rsTaskInstall"', 'id="rsTaskStatus"', 'id="rsTaskInfo"',
                       "anywhere access without Cloudflare"):
            assert marker in html, marker
        st, sw = _http(base, "/sw.js")
        assert "deep-portal-v30" in sw and "deep-portal-v26" not in sw
    finally:
        live.stop()


def test_version_046_markers_env_and_docs():
    import vani
    from vani import providers
    assert vani.__version__ == "0.49.0" and providers.VERSION == "0.49.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.49.0"
    assert '#define AppVersion "0.49.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    for marker in ("VANI_PTT_HOTKEY", "VANI_TTS", "VANI_PIPER_BIN", "VANI_PIPER_VOICE", "VANI_LOCAL_PASSPHRASE",
                   "VANI_RESEARCH_SCHEDULER", "VANI_QUIET_HOURS"):
        assert marker in env_ex, marker
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ("portal-v30", "deep-portal-v30", "phone_devices", "meshVpnBox", "phoneDevicesBox", "activity_stats",
                   "install_task", "remove_task", "task_status"):
        assert marker in live_src, marker
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.49.0", "Realme GT 7", "cutout", "24×7", "push-to-talk", "Piper", "OpenAlex", "Fact-Check",
                   "Task Scheduler", "App lock", "Arena", "encrypt file", "Deep stats"):
        assert marker.lower() in readme.lower(), marker
