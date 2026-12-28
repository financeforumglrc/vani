"""Unified local dashboard + agent portal for Deep (auto-login on 127.0.0.1).

Served only on 127.0.0.1 (http://127.0.0.1:47840/ by default, VANI_LIVE_PORT). It combines:
- Live Dashboard: task stats, charts (daily activity, status/types pie, latency), prompt/task history, cost,
  provider health, Coding Companion preview, Trust Center, features, Second Brain and Phone Companion;
- Audit log: every task + tool call + portal action with status, latency ms, model, task id and error/details;
- Agent portal: owner profile (Deepanshu Sharma), memory add/remove, Second Brain sources (folders, PDFs,
  websites, GitHub repos), local PDF uploads and local search — plus a complete "About my agent" view.

The page opens without a login form (auto-login cookie `deep_dash_session` set on GET `/`); API requests are only
accepted from localhost, and POSTs must be same-origin JSON. Nothing is exposed to the network: the server binds
127.0.0.1 by default. Feature switch: Settings -> Features -> Live Dashboard (VANI_LIVE_DASHBOARD).
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import features, natural_voice, fast_voice
from .vault import data_dir

PORT = int(os.environ.get("VANI_LIVE_PORT") or 47840)
REPORTS_DIR = data_dir() / "reports"
TOKEN_FILE = data_dir() / "dashboard_token.txt"

_STATE: dict = {"server": None, "port": 0, "lock": threading.RLock(), "token": "", "version": "portal-v36"}
_CONTROL: dict = {"state": None, "command": None, "stop": None, "restart": None, "reload_ai": None,
                  "remote_only": None, "remote_only_state": None}
MAX_BODY = 46 * 1024 * 1024  # enough for a 30 MB PDF encoded as base64 JSON


def _truthy_env(name: str) -> bool:
    return str(os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on", "enabled")


def _lan_enabled() -> bool:
    """Opt-in LAN access for the portal/PWA (VANI_LIVE_LAN=true). Off by default: localhost only."""
    return _truthy_env("VANI_LIVE_LAN")


def _lan_ip() -> str:
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return "127.0.0.1"


def _lan_url() -> str:
    """Phone URL for this portal when LAN access is enabled (includes the access token), else ''."""
    if not _lan_enabled() or not _STATE.get("port"):
        return ""
    return f"http://{_lan_ip()}:{_STATE['port']}/?token={session_token()}"


def dashboard_url_for_phone() -> str:
    """LAN dashboard URL usable from a phone ('' unless VANI_LIVE_LAN + this server is running)."""
    return _lan_url() if (_lan_enabled() and _STATE.get("server") is not None and _STATE.get("port")) else ""


def public_phone_url() -> str:
    """Verified public HTTPS pairing link (tunnel URL + phone token); '' when the tunnel is down/stale.

    0.34.4: re-probes a stale Quick Tunnel URL first — cloudflared can stay alive after its trycloudflare
    hostname stops resolving, and offering that dead URL in the QR made phone pairing fail.
    0.39.0: the probe runs in a daemon thread — a dead-DNS gethostbyname() on Windows can hang for many seconds
    and must never block the dashboard /api/portal response; cached health updates as soon as the probe ends."""
    try:
        from . import tunnel as _tunnel, phone as _phone
        try:
            import threading
            threading.Thread(target=_tunnel.refresh_health, kwargs={"max_age": 15.0, "timeout": 3.0},
                             daemon=True, name="deep-tunnel-probe").start()
        except Exception:
            pass
        ts = _tunnel.status()
        url = str(ts.get("url") or "").rstrip("/")
        if ts.get("state") == "running" and ts.get("health") == "ok" and url and _phone.running():
            return f"{url}/?token={_phone.token()}"
    except Exception:
        pass
    return ""


def primary_phone_url() -> str:
    """Best pairing link for the phone right now: verified public HTTPS tunnel, otherwise LAN."""
    try:
        from . import phone as _phone
        return public_phone_url() or (_phone.url(with_token=True, lan=True) if _phone.running() else "")
    except Exception:
        return ""


def _parse_due(body: dict) -> float:
    """Reminder due time from ``due`` (ISO/local string, epoch) or ``minutes`` from now."""
    from datetime import datetime
    raw = body.get("due")
    if raw not in (None, ""):
        if isinstance(raw, (int, float)):
            return float(raw)
        s = str(raw).strip().replace("T", " ")
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return time.mktime(time.strptime(s[:19], fmt))
            except Exception:
                continue
        try:
            return datetime.fromisoformat(str(raw).strip()).timestamp()
        except Exception as e:
            raise ValueError("Use a due time like 2026-12-21T18:30 or minutes from now.") from e
    mins = body.get("minutes")
    if mins not in (None, ""):
        try:
            m = float(mins)
        except (TypeError, ValueError) as e:
            raise ValueError("minutes must be a number.") from e
        if m <= 0 or m > 60 * 24 * 30:
            raise ValueError("minutes must be between 1 and 43200.")
        return time.time() + m * 60
    raise ValueError("Give a reminder time (due) or minutes from now.")


def _parse_days(body: dict) -> list[int] | None:
    """Weekday list for a routine (0=Monday .. 6=Sunday) or a friendly mode string."""
    days = body.get("days")
    if isinstance(days, str):
        d = days.strip().lower()
        if d in ("", "daily", "every day", "everyday", "all"):
            return None
        if d in ("weekdays", "mon-fri", "mon to fri"):
            return [0, 1, 2, 3, 4]
        if d in ("weekends", "sat-sun", "sat sun"):
            return [5, 6]
        if d.isdigit() and 0 <= int(d) <= 6:
            return [int(d)]
        raise ValueError("days must be a list of weekday numbers 0-6 or weekdays/weekends/daily.")
    if days in (None, ""):
        return None
    try:
        out = sorted({int(x) for x in days})
    except (TypeError, ValueError) as e:
        raise ValueError("days must be a list of weekday numbers 0-6.") from e
    if any(x < 0 or x > 6 for x in out):
        raise ValueError("days must be weekday numbers 0 (Monday) to 6 (Sunday).")
    return out or None


_MANIFEST: dict = {
    "name": "Deep — Personal Agent Portal", "short_name": "Deep",
    "description": "Deepanshu Sharma's local AI agent: dashboard, Command Center, Second Brain and routines.",
    "start_url": "/", "scope": "/", "display": "standalone", "orientation": "any",
    "background_color": "#070b14", "theme_color": "#0f1729",
    "icons": [{"src": "/pwa-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
              {"src": "/pwa-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}],
}

_SW = r"""// Deep portal service worker: network-first for pages and API, cached shell for offline viewing.
const CACHE = 'deep-portal-v36';
self.addEventListener('install', e => { self.skipWaiting(); });
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  const u = new URL(req.url);
  if (req.method !== 'GET' || u.origin !== location.origin) return;
  if (u.pathname === '/sw.js') return;
  if (u.pathname.startsWith('/api/')) {
    e.respondWith(fetch(req).catch(() => new Response(JSON.stringify({ok: false, error: 'Deep is offline on this PC'}),
      {status: 503, headers: {'Content-Type': 'application/json'}})));
    return;
  }
  e.respondWith(fetch(req).then(r => {
    if (r && r.ok) { const copy = r.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
    return r;
  }).catch(async () => (await caches.match(req)) ||
    new Response('<!doctype html><meta name="viewport" content="width=device-width"><body style="background:#070b14;color:#e5e7eb;font:14px Segoe UI;padding:24px"><h2>Deep is offline</h2><p>Start Deep on your PC, then reload this page.</p></body>',
      {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8'}})));
});
"""


def configure(*, state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
              remote_only_state=None, task_resume=None, use_voice=None) -> None:
    """Register live-app callbacks: Command Center (state/command/stop), Restart Deep, AI reload, remote-only mode, task resume."""
    with _STATE["lock"]:
        if use_voice is not None:
            _CONTROL["use_voice"] = use_voice
        if state is not None:
            _CONTROL["state"] = state
        if command is not None:
            _CONTROL["command"] = command
        if stop is not None:
            _CONTROL["stop"] = stop
        if restart is not None:
            _CONTROL["restart"] = restart
        if reload_ai is not None:
            _CONTROL["reload_ai"] = reload_ai
        if remote_only is not None:
            _CONTROL["remote_only"] = remote_only
        if remote_only_state is not None:
            _CONTROL["remote_only_state"] = remote_only_state
        if task_resume is not None:
            _CONTROL["task_resume"] = task_resume


# ---- 0.19.0: dashboard Settings, Features A-Z and phone-link configuration ----
_HOTKEY_ENVS: dict[str, tuple[str, str]] = {
    "listen": ("VANI_HOTKEY", "ctrl+alt+space"),
    "stop": ("VANI_STOP_HOTKEY", "ctrl+alt+x"),
    "type": ("VANI_TYPE_HOTKEY", "ctrl+alt+t"),
    "orb": ("VANI_ORB_HOTKEY", "ctrl+alt+h"),
    "quit": ("VANI_QUIT_HOTKEY", "ctrl+alt+9"),
    "dashboard": ("VANI_DASHBOARD_HOTKEY", "ctrl+alt+d"),
    "appshot": ("VANI_APPSHOT_HOTKEY", "ctrl+alt+s"),
}
_SETTINGS_BOOLS: dict[str, str] = {
    "orb_visible": "VANI_ORB_VISIBLE", "startup_greeting": "VANI_STARTUP_GREETING",
    "fast_voice": "VANI_FAST_VOICE",
    "greeting_speak": "VANI_GREETING_SPEAK", "live_screen": "VANI_LIVE_SCREEN", "speak": "VANI_SPEAK",
    "double_esc": "VANI_DOUBLE_ESC",
}
_RESTART_ENVS: set[str] = {
    "VANI_PROVIDER", "VANI_BASE_URL", "VANI_FALLBACK", "VANI_FALLBACK_ORDER", "VANI_LISTEN", "VANI_TALK",
    "VANI_FAST_VOICE", "VANI_VOICE", "VANI_NATURAL_VOICE", "VANI_VOICE_STYLE",
    "VANI_MIC_DEVICE", "VANI_MIC_SENSITIVITY", "VANI_WAKE_MODEL", "GEMINI_VOICE", "VANI_ACTION_SPEED",
    "VANI_WHISPER_MODEL", "VANI_UI_LANG",
} | {v[0] for v in _HOTKEY_ENVS.values()}
_PHONE_FIELDS: dict[str, tuple[str, bool]] = {
    "telegram_token": ("VANI_TELEGRAM_TOKEN", True), "telegram_chat": ("VANI_TELEGRAM_CHAT", False),
    "telegram_allowed_chats": ("VANI_TELEGRAM_ALLOWED_CHATS", False),
    "whatsapp_token": ("VANI_WHATSAPP_TOKEN", True), "whatsapp_phone_id": ("VANI_WHATSAPP_PHONE_ID", False),
    "whatsapp_to": ("VANI_WHATSAPP_TO", False),
}
_MIC_CACHE: dict = {"at": 0.0, "items": None}
_CHROME_CACHE: dict = {"at": 0.0, "items": None}


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _env_num(name: str, default: float = 0.0) -> float:
    try:
        return float(os.environ.get(name) or default)
    except (TypeError, ValueError):
        return float(default)


def _ultra_mode() -> str:
    """Deep Ultra mode: auto (default), on (smart brain first for complex tasks) or off (no auto-escalation)."""
    v = (os.environ.get("VANI_ULTRA") or "auto").strip().lower()
    return v if v in ("auto", "on", "off") else "auto"


def _as_bool(value, name: str = "value") -> bool:
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on"):
        return True
    if s in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false.")


def _as_float(value, name: str, lo: float | None = None, hi: float | None = None) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number.") from None
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError(f"{name} must be a finite number.")
    if lo is not None and v < lo:
        raise ValueError(f"{name} must be at least {lo}.")
    if hi is not None and v > hi:
        raise ValueError(f"{name} must be at most {hi}.")
    return v


def _mic_devices() -> list[str]:
    now = time.time()
    if _MIC_CACHE.get("items") is None or now - float(_MIC_CACHE.get("at") or 0) > 60:
        items: list[str] = []
        try:
            import sounddevice as sd
            seen: set[str] = set()
            for dev in sd.query_devices():
                if dev.get("max_input_channels", 0) > 0:
                    nm = (dev.get("name") or "").strip()
                    if nm and nm not in seen:
                        seen.add(nm)
                        items.append(nm[:70])
        except Exception:
            items = []
        _MIC_CACHE.update(at=now, items=items)
    return list(_MIC_CACHE.get("items") or [])


def _chrome_profiles() -> list[dict]:
    now = time.time()
    if _CHROME_CACHE.get("items") is None or now - float(_CHROME_CACHE.get("at") or 0) > 60:
        items: list[dict] = []
        try:
            from .chrome_profiles import list_profiles
            items = [{"name": getattr(x, "name", ""), "email": getattr(x, "email", "")} for x in list_profiles()]
        except Exception:
            items = []
        _CHROME_CACHE.update(at=now, items=items)
    return list(_CHROME_CACHE.get("items") or [])


def _settings_snapshot() -> dict:
    """Safe snapshot for the dashboard Settings tab: saved API keys/tokens appear only as *_set flags."""
    import vani.providers as prov
    from .gemini import VOICES
    from .language import REPLY_LANGUAGE_OPTIONS
    from . import i18n as _i18n
    env = os.environ.get
    try:  # 0.22.1: AI mode shortcut (paid OpenCode DeepSeek only vs free fallback chain)
        from . import aimode as _aimode
        ai_mode = _aimode.state()
    except Exception:
        ai_mode = {"preset": "custom", "quality": False, "mode": "free", "error": True}
    providers = []
    for p in prov.PROVIDERS:
        opts = list(p.model_options) or [p.default_model]
        cur = prov.provider_model(p, env)
        if cur and cur not in opts:
            opts.insert(0, cur)
        providers.append({"id": p.id, "name": p.name, "key_env": p.key_envs[0],
                          "key_set": bool(prov.provider_key(p, env)), "model_env": p.model_env,
                          "model": cur, "default_model": p.default_model, "model_options": opts,
                          "note": p.note, "base_env": p.base_env or "", "base": prov.provider_base(p, env) or ""})
    hotkeys = {k: ((env(en) or default).strip() or default) for k, (en, default) in _HOTKEY_ENVS.items()}
    return {
        "provider": prov.resolve_pid(env("VANI_PROVIDER")) or prov.default_primary(env),
        "ai_mode": ai_mode,
        "providers": providers,
        "base_url": env("VANI_BASE_URL") or "",
        "fallback": prov.fallback_enabled(env),
        "fallback_order": env("VANI_FALLBACK_ORDER") or "",
        "hotkeys": hotkeys,
        "hotkey_labels": {"listen": "Listen now", "stop": "Stop current work", "type": "Type to Deep",
                          "orb": "Show / hide orb", "quit": "Quit Deep", "dashboard": "Open dashboard",
                          "appshot": "Share this window (Appshot)"},
        "listen": ("local" if (env("VANI_LISTEN") or "gemini").lower() in ("local", "whisper")
                   else ("gemini" if (env("VANI_TALK") or "true").lower() in ("1", "true", "yes", "on") else "hybrid")),
        "mic_device": env("VANI_MIC_DEVICE") or "",
        "mic_devices": _mic_devices(),
        "mic_sensitivity": (env("VANI_MIC_SENSITIVITY") or "high").strip().lower() or "high",
        "wake_model": (env("VANI_WAKE_MODEL") or "tiny").strip() or "tiny",
        "followup": _env_num("VANI_FOLLOWUP", 10.0),
        "reply_language": (env("VANI_REPLY_LANGUAGE") or "auto").strip().lower() or "auto",
        "custom_instructions": (env("VANI_CUSTOM_INSTRUCTIONS") or "").replace("\\n", "\n"),
        "orb_visible": _env_bool("VANI_ORB_VISIBLE", True),
        "startup_greeting": _env_bool("VANI_STARTUP_GREETING", True),
        "greeting_speak": _env_bool("VANI_GREETING_SPEAK", True),
        "live_screen": _env_bool("VANI_LIVE_SCREEN", True),
        "speak": _env_bool("VANI_SPEAK", False),
        "double_esc": _env_bool("VANI_DOUBLE_ESC", True),
        "action_speed": (env("VANI_ACTION_SPEED") or "balanced").strip().lower() or "balanced",
        "ultra": _ultra_mode(),
        "strong_model": env("VANI_STRONG_MODEL") or "",
        "smart_model": env("VANI_SMART_MODEL") or "",
        "daily_budget": _env_num("VANI_DAILY_BUDGET", 0.0),
        "hourly_budget": _env_num("VANI_HOURLY_BUDGET", 0.0),
        "fast_voice": fast_voice.enabled(),
        "voice_engine": (env("VANI_VOICE") or "gemini").lower(),
        "voice_profile": (env("VANI_NATURAL_VOICE") or natural_voice.DEFAULT).lower(),
        "voice_engines": [{"value": k, "label": v} for k, v in natural_voice.ENGINES.items()],
        "voice_profiles": [{"value": k, "label": v.label} for k, v in natural_voice.PROFILES.items()],
        "voice": env("GEMINI_VOICE") or "Kore",
        "voice_style": env("VANI_VOICE_STYLE") or "",
        "voices": [{"name": k, "gender": v[0], "style": v[1]} for k, v in VOICES.items()],
        "whisper_model": env("VANI_WHISPER_MODEL") or "small",
        "whisper_beam": max(1, min(5, int(_env_num("VANI_WHISPER_BEAM", 2)))),
        "chrome_profile": env("VANI_CHROME_PROFILE") or "",
        "chrome_profiles": _chrome_profiles(),
        "ui_lang": env("VANI_UI_LANG") or "en",
        "options": {
            "reply_languages": [{"value": code, "label": label} for label, code in REPLY_LANGUAGE_OPTIONS],
            "ui_languages": [{"value": code, "label": label} for label, code in getattr(_i18n, "LANGS", [("English", "en")])],
            "action_speeds": [{"value": "deliberate", "label": "Deliberate — slower, easier to follow"},
                              {"value": "balanced", "label": "Balanced (default)"},
                              {"value": "fast", "label": "Fast — quickest"}],
            "mic_sensitivity": [{"value": "high", "label": "High — picks up soft speech"},
                                {"value": "normal", "label": "Normal"}, {"value": "low", "label": "Low — noisy room"}],
            "ultra_modes": [{"value": "auto", "label": "Auto — strong model for hard tasks when set"},
                            {"value": "on", "label": "On — deep brain first for complex tasks"},
                            {"value": "off", "label": "Off — never auto-escalate"}],
            "wake_models": [{"value": "tiny", "label": "Tiny — fastest (recommended)"},
                            {"value": "base", "label": "Base — a little more accurate"},
                            {"value": "same", "label": "Same as speech model"}],
            "listen": [{"value": "gemini", "label": "Gemini Live — fastest, live voice conversation (any language)"},
                       {"value": "hybrid", "label": "Gemini fast (hybrid) — local wake word + streaming Gemini transcription, agent replies"},
                       {"value": "local", "label": "Whisper on this PC — fully offline (slower on CPU)"}],
        },
    }


def apply_settings(body: dict) -> dict:
    """Validate and save the dashboard Settings form to .env. API keys are write-only: never echoed/logged."""
    if not isinstance(body, dict):
        raise ValueError("settings body must be an object")
    from .config import save_setting
    from .hotkeys import parse_hotkey
    from .language import normalize_reply_language
    from .gemini import VOICES
    import vani.providers as prov
    updates: dict[str, str] = {}
    secrets: set[str] = set()

    def stage(name: str, value: str, secret: bool = False) -> None:
        updates[name] = str(value)
        if secret:
            secrets.add(name)

    if "provider" in body:
        pid = prov.resolve_pid(str(body.get("provider") or ""))
        if not pid:
            raise ValueError("Unknown provider id.")
        stage("VANI_PROVIDER", pid)
    if body.get("models") is not None:
        if not isinstance(body["models"], dict):
            raise ValueError("models must be an object")
        for pid, model in body["models"].items():
            p = prov.BY_ID.get(str(pid))
            if p is None:
                raise ValueError(f"Unknown provider: {pid}")
            m = str(model or "").strip()
            if not m:
                continue
            if len(m) > 120:
                raise ValueError("Model name is too long.")
            if p.id == "opencode" and m not in prov.OPENCODE_MODELS:
                raise ValueError("OpenCode model must be deepseek-v4.1-flash or deepseek-v4-pro.")
            stage(p.model_env, m)
    if body.get("keys") is not None:
        if not isinstance(body["keys"], dict):
            raise ValueError("keys must be an object")
        for pid, key in body["keys"].items():
            p = prov.BY_ID.get(str(pid))
            if p is None:
                raise ValueError(f"Unknown provider: {pid}")
            k = str(key or "").strip()
            if not k:
                continue  # empty = keep the saved key
            if len(k) > 512:
                raise ValueError("API key is too long.")
            stage(p.key_envs[0], k, secret=True)
    if "base_url" in body:
        v = str(body.get("base_url") or "").strip()
        if v and not v.startswith(("http://", "https://")):
            raise ValueError("Custom base URL must start with http:// or https://")
        stage("VANI_BASE_URL", v[:300])
    if "fallback" in body:
        stage("VANI_FALLBACK", "true" if _as_bool(body["fallback"], "fallback") else "false")
    if "fallback_order" in body:
        raw = str(body.get("fallback_order") or "").strip()
        if len(raw) > 300:
            raise ValueError("Fallback order is too long.")
        order: list[str] = []
        for tok in re.split(r"[,\s]+", raw):
            pid = prov.resolve_pid(tok) if tok else None
            if pid and pid not in order:
                order.append(pid)
        stage("VANI_FALLBACK_ORDER", ",".join(order))
    if body.get("hotkeys") is not None:
        if not isinstance(body["hotkeys"], dict):
            raise ValueError("hotkeys must be an object")
        given: dict[str, str] = {}
        for key, raw in body["hotkeys"].items():
            if key not in _HOTKEY_ENVS:
                continue
            spec = str(raw or "").strip().lower()
            if not spec or parse_hotkey(spec) is None:
                raise ValueError(f"Invalid shortcut for {key}: {raw!r} — use e.g. ctrl+alt+d")
            given[key] = spec
        if given:
            all_specs = {k: (os.environ.get(en) or default).strip().lower() for k, (en, default) in _HOTKEY_ENVS.items()}
            all_specs.update(given)
            seen: dict[str, str] = {}
            for key, spec in all_specs.items():
                if spec in seen:
                    raise ValueError(f"Shortcut {spec} is set twice ({seen[spec]} and {key}) — use different shortcuts.")
                seen[spec] = key
            for key, spec in given.items():
                stage(_HOTKEY_ENVS[key][0], spec)
    if "listen" in body:
        val = str(body.get("listen") or "").strip().lower()
        if val not in ("gemini", "hybrid", "local"):
            raise ValueError("listen must be gemini, hybrid or local")
        stage("VANI_LISTEN", "local" if val == "local" else "gemini")
        # gemini = live voice conversation (VANI_TALK=true); hybrid & local keep agent replies (VANI_TALK=false)
        stage("VANI_TALK", "true" if val == "gemini" else "false")
    if "mic_device" in body:
        stage("VANI_MIC_DEVICE", str(body.get("mic_device") or "").strip()[:200])
    if "mic_sensitivity" in body:
        val = str(body.get("mic_sensitivity") or "").strip().lower()
        if val not in ("high", "normal", "low"):
            raise ValueError("mic_sensitivity must be high, normal or low")
        stage("VANI_MIC_SENSITIVITY", val)
    if "wake_model" in body:
        val = str(body.get("wake_model") or "").strip().lower()
        if val not in ("tiny", "base", "same"):
            raise ValueError("wake_model must be tiny, base or same")
        stage("VANI_WAKE_MODEL", val)
    if "followup" in body:
        stage("VANI_FOLLOWUP", f"{_as_float(body['followup'], 'followup', 0.0, 60.0):g}")
    if "reply_language" in body:
        stage("VANI_REPLY_LANGUAGE", normalize_reply_language(str(body.get("reply_language") or "auto")))
    if "custom_instructions" in body:
        txt = str(body.get("custom_instructions") or "").replace("\r\n", "\n").strip()
        if len(txt) > 4000:
            raise ValueError("Custom instructions are too long (limit 4000 characters).")
        stage("VANI_CUSTOM_INSTRUCTIONS", txt.replace("\n", "\\n"))
    for field, env_name in _SETTINGS_BOOLS.items():
        if field in body:
            stage(env_name, "true" if _as_bool(body[field], field) else "false")
    if "action_speed" in body:
        val = str(body.get("action_speed") or "").strip().lower()
        val = {"slow": "deliberate", "quick": "fast"}.get(val, val)
        if val not in ("deliberate", "balanced", "fast"):
            raise ValueError("action_speed must be deliberate, balanced or fast")
        stage("VANI_ACTION_SPEED", val)
    if "ultra" in body:
        val = str(body.get("ultra") or "auto").strip().lower()
        if val not in ("auto", "on", "off"):
            raise ValueError("ultra must be auto, on or off")
        if val != _ultra_mode():  # "auto" while unset is the default: don't write a .env line for a no-op
            stage("VANI_ULTRA", val)
    for field, env_name in (("strong_model", "VANI_STRONG_MODEL"), ("smart_model", "VANI_SMART_MODEL")):
        if field in body:
            val = str(body.get(field) or "").strip()
            if len(val) > 120:
                raise ValueError(f"{field} is too long (limit 120 characters).")
            if val.lower() in ("off", "none", "0", "false", "no"):
                val = ""
            stage(env_name, val)
    for key, var, choices in (("voice_engine", "VANI_VOICE", natural_voice.ENGINES),
                              ("voice_profile", "VANI_NATURAL_VOICE", natural_voice.PROFILES)):
        if key in body:
            value = str(body[key]).lower()
            if value not in choices:
                raise ValueError("Unknown voice setting")
            stage(var, value)
    if "voice" in body:
        want = str(body.get("voice") or "").strip()
        canon = next((k for k in VOICES if k.lower() == want.lower()), None)
        if not canon:
            raise ValueError("Unknown Gemini voice.")
        stage("GEMINI_VOICE", canon)
    if "voice_style" in body:
        stage("VANI_VOICE_STYLE", str(body.get("voice_style") or "").strip()[:300])
    for field, env_name in (("daily_budget", "VANI_DAILY_BUDGET"), ("hourly_budget", "VANI_HOURLY_BUDGET")):
        if field in body:
            stage(env_name, f"{_as_float(body[field], field, 0.0, 10000.0):g}")
    if "chrome_profile" in body:
        stage("VANI_CHROME_PROFILE", str(body.get("chrome_profile") or "").strip()[:200])
    if "whisper_model" in body:
        val = str(body.get("whisper_model") or "").strip()
        if not val or len(val) > 40:
            raise ValueError("whisper_model must be 1-40 characters")
        stage("VANI_WHISPER_MODEL", val)
    if "whisper_beam" in body:
        stage("VANI_WHISPER_BEAM", str(int(_as_float(body["whisper_beam"], "whisper_beam", 1, 5))))
    if "ui_lang" in body:
        val = str(body.get("ui_lang") or "en").strip().lower()
        if val not in ("en", "hi", "hinglish"):
            raise ValueError("ui_lang must be en, hi or hinglish")
        stage("VANI_UI_LANG", val)
    saved: list[str] = []
    for name, value in updates.items():
        if name in secrets or (os.environ.get(name) or "") != value:
            save_setting(name, value)
            saved.append(name)
    saved = sorted(set(saved))
    try:
        from . import dashboard
        dashboard.record_event("settings", "portal settings", ", ".join(saved) if saved else "no changes",
                               status="ok", duration_ms=0.0)
    except Exception:
        pass
    restart_envs = (_RESTART_ENVS | {p.model_env for p in prov.PROVIDERS}
                    | {e for p in prov.PROVIDERS for e in p.key_envs})
    return {"ok": True, "saved": saved, "restart_required": any(n in restart_envs for n in saved),
            "settings": _settings_snapshot()}


def _features_detail() -> list[dict]:
    return [{"id": f.id, "label": f.label, "group": f.group, "env": f.env, "default": bool(f.default),
             "enabled": bool(features.on(f.id)), "help": f.help} for f in features.FEATURES]


def apply_feature(body: dict) -> dict:
    """Toggle one feature switch from the dashboard (saved to .env immediately)."""
    if not isinstance(body, dict):
        raise ValueError("feature body must be an object")
    fid = str(body.get("id") or "").strip()
    if fid not in features.BY_ID:
        raise ValueError("Unknown feature id.")
    enabled = _as_bool(body.get("enabled"), "enabled")
    features.set_feature(fid, enabled)
    try:
        from . import dashboard
        dashboard.record_event("features", f"{fid} -> {'on' if enabled else 'off'}", features.BY_ID[fid].label,
                               status="ok", duration_ms=0.0)
    except Exception:
        pass
    return {"ok": True, "id": fid, "enabled": bool(features.on(fid)), "features_detail": _features_detail(),
            "note": "Feature switch saved. Most switches apply immediately; services started at boot "
                    "(dashboard, phone companion, Telegram bot) apply after Restart Deep."}


def _phone_config_snapshot() -> dict:
    env = os.environ.get
    return {"telegram": {"token_set": bool((env("VANI_TELEGRAM_TOKEN") or "").strip()),
                         "chat_set": bool((env("VANI_TELEGRAM_CHAT") or "").strip()),
                         "allowed_set": bool((env("VANI_TELEGRAM_ALLOWED_CHATS") or "").strip())},
            "whatsapp": {"token_set": bool((env("VANI_WHATSAPP_TOKEN") or "").strip()),
                         "phone_id_set": bool((env("VANI_WHATSAPP_PHONE_ID") or "").strip()),
                         "to_set": bool((env("VANI_WHATSAPP_TO") or "").strip())}}


def _telegram_active() -> bool:
    try:
        from . import remote
        return bool(remote.telegram_active())
    except Exception:
        return False


def _restart_telegram_bot() -> bool:
    """Apply saved Telegram settings to the running bot when Deep's command callback is registered."""
    try:
        from . import remote
        remote.stop_telegram()
        if not features.on("telegram_bot"):
            return False
        token = (os.environ.get("VANI_TELEGRAM_TOKEN") or "").strip()
        chat = (os.environ.get("VANI_TELEGRAM_CHAT") or "").strip()
        allowed = (os.environ.get("VANI_TELEGRAM_ALLOWED_CHATS") or "").strip()
        cb = _CONTROL.get("command")
        if token and (chat or allowed) and callable(cb):
            return remote.start_telegram(cb) is not None
    except Exception as e:
        print(f"[telegram] restart: {type(e).__name__}: {str(e)[:100]}")
    return False


def apply_phone_settings(body: dict) -> dict:
    """Save Telegram/WhatsApp notification settings from the dashboard (tokens are write-only)."""
    if not isinstance(body, dict):
        raise ValueError("phone settings body must be an object")
    from .config import save_setting
    updates: dict[str, str] = {}
    for field, (env_name, secret) in _PHONE_FIELDS.items():
        if field not in body:
            continue
        val = str(body.get(field) or "").strip()
        if secret and not val:
            continue  # empty token field = keep the saved token
        if len(val) > 400:
            raise ValueError(f"{field} is too long.")
        updates[env_name] = val
    clear = body.get("clear") or []
    if isinstance(clear, str):
        clear = [clear]
    if not isinstance(clear, list):
        raise ValueError("clear must be a list")
    for item in clear:
        key = str(item or "").strip().lower()
        if key == "telegram":
            targets = ("telegram_token", "telegram_chat", "telegram_allowed_chats")
        elif key == "whatsapp":
            targets = ("whatsapp_token", "whatsapp_phone_id", "whatsapp_to")
        elif key in _PHONE_FIELDS:
            targets = (key,)
        else:
            continue
        for f in targets:
            updates[_PHONE_FIELDS[f][0]] = ""
    secret_envs = {env for env, secret in _PHONE_FIELDS.values() if secret}
    saved: list[str] = []
    for env_name, value in updates.items():
        if (os.environ.get(env_name) or "") != value or (value and env_name in secret_envs):
            save_setting(env_name, value)
            saved.append(env_name)
    saved = sorted(set(saved))
    active = _restart_telegram_bot()
    try:
        from . import dashboard
        dashboard.record_event("phone", "phone settings", ", ".join(saved) if saved else "no changes",
                               status="ok", duration_ms=0.0)
    except Exception:
        pass
    return {"ok": True, "saved": saved, "telegram_active": bool(active), "phone_config": _phone_config_snapshot()}


def _command_state() -> dict:
    base = {"busy": False, "queued": 0, "active_tasks": [], "paused": False, "talk_open": False,
            "state": "idle", "model": "", "provider": "", "ready": False}
    try:
        from . import trust
        base["paused"] = bool(trust.paused())
    except Exception:
        pass
    cb = _CONTROL.get("state")
    if callable(cb):
        try:
            extra = cb()
            if isinstance(extra, dict):
                base.update(extra)
                base["ready"] = True
        except Exception as e:
            base["error"] = f"{type(e).__name__}: {str(e)[:160]}"
    return base


def _version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:
        return "?"


def session_token() -> str:
    """Stable local session token (auto-login cookie / optional ?token= for manual sharing)."""
    with _STATE["lock"]:
        if _STATE.get("token"):
            return _STATE["token"]
        t = (os.environ.get("VANI_DASH_TOKEN") or "").strip()
        if not t:
            try:
                t = TOKEN_FILE.read_text(encoding="utf-8").strip()
            except OSError:
                t = ""
        if not t:
            t = secrets.token_urlsafe(24)
            try:
                TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
                TOKEN_FILE.write_text(t, encoding="utf-8")
            except OSError:
                pass
        _STATE["token"] = t
        return t


def _cost() -> dict:
    today = time.strftime("%Y-%m-%d")
    out = {"today": 0.0, "hour": 0.0, "by_model": {}, "limits": {"day": 0.0, "hour": 0.0}}
    try:
        from . import usage
        out["today"] = round(usage.spent(), 4)
        out["hour"] = round(usage.spent(3600), 4)
        lim = usage.limits()
        out["limits"] = {"day": lim["day_usd"], "hour": lim["hour_usd"]}
        rows = usage.LOG.read_text(encoding="utf-8").splitlines()[1:]
        for line in rows:
            if not line.startswith(today):
                continue
            parts = line.rsplit(",", 1)
            if len(parts) != 2:
                continue
            try:
                usd = float(parts[1])
            except ValueError:
                continue
            model = line.split(",")[1] if line.count(",") >= 2 else "unknown"
            e = out["by_model"].setdefault(model, {"usd": 0.0, "calls": 0})
            e["usd"] = round(e["usd"] + usd, 5)
            e["calls"] += 1
    except Exception:
        pass
    return out


def snapshot(q: str = "") -> dict:
    """Legacy dashboard snapshot (kept compatible; extended with audit/analytics)."""
    out: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": time.time(), "version": _version()}
    try:
        from . import dashboard
        out["stats"] = dashboard.stats(7)
        tasks = dashboard.recent_tasks(limit=120)
        ql = (q or "").strip().lower()
        if ql:
            tasks = [t for t in tasks if ql in f"{t.get('command', '')} {t.get('answer', '')} {t.get('status', '')} "
                                                 f"{t.get('task_type', '')} {t.get('model', '')}".lower()]
        out["tasks"] = tasks[:80]
        out["learned"] = {"shortcuts": len(dashboard.list_aliases()), "habits": len(dashboard.habits())}
        out["analytics"] = dashboard.analytics(14)
        out["audit"] = dashboard.audit_log(limit=50)
    except Exception as e:
        out["tasks_error"] = str(e)[:160]
    out["cost"] = _cost()
    try:
        from . import router
        out["providers"] = router.snapshot()
    except Exception:
        out["providers"] = []
    try:  # 0.38.0: crash-proof task journal summary
        from . import task_journal as _tj
        out["task_resume"] = _tj.summary()
    except Exception as e:
        out["task_resume"] = {"enabled": False, "counts": {}, "interrupted": [], "recent": [], "error": str(e)[:120]}
    try:
        from . import health
        h = (health._bench_load().get("history") or [])
        out["benchmark"] = h[-1] if h else None
        out["benchmark_history"] = [{"ts": x["ts"], "passed": x["passed"], "total": x["total"], "ms": x["ms"]}
                                    for x in h[-10:]]
    except Exception:
        out["benchmark"] = None
    try:
        from . import coding
        c = coding.current()
        st = c.status() if c else None
        out["coding"] = st
        out["coding_preview"] = c.preview_text() if c else ""
    except Exception:
        out["coding"] = None
    try:
        from . import trust
        out["trust"] = {"rules": trust.list_rules(), "audit": trust.recent_audit(15), "paused": trust.paused()}
    except Exception:
        out["trust"] = None
    try:
        from . import second_brain
        out["second_brain"] = second_brain.stats()
    except Exception:
        out["second_brain"] = None
    try:
        feats = features.snapshot()
        out["features"] = {"enabled": [k for k, v in feats.items() if v], "disabled": [k for k, v in feats.items() if not v],
                           "total": len(feats)}
    except Exception:
        out["features"] = None
    try:
        from . import phone
        out["phone"] = {"running": phone.running(), "url": phone.url(lan=True) if phone.running() else ""}
    except Exception:
        out["phone"] = None
    return out


def _deskflow_snapshot() -> dict:
    """0.40.0: editable plans/previews + pending approvals for the portal (sanitized metadata only)."""
    try:
        from . import deskflow as _df
        flows = [_df.preview(r) for r in _df.all_flows()[:6]]
        active = next((f for f in flows if f.get("status") in
                       ("draft", "ready", "running", "paused", "awaiting_confirmation", "needs_verification")), None)
        return {"enabled": bool(_df.enabled()), "active": active, "latest": flows[0] if flows else None, "flows": flows,
                "uploads": [f.get("pending") for f in flows if f.get("pending")],
                "budget": {"incremental_usd": 0.0, "policy": "local + OpenCode Go + verified free only"}}
    except Exception as e:
        return {"enabled": False, "active": None, "flows": [], "uploads": [], "error": str(e)[:120]}


def portal_snapshot(days: int = 14) -> dict:
    """Everything the unified portal needs: owner, memory, sources, tasks, audit log, charts, agent info."""
    try:
        days = max(1, min(int(days or 14), 90))
    except (TypeError, ValueError):
        days = 14
    out: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": time.time(), "version": _version(),
                 "portal": _STATE.get("version", "portal-v36"), "range_days": days}
    try:
        from . import owner
        out["owner"] = owner.portal_owner()
        out["greeting"] = owner.greeting()
    except Exception as e:
        out["owner"] = {"name": "Owner", "error": str(e)[:160]}
        out["greeting"] = "Hello, how are you? I'm created by you. What kind of help do you need today?"
    try:
        from . import vault
        out["memory"] = [{"key": k, "value": v} for k, v in vault.default_vault().list_all(limit=1000)]
    except Exception as e:
        out["memory"] = []
        out["memory_error"] = str(e)[:160]
    try:
        from . import profile
        out["profile"] = profile.get_profile()
    except Exception:
        out["profile"] = {}
    try:
        from . import second_brain
        out["sources"] = second_brain.list_sources()
        out["second_brain"] = second_brain.stats()
    except Exception as e:
        out["sources"] = []
        out["second_brain"] = {"error": str(e)[:160]}
    try:
        from . import dashboard
        out["stats"] = dashboard.stats(7)
        out["tasks"] = dashboard.recent_tasks(limit=250)
        out["audit"] = dashboard.audit_log(limit=300)
        out["analytics"] = dashboard.analytics(days)
        out["voice_turns"] = dashboard.voice_transcript(limit=160)
        out["voice_stats"] = dashboard.voice_stats()
        out["audit_counts"] = {
            "total": len(out["audit"]),
            "ok": sum(1 for a in out["audit"] if a.get("status") in ("ok", "done")),
            "failed": sum(1 for a in out["audit"] if a.get("status") in ("failed", "error")),
            "blocked": sum(1 for a in out["audit"] if a.get("status") == "blocked"),
        }
    except Exception as e:
        out["stats"] = {}
        out["tasks"] = []
        out["audit"] = []
        out["analytics"] = {"days": [], "status": {}, "types": {}, "sources": {}, "prompts": [],
                            "latency": {"avg_ms": 0, "p95_ms": 0, "max_ms": 0, "total_ms": 0}}
        out["voice_turns"] = []
        out["voice_stats"] = {"turns": 0, "sessions": 0, "avg_latency_ms": 0, "cost_usd": 0, "recent_sessions": []}
        out["tasks_error"] = str(e)[:160]
    out["cost"] = _cost()
    out["command_center"] = _command_state()
    try:
        from . import profile as _profile
        out["form_mappings"] = _profile.list_mappings()
        out["profile_fields"] = [{"key": k, "label": lbl} for k, lbl in _profile.FIELDS.items()]
    except Exception:
        out["form_mappings"] = []
        out["profile_fields"] = []
    try:
        from . import router
        out["providers"] = router.snapshot()
    except Exception:
        out["providers"] = []
    try:  # 0.52.0 self-improving memory snapshot (mistake lessons, frequent commands, old task docs count)
        from . import evolve as _evolve
        out["evolve"] = _evolve.snapshot()
    except Exception as e:
        out["evolve"] = {"lessons": 0, "frequent": 0, "task_docs": 0, "error": str(e)[:120]}
    # ---- 0.17.0: quota/router, privacy, today (reminders/routines/jobs), PWA ----
    try:
        from . import privacy as _privacy
        out["privacy"] = _privacy.snapshot()
    except Exception as e:
        out["privacy"] = {"enabled": False, "blocked": [], "categories": [], "error": str(e)[:120]}
    try:
        from . import router as _router
        import vani.providers as _prov
        _chain = [{"id": e["id"], "model": e["model"], "name": e.get("name", "")}
                  for e in _prov.provider_chain(os.environ)]
        out["quota"] = _router.quota_report(days=7, chain=_chain)
        out["routing"] = _router.route_plan(_chain, "")
    except Exception as e:
        out["quota"] = {"providers": [], "totals": {}, "smart": {}, "error": str(e)[:160]}
        out["routing"] = {}
    try:
        from . import watchers as _watchers
        _wi = _watchers.manager().items()
        out["reminders"] = sorted(_wi.get("reminders", []), key=lambda r: float(r.get("due") or 0))
        out["routines"] = _wi.get("routines", [])
        out["watchers"] = _wi.get("watchers", [])
    except Exception as e:
        out["reminders"], out["routines"], out["watchers"] = [], [], []
        out["watchers_error"] = str(e)[:120]
    try:  # 0.47.0: multi-agent Brain Router (DeepSeek V4.1 complex / free keys / offline Ollama) — never exposes keys
        from . import brain as _brain
        out["brain"] = _brain.snapshot()
    except Exception as e:
        out["brain"] = {"error": str(e)[:120]}
    try:  # 0.46.0: local-only activity stats for the product polish / weekly view (cached, no telemetry)
        from . import activity_stats as _astats
        out["activity"] = _astats.stats()
    except Exception as e:
        out["activity"] = {"error": str(e)[:100]}
    try:  # 0.46.0: paired phone devices (revoke/restore) — tracked from the X-Deep-Device header
        from . import devices as _devices
        out["phone_devices"] = _devices.summary()
    except Exception as e:
        out["phone_devices"] = {"count": 0, "revoked": 0, "devices": [], "error": str(e)[:100]}
    try:  # 0.45.0/0.46.0: mesh VPN (Tailscale/ZeroTier) detection + guided setup for anywhere access without Cloudflare
        from . import meshvpn as _mv
        _port = int((out.get("remote") or {}).get("phone", {}).get("port") or 47830)
        _ms = _mv.status(_port)
        out["mesh_vpn"] = {**_ms, "urls": _ms.get("urls") or []}
    except Exception as e:
        out["mesh_vpn"] = {"tailscale": {"installed": False, "ips": []}, "zerotier": {"installed": False, "ips": []},
                           "urls": [], "error": str(e)[:100]}
    try:  # 0.44.0: Auto Research schedules (daily/fixed time → cited docs → phone)
        from . import research_schedule as _rsched
        out["research_schedules"] = _rsched.list_schedules()
        out["research_scheduler"] = {"tick_seconds": int(_rsched.DEFAULT_TICK_S),
                                     "catchup_minutes": int(_rsched.DEFAULT_CATCHUP_MIN),
                                     "quiet_hours": str(os.environ.get("VANI_QUIET_HOURS") or ""),
                                     "retry_default": 1}
    except Exception as e:
        out["research_schedules"] = []
        out["research_scheduler"] = {"error": str(e)[:120]}
    try:
        from . import career as _career
        _apps = _career.list_applications()
        _now = time.time()
        for _a in _apps:
            try:
                _at = time.mktime(time.strptime(str(_a.get("applied_at") or "")[:19], "%Y-%m-%d %H:%M:%S"))
                _a["age_days"] = max(0, int((_now - _at) // 86400))
            except Exception:
                _a["age_days"] = 0
            _a["followup"] = _a.get("status") == "applied" and _a["age_days"] >= 7
        out["jobs"] = _apps
        out["job_stats"] = _career.stats()
    except Exception:
        out["jobs"], out["job_stats"] = [], {}
    try:
        from . import second_brain as _sb2
        out["github_token"] = _sb2.github_token_status()
    except Exception:
        out["github_token"] = {"configured": False, "source": ""}
    try:
        from . import briefing as _briefing
        out["briefing"] = _briefing.morning_briefing()
    except Exception as e:
        out["briefing"] = {"text": f"Briefing unavailable: {str(e)[:160]}", "items": [], "error": str(e)[:160]}
    out["pwa"] = {"manifest": "/manifest.webmanifest", "service_worker": "/sw.js", "lan_enabled": _lan_enabled(),
                  "lan_url": _lan_url()}
    try:
        feats = features.snapshot()
        out["features"] = {"enabled": [k for k, v in feats.items() if v],
                           "disabled": [k for k, v in feats.items() if not v], "total": len(feats)}
    except Exception:
        out["features"] = None
    try:
        import vani.providers as prov
        from . import config
        cfg = config.load_config()
        chain = prov.provider_chain(os.environ)
        from . import owner as _owner
        out["agent"] = {
            "name": "Deep", "version": _version(), "owner": _owner.OWNER_NAME,
            "creator": _owner.OWNER_CREATOR, "website": _owner.OWNER_WEBSITE,
            "provider": cfg.provider, "model": cfg.model, "base_url": cfg.base_url,
            "chain": [{"id": e["id"], "model": e["model"], "name": e.get("name", "")} for e in chain],
            "reply_language": getattr(cfg, "reply_language", "auto"),
            "orb_visible": bool(getattr(cfg, "orb_visible", True)),
            "live_screen": bool(getattr(cfg, "live_screen", True)),
            "budgets": {"day": _cost()["limits"].get("day", 0.0), "hour": _cost()["limits"].get("hour", 0.0)},
            "features_enabled": len([1 for v in features.snapshot().values() if v]),
            "features_total": len(features.snapshot()),
        }
    except Exception as e:
        out["agent"] = {"name": "Deep", "version": _version(), "error": str(e)[:160]}
    try:
        from . import context
        fg = context.foreground()
        out["current_window"] = (f'"{fg.get("title", "")}" ({fg.get("exe", "")})' if fg else "desktop / shell")
        out["open_windows"] = context.open_windows(8)
    except Exception:
        out["current_window"] = ""
        out["open_windows"] = []
    try:
        from . import phone
        out["phone"] = {"running": phone.running(), "url": phone.url(lan=True) if phone.running() else ""}
    except Exception:
        out["phone"] = None
    try:
        from . import trust
        out["trust"] = {"paused": trust.paused(), "rules": len(trust.list_rules())}
    except Exception:
        out["trust"] = None
    # ---- 0.18.0 advanced packs ----
    try:
        from . import modes as _modes
        out["modes"] = _modes.snapshot()
    except Exception:
        out["modes"] = {"mode": "normal", "auto": "normal", "dnd": False}
    try:
        from . import ownerlock as _ol
        out["ownerlock"] = _ol.status()
    except Exception as e:
        out["ownerlock"] = {"enabled": False, "error": str(e)[:120]}
    try:
        from . import voiceprint as _vp
        out["voiceprint"] = _vp.status()
    except Exception:
        out["voiceprint"] = {"enrolled": False}
    try:
        from . import wellness as _well
        _ws = _well.stats()
        out["wellness"] = {**_ws, "text": _well.text()}
    except Exception:
        out["wellness"] = {"seconds": 0, "text": ""}
    try:
        from . import workflows as _wf
        out["workflows"] = _wf.export_all() if _wf.features_on_workflow_board() else []
    except Exception:
        out["workflows"] = []
    try:
        from . import voicegames as _vg
        out["voicegame"] = _vg.status()
    except Exception:
        out["voicegame"] = {"active": False}
    try:
        from . import phone as _phone, remote as _remote
        _purl = _phone.url(with_token=True, lan=True) if _phone.running() else ""
        _rs = _remote.remote_status()
        _plink = _phone.link_status()
        try:
            _am = _phone.apk_meta()
            _plink["apk_version"] = str(_am.get("versionName") or "")
            _plink["apk_sha256"] = str(_am.get("sha256") or "")[:16]
        except Exception:
            pass
        try:
            from . import android_agent as _ag
            _plink["agent"] = _ag.status()
        except Exception:
            _plink["agent"] = {"connected": False, "state": "idle", "enabled": False}
        try:  # 0.34.0 phone live screen watch (watch state only; frames are served by /api/portal/phone-screen.jpg)
            _plink["screen_watch"] = _phone.screen_watch_status()
        except Exception:
            _plink["screen_watch"] = {"watch": False, "streaming": False, "fresh": False, "frames": 0, "mirror": False}
        try:
            from . import tunnel as _tunnel, remote_desktop as _rd
            _pub = public_phone_url()  # 0.34.4: re-verifies a stale public tunnel before offering it
            _ts = {k: v for k, v in _tunnel.status().items() if k != "tail"}
            _ts["public_pair_url"] = _pub
            _rds = _rd.status()
        except Exception:
            _ts = {"state": "off", "running": False, "url": "", "error": "", "public_pair_url": ""}
            _rds = {"enabled": False}
        out["remote"] = {"phone_url": _purl, "public_url": _ts.get("public_pair_url") or "",
                         "phone_running": bool(_phone.running()),
                         "qr_url": "/api/portal/qr.png?target=phone", "qr_available": bool(_rs.get("qr_available")),
                         "lan_enabled": _lan_enabled(), "phone": _plink, "tunnel": _ts,
                         "remote_desktop": _rds,
                         **{k: v for k, v in _rs.items() if k != "qr_available"}}
        folder = (os.environ.get("VANI_SYNC_DIR") or "").strip()
        out["sync"] = {"folder": folder, "folder_set": bool(folder),
                       "passphrase_set": bool((os.environ.get("VANI_SYNC_PASSPHRASE") or "").strip()),
                       "feature": bool(features.on("encrypted_sync"))}
    except Exception as e:
        out["remote"] = {"phone_url": "", "qr_available": False}
        out["sync"] = {"folder_set": False, "passphrase_set": False, "error": str(e)[:120]}
    # ---- 0.19.0: Settings tab, Features A-Z toggles and phone-link config (safe snapshots, no keys/tokens) ----
    try:
        out["settings"] = _settings_snapshot()
    except Exception as e:
        out["settings"] = {"error": str(e)[:160]}
    try:
        out["features_detail"] = _features_detail()
    except Exception:
        out["features_detail"] = []
    try:  # 0.28.0: always-on background agent (starts with Windows; no OpenCode/terminal needed)
        from . import always_on as _always_on
        out["always_on"] = _always_on.status()
    except Exception as e:
        out["always_on"] = {"autostart": False, "matches_current": False, "error": str(e)[:120]}
    out["phone_config"] = _phone_config_snapshot()
    try:  # 0.29.0: local Computer History timeline (apps/windows; private windows skipped, local SQLite only)
        from . import computer_history as _ch
        out["computer_history"] = _ch.summary(hours=24, limit=12)
    except Exception:
        out["computer_history"] = {"total": 0, "apps": [], "items": [], "text": "", "collector": False}
    try:  # 0.30.0: multi-monitor displays + MCP client config
        from . import vision as _vision
        out["displays"] = _vision.monitors()
    except Exception:
        out["displays"] = []
    try:
        from . import mcp_client as _mc
        out["mcp_client"] = {"enabled": bool(features.on("mcp_client")), "servers": _mc.server_names()}
    except Exception:
        out["mcp_client"] = {"enabled": False, "servers": []}
    try:  # 0.31.0: token-based connectors (Slack/Notion/GitHub/Telegram) — status only, never tokens
        from . import connectors as _conn
        out["connectors"] = _conn.status()
    except Exception:
        out["connectors"] = []
    out["hotkeys"] = {k: (os.environ.get(v[0]) or v[1]).strip() or v[1] for k, v in _HOTKEY_ENVS.items()}
    # ---- 0.20.0: local metrics, DeepBench latest report and microphone health (safe, local only) ----
    try:
        from . import bench as _bench
        out["bench"] = _bench.latest_summary()
    except Exception:
        out["bench"] = {"available": False}
    try:
        from . import metrics as _metrics
        out["metrics"] = _metrics.summary(7)
    except Exception:
        out["metrics"] = {}
    try:  # 0.38.0: crash-proof task resume (local task journal checkpoints; no messages in the API payload)
        from . import task_journal as _tj
        out["task_resume"] = _tj.summary()
    except Exception as e:
        out["task_resume"] = {"enabled": False, "counts": {}, "interrupted": [], "recent": [], "error": str(e)[:120]}
    out["deskflow"] = _deskflow_snapshot()  # 0.40.0 desktop upgrade plans + approvals
    try:
        from . import listener as _listener
        out["mic"] = _listener.mic_status()
        out["quick_voice_timing"] = fast_voice.timing()
    except Exception:
        out["mic"] = {"state": "unknown"}
    try:  # 0.21.0 safety review mode + recent metadata-only journal rows
        from . import safety_review as _safety
        out["safety"] = _safety.summary(8)
    except Exception:
        out["safety"] = {"mode": "smart", "recent": [], "denied_recent": 0, "total_recent": 0}
    try:  # 0.22.0: Missions (Deep Dots) — durable goals, templates and counts
        from . import missions as _missions
        out["missions"] = {**_missions.summary(), "enabled": bool(features.on("missions"))}
    except Exception:
        out["missions"] = {"items": [], "templates": [], "counts": {}, "text": "", "enabled": False}
    try:  # 0.24.0: Deep UI hidden (remote-only mode) — phone still controls the PC
        _ros = _CONTROL.get("remote_only_state")
        out["remote_only"] = bool(_ros()) if callable(_ros) else False
    except Exception:
        out["remote_only"] = False
    return out


def session_report_md(save: bool = True) -> str:
    """Markdown session/status report (saved to %LOCALAPPDATA%\\Vani\\reports\\session-<time>.md)."""
    s = snapshot()
    lines = [f"# Deep session report — {s['time']} (v{s['version']})", ""]
    if s.get("trust", {}) and s["trust"].get("paused"):
        lines += ["**Deep is PAUSED** — new AI tasks wait until resumed.", ""]
    st = s.get("stats") or {}
    lines += ["## Tasks (7 days)", f"- {st.get('total', 0)} tasks, {st.get('success_rate', 0)}% done, "
              f"{st.get('total_seconds', 0)} s total ({st.get('avg_seconds', 0)} s average)", ""]
    lim = s["cost"].get("limits") or {}
    day_lim = "no limit" if not lim.get("day") else f"${lim['day']:.2f}"
    hour_lim = "no limit" if not lim.get("hour") else f"${lim['hour']:.2f}"
    lines += ["## Cost", f"- Today: ${s['cost']['today']:.4f} (limit: {day_lim}); "
              f"last hour: ${s['cost']['hour']:.4f} (limit: {hour_lim})"]
    for m, e in sorted((s["cost"].get("by_model") or {}).items(), key=lambda kv: -kv[1]["usd"])[:8]:
        lines.append(f"- {m}: ${e['usd']:.4f} ({e['calls']} call(s))")
    lines += ["", "## Providers"]
    for p in s.get("providers") or []:
        lines.append(f"- {p['model']}: {p['ok']} ok / {p['fail']} failed · avg {p['avg_latency_ms']} ms"
                     + (f" · cooling {p['cooldown_s']}s" if p["cooling"] else "")
                     + (f" · last: {p['last_error'][:80]}" if p["last_error"] else ""))
    if not s.get("providers"):
        lines.append("- no AI calls recorded yet")
    if s.get("coding"):
        c = s["coding"]
        lines += ["", "## Coding Companion", f"- {s.get('coding_preview', '')}", f"- project: {c.get('root', '')}",
                  f"- tests: {c.get('tests')} · attempts: {c.get('attempts')}/{c.get('max_retries')}"]
        if c.get("latest_error"):
            lines.append(f"- latest error: {c['latest_error'][:300]}")
    if s.get("benchmark"):
        b = s["benchmark"]
        lines += ["", "## Benchmark", f"- {b['passed']}/{b['total']} passed in {b['ms']} ms ({b['ts']})"]
    if s.get("features"):
        f = s["features"]
        lines += ["", "## Features", f"- {len(f['enabled'])}/{f['total']} enabled; off: " + (", ".join(f["disabled"]) or "none")]
    if s.get("trust") and s["trust"].get("audit"):
        lines += ["", "## Recent actions"]
        for a in s["trust"]["audit"][:10]:
            lines.append(f"- {a['ts']} {a['action']} {a['target'][:60]} — {'blocked' if a['blocked'] else ('ok' if a['ok'] else 'failed')}")
    if s.get("second_brain"):
        sb = s["second_brain"]
        lines += ["", "## Second Brain", f"- {sb.get('documents', 0)} document(s), {sb.get('managed_sources', 0)} managed source(s)"]
    if s.get("audit"):
        lines += ["", "## Recent audit log"]
        for a in s["audit"][:15]:
            lines.append(f"- {a['ts']} [{a.get('status')}] {a.get('kind')}: {a.get('name', '')[:70]} "
                         f"({a.get('duration_ms', 0)} ms) — {str(a.get('detail', ''))[:100]}")
    if s.get("tasks"):
        lines += ["", "## Recent tasks"]
        for t in s["tasks"][:15]:
            lines.append(f"- {t['ts']} [{t['status']}] {t['command'][:70]} ({t['duration_s']} s, {t.get('task_type', '')}) → {t['answer'][:90]}")
    text = "\n".join(lines).rstrip() + "\n"
    if save:
        try:
            REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            path = REPORTS_DIR / f"session-{time.strftime('%Y%m%d-%H%M%S')}.md"
            path.write_text(text, encoding="utf-8")
            text = text.rstrip() + f"\n\nSaved to {path}\n"
        except OSError as e:
            print(f"[live] report save: {e}")
    return text


def export_report() -> Path:
    return REPORTS_DIR / f"session-{time.strftime('%Y%m%d-%H%M%S')}.md"


def ingest_task(command: str, answer: str, status: str = "done", duration_s: float = 0.0) -> bool:
    """Auto-ingest a finished task into the Second Brain so everything Deep does stays searchable."""
    if not features.on("live_dashboard"):
        return False
    try:
        from . import second_brain
        body = f"Command: {command}\nStatus: {status}\nDuration: {duration_s:.1f} s\n\nAnswer:\n{answer}"
        import hashlib
        h = hashlib.sha1((command + "\n" + answer).encode("utf-8", "replace")).hexdigest()[:16]
        key = f"task-{time.strftime('%Y%m%d')}-{h}"
        ok = second_brain.ingest_text(f"Task: {(command or '')[:80]}", body, kind="task", source="live-dashboard", key=key)
        try:  # 0.52.0: bounded task memory — only the newest 120 task docs are kept once the list passes 150
            if second_brain.count_kind("task") > 150:
                second_brain.purge_kind("task", keep_newest=120)
        except Exception:
            pass
        return ok
    except Exception as e:
        print(f"[live] ingest task: {e}")
        return False


_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deep — Live Dashboard · Agent Portal of Deepanshu Sharma</title><meta name="legacy-api" content="/api/dashboard">
<link rel="manifest" href="/manifest.webmanifest"><link rel="icon" href="/favicon.ico"><link rel="apple-touch-icon" href="/pwa-192.png">
<meta name="theme-color" content="#0f1729"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><style>
:root{color-scheme:dark;--bg:#070b14;--panel:#0f1729;--panel2:#111c33;--line:#22314f;--tx:#e5e7eb;--mut:#8b9bb4;
--gold:#e8c56b;--ind:#6366f1;--cy:#22d3ee;--ok:#34d399;--bad:#f87171;--warn:#fbbf24}
*{box-sizing:border-box}body{margin:0;font:14px/1.5 Segoe UI,system-ui,sans-serif;background:radial-gradient(1100px 500px at 85% -10%,#1a2548 0,transparent 60%),var(--bg);color:var(--tx)}
a{color:#a5b4fc}header{padding:18px 24px;background:rgba(12,19,36,.92);border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center;gap:14px;flex-wrap:wrap;position:sticky;top:0;z-index:5;backdrop-filter:blur(8px)}
h1{font-size:22px;margin:0;letter-spacing:.2px}h1 span{color:var(--gold)}.muted{color:var(--mut)}.small{font-size:12px}
.wrap{padding:18px 24px;max-width:1420px;margin:auto}.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(158px,1fr));gap:12px;margin-bottom:16px}
.card{background:linear-gradient(180deg,var(--panel2),var(--panel));border:1px solid var(--line);border-radius:16px;padding:13px 15px}.card .v{font-size:23px;font-weight:750;margin-top:3px}.card .k{font-size:11px;color:var(--mut);text-transform:uppercase;letter-spacing:.07em}
.grid{display:grid;grid-template-columns:1.35fr 1fr;gap:16px}@media(max-width:1050px){.grid{grid-template-columns:1fr}}
.grid3{display:grid;grid-template-columns:1fr 1fr 1fr;gap:16px}@media(max-width:1050px){.grid3{grid-template-columns:1fr}}
section{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:15px 17px;margin-bottom:16px}
h2{font-size:13px;margin:0 0 11px;color:#c7d2fe;text-transform:uppercase;letter-spacing:.08em}h3{font-size:13px;margin:12px 0 6px;color:#9fb0c9}
table{width:100%;border-collapse:collapse}td,th{padding:7px 8px;border-bottom:1px solid #1e2c46;text-align:left;vertical-align:top;font-size:13px}
th{color:#9fb0c9;font-size:11px;text-transform:uppercase;letter-spacing:.05em}a{text-decoration:none}a:hover{text-decoration:underline}
.pill{padding:1px 8px;border-radius:999px;font-size:11px;font-weight:650;background:#26344d;white-space:nowrap}.pill.done,.pill.ok{background:#064e3b;color:#6ee7b7}.pill.failed,.pill.error{background:#7f1d1d;color:#fecaca}.pill.stopped,.pill.warn,.pill.blocked{background:#78350f;color:#fde68a}
.btn{padding:8px 12px;border-radius:9px;border:0;background:var(--ind);color:#fff;font-weight:650;cursor:pointer}.btn.gray{background:#26344d;color:#e5e7eb}.btn.red{background:#7f1d1d}.btn.small{padding:4px 9px;font-size:12px}
input,textarea,select{padding:9px 11px;border-radius:9px;border:1px solid #2b3a55;background:#081020;color:var(--tx);font:inherit}input[type=file]{padding:6px}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}nav.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:0 0 16px 0}
nav.tabs button{padding:8px 14px;border-radius:999px;border:1px solid var(--line);background:#0d172b;color:#b9c6dc;cursor:pointer;font-weight:650}
nav.tabs button.active{background:linear-gradient(90deg,#4f46e5,#7c3aed);color:#fff;border-color:transparent}
.tab{display:none}.tab.active{display:block}
pre{white-space:pre-wrap;font:12px/1.5 Consolas,monospace;background:#081020;border:1px solid var(--line);border-radius:10px;padding:10px;max-height:360px;overflow:auto}
.chartbox{min-height:210px}.legend{display:flex;gap:12px;flex-wrap:wrap;margin-top:8px;font-size:12px}.dot{width:10px;height:10px;border-radius:3px;display:inline-block;margin-right:5px}
.scroll{max-height:480px;overflow:auto}code{background:#081020;border:1px solid var(--line);border-radius:6px;padding:1px 5px;font-size:12px}
.msg{padding:8px 11px;border-radius:9px;background:#0c1c2d;border:1px solid var(--line);margin:8px 0;font-size:12px}.msg.ok{border-color:#065f46}.msg.err{border-color:#7f1d1d;color:#fecaca}
.formgrid{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px;margin-bottom:10px}
textarea{min-height:64px;resize:vertical}
.legend button{border:1px solid #2b3a55;background:#0d172b;color:#cbd5e1;border-radius:999px;padding:2px 9px;font-size:12px;cursor:pointer;display:inline-flex;align-items:center;gap:4px}
.legend button:hover{border-color:#6366f1}
.piecircle{cursor:pointer}
input[type=checkbox]{padding:0;width:16px;height:16px;accent-color:#6366f1}
@media(max-width:720px){header{padding:12px 14px;gap:8px}h1{font-size:18px}.wrap{padding:12px 12px}.cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.card{padding:10px 12px}.card .v{font-size:19px}
nav.tabs{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-bottom:6px;margin-bottom:12px}nav.tabs button{white-space:nowrap;flex:0 0 auto;padding:7px 12px;font-size:13px}
section{padding:12px 12px}td,th{padding:6px 6px;font-size:12px}.scroll{max-height:60vh}.grid{grid-template-columns:1fr}.grid3{grid-template-columns:1fr}}
</style></head><body>
<header><div><h1>Deep <span>— Live Dashboard</span></h1>
<div class="muted small" id="sub">loading… · agent of Deepanshu Sharma</div></div>
<div class="row"><span class="pill ok" id="autologin">Auto-login</span><button class="btn gray" id="hdrAz" title="Everything A-Z">A–Z</button><button class="btn gray" id="hdrSettings" title="Open Settings">Settings</button><a class="btn gray" id="hdrPhone" target="_blank" rel="noopener" style="display:none">Phone link</a><button class="btn gray" id="installBtn" style="display:none">Install app</button><button class="btn gray" id="dl">Download report</button><span class="muted small" id="upd"></span></div></header>
<div class="wrap">
<div class="cards" id="cards"></div>
<nav class="tabs" id="tabs">
 <button data-tab="overview" class="active">Overview & charts</button>
 <button data-tab="az">A–Z index</button>
 <button data-tab="command">Command center</button>
 <button data-tab="today">Today & routines</button>
 <button data-tab="extras">Camera, games & wellness</button>
 <button data-tab="prompts">Prompts & tasks</button>
 <button data-tab="voice">Voice transcript</button>
 <button data-tab="audit">Audit log</button>
 <button data-tab="memory">Memory</button>
 <button data-tab="brain">Brain sources & PDFs</button>
 <button data-tab="forms">Form mapping</button>
 <button data-tab="workflows">Workflows</button>
 <button data-tab="providers">Providers & quota</button>
 <button data-tab="privacy">Privacy</button>
 <button data-tab="features">Features A–Z</button>
 <button data-tab="settings">Settings</button>
 <button data-tab="phone">Phone & sync</button>
 <button data-tab="agent">About my agent</button>
</nav>

<div class="tab active" id="tab-overview">
 <div class="grid">
  <section><h2>Daily activity — last <span id="rangeLabel">14</span> days <select id="rangeDays" style="margin-left:8px;padding:3px 7px;font-size:12px"><option value="7">7 days</option><option value="14" selected>14 days</option><option value="30">30 days</option><option value="90">90 days</option></select></h2><div id="chartDaily" class="chartbox"></div><div class="legend"><span><i class="dot" style="background:#34d399"></i>done</span><span><i class="dot" style="background:#f87171"></i>failed</span><span><i class="dot" style="background:#fbbf24"></i>stopped</span><span><i class="dot" style="background:#64748b"></i>other</span></div><div class="muted small" style="margin-top:6px">Click a pie legend item to filter the Prompts table.</div></section>
  <section><h2>Outcome split</h2><div class="grid3" style="grid-template-columns:1fr 1fr;gap:8px"><div id="chartStatus" class="chartbox"></div><div id="chartTypes" class="chartbox"></div></div></section>
 </div>
 <div class="grid">
  <section><h2>Latency & reliability</h2><div id="latencyBox"></div><h3>Top prompts</h3><div id="topPrompts"></div></section>
  <section><h2>Recent audit events</h2><div id="recentAudit" class="scroll"></div></section>
 </div>
 <div class="grid">
  <section><h2>DeepBench — local benchmark (50 tasks, 8 categories)</h2><div id="benchBox"></div></section>
  <section><h2>Local metrics — last 7 days</h2><div id="metricsBox"></div></section>
 </div>
 <section id="resumeCard"><h2>🛡️ Crash-proof task resume <span class="pill" id="resumePill">—</span></h2><div id="resumeBox" class="muted small"></div><div id="resumeMsg"></div></section> <section><h2>🕘 Computer History — pichhle 24 ghante</h2><div id="histBox" class="muted small"></div></section> <section><h2>🔌 MCP client &amp; Connectors</h2><div id="connBox" class="muted small"></div></section> <section id="reports" style="display:none"><h2>Session report</h2><pre id="reporttext"></pre></section>
</div>

<div class="tab" id="tab-az">
 <section><h2>A–Z index — har tab, feature aur command ek jagah</h2>
  <div class="row"><input id="azQ" placeholder="Search A–Z: camera, phone, privacy, reminder, workflow, settings…" style="flex:1;min-width:240px"><select id="azKind"><option value="">Everything</option><option value="tab">Tabs</option><option value="action">Actions / commands</option><option value="feature">Features</option></select><span class="muted small" id="azCount"></span></div>
  <div class="muted small" style="margin-top:4px">Tab ke liye <b>Open</b>, command ke liye <b>Run</b> (Deep ke queue me jata hai), feature ke liye <b>Open</b> dabao. Dashboard kholne ka shortcut: <b id="azHotkey">Ctrl+Alt+D</b> (Settings me badal sakte ho).</div>
  <div id="azMsg"></div>
  <div id="azList" style="margin-top:10px"></div>
 </section>
</div>

<div class="tab" id="tab-command">
 <section><h2>Command center — send a task to Deep right now</h2>
  <div class="row"><input id="cmdText" placeholder="Type a command for Deep, e.g. 'search my notes for GST' or 'fill this google form'" style="flex:1;min-width:280px"><button class="btn" id="cmdSend">Send to Deep</button><button class="btn gray" id="cmdPlan">Plan long task on PC</button></div>
  <div class="row" style="margin-top:8px">
   <button class="btn gray" id="cmdPause">Pause Deep</button>
   <button class="btn red" id="cmdStop">Stop all tasks</button>
   <span class="muted small" id="cmdStateText"></span>
  </div>
  <div class="muted small" style="margin-top:6px">Commands run through the same local task queue as voice / Phone Companion. Pause blocks new AI tasks; Stop interrupts the running task (voice "stop" or Ctrl+Alt+X also work).</div>
  <div id="cmdMsg"></div>
 </section>
 <div class="grid">
  <section><h2>Live status</h2><div id="cmdStatus"></div></section>
  <section><h2>Active & queued tasks</h2><div id="cmdTasks"></div></section>
 </div>
 <section id="dfCard"><h2>🧭 Desktop Upgrade — editable plan &amp; Run gate <span class="pill" id="dfPill">—</span></h2>
  <div class="muted small" style="margin-bottom:6px">Editable Hinglish transcript + numbered plan preview. <b>Auto Research</b> lane: “Auto research on &lt;topic&gt; aur PDF bana ke phone bhejo” — cited report + DOCX/PDF/XLSX phone Files tab par, bina Arena/manual step ke (local + public reads). Baaki plans ke liye kuch bhi execute nahi hota jab tak focused <b>▶ Run plan</b> ya text field ke bahar deliberate Enter na ho. Har upload ke liye alag <b>Allow once</b>. $0 incremental policy: local + OpenCode Go + verified-free only.</div>
  <textarea id="dfTranscript" rows="3" placeholder="e.g. Auto research on climate finance 2026 aur PDF bana ke phone bhejo… ya Open Arena, go to Agent, and prepare a dissertation on ESG reporting from 2000 to 2026" style="width:100%;box-sizing:border-box" autocomplete="off"></textarea>
  <div class="row" style="margin-top:6px;gap:6px;flex-wrap:wrap"><button id="dfDraft" class="btn">Preview plan</button><button id="dfSave" class="btn gray">Save edits</button><button id="dfRun" class="btn good">▶ Run plan</button><button id="dfPause" class="btn gray">Pause</button><button id="dfResume" class="btn gray">Resume</button><button id="dfCancel" class="btn red">Cancel</button></div>
  <div id="dfMsg"></div><div id="dfSteps" class="small" style="margin-top:8px"></div><div id="dfTimeline" class="muted small" style="margin-top:6px"></div>
 </section>
</div>

<div class="tab" id="tab-today">
 <div class="grid">
  <section><h2>Morning briefing <button class="btn gray small" id="briefRefresh" style="margin-left:8px">Refresh</button></h2>
   <div class="muted small" style="margin-bottom:6px">Local, zero AI calls: reminders, routines, job follow-ups, task health and source freshness.</div>
   <pre id="briefText" style="max-height:420px">Loading…</pre>
   <div class="row" style="margin-top:8px;gap:6px"><span class="pill" id="modePill">Mode: normal</span><button class="btn gray small" data-mode="study">Study</button><button class="btn gray small" data-mode="work">Work</button><button class="btn gray small" data-mode="meeting">Meeting</button><button class="btn gray small" data-mode="auto">Auto</button></div>
   <div id="wellnessBox" class="muted small" style="margin-top:6px"></div>
  </section>
  <section><h2>Reminders & routines</h2>
   <h3 style="margin-top:0">Add a reminder</h3>
   <div class="row"><input id="remText" placeholder="Remind me to…" style="flex:1;min-width:180px"><input id="remDue" type="datetime-local" title="When"><button class="btn" id="remAdd">Add reminder</button></div>
   <div class="row" style="margin-top:6px"><span class="muted small">or in minutes:</span><input id="remMin" type="number" min="1" max="43200" placeholder="30" style="width:92px"><span class="muted small">(if no date/time is set, minutes from now is used)</span></div>
   <div id="remMsg"></div>
   <h3>Reminders (<span id="remCount">0</span>)</h3><div class="scroll" style="max-height:200px"><table><thead><tr><th>When</th><th>What</th><th></th></tr></thead><tbody id="remRows"></tbody></table></div>
   <h3>Add a routine</h3>
   <div class="row"><input id="rtName" placeholder="Name (e.g. Morning start)" style="width:170px"><input id="rtTime" type="time" value="09:00"><select id="rtDays" title="Repeat"><option value="daily">Every day</option><option value="weekdays">Weekdays (Mon–Fri)</option><option value="weekends">Weekends</option><option value="0">Mondays</option><option value="1">Tuesdays</option><option value="2">Wednesdays</option><option value="3">Thursdays</option><option value="4">Fridays</option><option value="5">Saturdays</option><option value="6">Sundays</option></select></div>
   <div class="row" style="margin-top:6px"><input id="rtCmd" placeholder="Command to run, e.g. morning briefing" style="flex:1;min-width:200px"><button class="btn" id="rtAdd">Add routine</button></div>
   <div id="rtMsg"></div>
   <h3>Routines (<span id="rtCount">0</span>)</h3><div class="scroll" style="max-height:200px"><table><thead><tr><th>Time</th><th>Name / command</th><th>Days</th><th></th></tr></thead><tbody id="rtRows"></tbody></table></div>
  </section>
 </div>
 <section id="rsCard"><h2>🧭 Auto Research schedules <span class="pill" id="rsPill">—</span></h2>
  <div class="muted small" style="margin-bottom:6px">Roz subah / fixed time / weekdays / monthly / one-time Auto Research: cited report (Word/PDF/Excel + <b>one-pager + charts</b>) → phone Files tab + notification. PC soya ho to <b>2 ghante</b> tak catch-up; ek occurrence ek hi baar; fail par <b>auto-retry</b>; <b>delta</b> par sirf naya source aane par report; quiet hours <code>VANI_QUIET_HOURS</code> (e.g. 22:00-07:00). Voice/type: “Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo”.</div>
  <div class="row" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
   <label class="small" style="flex:1;min-width:220px">Topic<br><input id="rsTopic" placeholder="e.g. climate finance 2026" style="width:100%;box-sizing:border-box" autocomplete="off"></label>
   <label class="small">Time<br><input id="rsTime" type="time" value="08:00"></label>
   <label class="small">Repeat<br><select id="rsDays"><option value="daily">Every day</option><option value="weekdays">Weekdays (Mon–Fri)</option><option value="weekends">Weekends (Sat–Sun)</option><option value="mon,wed,fri">Mon / Wed / Fri</option><option value="tue,thu,sat">Tue / Thu / Sat</option><option value="monthly">Monthly (day N)</option><option value="once">Once (date)</option></select></label>
   <label class="small">Files<br><select id="rsFormats"><option value="docx,pdf">Word + PDF</option><option value="docx,pdf,xlsx">Word + PDF + Excel</option><option value="xlsx">Excel only</option></select></label>
   <label class="small">Style<br><select id="rsStyle"><option value="APA 7">APA 7</option><option value="MLA">MLA</option></select></label>
   <button class="btn good" id="rsAdd">Add schedule</button>
  </div>
  <div class="row" style="margin-top:6px;gap:8px;flex-wrap:wrap;align-items:center">
   <label class="small">Monthly day (1–31)<br><input id="rsMonthDay" type="number" min="1" max="31" placeholder="e.g. 5" style="width:96px"></label>
   <label class="small">Once date<br><input id="rsDate" type="date"></label>
   <label class="small">Language<br><select id="rsLang"><option value="english">English</option><option value="hinglish">Hinglish</option></select></label>
   <label class="small">Template<br><select id="rsTemplate"><option value="report">Report</option><option value="brief">Executive brief</option><option value="memo">Memo</option><option value="assignment">Assignment</option></select></label>
   <label class="small" style="display:inline-flex;align-items:center;gap:5px"><input id="rsOnlyNew" type="checkbox"> Sirf naya content aane par bhejo (delta)</label>
  </div>
  <div class="row" style="margin-top:6px;gap:8px;flex-wrap:wrap;align-items:center">
   <span class="muted small"><b>Tray app band / PC sleep?</b> Windows Task Scheduler har 15 min <code>vani --schedule-once</code> chalayega — same catch-up + claim lock.</span>
   <button class="btn gray small" id="rsTaskInstall">Install Task Scheduler task</button>
   <button class="btn gray small" id="rsTaskStatus">Task status</button>
  </div>
  <div class="muted tiny" id="rsTaskInfo" style="margin-top:3px"></div>
  <div id="rsMsg"></div>
  <div class="scroll" style="max-height:280px;margin-top:8px"><table><thead><tr><th>#</th><th>When</th><th>Topic / files</th><th>Last run</th><th>Actions</th></tr></thead><tbody id="rsRows"></tbody></table></div>
 </section>
 <section id="brainCard"><h2>🧠 Multi-agent Brain Router <span class="pill" id="brPill">—</span></h2>
  <div class="muted small" style="margin-bottom:6px">Complex tasks → <b>DeepSeek V4.1</b> (OpenCode Go) supervisor/planner; normal/subtasks → <b>free brain keys</b> (other configured providers); offline/local → Ollama model. A <b>Supervisor → Workers → Writer → Critic</b> team plans, runs subtasks, and delivers a verified final answer. Strong calls are budget-capped per task.</div>
  <div class="row" style="gap:8px;flex-wrap:wrap;align-items:flex-end">
   <label class="small">Brain mode<br><select id="brMode"><option value="auto">Auto (complex → DeepSeek V4.1, rest → free/offline)</option><option value="strong">Always DeepSeek first (budgeted)</option><option value="free">Free keys only (+ offline fallback)</option><option value="offline">Offline model only (Ollama)</option></select></label>
   <label class="small">Complex model<br><select id="brComplex"><option value="deepseek-v4.1-flash">DeepSeek V4.1 Flash</option><option value="deepseek-v4-pro">DeepSeek V4 Pro (separate balance)</option></select></label>
   <label class="small">Strong calls / task<br><input id="brCap" type="number" min="0" max="12" value="3" style="width:84px"></label>
   <label class="small">Max subagents<br><input id="brSubs" type="number" min="1" max="4" value="2" style="width:76px"></label>
   <label class="small" style="display:inline-flex;align-items:center;gap:5px"><input id="brMulti" type="checkbox" checked> Multi-agent team</label>
   <label class="small" style="display:inline-flex;align-items:center;gap:5px"><input id="brVerify" type="checkbox" checked> Critic / verifier</label>
  </div>
  <div class="row" style="gap:8px;flex-wrap:wrap;align-items:flex-end;margin-top:6px">
   <label class="small" style="min-width:240px">Offline model URL (Ollama OpenAI-compatible)<br><input id="brOffUrl" placeholder="http://127.0.0.1:11434/v1" style="width:100%;box-sizing:border-box" autocomplete="off"></label>
   <label class="small">Offline model<br><input id="brOffModel" placeholder="qwen3:4b" style="width:170px" autocomplete="off"></label>
   <button class="btn good small" id="brSave">Save brain settings</button>
   <button class="btn gray small" id="brTest">Test offline model</button>
  </div>
  <div class="muted small" id="brInfo" style="margin-top:6px"></div>
  <div class="row" style="margin-top:6px;gap:8px;flex-wrap:wrap"><input id="brGoal" placeholder="Goal e.g. Compare UPI fraud trends 2026 and draft an action plan" style="flex:1;min-width:240px"><button class="btn small" id="brRun">▶ Run verified team task</button></div>
  <div class="muted small" id="brMsg"></div>
  <pre id="brOut" style="display:none;white-space:pre-wrap;background:#0b1220;border:1px solid #26364f;border-radius:8px;padding:8px;max-height:240px;overflow:auto;font-size:12px"></pre>
 </section>
 <section id="evolveCard"><h2>🧬 Memory &amp; self-learning <span class="pill" id="evPill">—</span></h2>
  <div class="muted small" id="evInfo">Self-improving memory: frequent commands + verified answers, lessons from mistakes (never repeated for similar tasks), old task docs hidden from fresh commands unless you ask "last time".</div>
  <div class="row" style="margin-top:6px;gap:8px;flex-wrap:wrap">
   <button class="btn gray small" id="evFreq">Frequently asked</button>
   <button class="btn gray small" id="evLessons">Mistakes / lessons</button>
   <button class="btn small" id="evForgetTasks">Forget old task memory</button>
   <button class="btn gray small" id="evForgetLessons">Clear lessons</button>
   <button class="btn gray small" id="evClean">Clean old entries</button>
  </div>
  <pre id="evOut" style="display:none;white-space:pre-wrap;background:#0b1220;border:1px solid #26364f;border-radius:8px;padding:8px;max-height:200px;overflow:auto;font-size:12px"></pre>
 </section>
 <section><h2>Job applications & follow-ups</h2>
  <div class="row" style="margin-bottom:8px"><input id="jobCompany" placeholder="Company" style="width:170px"><input id="jobRole" placeholder="Role" style="width:190px"><input id="jobUrl" placeholder="Job URL (optional)" style="flex:1;min-width:180px"><select id="jobStatus"><option value="applied">applied</option><option value="saved">saved</option><option value="interview">interview</option><option value="offer">offer</option><option value="rejected">rejected</option><option value="withdrawn">withdrawn</option></select><button class="btn" id="jobAdd">Track application</button></div>
  <div id="jobMsg"></div>
  <div class="scroll"><table><thead><tr><th>#</th><th>Company / role</th><th>Status</th><th>Age / follow-up</th><th>Notes</th><th></th></tr></thead><tbody id="jobRows"></tbody></table></div>
  <div class="muted small" style="margin-top:6px" id="jobStats"></div>
 </section>
 <section><h2>Missions — Deep Dots (durable goals)</h2>
  <div class="muted small" style="margin-bottom:8px">Saved in missions.json and survive restarts. Recurring missions run one step per scheduled slot; one-off missions finish all steps. Examples: “organize my downloads every morning”, “my screen time daily at 9 am”, “morning briefing weekdays at 08:00”.</div>
  <div class="row" style="margin-bottom:8px"><input id="msnName" placeholder="Mission name (optional)" style="width:190px"><input id="msnText" placeholder="What should it do? e.g. my screen time daily at 9 am" style="flex:1;min-width:260px"><button class="btn" id="msnAdd">Add mission</button></div>
  <div class="row" style="margin-bottom:8px"><span class="muted small">Template:</span><select id="msnTemplate"><option value="">— choose template —</option></select><button class="btn gray small" id="msnAddTpl">Add template</button><span class="muted small" id="msnCount"></span></div>
  <div id="msnMsg"></div>
  <div class="scroll"><table><thead><tr><th>#</th><th>Mission</th><th>Status</th><th>Schedule / next</th><th>Progress</th><th></th></tr></thead><tbody id="msnRows"></tbody></table></div>
  <div class="muted small" style="margin-top:6px">Voice/typing: “start a mission: organize my downloads every morning”, “show my missions”, “run mission &lt;name&gt;”, “pause/resume/delete mission &lt;name&gt;”.</div>
 </section>
</div>

<div class="tab" id="tab-prompts">
 <section><h2>Prompts & agentic tasks</h2>
  <div class="row" style="margin-bottom:9px"><input id="taskQ" placeholder="Search prompt, answer, type, model…" style="min-width:280px">
   <select id="taskStatus"><option value="">All statuses</option><option>done</option><option>failed</option><option>stopped</option></select>
   <select id="taskType"><option value="">All task types</option></select><button class="btn gray small" id="taskCsv">Export CSV</button><span class="muted small" id="taskCount"></span></div>
  <div class="scroll"><table id="taskTable"><thead><tr><th>Time</th><th>Prompt</th><th>Type</th><th>Source</th><th>Model</th><th>Steps / tools</th><th>Latency</th><th>Status</th><th>Result / error</th></tr></thead><tbody id="taskRows"></tbody></table></div>
 </section>
</div>

<div class="tab" id="tab-voice">
 <section><h2>Live voice — transcripts, latency, cost & audit</h2>
  <div id="quickVoiceTiming" class="muted small" style="margin-bottom:12px"></div>
  <div id="voiceStats" class="cards" style="margin-bottom:10px"></div>
  <div class="row" style="margin-bottom:8px"><select id="voiceSession"><option value="">All sessions</option></select><button class="btn gray small" id="voiceRefresh">Refresh</button><span class="muted small">Saved locally in deep.db; each assistant turn is also added to the Audit log (kind: voice).</span></div>
  <div class="row" style="margin:8px 0;padding:8px;border:1px solid #22314f;border-radius:12px"><span class="pill" id="vpState">Voice print: checking…</span><button class="btn gray small" id="vpEnroll">Enroll my voice (4s)</button><button class="btn red small" id="vpClear">Clear</button><span class="muted small">Owner voice print on hone par wake sirf aapki awaaz par hota hai (local only).</span></div>
  <div id="vpMsg"></div>
  <div id="voiceTurns"></div>
 </section>
</div>

<div class="tab" id="tab-audit">
 <section><h2>Audit log — every task, tool and portal action</h2>
  <div class="row" style="margin-bottom:9px"><input id="auditQ" placeholder="Search name, detail, model…" style="min-width:260px">
   <select id="auditKind"><option value="">All kinds</option><option>task</option><option>tool</option><option>memory</option><option>brain</option><option>portal</option><option>autofill</option></select>
   <select id="auditStatus"><option value="">All statuses</option><option>ok</option><option>done</option><option>failed</option><option>blocked</option><option>stopped</option></select>
   <button class="btn gray small" id="auditExport">Export JSON</button><button class="btn gray small" id="auditCsv">Export CSV</button><span class="muted small" id="auditCount"></span></div>
  <div class="scroll"><table><thead><tr><th>Time</th><th>Kind</th><th>Name</th><th>Detail / result</th><th>Status</th><th>Latency</th><th>Model</th><th>Task</th></tr></thead><tbody id="auditRows"></tbody></table></div>
 </section>
</div>

<div class="tab" id="tab-memory">
 <div class="grid">
  <section><h2>Add / update a memory</h2>
   <div class="formgrid"><input id="memKey" placeholder="Key, e.g. favourite colour"><input id="memVal" placeholder="Value"></div>
   <button class="btn" id="memAdd">Remember this</button><div id="memMsg"></div>
   <h3>Owner profile snapshot</h3><div id="profileMini"></div>
  </section>
  <section><h2>How memory works</h2><p class="muted">Memories are stored locally in the encrypted Windows DPAPI vault. Deep retrieves the relevant facts automatically for every task and form autofill; the Second Brain indexes them for local search. Never share your vault or <code>.env</code>.</p>
   <p class="muted small">Owner facts and CV data are seeded once from Deepanshu Sharma's CV and website. Removing an entry here removes it from memory; you can add it again any time.</p></section>
 </div>
 <section><h2>All memories (<span id="memCount">0</span>)</h2>
  <div class="row" style="margin-bottom:8px"><input id="memFilter" placeholder="Filter memories…" style="min-width:260px"></div>
  <div class="scroll"><table><thead><tr><th>Key</th><th>Value</th><th></th></tr></thead><tbody id="memRows"></tbody></table></div>
 </section>
</div>

<div class="tab" id="tab-brain">
 <section><h2>Add sources to the Second Brain</h2>
  <div class="row" style="margin-bottom:8px"><span class="pill" id="ghTokenState">GitHub token: checking…</span><input type="password" id="ghToken" placeholder="Private-repo GitHub token (optional, saved encrypted with DPAPI)" style="flex:1;min-width:220px" autocomplete="off"><button class="btn gray small" id="ghTokenSave">Save token</button><button class="btn gray small" id="ghTokenClear">Clear</button><button class="btn gray small" id="refreshSources">Refresh web sources</button></div>
  <div id="ghTokenMsg"></div>
  <div class="grid">
   <div><h3>GitHub repository</h3><div class="row"><input id="srcGithub" placeholder="owner/repo or https://github.com/owner/repo" style="flex:1;min-width:220px"><button class="btn" id="addGithub">Add GitHub repo</button></div><div class="muted small">Indexes repo info, README, file list and up to 16 small source/doc files locally.</div>
    <h3>Website / URL</h3><div class="row"><input id="srcUrl" placeholder="https://example.com/page" style="flex:1;min-width:220px"><button class="btn" id="addUrl">Add website</button></div>
    <h3>Local folder or file path</h3><div class="row"><input id="srcPath" placeholder="C:\\Users\\you\\Documents\\notes" style="flex:1;min-width:220px"><input id="srcTitle" placeholder="Title (optional)" style="width:150px"><button class="btn" id="addPath">Add path</button></div></div>
   <div><h3>Attach a PDF</h3><div class="row"><input type="file" id="pdfFile" accept="application/pdf,.pdf"><button class="btn" id="addPdf">Upload & index PDF</button></div><div class="muted small">Up to 30 MB. Text PDFs are indexed page by page; scanned/image-only pages use local Windows OCR. The uploaded file is stored encrypted with Windows DPAPI. Deep searches it locally — no web search or AI call needed.</div>
    <h3>Search the local brain</h3><div class="row"><input id="brainQ" placeholder="Ask / search attached PDFs, CV, notes, repos…" style="flex:1;min-width:220px"><button class="btn gray" id="brainSearch">Search locally</button></div><div id="brainResults"></div></div>
  </div>
  <div id="srcMsg"></div>
 </section>
 <section><h2>Indexed sources (<span id="sourceCount">0</span>)</h2>
  <div class="scroll"><table><thead><tr><th>Kind</th><th>Title / location</th><th>Docs</th><th>Status</th><th>Detail</th><th></th></tr></thead><tbody id="sourceRows"></tbody></table></div>
 </section>
 <section><h2>Brain index</h2><div id="brainStats" class="muted"></div></section>
</div>

<div class="tab" id="tab-forms">
 <div class="grid">
  <section><h2>Custom field mapping (Google Forms & any form)</h2>
   <div class="muted small" style="margin-bottom:8px">If a form's question label doesn't match your profile automatically, map it once here. Deep remembers it in the encrypted vault and fills that field next time.</div>
   <div class="row"><input id="mapLabel" placeholder="Form question label, e.g. 'University Roll Number'" style="flex:1;min-width:230px"><select id="mapField"></select><button class="btn" id="mapAdd">Save mapping</button></div>
   <div id="mapMsg"></div>
   <h3>Saved mappings (<span id="mapCount">0</span>)</h3>
   <div class="scroll"><table><thead><tr><th>Form question label</th><th>Profile field</th><th></th></tr></thead><tbody id="mapRows"></tbody></table></div>
  </section>
  <section><h2>How multi-page autofill works</h2>
   <ul class="muted small" style="padding-left:18px;line-height:1.9">
    <li>Open the Google Form (or any form) in Chrome with Deep Bridge connected.</li>
    <li>Say/type <b>"fill this google form"</b>, <b>"fill my details in this form"</b> or send it from the Command Center.</li>
    <li>Deep fills text fields, selects radio / checkbox choices and dropdowns from your saved profile.</li>
    <li>If the page has a <b>Next / Continue / Aage</b> button, Deep clicks it (up to 12 pages) and fills the next page too.</li>
    <li><b>Submit / Send / Clear / Back are never clicked.</b> Payment, bank, password, OTP, Aadhaar, PAN and ID fields are never filled.</li>
    <li>Update profile values by saying "my email is …" or through the Memory tab.</li>
   </ul>
  </section>
 </div>
</div>

<div class="tab" id="tab-providers">
 <section><h2>Smart router — which model handles what</h2><div id="routerInfo"></div>
  <div class="row" style="margin-top:8px"><input id="routeTask" placeholder="Preview routing for a task, e.g. 'refactor my Python project and fix the bug'" style="flex:1;min-width:260px"><button class="btn gray" id="routeCheck">Preview routing</button></div><div id="routeResult"></div>
 </section>
 <section><h2>Provider chain — quota, usage & health</h2><div id="quotaCards" class="cards" style="margin-bottom:10px"></div>
  <div class="scroll"><table><thead><tr><th>#</th><th>Provider</th><th>Model</th><th>Plan</th><th>Calls (7d)</th><th>Cost 7d / today</th><th>Tokens in / out</th><th>OK / fail</th><th>Avg latency</th><th>State</th><th></th></tr></thead><tbody id="quotaRows"></tbody></table></div>
  <div class="muted small" style="margin-top:6px">Usage comes from your local cost log (cost.csv); health from the circuit breaker. Free models (SenseNova public beta, OpenRouter :free) are logged at $0. Cooldowns reset automatically or with the button above.</div>
 </section>
</div>

<div class="tab" id="tab-privacy">
 <div class="grid">
  <section><h2>Cloud sharing control — what AI can see</h2>
   <div class="muted small" style="margin-bottom:8px">Blocked categories are replaced with <code>[hidden]</code> before owner memory, vault facts or Second Brain context is sent to a cloud AI (agent hints, Live voice prompt, local tool results). Local features on this PC (autofill, local search, portal) still use your full data. Settings stay on this PC in <code>privacy.json</code>.</div>
   <div id="privacyList"></div>
   <div class="row" style="margin-top:10px"><button class="btn" id="privacySave">Save privacy rules</button><span class="muted small" id="privacyCounters"></span></div>
   <div id="privacyMsg"></div>
   <h3>Owner lock — sensitive actions ke liye face / voice / PIN</h3>
   <div class="muted small" style="margin-bottom:6px">Payments, messages bhejna, delete ya settings change karne se pehle owner verify hona chahiye. Voice / face / PIN me se jo set karoge wahi chalega.</div>
   <div class="row"><span class="pill" id="olState">Owner lock: checking…</span><button class="btn gray small" id="olEnable">Enable</button><button class="btn gray small" id="olDisable">Disable</button><button class="btn gray small" id="olVerifyFace">Verify face</button><button class="btn gray small" id="olVerifyVoice">Verify voice</button></div>
   <div class="row" style="margin-top:6px"><input type="password" id="olPin" placeholder="4–8 digit PIN" inputmode="numeric" autocomplete="off" style="width:170px"><button class="btn gray small" id="olSetPin">Set PIN</button><button class="btn gray small" id="olVerifyPin">Verify PIN</button><button class="btn gray small" id="olEnrollFace">Enroll face</button></div>
   <div id="olMsg"></div>
  </section>
  <section><h2>How it works</h2>
   <ul class="muted small" style="padding-left:18px;line-height:1.9">
    <li><b>Contact / address / identity / education / work</b> — masks the matching profile values and vault facts in every AI hint and Live prompt.</li>
    <li><b>Owner facts / other vault facts</b> — masks owner.* facts or other remembered facts in cloud prompts.</li>
    <li><b>Second Brain snippets</b> — does not send PDF/CV/notes/repo snippets to cloud AI at all (search_brain answers honestly that they are hidden).</li>
    <li>Form autofill still works locally from your encrypted profile; nothing is masked on this PC's portal.</li>
    <li>Every change is audited (kind <code>privacy</code>).</li>
   </ul>
  </section>
 </div>
</div>

<div class="tab" id="tab-workflows">
 <div class="grid">
  <section><h2>Workflow board — visual step editor</h2>
   <div class="row"><select id="wfSelect" style="min-width:210px"></select><button class="btn gray small" id="wfRun">Run now</button><button class="btn red small" id="wfDelete">Delete</button></div>
   <div id="wfEdit" style="margin-top:8px"></div>
   <div class="row" style="margin-top:6px"><input id="wfName" placeholder="Workflow name (new or existing)" style="flex:1;min-width:180px"><button class="btn gray small" id="wfAddStep">Add step</button><button class="btn" id="wfSave">Save workflow</button></div>
   <div class="row" style="margin-top:6px"><span class="muted small">Schedule:</span><input id="wfTime" type="time" value="09:00"><select id="wfDays"><option value="daily">Every day</option><option value="weekdays">Weekdays</option><option value="weekends">Weekends</option><option value="0">Mondays</option><option value="1">Tuesdays</option><option value="2">Wednesdays</option><option value="3">Thursdays</option><option value="4">Fridays</option><option value="5">Saturdays</option><option value="6">Sundays</option></select><button class="btn gray small" id="wfSchedule">Schedule</button></div>
   <div id="wfMsg"></div>
  </section>
  <section><h2>How workflows work</h2><ul class="muted small" style="padding-left:18px;line-height:1.9">
   <li>Record: bolo <b>"learn this as &lt;name&gt;"</b>, Chrome/Windows me steps karo, phir <b>"save learning"</b>.</li>
   <li>Yahan har step ka <b>op</b> (click / navigate / type_text / wait / desk_open…) aur detail JSON (target, text, url, slot {{input1}}) edit karo; ↑ ↓ se order badlo, ✕ se delete karo, <b>Save workflow</b> dabao.</li>
   <li><b>Run now</b> Command Center queue me <code>run workflow name</code> bhejta hai — zero AI cost.</li>
   <li><b>Schedule</b> routine bana deta hai (“har Friday ye workflow chalao”) — Today tab me dikhega.</li>
   <li>Typed text steps me slot rehta hai ({{input1}}), password/OTP workflow file me save nahi hote.</li>
  </ul></section>
 </div>
</div>

<div class="tab" id="tab-extras">
 <div class="grid">
  <section><h2>Camera, games & fun — sab local</h2>
   <div class="muted small">Camera frames aur audio upload nahi hote; sab kuch is PC par chalta hai.</div>
   <h3>Camera</h3>
   <div class="row"><button class="btn gray" data-run-cmd="open camera reader">Camera Reader (OCR)</button><button class="btn gray" data-run-cmd="play camera game">Rock-Paper-Scissors (camera)</button></div>
   <h3>Voice games</h3>
   <div class="row"><button class="btn gray" data-run-cmd="play trivia">Play Trivia</button><button class="btn gray" data-run-cmd="play antakshari">Antakshari</button><button class="btn gray" data-run-cmd="shayari sunao">Shayari</button><button class="btn gray" data-run-cmd="guess the animal">Guess the Animal</button></div>
   <div id="voicegameBox" class="muted small" style="margin-top:6px"></div>
   <h3>In-app games</h3>
   <div class="row"><button class="btn gray small" data-run-cmd="play tic tac toe">Tic-Tac-Toe</button><button class="btn gray small" data-run-cmd="play connect four">Connect Four</button><button class="btn gray small" data-run-cmd="guess the number">Guess the Number</button><button class="btn gray small" data-run-cmd="play hangman">Hangman</button><button class="btn gray small" data-run-cmd="play memory match">Memory Match</button></div>
   <h3>Meme & story</h3>
   <div class="row"><input id="memeTopic" placeholder="Meme topic, e.g. Monday morning" style="flex:1;min-width:180px"><button class="btn gray small" id="memeMake">Make meme</button><button class="btn gray small" data-run-cmd="make a story from my photos">Photo scrapbook</button></div>
   <div id="extrasMsg"></div>
  </section>
  <section><h2>Wellness, modes & focus</h2>
   <div id="extrasWellness"></div>
   <div class="row" style="margin-top:8px"><button class="btn gray small" data-run-cmd="take a break">20-20-20 break</button><button class="btn gray small" data-run-cmd="pause wellness">Pause wellness</button><button class="btn gray small" data-run-cmd="resume wellness">Resume wellness</button><button class="btn gray small" data-run-cmd="my screen time">Screen time</button></div>
   <h3>Modes & DND</h3>
   <div class="row"><span class="pill" id="extrasMode">Mode: —</span><button class="btn gray small" data-mode="study">Study</button><button class="btn gray small" data-mode="work">Work</button><button class="btn gray small" data-mode="meeting">Meeting</button><button class="btn gray small" data-mode="normal">Normal / DND off</button><button class="btn gray small" data-mode="auto">Auto</button></div>
   <div class="muted small" style="margin-top:6px">Auto modes foreground app dekhkar study/work/meeting/camera khud switch karte hain; manual mode 30 min ke liye lagta hai.</div>
   <div id="extrasMsg2"></div>
  </section>
 </div>
</div>

<div class="tab" id="tab-features">
 <section><h2>Features A–Z — saare switches ek jagah</h2>
  <div class="row" style="margin-bottom:8px"><input id="featQ" placeholder="Search features: camera, privacy, sync, coding, wellness…" style="flex:1;min-width:220px"><select id="featGroup"><option value="">All groups</option></select><span class="muted small" id="featCount"></span></div>
  <div id="featMsg"></div>
  <div id="featList"></div>
  <div class="muted small" style="margin-top:8px">Switch turant .env me save hota hai (audit log me feature ka naam jata hai). Zyada features turant lagte hain; dashboard/phone/Telegram jaise boot-time services next Restart par.</div>
 </section>
</div>

<div class="tab" id="tab-settings">
 <section><h2>Settings — AI, shortcuts, voice, budgets, Chrome</h2>
  <div class="muted small" style="margin-bottom:8px">Save karte hi .env update hota hai. Hotkeys / AI provider / voice engine badalne ke baad <b>Restart Deep</b> dabao. Saved API keys kabhi wapas nahi dikhte — sirf “saved” dikhta hai.</div>
  <div id="settingsMsg"></div>
  <h3>AI providers</h3>
  <div class="row" id="stModeBox" style="margin-bottom:8px;padding:8px 10px;border:1px solid #26364f;border-radius:8px;align-items:center;gap:8px;flex-wrap:wrap;background:#0d1524">
   <b class="small">AI mode</b><span class="pill" id="stModePill">—</span>
   <button class="btn small gray" id="stModeChain" type="button">Option 1 · Free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys</button>
   <button class="btn small gray" id="stModeDeepseek" type="button">Option 2 · Only DeepSeek V4.1 (OpenCode)</button>
   <span class="muted small" id="stModeInfo"></span>
  </div>
  <div id="modeMsg"></div>
  <div class="row" style="margin-bottom:6px"><span class="muted small">Main AI</span><select id="stProvider"></select><label class="muted small" style="display:flex;align-items:center;gap:5px"><input type="checkbox" id="stFallback"> Auto fallback</label><input id="stFallbackOrder" placeholder="Fallback order e.g. groq, gemini, openrouter" style="flex:1;min-width:180px"><input id="stBaseUrl" placeholder="Custom base URL (optional)" style="flex:1;min-width:180px"></div>
  <div class="row" style="margin-bottom:6px"><span class="muted small">Deep Ultra</span><select id="stUltra"></select><input id="stStrongModel" placeholder="Strong model (same provider, e.g. deepseek-v4-pro)" style="flex:1;min-width:200px"><input id="stSmartModel" placeholder="Smart brain model (OpenAI key, optional)" style="flex:1;min-width:180px"></div>
  <div class="scroll"><table><thead><tr><th>Provider</th><th>API key</th><th>Model</th><th>Env / base</th></tr></thead><tbody id="stProvRows"></tbody></table></div>
  <h3>Global shortcuts</h3>
  <div class="formgrid" id="stHotkeys"></div>
  <h3>Voice, listening & behaviour</h3>
  <div class="formgrid">
   <label class="muted small">Listen with<select id="stListen" style="width:100%"></select></label>
   <label class="muted small">Microphone<select id="stMic" style="width:100%"></select></label>
   <label class="muted small">Mic sensitivity<select id="stMicSens" style="width:100%"></select></label>
   <label class="muted small">Wake detector<select id="stWake" style="width:100%"></select></label>
   <label class="muted small">Reply language<select id="stReplyLang" style="width:100%"></select></label>
   <label class="muted small">UI language<select id="stUiLang" style="width:100%"></select></label>
   <label class="muted small">Reply voice engine<select id="stVoiceEngine" style="width:100%"></select></label>
   <label class="muted small">Natural voice<select id="stVoiceProfile" style="width:100%"></select></label>
   <div class="row" style="align-self:end"><button type="button" class="btn gray" id="stVoicePreview">Preview</button><button type="button" class="btn" id="stVoiceUse">Use voice</button></div>
   <div style="grid-column:1/-1"><label class="small"><input type="checkbox" id="stFastVoice"> Fast local speech · lighter voices and early answers (save and restart)</label><div class="muted small">Fast uses language-specific voices (~170 MB for one gender with English questions). Standard uses the 121 MB Kokoro pack. Choose Hybrid or Local for spoken replies. Gemini Live uses its own voice.</div><div id="voiceMsg" role="status"></div><audio hidden controls id="voicePlayer" style="width:100%;max-width:420px"></audio></div>
   <label class="muted small">Gemini voice<select id="stVoice" style="width:100%"></select></label>
   <label class="muted small">Gemini tone / accent<input id="stVoiceStyle" placeholder="e.g. warm friendly Indian English"></label>
   <label class="muted small">Follow-up silence (s)<input id="stFollowup" type="number" min="0" max="60" step="0.5"></label>
   <label class="muted small">Action speed<select id="stSpeed" style="width:100%"></select></label>
   <label class="muted small">Whisper model (offline)<input id="stWhisperModel" placeholder="small"></label>
   <label class="muted small">Whisper beam (1-5)<input id="stWhisperBeam" type="number" min="1" max="5"></label>
  </div>
  <div class="formgrid">
   <label class="muted small">Daily budget ($)<input id="stDailyBudget" type="number" min="0" step="0.1"></label>
   <label class="muted small">Hourly budget ($)<input id="stHourlyBudget" type="number" min="0" step="0.1"></label>
   <label class="muted small">Chrome profile<input id="stChromeProfile" placeholder="Default Chrome profile"></label>
  </div>
  <div class="row" style="margin-top:6px;gap:14px"><label class="small"><input type="checkbox" id="stSpeak"> Speak replies out loud</label><label class="small"><input type="checkbox" id="stLiveScreen"> Live screen frames</label><label class="small"><input type="checkbox" id="stStartupGreeting"> Startup greeting</label><label class="small"><input type="checkbox" id="stGreetingSpeak"> Speak greeting</label><label class="small"><input type="checkbox" id="stOrbVisible"> Show floating orb</label><label class="small"><input type="checkbox" id="stDoubleEsc"> Double Esc stop</label></div>
  <div style="margin-top:8px"><div class="muted small">Custom instructions (standing rules for voice + every agent)</div><textarea id="stCustom" placeholder="e.g. Use Gmail for email. Keep answers short." style="width:100%;min-height:70px"></textarea></div>
  <div class="row" style="margin-top:10px"><button class="btn" id="stSave">Save settings</button><button class="btn gray" id="stReload">Reload</button><button class="btn red" id="stRestart">Restart Deep</button><span class="muted small">Restart: Deep ~5 s me wapas aa jata hai; dashboard reload karo.</span></div>
 </section>
</div>

<div class="tab" id="tab-phone">
 <section id="psCard" style="border-color:#1d4ed8;background:linear-gradient(180deg,#101c36,#0c1424)">
  <div class="row" style="gap:8px;align-items:center;flex-wrap:wrap">
   <b style="font-size:15px">&#128250; Phone screen — live watch</b>
   <span class="pill" id="psPill">off</span>
   <span class="muted small" id="psInfo">Bolo “phone ki screen dekhta raho” (ya neeche Start dabao) — PC phone ki screen live dekhega jab tak aap stop na karo.</span>
  </div>
  <div class="row" style="margin-top:8px;gap:8px;flex-wrap:wrap">
   <button class="btn good small" id="psStart">&#9654; Start watching phone</button>
   <button class="btn red small" id="psStop">&#9209; Stop watching</button>
   <span class="muted small" id="psMsg"></span>
  </div>
  <div id="psStage" style="margin-top:10px;text-align:center;background:#060b14;border:1px solid var(--line);border-radius:12px;padding:10px;min-height:120px;display:flex;align-items:center;justify-content:center">
   <img id="psLive" alt="Phone screen live" style="display:none;max-width:100%;max-height:72vh;border-radius:10px;border:1px solid #1e293b"/>
   <div id="psEmpty" class="muted small">Live view band hai — Start dabao ya bolo “phone ki screen dekhta raho”.<br>Phone me Deep app 0.30.0+ (Accessibility ON) + paired hona chahiye. Frames sirf memory me rehte hain.</div>
  </div>
  <div class="muted small" style="margin-top:6px">Voice/text: “phone ki screen dekhta raho” → ON · “phone ki screen dekhna band karo” → OFF · “phone screen status” → status. Phone app me bhi: Agent tab → “&#128250; Screen PC ko bhejo” / notification quick panel. Privacy: stream sirf tab chalta hai jab aap bolo; bank/password/secure windows Android khud blank/block kar deta hai.</div>
 </section>
 <div class="grid">
  <section><h2>Phone app &amp; QR pairing</h2><div id="phoneInfo" class="muted small"></div>
   <div id="meshVpnBox" style="margin-top:8px;padding:8px 10px;border:1px solid #26364f;border-radius:8px;background:#0d1524"></div>
   <div id="phoneDevicesBox" style="margin-top:8px"></div>
   <div id="phoneWarn" style="display:none;margin-top:8px;padding:8px 10px;border-radius:8px;background:#3b1d0a;border:1px solid #b45309;color:#fed7aa;font-size:13px"></div>
   <div class="row" style="margin-top:8px"><a class="btn small" id="phoneLink" target="_blank" rel="noopener">Open Phone App</a><a class="btn small" id="phoneLinkPublic" target="_blank" rel="noopener" style="display:none">Open public link</a><button class="btn gray small" id="copyPhone">Copy LAN link</button><button class="btn gray small" id="copyPhonePublic" style="display:none">Copy public link</button><a class="btn gray small" id="phoneApk" href="/api/portal/phone-apk" style="display:none">Download Android APK</a><button class="btn gray small" id="phoneRotate">Reset pairing token</button><button class="btn gray small" id="phoneCheck">Check connection</button></div>
   <div id="phoneActionMsg" class="msg" style="margin-top:6px"></div>
   <div id="raBox" style="margin-top:8px;padding:8px 10px;border:1px solid #26364f;border-radius:8px;background:#0d1524">
    <div class="row" style="gap:8px;align-items:center"><b class="small">From anywhere — Remote access</b><span class="pill" id="raPill">—</span><span class="muted small" id="raInfo"></span></div>
    <div class="row" style="margin-top:6px"><button class="btn small" id="raStart">Start remote access (HTTPS)</button><button class="btn gray small" id="raStop">Stop remote access</button><button class="btn gray small" id="raCheck">Refresh status</button></div>
    <div id="raMsg" class="msg"></div>
   <div class="row" style="margin-top:6px;gap:6px"><input id="tnToken" type="password" placeholder="Named tunnel token (optional, write-only)" autocomplete="off" style="max-width:280px"><input id="tnHost" placeholder="Hostname e.g. deep.example.com" autocomplete="off" style="max-width:220px"><button class="btn gray small" id="tnSave" onclick="tunnelNamedAction('save')">Save named tunnel</button><button class="btn gray small" id="tnClear" onclick="tunnelNamedAction('clear')">Clear</button></div>
   <div id="tnMsg" class="msg"></div>
   </div>
   <div id="remoteDeskInfo" class="muted small" style="margin-top:6px"></div>
   <div class="row" style="margin-top:6px;gap:8px;align-items:center"><span class="pill" id="roPill">Deep UI: —</span><button class="btn gray small" id="roEnter">Hide Deep UI (remote-only mode)</button><button class="btn small" id="roExit" style="display:none">Show Deep UI</button><span class="muted small" id="roInfo">Remote-only mode: Deep app/orb/voice band, par phone se screen + control + commands chalu rehte hain.</span></div>
   <div id="roMsg" class="msg"></div>
   <div id="androidAgentBox" class="muted small" style="margin-top:10px;background:#0a1222;border:1px solid var(--line);border-radius:12px;padding:10px"></div>
   <div id="alwaysOnBox" class="muted small" style="margin-top:8px;background:#0a1222;border:1px solid var(--line);border-radius:12px;padding:10px"></div>
   <div id="aoMsg" class="msg"></div>
   <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start;margin-top:10px">
    <div id="qrBox"></div>
    <div class="muted small" style="flex:1;min-width:230px"><b>Phone se link karne ke steps:</b>
     <ol style="margin:6px 0 0;padding-left:18px;line-height:1.65"><li><b>Same Wi-Fi (fastest):</b> phone aur PC ek hi Wi-Fi par rakho → <b>Same Wi-Fi (LAN)</b> QR scan karo; internet/tunnel ki zaroorat nahi.</li><li><b>From anywhere:</b> upar <b>Start remote access (HTTPS)</b> dabao → public URL healthy hone par hi <b>From anywhere (HTTPS)</b> QR dikhega (PWA install + mic voice bhi). Public URL down ho to LAN QR use karo ya <b>Restart remote access</b> dabao.</li><li>Phone ke camera ya Deep Phone app (&quot;Scan QR from PC&quot;) se QR scan karo → link khulega, token auto-save hoga. Scan na ho to neeche diya LAN link copy karke phone par kholo.</li><li>Phone page menu ⋮ → <b>Add to Home screen</b> (ya Android APK download karke install karo).</li><li>Phone app me <b>Remote desktop</b> → <b>Screen dekho</b>: laptop ki screen dikhegi, tap = click, drag = drag, long-press = right click, buttons/typing bhi. <b>&#127908; Bol</b> se bol kar command bhejo.</li><li>Link na khule: <b>Check connection</b> dabao; Android app me pairing link paste karo, Windows Firewall me <code>python.exe</code> / port <code>47830</code> allow karo.</li><li>Token reset karne par purane phone ko dobara QR scan karna hoga.</li></ol>
     <div style="margin-top:6px">Live dashboard phone se: <a class="btn gray small" id="lanLink" target="_blank" rel="noopener" style="display:none">Open LAN portal</a><span id="lanNote"></span></div>
    </div>
   </div>
   <h3>Notifications — Telegram &amp; WhatsApp</h3><div id="tgInfo" class="muted small"></div>
   <div class="formgrid" style="margin-top:8px">
    <input id="tgToken" type="password" placeholder="Telegram bot token" autocomplete="off">
    <input id="tgChat" placeholder="Telegram chat id">
    <input id="tgAllowed" placeholder="Allowed chat ids (comma separated, optional)">
   </div>
   <div class="row"><button class="btn gray small" id="tgSave">Save Telegram</button><button class="btn red small" id="tgClear">Clear Telegram</button><button class="btn gray small" id="notifyTest">Send test notification</button></div>
   <div class="formgrid" style="margin-top:8px">
    <input id="waToken" type="password" placeholder="WhatsApp Cloud API token" autocomplete="off">
    <input id="waPhone" placeholder="WhatsApp phone number id">
    <input id="waTo" placeholder="WhatsApp recipient (with country code)">
   </div>
   <div class="row"><button class="btn gray small" id="waSave">Save WhatsApp</button><button class="btn red small" id="waClear">Clear WhatsApp</button></div>
   <div id="phoneMsg"></div>
  </section>
  <section><h2>Second PC encrypted sync</h2><div id="syncInfo" class="muted small"></div>
   <div class="row" style="margin-top:8px"><input id="syncFolder" placeholder="Sync folder (e.g. OneDrive\\DeepSync)" style="flex:1;min-width:200px"></div>
   <div class="row" style="margin-top:6px"><input id="syncPhrase" type="password" placeholder="Passphrase (never logged)" style="flex:1;min-width:200px"><button class="btn gray small" id="syncPush">Push bundle</button><button class="btn gray small" id="syncPull">Pull bundle</button></div>
   <div id="syncMsg"></div>
   <div class="muted small" style="margin-top:6px">Bundle passphrase se encrypt hota hai (Fernet); folder OneDrive/Drive me rakho dono PCs par. Passphrase save nahi hota.</div>
  </section>
 </div>
</div>

<div class="tab" id="tab-agent">
 <div class="grid">
  <section><h2>About my agent</h2><div id="agentInfo"></div></section>
  <section><h2>Owner details (Deepanshu Sharma)</h2><div id="ownerInfo"></div></section>
 </div>
 <section><h2>Provider health</h2><table id="providers"></table></section>
 <section><h2>Features & runtime</h2><div id="featuresBox"></div></section>
</div>
</div><script>
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtMs=ms=>ms==null?'—':(ms<1000?Math.round(ms)+' ms':(ms/1000).toFixed(ms<10000?2:1)+' s');
const PALETTE=['#6366f1','#22d3ee','#f59e0b','#34d399','#f472b6','#a78bfa','#fb7185','#38bdf8','#facc15','#94a3b8'];
let DATA=null, TAB='overview', taskTypeFilter='', taskQ='', taskStatus='', auditQ='', auditKind='', auditStatus='', memFilter='', voiceSessionFilter='', RANGE=14, privacyDraft=null;
function pill(s){const k=String(s||'').toLowerCase();return `<span class="pill ${esc(k)}">${esc(s||'—')}</span>`}
function msg(id,text,ok){const el=document.getElementById(id);if(el)el.innerHTML=text?`<div class="msg ${ok===false?'err':'ok'}">${esc(text)}</div>`:''}
async function jfetch(path,opt){const r=await fetch(path,opt);const j=await r.json().catch(()=>({ok:false,error:'invalid JSON from Deep'}));if(!r.ok||j.ok===false)throw new Error(j.error||('HTTP '+r.status));return j}
function donut(counts,size=150,kind=''){
 const entries=Object.entries(counts||{}).filter(([,v])=>v>0);const total=entries.reduce((a,[,v])=>a+v,0);
 const r=54,c=2*Math.PI*r;let off=0,seg='';
 entries.forEach(([k,v],i)=>{const len=c*v/total;seg+=`<circle class="piecircle" data-pie-kind="${esc(kind)}" data-pie-val="${esc(k)}" cx="80" cy="80" r="${r}" fill="none" stroke="${PALETTE[i%PALETTE.length]}" stroke-width="22" stroke-dasharray="${len.toFixed(2)} ${(c-len).toFixed(2)}" stroke-dashoffset="${(-off).toFixed(2)}" transform="rotate(-90 80 80)"><title>${esc(k)}: ${v} (${(100*v/total).toFixed(1)}%) — click to filter</title></circle>`;off+=len});
 const svg=`<svg viewBox="0 0 160 160" width="${size}" height="${size}"><circle cx="80" cy="80" r="${r}" fill="none" stroke="#16233c" stroke-width="22"/>${seg}<text x="80" y="78" text-anchor="middle" fill="#e5e7eb" font-size="20" font-weight="700">${total}</text><text x="80" y="95" text-anchor="middle" fill="#8b9bb4" font-size="9">TOTAL</text></svg>`;
 const leg=entries.map(([k,v],i)=>`<button data-pie-kind="${esc(kind)}" data-pie-val="${esc(k)}" title="Click to filter the Prompts table"><i class="dot" style="background:${PALETTE[i%PALETTE.length]}"></i>${esc(k)} <b>${v}</b></button>`).join('')||'<span class="muted">No data yet</span>';
 return `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><div>${svg}</div><div class="legend" style="flex-direction:column;gap:4px;margin:0;align-items:flex-start">${leg}</div></div>`;
}
function dailyChart(days){
 if(!days||!days.length)return '<div class="muted">No task history yet.</div>';
 const W=560,H=190,padL=28,padB=24,padT=10,n=days.length,bw=Math.max(5,Math.min(26,(W-padL-10)/n*0.66));const max=Math.max(1,...days.map(d=>d.total));
 let bars='',labels='';const step=(W-padL-8)/n;
 days.forEach((d,i)=>{const x=padL+i*step+(step-bw)/2,fullH=(H-padT-padB)*d.total/max;let y=H-padB;
  [['done','#34d399'],['failed','#f87171'],['stopped','#fbbf24'],['other','#64748b']].forEach(([key,col])=>{let v=key==='other'?d.total-d.done-d.failed-d.stopped:d[key];if(v<=0)return;const h=fullH*v/(d.total||1);y-=h;bars+=`<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw.toFixed(1)}" height="${h.toFixed(1)}" rx="2" fill="${col}"><title>${esc(d.day)} · ${key}: ${v}</title></rect>`});
  if(i%2===0||n<=8)labels+=`<text x="${(x+bw/2).toFixed(1)}" y="${H-6}" text-anchor="middle" fill="#8b9bb4" font-size="9">${esc(d.label)}</text>`;
 });
 let grid='';for(let g=0;g<=2;g++){const y=H-padB-(H-padT-padB)*g/2;grid+=`<line x1="${padL}" y1="${y}" x2="${W-8}" y2="${y}" stroke="#1e2c46"/><text x="4" y="${y+3}" fill="#8b9bb4" font-size="9">${Math.round(max*g/2)}</text>`}
 return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;max-height:220px">${grid}${bars}${labels}</svg>`;
}
function latencyBox(d){
 const a=d.analytics||{},l=a.latency||{};
 return `<div class="cards" style="margin:0 0 8px"><div class="card"><div class="k">Avg latency</div><div class="v">${fmtMs(l.avg_ms)}</div></div><div class="card"><div class="k">P95 latency</div><div class="v">${fmtMs(l.p95_ms)}</div></div><div class="card"><div class="k">Slowest task</div><div class="v">${fmtMs(l.max_ms)}</div></div><div class="card"><div class="k">Time in tasks (${d.range_days||RANGE}d)</div><div class="v">${fmtMs(l.total_ms)}</div></div></div>`;
}
function renderOverview(){
 const d=DATA,a=d.analytics||{};
 const rd=document.getElementById('rangeDays');if(rd.value!==String(RANGE))rd.value=String(RANGE);
 document.getElementById('rangeLabel').textContent=d.range_days||RANGE;
 document.getElementById('chartDaily').innerHTML=dailyChart(a.days||[]);
 document.getElementById('chartStatus').innerHTML='<h3 style="margin-top:0">Status</h3>'+donut(a.status||{},150,'status');
 document.getElementById('chartTypes').innerHTML='<h3 style="margin-top:0">Task types</h3>'+donut(a.types||{},132,'type');
 document.querySelectorAll('[data-pie-kind]').forEach(el=>el.onclick=()=>{
  const kind=el.dataset.pieKind,val=el.dataset.pieVal;
  if(kind==='status'){const sel=document.getElementById('taskStatus');if([...sel.options].some(o=>o.value===val)){taskStatus=val;sel.value=val}else{taskStatus='';sel.value='';taskQ=val.toLowerCase();document.getElementById('taskQ').value=taskQ}}
  if(kind==='type'){const sel=document.getElementById('taskType');if([...sel.options].some(o=>o.value===val)){taskTypeFilter=val;sel.value=val}else{taskTypeFilter='';sel.value='';taskQ=val.toLowerCase();document.getElementById('taskQ').value=taskQ}}
  renderTasks();setTab('prompts');
 });
 document.getElementById('latencyBox').innerHTML=latencyBox(d);
 const ps=a.prompts||[];
 document.getElementById('topPrompts').innerHTML=ps.length?`<table><tr><th>Prompt</th><th>Count</th><th>Avg latency</th><th>Failed</th></tr>${ps.map(p=>`<tr><td>${esc(p.prompt)}</td><td>${p.count}</td><td>${fmtMs(p.avg_ms)}</td><td>${p.failed||0}</td></tr>`).join('')}</table>`:'<div class="muted">No repeated prompts yet.</div>';
 const au=(d.audit||[]).slice(0,14);
 document.getElementById('recentAudit').innerHTML=au.length?`<table><tr><th>Time</th><th>Kind / name</th><th>Status</th><th>Latency</th></tr>${au.map(e=>`<tr><td class="small">${esc((e.ts||'').slice(5))}</td><td><b>${esc(e.kind)}</b> · ${esc((e.name||'').slice(0,65))}<div class="muted small">${esc((e.detail||'').replace(/\s+/g,' ').slice(0,95))}</div></td><td>${pill(e.status)}</td><td class="small">${fmtMs(e.duration_ms)}</td></tr>`).join('')}</table>`:'<div class="muted">No audit entries yet.</div>';
 renderTelemetry();
}
function renderTelemetry(){
 const b=DATA.bench||{},m=DATA.metrics||{};
 const bb=document.getElementById('benchBox');
 if(bb){
  if(b.available){
   bb.innerHTML=`<div class="cards" style="margin-bottom:8px"><div class="card"><div class="k">Latest run</div><div class="v">${esc(b.tasks_total??'—')}</div><div class="muted small">${esc(b.mode||'')} · ${esc(b.suite||'')} · ${esc(b.generated_at||'')}</div></div><div class="card"><div class="k">Success rate</div><div class="v">${b.success_rate!=null?esc(b.success_rate)+'%':'n/a'}</div><div class="muted small">executed ${b.tasks_executed??0}</div></div><div class="card"><div class="k">Time to first action</div><div class="v">${fmtMs(b.ttfa_p50_ms)}</div><div class="muted small">p95 ${fmtMs(b.ttfa_p95_ms)}</div></div><div class="card"><div class="k">Local-route coverage</div><div class="v">${esc(b.local_route_coverage??0)}%</div><div class="muted small">${b.local_routed??0}/${b.tasks_total??0} tasks without AI</div></div></div><div class="muted small">Dry-run validates the catalogue + local quick/commands coverage; live task execution is opt-in. Run on this PC: <code>python -m vani.bench run --dry</code> ${b.safety_violations?'· safety flags: '+esc(b.safety_violations):''}</div>`;
  }else{
   bb.innerHTML=`<div class="muted">No DeepBench report yet — run <code>python -m vani.bench run --dry</code> on this PC (catalogue: ${esc(b.tasks_total??50)} tasks · ${esc(b.categories??8)} categories).</div>`;
  }
 }
 const mb=document.getElementById('metricsBox');
 if(mb){
  mb.innerHTML=`<div class="cards" style="margin-bottom:8px"><div class="card"><div class="k">Boot to ready</div><div class="v">${m.boot_last_s!=null?esc(m.boot_last_s)+' s':'—'}</div><div class="muted small">p50 ${m.boot_p50_s!=null?esc(m.boot_p50_s)+' s':'—'} · ${m.boots??0} run(s)</div></div><div class="card"><div class="k">Tasks done</div><div class="v">${m.tasks_done??0}</div><div class="muted small">${m.tasks_ok??0} ok</div></div><div class="card"><div class="k">Time to first action</div><div class="v">${fmtMs(m.ttfa_p50_ms)}</div><div class="muted small">p95 ${fmtMs(m.ttfa_p95_ms)} · ${m.first_actions??0} sample(s)</div></div><div class="card"><div class="k">Events</div><div class="v">${m.events??0}</div><div class="muted small">local only · ${m.days??7} days</div></div></div><div class="muted small">Stored locally in <code>metrics/*.jsonl</code> — no prompts, keys or screen content.</div>`;
 }
}
function fillTypeFilter(){
 const sel=document.getElementById('taskType'), types=new Set((DATA.tasks||[]).map(t=>t.task_type||'General'));const cur=sel.value;
 sel.innerHTML='<option value="">All task types</option>'+[...types].sort().map(t=>`<option>${esc(t)}</option>`).join('');sel.value=cur||'';
}
function currentTasks(){
 return (DATA.tasks||[]).filter(t=>{const blob=((t.command||'')+' '+(t.answer||'')+' '+(t.task_type||'')+' '+(t.model||'')+' '+(t.source||'')).toLowerCase();return (!taskStatus||t.status===taskStatus)&&(!taskTypeFilter||t.task_type===taskTypeFilter)&&(!taskQ||blob.includes(taskQ))});
}
function renderTasks(){
 const rows=currentTasks();
 document.getElementById('taskCount').textContent=rows.length+' shown';
 document.getElementById('taskRows').innerHTML=rows.length?rows.map(t=>{const tools=Array.isArray(t.tools)?t.tools:[];const detail=`<details><summary>${esc((t.answer||'').slice(0,90))}${(t.answer||'').length>90?'…':''}</summary><div class="small" style="white-space:pre-wrap;margin-top:5px">${esc(t.answer||'')}${t.error?'\nError: '+esc(t.error):''}\n\nPrompt: ${esc(t.command||'')}${tools.length?'\n\nTools:\n'+tools.map(x=>'• '+esc(x.name||'tool')+' ('+fmtMs(x.ms)+', '+(x.ok?'ok':'failed')+') '+esc(x.detail||'')).join('\n'):''}</div></details>`;
  return `<tr><td class="small">${esc(t.ts)}</td><td>${esc(t.command||'')}</td><td>${esc(t.task_type||'General')}</td><td>${esc(t.source||'')}</td><td class="small">${esc(t.model||'—')}</td><td>${t.steps||0} / ${tools.length}</td><td>${fmtMs(t.duration_ms)}</td><td>${pill(t.status)}</td><td>${detail}</td></tr>`}).join(''):'<tr><td colspan="9" class="muted">No prompts match this filter yet.</td></tr>';
}
function currentAudit(){
 return (DATA.audit||[]).filter(e=>{const blob=((e.name||'')+' '+(e.detail||'')+' '+(e.model||'')+' '+(e.kind||'')).toLowerCase();return (!auditKind||e.kind===auditKind)&&(!auditStatus||e.status===auditStatus)&&(!auditQ||blob.includes(auditQ))});
}
function renderAudit(){
 const rows=currentAudit();
 document.getElementById('auditCount').textContent=rows.length+' shown';
 document.getElementById('auditRows').innerHTML=rows.length?rows.map(e=>`<tr><td class="small">${esc(e.ts)}</td><td><code>${esc(e.kind)}</code></td><td><b>${esc(e.name||'')}</b></td><td><details><summary>${esc((e.detail||'').replace(/\s+/g,' ').slice(0,110))}${(e.detail||'').length>110?'…':''}</summary><pre>${esc(e.detail||'')}</pre></details></td><td>${pill(e.status)}</td><td>${fmtMs(e.duration_ms)}</td><td class="small">${esc(e.model||'—')}</td><td class="small">${e.task_id?('#'+esc(e.task_id)):'—'}</td></tr>`).join(''):'<tr><td colspan="8" class="muted">No audit events match.</td></tr>';
}
function renderMemory(){
 const mem=(DATA.memory||[]).filter(m=>!memFilter||((m.key||'')+' '+(m.value||'')).toLowerCase().includes(memFilter));
 document.getElementById('memCount').textContent=(DATA.memory||[]).length;
 document.getElementById('memRows').innerHTML=mem.length?mem.map(m=>`<tr><td><code>${esc(m.key)}</code></td><td style="max-width:680px;white-space:pre-wrap">${esc(m.value)}</td><td><button class="btn red small" data-del-mem="${esc(m.key)}">Delete</button></td></tr>`).join(''):'<tr><td colspan="3" class="muted">No memories yet.</td></tr>';
 document.querySelectorAll('[data-del-mem]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove this memory: '+b.dataset.delMem+'?'))return;try{const j=await jfetch('/api/portal/memory/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key:b.dataset.delMem})});msg('memMsg','Removed memory: '+b.dataset.delMem,true);await refresh()}catch(e){msg('memMsg',e.message,false)}});
 const p=DATA.profile||{},o=DATA.owner||{};const want=['name','email','phone','address','city','state','pincode','gender','age','college','degree','branch','grad_year','skills','portfolio','headline','current_company'];
 document.getElementById('profileMini').innerHTML=`<table>${want.filter(k=>p[k]).map(k=>`<tr><th>${esc(k.replace(/_/g,' '))}</th><td>${esc(p[k])}</td></tr>`).join('')}</table>`;
}
function renderSources(){
 const src=DATA.sources||[];document.getElementById('sourceCount').textContent=src.length;
 document.getElementById('sourceRows').innerHTML=src.length?src.map(s=>`<tr><td><code>${esc(s.kind)}</code></td><td><b>${esc(s.title||'')}</b><div class="muted small" style="word-break:break-all">${esc(s.value)}</div></td><td>${s.docs||0}</td><td>${pill(s.status)}</td><td class="small">${esc(s.detail||'')}</td><td><div class="row"><button class="btn gray small" data-reindex="${esc(s.value)}">Reindex</button><button class="btn red small" data-del-src="${esc(s.value)}">Remove</button></div></td></tr>`).join(''):'<tr><td colspan="6" class="muted">No managed sources yet. Add a PDF, website, GitHub repo or folder above.</td></tr>';
 document.querySelectorAll('[data-del-src]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove this source and its indexed documents?'))return;try{const j=await jfetch('/api/portal/source/remove',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({value:b.dataset.delSrc})});msg('srcMsg','Removed source ('+(j.removed||0)+' docs)',true);await refresh()}catch(e){msg('srcMsg',e.message,false)}});
 document.querySelectorAll('[data-reindex]').forEach(b=>b.onclick=async()=>{msg('srcMsg','Reindexing '+b.dataset.reindex+' …',true);try{const j=await jfetch('/api/portal/source/reindex',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({value:b.dataset.reindex})});msg('srcMsg','Reindexed: '+b.dataset.reindex+' ('+(j.docs||j.pages||0)+' docs)',true);await refresh()}catch(e){msg('srcMsg',e.message,false)}});
 const sb=DATA.second_brain||{},caps=sb.capabilities||{};document.getElementById('brainStats').innerHTML=`${sb.documents||0} indexed document(s) · ${sb.managed_sources||0} managed source(s) · kinds: ${esc(Object.entries(sb.kinds||{}).map(([k,v])=>k+': '+v).join(', ')||'none')}<div class="muted small" style="margin-top:5px">PDF OCR: ${caps.ocr?'available — '+esc(caps.ocr_engine||'local'):'unavailable'} · PDF upload storage: ${esc(caps.pdf_encryption||'unknown')}</div>`;
 const gt=DATA.github_token||{};const gts=document.getElementById('ghTokenState');gts.textContent='GitHub token: '+(gt.configured?('configured ('+(gt.source||'saved')+')'):'not set (public repos only)');gts.className='pill '+(gt.configured?'done':'');
}
function renderAgent(){
 const a=DATA.agent||{},o=DATA.owner||{};
 document.getElementById('agentInfo').innerHTML=`<table>
  <tr><th>Agent</th><td><b>${esc(a.name||'Deep')}</b> v${esc(a.version||DATA.version||'')}</td></tr>
  <tr><th>Created by / owner</th><td>${esc(o.name||a.owner||'Deepanshu Sharma')}</td></tr>
  <tr><th>Owner website</th><td><a href="${esc(o.website||a.website||'')}" target="_blank" rel="noopener">${esc(o.website||a.website||'')}</a></td></tr>
  <tr><th>Greeting on load</th><td>“${esc(DATA.greeting||'')}”</td></tr>
  <tr><th>Active brain</th><td><b>${esc(a.provider||'')}</b> · ${esc(a.model||'')}</td></tr>
  <tr><th>Provider chain</th><td>${(a.chain||[]).map((c,i)=>`${i+1}. ${esc(c.id)} (${esc(c.model)})`).join(' → ')}</td></tr>
  <tr><th>Reply language</th><td>${esc(a.reply_language||'auto')}</td></tr>
  <tr><th>Floating orb</th><td>${a.orb_visible?'visible':'hidden'} · live screen: ${a.live_screen?'on':'off'}</td></tr>
  <tr><th>Budgets</th><td>${a.budgets?((a.budgets.day?a.budgets.day:'no limit')+'/day · '+(a.budgets.hour?a.budgets.hour:'no limit')+'/hour'):''}</td></tr>
  <tr><th>Features</th><td>${a.features_enabled||0}/${a.features_total||32} enabled</td></tr>
  <tr><th>Current window now</th><td>${esc(DATA.current_window||'—')}</td></tr>
  <tr><th>App / PWA</th><td>${('serviceWorker' in navigator)?'installable browser app supported':'browser app not supported'} · <a href="/manifest.webmanifest" target="_blank" rel="noopener">manifest</a> · ${(DATA.pwa||{}).lan_enabled&&(DATA.pwa||{}).lan_url?`<a href="${esc(DATA.pwa.lan_url)}" target="_blank" rel="noopener">Open on phone (LAN token link)</a>`:'LAN off — set <code>VANI_LIVE_LAN=true</code> for phone access'}</td></tr>
  <tr><th>Memory / sources</th><td>${(DATA.memory||[]).length} memories · ${(DATA.sources||[]).length} managed sources · ${(DATA.second_brain||{}).documents||0} docs indexed</td></tr>
 </table>`;
 const p=DATA.profile||{},f=o.facts||{};
 document.getElementById('ownerInfo').innerHTML=`<div class="muted small" style="margin-bottom:6px">${esc(o.tagline||'')}</div><table>
  ${Object.entries({name:'Name',headline:'Headline',email:'Email',phone:'Phone',address:'Address',city:'City',state:'State',pincode:'PIN code',age:'Age',gender:'Gender',college:'College',degree:'Degree',branch:'Branch',grad_year:'Graduation year',skills:'Skills',portfolio:'Website',experience:'Experience',education:'Education',certifications:'Certifications',achievements:'Achievements',projects:'Projects'}).map(([k,lbl])=>p[k]?`<tr><th>${lbl}</th><td>${k==='website'||k==='portfolio'?`<a href="${esc(p[k])}" target="_blank" rel="noopener">${esc(p[k])}</a>`:esc(p[k])}</td></tr>`:'').join('')}
 </table><details style="margin-top:8px"><summary class="muted">All owner facts stored in vault</summary><table>${Object.entries(f).map(([k,v])=>`<tr><th>${esc(k)}</th><td>${esc(v)}</td></tr>`).join('')}</table></details>`;
 let pr='<tr><th>Model</th><th>OK / fail</th><th>Avg ms</th><th>State</th></tr>';
 for(const p of (DATA.providers||[])){pr+=`<tr><td>${esc(p.model)}</td><td>${p.ok} / ${p.fail}</td><td>${p.avg_latency_ms}</td><td>${p.cooling?`<span class="pill warn">cooling ${p.cooldown_s}s</span>`:'<span class="pill done">ready</span>'}${p.last_error?'<div class="muted small">'+esc(p.last_error.slice(0,110))+'</div>':''}</td></tr>`}
 document.getElementById('providers').innerHTML=(DATA.providers||[]).length?pr:'<tr><td class="muted">No AI calls recorded yet — provider health appears here after the first call.</td></tr>';
 const fts=DATA.features||{};document.getElementById('featuresBox').innerHTML=`<div>${(fts.enabled||[]).length}/${fts.total||32} enabled</div><div class="muted small" style="margin-top:4px">On: ${esc((fts.enabled||[]).join(', '))}</div><div class="muted small">Off: ${esc((fts.disabled||[]).join(', ')||'none')}</div>`;
}
function renderCards(){
 const d=DATA,st=d.stats||{},c=d.cost||{},a=d.analytics||{},l=a.latency||{};
 const lim=c.limits||{};const costSub=(lim.day?'limit $'+Number(lim.day).toFixed(2):'no daily limit');
 document.getElementById('cards').innerHTML=[
  ['Tasks (7d)',st.total||0,`${st.all_time||0} all time`],['Success rate',(st.success_rate||0)+'%',`${st.done||0} done · ${st.failed||0} failed`],
  ['Avg latency',fmtMs(l.avg_ms||(st.avg_seconds||0)*1000),`P95 ${fmtMs(l.p95_ms)}`],['Time in tasks (7d)',fmtMs((st.total_seconds||0)*1000),'total'],
  ['Cost today','$'+Number(c.today||0).toFixed(3),costSub],['Last hour','$'+Number(c.hour||0).toFixed(3),lim.hour?'limit $'+Number(lim.hour).toFixed(2):'no hourly limit'],
  ['Memories',(d.memory||[]).length,'encrypted vault'],['Brain docs',(d.second_brain||{}).documents||0,`${(d.sources||[]).length} sources`],
 ].map(([k,v,sub])=>`<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="muted small">${esc(sub)}</div></div>`).join('');
}
function renderCommand(){
 const cc=DATA.command_center||{},mic=DATA.mic||{};
 const micTxt=mic.state==='open'?('<span class="pill done">open</span>'+(mic.device?' <span class="muted small">'+esc(mic.device)+'</span>':'')):(mic.state==='retrying'?('<span class="pill warn">retrying #'+esc(mic.retries??0)+' in '+esc(mic.next_retry_in_s??'?')+'s</span>'+(mic.error?'<div class="muted small">'+esc(mic.error)+'</div>':'')):('<span class="pill">'+esc(mic.state||'idle')+'</span>'));
 document.getElementById('cmdStateText').textContent=cc.ready?('state: '+(cc.state||'idle')+' · queued '+(cc.queued||0)+' · '+(cc.model||'')):'command center is not connected (Deep was started without the app worker)';
 const rows=[['State',cc.ready?pill(cc.state||'idle'):'<span class="pill warn">not connected</span>'],['Paused',cc.paused?'<span class="pill warn">yes — new AI tasks wait</span>':'no'],['Busy',cc.busy?'yes':'no'],['Queued jobs',String(cc.queued||0)],['Voice conversation',cc.talk_open?'open':'closed'],['Brain','<b>'+esc(cc.provider||'—')+'</b> · '+esc(cc.model||'—')],['Microphone',micTxt],['Safety review','<code>'+esc((DATA.safety||{}).mode||'smart')+'</code> · '+esc(((DATA.safety||{}).recent||[]).length)+' recent check(s)']];
 document.getElementById('cmdStatus').innerHTML='<table>'+rows.map(([k,v])=>`<tr><th>${k}</th><td>${v}</td></tr>`).join('')+'</table>';
 const tasks=cc.active_tasks||[];
 document.getElementById('cmdTasks').innerHTML=tasks.length?`<table><tr><th>#</th><th>Task</th><th>Status</th><th></th></tr>${tasks.map(t=>`<tr><td>${esc(t.id)}</td><td>${esc(t.command||'')}</td><td>${pill(t.status)}</td><td><button class="btn red small" data-stop-task="${esc(t.id)}">Stop</button></td></tr>`).join('')}</table>`:'<div class="muted small">No queued or running tasks in this process right now.</div>';
 document.querySelectorAll('[data-stop-task]').forEach(b=>b.onclick=async()=>{try{await jfetch('/api/portal/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task_id:Number(b.dataset.stopTask)})});msg('cmdMsg','Stop requested for task #'+b.dataset.stopTask,true);await refresh()}catch(e){msg('cmdMsg',e.message,false)}});
 const pb=document.getElementById('cmdPause');pb.textContent=cc.paused?'Resume Deep':'Pause Deep';pb.classList.toggle('red',!!cc.paused);pb.classList.toggle('gray',!cc.paused);
}
function renderVoice(){
 const vs=DATA.voice_stats||{}, turns=DATA.voice_turns||[];
 const qt=DATA.quick_voice_timing||{};
 document.getElementById('quickVoiceTiming').textContent=qt.first_audio_ms!=null?
  'Last local question · '+fmtMs(qt.first_audio_ms)+' estimated speech end to first audio · '+fmtMs(qt.recognition_ms)+' to recognize · '+fmtMs(qt.device_ms)+' output buffer · '+new Date(qt.at*1000).toLocaleTimeString():
  'Fast local speech · Ask “Hey Deep, what time is it?” to measure the first reply audio.';
 document.getElementById('voiceStats').innerHTML=[['Voice turns',vs.turns||0,'stored locally'],['Sessions',vs.sessions||0,'recent history'],['Avg reply latency',fmtMs(vs.avg_latency_ms||0),'speech end → reply complete'],['Voice cost','$'+Number(vs.cost_usd||0).toFixed(4),'Gemini Live accounting']].map(([k,v,s])=>`<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="muted small">${esc(s)}</div></div>`).join('');
 const sel=document.getElementById('voiceSession');
 sel.innerHTML='<option value="">All sessions</option>'+(vs.recent_sessions||[]).map(s=>`<option value="${esc(s.session_id)}">${esc(s.start||'')} · ${s.turns} turns</option>`).join('');
 sel.value=voiceSessionFilter||'';if(sel.value!==(voiceSessionFilter||'')){sel.value='';voiceSessionFilter=''}
 const rows=turns.filter(t=>!voiceSessionFilter||t.session_id===voiceSessionFilter);
 document.getElementById('voiceTurns').innerHTML=rows.length?rows.map(t=>{const who=t.role==='assistant'?'Deep':'You';const meta=[t.latency_ms!=null?('latency '+fmtMs(t.latency_ms)):'',t.model||'',(t.prompt_tokens||t.response_tokens)?(t.prompt_tokens+' in / '+t.response_tokens+' out tokens'):'',t.cost_usd?('$'+Number(t.cost_usd).toFixed(5)):''].filter(Boolean).join(' · ');return `<div class="msg" style="${t.role==='assistant'?'border-color:#4f46e5':'border-color:#334155'}"><div class="row" style="justify-content:space-between"><b>${who}</b><span class="muted small">${esc(t.ts||'')} · session ${esc(t.session_id||'')}</span></div><div style="white-space:pre-wrap;margin-top:4px">${esc(t.text||'')}</div><div class="muted small" style="margin-top:4px">${esc(meta)}</div></div>`}).join(''):'<div class="muted">No voice turns recorded yet. Open Deep conversation (Ctrl+Alt+Space) and talk — transcripts, latency and cost will appear here.</div>';
 const vp=DATA.voiceprint||{},vpe=document.getElementById('vpState');vpe.textContent='Voice print: '+(vp.enrolled?('enrolled ('+(vp.samples||0)+' sample) — wake locked to you'):'not enrolled');vpe.className='pill '+(vp.enrolled?'done':'');
}
function renderForms(){
 const fields=DATA.profile_fields||[],maps=DATA.form_mappings||[];
 const sel=document.getElementById('mapField');const cur=sel.value;
 sel.innerHTML=fields.map(f=>`<option value="${esc(f.key)}">${esc(f.label)} (${esc(f.key)})</option>`).join('');
 if(cur)sel.value=cur;
 document.getElementById('mapCount').textContent=maps.length;
 document.getElementById('mapRows').innerHTML=maps.length?maps.map(m=>`<tr><td>${esc(m.label)}</td><td>${esc(m.field_label||m.field)} <code>${esc(m.field)}</code></td><td><button class="btn red small" data-del-map="${esc(m.label)}">Remove</button></td></tr>`).join(''):'<tr><td colspan="3" class="muted">No custom mappings yet — automatic matching from your profile is active.</td></tr>';
 document.querySelectorAll('[data-del-map]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove mapping for "'+b.dataset.delMap+'"?'))return;try{await jfetch('/api/portal/formmap/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({label:b.dataset.delMap})});msg('mapMsg','Removed mapping: '+b.dataset.delMap,true);await refresh()}catch(e){msg('mapMsg',e.message,false)}});
}
function fmtDue(ep){try{return new Date(Number(ep)*1000).toLocaleString([], {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'})}catch(e){return ''}}
function renderToday(){
 const b=DATA.briefing||{};document.getElementById('briefText').textContent=b.text||'No briefing available.';
 const rems=DATA.reminders||[];document.getElementById('remCount').textContent=rems.length;
 document.getElementById('remRows').innerHTML=rems.length?rems.map(r=>`<tr><td class="small">${esc(fmtDue(r.due))}${Number(r.due)*1000<Date.now()?' <span class="pill warn">overdue</span>':''}</td><td>${esc(r.text||'')}</td><td><button class="btn red small" data-del-item="${esc(r.id)}">Remove</button></td></tr>`).join(''):'<tr><td colspan="3" class="muted">No reminders yet — add one on the left.</td></tr>';
 const rts=DATA.routines||[];document.getElementById('rtCount').textContent=rts.length;
 const dnames=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'];
 document.getElementById('rtRows').innerHTML=rts.length?rts.map(r=>`<tr><td>${esc(r.time||'')}</td><td><b>${esc(r.name||'')}</b><div class="muted small">${esc(r.command||'')}</div></td><td class="small">${r.days&&r.days.length?esc(r.days.map(x=>dnames[x]||'?').join(', ')):'Every day'}</td><td><button class="btn red small" data-del-item="${esc(r.id)}">Remove</button></td></tr>`).join(''):'<tr><td colspan="4" class="muted">No routines yet — e.g. 09:00 "morning briefing" every day.</td></tr>';
 document.querySelectorAll('[data-del-item]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove item #'+b.dataset.delItem+'?'))return;try{await jfetch('/api/portal/item/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(b.dataset.delItem)})});msg('remMsg','Removed item #'+b.dataset.delItem,true);await refresh()}catch(e){msg('remMsg',e.message,false)}});
 const jobs=DATA.jobs||[];const sts=['saved','applied','interview','offer','rejected','withdrawn'];
 document.getElementById('jobRows').innerHTML=jobs.length?jobs.map(j=>`<tr><td>${esc(j.id)}</td><td><b>${esc(j.role||'')}</b> · ${esc(j.company||'')}${j.url?` <a href="${esc(j.url)}" target="_blank" rel="noopener">link</a>`:''}</td><td><select data-job-status="${esc(j.id)}" style="padding:4px 6px;font-size:12px">${sts.map(s=>`<option ${s===j.status?'selected':''}>${s}</option>`).join('')}</select></td><td class="small">${j.age_days||0} day(s)${j.followup?' <span class="pill warn">follow up</span>':''}</td><td class="small">${esc(j.notes||'')}</td><td><button class="btn red small" data-del-job="${esc(j.id)}">Remove</button></td></tr>`).join(''):'<tr><td colspan="6" class="muted">No job applications tracked yet.</td></tr>';
 document.querySelectorAll('[data-job-status]').forEach(s=>s.onchange=async()=>{try{await jfetch('/api/portal/job/update',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(s.dataset.jobStatus),status:s.value})});msg('jobMsg','Updated application #'+s.dataset.jobStatus+' → '+s.value,true);await refresh()}catch(e){msg('jobMsg',e.message,false)}});
 document.querySelectorAll('[data-del-job]').forEach(b=>b.onclick=async()=>{if(!confirm('Remove application #'+b.dataset.delJob+'?'))return;try{await jfetch('/api/portal/job/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:Number(b.dataset.delJob)})});msg('jobMsg','Removed application #'+b.dataset.delJob,true);await refresh()}catch(e){msg('jobMsg',e.message,false)}});
 const js=DATA.job_stats||{};document.getElementById('jobStats').textContent=`Total ${js.total||0} · interviews/offers ${js.interviews||0}/${js.offers||0} · `+Object.entries(js.by_status||{}).map(([k,v])=>k+': '+v).join(', ');
 const md=DATA.modes||{},mp=document.getElementById('modePill');mp.textContent='Mode: '+(md.mode||'normal')+(md.dnd?' · DND on':'')+(md.manual?' (manual)':'');mp.className='pill '+(md.mode&&md.mode!=='normal'?'warn':'');
 const w=DATA.wellness||{};document.getElementById('wellnessBox').textContent=w.text||'';
}
function renderProviders(){
 const q=DATA.quota||{},smart=q.smart||{},t=q.totals||{};
 document.getElementById('routerInfo').innerHTML=`<table>
  <tr><th>Smart router</th><td>${smart.enabled?'<span class="pill done">on</span>':'<span class="pill">off</span>'} — ${esc(smart.description||'')}</td></tr>
  <tr><th>Deep Ultra mode (VANI_ULTRA)</th><td><code>${esc(smart.ultra||'auto')}</code> — ${smart.ultra==='off'?'auto-escalation off':(smart.ultra==='on'?'complex tasks start on the smart brain':'complex tasks try the strong model when set')}</td></tr>
  <tr><th>Strong model (VANI_STRONG_MODEL)</th><td>${smart.strong_model?'<code>'+esc(smart.strong_model)+'</code>':'<span class="muted">not set — active model handles everything; fallback chain still applies</span>'}</td></tr>
  <tr><th>Complex tasks</th><td>${smart.complex_routing?'try '+esc(smart.strong_model)+' first, then active model + fallbacks':'use active model, then fallback chain in order'}</td></tr>
  <tr><th>7-day totals</th><td>${t.calls||0} call(s) · $${Number(t.cost_usd||0).toFixed(4)} (today $${Number(t.today_cost_usd||0).toFixed(4)})</td></tr></table>`;
 document.getElementById('quotaCards').innerHTML=[['Active model',(DATA.agent||{}).model||'—',(DATA.agent||{}).provider||''],['Calls (7d)',t.calls||0,'from local cost log'],['Spend (7d)','$'+Number(t.cost_usd||0).toFixed(4),'today $'+Number(t.today_cost_usd||0).toFixed(4)],['Cooling down',(q.providers||[]).filter(p=>p.cooling).length,'provider model(s) in cooldown']].map(([k,v,s])=>`<div class="card"><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div><div class="muted small">${esc(s)}</div></div>`).join('');
 const rows=q.providers||[];
 document.getElementById('quotaRows').innerHTML=rows.length?rows.map((p,i)=>`<tr><td>${i+1}</td><td>${esc(p.provider_name||p.provider_id||'—')}${p.primary?' <span class="pill ok">active</span>':''}</td><td><code>${esc(p.model||'')}</code></td><td>${p.free?'<span class="pill done">free</span>':'<span class="pill">paid</span>'}</td><td>${p.calls||0}</td><td>$${Number(p.cost_usd||0).toFixed(4)} / $${Number(p.today_cost_usd||0).toFixed(4)}</td><td class="small">${p.tokens_in||0} / ${p.tokens_out||0}</td><td>${p.ok||0} / ${p.fail||0}</td><td>${fmtMs(p.avg_latency_ms||0)}</td><td>${p.cooling?`<span class="pill warn">cooling ${Math.ceil(p.cooldown_s)}s</span>`:'<span class="pill done">ready</span>'}${p.last_error?'<div class="muted small">'+esc(String(p.last_error).slice(0,120))+'</div>':''}</td><td>${p.cooling?`<button class="btn gray small" data-reset-cool="${esc(p.model||'')}">Reset</button>`:''}</td></tr>`).join(''):'<tr><td colspan="11" class="muted">No provider data yet — usage appears after the first AI call.</td></tr>';
 document.querySelectorAll('[data-reset-cool]').forEach(b=>b.onclick=async()=>{try{await jfetch('/api/portal/router/reset',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({model:b.dataset.resetCool})});msg('routeResult','Cooldown reset for '+b.dataset.resetCool,true);await refresh()}catch(e){msg('routeResult',e.message,false)}});
}
function renderPrivacy(){
 const p=DATA.privacy||{},cats=p.categories||[];
 if(privacyDraft===null)privacyDraft=new Set(p.blocked||[]);
 document.getElementById('privacyList').innerHTML=cats.map(c=>`<label class="row" style="display:flex;align-items:flex-start;gap:8px;padding:7px 0;border-bottom:1px solid #1e2c46;cursor:pointer"><input type="checkbox" data-priv-cat="${esc(c.id)}" ${privacyDraft.has(c.id)?'checked':''}><span><b>${esc(c.label)}</b><div class="muted small">${c.kind==='snippets'?'Not sent to cloud AI at all':'Covers '+c.values+' local value(s) — replaced with [hidden]'}</div></span></label>`).join('');
 document.querySelectorAll('[data-priv-cat]').forEach(cb=>cb.onchange=()=>{if(cb.checked)privacyDraft.add(cb.dataset.privCat);else privacyDraft.delete(cb.dataset.privCat);document.getElementById('privacyCounters').textContent=`${privacyDraft.size} blocked (unsaved) · redactions this session: ${p.redactions||0} · blocks: ${p.blocks||0}`});
 document.getElementById('privacyCounters').textContent=`${privacyDraft.size} blocked · redactions this session: ${p.redactions||0} · blocks: ${p.blocks||0}`;
 const ol=DATA.ownerlock||{},ole=document.getElementById('olState');ole.textContent='Owner lock: '+(ol.enabled?'on':'off')+(ol.configured?' · '+((ol.methods||[]).join('/')):' · koi method set nahi')+(ol.verified?' · verified '+(ol.verified_source||'')+' ('+Math.ceil(ol.verified_left_s||0)+'s)':'');ole.className='pill '+(ol.verified?'done':(ol.enabled&&ol.configured?'warn':''));
}
let wfDraft=[], wfSelected='';
function wfRenderEditor(){
 const box=document.getElementById('wfEdit');
 box.innerHTML=wfDraft.length?`<table><thead><tr><th>Op</th><th>Detail JSON (target, text, url, slot…)</th><th></th></tr></thead><tbody>${wfDraft.map((st,i)=>{const extra={...st};delete extra.op;return `<tr><td><input data-wf-op="${i}" value="${esc(st.op||'')}" style="width:130px;padding:4px 6px;font-size:12px"></td><td><input data-wf-extra="${i}" value="${esc(JSON.stringify(extra))}" style="width:100%;min-width:180px;padding:4px 6px;font-size:12px;font-family:Consolas,monospace"></td><td style="white-space:nowrap"><button class="btn gray small" data-wf-up="${i}">↑</button> <button class="btn gray small" data-wf-down="${i}">↓</button> <button class="btn red small" data-wf-del="${i}">✕</button></td></tr>`}).join('')}</tbody></table>`:'<div class="muted small">Koi step nahi — “Add step” dabao ya naya workflow naam likh kar steps add karo.</div>';
 document.querySelectorAll('[data-wf-op]').forEach(inp=>inp.oninput=()=>{wfDraft[Number(inp.dataset.wfOp)].op=inp.value.trim()});
 document.querySelectorAll('[data-wf-extra]').forEach(inp=>inp.oninput=()=>{try{const ex=JSON.parse(inp.value||'{}');if(ex&&typeof ex==='object'&&!Array.isArray(ex))wfDraft[Number(inp.dataset.wfExtra)]={op:wfDraft[Number(inp.dataset.wfExtra)].op,...ex};inp.style.borderColor='#2b3a55'}catch(e){inp.style.borderColor='#7f1d1d'}});
 document.querySelectorAll('[data-wf-up]').forEach(b=>b.onclick=()=>{const i=Number(b.dataset.wfUp);if(i>0){[wfDraft[i-1],wfDraft[i]]=[wfDraft[i],wfDraft[i-1]];wfRenderEditor()}});
 document.querySelectorAll('[data-wf-down]').forEach(b=>b.onclick=()=>{const i=Number(b.dataset.wfDown);if(i<wfDraft.length-1){[wfDraft[i+1],wfDraft[i]]=[wfDraft[i],wfDraft[i+1]];wfRenderEditor()}});
 document.querySelectorAll('[data-wf-del]').forEach(b=>b.onclick=()=>{wfDraft.splice(Number(b.dataset.wfDel),1);wfRenderEditor()});
}
function wfLoad(name){
 const wfs=DATA.workflows||[];const w=wfs.find(x=>x.name===name);
 wfSelected=w?w.name:'';wfDraft=w?JSON.parse(JSON.stringify(w.steps||[])):[];
 document.getElementById('wfName').value=w?w.name:'';document.getElementById('wfSelect').value=wfSelected;wfRenderEditor();
}
function renderWorkflows(){
 const wfs=DATA.workflows||[],sel=document.getElementById('wfSelect');const keep=wfSelected||sel.value||'';
 sel.innerHTML='<option value="">— new workflow —</option>'+wfs.map(w=>`<option value="${esc(w.name)}">${esc(w.name)} (${(w.steps||[]).length} steps)</option>`).join('');
 if(wfs.some(w=>w.name===keep)){sel.value=keep}else if(wfSelected&&!wfs.some(w=>w.name===wfSelected)){wfSelected='';sel.value='';wfDraft=[];document.getElementById('wfName').value='';wfRenderEditor()}else if(!sel.value&&wfs.length&&!wfDraft.length){sel.value=wfs[0].name}
}
const AZ_TABS=[
 {id:'overview',label:'Overview & charts',desc:'Tasks, success rate, cost, latency, daily charts, status/types pie and recent audit.'},
 {id:'az',label:'A–Z index',desc:'Search every dashboard tab, feature and runnable command from A to Z.'},
 {id:'command',label:'Command center',desc:'Send any command to Deep, pause/resume or stop running tasks.'},
 {id:'today',label:'Today & routines',desc:'Morning briefing, reminders, routines, modes, wellness and job applications.'},
 {id:'extras',label:'Camera, games & wellness',desc:'Camera Reader OCR, Rock-Paper-Scissors, voice games, board games, memes, breaks and modes.'},
 {id:'prompts',label:'Prompts & tasks',desc:'Every task Deep ran with model, tools, latency, result and CSV export.'},
 {id:'voice',label:'Voice transcript',desc:'Live voice turns, latency, cost and owner voice-print enrollment.'},
 {id:'audit',label:'Audit log',desc:'Full local audit trail of tasks, tools, portal actions, privacy and settings changes.'},
 {id:'memory',label:'Memory',desc:'Encrypted owner memories and profile (Deepanshu Sharma).'},
 {id:'brain',label:'Brain sources & PDFs',desc:'Second Brain: websites, GitHub repos, folders, encrypted PDFs and local search.'},
 {id:'forms',label:'Form mapping',desc:'Custom mappings for Google Forms and other form autofill.'},
 {id:'workflows',label:'Workflows',desc:'Visual workflow step editor, run now and schedule routines.'},
 {id:'providers',label:'Providers & quota',desc:'Smart router, provider chain, cooldowns, spend and routing preview.'},
 {id:'privacy',label:'Privacy',desc:'Cloud privacy redaction categories + owner lock (face/voice/PIN).'},
 {id:'features',label:'Features A–Z',desc:'All feature switches grouped and searchable A–Z.'},
 {id:'settings',label:'Settings',desc:'AI providers & keys, hotkeys, voice, budgets, Chrome profile; save and Restart Deep.'},
 {id:'phone',label:'Phone & sync',desc:'Phone Companion link + QR, Telegram/WhatsApp notifications, encrypted sync between PCs.'},
 {id:'agent',label:'About my agent',desc:'Version, provider chain, owner details, feature and PWA status.'}
];
const AZ_ACTIONS=[
 {label:'Antakshari — start game',cmd:'play antakshari'},
 {label:'Briefing — morning briefing',cmd:'morning briefing'},
 {label:'Missions — check my missions',cmd:'show my missions'},
 {label:'Camera game — Rock-Paper-Scissors',cmd:'play camera game'},
 {label:'Camera Reader — OCR a page',cmd:'open camera reader'},
 {label:'Connect Four — play',cmd:'play connect four'},
 {label:'Explain this error — coding helper',cmd:'explain this error'},
 {label:'Git status — coding helper',cmd:'git status'},
 {label:'Guess the animal — 20 questions',cmd:'guess the animal'},
 {label:'Guess the number — play',cmd:'guess the number'},
 {label:'Hangman — play',cmd:'play hangman'},
 {label:'Memory Match — play',cmd:'play memory match'},
 {label:'Meme — make about a topic',cmd:'make a meme about Monday morning'},
 {label:'Photo scrapbook — story from my photos',cmd:'make a story from my photos'},
 {label:'Review my diff — coding helper',cmd:'review my diff'},
 {label:'Run tests — coding companion',cmd:'run tests'},
 {label:'Resume interrupted task — crash-proof long task',cmd:'resume interrupted task'},
 {label:'List interrupted tasks — crash recovery checkpoints',cmd:'show interrupted tasks'},
 {label:'Screen time — today',cmd:'my screen time'},
 {label:'Shayari — sunao',cmd:'shayari sunao'},
 {label:'Stop everything — emergency stop',cmd:'stop everything'},
 {label:'Take a break — 20-20-20',cmd:'take a break'},
 {label:'Tic-Tac-Toe — play',cmd:'play tic tac toe'},
 {label:'Trivia — play',cmd:'play trivia'},
 {label:'Wellness — pause',cmd:'pause wellness'},
 {label:'Wellness — resume',cmd:'resume wellness'}
];
async function runCmd(cmd){
 try{const j=await jfetch('/api/portal/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:cmd})});msg('extrasMsg','Queued in Deep: '+cmd,true);msg('azMsg','Queued in Deep: '+cmd,true);await refresh();return true}
 catch(e){msg('extrasMsg',e.message,false);msg('azMsg',e.message,false);return false}
}
function azAllEntries(){
 const out=[];
 AZ_TABS.forEach(t=>out.push({kind:'tab',letter:(t.label[0]||'#').toUpperCase(),label:t.label,desc:t.desc,tab:t.id}));
 AZ_ACTIONS.forEach(a=>out.push({kind:'action',letter:(a.label[0]||'#').toUpperCase(),label:a.label,desc:'Runs: “'+a.cmd+'”',cmd:a.cmd}));
 ((DATA||{}).features_detail||[]).forEach(f=>out.push({kind:'feature',letter:(f.label[0]||'#').toUpperCase(),label:f.label,desc:f.help||('Group: '+f.group),group:f.group,feat:f.id,on:!!f.enabled}));
 return out;
}
function azFilter(){
 const q=(document.getElementById('azQ').value||'').trim().toLowerCase(),kind=document.getElementById('azKind').value||'';
 const all=azAllEntries();
 const rows=all.filter(e=>(!kind||e.kind===kind)&&(!q||(e.label+' '+e.desc+' '+(e.group||'')+' '+(e.cmd||'')).toLowerCase().includes(q)));
 rows.sort((a,b)=>a.label.localeCompare(b.label));
 document.getElementById('azCount').textContent=rows.length+' of '+all.length+' entries';
 let html='',last='';
 rows.forEach(e=>{
  if(e.letter!==last){last=e.letter;html+=`<div style="font-size:16px;font-weight:800;color:var(--gold);margin:12px 0 4px;border-bottom:1px solid var(--line);padding-bottom:2px">${esc(last)}</div>`}
  let btn='';
  if(e.kind==='tab')btn=`<button class="btn gray small" data-az-tab="${esc(e.tab)}">Open</button>`;
  else if(e.kind==='action')btn=`<button class="btn small" data-az-cmd="${esc(e.cmd)}">Run</button>`;
  else btn=`<button class="btn gray small" data-az-feat="${esc(e.feat)}">Open</button>`;
  const badge=e.kind==='tab'?'<span class="pill">Tab</span>':(e.kind==='action'?'<span class="pill done">Command</span>':`<span class="pill ${e.on?'done':'warn'}">Feature · ${e.on?'on':'off'}</span>`);
  html+=`<div class="row" style="justify-content:space-between;gap:10px;padding:7px 0;border-bottom:1px solid #1e2c46;flex-wrap:nowrap"><div style="min-width:0"><b>${esc(e.label)}</b> ${badge}<div class="muted small">${esc(e.desc||'')}</div></div><div style="flex:0 0 auto">${btn}</div></div>`;
 });
 document.getElementById('azList').innerHTML=html||'<div class="muted">Koi match nahi mila — doosra word try karo.</div>';
 document.querySelectorAll('[data-az-tab]').forEach(b=>b.onclick=()=>setTab(b.dataset.azTab));
 document.querySelectorAll('[data-az-cmd]').forEach(b=>b.onclick=()=>runCmd(b.dataset.azCmd));
 document.querySelectorAll('[data-az-feat]').forEach(b=>b.onclick=()=>{setTab('features');document.getElementById('featQ').value='';renderFeatures();setTimeout(()=>{const el=document.getElementById('feat-row-'+b.dataset.azFeat);if(el){el.scrollIntoView({behavior:'smooth',block:'center'});el.style.outline='2px solid #6366f1';setTimeout(()=>el.style.outline='',1800)}},60)});
}
function renderAz(){
 const hk=(DATA.hotkeys||{}).dashboard||((DATA.settings||{}).hotkeys||{}).dashboard;if(hk)document.getElementById('azHotkey').textContent=hk.replace(/\b\w/g,c=>c.toUpperCase());
 azFilter();
}
function renderExtras(){
 const w=DATA.wellness||{},md=DATA.modes||{},vg=DATA.voicegame||{};
 document.getElementById('extrasWellness').innerHTML=`<div>${esc(w.text||'Screen time data abhi nahi.')}</div><div class="muted small" style="margin-top:4px">Aaj screen time: <b>${w.minutes||0} min</b> · breaks: ${w.breaks||0} · paani: ${w.water||0}${w.paused?' · <span class="pill warn">paused</span>':''}${w.next_break_in_min!=null?' · next eye-break ~'+w.next_break_in_min+' min':''}${w.next_water_in_min!=null?' · next paani ~'+w.next_water_in_min+' min':''}</div>`;
 const em=document.getElementById('extrasMode');em.textContent='Mode: '+(md.mode||'normal')+(md.dnd?' · DND on':'')+(md.manual?' (manual)':'');em.className='pill '+(md.mode&&md.mode!=='normal'?'warn':'');
 document.getElementById('voicegameBox').textContent=vg.active?('Voice game chal raha hai: '+((vg.kind||vg.game)||'active')+(vg.score!=null?' · score '+vg.score:'')+' — rukne ke liye "stop everything" bolo.'):'Abhi koi voice game active nahi.';
}
function renderFeatures(){
 const fs=(DATA.features_detail||[]).slice(),q=(document.getElementById('featQ').value||'').trim().toLowerCase();
 const gsel=document.getElementById('featGroup'),cur=gsel.value||'';
 const groups=[...new Set(fs.map(f=>f.group))].sort();
 gsel.innerHTML='<option value="">All groups</option>'+groups.map(g=>`<option ${g===cur?'selected':''}>${esc(g)}</option>`).join('');
 const rows=fs.filter(f=>(!cur||f.group===cur)&&(!q||(f.label+' '+f.group+' '+f.id+' '+(f.help||'')).toLowerCase().includes(q)));
 rows.sort((a,b)=>a.label.localeCompare(b.label));
 const on=fs.filter(f=>f.enabled).length;
 document.getElementById('featCount').textContent=on+'/'+fs.length+' enabled · '+rows.length+' shown';
 let html='',last='';
 rows.forEach(f=>{
  if(!cur&&f.group!==last){last=f.group;html+=`<h3 style="margin-top:14px">${esc(f.group)}</h3>`}
  html+=`<div class="row" id="feat-row-${esc(f.id)}" style="align-items:flex-start;gap:9px;padding:7px 0;border-bottom:1px solid #1e2c46;flex-wrap:nowrap"><input type="checkbox" data-feat="${esc(f.id)}" ${f.enabled?'checked':''} style="margin-top:3px"><div style="flex:1;min-width:0"><b>${esc(f.label)}</b> <code>${esc(f.env)}</code> <span class="pill ${f.enabled?'done':'warn'}" id="feat-pill-${esc(f.id)}">${f.enabled?'on':'off'}</span><div class="muted small">${esc(f.help||'')}</div></div></div>`;
 });
 document.getElementById('featList').innerHTML=html||'<div class="muted">Koi feature match nahi hua.</div>';
 document.querySelectorAll('[data-feat]').forEach(cb=>cb.onchange=async()=>{
  const id=cb.dataset.feat,enabled=cb.checked;const f=fs.find(x=>x.id===id);if(f)f.enabled=enabled;
  try{const j=await jfetch('/api/portal/features',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id,enabled})});if(j.features_detail)DATA.features_detail=j.features_detail;const pill=document.getElementById('feat-pill-'+id);if(pill){pill.textContent=enabled?'on':'off';pill.className='pill '+(enabled?'done':'warn')}msg('featMsg',(f?f.label:id)+' → '+(enabled?'ON':'OFF')+'. '+j.note,true);renderAz()}catch(e){cb.checked=!enabled;msg('featMsg',e.message,false)}
 });
}
function stVal(id,val){const el=document.getElementById(id);if(el)el.value=val==null?'':val}
function stCheck(id,val){const el=document.getElementById(id);if(el)el.checked=!!val}
function stOptions(id,opts,val){const el=document.getElementById(id);if(!el)return;el.innerHTML=(opts||[]).map(o=>`<option value="${esc(o.value)}">${esc(o.label)}</option>`).join('');el.value=val;if(el.value!==val&&el.options.length)el.selectedIndex=0}
function renderAiMode(s){
 const m=(s&&s.ai_mode)||{},bc=document.getElementById('stModeChain'),bd=document.getElementById('stModeDeepseek');if(!bc||!bd)return;
 const o1=m.preset==='chain',o2=m.preset==='deepseek',pill=document.getElementById('stModePill'),info=document.getElementById('stModeInfo');
 if(pill){pill.textContent=o2?'Option 2 — Only DeepSeek V4.1':(o1?'Option 1 — Free chain':'Custom chain');pill.className='pill '+(o1||o2?'done':'warn')}
 bc.className='btn small'+(o1?'':' gray');bd.className='btn small'+(o2?'':' gray');
 bc.setAttribute('aria-pressed',o1?'true':'false');bd.setAttribute('aria-pressed',o2?'true':'false');
 if(info){const ch=(m.chain||[]).join(' → ')||'—';const lead=o2?'Sirf OpenCode DeepSeek V4.1 (deepseek-v4.1-flash) — koi fallback nahi.':(o1?'SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys.':('Custom chain: '+(m.provider_name||m.provider||'—')+' · fallback '+(m.fallback?'on':'off')+'.'));info.textContent=lead+' Active chain: '+ch}
}
function renderSettings(){
 const s=DATA.settings||{};if(s.error||!s.providers)return;
 renderAiMode(s);
 const provs=s.providers||[],opts=s.options||{};
 const ps=document.getElementById('stProvider');ps.innerHTML=provs.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}${p.key_set?' ✓':''}</option>`).join('');ps.value=s.provider||'';
 stCheck('stFallback',s.fallback!==false);stVal('stFallbackOrder',s.fallback_order);stVal('stBaseUrl',s.base_url);
 stOptions('stUltra',opts.ultra_modes||[{value:'auto',label:'Auto'},{value:'on',label:'On'},{value:'off',label:'Off'}],s.ultra||'auto');stVal('stStrongModel',s.strong_model);stVal('stSmartModel',s.smart_model);
 document.getElementById('stProvRows').innerHTML=provs.map(p=>{
  const models=(p.model_options||[]).map(m=>`<option value="${esc(m)}"></option>`).join('');
  const modelInput=(p.id==='opencode')?`<select data-st-model="${esc(p.id)}" style="width:100%">${(p.model_options||[]).map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('')}</select>`:`<input data-st-model="${esc(p.id)}" list="st-models-${esc(p.id)}" value="${esc(p.model||'')}" style="width:100%"><datalist id="st-models-${esc(p.id)}">${models}</datalist>`;
  return `<tr><td><b>${esc(p.name)}</b><div class="muted small">${esc(p.note||'')}</div></td><td><input type="password" data-st-key="${esc(p.id)}" autocomplete="off" placeholder="${p.key_set?'saved ✓ — naya key paste karo':'not set — paste key'}" style="width:170px"></td><td style="min-width:190px">${modelInput}</td><td class="small">${esc(p.key_env)}${p.base?' · '+esc(p.base):''}</td></tr>`;
 }).join('');
 document.querySelectorAll('select[data-st-model]').forEach(el=>{const p=provs.find(x=>x.id===el.dataset.stModel);el.value=(p&&p.model)||''});
 const labels=s.hotkey_labels||{},hk=s.hotkeys||{};
 document.getElementById('stHotkeys').innerHTML=Object.keys(hk).map(k=>`<label class="muted small">${esc(labels[k]||k)}<input id="stHk-${esc(k)}" value="${esc(hk[k])}" placeholder="ctrl+alt+..."></label>`).join('');
 stOptions('stListen',opts.listen,s.listen);stOptions('stMicSens',opts.mic_sensitivity,s.mic_sensitivity);stOptions('stWake',opts.wake_models,s.wake_model);stOptions('stReplyLang',opts.reply_languages,s.reply_language);stOptions('stUiLang',opts.ui_languages,s.ui_lang);stOptions('stSpeed',opts.action_speeds,s.action_speed);
 const mic=document.getElementById('stMic');mic.innerHTML='<option value="">System default microphone</option>'+(s.mic_devices||[]).map(m=>`<option value="${esc(m)}">${esc(m)}</option>`).join('');if((s.mic_device||'')&&![...mic.options].some(o=>o.value===s.mic_device))mic.insertAdjacentHTML('beforeend',`<option value="${esc(s.mic_device)}">${esc(s.mic_device)} (saved)</option>`);mic.value=s.mic_device||'';
 if(!voiceEditing){
  stCheck('stFastVoice',!!s.fast_voice);
  stOptions('stVoiceEngine',s.voice_engines,s.voice_engine);
  stOptions('stVoiceProfile',s.voice_profiles,s.voice_profile);
 }
 const voice=document.getElementById('stVoice');voice.innerHTML=(s.voices||[]).map(v=>`<option value="${esc(v.name)}">${esc(v.name)} · ${esc(v.gender)} · ${esc(v.style)}</option>`).join('');voice.value=s.voice||'Kore';
 stVal('stVoiceStyle',s.voice_style);stVal('stFollowup',s.followup);stVal('stWhisperModel',s.whisper_model);stVal('stWhisperBeam',s.whisper_beam);stVal('stDailyBudget',s.daily_budget);stVal('stHourlyBudget',s.hourly_budget);stVal('stChromeProfile',s.chrome_profile);stVal('stCustom',s.custom_instructions);
 stCheck('stSpeak',s.speak);stCheck('stLiveScreen',s.live_screen);stCheck('stStartupGreeting',s.startup_greeting);stCheck('stGreetingSpeak',s.greeting_speak);stCheck('stOrbVisible',s.orb_visible);stCheck('stDoubleEsc',s.double_esc);
}
let PSW={seen:-1,busy:false,url:''};
function psSw(){const r=(DATA&&DATA.remote)||{},ph=r.phone||{};return ph.screen_watch||{}}
function psMeta(sw){
 const p=document.getElementById('psPill');if(!p)return;
 const fresh=sw.fresh!==undefined?!!sw.fresh:(sw.age_ms>=0&&sw.age_ms<5000);
 if(sw.watch&&fresh){p.textContent=sw.mirror?'LIVE - TASK MIRROR':'LIVE';p.className='pill done'}
 else if(sw.watch){p.textContent='waiting for phone…';p.className='pill warn'}
 else if(sw.streaming){p.textContent='stopping…';p.className='pill warn'}
 else {p.textContent='off';p.className='pill'}
 const info=document.getElementById('psInfo');
 if(info){
  const bits=[];bits.push(sw.watch?'PC watch ON':'PC watch OFF');
  if(sw.device)bits.push(sw.device);
  if(sw.frames)bits.push(sw.frames+' frames'+(sw.width?(' · '+sw.width+'px'):''));
  if(sw.age_ms!==undefined&&sw.age_ms>=0)bits.push('last frame '+(sw.age_ms/1000).toFixed(1)+'s pehle');
  if(sw.mirror)bits.push('task mirror ON (phone task live)');
  if(sw.source)bits.push('source: '+sw.source);
  if(sw.error)bits.push('⚠ '+sw.error);
  if(sw.listening===false&&sw.watch)bits.push('phone listening nahi — app kholo (0.30.0+)');
  info.textContent=bits.join(' · ');
 }
 const st=document.getElementById('psStart'),sp=document.getElementById('psStop');
 if(st)st.style.display=sw.watch?'none':'inline-flex';
 if(sp)sp.style.display=sw.watch?'inline-flex':'none';
 const img=document.getElementById('psLive'),empty=document.getElementById('psEmpty');
 if(!sw.watch&&!sw.streaming&&img&&img.style.display!=='none'){img.style.display='none';img.removeAttribute('src');if(empty)empty.style.display='block'}
}
async function psAction(action){
 const m=document.getElementById('psMsg');if(m)m.textContent='…';
 try{
  const j=await jfetch('/api/portal/phone-screen',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});
  if(j.screen_watch&&DATA&&DATA.remote&&DATA.remote.phone){DATA.remote.phone.screen_watch=j.screen_watch;psMeta(j.screen_watch)}
  if(m)m.textContent=j.message||'';
  if(action==='start')setTimeout(psTick,200);
 }catch(e){if(m)m.textContent='Fail: '+e.message}
}
async function psTick(){
 if(TAB!=='phone'||PSW.busy)return;
 const sw=psSw();if(!sw.watch)return;
 const img=document.getElementById('psLive');if(!img)return;
 PSW.busy=true;
 try{
  const r=await fetch('/api/portal/phone-screen.jpg?t='+Date.now(),{cache:'no-store'});
  if(r.status===200&&(r.headers.get('Content-Type')||'').startsWith('image/')){
   const meta=JSON.parse(r.headers.get('X-Deep-Phone-Screen')||'{}');
   const blob=await r.blob();const u=URL.createObjectURL(blob);const old=PSW.url;PSW.url=u;
   img.onload=()=>{try{if(old)URL.revokeObjectURL(old)}catch(e){}};img.src=u;img.style.display='block';
   const empty=document.getElementById('psEmpty');if(empty)empty.style.display='none';
   if(meta&&meta.watch!==undefined&&DATA&&DATA.remote&&DATA.remote.phone){const cw=DATA.remote.phone.screen_watch||{};Object.assign(cw,meta);DATA.remote.phone.screen_watch=cw;psMeta(cw)}
  }
 }catch(e){}finally{PSW.busy=false}
}
function renderPhone(){
 const r=DATA.remote||{},p=r.phone_url||'',pub=r.public_url||'',ph=r.phone||{},tun=r.tunnel||{},rd=r.remote_desktop||{};
 const primary=p||pub;
 const link=document.getElementById('phoneLink');if(primary){link.href=primary;link.style.display='inline-flex';link.textContent=p?'Open Phone App (Wi-Fi)':'Open Phone App'}else{link.removeAttribute('href');link.style.display='none'}
 const linkPub=document.getElementById('phoneLinkPublic');if(linkPub){if(pub){linkPub.href=pub;linkPub.style.display='inline-flex'}else{linkPub.removeAttribute('href');linkPub.style.display='none'}}
 const apkBtn=document.getElementById('phoneApk');if(apkBtn){apkBtn.style.display=ph.apk_available?'inline-flex':'none';if(ph.apk_version)apkBtn.textContent='Download Android APK (v'+ph.apk_version+')'}
 const bind=ph.lan_bound?'LAN (0.0.0.0)':'localhost only';
 document.getElementById('phoneInfo').innerHTML=`Phone app server: ${r.phone_running?'<span class="pill done">running</span>':'<span class="pill warn">not running</span>'} · Bind: <b>${esc(ph.host||'—')}:${esc(ph.port||'—')}</b> (${bind}) · LAN IP: <b>${esc(ph.lan_ip||'—')}</b> · Probe: ${ph.checked?(ph.reachable?'<span class="pill done">LAN reachable ✓</span>':'<span class="pill warn">failed</span>'):'<span class="pill">not checked</span>'} · Live dashboard LAN: ${r.lan_enabled?'<span class="pill done">on</span>':'<span class="pill">off (VANI_LIVE_LAN=true)</span>'}${pub?`<div style="word-break:break-all;margin-top:6px"><span class="pill done">Public HTTPS (anywhere)</span> <code>${esc(pub)}</code></div>`:''}${p?`<div style="word-break:break-all;margin-top:4px">LAN pairing link: <code>${esc(p)}</code></div>`:'<div class="muted small" style="margin-top:4px">Phone link abhi available nahi — Settings → Features → Phone Companion on karo aur Deep restart karo.</div>'}`;
  try{  // 0.46.0: Mesh VPN guided setup (Tailscale / ZeroTier) with real cutout status + steps, works even when none installed
   const mv=DATA.mesh_vpn||{},mb=document.getElementById('meshVpnBox');
   if(mb){const ts=mv.tailscale||{},zt=mv.zerotier||{},us=mv.urls||[],g=mv.guide||{};
    let h='<b class="small">Mesh VPN — anywhere access without Cloudflare</b> ';
    h+=ts.installed?`<span class="pill ${(ts.ips||[]).length?'done':'warn'}">Tailscale ${(ts.ips||[]).length?esc((ts.ips||[]).join(', ')):'installed — not connected'}</span> `:'<span class="pill">Tailscale not detected</span> ';
    h+=zt.installed?`<span class="pill ${(zt.ips||[]).length?'done':'warn'}">ZeroTier ${(zt.ips||[]).length?esc((zt.ips||[]).join(', ')):'installed — no network'}</span> `:'<span class="pill">ZeroTier not detected</span> ';
    if(us.length)h+='<div style="word-break:break-all;margin-top:4px">'+us.map(u=>`<span class="pill done">${esc(u.provider)}</span> <code>${esc(u.url)}</code>`).join(' · ')+'</div>';
    if(g.vpn_only_tip)h+=`<div class="muted tiny" style="margin-top:4px">${esc(g.vpn_only_tip)}</div>`;
    const steps=(g.steps||[]);if(steps.length)h+='<details style="margin-top:4px"><summary class="small" style="cursor:pointer">Setup steps (manual install / join)</summary><div class="muted small" style="margin-top:4px">'+steps.map(s=>esc(s)).join('<br>')+'</div>'+(g.links?`<div class="small" style="margin-top:4px"><a href="${esc(g.links.tailscale||'#')}" target="_blank" rel="noopener">Tailscale download</a> · <a href="${esc(g.links.zerotier||'#')}" target="_blank" rel="noopener">ZeroTier download</a></div>`:'')+'</details>';
    mb.innerHTML=h;
   }
  }catch(e){}
  try{  // 0.46.0: paired phone devices — list, revoke/restore per device (X-Deep-Device)
   const pd=DATA.phone_devices||{},db=document.getElementById('phoneDevicesBox');
   if(db){const rows=pd.devices||[];
    let h=`<div class="row" style="align-items:center;gap:6px;flex-wrap:wrap"><b class="small">Paired phones (${esc(pd.count||0)})</b>${pd.revoked?`<span class="pill warn">${esc(pd.revoked)} revoked</span>`:''}<span class="muted tiny">APK 0.35.0+ apna device id bhejta hai — Revoke karne par wahi phone 401 hota hai (token badalne ki zaroorat nahi).</span></div>`;
    h+=rows.length?rows.map(d=>`<div class="row" style="margin-top:4px;gap:6px;align-items:center;flex-wrap:wrap"><span class="small"><b>${esc(d.name||d.id)}</b> <span class="muted tiny">${esc(d.last_ip||'')} · last seen ${d.last_seen?esc(new Date(Number(d.last_seen)*1000).toLocaleString()):'—'}</span></span><span class="pill ${d.revoked?'err':'done'}">${d.revoked?'revoked':'active'}</span><button class="btn ${d.revoked?'good':'red'} small" data-pd="${d.revoked?'restore':'revoke'}" data-pdid="${esc(d.id)}">${d.revoked?'Restore':'Revoke'}</button><button class="btn gray small" data-pd="remove" data-pdid="${esc(d.id)}">Remove</button></div>`).join(''):'<div class="muted tiny" style="margin-top:3px">Abhi koi phone register nahi hua — app kholne / file sync par yahan dikhega.</div>';
    db.innerHTML=h;
    db.querySelectorAll('[data-pd]').forEach(b=>b.onclick=async()=>{try{const j=await jfetch('/api/portal/phone-devices',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:b.dataset.pd,id:b.dataset.pdid})});if(j.devices){DATA.phone_devices=j.devices;renderPhone();}msg('phoneActionMsg',j.message||'Done',!!j.ok);}catch(e){msg('phoneActionMsg','Device action failed: '+(e.message||e),false)}});
   }
  }catch(e){};
 const warn=document.getElementById('phoneWarn');if(warn){const showWarn=ph.hint&&(!r.phone_running||!ph.lan_bound||(ph.checked&&!ph.reachable));warn.textContent=showWarn?ph.hint:'';warn.style.display=showWarn?'block':'none'}
 const qr=document.getElementById('qrBox');if(r.qr_available&&(p||pub)){const q=(target,title,sub)=>`<div style="text-align:center;max-width:212px"><img alt="${title} QR" src="/api/portal/qr.png?target=${target}&t=${Date.now()}" style="width:200px;height:200px;border-radius:12px;background:#fff;padding:6px"><div class="muted small" style="margin-top:4px;line-height:1.35"><b>${title}</b><br>${sub}</div></div>`;qr.style.display='flex';qr.style.gap='14px';qr.style.flexWrap='wrap';qr.innerHTML=(p?q('phone_lan','Same Wi-Fi (LAN)','Phone + PC same Wi-Fi — fastest'):'')+(pub?q('phone_public','From anywhere (HTTPS)','Public tunnel OK — mobile data bhi'):'')+(!pub&&tun.state==='running'?`<div class="muted small" style="max-width:220px;padding:10px;border:1px solid #b45309;border-radius:10px;background:#2a1a08;color:#fed7aa;align-self:center">Public tunnel reachable nahi hai — upar <b>Restart remote access</b> dabao ya LAN QR use karo.</div>`:'');}else{qr.style.display='block';qr.innerHTML='<div class="muted small">QR ke liye qrcode package aur running Phone Companion chahiye.</div>'}
 const pill=document.getElementById('raPill'),rinfo=document.getElementById('raInfo'),rstart=document.getElementById('raStart'),rstop=document.getElementById('raStop');
 if(pill){const st=tun.state||'off',ok=tun.health==='ok';pill.textContent=st==='running'?(ok?'ON — public HTTPS':(tun.health==='unreachable'?'tunnel down':'ON — checking…')):(st==='starting'?'starting…':(st==='error'?'error':'off'));pill.className='pill '+(st==='running'?(ok?'done':'warn'):(st==='starting'?'warn':(st==='error'?'warn':'')));
  if(rinfo)rinfo.textContent=st==='running'?('Phone kahin se bhi khulega: '+(tun.url||'')+' — HTTPS (PWA install + mic voice + remote desktop).'+(tun.health==='ok'?' · public OK':(tun.health==='unreachable'?' · public URL abhi reachable nahi (DNS) — LAN QR use karo ya Restart remote access dabao':((tun.provider==='cloudflare-named'&&!tun.url)?' (named tunnel token mode — VANI_TUNNEL_HOSTNAME set karo)':'')))):(st==='starting'?'Cloudflared download / HTTPS tunnel start ho raha hai… (10-40 s)':(st==='error'?('Error: '+(tun.error||'tunnel failed')+' — dobara Start dabao ya LAN use karo.'):'Off — phone sirf same Wi-Fi (LAN) se chalega. Start dabao.'))}
 if(rstart){const can=(tun.state==='running'&&tun.health==='ok')||tun.state==='starting';rstart.style.display=can?'none':'inline-flex';rstart.textContent=tun.state==='running'?'Restart remote access':'Start remote access (HTTPS)'}
 if(rstop)rstop.style.display=(tun.state==='running'||tun.state==='starting')?'inline-flex':'none';
 const rdi=document.getElementById('remoteDeskInfo');if(rdi)rdi.innerHTML=`Remote desktop (phone): ${rd.enabled?'<span class="pill done">on</span>':'<span class="pill">off</span>'} · screen ${esc((rd.screen||[]).join('×')||'—')} · frames ${esc(rd.frames||0)} (private hidden ${esc(rd.private_frames||0)}) · input events ${esc(rd.events||0)} · ${rd.enabled?'Phone app → Remote desktop se live screen dekho aur tap/drag/type karo.':'Settings → Features → Remote desktop on karo.'}`;
 const ro=!!DATA.remote_only,rp=document.getElementById('roPill'),rEnt=document.getElementById('roEnter'),rExt=document.getElementById('roExit');
 if(rp){rp.textContent=ro?'Deep UI: hidden — Remote-only mode ON':'Deep UI: active';rp.className='pill '+(ro?'warn':'done')}
 if(rEnt)rEnt.style.display=ro?'none':'inline-flex';
 if(rExt)rExt.style.display=ro?'inline-flex':'none';
 const agb=document.getElementById('androidAgentBox');
 if(agb){const ag=ph.agent||{},dev=ag.device||{},conn=!!ag.connected,en=ag.enabled!==false,st=ag.state||'idle';
  const lg=(ag.log||[]).slice(-3).map(x=>esc((x&&x.text)||x||'')).filter(Boolean).join(' · ');
  const when=ag.updated?(' · updated '+new Date(ag.updated*1000).toLocaleTimeString()):'';
  const rz=ag.resumable;const rzHtml=rz?`<div class="muted small" style="margin-top:3px;color:#fbbf24">Phone task adhura tha: ${esc(rz.goal||'')} (step ${esc(rz.steps||0)}) ? Phone app ? Agent tab ? <b>Resume task</b> dabao.</div>`:'';
  agb.innerHTML=`<div style="font-weight:700;font-size:13px;color:#e8edf7;margin-bottom:4px">🤖 Android agent (phone control) — ${en?(conn?'<span class="pill done">phone connected</span>':'<span class="pill">no phone activity yet</span>'):'<span class="pill warn">feature off</span>'}</div>`+
   `<div class="muted small">State: <b>${esc(st)}</b>${ag.goal?` · Goal: ${esc(ag.goal)} · steps ${esc(ag.steps||0)}`:''}${dev.model?` · ${esc(dev.model)} / Android ${esc(dev.android||'?')}`:''}${ag.planner?` · planner ${esc(ag.planner)}`:''}${when}</div>`+
   rzHtml+(lg?`<div class="muted small" style="margin-top:3px">Recent: ${lg}</div>`:'')+
   `<div class="muted small" style="margin-top:4px">Phone app → <b>Agent</b> tab → Accessibility ON + bubble → bolo “Instagram kholo” / “reels chalao 10 baar” / “screen padho”. <b>0.39.0 Live task mirror:</b> task start hote hi phone screen yahan Phone tab par live dikhti hai (screen on) + fast mode. Send/post/delete/pay par confirm; banking/UPI/password apps blocked. Screenshots stay in memory.</div>`;}
 const aob=document.getElementById('alwaysOnBox');
  if(aob){const ao=DATA.always_on||{},on=!!ao.autostart,mc=!!ao.matches_current;
   aob.innerHTML=`<div style="font-weight:700;font-size:13px;color:#e8edf7;margin-bottom:4px">⚡ Always-on background agent — ${on?(mc?'<span class="pill done">auto-start ON</span>':'<span class="pill warn">auto-start purana</span>'):'<span class="pill warn">auto-start OFF</span>'}</div>`+
    `<div class="muted small">${esc(ao.note||'')}</div>`+
    (ao.shortcut?`<div class="muted small" style="word-break:break-all;margin-top:3px">Startup: <code>${esc(ao.shortcut)}</code>${ao.target?` → <code>${esc(ao.target)}</code> ${esc(ao.args||'')}`:''}</div>`:'')+
    `<div class="muted small" style="margin-top:3px">${esc(ao.phone_brain||'')}</div>`+
    `<div class="row" style="margin-top:6px;gap:8px"><button class="btn ${on&&mc?'gray':'good'} small" onclick="alwaysOnAction('install')">Auto-start ${on?'repair':'set'} karo</button><button class="btn gray small" onclick="alwaysOnAction('launch')">Background me start karo</button><span class="muted tiny">Windows login par Deep khud chalu; OpenCode/terminal band ho to bhi phone juda rehta hai (jab tak PC on hai).</span></div>`;}
 const tg=r.telegram||{},wa=r.whatsapp||{};document.getElementById('tgInfo').innerHTML=`Telegram bot: ${tg.configured?'<span class="pill done">configured</span>'+(tg.bot_active?' <span class="pill done">running</span>':'')+(tg.allowed_chats?` · ${tg.allowed_chats} allowed chat(s)`:''):'<span class="pill">not set</span> — <code>VANI_TELEGRAM_TOKEN</code> + <code>VANI_TELEGRAM_CHAT</code> / <code>VANI_TELEGRAM_ALLOWED_CHATS</code>'}<br>WhatsApp notifications: ${wa.configured?'<span class="pill done">configured</span> (outgoing)':'<span class="pill">not set</span> — <code>VANI_WHATSAPP_TOKEN</code>, <code>VANI_WHATSAPP_PHONE_ID</code>, <code>VANI_WHATSAPP_TO</code>'}`;
 const sy=DATA.sync||{};document.getElementById('syncInfo').innerHTML=`Encrypted sync: ${sy.feature?'<span class="pill done">feature on</span>':'<span class="pill warn">feature off</span>'} · folder ${sy.folder_set?'<span class="pill done">set</span>':'<span class="pill">via portal / VANI_SYNC_DIR</span>'} · passphrase ${sy.passphrase_set?'<span class="pill done">set in env</span>':'<span class="pill">enter below / env</span>'}${sy.folder?`<div class="muted small" style="word-break:break-all;margin-top:4px">${esc(sy.folder)}</div>`:''}`;
 const hdr=document.getElementById('hdrPhone');if(primary){hdr.href=primary;hdr.style.display='inline-block'}else{hdr.removeAttribute('href');hdr.style.display='none'}
 const lan=(DATA.pwa||{}).lan_url||'',ll=document.getElementById('lanLink');if(lan){ll.href=lan;ll.style.display='inline-block'}else{ll.removeAttribute('href');ll.style.display='none'}
 const ln=document.getElementById('lanNote');if(ln)ln.textContent=lan?'':' — phone se portal ke liye VANI_LIVE_LAN=true + restart (optional; phone app alag se kaam karta hai).';
 const sw=ph.screen_watch||{};if(PSW.seen<0)PSW.seen=sw.open_seq||0;if(sw.open_seq&&sw.open_seq>PSW.seen){PSW.seen=sw.open_seq;setTab('phone');}psMeta(sw);if(sw.watch&&TAB==='phone')psTick();
 const pc=DATA.phone_config||{},tgc=pc.telegram||{},wac=pc.whatsapp||{};
 if(document.getElementById('tgToken')){document.getElementById('tgToken').placeholder=tgc.token_set?'Telegram token saved ✓ — naya token paste karo':'Telegram bot token';document.getElementById('tgChat').placeholder=tgc.chat_set?'Chat id saved ✓ — naya likho to replace':'Telegram chat id';document.getElementById('tgAllowed').placeholder=tgc.allowed_set?'Allowed chats saved ✓ — naya likho to replace':'Allowed chat ids (comma separated, optional)';document.getElementById('waToken').placeholder=wac.token_set?'WhatsApp token saved ✓ — naya paste karo':'WhatsApp Cloud API token';document.getElementById('waPhone').placeholder=wac.phone_id_set?'Phone id saved ✓ — naya likho to replace':'WhatsApp phone number id';document.getElementById('waTo').placeholder=wac.to_set?'Recipient saved ✓ — naya likho to replace':'WhatsApp recipient (with country code)'}
}
function renderMissions(){
 const ms=DATA.missions||{},items=ms.items||[],tpls=ms.templates||[];
 const sel=document.getElementById('msnTemplate');
 if(sel){const cur=sel.value;sel.innerHTML='<option value="">— choose template —</option>'+tpls.map(t=>`<option value="${esc(t.key)}">${esc(t.name)} · ${esc(t.time)}</option>`).join('');sel.value=cur||''}
 const c=ms.counts||{},cnt=document.getElementById('msnCount');
 if(cnt)cnt.textContent=`${items.length} mission(s): ${c.active||0} active, ${c.paused||0} paused, ${c.done||0} done`+(ms.enabled===false?' · feature off':'');
 const box=document.getElementById('msnRows');if(!box)return;
 box.innerHTML=items.length?items.map(m=>{
  const b=m.recurring?(`${m.days&&m.days.length?'days '+m.days.join(','):'daily'} ${esc(m.time)}`+(m.next_run&&m.status==='active'?` · next ${esc(fmtDue(m.next_run))}`:'')):'one-off';
  const btns=(m.status==='active'?`<button class="btn gray small" data-msn="pause" data-msn-id="${m.id}">Pause</button> `:'')+(m.status==='paused'?`<button class="btn gray small" data-msn="resume" data-msn-id="${m.id}">Resume</button> `:'')+(m.status==='active'?`<button class="btn small" data-msn="run" data-msn-id="${m.id}">Run</button> `:'')+`<button class="btn red small" data-msn="delete" data-msn-id="${m.id}">Delete</button>`;
  return `<tr><td>${m.id}</td><td><b>${esc(m.name)}</b><div class="muted small">${esc((m.steps||[]).join(' → ').slice(0,140))}</div></td><td>${pill(m.status)}</td><td class="small">${esc(b)}</td><td>${esc(m.progress)}</td><td style="white-space:nowrap">${btns}</td></tr>`;
 }).join(''):'<tr><td colspan="6" class="muted">No missions yet — add one above or pick a template.</td></tr>';
 document.querySelectorAll('[data-msn]').forEach(b=>b.onclick=()=>missionAction(b.dataset.msn,{id:Number(b.dataset.msnId)}));
}
async function missionAction(action,extra){
 try{const j=await jfetch('/api/portal/mission',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...(extra||{})})});msg('msnMsg',j.message||(action+' ok'),true);await refresh();return true}
 catch(e){msg('msnMsg',e.message,false);return false}
}
function renderResume(){
 const box=document.getElementById('resumeBox'),pillEl=document.getElementById('resumePill');if(!box)return;
 const tr=DATA.task_resume||{},inter=tr.interrupted||[],c=tr.counts||{};
 if(pillEl){const bad=inter.length>0;pillEl.textContent=tr.enabled?(bad?(bad+' interrupted'):'clean'):'off';pillEl.className='pill '+(tr.enabled?(bad?'warn':'done'):'')}
 let h='',rc='';
 if(!tr.enabled){h='<div class="msg">Crash-proof task resume off hai — Settings → Features → task_resume ON karo.</div>'}
 else{
  if(inter.length){
   h+='<div class="msg" style="margin-bottom:6px">Interrupted task mile — Resume dabao, ya auto-resume agle start par try karega.</div>';
   h+='<table><tr><th>Task</th><th>Step</th><th>Auto tries</th><th>Updated</th><th></th></tr>'+inter.map(r=>`<tr><td><b>${esc(r.command||'')}</b><div class="muted small">#${esc(r.id)}</div></td><td>${esc(r.step||0)}</td><td>${esc(r.resume_count||0)}/${esc(r.max_resumes||3)}</td><td class="small">${esc(r.updated_text||'')}</td><td style="white-space:nowrap"><button class="btn small" data-resume-act="resume" data-resume-id="${esc(r.id)}">▶ Resume</button> <button class="btn red small" data-resume-act="discard" data-resume-id="${esc(r.id)}">Discard</button></td></tr>`).join('')+'</table>';
   if(inter.length>1)h+=`<div class="row" style="margin-top:6px"><button class="btn small" data-resume-act="resume_all">Resume all</button><button class="btn gray small" data-resume-act="discard_all">Discard all</button></div>`;
  } else {
   h+='<div>Sab clean hai — koi interrupted task nahi. Har AI task ka checkpoint har step par local disk par save hota hai; Deep/PC crash ya restart ho to task wahi se continue hota hai.</div>';
  }
  h+=`<div class="muted small" style="margin-top:6px">Auto-resume: ${tr.enabled?'ON':'OFF'} · max tries ${esc(tr.max_resumes||3)} · age limit ${esc(tr.max_age_h||24)}h · resumable ${esc(c.resumable||0)} · resumed total ${esc(c.resumed||0)} · done ${esc(c.done||0)}</div>`;
  const recs=tr.recent||[];
  if(recs.length)rc='<details style="margin-top:6px"><summary class="muted">Recent checkpoints</summary><table><tr><th>Task</th><th>Status</th><th>Step</th><th>When</th></tr>'+recs.map(r=>`<tr><td>${esc((r.command||'').slice(0,90))}</td><td>${pill(r.status)}</td><td>${esc(r.step||0)}</td><td class="small">${esc(r.updated_text||'')}</td></tr>`).join('')+'</table></details>';
 }
 box.innerHTML=h+rc;
 box.querySelectorAll('[data-resume-act]').forEach(b=>b.onclick=async()=>{
  const action=b.dataset.resumeAct,id=b.dataset.resumeId||null;
  try{const j=await jfetch('/api/portal/task-resume',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id})});msg('resumeMsg',j.message||(action+' ok'),j.ok!==false);await refresh()}catch(e){msg('resumeMsg',e.message,false)}
 });
}
async function dfAction(action,extra){
 try{
  const j=await jfetch('/api/portal/deskflow',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...(extra||{})})});
  if(j.deskflow)DATA.deskflow=j.deskflow;msg('dfMsg',j.message||(action+' ok'),j.ok!==false);renderDeskflow();await refresh();return j;
 }catch(e){msg('dfMsg',e.message,false);return null}
}
function renderDeskflow(){
 const x=DATA.deskflow||{},act=x.active||x.latest||null,box=document.getElementById('dfSteps'),dfPillEl=document.getElementById('dfPill'),tl=document.getElementById('dfTimeline'),ta=document.getElementById('dfTranscript');
 if(dfPillEl){dfPillEl.textContent=x.enabled?(act?(act.status+' · v'+(act.revision||1)):'no plan'):'off';dfPillEl.className='pill '+(x.enabled?(act?(act.status==='completed'?'done':(act.status==='failed'||act.status==='cancelled'?'err':'warn')):'done'):'warn')}
 if(ta&&act&&!ta.dataset.touched&&document.activeElement!==ta){ta.value=act.edited_transcript||''}
 if(!box)return;
 if(!x.enabled){box.innerHTML='<div class="muted small">Desktop Upgrade off hai — Settings → Features → desktop_upgrade ON karo.</div>';if(tl)tl.textContent='';return}
 if(!act){box.innerHTML='<div class="muted small">Koi plan nahi — upar request likh kar <b>Preview plan</b> dabao. “Auto research on &lt;topic&gt; aur PDF bana ke phone bhejo” poora automatic chalta hai; known launches (Arena/ChatGPT/Qwen/DeepSeek/Claude) aur “Hi” bina plan ke local chalte hain.</div>';if(tl)tl.textContent='';return}
 const steps=(act.steps||[]).map(s=>{
  let extra='';if(s.conditional)extra+=' <span class="pill warn">conditional</span>';
  if(s.batch){const b=s.batch;extra+=' <span class="pill">batch '+esc((b.completed||0))+'/'+esc((b.total||b.total===0?'?':b.total))+(b.max_words?' · '+esc(b.max_words)+' words':'')+'</span>'}
  const err=s.error?'<div class="small" style="color:#ff9b9b">⚠ '+esc(s.error)+'</div>':'';
  return `<div style="padding:4px 0;border-bottom:1px solid #1e2c46"><b>${esc(s.number)}. ${esc(s.title)}</b> <span class="muted small">[${esc(s.operation)}]</span> ${pill(s.status)}${extra}<div class="muted small">${esc(s.destination||'')}${s.outputs&&s.outputs.length?' → '+esc(s.outputs.join(', ')):''}</div>${err}</div>`;
 }).join('');
 let pend='';
 if(act.pending){
  const p=act.pending;
  if(p.kind==='upload')pend=`<div class="msg err" style="margin-top:6px">📤 Upload approval: <b>${esc(p.service)}</b> (${esc(p.domain)}) · ${esc(p.filename)} · ${esc(p.size)} bytes · ${esc(p.summary)}<div class="row" style="margin-top:4px"><button class="btn good small" data-df-up="allow_once">Allow once</button><button class="btn gray small" data-df-up="skip">Skip</button><button class="btn red small" data-df-up="cancel">Cancel</button></div></div>`;
  else if(p.kind==='handoff')pend=`<div class="msg" style="margin-top:6px">✋ Manual step: ${esc(p.message||'Site par step poora karo')} ${p.url?('· '+esc(p.url)):''}<div class="row" style="margin-top:4px"><button class="btn good small" data-df-handoff="1">Confirm ho gaya</button><button class="btn gray small" data-df-handoff="0">Skip</button></div></div>`;
 }
 let outs='';
 const o=act.outputs||{};
 const report=[['DOCX',o.docx],['PDF',o.pdf],['XLSX',o.xlsx],['One-pager',o.onepager],['Summary',o.summary],['Review',o.review_summary]].filter(x=>x[1]);
 if(report.length){
  outs+=`<div class="small" style="margin-top:6px;padding:6px 8px;border:1px solid #1e2c46;border-radius:8px"><b>📄 Report files</b>${report.map(x=>`<div><b>${esc(x[0])}</b> · <code style="word-break:break-all">${esc(String(x[1]))}</code></div>`).join('')}${o.engine?`<div class="muted small">Engine: ${esc(o.engine)}</div>`:''}</div>`;
 }
 const ph=Array.isArray(o.phone_files)?o.phone_files:(o.phone_file?[o.phone_file]:[]);
 if(ph.length){
  outs+=`<div class="small" style="margin-top:6px;padding:6px 8px;border:1px solid #1e2c46;border-radius:8px"><b>📱 Phone Files tab</b>${ph.map(p=>`<div><code style="word-break:break-all">${esc(String(p))}</code></div>`).join('')}</div>`;
 } else if(o.filename||o.downloaded_file){
  outs+=`<div class="small" style="margin-top:6px;padding:6px 8px;border:1px solid #1e2c46;border-radius:8px"><b>📄 Output</b>${o.filename?`<div>${esc(String(o.filename))}</div>`:''}${o.downloaded_file?`<div class="muted"><code style="word-break:break-all">${esc(String(o.downloaded_file))}</code></div>`:''}</div>`;
 }
 const n=act.step_count||0, c=act.conditional_count||0, rep=act.repeat_estimate?` · <b>${esc(act.repeat_estimate)}</b>`:'';
 const head=`<div class="muted small" style="margin-bottom:4px">Plan <code>${esc(act.id)}</code> · revision <b>${esc(act.revision)}</b> · ${esc(n)} steps (${esc(c)} conditional)${rep}${act.approved?' · <span class="pill done">approved for run</span>':' · <span class="pill warn">not approved</span>'}${x.active?'':' · <span class="muted">latest run</span>'}</div>`;
 box.innerHTML=head+steps+pend+outs;
 box.querySelectorAll('[data-df-up]').forEach(b=>b.onclick=()=>dfAction('upload',{id:act.id,approval_id:act.pending.id,decision:b.dataset.dfUp}));
 box.querySelectorAll('[data-df-handoff]').forEach(b=>b.onclick=()=>dfAction('handoff',{id:act.id,confirmed:b.dataset.dfHandoff==='1'}));
 if(tl){const ev=(act.timeline||[]).slice(-10).map(e=>`<div>• <b>${esc(e.kind)}</b> ${e.step_id?'['+esc(e.step_id)+'] ':''}${esc(e.message||'')}</div>`).join('');tl.innerHTML=ev?('<b>Timeline</b>'+ev):''}
}
document.getElementById('dfDraft').onclick=async()=>{const ta=document.getElementById('dfTranscript'),text=(ta.value||'').trim();if(!text){msg('dfMsg','Pehle request likho.',false);return}const j=await dfAction('draft',{text});if(j){ta.dataset.touched='';ta.value=(DATA.deskflow.active||{}).edited_transcript||text}};
document.getElementById('dfSave').onclick=async()=>{const act=(DATA.deskflow||{}).active,ta=document.getElementById('dfTranscript');if(!act){msg('dfMsg','Pehle plan preview banao.',false);return}const j=await dfAction('edit',{id:act.id,text:(ta.value||'').trim()});if(j)ta.dataset.touched=''};
document.getElementById('dfRun').onclick=async()=>{const act=(DATA.deskflow||{}).active,ta=document.getElementById('dfTranscript');if(!act){msg('dfMsg','Pehle plan preview banao.',false);return}if((ta.value||'').trim()!==(act.edited_transcript||'')){msg('dfMsg','Transcript badla hai — pehle Save edits dabao (purani approval invalid).',false);return}await dfAction('run',{id:act.id,revision:act.revision,method:'run_button'})};
document.getElementById('dfPause').onclick=()=>{const act=(DATA.deskflow||{}).active;if(act)dfAction('pause',{id:act.id})};
document.getElementById('dfResume').onclick=()=>{const act=(DATA.deskflow||{}).active;if(act)dfAction('resume',{id:act.id})};
document.getElementById('dfCancel').onclick=()=>{const act=(DATA.deskflow||{}).active;if(act)dfAction('cancel',{id:act.id})};
const RS_DAYS={'daily':null,'weekdays':[0,1,2,3,4],'weekends':[5,6],'mon,wed,fri':[0,2,4],'tue,thu,sat':[1,3,5]};
async function rsAction(action,extra){
 try{
  const j=await jfetch('/api/portal/research-schedule',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({action},extra||{}))});
  if(j.schedules)DATA.research_schedules=j.schedules;msg('rsMsg',j.message||(action+' ok'),true);renderResearchSchedules();return j;
 }catch(e){msg('rsMsg',e.message||String(e),false);return null}
}
function renderResearchSchedules(){
 const rows=DATA.research_schedules||[],box=document.getElementById('rsRows'),pillEl=document.getElementById('rsPill');if(!box)return;
 if(pillEl){pillEl.textContent=rows.length?(rows.filter(r=>r.enabled).length+' on / '+rows.length):'none';pillEl.className='pill '+(rows.length?'done':'')}
 if(!rows.length){box.innerHTML='<tr><td colspan="5" class="muted small">Koi schedule nahi — topic + time + Repeat chuno aur <b>Add schedule</b> dabao (ya voice se bolo).</td></tr>';return}
 box.innerHTML=rows.map(r=>{
  const st=String(r.last_status||'never'),en=!!r.enabled,running=!!r.running||st==='running';
  const stCls=(st==='completed'?'done':(st==='failed'?'err':(running||st==='no_change'?'warn':'')));
  const files=(r.last_files||[]).length?'<div class="muted tiny">📄 '+esc((r.last_files||[]).slice(0,4).join(', '))+'</div>':'';
  const tags=(r.only_new?' <span class="pill">delta</span>':'')+(r.language==='hinglish'?' <span class="pill">Hinglish</span>':'')+((r.template&&r.template!=='report')?' <span class="pill">'+esc(r.template)+'</span>':'')+(running?' <span class="pill warn">running…</span>':'');
  const hist=(r.history||[]).slice(-3).map(h=>'<div class="muted tiny">'+esc(String(h.at||'').slice(5))+' · '+esc(h.status||'')+(h.files&&h.files.length?' · '+esc(h.files[0]):'')+'</div>').join('');
  const msgShow=(r.last_message&&['failed','no_change','running'].includes(st))?'<div class="muted tiny">'+esc(String(r.last_message).slice(0,120))+'</div>':'';
  const last=`<span class="pill ${stCls}">${esc(running?'running':st)}</span>${r.last_run_at?'<div class="muted tiny">'+esc(new Date(Number(r.last_run_at)*1000).toLocaleString())+'</div>':''}${files}${msgShow}${hist}`;
  return `<tr data-rs-row="${esc(r.id)}"><td>#${esc(r.id)}</td><td><b>${esc(r.time)}</b><div class="muted tiny">${esc(r.days_label||'Every day')}</div>${en?'':'<span class="pill warn">paused</span>'}${r.next_run_label?'<div class="muted tiny">next '+esc(r.next_run_label)+'</div>':''}${r.next_retry_at>Date.now()/1000?'<div class="muted tiny">retry '+esc(new Date(Number(r.next_retry_at)*1000).toLocaleTimeString())+'</div>':''}</td><td><b>${esc(r.topic)}</b><div class="muted small">${esc(r.formats_label||'')}${r.style?' · '+esc(r.style):''}${r.last_new_sources?' · +'+esc(r.last_new_sources)+' new':''}</div><div>${tags}</div></td><td>${last}</td><td><div class="row" style="gap:4px;flex-wrap:wrap"><button class="btn small" data-rs-run="${esc(r.id)}" ${running?'disabled':''}>▶ Run now</button><button class="btn gray small" data-rs-toggle="${esc(r.id)}" data-rs-en="${en?'0':'1'}">${en?'Pause':'Resume'}</button><button class="btn red small" data-rs-del="${esc(r.id)}">Delete</button></div></td></tr>`;
 }).join('');
 box.querySelectorAll('[data-rs-run]').forEach(b=>b.onclick=()=>rsAction('run',{id:Number(b.dataset.rsRun)}));
 box.querySelectorAll('[data-rs-toggle]').forEach(b=>b.onclick=()=>rsAction(b.dataset.rsEn==='1'?'resume':'pause',{id:Number(b.dataset.rsToggle)}));
 box.querySelectorAll('[data-rs-del]').forEach(b=>b.onclick=()=>{if(confirm('Delete Auto Research schedule #'+b.dataset.rsDel+'?'))rsAction('remove',{id:Number(b.dataset.rsDel)})});
}
if(document.getElementById('rsAdd'))document.getElementById('rsAdd').onclick=async()=>{
 const topic=(document.getElementById('rsTopic').value||'').trim(),time=(document.getElementById('rsTime').value||'08:00').trim();
 if(topic.length<2){msg('rsMsg','Research topic likho (e.g. climate finance 2026).',false);return}
 const rep=document.getElementById('rsDays').value;
 const payload={topic,time,formats:(document.getElementById('rsFormats').value||'docx,pdf').split(','),style:document.getElementById('rsStyle').value||'APA 7',
  language:(document.getElementById('rsLang')||{}).value||'english',template:(document.getElementById('rsTemplate')||{}).value||'report',only_new:!!((document.getElementById('rsOnlyNew')||{}).checked)};
 if(rep==='monthly'){const md=Number((document.getElementById('rsMonthDay')||{}).value||0);if(!(md>=1&&md<=31)){msg('rsMsg','Monthly day 1–31 daalo.',false);return}payload.month_day=md;payload.days=null;}
 else if(rep==='once'){const dt=((document.getElementById('rsDate')||{}).value||'').trim();if(!dt){msg('rsMsg','Once ke liye date chuno.',false);return}payload.on_date=dt;payload.days=null;}
 else{payload.days=RS_DAYS[rep]??null;}
 const j=await rsAction('add',payload);
 if(j&&j.ok){document.getElementById('rsTopic').value=''}
};
function rsTaskAction(action){
 jfetch('/api/portal/research-schedule',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})}).then(j=>{
  msg('rsMsg',j.message||'Task Scheduler done',!!j.ok);
  const st=(j.task&&j.task.status)||{};
  const info=document.getElementById('rsTaskInfo');
  if(info)info.textContent=st.installed?('Task Scheduler ✓ installed — '+(st.command||'')+' (har '+(st.minutes||15)+' min)'):((j.message||'Task Scheduler: installed nahi hai.'));
  if(document.getElementById('rsTaskInstall'))document.getElementById('rsTaskInstall').textContent=st.installed?'Re-install Task Scheduler':'Install Task Scheduler task';
 }).catch(e=>msg('rsMsg','Task Scheduler fail: '+(e.message||e),false));
}
if(document.getElementById('rsTaskInstall'))document.getElementById('rsTaskInstall').onclick=()=>rsTaskAction('install_task');
if(document.getElementById('rsTaskStatus'))document.getElementById('rsTaskStatus').onclick=()=>rsTaskAction('task_status');
function renderBrain(){
 const b=(DATA&&DATA.brain)||{},s=b.settings||{},pill=document.getElementById('brPill');if(!pill)return;
 pill.textContent=(s.mode||'auto')+' · strong:'+(b.strong_available?b.strong_model:'—')+' · offline:'+(b.offline_model||'—');
 pill.className='pill '+(s.mode==='offline'?'warn':(b.strong_available?'done':''));
 const set=(id,v)=>{const e=document.getElementById(id);if(e&&document.activeElement!==e)e.value=v};
 set('brMode',s.mode||'auto');set('brComplex',s.complex_model||'deepseek-v4.1-flash');set('brCap',s.strong_max_calls??3);set('brSubs',s.max_subagents??2);
 set('brOffUrl',s.offline_url||'');set('brOffModel',s.offline_model||'');
 for(const [id,val] of [['brMulti',s.multi_agent!==false],['brVerify',s.verifier!==false]]){const e=document.getElementById(id);if(e)e.checked=!!val}
 const info=document.getElementById('brInfo');if(info)info.innerHTML=`Strong (DeepSeek V4.1): ${b.strong_available?'<span class="pill done">key ready</span>':'<span class="pill warn">OpenCode key nahi</span>'} · Free keys: ${esc((b.free_available||[]).join(', ')||'none')} · Offline: <code>${esc(b.offline_url||'')}</code> (${esc(b.offline_model||'')})`;
}
async function brainAction(action,extra){
 try{const j=await jfetch('/api/portal/ai-brain',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({action},extra||{}))});
  if(j.brain){DATA.brain=j.brain;renderBrain();} msg('brMsg',j.message||'Brain ok',!!j.ok); return j;
 }catch(e){msg('brMsg','Brain action fail: '+(e.message||e),false);return null}
}
if(document.getElementById('brSave'))document.getElementById('brSave').onclick=()=>brainAction('save',{mode:document.getElementById('brMode').value,complex_model:document.getElementById('brComplex').value,strong_max_calls:Number(document.getElementById('brCap').value||0),max_subagents:Number(document.getElementById('brSubs').value||2),multi_agent:document.getElementById('brMulti').checked,verifier:document.getElementById('brVerify').checked,offline_url:document.getElementById('brOffUrl').value,offline_model:document.getElementById('brOffModel').value});
if(document.getElementById('brTest'))document.getElementById('brTest').onclick=()=>brainAction('test_offline');
if(document.getElementById('brRun'))document.getElementById('brRun').onclick=async()=>{
 const goal=(document.getElementById('brGoal').value||'').trim();if(!goal){msg('brMsg','Goal likho.',false);return}
 const out=document.getElementById('brOut');msg('brMsg','Verified team chal rahi hai… (plan → workers → critic)',true);if(out){out.style.display='block';out.textContent='⏳ Running…'}
 try{const j=await jfetch('/api/portal/team-task',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({goal})});
  let txt='';if(j.ok){const v=j.verification||{};txt=(j.final||'')+'\n\n— '+(j.subtasks||[]).length+' subtask(s) · strong calls: '+(j.strong_calls||0)+' · verifier: '+(v.checked?(v.verified?'verified ✓':'issues: '+(v.issues||[]).join('; ')):'off');if(j.plan)txt+='\nPlan: '+j.plan;msg('brMsg','Team task complete · '+(v.verified?'verified ✓':(v.checked?'critic issues — neeche dekho':'verifier off')),!!j.ok);}else{txt=(j.error||'Team task fail');msg('brMsg',txt,false)}
  if(out){out.style.display='block';out.textContent=txt}
 }catch(e){msg('brMsg','Team task fail: '+(e.message||e),false)}
};
function renderEvolve(j){
 const e=document.getElementById('evPill'); if(!e)return;
 const d=j||((DATA&&DATA.evolve)||{});
 e.textContent=((d.lessons??0)+' lessons · '+(d.frequent??0)+' frequent · '+(d.task_docs??0)+' task docs');
}
async function evolveAction(action){
 try{const j=await jfetch('/api/portal/evolve',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action})});
  const out=document.getElementById('evOut'); if(out){out.style.display='block';out.textContent=j.message||''}
  if(j.evolve){DATA.evolve=j.evolve;renderEvolve(j.evolve)}
  return j;
 }catch(e){const out=document.getElementById('evOut'); if(out){out.style.display='block';out.textContent='Memory action fail: '+(e.message||e)} return null}
}
if(document.getElementById('evFreq'))document.getElementById('evFreq').onclick=()=>evolveAction('frequent');
if(document.getElementById('evLessons'))document.getElementById('evLessons').onclick=()=>evolveAction('lessons');
if(document.getElementById('evForgetTasks'))document.getElementById('evForgetTasks').onclick=()=>evolveAction('forget_tasks');
if(document.getElementById('evForgetLessons'))document.getElementById('evForgetLessons').onclick=()=>evolveAction('forget_lessons');
if(document.getElementById('evClean'))document.getElementById('evClean').onclick=()=>evolveAction('clean');
function renderAll(){
 if(!DATA)return;const d=DATA;
 document.getElementById('sub').textContent=`Deep v${d.version} · personal agent of ${(d.owner||{}).name||'Deepanshu Sharma'} · ${d.time}`+(d.trust&&d.trust.paused?' · PAUSED':'');
 document.getElementById('autologin').textContent='Auto-login: '+((d.owner||{}).name||'Deepanshu Sharma');
 document.getElementById('upd').textContent='updated '+new Date().toLocaleTimeString();
 renderCards();renderResume();renderDeskflow();renderOverview();renderAz();renderCommand();renderToday();renderResearchSchedules();renderBrain();renderEvolve();renderMissions();renderExtras();fillTypeFilter();renderTasks();renderVoice();renderAudit();renderMemory();renderSources();renderForms();renderWorkflows();renderProviders();renderPrivacy();renderFeatures();renderSettings();renderPhone();renderAgent();renderHistory();renderConnectors();
}
function renderConnectors(){const b=document.getElementById('connBox');if(!b)return;const m=DATA.mcp_client||{},cs=DATA.connectors||[];const srv=m.servers||[];b.innerHTML=`<div class=\"muted small\">MCP client: ${m.enabled?'<span class=\"pill done\">on</span>':'<span class=\"pill warn\">off</span>'} · external servers: ${srv.length?srv.map(x=>'<code>'+esc(x)+'</code>').join(' '):'koi nahi — <code>Vani/mcp_servers.json</code> me add karo'}</div>`+`<div class=\"muted small\" style=\"margin-top:4px\">Connectors: ${cs.length?cs.map(c=>'<span class=\"pill '+(c.configured?'done':'')+'\">'+esc(c.label||c.id)+'</span>').join(' '):'—'}</div>`+`<div class=\"muted tiny\" style=\"margin-top:4px\">Env keys: SLACK_BOT_TOKEN · NOTION_TOKEN · GITHUB_TOKEN · VANI_TELEGRAM_TOKEN · MCP tools: deep_connector_list / deep_connector_call / deep_mcp_servers</div>`;}
function renderHistory(){const b=document.getElementById('histBox');if(!b)return;const h=DATA.computer_history||{};const apps=(h.apps||[]).map(a=>`<span class="pill">${esc(a.app)} · ${esc(a.count)}</span>`).join(' ');const items=(h.items||[]).slice(0,10).map(it=>{let tm='';try{tm=new Date(it.ts*1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'})}catch(e){}return `<div class="task">${esc(tm)} · <b>${esc(it.app||'—')}</b>${it.title?' — '+esc(it.title):''}</div>`}).join('');b.innerHTML=(h.total?`<div style="margin-bottom:6px">${apps}</div>${items}`:'Abhi koi Computer History nahi — collector background me foreground windows record karta hai (private/incognito/password windows skip hote hain).')+`<div class="muted tiny" style="margin-top:6px">Local SQLite only · collector: ${h.collector?'on':'off'} · MCP tool: <code>deep_computer_history</code></div>`;}
async function refresh(){try{DATA=await jfetch('/api/portal?days='+RANGE);renderAll()}catch(e){document.getElementById('sub').textContent='disconnected — is Deep running? ('+e.message+')'}}
function setTab(t){TAB=t;document.querySelectorAll('#tabs button').forEach(b=>b.classList.toggle('active',b.dataset.tab===t));document.querySelectorAll('.tab').forEach(el=>el.classList.toggle('active',el.id==='tab-'+t))}
document.getElementById('tabs').addEventListener('click',e=>{if(e.target.dataset.tab)setTab(e.target.dataset.tab)});
document.getElementById('psStart').onclick=()=>psAction('start');document.getElementById('psStop').onclick=()=>psAction('stop');
document.getElementById('taskQ').oninput=e=>{taskQ=e.target.value.trim().toLowerCase();renderTasks()};
document.getElementById('taskStatus').onchange=e=>{taskStatus=e.target.value;renderTasks()};
document.getElementById('taskType').onchange=e=>{taskTypeFilter=e.target.value;renderTasks()};
document.getElementById('auditQ').oninput=e=>{auditQ=e.target.value.trim().toLowerCase();renderAudit()};
document.getElementById('auditKind').onchange=e=>{auditKind=e.target.value;renderAudit()};
document.getElementById('auditStatus').onchange=e=>{auditStatus=e.target.value;renderAudit()};
document.getElementById('memFilter').oninput=e=>{memFilter=e.target.value.trim().toLowerCase();renderMemory()};
document.getElementById('auditExport').onclick=()=>{const rows=(DATA&&DATA.audit)||[];const blob=new Blob([JSON.stringify(rows,null,2)],{type:'application/json'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='deep-audit-log.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)};
document.getElementById('dl').onclick=async()=>{try{const j=await jfetch('/api/report');document.getElementById('reporttext').textContent=j.report;document.getElementById('reports').style.display='block';setTab('overview');document.getElementById('reports').scrollIntoView({behavior:'smooth'})}catch(e){alert(e.message)}};
document.getElementById('memAdd').onclick=async()=>{const key=document.getElementById('memKey').value.trim(),value=document.getElementById('memVal').value.trim();if(!key||!value){msg('memMsg','Enter both a key and a value.',false);return}try{await jfetch('/api/portal/memory',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({key,value})});document.getElementById('memKey').value='';document.getElementById('memVal').value='';msg('memMsg','Remembered: '+key,true);await refresh()}catch(e){msg('memMsg',e.message,false)}};
async function addSource(kind,value,title){value=(value||'').trim();if(!value){msg('srcMsg','Enter a value first.',false);return}msg('srcMsg','Adding '+kind+': '+value+' …',true);try{const j=await jfetch('/api/portal/source',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({kind,value,title:title||''})});msg('srcMsg','Added '+kind+': '+(j.title||value)+' ('+(j.docs||j.pages||j.files||0)+' indexed)',true);await refresh()}catch(e){msg('srcMsg',e.message,false)}}
document.getElementById('addGithub').onclick=()=>addSource('github',document.getElementById('srcGithub').value);
document.getElementById('addUrl').onclick=()=>addSource('url',document.getElementById('srcUrl').value);
document.getElementById('addPath').onclick=()=>addSource('path',document.getElementById('srcPath').value,document.getElementById('srcTitle').value);
document.getElementById('addPdf').onclick=async()=>{const f=document.getElementById('pdfFile').files[0];if(!f){msg('srcMsg','Choose a PDF file first.',false);return}if(f.size>30*1024*1024){msg('srcMsg','PDF is larger than 30 MB.',false);return}msg('srcMsg','Uploading and indexing '+f.name+' …',true);try{const b64=await new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>res(String(r.result).split(',')[1]||'');r.onerror=()=>rej(new Error('could not read file'));r.readAsDataURL(f)});const j=await jfetch('/api/portal/pdf',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({filename:f.name,data:b64})});msg('srcMsg','Indexed PDF: '+(j.title||f.name)+' ('+(j.pages||j.docs||0)+' page(s)'+(j.ocr_pages?', OCR on '+j.ocr_pages+' page(s)':'')+(j.encrypted?', encrypted':'')+')',true);document.getElementById('pdfFile').value='';await refresh()}catch(e){msg('srcMsg',e.message,false)}};
document.getElementById('brainSearch').onclick=async()=>{const q=document.getElementById('brainQ').value.trim();if(!q){return}const box=document.getElementById('brainResults');box.innerHTML='<div class="muted small">searching…</div>';try{const j=await jfetch('/api/portal/search?q='+encodeURIComponent(q));box.innerHTML=(j.results||[]).length?j.results.map((r,i)=>`<div class="msg"><b>${esc(r.title||'')}</b> ${r.page?`<span class="pill">page ${r.page}</span>`:''} <span class="muted small">(${esc(r.kind||'')}${r.source?' · '+esc(r.source):''})</span><div class="small" style="margin-top:3px">${esc(r.snippet||'')}</div><div class="row" style="margin-top:5px"><span class="muted small" style="word-break:break-all;flex:1">${esc(r.path||'')}</span><button class="btn gray small" data-preview="${esc(r.path||'')}" data-pvbox="pv-${i}">Preview text</button></div><div id="pv-${i}"></div></div>`).join(''):'<div class="msg">Nothing matched in your local brain.</div>';document.querySelectorAll('[data-preview]').forEach(b=>b.onclick=async()=>{const el=document.getElementById(b.dataset.pvbox);if(!el)return;if(el.dataset.loaded){el.innerHTML='';el.dataset.loaded='';b.textContent='Preview text';return}el.innerHTML='<div class="muted small">loading page text…</div>';try{const d=await jfetch('/api/portal/doc?path='+encodeURIComponent(b.dataset.preview));el.dataset.loaded='1';b.textContent='Hide text';el.innerHTML=`<div class="muted small" style="margin-top:5px">${esc(d.title||'')}${d.page?' · page '+d.page:''} · ${d.chars} chars${d.truncated?' (first '+String((d.text||'').length)+' shown)':''}</div><pre style="max-height:260px;margin-top:4px">${esc(d.text||'')}</pre>`}catch(e){el.innerHTML='<div class="msg err">'+esc(e.message)+'</div>'}})}catch(e){box.innerHTML='<div class="msg err">'+esc(e.message)+'</div>'}};
document.getElementById('brainQ').addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('brainSearch').click()});
document.getElementById('cmdPlan').onclick=async()=>{
 const el=document.getElementById('cmdText'), brief=el.value.trim();
 try{await jfetch('/api/portal/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:'long task: '+brief})});
 msg('cmdMsg','Review the plan on your PC. Only the PC window can approve it.',true)}
 catch(e){msg('cmdMsg',e.message,false)}
};
async function sendPortalCommand(){const el=document.getElementById('cmdText'),text=el.value.trim();if(!text){msg('cmdMsg','Type a command first.',false);return}try{await jfetch('/api/portal/command',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text})});el.value='';msg('cmdMsg','Queued in Deep: '+text,true);await refresh()}catch(e){msg('cmdMsg',e.message,false)}}
document.getElementById('cmdSend').onclick=sendPortalCommand;
document.getElementById('cmdText').addEventListener('keydown',e=>{if(e.key==='Enter')sendPortalCommand()});
document.getElementById('cmdStop').onclick=async()=>{try{await jfetch('/api/portal/stop',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});msg('cmdMsg','Stop requested — the current task will stop.',true);await refresh()}catch(e){msg('cmdMsg',e.message,false)}};
document.getElementById('cmdPause').onclick=async()=>{const paused=!!((DATA&&DATA.command_center)||{}).paused;try{const j=await jfetch('/api/portal/pause',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({paused:!paused})});msg('cmdMsg',j.paused?'Deep paused — new AI tasks will wait.':'Deep resumed.',true);await refresh()}catch(e){msg('cmdMsg',e.message,false)}};
document.getElementById('voiceSession').onchange=e=>{voiceSessionFilter=e.target.value;renderVoice()};
document.getElementById('voiceRefresh').onclick=()=>refresh();
document.getElementById('mapAdd').onclick=async()=>{const label=document.getElementById('mapLabel').value.trim(),field=document.getElementById('mapField').value;if(!label){msg('mapMsg','Enter the form question label first.',false);return}try{const j=await jfetch('/api/portal/formmap',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({label,field})});document.getElementById('mapLabel').value='';msg('mapMsg','Saved mapping: "'+j.mapping.label+'" → '+j.mapping.field_label,true);await refresh()}catch(e){msg('mapMsg',e.message,false)}};
document.getElementById('rangeDays').onchange=e=>{RANGE=Number(e.target.value)||14;refresh()};
function toCSV(rows,cols){const q=v=>{const s=v==null?'':String(typeof v==='object'?JSON.stringify(v):v);return /[",\n\r]/.test(s)?'"'+s.replace(/"/g,'""')+'"':s};return '\ufeff'+[cols.join(',')].concat((rows||[]).map(r=>cols.map(c=>q(r[c])).join(','))).join('\r\n')}
function downloadText(name,text,type){const blob=new Blob([text],{type:type||'text/plain'});const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),3000)}
document.getElementById('taskCsv').onclick=()=>{const rows=currentTasks();downloadText('deep-tasks.csv',toCSV(rows,['ts','command','task_type','source','model','steps','status','duration_ms','answer','error']),'text/csv;charset=utf-8')};
document.getElementById('auditCsv').onclick=()=>{const rows=currentAudit();downloadText('deep-audit-log.csv',toCSV(rows,['ts','kind','name','status','duration_ms','model','task_id','detail']),'text/csv;charset=utf-8')};
document.getElementById('briefRefresh').onclick=async()=>{try{const j=await jfetch('/api/portal/briefing');DATA.briefing=j.briefing;renderToday()}catch(e){msg('remMsg',e.message,false)}};
document.getElementById('remAdd').onclick=async()=>{const text=document.getElementById('remText').value.trim(),due=document.getElementById('remDue').value,min=document.getElementById('remMin').value;if(!text){msg('remMsg','Tell me what to remember.',false);return}const body={text};if(due)body.due=due;else if(min)body.minutes=Number(min);else{msg('remMsg','Pick a date & time or enter minutes from now.',false);return}try{const j=await jfetch('/api/portal/reminder',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});document.getElementById('remText').value='';document.getElementById('remMin').value='';msg('remMsg','Reminder saved ('+fmtDue(j.reminder.due)+').',true);await refresh()}catch(e){msg('remMsg',e.message,false)}};
document.getElementById('rtAdd').onclick=async()=>{const name=document.getElementById('rtName').value.trim(),time=document.getElementById('rtTime').value,command=document.getElementById('rtCmd').value.trim(),days=document.getElementById('rtDays').value;if(!command||!time){msg('rtMsg','Enter a time and a command to run.',false);return}try{await jfetch('/api/portal/routine',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,time,command,days})});document.getElementById('rtName').value='';document.getElementById('rtCmd').value='';msg('rtMsg','Routine saved: '+time+' — '+command,true);await refresh()}catch(e){msg('rtMsg',e.message,false)}};
document.getElementById('jobAdd').onclick=async()=>{const company=document.getElementById('jobCompany').value.trim(),role=document.getElementById('jobRole').value.trim(),url=document.getElementById('jobUrl').value.trim(),status=document.getElementById('jobStatus').value;if(!company||!role){msg('jobMsg','Enter both company and role.',false);return}try{await jfetch('/api/portal/job',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({company,role,url,status})});document.getElementById('jobCompany').value='';document.getElementById('jobRole').value='';document.getElementById('jobUrl').value='';msg('jobMsg','Tracked: '+role+' at '+company,true);await refresh()}catch(e){msg('jobMsg',e.message,false)}};
document.getElementById('ghTokenSave').onclick=async()=>{const tok=document.getElementById('ghToken').value.trim();if(!tok){msg('ghTokenMsg','Paste a GitHub token first (stored encrypted with Windows DPAPI, never shown again).',false);return}try{const j=await jfetch('/api/portal/github-token',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token:tok})});document.getElementById('ghToken').value='';msg('ghTokenMsg','GitHub token saved ('+(j.source||'encrypted file')+').',true);await refresh()}catch(e){msg('ghTokenMsg',e.message,false)}};
document.getElementById('ghTokenClear').onclick=async()=>{if(!confirm('Remove the saved GitHub token?'))return;try{await jfetch('/api/portal/github-token',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clear:true})});msg('ghTokenMsg','Saved GitHub token cleared.',true);await refresh()}catch(e){msg('ghTokenMsg',e.message,false)}};
document.getElementById('refreshSources').onclick=async()=>{msg('ghTokenMsg','Refreshing GitHub/website sources…',true);try{const j=await jfetch('/api/portal/sources/refresh',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});let m='Web sources: '+(j.refreshed||0)+' refreshed'+(j.failed?', '+j.failed+' failed':'');const bad=(j.results||[]).filter(r=>!r.ok).map(r=>r.title+': '+r.error).slice(0,2);if(bad.length)m+=' — '+bad.join('; ');msg('ghTokenMsg',m,j.failed?false:true);await refresh()}catch(e){msg('ghTokenMsg',e.message,false)}};
document.getElementById('routeCheck').onclick=async()=>{const task=document.getElementById('routeTask').value.trim();if(!task)return;try{const j=await jfetch('/api/portal/route',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({task})});const p=j.plan||{};document.getElementById('routeResult').innerHTML=`<div class="msg">Complexity: <b>${esc(p.complexity||'—')}</b> · chosen model: <code>${esc(p.chosen_model||'—')}</code> · primary: <code>${esc(p.primary_model||'—')}</code>${p.strong_model?' · strong: <code>'+esc(p.strong_model)+'</code>':''}<div class="muted small">Fallback chain: ${esc((p.fallback_chain||[]).join(' → ')||'none')}</div></div>`}catch(e){msg('routeResult',e.message,false)}};
document.getElementById('privacySave').onclick=async()=>{const blocked=privacyDraft?[...privacyDraft]:[];try{await jfetch('/api/portal/privacy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({blocked})});privacyDraft=null;msg('privacyMsg',blocked.length?('Saved — '+blocked.length+' categor(y/ies) hidden from cloud AI.'):'Saved — all categories shared with cloud AI.',true);await refresh()}catch(e){msg('privacyMsg',e.message,false)}};
let deferredInstall=null;
window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();deferredInstall=e;const b=document.getElementById('installBtn');if(b)b.style.display='inline-block'});
document.getElementById('installBtn').onclick=async()=>{if(!deferredInstall)return;deferredInstall.prompt();deferredInstall=null;document.getElementById('installBtn').style.display='none'};
if('serviceWorker' in navigator){window.addEventListener('load',()=>{navigator.serviceWorker.register('/sw.js').catch(()=>{})})}
document.querySelectorAll('[data-mode]').forEach(b=>b.onclick=async()=>{const box=b.closest('#tab-extras')?'extrasMsg2':'remMsg';try{const j=await jfetch('/api/portal/mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:b.dataset.mode})});msg(box,'Mode: '+j.modes.mode+(j.modes.dnd?' (DND on)':''),true);await refresh()}catch(e){msg(box,e.message,false)}});
document.getElementById('vpEnroll').onclick=async()=>{msg('vpMsg','Recording 4 seconds — mic par normally bolo…',true);try{const j=await jfetch('/api/portal/voiceprint',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'enroll',seconds:4})});msg('vpMsg','Voice print saved ('+j.voiceprint.samples+' sample) — wake ab aapki awaaz par locked hai.',true);await refresh()}catch(e){msg('vpMsg',e.message,false)}};
document.getElementById('vpClear').onclick=async()=>{if(!confirm('Remove the enrolled voice print?'))return;try{await jfetch('/api/portal/voiceprint',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'clear'})});msg('vpMsg','Voice print cleared.',true);await refresh()}catch(e){msg('vpMsg',e.message,false)}};
async function olAction(action,extra){try{const j=await jfetch('/api/portal/ownerlock',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...(extra||{})})});let m=action;if(j.verified)m='verified ✓';else if(j.verified===false)m='verify failed';const st=j.ownerlock||{};msg('olMsg','Owner lock: '+m+(st.verified?' (verified '+(st.verified_source||'')+')':'')+(st.configured?' · '+(st.methods||[]).join('/'):''),j.verified===false?false:true);document.getElementById('olPin').value='';await refresh()}catch(e){msg('olMsg',e.message,false)}}
document.getElementById('olEnable').onclick=()=>olAction('enable');
document.getElementById('olDisable').onclick=()=>olAction('disable');
document.getElementById('olSetPin').onclick=()=>{const pin=document.getElementById('olPin').value.trim();if(!/^\d{4,8}$/.test(pin)){msg('olMsg','PIN 4 se 8 digits ka hona chahiye.',false);return}olAction('set_pin',{pin})};
document.getElementById('olVerifyPin').onclick=()=>{const pin=document.getElementById('olPin').value.trim();if(!pin){msg('olMsg','PIN enter karo.',false);return}olAction('verify_pin',{pin})};
document.getElementById('olEnrollFace').onclick=()=>olAction('enroll_face');
document.getElementById('olVerifyFace').onclick=()=>olAction('verify_face');
document.getElementById('olVerifyVoice').onclick=()=>olAction('verify_voice');
document.getElementById('wfSelect').onchange=e=>wfLoad(e.target.value);
document.getElementById('wfAddStep').onclick=()=>{wfDraft.push({op:'wait',seconds:1});wfRenderEditor()};
document.getElementById('wfSave').onclick=async()=>{const name=(document.getElementById('wfName').value.trim()||document.getElementById('wfSelect').value||'').trim();if(!name){msg('wfMsg','Workflow ka naam likho.',false);return}try{const steps=wfDraft.map((st,i)=>{const opEl=document.querySelector(`[data-wf-op="${i}"]`),exEl=document.querySelector(`[data-wf-extra="${i}"]`);let ex={};if(exEl){try{ex=JSON.parse(exEl.value||'{}')}catch(e){throw new Error('Step '+(i+1)+' ka JSON galat hai')}}const clean={};Object.entries(ex||{}).forEach(([k,v])=>{if(k!=='op')clean[k]=v});return{op:((opEl&&opEl.value)||st.op||'').trim(),...clean}});const j=await jfetch('/api/portal/workflow',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,steps})});wfSelected=j.workflow.name;msg('wfMsg','Saved workflow "'+j.workflow.name+'" ('+j.workflow.steps.length+' steps).',true);await refresh()}catch(e){msg('wfMsg',e.message,false)}};
document.getElementById('wfRun').onclick=async()=>{const name=wfSelected||document.getElementById('wfSelect').value;if(!name){msg('wfMsg','Pehle workflow select karo.',false);return}try{const j=await jfetch('/api/portal/workflow/run',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});msg('wfMsg','Queued: '+j.command,true);await refresh()}catch(e){msg('wfMsg',e.message,false)}};
document.getElementById('wfDelete').onclick=async()=>{const name=wfSelected||document.getElementById('wfSelect').value;if(!name||!confirm('Delete workflow "'+name+'"?'))return;try{await jfetch('/api/portal/workflow/delete',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name})});wfSelected='';wfDraft=[];document.getElementById('wfName').value='';msg('wfMsg','Workflow deleted.',true);await refresh()}catch(e){msg('wfMsg',e.message,false)}};
document.getElementById('wfSchedule').onclick=async()=>{const name=wfSelected||document.getElementById('wfSelect').value;if(!name){msg('wfMsg','Pehle workflow save/select karo.',false);return}try{const j=await jfetch('/api/portal/workflow/schedule',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,time:document.getElementById('wfTime').value,days:document.getElementById('wfDays').value})});msg('wfMsg','Scheduled: "'+j.routine.name+'" at '+j.routine.time+' (routine #'+j.routine.id+').',true);await refresh()}catch(e){msg('wfMsg',e.message,false)}};
document.getElementById('copyPhone').onclick=async()=>{try{const r=DATA.remote||{},u=r.phone_url||r.public_url||'';if(u){await navigator.clipboard.writeText(u);msg('phoneActionMsg','LAN pairing link copied — phone par paste/kholo.',true)}else msg('phoneActionMsg','Phone link available nahi hai.',false)}catch(e){msg('phoneActionMsg','Copy failed: '+e.message,false)}};
document.getElementById('copyPhonePublic').onclick=async()=>{try{const r=DATA.remote||{},u=r.public_url||'';if(u){await navigator.clipboard.writeText(u);msg('phoneActionMsg','Public HTTPS pairing link copied.',true)}else msg('phoneActionMsg','Public tunnel abhi reachable nahi hai.',false)}catch(e){msg('phoneActionMsg','Copy failed: '+e.message,false)}};
document.getElementById('phoneLink').onclick=function(){if(!this.href)return};
document.getElementById('phoneRotate').onclick=async()=>{if(!confirm('Reset phone pairing token? Purana phone dobara pair karna hoga.'))return;try{const j=await jfetch('/api/portal/phone-action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'rotate'})});msg('phoneActionMsg',j.message||'Pairing token reset ho gaya.',true);await refresh()}catch(e){msg('phoneActionMsg',e.message,false)}};
document.getElementById('phoneCheck').onclick=async()=>{try{const j=await jfetch('/api/portal/phone-action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'check'})});msg('phoneActionMsg',j.message||'Connection checked.',true);await refresh()}catch(e){msg('phoneActionMsg',e.message,false)}};
async function remoteAccessAction(action){try{const j=await jfetch('/api/portal/remote-access',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});msg('raMsg',j.message||'Remote access updated.',true);await refresh();if(action==='start'){let n=0;const t=setInterval(async()=>{n++;await refresh();const st=((DATA.remote||{}).tunnel||{}).state;if(st==='running'||st==='error'||n>=24)clearInterval(t)},2500)}}catch(e){msg('raMsg',e.message,false)}}
async function remoteOnlyAction(action){try{const j=await jfetch('/api/portal/remote-only',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});msg('roMsg',j.message||'Mode updated.',true);await refresh()}catch(e){msg('roMsg',e.message,false)}}
async function tunnelNamedAction(action){try{const body={action:action};if(action==='save'){body.token=(document.getElementById('tnToken')||{}).value||'';body.hostname=(document.getElementById('tnHost')||{}).value||''}const j=await jfetch('/api/portal/tunnel-named',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});msg('tnMsg',j.message||'Named tunnel updated.',true);const t=document.getElementById('tnToken');if(t)t.value='';await refresh()}catch(e){msg('tnMsg',e.message,false)}}
async function alwaysOnAction(action){try{const j=await jfetch('/api/portal/always-on',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:action})});msg('aoMsg',j.message||'Always-on updated.',true);await refresh()}catch(e){msg('aoMsg',e.message,false)}}
document.getElementById('roEnter').onclick=()=>{if(confirm('Deep UI hide karke remote-only mode ON karein? Phone se laptop screen/control + commands chalu rahenge.'))remoteOnlyAction('enter')};
document.getElementById('roExit').onclick=()=>remoteOnlyAction('exit');
document.getElementById('raStart').onclick=()=>remoteAccessAction('start');
document.getElementById('raStop').onclick=()=>remoteAccessAction('stop');
document.getElementById('raCheck').onclick=()=>remoteAccessAction('status');
async function syncAction(action){const folder=document.getElementById('syncFolder').value.trim(),passphrase=document.getElementById('syncPhrase').value;try{const j=await jfetch('/api/portal/sync',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,folder,passphrase})});document.getElementById('syncPhrase').value='';msg('syncMsg',j.message||('Sync '+action+' ok'),true);await refresh()}catch(e){msg('syncMsg',e.message,false)}}
document.getElementById('syncPush').onclick=()=>syncAction('push');
document.getElementById('syncPull').onclick=()=>syncAction('pull');
document.getElementById('azQ').oninput=azFilter;document.getElementById('azKind').onchange=azFilter;
document.getElementById('featQ').oninput=renderFeatures;document.getElementById('featGroup').onchange=renderFeatures;
document.getElementById('hdrAz').onclick=()=>setTab('az');document.getElementById('hdrSettings').onclick=()=>setTab('settings');
document.getElementById('memeMake').onclick=()=>{const t=document.getElementById('memeTopic').value.trim();if(!t){msg('extrasMsg','Meme topic likho, e.g. Monday morning.',false);return}runCmd('make a meme about '+t)};
document.querySelectorAll('[data-run-cmd]').forEach(b=>b.onclick=()=>runCmd(b.dataset.runCmd));
async function aiModeSelect(option){
 try{const j=await jfetch('/api/portal/ai-mode',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({option})});msg('modeMsg',j.message||'AI mode updated.',true);await refresh()}catch(e){msg('modeMsg',e.message,false)}
}
document.getElementById('stModeChain').onclick=()=>aiModeSelect('chain');
document.getElementById('stModeDeepseek').onclick=()=>aiModeSelect('deepseek');
let voiceEditing=false, voicePreviewId=0;
const voiceProfile=document.getElementById('stVoiceProfile'),voiceEngine=document.getElementById('stVoiceEngine');
const player=document.getElementById('voicePlayer'),previewButton=document.getElementById('stVoicePreview');
function stopPreview(){
 voicePreviewId++;player.pause();player.hidden=true;previewButton.disabled=false;
 if(player.src)URL.revokeObjectURL(player.src);
 player.removeAttribute('src');msg('voiceMsg','',true);
}
voiceEngine.onchange=()=>{voiceEditing=true};
document.getElementById('stFastVoice').onchange=()=>{voiceEditing=true};
voiceProfile.onchange=()=>{voiceEditing=true;stopPreview();voiceEngine.value='natural'};
previewButton.onclick=async()=>{
 stopPreview();const id=voicePreviewId;previewButton.disabled=true;
 msg('voiceMsg','Preparing voice on this PC…',true);
 try {
  const r=await fetch('/api/portal/voice-preview',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile:voiceProfile.value})});
  if(!r.ok)throw new Error((await r.json()).error||'Preview unavailable');
  const blob=await r.blob();if(id!==voicePreviewId)return;
  player.src=URL.createObjectURL(blob);player.hidden=false;msg('voiceMsg','',true);
  await player.play().catch(()=>{});
 } catch(e){if(id===voicePreviewId)msg('voiceMsg',e.message,false)}
 finally{if(id===voicePreviewId)previewButton.disabled=false}
};
document.getElementById('stVoiceUse').onclick=async()=>{
 const profile=voiceProfile.value;
 try{
  const j=await jfetch('/api/portal/use-voice',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile})});
  if(profile!==voiceProfile.value)return;
  voiceEngine.value='natural';voiceEditing=false;msg('voiceMsg',j.message,true);
 }catch(e){msg('voiceMsg',e.message,false)}
};
document.getElementById('stReload').onclick=()=>{voiceEditing=false;stopPreview();refresh()};
document.getElementById('stSave').onclick=async()=>{
 const keys={},models={};document.querySelectorAll('[data-st-key]').forEach(el=>{if(el.value.trim())keys[el.dataset.stKey]=el.value.trim()});
 document.querySelectorAll('[data-st-model]').forEach(el=>{models[el.dataset.stModel]=el.value.trim()});
 const hotkeys={};['listen','stop','type','orb','quit','dashboard','appshot'].forEach(k=>{const el=document.getElementById('stHk-'+k);if(el&&el.value.trim())hotkeys[k]=el.value.trim()});
 const body={provider:document.getElementById('stProvider').value,models,keys,ultra:document.getElementById('stUltra').value,strong_model:document.getElementById('stStrongModel').value.trim(),smart_model:document.getElementById('stSmartModel').value.trim(),base_url:document.getElementById('stBaseUrl').value.trim(),fallback:document.getElementById('stFallback').checked,fallback_order:document.getElementById('stFallbackOrder').value.trim(),hotkeys,listen:document.getElementById('stListen').value,mic_device:document.getElementById('stMic').value,mic_sensitivity:document.getElementById('stMicSens').value,wake_model:document.getElementById('stWake').value,followup:Number(document.getElementById('stFollowup').value||10),reply_language:document.getElementById('stReplyLang').value,ui_lang:document.getElementById('stUiLang').value,custom_instructions:document.getElementById('stCustom').value,orb_visible:document.getElementById('stOrbVisible').checked,startup_greeting:document.getElementById('stStartupGreeting').checked,greeting_speak:document.getElementById('stGreetingSpeak').checked,live_screen:document.getElementById('stLiveScreen').checked,speak:document.getElementById('stSpeak').checked,double_esc:document.getElementById('stDoubleEsc').checked,action_speed:document.getElementById('stSpeed').value,daily_budget:Number(document.getElementById('stDailyBudget').value||0),hourly_budget:Number(document.getElementById('stHourlyBudget').value||0),fast_voice:document.getElementById('stFastVoice').checked,voice_engine:voiceEngine.value,voice_profile:voiceProfile.value,voice:document.getElementById('stVoice').value,voice_style:document.getElementById('stVoiceStyle').value.trim(),whisper_model:document.getElementById('stWhisperModel').value.trim(),whisper_beam:Number(document.getElementById('stWhisperBeam').value||2),chrome_profile:document.getElementById('stChromeProfile').value.trim()};
 try{const j=await jfetch('/api/portal/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});voiceEditing=false;const restart=j.restart_required?' Restart Deep dabao (hotkeys/AI/voice/budget apply karne ke liye).':'';msg('settingsMsg',(j.saved||[]).length?('Saved: '+j.saved.join(', ')+'.'+restart):'Koi change nahi tha.',true);document.querySelectorAll('[data-st-key]').forEach(el=>el.value='');await refresh()}catch(e){msg('settingsMsg',e.message,false)}
};
document.getElementById('stRestart').onclick=async()=>{if(!confirm('Restart Deep now? Dashboard 3-6 seconds ke liye disconnect hoga.'))return;try{const j=await jfetch('/api/portal/restart',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});msg('settingsMsg',j.message||'Restart shuru…',true);setTimeout(()=>{let n=0;const t=setInterval(async()=>{n++;try{const r=await fetch('/api/health');if(r.ok){clearInterval(t);location.reload()}else if(n>40)clearInterval(t)}catch(e){if(n>40)clearInterval(t)}},1000)},2500)}catch(e){msg('settingsMsg',e.message,false)}};
async function phoneSave(kind){
 const body={};
 if(kind==='telegram'){const tok=document.getElementById('tgToken').value.trim(),chat=document.getElementById('tgChat').value.trim(),al=document.getElementById('tgAllowed').value.trim();if(!tok&&!chat&&!al){msg('phoneMsg','Kuch naya type karo pehle (token / chat id).',false);return}if(tok)body.telegram_token=tok;if(chat)body.telegram_chat=chat;if(al)body.telegram_allowed_chats=al}
 else{const tok=document.getElementById('waToken').value.trim(),pid=document.getElementById('waPhone').value.trim(),to=document.getElementById('waTo').value.trim();if(!tok&&!pid&&!to){msg('phoneMsg','Kuch naya type karo pehle (token / phone id / recipient).',false);return}if(tok)body.whatsapp_token=tok;if(pid)body.whatsapp_phone_id=pid;if(to)body.whatsapp_to=to}
 try{const j=await jfetch('/api/portal/phone-settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});['tgToken','tgChat','tgAllowed','waToken','waPhone','waTo'].forEach(id=>{const el=document.getElementById(id);if(el)el.value=''});msg('phoneMsg',kind+' saved'+(j.telegram_active?' · bot running':'')+'.',true);await refresh()}catch(e){msg('phoneMsg',e.message,false)}
}
document.getElementById('tgSave').onclick=()=>phoneSave('telegram');
document.getElementById('waSave').onclick=()=>phoneSave('whatsapp');
document.getElementById('tgClear').onclick=async()=>{if(!confirm('Clear saved Telegram token / chat ids?'))return;try{await jfetch('/api/portal/phone-settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clear:['telegram']})});msg('phoneMsg','Telegram settings cleared.',true);await refresh()}catch(e){msg('phoneMsg',e.message,false)}};
document.getElementById('waClear').onclick=async()=>{if(!confirm('Clear saved WhatsApp settings?'))return;try{await jfetch('/api/portal/phone-settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({clear:['whatsapp']})});msg('phoneMsg','WhatsApp settings cleared.',true);await refresh()}catch(e){msg('phoneMsg',e.message,false)}};
document.getElementById('notifyTest').onclick=async()=>{try{const j=await jfetch('/api/portal/notify-test',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'});msg('phoneMsg',j.message||'Test notification bheja.',true)}catch(e){msg('phoneMsg',e.message,false)}};
document.getElementById('msnAdd').onclick=async()=>{
 const name=document.getElementById('msnName').value.trim(),text=document.getElementById('msnText').value.trim();
 if(!text){msg('msnMsg','Mission text likho, e.g. "my screen time daily at 9 am".',false);return}
 if(await missionAction('add',{name,text})){document.getElementById('msnName').value='';document.getElementById('msnText').value=''}
};
document.getElementById('msnAddTpl').onclick=async()=>{
 const template=document.getElementById('msnTemplate').value;
 if(!template){msg('msnMsg','Pehle template select karo.',false);return}
 await missionAction('add_template',{template});
};
try{const q0=new URLSearchParams(location.search);const ht=(location.hash||'').replace('#','');if(q0.get('phonewatch')){PSW.seen=parseInt(q0.get('phonewatch'),10)||0;setTab('phone')}else if(q0.get('tab')&&document.getElementById('tab-'+q0.get('tab'))){setTab(q0.get('tab'))}else if(ht&&document.getElementById('tab-'+ht)){setTab(ht)}}catch(e){}
refresh();setInterval(()=>refresh(),6000);setInterval(()=>psTick(),800);
</script></body></html>"""


class _Handler(BaseHTTPRequestHandler):
    server_version = "DeepLive/2.0"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body, ctype: str = "application/json; charset=utf-8", extra: dict | None = None):
        if isinstance(body, (dict, list)):
            data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Deep-Auto-Login", "Deepanshu Sharma")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass

    def _host(self) -> str:
        return (self.headers.get("Host") or "").split(":")[0].strip("[]").lower()

    def _local(self) -> bool:
        return self._host() in ("127.0.0.1", "localhost", "::1", "")

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "deep_dash_session":
                return v.strip()
        return ""

    def _authorized(self) -> bool:
        """Localhost is always allowed. On the LAN (VANI_LIVE_LAN=true) the session token is required."""
        if self._local():
            return True
        if not _lan_enabled():
            return False
        tok = session_token()
        return self._cookie_token() == tok or (self.headers.get("X-Deep-Token") or "").strip() == tok

    def _same_origin(self) -> bool:
        origin = (self.headers.get("Origin") or "").strip()
        if self._local():
            if not origin:
                return True
            return origin.startswith("http://127.0.0.1") or origin.startswith("http://localhost")
        if not (_lan_enabled() and self._authorized()):
            return False
        if not origin:
            return True
        return urlsplit(origin).netloc.lower() == (self.headers.get("Host") or "").strip().lower()

    def _cookie(self) -> dict:
        return {"Set-Cookie": f"deep_dash_session={session_token()}; Path=/; HttpOnly; SameSite=Strict"}

    def _drain_body(self) -> None:
        """Consume an unread request body before rejecting a POST. Closing a socket with unread data makes Windows
        send a TCP reset, and the client can lose the 403/415 JSON response (seen as ConnectionAbortedError)."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except (TypeError, ValueError):
            n = 0
        left = max(0, min(n, MAX_BODY))
        while left > 0:
            chunk = self.rfile.read(min(left, 65536))
            if not chunk:
                break
            left -= len(chunk)

    def _json_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            raise ValueError("Request body is empty or too large.")
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise ValueError("Invalid JSON body.") from e
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object.")
        return data

    def _portal_post(self, path: str) -> None:
        t0 = time.time()
        from . import dashboard, second_brain
        body = self._json_body()
        if path == "/api/portal/command":
            text = str(body.get("text") or "").strip()
            if not text:
                raise ValueError("Type a command first.")
            if len(text) > 2000:
                raise ValueError("Command is too long (limit 2000 characters).")
            cb = _CONTROL.get("command")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Deep command center is not ready yet (start Deep normally)."})
            cb(text)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("command", "portal command", text[:500], status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "queued": True, "text": text, "state": _command_state()})
        if path == "/api/portal/stop":
            tid = body.get("task_id")
            task_id = None
            if tid not in (None, "", 0, "0"):
                try:
                    task_id = int(tid)
                except (TypeError, ValueError):
                    raise ValueError("task_id must be a number.")
            cb = _CONTROL.get("stop")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Deep stop control is not ready yet."})
            cb(task_id)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("command", "stop task" if task_id else "stop all tasks",
                                   f"task {task_id}" if task_id else "all tasks", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "stopped": task_id or "all", "state": _command_state()})
        if path == "/api/portal/task-resume":
            cb = _CONTROL.get("task_resume")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Task resume control is not ready yet (start Deep normally)."})
            action = str(body.get("action") or "status").strip().lower()
            ident = str(body.get("id") or "").strip()[:120] or None
            try:
                res = cb(action=action, ident=ident)
            except Exception as e:
                dashboard.record_event("command", f"task {action}", str(e)[:200], status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("command", f"task {action}",
                                   (f"#{ident} " if ident else "") + str(res.get("message") or "")[:200],
                                   status="ok" if res.get("ok", True) else "failed", duration_ms=ms)
            return self._send(200, res)
        if path == "/api/portal/deskflow":
            from . import deskflow as _df
            action = str(body.get("action") or "status").strip().lower()
            fid = str(body.get("id") or "").strip()[:80]
            ms = round((time.time() - t0) * 1000, 1)
            try:
                if action in ("status", "list"):
                    return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot()})
                if action in ("draft", "transcript"):
                    text = str(body.get("text") or "").strip()
                    if not text:
                        raise ValueError("Type a request first.")
                    rec = _df.create_draft(text, source="portal", out_root=str(body.get("out_root") or "") or None,
                                           settings=body.get("settings") if isinstance(body.get("settings"), dict) else None)
                    dashboard.record_event("deskflow", "draft preview", f"{rec['id']} rev {rec['revision']} ({len(rec['steps'])} steps)",
                                           status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot(),
                                            "message": f"Plan preview ready (revision {rec['revision']}, {len(rec['steps'])} steps). Run dabao."})
                if action == "edit":
                    text = str(body.get("text") or "").strip()
                    if not text:
                        raise ValueError("Transcript is empty.")
                    rec = _df.edit_transcript(fid, text)
                    dashboard.record_event("deskflow", "transcript edited", f"{fid} rev {rec['revision']} (approval invalidated)",
                                           status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot(),
                                            "message": f"Transcript saved; revision {rec['revision']} — Run dabao."})
                if action in ("approve", "run"):
                    rec0 = _df.load_flow(fid)
                    if not rec0:
                        raise ValueError("Plan not found.")
                    rev = body.get("revision")
                    rev = rec0["revision"] if rev in (None, "") else int(rev)
                    meth = str(body.get("method") or ("run_button" if action == "run" else "run_button")).strip().lower()
                    _df.approve_run(fid, rev, method=meth)
                    if action == "run":
                        out = _df.run_flow(fid)
                        dashboard.record_event("deskflow", "run approved", f"{fid} rev {rec0['revision']} -> {out.get('status')}",
                                               status="ok", duration_ms=round((time.time() - t0) * 1000, 1))
                        return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot(),
                                                "message": f"Run: {out.get('status')}. {out.get('pending', {}).get('message', '') if out.get('pending') else ''}".strip()})
                    dashboard.record_event("deskflow", "plan approved", f"{fid} rev {rec0['revision']}", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot(),
                                            "message": f"Revision {rec0['revision']} approved — Run dabao."})
                if action == "pause":
                    _df.pause_flow(fid)
                elif action == "resume":
                    _df.resume_flow(fid)
                elif action == "cancel":
                    _df.cancel_flow(fid)
                elif action == "handoff":
                    _df.resolve_handoff(fid, confirmed=bool(body.get("confirmed")), selected_file=body.get("selected_file"))
                elif action == "upload":
                    _df.resolve_upload(fid, str(body.get("approval_id") or ""), str(body.get("decision") or ""))
                else:
                    raise ValueError(f"Unknown deskflow action: {action}")
                dashboard.record_event("deskflow", action, fid or "-", status="ok", duration_ms=ms)
                return self._send(200, {"ok": True, "deskflow": _deskflow_snapshot(), "message": f"Plan {action}: ok."})
            except Exception as e:
                dashboard.record_event("deskflow", action, str(e)[:200], status="failed", duration_ms=ms)
                return self._send(400, {"ok": False, "error": str(e)[:220], "deskflow": _deskflow_snapshot()})
        if path == "/api/portal/pause":
            from . import trust
            paused = bool(body.get("paused"))
            if paused:
                trust.pause("portal")
            else:
                trust.resume()
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("command", "pause Deep" if paused else "resume Deep",
                                   "paused from portal" if paused else "resumed from portal", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "paused": bool(trust.paused()), "state": _command_state()})
        if path == "/api/portal/formmap":
            from . import profile as _profile
            label, field = str(body.get("label") or "").strip(), str(body.get("field") or "").strip()
            label_n, field_n = _profile.add_mapping(label, field)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("formmap", "add mapping", f"{label[:120]} -> {field_n}", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "mapping": {"label": label_n, "field": field_n,
                                                          "field_label": _profile.FIELDS.get(field_n, field_n)},
                                    "mappings": _profile.list_mappings()})
        if path == "/api/portal/formmap/delete":
            from . import profile as _profile
            label = str(body.get("label") or "").strip()
            label_n = _profile.normalize_question(label)
            gone = _profile.remove_mapping(label)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("formmap", "remove mapping", label[:180], status="ok" if gone else "failed", duration_ms=ms)
            if not gone:
                raise ValueError("Mapping not found.")
            return self._send(200, {"ok": True, "removed": gone, "label": label_n,
                                    "mappings": _profile.list_mappings()})
        if path == "/api/portal/memory":
            from . import vault
            key, value = str(body.get("key") or "").strip(), str(body.get("value") or "").strip()
            if not key or not value:
                raise ValueError("Both key and value are required.")
            saved = vault.default_vault().remember(key, value)
            second_brain.index_vault()
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("memory", "add", f"Remembered '{saved}': {value[:300]}", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "key": saved, "value": value})
        if path == "/api/portal/memory/delete":
            from . import vault
            key = str(body.get("key") or "").strip()
            if not key:
                raise ValueError("key is required.")
            gone = vault.default_vault().forget(key)
            second_brain.index_vault()
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("memory", "delete", f"Removed memory '{key}'" if gone else f"Memory not found: '{key}'",
                                   status="ok" if gone else "failed", duration_ms=ms)
            if not gone:
                raise ValueError(f"No memory found for '{key}'.")
            return self._send(200, {"ok": True, "removed": gone})
        if path == "/api/portal/source":
            kind = str(body.get("kind") or "").strip()
            value = str(body.get("value") or "").strip()
            title = str(body.get("title") or "").strip()
            try:
                res = second_brain.add_source(kind, value, title=title)
            except Exception as e:
                dashboard.record_event("brain", f"add {kind}", f"{value[:120]} — {str(e)[:250]}", status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", f"add {res.get('kind', kind)}",
                                   f"{res.get('title') or value} — {res.get('docs', 0)} doc(s)", status="ok", duration_ms=ms)
            return self._send(200, res)
        if path == "/api/portal/source/remove":
            value = str(body.get("value") or "").strip()
            if not value:
                raise ValueError("value is required.")
            res = second_brain.remove_source(value)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", "remove source", f"{value[:160]} — {res.get('removed', 0)} doc(s)",
                                   status="ok" if res.get("ok") else "failed", duration_ms=ms)
            if not res.get("ok"):
                raise ValueError(res.get("error") or "Source not found.")
            return self._send(200, res)
        if path == "/api/portal/source/reindex":
            value = str(body.get("value") or "").strip()
            if not value:
                raise ValueError("value is required.")
            try:
                res = second_brain.reindex_source(value)
            except Exception as e:
                dashboard.record_event("brain", "reindex source", f"{value[:160]} — {str(e)[:250]}", status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", "reindex source", f"{value[:160]} — {res.get('docs', 0)} doc(s)",
                                   status="ok", duration_ms=ms)
            return self._send(200, res)
        if path == "/api/portal/pdf":
            filename = str(body.get("filename") or "upload.pdf")
            data_b64 = str(body.get("data") or "")
            try:
                raw = base64.b64decode(data_b64, validate=True)
            except Exception as e:
                raise ValueError("Invalid base64 PDF data.") from e
            title = str(body.get("title") or Path(filename).name)
            try:
                res = second_brain.add_pdf_bytes(filename, raw, title=title)
            except Exception as e:
                dashboard.record_event("brain", "upload pdf", f"{filename[:120]} — {str(e)[:250]}", status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", "upload pdf", f"{title[:120]} — {res.get('pages', 0)} page(s)",
                                   status="ok", duration_ms=ms)
            return self._send(200, res)
        # ---------------- 0.17.0: privacy, routines/reminders, jobs, GitHub token, source refresh, router ----------------
        if path == "/api/portal/privacy":
            from . import privacy as _privacy
            cats = body.get("blocked")
            if not isinstance(cats, list):
                raise ValueError("blocked must be a list of category ids.")
            snap = _privacy.set_blocked(cats)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("privacy", "update cloud sharing rules",
                                   ("hidden: " + ", ".join(snap["blocked"])) if snap["blocked"] else "all categories shared",
                                   status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "privacy": snap})
        if path == "/api/portal/reminder":
            from . import watchers as _watchers
            text = " ".join(str(body.get("text") or "").split())[:500]
            if not text:
                raise ValueError("Tell me what to remind you about.")
            due = _parse_due(body)
            if due <= time.time() - 1:
                raise ValueError("Reminder time must be in the future.")
            item = _watchers.manager().add_reminder(text, due)
            ms = round((time.time() - t0) * 1000, 1)
            due_s = time.strftime("%Y-%m-%d %H:%M", time.localtime(due))
            dashboard.record_event("routine", "reminder added", f"{text[:200]} — {due_s}", status="ok", duration_ms=ms)
            items = _watchers.manager().items()
            return self._send(200, {"ok": True, "reminder": item,
                                    "reminders": sorted(items.get("reminders", []), key=lambda r: float(r.get("due") or 0))})
        if path == "/api/portal/routine":
            from . import watchers as _watchers
            name = " ".join(str(body.get("name") or "").split())[:80]
            when = _watchers.normalize_hhmm(str(body.get("time") or ""))
            if not when:
                raise ValueError("Use a time like 09:00 or 21:30.")
            command = " ".join(str(body.get("command") or "").split())[:500]
            if not command:
                raise ValueError("Tell me what to run for this routine.")
            item = _watchers.manager().add_routine(name or command, when, command, _parse_days(body))
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("routine", "routine added", f"{item.get('name', '')[:80]} at {when} — {command[:160]}",
                                   status="ok", duration_ms=ms)
            items = _watchers.manager().items()
            return self._send(200, {"ok": True, "routine": item, "routines": items.get("routines", [])})
        if path == "/api/portal/research-schedule":
            from . import research_schedule as _rs
            action = str(body.get("action") or "list").strip().lower()
            ms = round((time.time() - t0) * 1000, 1)
            try:
                if action in ("list", "status"):
                    rows = _rs.list_schedules()
                    return self._send(200, {"ok": True, "schedules": rows,
                                            "message": _rs.summary_text() if rows else "No Auto Research schedules yet."})
                if action == "add":
                    sched = _rs.add_schedule(str(body.get("topic") or ""), str(body.get("time") or ""),
                                             days=body.get("days"), formats=body.get("formats"),
                                             style=str(body.get("style") or "APA 7"), name=str(body.get("name") or ""),
                                             catchup_minutes=int(body.get("catchup_minutes") or _rs.DEFAULT_CATCHUP_MIN),
                                             only_new=bool(body.get("only_new")), on_date=body.get("on_date") or None,
                                             month_day=body.get("month_day") or None,
                                             language=str(body.get("language") or "english"),
                                             template=str(body.get("template") or "report"))
                    dashboard.record_event("research_schedule", "schedule added",
                                           f"#{sched['id']} {sched['days_label']} {sched['time']} — {sched['topic'][:120]} "
                                           f"({sched['formats_label']})", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "schedule": sched, "schedules": _rs.list_schedules(),
                                            "message": _rs.schedule_brief(sched)})
                if action in ("pause", "resume"):
                    sid = int(body.get("id"))
                    sched = _rs.update_schedule(sid, enabled=(action == "resume"))
                    dashboard.record_event("research_schedule", action, f"#{sid}", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "schedule": sched, "schedules": _rs.list_schedules(),
                                            "message": f"Schedule #{sid} {'resumed' if action == 'resume' else 'paused'}."})
                if action == "update":
                    sid = int(body.get("id"))
                    fields = {}
                    for k in ("topic", "time", "days", "formats", "style", "name", "enabled", "catchup_minutes",
                              "only_new", "on_date", "month_day", "language", "template", "max_retries", "retry_delay_s"):
                        if k in body and (body.get(k) is not None or k in ("days", "on_date", "month_day")):
                            fields[k] = body.get(k)
                    sched = _rs.update_schedule(sid, **fields)
                    dashboard.record_event("research_schedule", "update", f"#{sid}", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "schedule": sched, "schedules": _rs.list_schedules(),
                                            "message": f"Schedule #{sid} updated."})
                if action == "remove":
                    sid = int(body.get("id"))
                    ok = _rs.remove_schedule(sid)
                    if not ok:
                        raise ValueError(f"Research schedule #{sid} nahi mila.")
                    dashboard.record_event("research_schedule", "remove", f"#{sid}", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "schedules": _rs.list_schedules(),
                                            "message": f"Schedule #{sid} removed."})
                if action in ("run", "run_now"):
                    sid = int(body.get("id"))
                    res = _rs.spawn_run(sid, worker=None, wait=False)
                    if not res.get("ok"):
                        raise ValueError(str(res.get("error") or "Schedule run start nahi hua."))
                    dashboard.record_event("research_schedule", "run now", f"#{sid}", status="ok", duration_ms=ms)
                    return self._send(200, {"ok": True, "started": True, "schedules": _rs.list_schedules(),
                                            "message": str(res.get("message") or "Schedule run started.")})
                if action in ("task_status", "install_task", "remove_task"):
                    from . import taskrunner as _tr
                    if action == "install_task":
                        _res = _tr.install()
                    elif action == "remove_task":
                        _res = _tr.remove()
                    else:
                        _res = {"ok": True}
                    _st = _tr.status()
                    dashboard.record_event("research_schedule", action, f"{_st.get('task')} installed={_st.get('installed')}",
                                           status="ok" if _res.get("ok") else "failed", duration_ms=ms)
                    _msg = _tr.summary() if action == "task_status" else (
                        (f"Windows Task Scheduler task install ✓ (har {_tr.MINUTES} min — tray app band ho to bhi schedules chalenge)."
                         if action == "install_task" and _res.get("ok") else
                         (f"Task Scheduler task hata diya (remove ho gaya)." if action == "remove_task" and _res.get("ok") else
                          str(_res.get("error") or "Task Scheduler action fail."))))
                    return self._send(200 if _res.get("ok") else 400, {"ok": bool(_res.get("ok", True)),
                                                                       "task": {**_res, "status": _st},
                                                                       "schedules": _rs.list_schedules(), "message": _msg})
                raise ValueError(f"Unknown research schedule action: {action}")
            except Exception as e:
                dashboard.record_event("research_schedule", action, str(e)[:200], status="failed", duration_ms=ms)
                return self._send(400, {"ok": False, "error": str(e)[:220], "schedules": _rs.list_schedules()})
        if path == "/api/portal/ai-brain":
            from . import brain as _brain
            action = str(body.get("action") or "status").strip().lower()
            ms = round((time.time() - t0) * 1000, 1)
            try:
                if action in ("save", "status"):
                    if action == "save":
                        fields = {}
                        for k in ("mode", "complex_model", "strong_max_calls", "multi_agent", "verifier",
                                  "max_subagents", "offline_url", "offline_model", "role_models"):
                            if k in body and body.get(k) is not None:
                                fields[k] = body.get(k)
                        cfg = _brain.save(fields)
                        message = "Brain settings saved."
                        dashboard.record_event("brain", "settings saved", f"mode={cfg['mode']} complex={cfg['complex_model']} multi_agent={cfg['multi_agent']}", status="ok", duration_ms=ms)
                    else:
                        cfg = _brain.load()
                        message = "Brain status."
                    shot = _brain.snapshot(cfg)
                    shot["message"] = message
                    return self._send(200, {"ok": True, "brain": shot, "message": message})
                if action == "test_offline":
                    res = _brain.ping_offline(_brain.load())
                    return self._send(200, {"ok": True, "test": res, "brain": _brain.snapshot(), "message": res.get("message") or res.get("error") or "Offline test."})
                raise ValueError(f"Unknown ai-brain action: {action}")
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)[:220], "brain": _brain.snapshot()})
        if path == "/api/portal/team-task":
            from . import brain as _brain
            goal = str(body.get("goal") or "").strip()
            if not goal:
                return self._send(400, {"ok": False, "error": "goal chahiye."})
            res = _brain.run_team(goal, context=str(body.get("context") or ""))
            return self._send(200 if res.get("ok") else 502, res)
        if path == "/api/portal/evolve":  # 0.52.0 self-improving memory actions (frequent / lessons / forget / clean)
            from . import evolve as _evolve
            action = str(body.get("action") or "report").strip().lower()
            res = _evolve.run_action(action, body.get("arg"))
            ms = round((time.time() - t0) * 1000, 1)
            try:
                dashboard.record_event("evolve", action, str(res.get("message") or "")[:160],
                                       status="ok" if res.get("ok") else "failed", duration_ms=ms)
            except Exception:
                pass
            return self._send(200 if res.get("ok") else 400, res)
        if path == "/api/portal/phone-devices":
            from . import devices as _dev
            action = str(body.get("action") or "list").strip().lower()
            ms = round((time.time() - t0) * 1000, 1)
            try:
                if action == "list":
                    return self._send(200, {"ok": True, "devices": _dev.summary(), "message": "Paired devices."})
                did = str(body.get("id") or "").strip()
                if action == "revoke":
                    rec = _dev.revoke(did)
                    if not rec:
                        raise ValueError("Device nahi mila.")
                    msg = f"Device '{rec.get('name') or rec['id']}' revoke ho gaya — is phone ki requests ab 401 hongi."
                elif action == "restore":
                    rec = _dev.restore(did)
                    if not rec:
                        raise ValueError("Device nahi mila.")
                    msg = f"Device '{rec.get('name') or rec['id']}' wapas allow ho gaya."
                elif action == "remove":
                    if not _dev.remove(did):
                        raise ValueError("Device nahi mila.")
                    rec = {"id": did}
                    msg = "Device list se hata diya."
                else:
                    raise ValueError(f"Unknown phone-devices action: {action}")
                dashboard.record_event("security", f"device {action}", f"{did[:40]}", status="ok", duration_ms=ms)
                return self._send(200, {"ok": True, "device": rec, "devices": _dev.summary(), "message": msg})
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)[:200], "devices": _dev.summary()})
        if path == "/api/portal/item/delete":
            from . import watchers as _watchers
            try:
                item_id = int(body.get("id"))
            except (TypeError, ValueError) as e:
                raise ValueError("id must be a number.") from e
            gone = _watchers.manager().remove(item_id)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("routine", "routine/reminder removed", f"item #{item_id}",
                                   status="ok" if gone else "failed", duration_ms=ms)
            if not gone:
                raise ValueError("No reminder, routine or watcher with that id.")
            items = _watchers.manager().items()
            return self._send(200, {"ok": True, "removed": gone, **items})
        if path == "/api/portal/job":
            from . import career as _career
            app_item = _career.add_application(str(body.get("company") or ""), str(body.get("role") or ""),
                                               url=str(body.get("url") or ""), status=str(body.get("status") or "applied"),
                                               location=str(body.get("location") or ""),
                                               salary=str(body.get("salary") or ""), notes=str(body.get("notes") or ""))
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("job", "application added",
                                   f"{app_item['role']} at {app_item['company']} [{app_item['status']}]",
                                   status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "application": app_item, "jobs": _career.list_applications()})
        if path == "/api/portal/job/update":
            from . import career as _career
            try:
                app_id = int(body.get("id"))
            except (TypeError, ValueError) as e:
                raise ValueError("id must be a number.") from e
            updated = _career.update_application(app_id, status=body.get("status"), notes=body.get("notes"),
                                                 salary=body.get("salary"))
            ms = round((time.time() - t0) * 1000, 1)
            if not updated:
                dashboard.record_event("job", "application update", f"#{app_id} not found", status="failed",
                                       duration_ms=ms)
                raise ValueError("No application with that id.")
            dashboard.record_event("job", "application updated", f"#{app_id} → {updated['status']}", status="ok",
                                   duration_ms=ms)
            return self._send(200, {"ok": True, "application": updated, "jobs": _career.list_applications()})
        if path == "/api/portal/job/delete":
            from . import career as _career
            try:
                app_id = int(body.get("id"))
            except (TypeError, ValueError) as e:
                raise ValueError("id must be a number.") from e
            gone = _career.delete_application(app_id)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("job", "application removed", f"#{app_id}",
                                   status="ok" if gone else "failed", duration_ms=ms)
            if not gone:
                raise ValueError("No application with that id.")
            return self._send(200, {"ok": True, "removed": gone, "jobs": _career.list_applications()})
        if path == "/api/portal/github-token":
            if body.get("clear"):
                gone = second_brain.clear_github_token()
                ms = round((time.time() - t0) * 1000, 1)
                dashboard.record_event("brain", "github token cleared", "local encrypted token removed",
                                       status="ok" if gone else "failed", duration_ms=ms)
                return self._send(200, {"ok": True, "cleared": gone, **second_brain.github_token_status()})
            token = str(body.get("token") or "").strip()
            try:
                second_brain.set_github_token(token)
            except Exception as e:
                dashboard.record_event("brain", "github token save", str(e)[:200], status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", "github token saved", "stored encrypted with Windows DPAPI (value not logged)",
                                   status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, **second_brain.github_token_status()})
        if path == "/api/portal/sources/refresh":
            try:
                res = second_brain.refresh_all_web()
            except Exception as e:
                dashboard.record_event("brain", "refresh web sources", str(e)[:220], status="failed",
                                       duration_ms=round((time.time() - t0) * 1000, 1))
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("brain", "refresh web sources",
                                   f"{res.get('refreshed', 0)} refreshed, {res.get('failed', 0)} failed",
                                   status="ok" if not res.get("failed") else "failed", duration_ms=ms)
            return self._send(200, {"ok": True, **res})
        if path == "/api/portal/router/reset":
            from . import router as _router
            model = str(body.get("model") or "").strip()[:120] or None
            _router.reset(model)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("router", "reset cooldown", model or "all models", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "reset": model or "all"})
        if path == "/api/portal/route":
            from . import router as _router
            import vani.providers as _prov
            chain = [{"id": e["id"], "model": e["model"], "name": e.get("name", "")}
                     for e in _prov.provider_chain(os.environ)]
            plan = _router.route_plan(chain, str(body.get("task") or "")[:500])
            return self._send(200, {"ok": True, "plan": plan})
        # ---------------- 0.18.0 advanced packs ----------------
        if path == "/api/portal/workflow":
            from . import workflows as _wf
            res = _wf.upsert(str(body.get("name") or ""), body.get("steps"))
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("workflow", "workflow saved",
                                   f"{res['name']} — {len(res.get('steps', []))} step(s), slots {', '.join(res.get('slots', [])) or 'none'}",
                                   status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "workflow": res, "workflows": _wf.export_all()})
        if path == "/api/portal/workflow/delete":
            from . import workflows as _wf
            name = str(body.get("name") or "").strip()
            gone = _wf.delete(name)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("workflow", "workflow deleted", name[:120], status="ok" if gone else "failed",
                                   duration_ms=ms)
            if not gone:
                raise ValueError("Workflow not found.")
            return self._send(200, {"ok": True, "removed": True, "workflows": _wf.export_all()})
        if path == "/api/portal/workflow/run":
            from . import workflows as _wf
            name = str(body.get("name") or "").strip()
            wf = _wf.get(name)
            if not wf:
                raise ValueError("Workflow not found.")
            cb = _CONTROL.get("command")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Deep command queue is not ready yet."})
            cmd = f"run workflow {wf['name']}"
            cb(cmd)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("workflow", "workflow run", f"{wf['name']} → {cmd}", status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "queued": True, "command": cmd, "state": _command_state()})
        if path == "/api/portal/workflow/schedule":
            from . import workflows as _wf, watchers as _watchers
            name = str(body.get("name") or "").strip()
            wf = _wf.get(name)
            if not wf:
                raise ValueError("Workflow not found.")
            when = _watchers.normalize_hhmm(str(body.get("time") or ""))
            if not when:
                raise ValueError("Use a time like 09:00 or 21:30.")
            days = _parse_days(body)
            item = _watchers.manager().add_routine(f"Workflow: {wf['name']}"[:80], when, f"run workflow {wf['name']}", days)
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("workflow", "workflow scheduled", f"{wf['name']} at {when} (days {days or 'daily'})",
                                   status="ok", duration_ms=ms)
            return self._send(200, {"ok": True, "routine": item, "routines": _watchers.manager().items().get("routines", [])})
        if path == "/api/portal/ownerlock":
            from . import ownerlock as _ol
            action = str(body.get("action") or "").strip().lower()
            detail, ok = action, True
            try:
                if action == "enable":
                    _ol.set_enabled(True)
                elif action == "disable":
                    _ol.set_enabled(False)
                elif action == "set_pin":
                    _ol.set_pin(str(body.get("pin") or ""))
                    detail = "pin set"
                elif action == "clear_pin":
                    ok = _ol.clear_pin()
                    detail = "pin cleared"
                elif action == "verify_pin":
                    ok = _ol.verify_pin(str(body.get("pin") or ""))
                    detail = "verify pin"
                elif action == "enroll_face":
                    _ol.enroll_face()
                    detail = "face enrolled"
                elif action == "clear_face":
                    ok = _ol.clear_face()
                    detail = "face cleared"
                elif action == "verify_face":
                    ok, score = _ol.verify_face_camera()
                    detail = f"verify face ({score:.2f})"
                elif action == "verify_voice":
                    ok, score = _ol.verify_voice_mic()
                    detail = f"verify voice ({score:.2f})"
                else:
                    raise ValueError("Unknown owner lock action.")
            except ValueError as e:
                ms = round((time.time() - t0) * 1000, 1)
                dashboard.record_event("ownerlock", action or "ownerlock", str(e)[:200], status="failed", duration_ms=ms)
                raise
            ms = round((time.time() - t0) * 1000, 1)
            dashboard.record_event("ownerlock", detail[:60], f"ok={ok}",
                                   status="ok" if ok else "failed", duration_ms=ms)
            return self._send(200, {"ok": True, "verified": bool(ok) if action.startswith("verify_") else None,
                                    "ownerlock": _ol.status()})
        if path == "/api/portal/voiceprint":
            from . import voiceprint as _vp
            action = str(body.get("action") or "").strip().lower()
            if action == "enroll":
                try:
                    _vp.enroll_from_mic(float(body.get("seconds") or 4.0))
                except Exception as e:
                    dashboard.record_event("voiceprint", "enroll failed", str(e)[:200], status="failed",
                                           duration_ms=round((time.time() - t0) * 1000, 1))
                    raise
                dashboard.record_event("voiceprint", "enrolled", "voice print saved locally (no audio stored)",
                                       status="ok", duration_ms=round((time.time() - t0) * 1000, 1))
            elif action == "clear":
                gone = _vp.clear()
                dashboard.record_event("voiceprint", "cleared", "ok" if gone else "not enrolled",
                                       status="ok", duration_ms=round((time.time() - t0) * 1000, 1))
            else:
                raise ValueError("Use action enroll or clear.")
            return self._send(200, {"ok": True, "voiceprint": _vp.status()})
        if path == "/api/portal/mode":
            from . import modes as _modes
            mode = str(body.get("mode") or "normal").strip().lower()
            if mode == "auto":
                snap_m = _modes.clear_manual()
            else:
                snap_m = _modes.set_manual(mode, float(body.get("minutes") or 30))
            dashboard.record_event("modes", "manual mode", f"{snap_m.get('mode')} (dnd {'on' if snap_m.get('dnd') else 'off'})",
                                   status="ok", duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "modes": snap_m})
        if path == "/api/portal/mission":
            from . import missions as _ms
            action = str(body.get("action") or "list").strip().lower()
            ms_t0 = time.time()
            if not features.on("missions") and action != "list":
                raise ValueError("Missions off hain — Settings → Features → Missions on karo.")
            if action == "list":
                return self._send(200, {"ok": True, "missions": _ms.summary(), "message": _ms.text()})
            out_extra = {}
            if action == "add_template":
                tpl = str(body.get("template") or "").strip()
                m = _ms.add_from_template(tpl, str(body.get("name") or "").strip() or None)
                msg = f"Mission #{m['id']} saved: {m['name']}" + (f" · next {_ms.when_text(m['next_run'])}" if m.get("next_run") else "")
                out_extra = {"mission": m}
            elif action == "add":
                name, text = str(body.get("name") or "").strip(), str(body.get("text") or "").strip()
                if not text:
                    raise ValueError("Mission text likho, e.g. 'my screen time daily at 9 am'.")
                m = _ms.create_from_text(name, text)
                msg = f"Mission #{m['id']} saved: {m['name']}" + (f" · next {_ms.when_text(m['next_run'])}" if m.get("next_run") else "")
                out_extra = {"mission": m}
            else:
                ident = body.get("id")
                if ident is None:
                    raise ValueError("Mission id chahiye.")
                if action == "run":
                    res = _ms.run_now(ident)
                    if not res.get("ok"):
                        raise ValueError(res.get("error") or "Mission run failed.")
                    msg = res.get("message") or f"Mission #{res.get('id')} queued."
                elif action in ("pause", "resume", "delete", "remove"):
                    act = "delete" if action == "remove" else action
                    res = (_ms.remove(ident) if act == "delete"
                           else ((_ms.pause(ident) if act == "pause" else _ms.resume(ident))))
                    if not res.get("ok"):
                        raise ValueError(res.get("error") or "Mission action failed.")
                    msg = (f"Mission '{res.get('name', '')}' deleted." if act == "delete"
                           else f"Mission '{res.get('name', '')}' {res.get('status', act)}.")
                else:
                    raise ValueError("action list/add/add_template/run/pause/resume/delete.")
                out_extra = {"result": res}
            dashboard.record_event("missions", action.replace("_", " "), msg[:180], status="ok",
                                   duration_ms=round((time.time() - ms_t0) * 1000, 1))
            return self._send(200, {"ok": True, **out_extra, "missions": _ms.summary(), "message": msg})
        if path == "/api/portal/sync":
            from . import sync as _sync
            action = str(body.get("action") or "status").strip().lower()
            if not features.on("encrypted_sync") and action != "status":
                raise ValueError("Encrypted sync off hai — Settings → Features me Encrypted sync on karo (VANI_SYNC=true).")
            folder = str(body.get("folder") or os.environ.get("VANI_SYNC_DIR") or "").strip()
            phrase = str(body.get("passphrase") or os.environ.get("VANI_SYNC_PASSPHRASE") or "").strip()
            if action == "status":
                return self._send(200, {"ok": True, "folder_set": bool(folder), "passphrase_set": bool(phrase),
                                        "feature": bool(features.on("encrypted_sync"))})
            if not folder:
                raise ValueError("Sync folder set karo (portal me ya VANI_SYNC_DIR).")
            if not phrase:
                raise ValueError("Sync passphrase chahiye (portal me ya VANI_SYNC_PASSPHRASE).")
            if action == "push":
                p = _sync.sync_to_folder(folder, phrase)
                ms = round((time.time() - t0) * 1000, 1)
                dashboard.record_event("sync", "push", f"bundle written: {p.name}", status="ok", duration_ms=ms)
                return self._send(200, {"ok": True, "action": "push", "path": str(p),
                                        "message": f"Encrypted sync bundle likh diya: {p}"})
            if action == "pull":
                res = _sync.pull_from_folder(folder, phrase)
                ms = round((time.time() - t0) * 1000, 1)
                dashboard.record_event("sync", "pull",
                                       f"{res.get('env', 0)} env, {res.get('vault', 0)} vault facts, {res.get('aliases', 0)} shortcuts",
                                       status="ok", duration_ms=ms)
                return self._send(200, {"ok": True, "action": "pull", "result": res,
                                        "message": f"Sync import ho gaya: {res.get('env', 0)} settings, {res.get('vault', 0)} vault facts. Restart Deep to apply."})
            raise ValueError("action push, pull or status.")
        if path == "/api/portal/ai-mode":
            from . import aimode as _aimode
            if "option" in body:
                option = str(body.get("option") or "").strip()
            elif "quality" in body:  # 0.22.1 compatibility: true → Option 2, false → Option 1
                option = "deepseek" if _as_bool(body.get("quality"), "quality") else "chain"
            else:
                raise ValueError("option bhejo: 'chain' (Option 1) ya 'deepseek' (Option 2).")
            res = _aimode.select(option)
            saved = res.get("saved") or []
            applied = False
            cb_reload = _CONTROL.get("reload_ai")
            if saved and callable(cb_reload):
                try:
                    applied = bool(cb_reload())
                except Exception as e:
                    print(f"[ai-mode] live reload failed: {type(e).__name__}: {str(e)[:120]}")
            res["applied"] = applied
            res["restart_required"] = bool(saved) and not applied
            base_msg = str(res.get("message") or "")
            if not saved:
                note = ""
            elif applied:
                note = " Turant apply ho gaya — restart ki zaroorat nahi."
            else:
                note = " Restart Deep dabao taaki har task naye model par jaye."
            res["message"] = base_msg + note
            ev_detail = "option 2 — only DeepSeek V4.1" if res.get("option") == "deepseek" else "option 1 — free chain"
            dashboard.record_event("ai_mode", ev_detail, res["message"][:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            res["settings"] = _settings_snapshot()
            return self._send(200, res)
        if path in ("/api/portal/voice-preview", "/api/portal/use-voice"):
            profile = str(body.get("profile") or "")
            if profile not in natural_voice.PROFILES:
                raise ValueError("Unknown voice profile")
            if path == "/api/portal/voice-preview":
                try:
                    wav = natural_voice.preview(profile)
                except Exception:
                    return self._send(503, {"ok": False, "error": "Could not load the local voice pack. Check the installation and first download."})
                return self._send(200, wav, "audio/wav")
            use = _CONTROL.get("use_voice")
            if not callable(use):
                return self._send(503, {"ok": False, "error": "Start Deep to apply a voice."})
            return self._send(200, {"ok": True, "message": use(profile, preview=False)})
        if path == "/api/portal/settings":
            res = apply_settings(body)
            res["message"] = ("Settings saved: " + ", ".join(res["saved"])) if res["saved"] else "Koi change nahi tha."
            return self._send(200, res)
        if path == "/api/portal/features":
            return self._send(200, apply_feature(body))
        if path == "/api/portal/phone-screen":
            from . import phone as _phone
            action = str(body.get("action") or "status").strip().lower()
            if action == "start":
                st = _phone.screen_watch_on(source="dashboard")
                msg = ("Phone screen live watch ON — phone se frames aane lagenge." if st.get("listening")
                       else "Phone screen live watch ON — phone ka signal wait kar raha hoon (Deep app 0.30.0+, paired + Accessibility ON).")
            elif action == "stop":
                st = _phone.screen_watch_off()
                msg = "Phone screen watch OFF."
            elif action == "status":
                st = _phone.screen_watch_status()
                msg = "Phone screen watch status."
            else:
                raise ValueError("action 'start', 'stop' ya 'status' bhejo.")
            dashboard.record_event("phone_screen", action, msg[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "action": action, "message": msg, "screen_watch": st})
        if path == "/api/portal/phone-action":
            from . import phone as _phone
            action = str(body.get("action") or "").strip().lower()
            if action == "rotate":
                _phone.rotate_token()  # ValueError when VANI_PHONE_TOKEN is fixed -> 400
                dash = _phone.link_status(refresh=True)
                msg = "Naya pairing token ban gaya — purane phone ko dobara QR/link se pair karna hoga."
            elif action == "check":
                dash = _phone.link_status(refresh=True)
                msg = str(dash.get("hint") or "Checked.")
            else:
                raise ValueError("action 'rotate' ya 'check' bhejo.")
            dashboard.record_event("phone", f"phone {action}", msg[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "action": action, "message": msg, "phone": dash,
                                    "phone_url": _phone.url(with_token=True, lan=True) if _phone.running() else "",
                                    "qr_url": "/api/portal/qr.png?target=phone"})
        if path == "/api/portal/tunnel-named":
            from . import tunnel as _tunnel
            action = str(body.get("action") or "status").strip().lower()
            if action == "save":
                st = _tunnel.save_named(body.get("token"), body.get("hostname"))
                msg = ("Named tunnel config save ho gaya" + (f" — hostname https://{st['hostname']}" if st.get("hostname") else "")
                       + ". Ab Remote access Stop → Start karo (ya Deep restart) taaki cloudflared named mode me chale.")
            elif action == "clear":
                st = _tunnel.clear_named()
                msg = "Named tunnel config clear ho gaya — ab quick tunnel use hoga (Remote access Stop → Start)."
            else:
                raise ValueError("action 'save' ya 'clear' bhejo.")
            dashboard.record_event("tunnel_named", action, msg[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            nc = _tunnel.named_config({})
            return self._send(200, {"ok": True, "action": action, "message": msg,
                                    "named_configured": bool(st.get("named_configured")),
                                    "hostname": st.get("hostname") or "", "token_set": bool(nc.get("token"))})
        if path == "/api/portal/always-on":
            from . import always_on as _always_on
            action = str(body.get("action") or "status").strip().lower()
            if action == "status":
                st = _always_on.status()
                msg = str(st.get("note") or "Always-on status.")
            elif action == "install":
                st = _always_on.install_autostart()
                msg = ("Auto-start set ho gaya — Windows login par Deep khud start hoga (OpenCode/terminal ki zaroorat nahi)."
                       if st.get("matches_current") else str(st.get("note") or "Auto-start shortcut update hua."))
            elif action == "launch":
                res = _always_on.launch_detached()
                st = _always_on.status()
                msg = ("Deep background me detached start ho gaya (OpenCode band ho to bhi chalega)." if res.get("ok")
                       else ("Background start fail: " + str(res.get("error") or "")[:140]))
                st["launch_ok"] = bool(res.get("ok"))
                st["launch_pid"] = int(res.get("pid") or 0)
            else:
                raise ValueError("action 'status', 'install' ya 'launch' bhejo.")
            dashboard.record_event("always_on", action, msg[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "action": action, "message": msg, "always_on": st})
        if path == "/api/portal/remote-only":
            action = str(body.get("action") or "").strip().lower()
            cb = _CONTROL.get("remote_only")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Remote-only mode sirf running Deep app me available hai."})
            res = cb(action)
            if not isinstance(res, dict):
                res = {"ok": True, "message": ""}
            dashboard.record_event("remote_only", action or "mode", str(res.get("message") or "")[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            st_fn = _CONTROL.get("remote_only_state")
            try:
                res["remote_only"] = bool(st_fn()) if callable(st_fn) else bool(res.get("remote_only"))
            except Exception:
                res["remote_only"] = bool(res.get("remote_only"))
            res.setdefault("ok", True)
            res["action"] = action
            res["message"] = str(res.get("message") or "")
            return self._send(200, res)
        if path == "/api/portal/remote-access":
            from . import phone as _phone, tunnel as _tunnel
            from .config import save_setting
            if not features.on("remote_access"):
                raise ValueError("Remote access off hai — Settings → Features → Remote access on karo.")
            action = str(body.get("action") or "status").strip().lower()
            if action == "stop":
                _tunnel.stop()
                save_setting("VANI_TUNNEL", "off")
                msg = "Remote access band ho gaya — ab phone sirf same Wi-Fi (LAN) se chalega. (VANI_TUNNEL=off saved)"
            elif action == "start":
                if not (features.on("phone_companion") and _phone.running()):
                    raise ValueError("Phone app server band hai — Settings → Features → Phone Companion on karo aur Deep restart karo.")
                save_setting("VANI_TUNNEL", "auto")
                st0 = _tunnel.status()
                already = st0.get("state") == "running" and bool(st0.get("url"))
                healthy = str(st0.get("health") or "ok") != "unreachable"
                if already and healthy:
                    msg = f"Remote access already ON: {st0.get('url')}"
                else:
                    if already or st0.get("state") == "starting":
                        _tunnel.stop()  # 0.34.4: stale/dead public tunnel -> fresh URL (LAN stays up)
                        time.sleep(0.2)
                    _tunnel.start_async(port=int(_phone._STATE.get("port") or 47830))
                    msg = ("Purana public tunnel reachable nahi tha — naya tunnel start ho raha hai (10-40 s). "
                           "Tab tak LAN QR use karo." if already else
                           "Remote access start ho raha hai (cloudflared download + HTTPS tunnel, 10-40 s) — "
                           "status apne aap update hoga.")
            elif action in ("status", "check"):
                msg = "Remote access status refreshed."
            else:
                raise ValueError("action start, stop ya status bhejo.")
            ts = {k: v for k, v in _tunnel.status().items() if k != "tail"}
            ts["public_pair_url"] = public_phone_url()
            dashboard.record_event("remote_access", action, msg[:180], status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "action": action, "message": msg, "tunnel": ts,
                                    "public_url": ts.get("public_pair_url") or "",
                                    "phone_url": _phone.url(with_token=True, lan=True) if _phone.running() else ""})
        if path == "/api/portal/phone-settings":
            return self._send(200, apply_phone_settings(body))
        if path == "/api/portal/notify-test":
            from . import phone as _phone
            _phone.notify("Deep test", "Dashboard se test notification — Deep sab jagah pahunch raha hai!")
            dashboard.record_event("phone", "test notification", "sent from dashboard", status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            return self._send(200, {"ok": True, "message": "Test notification bhej diya (phone page + Telegram/WhatsApp agar configured)."})
        if path == "/api/portal/restart":
            cb = _CONTROL.get("restart")
            if not callable(cb):
                return self._send(503, {"ok": False, "error": "Restart sirf running Deep app se available hai (command center connected nahi)."})
            print("[portal] restart Deep requested")
            dashboard.record_event("portal", "restart Deep", "requested from dashboard Settings", status="ok",
                                   duration_ms=round((time.time() - t0) * 1000, 1))
            threading.Timer(0.5, cb).start()  # let this HTTP response reach the browser before Deep restarts
            return self._send(200, {"ok": True, "message": "Restart shuru — Deep 3-6 seconds me wapas aa jayega."})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_GET(self):
        u = urlsplit(self.path)
        if not self._authorized():
            if u.path == "/" and _lan_enabled():  # phone/PWA first visit: /?token=<session token> sets the cookie
                tok = (parse_qs(u.query).get("token") or [""])[0]
                if tok and secrets.compare_digest(tok, session_token()):
                    return self._send(302, b"", "text/plain; charset=utf-8",
                                      extra={**self._cookie(), "Location": "/"})
            return self._send(403, {"ok": False, "error": "local access only"})
        if u.path == "/":
            return self._send(200, _PAGE, "text/html; charset=utf-8", extra=self._cookie())
        if u.path == "/manifest.webmanifest":
            return self._send(200, _MANIFEST, "application/manifest+json; charset=utf-8")
        if u.path == "/sw.js":
            return self._send(200, _SW, "application/javascript; charset=utf-8",
                              extra={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})
        if u.path in ("/pwa-192.png", "/pwa-512.png", "/apple-touch-icon.png"):
            name = "pwa-512.png" if u.path == "/pwa-512.png" else "pwa-192.png"
            icon = Path(__file__).resolve().parent.parent / "assets" / name
            try:
                return self._send(200, icon.read_bytes(), "image/png")
            except OSError:
                return self._send(404, {"ok": False, "error": "icon not found"})
        if u.path == "/api/portal/qr.png":
            from . import remote as _remote, phone as _phone
            target = (parse_qs(u.query).get("target") or ["phone"])[0]
            if target == "phone":  # 0.34.4: LAN first (same Wi-Fi always works); verified public only as fallback
                data = ((_phone.url(with_token=True, lan=True) if _phone.running() else "")
                        or public_phone_url() or _lan_url())
            elif target in ("portal", "lan"):
                data = _lan_url()
            elif target == "phone_lan":
                data = _phone.url(with_token=True, lan=True) if _phone.running() else ""
            elif target in ("phone_public", "public"):
                data = public_phone_url()
            else:
                data = str(target)[:500]
            if not data:
                return self._send(404, {"ok": False, "error": "Phone companion/LAN URL is not available yet."})
            try:
                png = _remote.qr_png(data)
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)[:160]})
            return self._send(200, png, "image/png", extra={"Cache-Control": "no-store"})
        if u.path in ("/api/portal/phone-apk", "/deep-phone.apk"):
            from . import phone as _phone
            apk = _phone.apk_path()
            if apk is None:
                return self._send(404, {"ok": False, "error": "DeepPhone.apk abhi built nahi hai."})
            try:
                data = apk.read_bytes()
            except OSError as e:
                return self._send(500, {"ok": False, "error": str(e)[:140]})
            return self._send(200, data, "application/vnd.android.package-archive",
                              extra={"Content-Disposition": 'attachment; filename="DeepPhone.apk"',
                                     "Cache-Control": "no-store"})
        if u.path == "/favicon.ico":
            ico = Path(__file__).resolve().parent.parent / "assets" / "vani.ico"
            try:
                return self._send(200, ico.read_bytes(), "image/x-icon")
            except OSError:
                return self._send(204, b"", "image/x-icon")
        if u.path == "/api/dashboard":
            q = (parse_qs(u.query).get("q") or [""])[0][:120]
            return self._send(200, snapshot(q), extra=self._cookie())
        if u.path == "/api/portal":
            _STATE["last_client"] = time.time()
            try:
                days = int((parse_qs(u.query).get("days") or ["14"])[0])
            except ValueError:
                days = 14
            return self._send(200, portal_snapshot(days=days), extra=self._cookie())
        if u.path == "/api/portal/phone-screen.jpg":  # 0.34.0 live phone screen frame (memory only, portal auth)
            from . import phone as _phone
            jpg, meta = _phone.screen_frame()
            hdr = {"X-Deep-Phone-Screen": json.dumps(meta, separators=(",", ":"))}
            if not jpg:
                return self._send(204, b"", "image/jpeg", extra=hdr)
            return self._send(200, jpg, "image/jpeg", extra=hdr)
        if u.path == "/api/portal/evolve":  # 0.52.0 self-improving memory snapshot
            try:
                from . import evolve as _evolve
                return self._send(200, {"ok": True, **_evolve.snapshot()}, extra=self._cookie())
            except Exception as e:
                return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})
        if u.path == "/api/portal/briefing":
            try:
                from . import briefing
                return self._send(200, {"ok": True, "briefing": briefing.morning_briefing()}, extra=self._cookie())
            except Exception as e:
                return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})
        if u.path == "/api/portal/search":
            q = (parse_qs(u.query).get("q") or [""])[0][:180]
            try:
                from . import second_brain
                res = second_brain.search(q, limit=8) if q.strip() else []
            except Exception as e:
                return self._send(500, {"ok": False, "error": str(e)[:160]})
            return self._send(200, {"ok": True, "query": q, "results": res}, extra=self._cookie())
        if u.path == "/api/portal/doc":
            path = (parse_qs(u.query).get("path") or [""])[0][:1200]
            try:
                from . import second_brain
                return self._send(200, second_brain.doc_preview(path), extra=self._cookie())
            except ValueError as e:
                return self._send(404, {"ok": False, "error": str(e)[:200]})
            except Exception as e:
                return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:160]}"})
        if u.path == "/api/report":
            return self._send(200, {"ok": True, "report": session_report_md(save=True)}, extra=self._cookie())
        if u.path == "/api/health":
            return self._send(200, {"ok": True, "version": _version(), "portal": _STATE.get("version", "portal-v20")})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._same_origin():
            self._drain_body()  # avoid a TCP reset that can swallow the 403 response
            return self._send(403, {"ok": False, "error": "forbidden origin or non-local client"})
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" not in ctype:
            self._drain_body()
            return self._send(415, {"ok": False, "error": "Content-Type must be application/json"})
        u = urlsplit(self.path)
        try:
            return self._portal_post(u.path)
        except ValueError as e:
            return self._send(400, {"ok": False, "error": str(e)[:300]})
        except Exception as e:
            return self._send(500, {"ok": False, "error": f"{type(e).__name__}: {str(e)[:240]}"})


