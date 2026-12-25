"""0.46.0 — Phone Live Watch: phone streams its screen to the PC (ScreenStreamer + /api/phone/screen*), PC keeps
watching when the user asks ("phone ki screen dekhta raho") until stopped, live viewer card on the dashboard Phone tab
(portal-v27) with auto-switch, phone voice/quick-panel/Agent-tab start-stop, APK 0.35.0 (code 11)."""
from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from vani import commands, conversation, dashboard, features, live, phone, providers, quick, vault
import vani

JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 220 + b"\xff\xd9"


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
    live._STATE["last_client"] = 0.0
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    phone._screen_reset()
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
                         remote_only_state=None)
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


def test_version_034_and_apk_030_metadata():
    assert vani.__version__ == "0.46.0" and providers.VERSION == "0.46.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.46.0"
    assert '#define AppVersion "0.46.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.35.0" and meta["versionCode"] == "22"
    assert meta["size"] == apk.stat().st_size == 509227 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.35.0" and phone.apk_meta()["versionCode"] == "22"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"ScreenStreamer", b"deep-screen-stream", b"onServiceReady", b"localStart", b"localStop",
                       b"/api/phone/screen/poll", b"/api/phone/screen/state", b"/api/phone/screen",
                       b"screenStreamOn", b"screenStreamOff", b"screenStreamStatus", b"P_WATCH_SCREEN",
                       b"P_UNWATCH_SCREEN", b"screen stream ON (local)", b"screen stream OFF (local)",
                       b"Phone screen stream ON", b"Phone screen stream OFF",
                       b"Phone screen PC par live ja rahi hai", b"stopPending"):
            assert needle in dex, needle
    assert len(features.FEATURES) == 54


