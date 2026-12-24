"""0.22.3 Phone app & link fixes: LAN bind by default + diagnostics, installable PWA shell/manifest/icons/
share target, pairing token rotation, Android APK delivery, portal phone panel + endpoints, Worker phone state."""
from __future__ import annotations

import io
import json
import os
import queue
import socket
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import dashboard, features, live, phone, trust, vault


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
    yield env_sandbox
    phone.stop()
    live.stop()
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, token=None, timeout=8):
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


# ---------------- LAN binding + diagnostics ----------------
def test_phone_lan_default_bind_diagnostics_and_env_override(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_HOST", raising=False)
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    assert phone._is_lan_ip("192.168.0.15") and phone._is_lan_ip("10.0.0.7") and phone._is_lan_ip("172.20.1.4")
    assert not phone._is_lan_ip("127.0.0.1") and not phone._is_lan_ip("169.254.10.2") and not phone._is_lan_ip("8.8.8.8")
    assert not phone._is_lan_ip("not-an-ip")
    ips = phone.lan_ips()
    assert ips and all(isinstance(x, str) and x for x in ips) and len(ips) == len(set(ips))
    assert ips[0] == phone._lan_ip()

    info = phone.start(port=0, state=lambda: {"tasks": [], "paused": False}, on_command=lambda t: f"Queued: {t}")
    try:
        assert info["host"] == "0.0.0.0" == phone.DEFAULT_HOST and info["port"] > 0 and phone.running()
        assert phone.url().startswith(f"http://{phone._lan_ip()}:{info['port']}/")
        assert phone.url(with_token=True, lan=True) == f"http://{phone._lan_ip()}:{info['port']}/?token={phone.token()}"
        st = phone.link_status(refresh=True)
        assert st["running"] and st["lan_bound"] and not st["local_only"] and st["host"] == "0.0.0.0"
        assert st["port"] == info["port"] and st["lan_url"] == f"http://{st['lan_ip']}:{info['port']}/"
        assert st["phone_version"] == phone.PHONE_VERSION and st["since"] > 0
        assert "hint" in st and phone.token() not in json.dumps(st)
        assert st["apk_available"] is True and st["apk_url"] == "/api/portal/phone-apk"
        # reachable on loopback always, and on the LAN IP now that the server binds 0.0.0.0
        assert phone._probe("127.0.0.1", info["port"]) is True
        s, raw, _ = _http(f"http://127.0.0.1:{info['port']}", "/api/ping")
        j = _json(raw)
        assert s == 200 and j["ok"] and j["app"] == "Deep Phone" and j["version"] == phone.PHONE_VERSION
        assert j["apk"] is True
        if st["lan_ip"] != "127.0.0.1":
            assert st["checked"] is True and st["reachable"] is True and "reachable" in st["hint"]
            s, raw, _ = _http(f"http://{st['lan_ip']}:{info['port']}", "/api/ping")
            assert s == 200 and _json(raw)["ok"] is True
        if low_lan := [x for x in ips if x != st["lan_ip"]]:
            assert phone._probe(low_lan[0], info["port"]) in (True, False)  # other adapters (WSL/VPN) may not route
    finally:
        phone.stop()
    assert phone.running() is False

    # VANI_PHONE_HOST=127.0.0.1 keeps it PC-only and diagnostics explain why the phone cannot connect
    monkeypatch.setenv("VANI_PHONE_HOST", "127.0.0.1")
    info = phone.start(port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        assert info["host"] == "127.0.0.1" and phone.url().startswith("http://127.0.0.1:")
        st = phone.link_status(refresh=True)
        assert st["lan_bound"] is False and st["local_only"] is True and st["reachable"] is False
        assert "VANI_PHONE_HOST" in st["hint"]
        assert "Phone Companion is on" in phone.status_text() and "localhost only" in phone.status_text()
        link = phone.run("link")
        assert link.startswith("Phone link") and "?token=" in link
    finally:
        phone.stop()


# ---------------- PWA manifest / icons / page / APK delivery ----------------
def test_phone_app_manifest_icons_share_target_routes_and_shell(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "Queued: " + t)
    base = f"http://127.0.0.1:{info['port']}"
    try:
        st, raw, hdr = _http(base, "/api/ping")
        j = _json(raw)
        assert st == 200 and j["ok"] and j["app"] == "Deep Phone" and j["version"] == phone.PHONE_VERSION
        assert j["apk"] is True

        st, raw, hdr = _http(base, "/manifest.webmanifest")
        assert st == 200 and "manifest+json" in hdr.get("Content-Type", "")
        man = _json(raw)
        assert man["id"] == "/" and man["short_name"] == "Deep" and man["display"] == "standalone"
        assert "standalone" in man["display_override"] and man["scope"] == "/" and man["start_url"].startswith("/")
        assert man["theme_color"] == "#0f1729" and man["background_color"] == "#0b1220"
        icons = man["icons"]
        assert len(icons) == 3 and icons[0]["src"] == "/pwa-192.png" and icons[0]["sizes"] == "192x192"
        assert icons[0]["type"] == "image/png" and icons[1]["src"] == "/pwa-512.png" and icons[1]["sizes"] == "512x512"
        assert icons[2]["src"] == "/pwa-512.png" and icons[2]["purpose"] == "maskable"
        assert man["shortcuts"][0]["url"] == "/shortcut?action=command"
        st_url = man["share_target"]
        assert st_url["action"] == "/share" and st_url["method"] == "GET"
        assert st_url["params"] == {"title": "title", "text": "text", "url": "url"}

        from PIL import Image
        for path, size, asset in (("/pwa-192.png", (192, 192), "pwa-192.png"),
                                  ("/pwa-512.png", (512, 512), "pwa-512.png"),
                                  ("/apple-touch-icon.png", (192, 192), "pwa-192.png")):
            st, raw, hdr = _http(base, path)
            assert st == 200 and hdr.get("Content-Type") == "image/png"
            assert raw == (phone.ASSETS / asset).read_bytes()
            assert Image.open(io.BytesIO(raw)).size == size
        st, raw, _ = _http(base, "/icon.svg")
        assert st == 200 and raw.startswith(b"<svg")
        st, raw, _ = _http(base, "/favicon.ico")
        assert st == 200 and raw[:4] == b"\x00\x00\x01\x00"

        st, raw, hdr = _http(base, "/")
        html = raw.decode("utf-8")
        assert st == 200 and "text/html" in hdr.get("Content-Type", "")
        for marker in ('<title>Deep Phone</title>', 'rel="manifest"', 'rel="apple-touch-icon"', "viewport-fit=cover",
                       'id="pairSec"', 'id="pairInput"', 'id="pairBtn"', 'id="cmd"', 'id="send"', 'class="chip"',
                       'id="installBar"', 'id="installBtn"', 'id="apkBtn"', 'id="offlineBar"', 'id="changeLink"',
                       'id="notifBtn"', 'id="approvals"', 'id="report"', 'id="appinfo"', "beforeinstallprompt",
                       "localStorage.getItem('deepToken')", "localStorage.setItem('deepToken'", "history.replaceState",
                       "/api/ping", "/api/command", "/api/state", "window.DeepApp", "if(!tok){showPair()",
                       "Deep PC se connection nahi mil raha", "Phone se share hua"):
            assert marker in html, marker
        assert "prompt('Deep phone token" not in html and "prompt(\"Deep phone token" not in html
        for p in ("/index.html", "/share?text=hello", "/shortcut?action=command", "/offline"):
            st, raw, _ = _http(base, p)
            assert st == 200 and b"Deep Phone" in raw

        st, raw, hdr = _http(base, "/sw.js")
        sw = raw.decode("utf-8")
        assert st == 200 and "javascript" in hdr.get("Content-Type", "")
        for needle in ("const C = 'deep-phone-v9'", "caches.open(C)", "skipWaiting", "clients.claim",
                       "req.mode === 'navigate'", "'/manifest.webmanifest'", "'/pwa-512.png'", "/api/", "503"):
            assert needle in sw, needle

        # Android wrapper APK is served from assets and is a real signed package with dex + resources
        st, raw, hdr = _http(base, "/app.apk")
        assert st == 200 and hdr.get("Content-Type") == "application/vnd.android.package-archive"
        assert "DeepPhone.apk" in hdr.get("Content-Disposition", "")
        assert raw[:2] == b"PK" and len(raw) > 100_000 and raw == phone.apk_path().read_bytes()
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            names = set(z.namelist())
            assert {"AndroidManifest.xml", "classes.dex", "resources.arsc"} <= names
            assert any(n.startswith("res/mipmap-") for n in names)
            dex = z.read("classes.dex")
            assert dex[:4] == b"dex\n" and b"Lcom/deep/phone/MainActivity;" in dex
            assert b"Lcom/google/zxing/MultiFormatReader;" in dex
        with monkeypatch.context() as m:
            m.setattr(phone, "apk_path", lambda: None)
            st, raw, _ = _http(base, "/app.apk")
            assert st == 404 and _json(raw)["ok"] is False

        # APIs still require the pairing token
        assert _http(base, "/api/state")[0] == 401
        assert _http(base, "/api/state", token="wrong")[0] == 401
        st, raw, _ = _http(base, "/api/command", "POST", {"text": "hi"}, token=info["token"])
        assert st == 200 and _json(raw)["reply"] == "Queued: hi"
    finally:
        phone.stop()


# ---------------- token rotation / pairing link ----------------
def test_phone_rotate_token_pairing_link_and_helpers(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    old = "old-phone-token-1234567890"
    phone.TOKEN_FILE.write_text(old, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "Queued: " + t)
    base = f"http://127.0.0.1:{info['port']}"
    try:
        assert phone.token() == old and info["token"] == old
        assert _http(base, "/api/state", token=old)[0] == 200
        new = phone.rotate_token()
        assert new != old and len(new) >= 20
        assert phone.TOKEN_FILE.read_text(encoding="utf-8") == new and phone.token() == new
        assert _http(base, "/api/state", token=old)[0] == 401
        assert _http(base, "/api/state", token=new)[0] == 200
        assert phone.url(with_token=True, lan=True).endswith("?token=" + new)
        assert new not in json.dumps(phone.link_status(refresh=True))
        out = phone.run("rotate")
        newer = phone.token()
        assert newer != new and "pairing token" in out.lower() and f"?token={newer}" in out
        assert phone.TOKEN_FILE.read_text(encoding="utf-8") == newer
        assert "Phone Companion is on" in phone.status_text() and newer[:4] in phone.status_text()

        monkeypatch.setenv("VANI_PHONE_TOKEN", "fixed-env-token-abcdef")
        assert phone.token() == "fixed-env-token-abcdef"
        with pytest.raises(ValueError):
            phone.rotate_token()
        assert phone.TOKEN_FILE.read_text(encoding="utf-8") == newer  # file untouched when env token is fixed
    finally:
        phone.stop()
        monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    assert "not running" in phone.run("rotate").lower()


# ---------------- portal Phone tab + endpoints ----------------
def test_portal_phone_app_snapshot_actions_apk_and_html(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    token0 = "portal-phone-token-1234567890"
    phone.TOKEN_FILE.write_text(token0, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(port=0, state=lambda: {"app": "Deep", "tasks": [], "coding": None, "paused": False},
                       on_command=lambda t: f"Queued: {t}")
    live.configure(command=lambda t: None)
    live.start(port=0)
    session = live.session_token()
    portal = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(portal, "/api/portal")
        data = _json(raw)
        assert st == 200 and data["portal"] == "portal-v26"
        rem = data["remote"]
        assert rem["phone_running"] is True and rem["phone_url"] == phone.url(with_token=True, lan=True)
        assert rem["phone_url"].startswith(f"http://{phone._lan_ip()}:{info['port']}/?token={token0}")
        ph = rem["phone"]
        assert ph["running"] is True and ph["lan_bound"] is True and ph["host"] == "0.0.0.0" and ph["port"] == info["port"]
        assert ph["lan_url"] == f"http://{phone._lan_ip()}:{info['port']}/" and ph["lan_url"] in rem["phone_url"]
        assert ph["apk_available"] is True and ph["apk_url"] == "/api/portal/phone-apk"
        assert isinstance(ph["lan_ips"], list) and ph["lan_ip"] == ph["lan_ips"][0]
        assert token0 not in json.dumps(ph)  # diagnostics never carry the pairing token
        if ph["lan_ip"] != "127.0.0.1":
            assert ph["checked"] is True and ph["reachable"] is True

        st, raw, _ = _http(portal, "/")
        html = raw.decode("utf-8")
        for marker in ('id="phoneWarn"', 'id="phoneApk"', 'id="phoneRotate"', 'id="phoneCheck"', 'id="phoneActionMsg"',
                       'id="phoneInfo"', 'id="qrBox"', 'id="phoneLink"', 'id="copyPhone"', "function renderPhone",
                       "Phone se link karne ke steps", "Download Android APK", "Reset pairing token", "Check connection",
                       "Add to Home screen", "/api/portal/phone-action", "/api/portal/phone-apk",
                       "LAN reachable", "LAN pairing link:", "Public HTTPS (anywhere)"):
            assert marker in html, marker

        if rem["qr_available"]:
            st, raw, hdr = _http(portal, "/api/portal/qr.png?target=phone")
            assert st == 200 and hdr.get("Content-Type") == "image/png" and raw.startswith(b"\x89PNG")
            from PIL import Image
            assert min(Image.open(io.BytesIO(raw)).size) >= 200

        st, raw, hdr = _http(portal, "/api/portal/phone-apk")
        assert st == 200 and hdr.get("Content-Type") == "application/vnd.android.package-archive"
        assert raw == (phone.ASSETS / "DeepPhone.apk").read_bytes()

        st, raw, _ = _http(portal, "/api/portal/phone-action", "POST", {"action": "check"})
        res = _json(raw)
        assert st == 200 and res["ok"] and res["action"] == "check" and res["message"] == res["phone"]["hint"]
        assert res["phone"]["running"] is True and res["phone_url"] == rem["phone_url"]

        st, raw, _ = _http(portal, "/api/portal/phone-action", "POST", {"action": "rotate"})
        res = _json(raw)
        new_tok = phone.token()
        assert st == 200 and res["ok"] and new_tok != token0 and res["phone_url"].endswith("?token=" + new_tok)
        assert "Naya pairing token" in res["message"] and res["phone"]["running"] is True
        phone_base = f"http://127.0.0.1:{info['port']}"
        assert _http(phone_base, "/api/state", token=token0)[0] == 401
        assert _http(phone_base, "/api/state", token=new_tok)[0] == 200
        audit = json.dumps(_json(_http(portal, "/api/portal")[1])["audit"])
        assert "phone rotate" in audit and new_tok not in audit and token0 not in audit

        st, raw, _ = _http(portal, "/api/portal")
        assert _json(raw)["remote"]["phone_url"].endswith("?token=" + new_tok)

        before = phone.TOKEN_FILE.read_text(encoding="utf-8")
        for bad in ({"action": "bogus"}, {}, {"action": "rotate"}):
            if bad.get("action") == "rotate":
                monkeypatch.setenv("VANI_PHONE_TOKEN", "fixed-env-token-abcdef")
                try:
                    st, raw, _ = _http(portal, "/api/portal/phone-action", "POST", bad)
                finally:
                    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
            else:
                st, raw, _ = _http(portal, "/api/portal/phone-action", "POST", bad)
            assert st == 400 and _json(raw)["ok"] is False, (bad, st, raw)
        assert phone.TOKEN_FILE.read_text(encoding="utf-8") == before

        # phone server off: snapshot explains it, link/QR are empty/404, APK download still works
        phone.stop()
        st, raw, _ = _http(portal, "/api/portal")
        rem = _json(raw)["remote"]
        assert rem["phone_running"] is False and rem["phone_url"] == ""
        assert rem["phone"]["running"] is False and "band hai" in rem["phone"]["hint"]
        assert _http(portal, "/api/portal/qr.png?target=phone")[0] == 404
        assert _http(portal, "/api/portal/phone-apk")[0] == 200
    finally:
        phone.stop()
        live.stop()


# ---------------- Worker phone state / dashboard link ----------------
def test_worker_phone_state_dashboard_link_and_phone_server_state(iso, monkeypatch):
    from vani import app as app_mod
    import vani
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.jobs = queue.Queue()
    w.bridge = Mock()
    w._tasks_lock = threading.Lock()
    w.tasks = {1: {"command": "open youtube", "status": "running"}}
    w.busy = threading.Event()
    w.cfg = SimpleNamespace(provider="opencode", model="deepseek-v4.1-flash")
    monkeypatch.setattr(live, "REPORTS_DIR", iso / "reports")
    st = w._phone_state()
    assert st["dashboard_url"] == "" and st["version"] == vani.__version__
    assert st["tasks"][0]["command"] == "open youtube" and st["features_total"] == len(features.FEATURES)

    old_state = (live._STATE["server"], live._STATE["port"])
    live._STATE["server"] = object()
    live._STATE["port"] = 47840
    monkeypatch.setattr(live, "_lan_enabled", lambda: True)
    monkeypatch.setattr(live, "session_token", lambda: "dash-test-token-123")
    monkeypatch.setattr(live, "_lan_ip", lambda: "192.168.1.50")
    try:
        assert live.dashboard_url_for_phone() == "http://192.168.1.50:47840/?token=dash-test-token-123"
        st = w._phone_state()
        assert st["dashboard_url"] == "http://192.168.1.50:47840/?token=dash-test-token-123"
        assert "127.0.0.1" not in st["dashboard_url"]
        phone._STATE["token"] = ""
        info = phone.start(host="127.0.0.1", port=0, state=w._phone_state, on_command=w._phone_command)
        try:
            code, raw, _ = _http(f"http://127.0.0.1:{info['port']}", "/api/state", token=info["token"])
            js = _json(raw)
            assert code == 200 and js["version"] == vani.__version__ and js["phone_version"] == phone.PHONE_VERSION
            assert js["tasks"][0]["command"] == "open youtube"
            assert js["dashboard_url"].startswith("http://192.168.1.50:47840/?token=")
            assert js["features_total"] == len(features.FEATURES)
            assert js["approvals"] == [] and isinstance(js["notifications"], list)
        finally:
            phone.stop()
        # live portal LAN off -> no phone-useless 127.0.0.1 dashboard link
        monkeypatch.setattr(live, "_lan_enabled", lambda: False)
        assert live.dashboard_url_for_phone() == "" and w._phone_state()["dashboard_url"] == ""
    finally:
        live._STATE["server"], live._STATE["port"] = old_state
        phone.stop()
