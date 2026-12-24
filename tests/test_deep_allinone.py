"""0.19.0: all-in-one dashboard — dashboard hotkey, A-Z tab, camera/games/wellness tab, Features A-Z toggles,
Settings tab (AI/keys/hotkeys/voice/budgets), phone link + Telegram/WhatsApp config, restart endpoint.
Secrets (API keys, Telegram/WhatsApp tokens, chat ids) are write-only: never returned or audited."""
from __future__ import annotations

import importlib
import json
import re
import threading
import time
import urllib.error
import urllib.request

import pytest

from vani import config, dashboard, features, live, phone, remote, vault

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(port, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


# ---------------- dashboard hotkey + Settings dialog ----------------
def test_dashboard_hotkey_config_bindings_and_settings_dialog(env_sandbox, monkeypatch):
    from unittest.mock import Mock
    from vani import settings as settings_mod
    cfg = config.load_config()
    assert cfg.dashboard_hotkey == "ctrl+alt+d"
    assert len({cfg.hotkey, cfg.stop_hotkey, cfg.type_hotkey, cfg.quit_hotkey, cfg.orb_hotkey, cfg.dashboard_hotkey, cfg.appshot_hotkey}) == 7
    assert cfg.appshot_hotkey == 'ctrl+alt+s'
    monkeypatch.setenv("VANI_DASHBOARD_HOTKEY", "ctrl+alt+k")
    cfg = config.load_config()
    assert cfg.dashboard_hotkey == "ctrl+alt+k"

    app_mod = importlib.import_module("vani.app")
    app = _qapp()
    bridge = app_mod.Bridge()

    class _Worker:
        @staticmethod
        def request_listen():
            pass

        @staticmethod
        def request_stop():
            pass

    class _Bar:
        @staticmethod
        def open_bar():
            pass

    binds = app_mod._hotkey_bindings(cfg, _Worker(), _Bar(), bridge)
    assert set(binds) == {"listen", "stop", "type", "orb", "dashboard", "appshot", "quit"}
    assert binds["appshot"][0] == "ctrl+alt+s"
    assert binds["dashboard"][0] == "ctrl+alt+k" and binds["orb"][0] == "ctrl+alt+h"
    fired: list[str] = []
    bridge.dashboard_requested.connect(lambda: fired.append("dashboard"))
    t = threading.Thread(target=binds["dashboard"][1])
    t.start()
    t.join(2)
    app.processEvents()
    assert fired == ["dashboard"]  # hotkey callback emits the Qt signal, delivered on the main thread

    monkeypatch.setattr(settings_mod, "_set_startup", Mock())
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.dashboard_hotkey.text() == "ctrl+alt+k"
    assert dlg.dashboard_hotkey.placeholderText() == "ctrl+alt+d"
    dlg.dashboard_hotkey.setText("ctrl+alt+j")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_DASHBOARD_HOTKEY=ctrl+alt+j" in env_text
    assert config.load_config().dashboard_hotkey == "ctrl+alt+j"
    dlg.close()


# ---------------- portal page: 18 tabs, A-Z, extras, features, settings, phone link ----------------
def test_portal_v5_html_tabs_and_safe_snapshots(store, monkeypatch):
    secret_oc = "sk-opencode-secret-1234567890abcdef"
    secret_sn = "sk-sensenova-secret-abcdef1234567890"
    tg_secret = "123456:telegram-secret-token-xyz"
    wa_secret = "wa-secret-token-xyz"
    monkeypatch.setenv("OPENCODE_API_KEY", secret_oc)
    monkeypatch.setenv("SENSENOVA_API_KEY", secret_sn)
    monkeypatch.setenv("VANI_TELEGRAM_TOKEN", tg_secret)
    monkeypatch.setenv("VANI_WHATSAPP_TOKEN", wa_secret)
    live.start(port=0)
    port = live._STATE["port"]

    st, raw, _ = _http(port, "/")
    assert st == 200
    page = raw.decode("utf-8")
    tabs = re.findall(r'data-tab="([^"]+)"', page)
    assert len(tabs) == 18, tabs
    assert tabs[:5] == ["overview", "az", "command", "today", "extras"] and tabs[-4:] == ["features", "settings", "phone", "agent"]
    for marker in ('id="tab-az"', 'id="tab-extras"', 'id="tab-features"', 'id="tab-settings"', 'id="azList"',
                   'id="featList"', 'id="stSave"', 'id="stRestart"', 'id="stProvRows"', 'id="stHotkeys"',
                   'id="hdrPhone"', 'id="hdrAz"', 'id="hdrSettings"', 'id="tgToken"', 'id="tgSave"', 'id="waToken"',
                   'id="waSave"', 'id="notifyTest"', 'id="lanLink"', 'id="memeMake"', 'AZ_TABS', 'AZ_ACTIONS',
                   'function renderSettings', 'function renderFeatures', 'function renderAz', 'function renderExtras',
                   'async function runCmd', 'function phoneSave'):
        assert marker in page, marker
    assert secret_oc not in page and tg_secret not in page and wa_secret not in page

    st, sw, _ = _http(port, "/sw.js")
    assert st == 200 and b"deep-portal-v21" in sw

    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and data["portal"] == "portal-v21"
    assert data["version"] == importlib.import_module("vani").__version__
    assert len(data["features_detail"]) == 53
    assert {"id", "label", "group", "env", "default", "enabled", "help"} <= set(data["features_detail"][0])
    s = data["settings"]
    assert s["hotkeys"]["dashboard"] == "ctrl+alt+d" and s["hotkeys"]["appshot"] == "ctrl+alt+s" and len(s["hotkeys"]) == 7
    assert any(p["id"] == "opencode" and p["key_set"] for p in s["providers"])
    assert any(p["id"] == "sensenova" and p["key_set"] for p in s["providers"])
    assert len(s["voices"]) >= 20 and any(o["value"] == "hinglish" for o in s["options"]["reply_languages"])
    assert s["daily_budget"] == 0.0 and s["hourly_budget"] == 0.0
    assert data["phone_config"]["telegram"]["token_set"] is True and data["phone_config"]["whatsapp"]["token_set"] is True
    assert data["hotkeys"]["dashboard"] == "ctrl+alt+d"
    dumped = json.dumps(data)
    for secret in (secret_oc, secret_sn, tg_secret, wa_secret):
        assert secret not in dumped


# ---------------- Settings endpoint ----------------
def test_settings_endpoint_saves_validates_and_never_leaks_keys(store, monkeypatch):
    monkeypatch.setattr(live, "_restart_telegram_bot", lambda: False)
    live.configure(command=lambda t: None)
    live.start(port=0)
    port = live._STATE["port"]
    secret = "sk-portal-test-secret-0987654321"
    body = {
        "provider": "groq",
        "models": {"groq": "openai/gpt-oss-120b", "opencode": "deepseek-v4-pro"},
        "keys": {"groq": secret, "opencode": "   "},
        "fallback": True,
        "fallback_order": "gemini, Groq, nonsense, opencode",
        "hotkeys": {"dashboard": "ctrl+alt+k", "listen": "ctrl+alt+space", "stop": "ctrl+alt+x",
                    "type": "ctrl+alt+t", "orb": "ctrl+alt+h", "quit": "ctrl+alt+9"},
        "listen": "local",
        "mic_device": "",
        "mic_sensitivity": "normal",
        "wake_model": "base",
        "followup": 7.5,
        "reply_language": "Hinglish",
        "custom_instructions": "Line one\nLine two",
        "orb_visible": False,
        "startup_greeting": True,
        "greeting_speak": False,
        "live_screen": False,
        "speak": True,
        "double_esc": False,
        "action_speed": "quick",
        "voice": "puck",
        "voice_style": "warm and friendly",
        "daily_budget": 0.5,
        "hourly_budget": 0.1,
        "whisper_model": "base",
        "whisper_beam": 3,
        "ui_lang": "hi",
        "chrome_profile": "Default",
    }
    st, res, _ = _http(port, "/api/portal/settings", "POST", body)
    assert st == 200 and res["ok"] is True and res["restart_required"] is True, res
    assert secret not in json.dumps(res)
    saved = set(res["saved"])
    assert {"GROQ_API_KEY", "GROQ_MODEL", "OPENCODE_MODEL", "VANI_PROVIDER", "VANI_FALLBACK_ORDER",
            "VANI_DASHBOARD_HOTKEY", "VANI_LISTEN", "VANI_TALK", "VANI_CUSTOM_INSTRUCTIONS", "GEMINI_VOICE",
            "VANI_DAILY_BUDGET", "VANI_WHISPER_BEAM", "VANI_UI_LANG", "VANI_ACTION_SPEED"} <= saved
    assert "OPENCODE_API_KEY" not in saved  # whitespace-only key field never overwrites the saved key
    assert res["settings"]["provider"] == "groq" and res["settings"]["hotkeys"]["dashboard"] == "ctrl+alt+k"
    assert res["settings"]["custom_instructions"] == "Line one\nLine two"
    assert res["settings"]["speak"] is True and res["settings"]["orb_visible"] is False
    assert res["settings"]["action_speed"] == "fast" and res["settings"]["voice"] == "Puck"
    assert res["settings"]["daily_budget"] == 0.5 and res["settings"]["hourly_budget"] == 0.1
    env_text = (store / ".env").read_text(encoding="utf-8")
    for line in ("GROQ_API_KEY=" + secret, "GROQ_MODEL=openai/gpt-oss-120b", "OPENCODE_MODEL=deepseek-v4-pro",
                 "VANI_PROVIDER=groq", "VANI_FALLBACK_ORDER=gemini,groq,opencode", "VANI_DASHBOARD_HOTKEY=ctrl+alt+k",
                 "VANI_LISTEN=local", "VANI_TALK=false", "VANI_MIC_SENSITIVITY=normal", "VANI_WAKE_MODEL=base",
                 "VANI_FOLLOWUP=7.5", "VANI_REPLY_LANGUAGE=hinglish", "VANI_CUSTOM_INSTRUCTIONS=Line one\\nLine two",
                 "VANI_ORB_VISIBLE=false", "VANI_STARTUP_GREETING=true", "VANI_GREETING_SPEAK=false",
                 "VANI_LIVE_SCREEN=false", "VANI_SPEAK=true", "VANI_DOUBLE_ESC=false", "VANI_ACTION_SPEED=fast",
                 "GEMINI_VOICE=Puck", "VANI_VOICE_STYLE=warm and friendly", "VANI_DAILY_BUDGET=0.5",
                 "VANI_HOURLY_BUDGET=0.1", "VANI_WHISPER_MODEL=base", "VANI_WHISPER_BEAM=3", "VANI_UI_LANG=hi",
                 "VANI_CHROME_PROFILE=Default"):
        assert line in env_text, line
    # audit never contains secret values
    st, data, _ = _http(port, "/api/portal")
    assert secret not in json.dumps(data)
    audit = json.dumps(data["audit"])
    assert "GROQ_API_KEY" in audit and secret not in audit
    # snapshot (GET) shows the saved settings, still without the key
    s = data["settings"]
    assert s["provider"] == "groq" and s["reply_language"] == "hinglish" and s["listen"] == "local"
    assert any(p["id"] == "groq" and p["key_set"] for p in s["providers"])
    assert s["hotkeys"]["dashboard"] == "ctrl+alt+k" and s["whisper_beam"] == 3

    before = env_text
    for bad in (
        {"hotkeys": {"dashboard": "ctrl+alt+space"}},  # duplicate of listen
        {"hotkeys": {"dashboard": "nonsense"}},
        {"provider": "nope"},
        {"models": {"opencode": "gpt-4o"}},
        {"daily_budget": -1},
        {"hourly_budget": "abc"},
        {"action_speed": "warp"},
        {"voice": "Nobody"},
        {"base_url": "ftp://example.test"},
        {"mic_sensitivity": "max"},
        {"wake_model": "huge"},
        {"listen": "telepathy"},
        {"whisper_beam": 9},
        {"ui_lang": "fr"},
        {"provider": "sensenova", "daily_budget": -5},  # invalid later field → provider must not be written
    ):
        st, res, _ = _http(port, "/api/portal/settings", "POST", bad)
        assert st == 400 and res["ok"] is False, (bad, st, res)
    assert (store / ".env").read_text(encoding="utf-8") == before  # failed saves are atomic (no partial writes)

    # same value again → no changes, no restart needed
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"reply_language": "hinglish", "action_speed": "fast"})
    assert st == 200 and res["saved"] == [] and res["restart_required"] is False and "Koi change" in res["message"]
    # new key only → saved + restart required
    secret2 = "sk-second-secret-1234567890"
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"keys": {"opencode": secret2}})
    assert st == 200 and res["saved"] == ["OPENCODE_API_KEY"] and res["restart_required"] is True
    assert secret2 not in json.dumps(res)
    assert f"OPENCODE_API_KEY={secret2}" in (store / ".env").read_text(encoding="utf-8")
    # hotkey clear/invalid
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"hotkeys": {"dashboard": ""}})
    assert st == 400