def start(host: str = "127.0.0.1", port: int | None = None) -> dict:
    with _STATE["lock"]:
        if _STATE["server"] is not None:
            return {"url": url(), "port": _STATE["port"]}
        if host == "127.0.0.1" and _lan_enabled():
            host = "0.0.0.0"  # opt-in phone/PWA access (token required for non-local requests)
        p = int(port if port is not None else PORT)
        srv = ThreadingHTTPServer((host, p), _Handler)
        srv.daemon_threads = True
        _STATE["server"], _STATE["port"] = srv, int(srv.server_address[1])
        threading.Thread(target=srv.serve_forever, daemon=True, name="deep-live").start()
        return {"url": url(), "port": _STATE["port"]}


def stop() -> None:
    with _STATE["lock"]:
        srv = _STATE["server"]
        _STATE["server"] = None
        _STATE["port"] = 0
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


def running() -> bool:
    return _STATE["server"] is not None


def url() -> str:
    host = _lan_ip() if _lan_enabled() and _STATE.get("port") else "127.0.0.1"
    return f"http://{host}:{_STATE['port']}/" if _STATE.get("port") else ""


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    if not features.on("live_dashboard"):
        return "Live Dashboard is off. Turn it on in Settings → Features."
    if action == "status":
        return (f"Live Dashboard & Agent Portal is at {url()} (auto-login on this PC; updates every 6 s)." if running()
                else "Live Dashboard server is not running in this process; restart Deep after enabling it.")
    if action == "report":
        text = session_report_md(save=True)
        return text[:1500] + ("\n…(truncated; saved report has everything)" if len(text) > 1500 else "")
    if action == "open":
        if not running():
            return "The live dashboard server is not running yet — restart Deep with Live Dashboard enabled."
        try:
            os.startfile(url())  # type: ignore[attr-defined]
        except Exception:
            pass
        return f"Opened the Live Dashboard & Agent Portal: {url()}"
    return "I don't know that dashboard command."