def test_screen_streamer_java_and_bridge_sources():
    d = Path("android/app/src/main/java/com/deep/phone")
    ss = (d / "ScreenStreamer.java").read_text(encoding="utf-8")
    for marker in ("final class ScreenStreamer", "static void onServiceReady(Context ctx)",
                   "static void onServiceLost()", "static boolean localStart(Context ctx)",
                   "static void localStop(Context ctx)", "IDLE_POLL_MS = 2000", "screenshotJpeg(width, quality)",
                   "Base64.NO_WRAP", "/api/phone/screen/poll", "/api/phone/screen/state", "/api/phone/screen\"",
                   "PowerManager", "isInteractive()", "body.put(\"local\", true)", "stopStreaming(ctx, true)",
                   "stopStreaming(ctx, false)", "deep-screen-stream", "toast(", "Phone screen PC par live ja rahi hai"):
        assert marker in ss, marker
    svc = (d / "DeepAgentService.java").read_text(encoding="utf-8")
    assert "ScreenStreamer.onServiceReady(getApplicationContext());" in svc
    assert "ScreenStreamer.onServiceLost();" in svc
    ma = (d / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("public String screenStreamOn()", "public String screenStreamOff()",
                   "public String screenStreamStatus()", "ScreenStreamer.localStart(", "ScreenStreamer.localStop("):
        assert marker in ma, marker
    ov = (d / "AgentOverlay.java").read_text(encoding="utf-8")
    for marker in ("Phone screen stream ON (PC live)", "Phone screen stream OFF", "ScreenStreamer.localStart(appCtx)",
                   "ScreenStreamer.localStop(appCtx)"):
        assert marker in ov, marker
    ar = (d / "AgentRunner.java").read_text(encoding="utf-8")
    for marker in ('o.put("streaming", ScreenStreamer.isStreaming());', 'o.put("stream", ScreenStreamer.status());',
                   '"watch".equals(t)', '"unwatch".equals(t)', "screen stream ON (local)", "screen stream OFF (local)"):
        assert marker in ar, marker
    lb = (d / "LocalBrain.java").read_text(encoding="utf-8")
    for marker in ("P_WATCH_SCREEN", "P_UNWATCH_SCREEN", 'new Step("watch"', 'new Step("unwatch"',
                   "dekh(?:ta|te|ti)?\\\\s+rah[eo]?", "band|stop|off"):
        assert marker in lb, marker


def test_phone_screen_state_functions(iso):
    phone._screen_reset()
    st = phone.screen_watch_status()
    assert st["watch"] is False and st["streaming"] is False and st["has_frame"] is False and st["fresh"] is False
    on = phone.screen_watch_on("pc_voice")
    assert on["watch"] is True and on["source"] == "pc_voice" and on["open_seq"] == 1 and on["frames"] == 0
    off = phone.screen_watch_off()
    assert off["watch"] is False and off["streaming"] is False
    on2 = phone.screen_watch_on("dashboard")
    assert on2["open_seq"] == 2
    phone._screen_reset()


def test_phone_server_screen_endpoints_flow(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    phone._screen_reset()
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    base = f"http://127.0.0.1:{info['port']}"
    tok = phone.token()
    try:
        # poll without token → 401; with token → watch false + stream params
        assert _http(base, "/api/phone/screen/poll", "POST", {})[0] == 401
        st, raw, _ = _http(base, "/api/phone/screen/poll", "POST", {}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["watch"] is False and j["interval_ms"] == 1000 and j["width"] == 480
        assert j["quality"] == 50
        assert phone.screen_watch_status()["listening"] is True
        # PC asks to watch → phone poll sees watch true
        phone.screen_watch_on("pc_voice")
        st, raw, _ = _http(base, "/api/phone/screen/poll", "POST", {}, token=tok)
        j = json.loads(raw)
        assert j["watch"] is True and j["open_seq"] == 1
        # bad frames rejected
        assert _http(base, "/api/phone/screen", "POST", {"jpeg_b64": "!!!not-base64!!!"}, token=tok)[0] == 400
        assert _http(base, "/api/phone/screen", "POST", {"jpeg_b64": base64.b64encode(b"hello" * 40).decode()},
                     token=tok)[0] == 400
        # good frame stored, status fresh
        b64 = base64.b64encode(JPEG).decode()
        st, raw, _ = _http(base, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 7, "frames": 1}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["watch"] is True and j["seq"] == 7 and j["interval_ms"] == 1000
        s = phone.screen_watch_status()
        assert s["frames"] == 1 and s["seq"] == 7 and s["fresh"] is True and s["has_frame"] is True and s["age_ms"] >= 0
        assert s["streaming"] is True
        # frame download requires token, returns exact bytes + meta header
        assert _http(base, "/api/phone/screen/frame.jpg")[0] == 401
        st, raw, hdr = _http(base, "/api/phone/screen/frame.jpg", token=tok)
        assert st == 200 and raw == JPEG and hdr.get("Content-Type", "").startswith("image/jpeg")
        meta = json.loads(hdr["X-Deep-Phone-Screen"])
        assert meta["watch"] is True and meta["frames"] == 1 and meta["seq"] == 7
        # second frame
        _http(base, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 8}, token=tok)
        assert phone.screen_watch_status()["frames"] == 2
        # /api/state exposes screen_watch summary
        st, raw, _ = _http(base, "/api/state", token=tok)
        sw = json.loads(raw)["screen_watch"]
        assert sw["watch"] is True and sw["frames"] == 2
        # PC stop via phone state event → watch false; in-flight frame (no local flag) is refused, not stored
        st, raw, _ = _http(base, "/api/phone/screen/state", "POST", {"stop": True, "streaming": False}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["watch"] is False and j["streaming"] is False
        st, raw, _ = _http(base, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 9}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["watch"] is False and j.get("stopped") is True
        s = phone.screen_watch_status()
        assert s["watch"] is False and s["frames"] == 2 and s["seq"] == 8
        # phone-initiated start (local=true first frame) auto-enables watch + bumps open_seq
        st, raw, _ = _http(base, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 1, "local": True}, token=tok)
        j = json.loads(raw)
        s = phone.screen_watch_status()
        assert j["watch"] is True and s["watch"] is True and s["source"] == "phone" and s["open_seq"] == 2
        assert s["frames"] == 1 and s["seq"] == 1
        # phone state local start also enables watch when it was off
        _http(base, "/api/phone/screen/state", "POST", {"stop": True}, token=tok)
        st, raw, _ = _http(base, "/api/phone/screen/state", "POST", {"streaming": True, "local": True,
                                                                     "device": "Pixel Test"}, token=tok)
        j = json.loads(raw)
        assert j["watch"] is True and j["source"] == "phone" and j["open_seq"] == 3 and j["device"] == "Pixel Test"
    finally:
        phone.stop()
        phone._screen_reset()


def test_phone_run_watch_commands_and_quick_parse(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    phone._screen_reset()
    opened = []
    monkeypatch.setattr(phone, "_open_watch_viewer", lambda st=None: opened.append(st) or True)
    msg = phone.run("watch", None, None)
    assert "phone ki screen live dekh raha hoon" in msg and "dekhna band karo" in msg and "0.30.0+" in msg
    assert opened and opened[-1]["watch"] is True
    msg2 = phone.run("watch", None, None)
    assert "phone ki screen live dekh raha hoon" in msg2 and opened[-1]["open_seq"] == 2
    st = phone.run("watch_status", None, None)
    assert "watch ON" in st and "connected nahi" in st
    assert "band" in phone.run("watch_off", None, None).lower()
    assert "watch OFF" in phone.run("watch_status", None, None)
    # listening phone message (fresh poll)
    phone.screen_watch_on("pc_voice")
    phone._SCREEN["last_poll"] = __import__("time").time()
    assert "connect hote hi frames" in phone.run("watch", None, None)
    phone._screen_reset()

    expect_watch = ["phone ki screen dekhta raho", "phone ki screen dekhta rahe", "phone ki screen dekhte raho",
                    "phone ki screen dekho", "phone screen dekho", "phone screen live karo",
                    "phone ki screen live karo", "phone screen stream karo", "phone ki screen stream karo",
                    "phone ki screen dikhao", "pc ko phone ki screen dikhao", "phone ki screen pc par bhejo",
                    "phone screen share karo", "screen live karo", "phone screen stream karo jab main bolu"]
    for s in expect_watch:
        assert quick.parse(s) == ("phone", ("watch", None, None)), s
    for s in ["phone ki screen dekhna band karo", "phone screen band karo", "phone screen stream band karo",
              "phone screen stop karo", "screen dekhna band karo", "phone screen off karo"]:
        assert quick.parse(s) == ("phone", ("watch_off", None, None)), s
    for s in ["phone screen status", "phone screen watch status", "phone ki screen status",
              "phone ki screen on hai kya", "kya phone ki screen dekh rahe ho"]:
        assert quick.parse(s) == ("phone", ("watch_status", None, None)), s
    # old phone commands untouched
    assert quick.parse("phone link") == ("phone", ("link", None, None))
    assert quick.parse("phone status") == ("phone", ("status", None, None))
    assert commands.parse("open live dashboard") == ("liveboard", ("open", None, None))
    # LLM fallback tool + dispatcher present
    names = [t["name"] for grp in conversation.TOOLS for t in grp["functionDeclarations"]]
    assert "phone_screen_watch" in names
    assert "phone_screen_watch" in Path("vani/app.py").read_text(encoding="utf-8")


def test_live_portal_phone_screen_watch_end_to_end(iso):
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    live._STATE["last_client"] = 0.0
    phone._STATE["token"] = ""
    phone._screen_reset()
    pinfo = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    linfo = live.start(host="127.0.0.1", port=0)
    pbase = f"http://127.0.0.1:{pinfo['port']}"
    lbase = f"http://127.0.0.1:{linfo['port']}"
    tok = phone.token()
    try:
        st, raw, _ = _http(lbase, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.46.0" and data["portal"] == "portal-v27"
        sw = data["remote"]["phone"]["screen_watch"]
        assert sw["watch"] is False and sw["frames"] == 0 and sw["open_seq"] == 0
        assert live._STATE.get("last_client", 0) > 0
        # HTML + SW markers
        st, raw, _ = _http(lbase, "/sw.js")
        assert st == 200 and "deep-portal-v27" in raw.decode() and "deep-portal-v18" not in raw.decode()
        html = _http(lbase, "/")[1].decode("utf-8")
        for marker in ('id="psCard"', 'id="psPill"', 'id="psInfo"', 'id="psStart"', 'id="psStop"', 'id="psLive"',
                       'id="psEmpty"', "Phone screen — live watch", "function psMeta(", "async function psAction(",
                       "async function psTick(", "/api/portal/phone-screen", "/api/portal/phone-screen.jpg",
                       "q0.get('phonewatch')", "PSW.seen", "psAction('start')", "psAction('stop')",
                       "setInterval(()=>psTick(),800)", "setInterval(()=>refresh(),6000)"):
            assert marker in html, marker
        # POST start via portal → watch on; snapshot reflects; frame endpoint 204 before frames
        st, raw, _ = _http(lbase, "/api/portal/phone-screen", "POST", {"action": "start"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["screen_watch"]["watch"] is True and "ON" in j["message"]
        snap = json.loads(_http(lbase, "/api/portal")[1])
        sw = snap["remote"]["phone"]["screen_watch"]
        assert sw["watch"] is True and sw["open_seq"] == 1 and sw["source"] == "dashboard"
        st, raw, hdr = _http(lbase, "/api/portal/phone-screen.jpg")
        assert st == 204 and json.loads(hdr["X-Deep-Phone-Screen"])["watch"] is True
        # phone poll sees watch true; phone posts a frame → portal image endpoint serves the JPEG + meta
        jp = json.loads(_http(pbase, "/api/phone/screen/poll", "POST", {}, token=tok)[1])
        assert jp["watch"] is True and jp["open_seq"] == 1
        b64 = base64.b64encode(JPEG).decode()
        jf = json.loads(_http(pbase, "/api/phone/screen", "POST", {"jpeg_b64": b64, "seq": 3, "local": False,
                                                                   "device": "E2E Phone"}, token=tok)[1])
        assert jf["ok"] and jf["watch"] is True
        st, raw, hdr = _http(lbase, "/api/portal/phone-screen.jpg")
        assert st == 200 and raw == JPEG and hdr.get("Content-Type", "").startswith("image/jpeg")
        meta = json.loads(hdr["X-Deep-Phone-Screen"])
        assert meta["watch"] is True and meta["frames"] == 1 and meta["fresh"] is True and meta["seq"] == 3
        snap = json.loads(_http(lbase, "/api/portal")[1])
        assert snap["remote"]["phone"]["screen_watch"]["frames"] == 1
        assert snap["remote"]["phone"]["screen_watch"]["device"] == "E2E Phone"
        # POST stop → watch off, frame endpoint 204 again, audit recorded
        st, raw, _ = _http(lbase, "/api/portal/phone-screen", "POST", {"action": "stop"})
        j = json.loads(raw)
        assert st == 200 and j["screen_watch"]["watch"] is False and "OFF" in j["message"]
        assert _http(lbase, "/api/portal/phone-screen.jpg")[0] == 204
        # phone poll now says watch false (so it stops streaming)
        assert json.loads(_http(pbase, "/api/phone/screen/poll", "POST", {}, token=tok)[1])["watch"] is False
        # status + invalid action
        j = json.loads(_http(lbase, "/api/portal/phone-screen", "POST", {"action": "status"})[1])
        assert j["ok"] and j["screen_watch"]["watch"] is False
        assert _http(lbase, "/api/portal/phone-screen", "POST", {"action": "bogus"})[0] == 400
        assert "phone_screen" in json.dumps(json.loads(_http(lbase, "/api/portal")[1])["audit"])
        # "already-open dashboard" path: _open_watch_viewer does not open a browser when last_client is recent
        st_on = phone.screen_watch_on("pc_voice")
        assert phone._open_watch_viewer(st_on) is True
    finally:
        phone.stop()
        live.stop()
        phone._screen_reset()


def test_phone_page_live_watch_ui_and_sw_v7():
    html = phone._PAGE
    for marker in ('id="psPhonePill"', 'id="psPhoneOn"', 'id="psPhoneOff"', "Screen PC ko bhejo", "PC live watch",
                   "screenStreamOn", "screenStreamOff", "phone ki screen dekhta raho",
                   "phone ki screen dekhna band karo", "psPhonePill", "sst.streaming"):
        assert marker in html, marker
    assert "const C = 'deep-phone-v9'" in phone._SW


def test_ping_reports_apk_030(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.35.0" and pj["apk_code"] == "22" and pj["apk_size"] == 509227
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