# ---------------- Features A-Z endpoint ----------------
def test_features_endpoint_toggles_and_validates(store):
    live.start(port=0)
    port = live._STATE["port"]
    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and len(data["features_detail"]) == 53
    feat = next(f for f in data["features_detail"] if f["id"] == "wellness")
    assert feat["enabled"] is True and feat["group"] == "Advanced Packs" and feat["env"] == features.BY_ID["wellness"].env
    st, res, _ = _http(port, "/api/portal/features", "POST", {"id": "wellness", "enabled": False})
    assert st == 200 and res["ok"] is True and res["enabled"] is False and res["note"]
    assert any(f["id"] == "wellness" and f["enabled"] is False for f in res["features_detail"])
    fenv = features.BY_ID["wellness"].env
    assert f"{fenv}=false" in (store / ".env").read_text(encoding="utf-8")
    assert features.on("wellness") is False
    st, data, _ = _http(port, "/api/portal")
    assert "wellness" in data["features"]["disabled"] and "wellness" not in data["features"]["enabled"]
    st, res, _ = _http(port, "/api/portal/features", "POST", {"id": "wellness", "enabled": True})
    assert st == 200 and res["enabled"] is True and features.on("wellness") is True
    st, res, _ = _http(port, "/api/portal/features", "POST", {"id": "auto_update", "enabled": False})
    assert st == 200 and res["enabled"] is False and features.on("auto_update") is False
    st, res, _ = _http(port, "/api/portal/features", "POST", {"id": "auto_update", "enabled": True})
    assert st == 200 and res["enabled"] is True
    for bad in ({"id": "nope", "enabled": True}, {"id": "wellness", "enabled": "maybe"}, {}, {"id": "wellness"}):
        st, res, _ = _http(port, "/api/portal/features", "POST", bad)
        assert st == 400 and res["ok"] is False, (bad, st, res)
    st, data, _ = _http(port, "/api/portal")
    assert any(a["kind"] == "features" for a in data["audit"])


