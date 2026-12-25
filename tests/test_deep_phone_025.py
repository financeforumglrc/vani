"""0.25.0 full-screen remote display: phone full-screen mode fills the display with the laptop screen and keeps
full touch/keyboard control (CSS + Fullscreen API + Android immersive bridge), updated APK 0.25.0 metadata."""
from __future__ import annotations

import inspect
import json
import urllib.request
import zipfile
from pathlib import Path

from vani import phone


def test_phone_fullscreen_page_markers_and_apk_ping(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "Queued")
    base = f"http://127.0.0.1:{info['port']}"
    try:
        st, raw = 0, b""
        with urllib.request.urlopen(base + "/", timeout=8) as r:
            st, raw = r.status, r.read()
        html = raw.decode("utf-8")
        assert st == 200 and "Deep Phone" in html
        for marker in ('id="fsBtn"', ">Full screen</button>", 'id="fsBar"', 'id="fsExit"', 'id="fsKb"',
                       'id="fsRight"', 'id="fsUp"', 'id="fsDown"', 'id="fsEnter"', 'id="fsBack"', 'id="fsMode"',
                       'id="fsQuality"', 'id="fsKbBar"', 'id="fsKbInput"', 'id="fsKbSend"', 'id="fsKbSendEnter"',
                       'id="fsKbHide"', 'id="fsRotateHint"', "body.fs-mode", "#remoteSec{position:fixed",
                       "#remoteScreen{width:auto!important", "function enterFullscreen()", "function exitFullscreen(",
                       "requestFullscreen()", "screen.orientation.lock('landscape')", "navigator.wakeLock.request('screen')",
                       "DeepApp.setFullscreen", "window.__exitFullscreen", "function fsSendKb(", "fullscreenchange",
                       "Behtar view ke liye phone landscape me ghumao", "fsKbInput", "function setFsButtons()"):
            assert marker in html, marker
        with urllib.request.urlopen(base + "/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk"] is True and pj["apk_version"] == "0.36.0" and pj["apk_code"] == "23"
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16] and pj["apk_size"] == phone.apk_meta()["size"]
    finally:
        phone.stop()


def test_fullscreen_apk_metadata_dex_and_android_immersive_source():
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.36.0" and meta["versionCode"] == "23"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.36.0"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"setFullscreen", b"applyImmersive", b"__exitFullscreen", b"startVoice", b"appVersion"):
            assert needle in dex, needle
    src = Path("android/app/src/main/java/com/deep/phone/MainActivity.java").read_text(encoding="utf-8")
    for marker in ("void setFullscreen(final boolean on)", "private void applyImmersive(boolean on)",
                   "View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY", "SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION",
                   "setDecorFitsSystemWindows(false)", "setDecorFitsSystemWindows(true)", "jsFullscreen = false",
                   "onWindowFocusChanged", "window.__exitFullscreen", "public void setFullscreen(final boolean on)"):
        assert marker in src, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.36.0"' in build and 'VERSION_CODE = "23"' in build