# ---------------- phone link settings + notify-test + restart ----------------
def test_phone_settings_notify_and_restart_endpoints(store, monkeypatch):
    restarted = {"n": 0}
    live.configure(command=lambda t: None, restart=lambda: restarted.__setitem__("n", restarted["n"] + 1))
    calls = {"stop": 0, "start": 0, "notify": []}
    monkeypatch.setattr(remote, "stop_telegram", lambda: calls.__setitem__("stop", calls["stop"] + 1))

    def fake_start(cb, **kw):
        calls["start"] += 1
        return object()

    monkeypatch.setattr(remote, "start_telegram", fake_start)
    monkeypatch.setattr(phone, "notify", lambda title, text, env=None: calls["notify"].append((title, text)))
    live.start(port=0)
    port = live._STATE["port"]
    tg_secret, wa_secret = "999:telegram-secret-token-abcdef", "wa-secret-token-abcdef"
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST",
                       {"telegram_token": tg_secret, "telegram_chat": "123456", "telegram_allowed_chats": "123456, 789"})
    assert st == 200 and res["ok"] is True and res["telegram_active"] is True
    assert calls["start"] == 1 and calls["stop"] == 1
    assert {"VANI_TELEGRAM_TOKEN", "VANI_TELEGRAM_CHAT", "VANI_TELEGRAM_ALLOWED_CHATS"} <= set(res["saved"])
    assert tg_secret not in json.dumps(res)
    assert res["phone_config"]["telegram"] == {"token_set": True, "chat_set": True, "allowed_set": True}
    env_text = (store / ".env").read_text(encoding="utf-8")
    assert f"VANI_TELEGRAM_TOKEN={tg_secret}" in env_text and "VANI_TELEGRAM_CHAT=123456" in env_text
    # empty token field = keep saved token; new chat id replaces the old one
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST", {"telegram_token": "", "telegram_chat": "222333"})
    assert st == 200 and "VANI_TELEGRAM_TOKEN" not in res["saved"] and "VANI_TELEGRAM_CHAT" in res["saved"]
    assert f"VANI_TELEGRAM_TOKEN={tg_secret}" in (store / ".env").read_text(encoding="utf-8")
    # WhatsApp
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST",
                       {"whatsapp_token": wa_secret, "whatsapp_phone_id": "55501", "whatsapp_to": "919999999999"})
    assert st == 200 and wa_secret not in json.dumps(res)
    assert all(res["phone_config"]["whatsapp"].values())
    # snapshot + audit never expose tokens or chat ids
    st, data, _ = _http(port, "/api/portal")
    raw = json.dumps(data)
    for secret in (tg_secret, wa_secret, "222333", "919999999999", "55501"):
        assert secret not in raw, secret
    assert data["phone_config"]["telegram"]["token_set"] is True and data["phone_config"]["telegram"]["chat_set"] is True
    # clear Telegram / WhatsApp
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST", {"clear": ["telegram"]})
    assert st == 200 and res["phone_config"]["telegram"] == {"token_set": False, "chat_set": False, "allowed_set": False}
    assert "VANI_TELEGRAM_TOKEN=" in (store / ".env").read_text(encoding="utf-8")
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST", {"clear": "whatsapp"})
    assert st == 200 and not any(res["phone_config"]["whatsapp"].values())
    st, res, _ = _http(port, "/api/portal/phone-settings", "POST", {"whatsapp_token": "x" * 500})
    assert st == 400
    # test notification goes through phone.notify
    st, res, _ = _http(port, "/api/portal/notify-test", "POST", {})
    assert st == 200 and calls["notify"] and "test" in calls["notify"][0][1].lower()
    # Restart Deep callback (fires from a short timer so the HTTP response reaches the page first)
    st, res, _ = _http(port, "/api/portal/restart", "POST", {})
    assert st == 200 and res["ok"] is True
    deadline = time.time() + 3.0
    while restarted["n"] == 0 and time.time() < deadline:
        time.sleep(0.05)
    assert restarted["n"] == 1
    live._CONTROL["restart"] = None
    st, res, _ = _http(port, "/api/portal/restart", "POST", {})
    assert st == 503 and res["ok"] is False
    # no callback for command center → 503 stays working
    assert live._PHONE_FIELDS["telegram_token"][1] is True and live._PHONE_FIELDS["telegram_chat"][1] is False


def test_portal_post_endpoints_require_same_origin_json(store):
    live.start(port=0)
    port = live._STATE["port"]
    for _ in range(6):  # repeated rejected POSTs with unread bodies must still deliver the 403/415 response (no TCP reset)
        st, res, _ = _http(port, "/api/portal/settings", "POST", {"provider": "groq"},
                           headers={"Origin": "http://evil.test"})
        assert st == 403 and res["ok"] is False
        st, res, _ = _http(port, "/api/portal/features", "POST", {"id": "wellness", "enabled": False},
                           headers={"Content-Type": "text/plain"})
        assert st == 415 and res["ok"] is False
    assert live._Handler._drain_body is not None
