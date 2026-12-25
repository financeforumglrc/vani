"""Phone app ("Deep Phone"): mobile companion served from this PC for your phone on the same Wi-Fi (0.22.3).

A small installable web app (PWA) + an optional native Android wrapper (``assets/DeepPhone.apk``) that gives
Deepanshu's phone a real app: pair once by scanning the dashboard QR / opening the pairing link (or pasting it in
the Android app), then send commands, approve/deny risky actions, pause/resume Deep, read the session report,
share text from any Android app into Deep and get notifications.

Networking: binds ``0.0.0.0`` by default so phones on the trusted home Wi-Fi can reach it over the LAN (token
required for every API; static app shell only is public). Set ``VANI_PHONE_HOST=127.0.0.1`` to restrict it to this
PC. Port default 47830 (``VANI_PHONE_PORT``). Pairing token: ``VANI_PHONE_TOKEN`` or
``%LOCALAPPDATA%\\Vani\\phone_token.txt``; the dashboard QR and ``?token=`` link carry it, the page stores it in
localStorage and strips it from the address bar. ``link_status()`` reports LAN binding / reachability for the
dashboard's connection check. ``assets/pwa-192.png`` and ``assets/pwa-512.png`` are served as real PNG app icons
and the manifest declares standalone display, an app shortcut and an Android share target.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import html as _html  # noqa: F401  (kept for callers that imported it from here)
import json
import os
import re
import secrets
import socket
import threading
import time
import uuid
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import features
from .vault import data_dir

PHONE_VERSION = "2.0"
DEFAULT_HOST = "0.0.0.0"
MAX_UPLOAD_BYTES = 8_000_000  # phone -> PC file upload limit (decoded)  # LAN by default so the QR/link actually opens on a phone; override with VANI_PHONE_HOST
ASSETS = Path(__file__).resolve().parent.parent / "assets"
TOKEN_FILE = data_dir() / "phone_token.txt"
FILES_DIR = Path(os.environ.get("USERPROFILE") or Path.home()) / "Downloads" / "DeepPhone"
NOTES: deque = deque(maxlen=25)
_STATE = {"server": None, "host": "", "port": 0, "token": "", "last_poll": 0.0, "state": None, "on_command": None,
          "pending": {}, "started": 0.0, "on_mirror": None}
_LOCK = threading.RLock()
# 0.46.0 security: per-IP failed-token lockout (5 min window, 8 failures) + revoked-device refusal
_AUTH_FAILS: dict[str, list[float]] = {}
AUTH_WINDOW_S = 300.0
AUTH_MAX_FAILS = 8


def auth_fail_count(ip: str, now: float | None = None) -> int:
    now = time.time() if now is None else float(now)
    with _LOCK:
        rows = [t for t in _AUTH_FAILS.get(str(ip), []) if now - float(t) < AUTH_WINDOW_S]
        _AUTH_FAILS[str(ip)] = rows
        return len(rows)


def auth_blocked(ip: str, now: float | None = None) -> bool:
    return auth_fail_count(ip, now) >= AUTH_MAX_FAILS


def record_auth_fail(ip: str, now: float | None = None) -> int:
    now = time.time() if now is None else float(now)
    with _LOCK:
        rows = [t for t in _AUTH_FAILS.get(str(ip), []) if now - float(t) < AUTH_WINDOW_S]
        rows.append(now)
        _AUTH_FAILS[str(ip)] = rows
        return len(rows)


def clear_auth_fails(ip: str | None = None) -> None:
    with _LOCK:
        if ip is None:
            _AUTH_FAILS.clear()
        else:
            _AUTH_FAILS.pop(str(ip), None)
_DIAG_CACHE: dict = {"at": 0.0, "data": None}
_AGENT_BRAIN: dict = {"fn": None}


def set_agent_brain(fn=None) -> None:
    """Optional custom Android-agent brain (tests / embedding): fn(body: dict) -> dict. None = built-in brain."""
    _AGENT_BRAIN["fn"] = fn


# ---------------- 0.34.0 Phone Live Watch: phone screen frames streamed to this PC (memory only) ----------------
_SCREEN = {"lock": threading.RLock(), "watch": False, "streaming": False, "frame": b"", "seq": 0, "frames": 0,
           "last_frame": 0.0, "last_poll": 0.0, "since": 0.0, "source": "", "device": "", "error": "",
           "open_seq": 0, "interval_ms": 1000, "width": 480, "quality": 50,
           "mirror": False, "mirror_since": 0.0}  # 0.39.0: live task mirror (phone-screen auto-stream during agent task)


def screen_watch_on(source: str = "pc") -> dict:
    """Ask the phone to start streaming its screen (voice command / dashboard). Frames arrive on /api/phone/screen."""
    now = time.time()
    with _SCREEN["lock"]:
        _SCREEN.update(watch=True, source=str(source or "pc")[:24], since=now, error="", streaming=False,
                       frame=b"", seq=0, frames=0, last_frame=0.0, mirror=False, mirror_since=0.0,
                       open_seq=int(_SCREEN.get("open_seq") or 0) + 1)
    return screen_watch_status()


def screen_watch_off(reason: str = "") -> dict:
    """Stop watching: the phone sees watch=false on its next poll / frame response and stops streaming."""
    with _SCREEN["lock"]:
        _SCREEN.update(watch=False, streaming=False, error=str(reason or "")[:160], frame=b"",
                       mirror=False, mirror_since=0.0)  # privacy: drop last frame
    return screen_watch_status()


def screen_watch_status() -> dict:
    now = time.time()
    with _SCREEN["lock"]:
        s = dict(_SCREEN)
    last = float(s.get("last_frame") or 0.0)
    lp = float(s.get("last_poll") or 0.0)
    age_ms = int((now - last) * 1000) if last else -1
    fresh = bool(s.get("frame")) and bool(last) and (now - last) < 5.0
    return {"watch": bool(s.get("watch")), "streaming": bool(s.get("streaming")), "fresh": fresh,
            "listening": bool(lp) and (now - lp) < 10.0, "frames": int(s.get("frames") or 0),
            "seq": int(s.get("seq") or 0), "age_ms": age_ms, "last_frame": round(last, 3),
            "last_poll": round(lp, 3), "since": round(float(s.get("since") or 0.0), 3),
            "source": str(s.get("source") or ""), "device": str(s.get("device") or ""),
            "error": str(s.get("error") or ""), "open_seq": int(s.get("open_seq") or 0),
            "interval_ms": int(s.get("interval_ms") or 1000), "width": int(s.get("width") or 480),
            "quality": int(s.get("quality") or 50), "has_frame": bool(s.get("frame")),
            "mirror": bool(s.get("mirror")), "mirror_since": round(float(s.get("mirror_since") or 0.0), 3)}


def screen_frame() -> tuple[bytes, dict]:
    with _SCREEN["lock"]:
        data = bytes(_SCREEN.get("frame") or b"")
    return data, screen_watch_status()


def _screen_reset() -> None:
    """Test helper: wipe watch state + last frame (in-memory only)."""
    with _SCREEN["lock"]:
        _SCREEN.update(watch=False, streaming=False, frame=b"", seq=0, frames=0, last_frame=0.0, last_poll=0.0,
                       since=0.0, source="", device="", error="", open_seq=0, mirror=False, mirror_since=0.0)




# ---------------- 0.34.3 app self-update: PC pushes a newer APK; the phone downloads & installs it itself ----------------
_UPDATE = {"push_until": 0.0, "last_version": "", "last_code": 0, "last_seen": 0.0, "last_device": ""}


def _apk_code(meta: dict | None = None) -> int:
    meta = meta if meta is not None else apk_meta()
    try:
        return int(meta.get("versionCode") or 0)
    except (TypeError, ValueError):
        return 0


def latest_apk_info() -> dict:
    """Safe metadata of the APK this PC serves at /app.apk (no secrets)."""
    meta = apk_meta()
    return {"version_name": str(meta.get("versionName") or ""), "version_code": _apk_code(meta),
            "sha256": str(meta.get("sha256") or ""), "size": int(meta.get("size") or 0), "url": "/app.apk"}


def update_status() -> dict:
    now = time.time()
    with _LOCK:
        u = dict(_UPDATE)
    meta = apk_meta()
    cur = _apk_code(meta)
    try:
        last_code = int(u.get("last_code") or 0)
    except (TypeError, ValueError):
        last_code = 0
    push_left = max(0.0, float(u.get("push_until") or 0.0) - now)
    seen = float(u.get("last_seen") or 0.0)
    return {"apk_version": str(meta.get("versionName") or ""), "apk_code": cur, "apk_size": int(meta.get("size") or 0),
            "apk_sha256": str(meta.get("sha256") or "")[:16],
            "push_active": push_left > 0, "push_left_s": round(push_left, 1),
            "phone_version": str(u.get("last_version") or ""), "phone_code": last_code,
            "phone_device": str(u.get("last_device") or ""),
            "phone_seen_age_s": round(now - seen, 1) if seen else None,
            "update_pending": bool(last_code and cur and cur > last_code)}


def push_update() -> dict:
    """Push the current APK: every paired phone that polls within 10 min gets update info → self-download + install."""
    with _LOCK:
        _UPDATE["push_until"] = time.time() + 600.0
    return update_status()


def update_payload_for(app_code: int, push_active: bool) -> dict | None:
    """Update block for the phone idle poll: newer APK than the phone's app_code (or active push for an older phone)."""
    info = latest_apk_info()
    cur = int(info.get("version_code") or 0)
    try:
        code = int(app_code or 0)
    except (TypeError, ValueError):
        code = 0
    if cur <= 0:
        return None
    if code and cur <= code:
        return None
    if not code and not push_active:
        return None  # old APKs don't send app_code; only an explicit push hints them (they ignore it safely)
    return {**info, "push": bool(push_active), "auto": True}


def _open_watch_viewer(st: dict | None = None) -> bool:
    """Show the live viewer: an already-open dashboard auto-switches to the Phone tab (open_seq); else open Chrome."""
    try:
        from . import live
        if not live.running():
            return False
        u = live.url()
        if not u:
            return False
        seq = int((st or {}).get("open_seq") or 0)
        recent = (time.time() - float((live._STATE or {}).get("last_client") or 0.0)) < 12.0
        if recent:
            return True  # open dashboard polls /api/portal and switches to the Phone tab via open_seq
        target = u + ("&" if "?" in u else "?") + "phonewatch=" + str(seq) + "#phone"
        os.startfile(target)  # type: ignore[attr-defined]
        return True
    except Exception:
        return False


# ---------------- approvals ----------------
class PendingApproval:
    def __init__(self, question: str):
        self.id = uuid.uuid4().hex[:10]
        self.question = question
        self.created = time.time()
        self.event = threading.Event()
        self.result: bool | None = None

    def wait(self, timeout: float) -> bool | None:
        self.event.wait(timeout=max(0.0, timeout))
        return self.result if self.event.is_set() else None


def begin_approval(question: str) -> PendingApproval | None:
    """Register a remote approval question when the phone server is live and a phone polled recently."""
    if not (features.on("phone_companion") and features.on("remote_approvals")):
        return None
    with _LOCK:
        if not _STATE.get("server") or not clients_recent():
            return None
        p = PendingApproval(question)
        _STATE["pending"][p.id] = p
        return p


def end_approval(p: PendingApproval | None) -> None:
    if p is None:
        return
    with _LOCK:
        _STATE["pending"].pop(p.id, None)


def pending_approvals() -> list[dict]:
    now = time.time()
    with _LOCK:
        for pid in [k for k, p in _STATE["pending"].items() if now - p.created > 180]:
            _STATE["pending"].pop(pid, None)
        return [{"id": p.id, "question": p.question, "age_s": round(now - p.created, 1)}
                for p in _STATE["pending"].values()]


def resolve_approval(pid: str, allow: bool) -> bool:
    with _LOCK:
        p = _STATE["pending"].pop(pid, None)
    if not p:
        return False
    p.result = bool(allow)
    p.event.set()
    return True


def clients_recent(seconds: float = 20.0) -> bool:
    return (time.time() - float(_STATE.get("last_poll") or 0.0)) <= seconds


# ---------------- token ----------------
def token(env=None) -> str:
    get = env if callable(env) else (env or os.environ).get
    t = (get("VANI_PHONE_TOKEN") or "").strip()
    if t:
        return t
    with _LOCK:
        if _STATE.get("token"):
            return _STATE["token"]
        try:
            t = TOKEN_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            t = ""
        if not t:
            t = secrets.token_urlsafe(18)
            try:
                TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
                TOKEN_FILE.write_text(t, encoding="utf-8")
            except OSError:
                pass
        _STATE["token"] = t
        return t


def rotate_token() -> str:
    """Replace the pairing token (old phone pairings stop working and must re-pair)."""
    if (os.environ.get("VANI_PHONE_TOKEN") or "").strip():
        raise ValueError("VANI_PHONE_TOKEN .env me fixed hai — use that, ya rotate karne ke liye usse hatao.")
    new = secrets.token_urlsafe(18)
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = TOKEN_FILE.with_suffix(".tmp")
    tmp.write_text(new, encoding="utf-8")
    tmp.replace(TOKEN_FILE)
    with _LOCK:
        _STATE["token"] = new
        _DIAG_CACHE.update(at=0.0, data=None)
    return new


# ---------------- LAN addresses / reachability ----------------
def _is_lan_ip(ip: str) -> bool:
    try:
        import ipaddress
        a = ipaddress.ip_address(str(ip or "").strip())
        return a.version == 4 and a.is_private and not a.is_loopback and not a.is_link_local
    except Exception:
        return False


def _route_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))  # UDP connect picks the outbound interface; no packet is sent
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        return ""


def lan_ips() -> list[str]:
    """Candidate LAN IPv4 addresses for this PC, best (Wi-Fi/Ethernet default route) first."""
    found: list[str] = []

    def add(ip):
        ip = str(ip or "").strip()
        if ip and ip not in found:
            found.append(ip)

    route = _route_ip()
    if _is_lan_ip(route):
        add(route)
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if _is_lan_ip(ip):
                add(ip)
    except Exception:
        pass
    if not found:
        try:
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
                if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                    add(ip)
        except Exception:
            pass
    if not found:
        found = ["127.0.0.1"]

    def score(ip: str) -> int:
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("10."):
            return 1
        if ip.startswith("172."):
            try:
                return 2 if 16 <= int(ip.split(".")[1]) <= 31 else 4
            except Exception:
                return 4
        return 3

    return sorted(found, key=lambda x: (0 if x == route and _is_lan_ip(route) else 1, score(x), x))


def _lan_ip() -> str:
    try:
        return lan_ips()[0]
    except Exception:
        return "127.0.0.1"


def url(with_token: bool = False, lan: bool = False) -> str:
    host = _STATE.get("host") or "127.0.0.1"
    port = _STATE.get("port") or 0
    if not port:
        return ""
    shown = _lan_ip() if (lan or host in ("0.0.0.0", "::", "")) else host
    base = f"http://{shown}:{port}/"
    return base + (f"?token={token()}" if with_token else "")


def _probe(ip: str, port: int, timeout: float = 0.6) -> bool:
    """Loopback-to-LAN-IP HTTP check that the phone server is actually reachable on its LAN address."""
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://{ip}:{port}/api/ping", timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
            return bool(isinstance(data, dict) and data.get("ok"))
    except Exception:
        return False


def apk_path() -> Path | None:
    """Built Android wrapper APK (assets/DeepPhone.apk, or dist/DeepPhone.apk during development)."""
    for p in (ASSETS / "DeepPhone.apk", Path(__file__).resolve().parent.parent / "dist" / "DeepPhone.apk"):
        try:
            if p.is_file() and p.stat().st_size > 1000:
                return p
        except OSError:
            pass
    return None


def apk_meta() -> dict:
    """Version metadata for the bundled Android APK (assets/DeepPhone.json written by android/build_apk.py)."""
    meta = {"versionName": "", "versionCode": "", "sha256": "", "size": 0}
    try:
        d = json.loads((ASSETS / "DeepPhone.json").read_text(encoding="utf-8"))
        if isinstance(d, dict):
            for k in ("versionName", "versionCode", "sha256", "size"):
                if d.get(k) not in (None, ""):
                    meta[k] = d[k]
    except Exception:
        pass
    a = apk_path()
    if a is not None and not meta.get("size"):
        try:
            meta["size"] = a.stat().st_size
        except OSError:
            pass
    return meta


# ---------------- 0.35.0 phone voice: Deep's natural Gemini voice for the Android agent (cached) ----------------
_TTS_CACHE: dict = {}
_TTS_LOCK = threading.Lock()
_TTS_MODEL = {"model": "", "at": 0.0, "key": ""}


def _tts_model(cfg) -> str:
    """The Gemini TTS model Deep uses on the PC (or the newest one this key can use when set to auto)."""
    model = str(getattr(cfg, "gemini_tts_model", "") or "").strip()
    if model and model.lower() != "auto":
        return model
    key = str(getattr(cfg, "gemini_key", "") or "")
    now = time.time()
    with _TTS_LOCK:
        if _TTS_MODEL["model"] and _TTS_MODEL["key"] == key[-6:] and now - float(_TTS_MODEL["at"]) < 1800:
            return _TTS_MODEL["model"]
    try:
        from .gemini import list_models, pick_latest
        model = pick_latest(list_models(key), "tts") or "gemini-3.8-flash-tts"
    except Exception:
        model = "gemini-3.8-flash-tts"
    with _TTS_LOCK:
        _TTS_MODEL.update(model=model, at=now, key=key[-6:])
    return model


def _wav_bytes(pcm, rate: int = 24000) -> bytes:
    import io
    import wave
    raw = pcm.tobytes() if hasattr(pcm, "tobytes") else bytes(pcm or b"")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(rate))
        w.writeframes(raw[: len(raw) // 2 * 2])
    return buf.getvalue()


def tts_wav(text: str) -> bytes:
    """Natural Deep voice for the phone (same Gemini voice/style as the PC). Cached in memory; raises on failure."""
    from . import config, gemini, voice as _voice
    clean = _voice.speech_text(str(text or ""))[:600].strip()
    if not clean:
        raise ValueError("text khali hai")
    cfg = config.load_config()
    if not str(getattr(cfg, "gemini_key", "") or "").strip():
        raise RuntimeError("GEMINI_API_KEY set nahi hai — phone voice ke liye PC .env me Gemini key daalo")
    model = _tts_model(cfg)
    voice_name = str(getattr(cfg, "gemini_voice", "") or "Kore")
    style = str(getattr(cfg, "voice_style", "") or "")
    cache_key = (model, voice_name, style, clean)
    with _TTS_LOCK:
        hit = _TTS_CACHE.get(cache_key)
    if hit is not None:
        return hit
    pcm = gemini.GeminiVoice(str(cfg.gemini_key), model, voice_name, style).synth(clean)
    wav = _wav_bytes(pcm, gemini.TTS_RATE)
    with _TTS_LOCK:
        if len(_TTS_CACHE) >= 24:
            for old in list(_TTS_CACHE)[:6]:
                _TTS_CACHE.pop(old, None)
        _TTS_CACHE[cache_key] = wav
    return wav


def _safe_filename(name: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/")).strip().strip(".")
    base = re.sub(r"[^A-Za-z0-9._ ()\-\u0900-\u097F]+", "_", base)
    base = re.sub(r"\.{2,}", ".", base).strip(" .")
    return base[:120]


def _files_dir() -> Path:
    d = Path(FILES_DIR)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _files_list() -> list[dict]:
    out: list[dict] = []
    try:
        d = _files_dir()
    except OSError:
        return out
    try:
        for f in sorted(d.iterdir(), key=lambda x: -x.stat().st_mtime if x.is_file() else 0):
            if f.is_file() and not f.name.startswith("."):
                st = f.stat()
                out.append({"name": f.name, "size": int(st.st_size), "mtime": round(st.st_mtime, 1)})
            if len(out) >= 200:
                break
    except OSError:
        pass
    return out


def _files_save(name: str, data: bytes) -> dict:
    safe = _safe_filename(name) or "file.bin"
    d = _files_dir()
    target = d / safe
    if target.exists():
        stem, suffix = Path(safe).stem, Path(safe).suffix
        for i in range(1, 50):
            cand = d / f"{stem}-{i}{suffix}"
            if not cand.exists():
                target = cand
                break
    tmp = target.with_name(target.name + ".part")
    tmp.write_bytes(data)
    tmp.replace(target)
    return {"name": target.name, "size": len(data), "mtime": round(target.stat().st_mtime, 1)}


def read_file(name: str) -> tuple[bytes, str] | None:
    """Return (bytes, safe_name) for a file inside FILES_DIR, or None (path traversal rejected)."""
    raw = str(name or "").strip()
    if not raw or os.path.basename(raw.replace("\\", "/")) != raw or raw in (".", ".."):
        return None
    safe = _safe_filename(raw)
    if not safe:
        return None
    try:
        d = _files_dir().resolve()
        target = (d / raw).resolve()
        if d not in target.parents or not target.is_file():
            return None
        return target.read_bytes(), target.name
    except OSError:
        return None


def delete_file(name: str) -> bool:
    raw = str(name or "").strip()
    if not raw or os.path.basename(raw.replace("\\", "/")) != raw or raw in (".", ".."):
        return False
    try:
        d = _files_dir().resolve()
        target = (d / raw).resolve()
        if d not in target.parents or not target.is_file():
            return False
        target.unlink()
        return True
    except OSError:
        return False


def link_status(env=None, refresh: bool = False, probe: bool = True) -> dict:
    """Pairing / network diagnostics for the dashboard (cached 5 s; never includes the token)."""
    now = time.time()
    with _LOCK:
        cached = _DIAG_CACHE.get("data")
        if not refresh and cached is not None and now - float(_DIAG_CACHE.get("at") or 0.0) < 5.0 and probe:
            return dict(cached)
        host = _STATE.get("host") or ""
        port = int(_STATE.get("port") or 0)
        running_now = _STATE.get("server") is not None and port > 0
        lan_bound = running_now and host in ("0.0.0.0", "::", "")
    ips = lan_ips()
    ip = ips[0] if ips else "127.0.0.1"
    checked = bool(probe and running_now and lan_bound)
    reachable = _probe(ip, port) if checked else False
    apk = apk_path()
    if not running_now:
        hint = ("Phone app server band hai — Settings → Features → Phone Companion on karo aur Deep restart karo.")
    elif not lan_bound:
        hint = ("Server sirf is PC par bind hai (VANI_PHONE_HOST) — phone nahi khul payega. "
                "VANI_PHONE_HOST hatao (default 0.0.0.0) ya 0.0.0.0 set karo, phir Deep restart karo.")
    elif reachable:
        hint = f"LAN par reachable hai ({ip}:{port}) — same Wi-Fi phone se QR/link khulega."
    else:
        hint = (f"Server {host}:{port} par bind hai par LAN probe fail hua — Windows Firewall me python.exe / "
                f"port {port} allow karo aur Wi-Fi AP/client isolation off rakho.")
    data = {"running": running_now, "host": host, "port": port, "lan_bound": bool(lan_bound),
            "local_only": bool(running_now and not lan_bound), "lan_ip": ip, "lan_ips": ips,
            "lan_url": f"http://{ip}:{port}/" if running_now else "", "reachable": bool(reachable),
            "checked": checked, "apk_available": apk is not None,
            "apk_url": "/api/portal/phone-apk" if apk else "", "hint": hint, "phone_version": PHONE_VERSION,
            "since": round(float(_STATE.get("started") or 0.0), 1)}
    if probe:  # fast non-probing calls (startup log) must not poison the dashboard's probe cache
        with _LOCK:
            _DIAG_CACHE.update(at=now, data=data)
    return dict(data)


# ---------------- notifications ----------------
def notify(title: str, text: str, env=None, kind: str = "", files: list | None = None) -> None:
    """Record a notification for the phone page and push to Telegram if configured.

    kind="files" + files=[names] lets the native Android app auto-save/auto-open newly delivered files (0.44.0).
    """
    get = env if callable(env) else (env or os.environ).get
    if not features.on("push_notifications", env=get):
        return
    try:  # 0.18.0 auto modes: Do-Not-Disturb during study/meeting/focus
        from . import modes as _modes
        if _modes.dnd_active():
            return
    except Exception:
        pass
    entry = {"ts": time.time(), "title": (title or "Deep")[:60], "text": (text or "")[:400]}
    if kind:
        entry["kind"] = str(kind)[:24]
    if files:
        entry["files"] = [os.path.basename(str(x))[:160] for x in list(files)[:10] if str(x).strip()]
    with _LOCK:
        NOTES.append(entry)
    tg_token, chat = (get("VANI_TELEGRAM_TOKEN") or "").strip(), (get("VANI_TELEGRAM_CHAT") or "").strip()
    if tg_token and chat:
        def send():
            try:
                import requests
                requests.post(f"https://api.telegram.org/bot{tg_token}/sendMessage",
                              json={"chat_id": chat, "text": f"{(title or 'Deep')}: {(text or '')[:350]}"},
                              timeout=6)
            except Exception as e:
                print(f"[phone] telegram failed: {type(e).__name__}: {str(e)[:80]}")
        threading.Thread(target=send, daemon=True, name="deep-telegram").start()
    try:  # 0.18.0: WhatsApp notifications when VANI_WHATSAPP_TOKEN / _PHONE_ID / _TO are configured
        from . import remote as _remote
        if _remote.remote_status(get).get("whatsapp", {}).get("configured"):
            threading.Thread(target=_remote.whatsapp_send,
                             args=(f"{(title or 'Deep')}: {(text or '')[:350]}",), daemon=True, name="deep-whatsapp").start()
    except Exception:
        pass


def recent_notes(limit: int = 10) -> list[dict]:
    with _LOCK:
        return list(NOTES)[-limit:]


# ---------------- HTTP server ----------------
def _default_state() -> dict:
    return {"app": "Deep", "time": time.time(), "tasks": [], "coding": None, "paused": False}


_PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0b1220"><meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="Deep"><meta name="description" content="Deepanshu's personal AI agent on your phone — control your laptop from anywhere: screen, voice commands, files, approvals.">
<title>Deep Phone</title><link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" type="image/png" href="/pwa-192.png"><link rel="apple-touch-icon" href="/apple-touch-icon.png">
<style>
:root{color-scheme:dark;--bg:#070c17;--card:#101a2e;--card2:#0c1424;--line:#22314e;--txt:#e8edf7;--mut:#8fa0bb;--acc:#6366f1;--acc2:#22d3ee;--ok:#10b981;--warn:#f59e0b;--bad:#ef4444}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0}
body{font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:
 radial-gradient(900px 420px at 110% -10%,rgba(99,102,241,.28),transparent 60%),
 radial-gradient(700px 360px at -10% 110%,rgba(34,211,238,.14),transparent 60%),var(--bg);
 color:var(--txt);min-height:100vh;padding-bottom:calc(84px + env(safe-area-inset-bottom))}
a{color:#a5b4fc}
.topbar{position:sticky;top:0;z-index:20;padding:12px 14px;padding-top:calc(12px + env(safe-area-inset-top));background:rgba(9,15,28,.82);backdrop-filter:blur(14px);-webkit-backdrop-filter:blur(14px);border-bottom:1px solid rgba(99,102,241,.18);display:flex;justify-content:space-between;align-items:center;gap:10px}
.brand{display:flex;align-items:center;gap:10px;min-width:0}
.brand img{width:40px;height:40px;border-radius:12px;box-shadow:0 6px 18px rgba(99,102,241,.35),0 0 0 1px rgba(255,255,255,.08)}
h1{font-size:19px;margin:0;line-height:1.1;letter-spacing:-.01em;font-weight:800}
.sub{font-size:11px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.hstatus{display:flex;align-items:center;gap:6px;font-size:12px;color:#c7d2e5;background:rgba(16,26,46,.9);border:1px solid var(--line);padding:6px 10px;border-radius:999px;white-space:nowrap}
.dot{width:8px;height:8px;border-radius:50%;background:#64748b;display:inline-block}
.dot.on{background:var(--ok);box-shadow:0 0 10px var(--ok)}.dot.paused{background:var(--warn);box-shadow:0 0 10px var(--warn)}.dot.off{background:#64748b}
.wrap{padding:12px;max-width:760px;margin:0 auto}
.card{background:linear-gradient(180deg,rgba(19,30,52,.94),rgba(13,21,37,.94));border:1px solid var(--line);border-radius:18px;padding:14px;margin-bottom:12px;box-shadow:0 10px 30px rgba(0,0,0,.25)}
h2{font-size:11.5px;text-transform:uppercase;letter-spacing:.1em;color:#9fb0cc;margin:0 0 10px;font-weight:700;display:flex;align-items:center;gap:6px}
.muted{color:var(--mut);font-size:13px}.small{font-size:12px}.tiny{font-size:11px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
input,select,textarea{flex:1;min-width:0;padding:12px 12px;border-radius:13px;border:1px solid #2b3b5a;background:#0a1222;color:var(--txt);font-size:16px;outline:none;font-family:inherit}
input:focus,select:focus{border-color:var(--acc);box-shadow:0 0 0 3px rgba(99,102,241,.25)}
select{flex:0 1 auto;font-size:14px;padding:10px 8px}
button,.btn{flex:0 0 auto;padding:11px 14px;border-radius:13px;border:0;font-weight:700;font-size:14px;background:linear-gradient(135deg,#6366f1,#4f46e5);color:#fff;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;gap:6px;cursor:pointer;font-family:inherit;transition:transform .06s ease,filter .15s ease}
button:active,.btn:active{transform:scale(.97)}button:disabled{opacity:.5}
button.gray,.btn.gray{background:#22314d;color:#e8edf7}button.good,.btn.good{background:linear-gradient(135deg,#059669,#047857)}button.bad,.btn.bad{background:linear-gradient(135deg,#dc2626,#b91c1c)}
button.small,.btn.small{padding:8px 11px;font-size:12.5px;border-radius:11px}
.chips{margin-top:9px}.chip{flex:0 0 auto;padding:7px 11px;border-radius:999px;background:rgba(99,102,241,.14);color:#c7d2fe;font-size:12.5px;font-weight:600;border:1px solid rgba(99,102,241,.3)}
.msg{margin-top:8px;font-size:13px;min-height:18px}.msg.ok{color:#6ee7b7}.msg.err{color:#fca5a5}.msg.muted{color:var(--mut)}
.task{border-top:1px solid #1c2a44;padding:8px 0;font-size:14px}.task:first-child{border-top:0}.pill{font-size:11px;padding:2px 8px;border-radius:999px;background:#22314d;color:#cbd5e1;margin-left:6px;font-weight:600}
.notice{border-left:3px solid var(--acc);padding:9px 10px;margin:6px 0;background:#0a1222;border-radius:11px;font-size:13px}
.note{border-left:3px solid var(--ok);padding:9px 10px;margin:6px 0;background:#0a1222;border-radius:11px;font-size:13px}
pre{white-space:pre-wrap;word-break:break-word;font:12.5px/1.45 ui-monospace,Consolas,monospace;background:#0a1222;border:1px solid var(--line);border-radius:11px;padding:10px;margin:0;max-height:300px;overflow:auto}
.bar{padding:10px 12px;border-radius:14px;margin-bottom:12px;font-size:13px;display:flex;gap:8px;align-items:center;flex-wrap:wrap;justify-content:space-between;border:1px solid}
.bar.info{background:rgba(30,58,138,.35);border-color:rgba(59,130,246,.45)}
.bar.warn{background:rgba(120,53,15,.4);border-color:rgba(245,158,11,.45);color:#fde3b8}
.bar button,.bar .btn{padding:8px 11px;font-size:13px}
.bar .actions{display:flex;gap:8px;flex-wrap:wrap}
.panel{display:none}.panel.active{display:block;animation:fade .16s ease}
@keyframes fade{from{opacity:.3;transform:translateY(4px)}to{opacity:1;transform:none}}
.nav{position:fixed;left:0;right:0;bottom:0;z-index:30;display:flex;justify-content:space-around;gap:4px;padding:8px 8px calc(8px + env(safe-area-inset-bottom));background:rgba(8,13,25,.92);backdrop-filter:blur(16px);-webkit-backdrop-filter:blur(16px);border-top:1px solid rgba(99,102,241,.22)}
.navbtn{flex:1;max-width:130px;display:flex;flex-direction:column;align-items:center;gap:2px;background:transparent;border:0;border-radius:14px;padding:6px 4px;color:var(--mut);font-size:11px;font-weight:700;letter-spacing:.02em}
.navbtn .ic{font-size:18px;line-height:1.1}.navbtn.on{color:#fff;background:rgba(99,102,241,.2)}
.screenbox{margin-top:10px;background:#000;border:1px solid #26364f;border-radius:14px;overflow:hidden;position:relative;min-height:120px}
#remoteScreen{display:block;width:100%;height:auto;min-height:120px;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-user-drag:none;background:#0a1222;cursor:crosshair}
.screenhint{position:absolute;left:8px;top:8px;background:rgba(6,10,20,.72);border:1px solid rgba(255,255,255,.08);color:#cfd8ea;font-size:11px;padding:4px 8px;border-radius:999px;pointer-events:none}
.rrow{margin-top:8px}.rbtn{flex:0 0 auto;padding:8px 11px;border-radius:11px;font-size:12.5px;background:#22314d;color:#e8edf7;font-weight:700;border:0}
.rbtn.red{background:#7f1d1d}.rbtn.green{background:#047857}.rbtn.warn{background:#92400e}
.ripple{position:absolute;width:34px;height:34px;margin:-17px 0 0 -17px;border-radius:50%;border:2px solid rgba(129,140,248,.9);background:rgba(99,102,241,.25);pointer-events:none;animation:rp .45s ease-out forwards}
@keyframes rp{from{opacity:.9;transform:scale(.3)}to{opacity:0;transform:scale(1.6)}}
.frow{display:flex;gap:8px;align-items:center;justify-content:space-between;padding:9px 0;border-top:1px solid #1c2a44;flex-wrap:wrap}
.frow:first-child{border-top:0}.fmeta{min-width:0;flex:1}.fmeta b{word-break:break-all}
.filepick{position:relative;overflow:hidden;display:inline-flex}.filepick input{position:absolute;inset:0;opacity:0;cursor:pointer;font-size:200px}
.kv{display:grid;grid-template-columns:max-content 1fr;gap:5px 12px;font-size:13px}.kv b{color:#a5b4fc;font-weight:600}
.upd{margin-top:10px;padding:10px 12px;border-radius:13px;background:rgba(4,120,87,.25);border:1px solid rgba(16,185,129,.45);display:flex;gap:10px;align-items:center;justify-content:space-between;flex-wrap:wrap;font-size:13px}
.upd.new{background:rgba(99,102,241,.18);border-color:rgba(99,102,241,.55)}
code{background:#0a1222;border:1px solid var(--line);border-radius:7px;padding:1px 6px;font-size:12px;word-break:break-all}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}@media(max-width:420px){.grid2{grid-template-columns:1fr}}
.center{text-align:center}.badge{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:2px 8px;border-radius:999px;background:rgba(16,185,129,.15);color:#6ee7b7;border:1px solid rgba(16,185,129,.3)}
body.fs-mode{overflow:hidden!important;padding:0!important;background:#000!important;height:100vh;height:100dvh}
body.fs-mode .topbar,body.fs-mode .nav,body.fs-mode #installBar,body.fs-mode #offlineBar,body.fs-mode #pairSec{display:none!important}
body.fs-mode .wrap{padding:0!important;max-width:none!important}
body.fs-mode #appMain > .panel:not(#pane-screen){display:none!important}
body.fs-mode #pane-screen{display:block!important}
body.fs-mode #remoteSec{position:fixed!important;inset:0!important;z-index:9999!important;margin:0!important;border:0!important;border-radius:0!important;padding:0!important;background:#000!important;display:flex!important;flex-direction:column;width:100vw!important;height:100vh;height:100dvh}
body.fs-mode #remoteSec > h2,body.fs-mode #remoteSec > .row,body.fs-mode #remoteSec > .muted{display:none!important}
body.fs-mode #remoteBox{display:flex!important;flex-direction:column;width:100%;height:100%;position:relative}
body.fs-mode #remoteBox > .row,body.fs-mode #remoteBox > #remoteMsg,body.fs-mode #remoteBox > #remoteInfo{display:none!important}
body.fs-mode .screenbox{position:absolute!important;inset:0!important;margin:0!important;border:0!important;border-radius:0!important;width:100vw;height:100vh;height:100dvh;display:flex;align-items:center;justify-content:center;background:#000}
body.fs-mode #remoteScreen{width:auto!important;height:auto!important;max-width:100vw!important;max-height:100vh;max-height:100dvh!important;min-height:0!important;object-fit:contain;background:#000}
body.fs-mode .screenhint{display:none!important}
#fsBar{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(10px + env(safe-area-inset-bottom));z-index:10001;max-width:96vw;display:flex;gap:6px;align-items:center;overflow-x:auto;padding:6px 8px;border-radius:999px;background:rgba(6,10,20,.78);border:1px solid rgba(255,255,255,.16);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);box-shadow:0 8px 28px rgba(0,0,0,.45)}
#fsBar .rbtn{padding:7px 10px;font-size:12px;white-space:nowrap;flex:0 0 auto}
#fsBar #fsExit{background:linear-gradient(135deg,#6366f1,#4f46e5)}
#fsKbBar{position:fixed;left:50%;transform:translateX(-50%);bottom:calc(62px + env(safe-area-inset-bottom));z-index:10002;width:min(94vw,640px);display:flex;gap:6px;align-items:center;padding:8px;border-radius:16px;background:rgba(8,13,25,.94);border:1px solid rgba(99,102,241,.4);box-shadow:0 10px 30px rgba(0,0,0,.5)}
#fsKbBar input{flex:1;min-width:0;padding:10px;font-size:15px}
#fsKbBar button{flex:0 0 auto;padding:9px 10px;font-size:12.5px;border-radius:10px}
#fsRotateHint{display:none;position:fixed;top:calc(10px + env(safe-area-inset-top));left:50%;transform:translateX(-50%);z-index:10001;background:rgba(6,10,20,.72);border:1px solid rgba(255,255,255,.14);color:#cbd5e1;font-size:11.5px;padding:5px 10px;border-radius:999px;pointer-events:none;white-space:nowrap}
@media (orientation:portrait){body.fs-mode #fsRotateHint{display:block}}
#agentLog{max-height:220px}
.agstep{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-top:4px}
.goalchip{flex:0 0 auto;padding:7px 11px;border-radius:999px;background:rgba(34,211,238,.12);color:#a5f3fc;font-size:12.5px;font-weight:600;border:1px solid rgba(34,211,238,.34);cursor:pointer;font-family:inherit}.goalchip:active{transform:scale(.97)}
.hrow{display:flex;gap:8px;align-items:center;margin-top:6px;padding:6px 0;border-top:1px solid #1c2a44;font-size:13px}.hrow:first-child{border-top:0}
</style></head><body>
<header class="topbar"><div class="brand"><img src="/pwa-192.png" alt="Deep"><div><h1>Deep</h1><div class="sub">Phone control · Deepanshu's AI agent</div></div></div><div class="hstatus"><span id="dot" class="dot off"></span><span id="status">connecting…</span></div></header>
<div class="wrap">
 <div id="installBar" class="bar info" style="display:none"><span id="installText"></span><span class="actions"><button id="installBtn" class="good" style="display:none">Install app</button><a id="apkBtn" class="btn gray" href="/app.apk" download style="display:none">Download Android APK</a></span></div>
 <div id="offlineBar" class="bar warn" style="display:none">Deep PC se connection nahi mil raha — same Wi-Fi ya remote HTTPS check karo. Auto-retry chal raha hai…</div>
 <section id="pairSec" class="card" style="display:none">
  <h2>Pair with Deep</h2>
  <p class="muted" style="margin-top:0">PC par Deep dashboard → <b>Phone &amp; sync</b> → QR scan karo, ya <b>Copy pairing link</b> karke yahan paste karo. Pairing link me token hota hai — page use save karke address bar se hata deta hai.</p>
  <div class="row"><input id="pairInput" placeholder="http://192.168.x.x:47830/?token=...  (ya sirf token)" autocomplete="off" autocapitalize="off" spellcheck="false"><button id="pairBtn" class="good">Pair</button></div>
  <div id="pairMsg" class="msg"></div>
 </section>
 <div id="appMain" style="display:none">
  <div class="panel active" id="pane-control" data-pane="control">
   <section class="card"><h2>Command</h2>
    <div class="row"><input id="cmd" placeholder="e.g. open YouTube, morning briefing…" autocomplete="off"><button id="send" style="flex:0 0 66px">Send</button><button id="voiceBtn" class="good" style="display:none;flex:0 0 92px;background:linear-gradient(135deg,#059669,#047857)" title="Bol kar command do">&#127908; Bol</button></div>
    <div class="row chips"><button class="chip" data-cmd="morning briefing">Morning briefing</button><button class="chip" data-cmd="my screen time">Screen time</button><button class="chip" data-cmd="what time is it">Time</button><button class="chip" data-cmd="show my missions">Missions</button></div>
    <div id="cmdmsg" class="msg muted"></div>
    <div class="muted tiny">Bol kar command: HTTPS remote link (Chrome) ya Android app me &#127908; Bol; ya keyboard ke mic se bol kar type karo.</div>
   </section>
   <section id="approvals" class="card" style="display:none"><h2>Waiting for your approval</h2><div id="apx"></div></section>
   <section class="card"><h2>Live</h2><div id="live" class="muted">—</div></section>
   <section class="card"><h2>Tasks</h2><div id="tasks" class="muted">No active tasks.</div></section>
  </div>
  <div class="panel" id="pane-screen" data-pane="screen">
   <section class="card" id="remoteSec" style="display:none"><h2>Remote desktop — laptop screen</h2>
    <div class="row"><button id="screenToggle" class="good" style="background:linear-gradient(135deg,#059669,#047857)">Screen dekho</button><button id="fsBtn" class="rbtn green" style="display:none">Full screen</button><span class="muted small" id="remoteState">—</span></div>
    <div class="row" style="margin-top:8px"><select id="remoteQuality" title="Quality / speed"><option value="fast">Fast (data saver)</option><option value="balanced" selected>Balanced</option><option value="sharp">Sharp</option></select><select id="remoteMode" title="Touch mode"><option value="direct">Direct touch</option><option value="trackpad">Trackpad (precision)</option></select></div>
    <div id="remoteBox" style="display:none">
     <div class="screenbox"><img id="remoteScreen" alt="Laptop screen"><div class="screenhint">Laptop screen</div></div>
     <div class="row rrow"><button class="rbtn" id="rRight">Right click</button><button class="rbtn" id="rScrollUp">Scroll &#8593;</button><button class="rbtn" id="rScrollDown">Scroll &#8595;</button><button class="rbtn warn" id="rLock">Lock PC</button></div>
     <div class="row rrow"><button class="rbtn" id="rEnter">Enter</button><button class="rbtn" id="rBack">Backspace</button><button class="rbtn" id="rTab">Tab</button><button class="rbtn" id="rEsc">Esc</button><button class="rbtn" id="rAltTab">Alt+Tab</button><button class="rbtn" id="rWin">Win</button></div>
     <div class="row rrow"><button class="rbtn" id="rCtrlC">Ctrl+C</button><button class="rbtn" id="rCtrlV">Ctrl+V</button><button class="rbtn" id="rCtrlA">Ctrl+A</button><button class="rbtn" id="rCtrlZ">Ctrl+Z</button><button class="rbtn" id="rCtrlS">Ctrl+S</button></div>
     <div class="row rrow"><input id="remoteText" placeholder="Laptop par type karo…" autocomplete="off"><button id="remoteType" class="gray">Type</button><button id="remoteTypeEnter" class="gray">Type + Enter</button></div>
     <div class="row rrow"><button class="rbtn" id="clipGet">Laptop clipboard lao</button><button class="rbtn" id="clipSend">Ye text laptop clipboard me bhejo</button></div>
     <div id="remoteMsg" class="msg muted small"></div>
     <div class="muted small" id="remoteInfo" style="margin-top:6px"></div>
     <div id="fsBar" style="display:none">
      <button class="rbtn" id="fsExit" title="Exit full screen">Exit</button>
      <button class="rbtn" id="fsKb">Keyboard</button>
      <button class="rbtn" id="fsRight">Right</button>
      <button class="rbtn" id="fsUp">&#9650;</button>
      <button class="rbtn" id="fsDown">&#9660;</button>
      <button class="rbtn" id="fsEnter">Enter</button>
      <button class="rbtn" id="fsBack">&#9003;</button>
      <button class="rbtn" id="fsMode">Trackpad</button>
      <button class="rbtn" id="fsQuality">Balanced</button>
     </div>
     <div id="fsKbBar" style="display:none"><input id="fsKbInput" placeholder="Laptop par type karo…" autocomplete="off"><button id="fsKbSend" class="gray">Send</button><button id="fsKbSendEnter" class="gray">Send+&#9166;</button><button id="fsKbHide" class="gray">&#10005;</button></div>
     <div id="fsRotateHint">Behtar view ke liye phone landscape me ghumao</div>
    </div>
    <div class="muted small" id="remoteOff" style="margin-top:6px;display:none">Remote desktop PC par off hai — Settings → Features → Remote desktop on karo.</div>
   </section>
  </div>
  <div class="panel" id="pane-files" data-pane="files">
   <section class="card"><h2>File transfer — phone ⇄ laptop</h2>
    <div class="muted small" style="margin-bottom:8px">Phone se file laptop ke <code>Downloads\DeepPhone</code> folder me jayegi; laptop ki files yahan se phone par download karo — <b>APK 0.38.0+</b> me nayi files phone ke <code>Download/DeepPhone</code> folder me <b>auto-save</b> hoti hain, nayi copy ka naam <code>(1)</code> bina badle same rehta hai, newest file <b>auto-open</b>, background sync (JobScheduler + notification actions) ya optional <b>24×7 Sync</b> (foreground service), aur <b>Preview</b> (PDF/Word/Excel/text) + <b>Share</b> built-in. Max 8 MB per upload.</div>
    <div id="phoneSaveBox" style="display:none;margin-bottom:8px;padding:8px 10px;border:1px solid #26344f;border-radius:10px;background:#0f1a2e">
     <div class="small"><b>&#128229; Phone auto-save:</b> <span id="pfSavePill" class="pill">ON</span> · <b>Auto-open newest:</b> <span id="pfOpenPill" class="pill">ON</span></div>
     <div class="muted tiny" id="pfWhere" style="margin-top:3px"></div>
     <div class="row" style="margin-top:6px;gap:6px;flex-wrap:wrap"><button id="pfSyncNow" class="good small">Sync now</button><button id="pfToggleSave" class="gray small">Auto-save: ON</button><button id="pfToggleOpen" class="gray small">Auto-open: ON</button><button id="pfFgBtn" class="gray small">24×7 Sync: OFF</button><button id="pfNotifBtn" class="gray small" style="display:none">Allow notifications</button></div>
     <div id="pfStatus" class="muted tiny" style="margin-top:4px"></div>
     <div id="pfDiag" class="muted tiny" style="margin-top:3px"></div>
     <div class="muted tiny" style="margin-top:3px">24×7 Sync ON = battery thodi zyada lagegi (persistent notification). OFF = battery-friendly JobScheduler (15 min) + app kholne par turant sync.</div>
    </div>
    <div class="row"><label class="btn gray filepick">Choose file<input id="fileInput" type="file"></label><button id="fileUpload" class="good" style="background:linear-gradient(135deg,#059669,#047857)">Laptop par bhejo</button><button id="fileRefresh" class="gray">Refresh</button></div>
    <div id="fileMsg" class="msg muted"></div>
    <div id="fileList" class="muted small" style="margin-top:8px">Files load ho rahi hain…</div>
    <div class="muted tiny" style="margin-top:8px">Folder: <code id="fileFolder">Downloads\DeepPhone</code></div>
   </section>
  </div>
  <div class="panel" id="pane-agent" data-pane="agent">
   <section class="card"><h2>&#10024; Phone agent (Android)</h2>
    <div class="muted small">Deep ab aapke phone ko chalata hai — Accessibility ON karke bubble se bolo ya niche task likho. Banking/UPI/password apps blocked; send/post/delete/pay par confirm poochhunga ("haan" ya wahi command dobara = send it).</div>
    <div id="agentNeedApp" class="msg err" style="display:none">Phone agent sirf native Android app me chalta hai — upar More → App &amp; updates se APK update karo (v0.26+).</div>
    <div id="agentSetup" style="margin-top:10px">
     <div class="agstep"><span class="pill" id="agentA11yPill">Accessibility: —</span><button id="agentA11yBtn" class="gray small">Enable</button></div>
     <div class="agstep"><span class="pill" id="agentOverlayPill">Bubble overlay: —</span><button id="agentOverlayBtn" class="gray small">Allow</button></div>
     <div class="agstep"><span class="pill" id="agentNotifPill">Notifications: —</span><button id="agentNotifBtn" class="gray small">Allow</button></div>
     <div class="agstep"><span class="pill" id="agentBatteryPill">Battery: —</span><button id="agentBatteryBtn" class="gray small">Allow</button></div>
     <div class="agstep"><button id="agentBubbleOn" class="good small">Start bubble</button><button id="agentBubbleOff" class="gray small">Stop bubble</button><span class="muted tiny">Bubble tap = bolo · long-press = app kholo · drag = iPhone punch-hole + edge/island dock (chhodo to side ya upar-center me chipak jata hai)</span></div>
     <div class="agstep"><span class="pill" id="psPhonePill">PC live watch: —</span><button id="psPhoneOn" class="good small">&#128250; Screen PC ko bhejo</button><button id="psPhoneOff" class="gray small">Stop</button></div>
     <div class="muted tiny" style="margin-top:4px">&#128250; PC live watch: bolo "phone ki screen dekhta raho" (ya Screen PC ko bhejo / notification quick panel) — PC ka Live Dashboard → Phone tab aapki screen live dikhayega; "phone ki screen dekhna band karo" se band. PC se bhi bolo "phone ki screen dekhta raho".</div>
     <div class="muted tiny" style="margin-top:6px">Long task (jab tak task poora na ho ya Stop na karo — koi time limit nahi): Battery <b>unrestricted</b> allow karo, lock screen <b>Swipe/None</b> rakho (PIN/pattern secure lock ko Android automation unlock nahi kar sakta) aur OEM settings me Auto-launch + background activity ON rakho. Screen off ho to agent agle action par khud wake karega; reels/game loop me screen on rehti hai. <b>0.39.0 Live Task Mirror:</b> task chalte hi phone screen PC dashboard ke Phone tab par live dikhti hai (task mirror ON, screen on) aur actions <b>fast mode</b> me chalte hain.</div>
     <div class="muted tiny" style="margin-top:6px">Android 13+ par Accessibility toggle na khule to: App info → ⋮ → <b>Allow restricted settings</b>, phir Accessibility → Deep → ON. Bubble ke liye "Display over other apps" allow karo.</div>
    </div>
   </section>
   <section class="card"><h2>Task</h2>
    <div class="row" id="agentChips" style="margin-bottom:8px">
     <button class="goalchip" data-goal="COC kholo">COC kholo</button>
     <button class="goalchip" data-goal="Clash Royale khelo">Clash Royale</button>
     <button class="goalchip" data-goal="Settings kholo">Settings kholo</button>
     <button class="goalchip" data-goal="Reels chalao 10 baar">Reels ×10</button>
     <button class="goalchip" data-goal="Reels chalao 3 baar like karo">Reels + like</button>
     <button class="goalchip" data-goal="Reels chalao 5 baar">Fast reels ×5</button>
     <button class="goalchip" data-goal="Screen padho">Screen padho</button>
     <button class="goalchip" data-goal="YouTube par lofi songs search karo">YouTube search</button>
     <button class="goalchip" data-goal="example.com kholo">Website kholo</button>
    </div>
    <div class="row"><input id="agentGoal" placeholder="e.g. COC kholo, loop: tap 540 1200; wait 300 jab tak main na rokun, reels chalao 10 min…" autocomplete="off"><button id="agentVoice" class="gray">&#127908; Bol</button></div>
    <div class="row" id="agentRunRow" style="margin-top:8px"><button id="agentRun" class="good">Run on phone</button><button id="agentStop" class="bad">Stop</button></div>
    <div class="msg" id="agentMsg"></div>
    <div class="row" style="margin-top:6px"><span class="pill" id="agentState">idle</span><span class="pill" id="agentMirrorPill">Task mirror: auto</span><span class="muted small" id="agentSteps"></span></div>
    <div class="row" id="agentConfirmBox" style="display:none;margin-top:8px"><span class="muted small">Confirm chahiye:</span><button id="agentConfirm" class="good small">&#10003; Haan, karo</button><button id="agentCancel" class="gray small">&#10007; Cancel</button></div>
    <div id="agentResumeBox" style="display:none;margin-top:8px;padding:8px;border:1px solid #b45309;border-radius:10px;background:#2a1a08"><div class="row" style="gap:6px;flex-wrap:wrap"><span class="pill warn">Adhura task</span><span class="muted small" id="agentResumeText" style="flex:1;min-width:180px"></span></div><div class="row" style="margin-top:6px;gap:6px"><button id="agentResumeBtn" class="good small">&#9654; Resume task</button><button id="agentDiscardBtn" class="gray small">Discard</button></div><div class="muted tiny" style="margin-top:4px">Phone/Deep process band hone se pehle ka task — Resume dabao to wahi session/step se continue hoga (PC session 24h tak yaad rakhta hai).</div></div>
    <pre id="agentLog" style="display:none;margin-top:8px"></pre>
    <div class="muted small" style="margin-top:10px">Recent tasks — tap ▶ to run again</div>
    <div id="agentHistory" class="muted small">Abhi koi task nahi chala.</div>
   </section>
   <section class="card"><h2>Guardrails</h2><div class="muted small">Banking / UPI / password-manager apps hard-blocked. Send, post, comment, delete, call, pay, buy, submit, install jaise actions par confirm poochha jata hai — aap "haan" bolo ya wahi command dobara bolo (2 baar) = send it. Payment/OTP/PIN hamesha aap khud karo. Screenshots sirf memory me — save nahi hote. Reels me "like karo", "save karo", "skip ads", "slow/fast" bhi bol sakte ho; "Settings kholo aur Network &amp; internet tap karo" jaise 2-3 step ke flows aur "YouTube par &lt;query&gt; search karo" / "&lt;site&gt;.com kholo" deep links bhi chalte hain. ⚡ Fast local mode (PC ke bina, phone par hi instant): open app, back/home/recents, scroll (N baar), tap text, type, "screen padho", "reels chalao 5 baar" (jaldi/fast bolo to aur fast), aur game combos — "tap 540 1200 20 times", "swipe 540 1700 540 500 180 10 times", "tap 540 1200; wait 300; swipe 500 1500 500 500 180". 🎮 Game loops (0.33): kisi bhi combo ko "loop 100 times: …" / "loop: … for 60 minutes" / "… 1 ghante tak karo" / "loop: … jab tak main na rokun" se ghanton chalate raho (bubble tap ya notification → Stop se rukta hai); "reels chalao 1 ghanta" bhi. Notification par tap karo → ⚡ quick features panel (Bolo, 🎯 Game tap picker, ▶ Last macro chalte raho, ⏱ Last macro 1 ghanta, Stop). Tap picker me game ke buttons par order me tap karke Done dabao — macro save hoke loop ke liye ready. Bubble ko drag karo to iPhone punch-hole jaisa dikhega; chhodne par side ya upar-center (Dynamic Island style) me dock ho jata hai. 📺 Phone live watch (0.34): PC se bolo "phone ki screen dekhta raho" (ya phone par "Screen PC ko bhejo" / notification quick panel) → PC dashboard ke Phone tab par phone ki screen live aati hai (~1 frame/sec, sirf memory me); "phone ki screen dekhna band karo" / panel Stop se band. Deep app 0.30.0+ chahiye. 🎮 Game auto-play (0.34.2): pehle 🎯 Game tap picker se game ke buttons record karo; phir bolo "game khelo" / "Clash Royale khelo 1 ghanta" / "auto play karo" → phone par hi fast loop (PC/LLM ke bina) jab tak stop na karo; "badbada mat" bolo to bilkul chup. PC brain ab step-by-step nahi bolta — sirf final line.</div></section>
  </div>
  <div class="panel" id="pane-more" data-pane="more">
   <section class="card"><h2>AI Brain (PC multi-agent)</h2><div class="muted small" id="phBrainInfo">—</div>
    <div class="row" style="margin-top:6px;gap:6px;flex-wrap:wrap;align-items:flex-end">
     <label class="small">Mode<br><select id="phBrMode"><option value="auto">Auto (complex → DeepSeek V4.1, rest → free)</option><option value="strong">Strong first</option><option value="free">Free keys only</option><option value="offline">Offline model only</option></select></label>
     <label class="small">Complex<br><select id="phBrModel"><option value="deepseek-v4.1-flash">DeepSeek V4.1 Flash</option><option value="deepseek-v4-pro">V4 Pro</option></select></label>
     <label class="small">Cap<br><input id="phBrCap" type="number" min="1" max="12" value="3" style="width:58px"></label>
     <label class="small" style="display:inline-flex;align-items:center;gap:4px"><input id="phBrMulti" type="checkbox" checked> Multi-agent</label>
     <label class="small" style="display:inline-flex;align-items:center;gap:4px"><input id="phBrVerify" type="checkbox" checked> Verifier</label>
    </div>
    <div class="row" style="margin-top:6px;gap:6px;flex-wrap:wrap"><input id="phBrUrl" placeholder="http://127.0.0.1:11434/v1" style="flex:1;min-width:160px" autocomplete="off"><input id="phBrOffModel" placeholder="qwen3:4b" style="width:110px" autocomplete="off"><button id="phBrSave" class="good small">Save</button><button id="phBrTest" class="gray small">Test offline</button></div>
    <div class="row" style="margin-top:6px"><input id="phBrGoal" placeholder="Verified team goal… e.g. Compare UPI fraud trends 2026" style="flex:1;min-width:160px"><button id="phBrRun" class="good small">▶ Run team</button></div>
    <div id="phBrMsg" class="muted tiny" style="margin-top:4px"></div><pre id="phBrOut" style="display:none;white-space:pre-wrap;background:#0b1220;border:1px solid #26364f;border-radius:8px;padding:8px;font-size:12px;max-height:220px;overflow:auto"></pre>
   </section>
   <section class="card"><h2>Offline Mode (Standalone)</h2><div class="muted small">PC/network ke bina Deep Phone ka apna offline home: quick actions (apps/settings/torch/alarm/timer), notes, reminders, saved files Preview/Share, offline voice. PC Connected features wapas laane ke liye Offline home me “PC Mode” dabao.</div>
    <div class="row" style="margin-top:6px"><button id="offlineModeBtn" class="good small" style="display:none">Switch to Offline Mode</button></div>
    <div id="offlineMsg" class="muted tiny" style="margin-top:4px"></div>
   </section>
   <section class="card"><h2>App lock</h2><div class="muted small" id="lockStatus">—</div>
    <div class="row" style="margin-top:6px;gap:6px;flex-wrap:wrap"><input id="lockPin" type="password" inputmode="numeric" placeholder="4–8 digit PIN" style="max-width:150px" autocomplete="off"><button id="lockSet" class="good small">Set / Change PIN</button><button id="lockClear" class="gray small">Remove lock</button></div>
    <div id="lockMsg" class="muted tiny" style="margin-top:4px"></div>
    <div class="muted tiny" style="margin-top:3px">Native lock (APK 0.38.0+): app kholne par PIN ya phone ke fingerprint / screen lock se unlock. Lock ON hone par WebView ka data bhi lock screen ke peeche chhupa rehta hai.</div>
   </section>
   <section class="card"><h2>Notifications</h2><div id="notes" class="muted">None yet.</div></section>
   <section class="card"><h2>Control</h2><div class="row"><button id="pause" class="gray">Pause</button><button id="report" class="gray">Session report</button></div><div id="reportbox" style="display:none;margin-top:8px"><pre id="reporttext"></pre></div></section>
   <section class="card"><h2>App &amp; updates</h2><div id="appinfo" class="muted small"></div><div id="updateBox" style="display:none"></div>
    <div class="row" style="margin-top:10px"><button id="notifBtn" class="gray small" style="display:none">Enable phone notifications</button><a id="dashLink" class="btn gray small" target="_blank" rel="noopener" style="display:none">Open live dashboard</a><button id="changeLink" class="gray small">Change pairing link</button></div>
   </section>
  </div>
  <nav class="nav" id="bottomNav">
   <button class="navbtn on" data-tab="control"><span class="ic">&#8962;</span><span>Control</span></button>
   <button class="navbtn" data-tab="screen"><span class="ic">&#9635;</span><span>Screen</span></button>
   <button class="navbtn" data-tab="files"><span class="ic">&#8645;</span><span>Files</span></button>
   <button class="navbtn" data-tab="agent"><span class="ic">&#10024;</span><span>Agent</span></button>
   <button class="navbtn" data-tab="more"><span class="ic">&#8943;</span><span>More</span></button>
  </nav>
 </div>
</div>
<script>
(function(){
const qs=new URLSearchParams(location.search);
const shared=[qs.get('title'),qs.get('text'),qs.get('url')].filter(Boolean).join('\n').trim();
const isShare=location.pathname.startsWith('/share')||!!shared;
let tok=qs.get('token')||localStorage.getItem('deepToken')||'';
if(qs.get('token')){try{localStorage.setItem('deepToken',tok);const u=new URL(location.href);u.searchParams.delete('token');history.replaceState(null,'',u.pathname+(u.search||'')+(u.hash||''))}catch(e){}}
const standalone=(window.matchMedia&&matchMedia('(display-mode: standalone)').matches)||navigator.standalone===true;
const isNative=!!(window.DeepApp&&window.DeepApp.isNative);
let deferredPrompt=null,lastNoteTs=0,notesInit=false,shareApplied=false,ping=null,refreshing=false;
let viewing=false,screenTimer=null,objUrl=null,remoteMeta=null,lastTap=0,lastTapX=0,lastTapY=0,lastXY={nx:0.5,ny:0.5};
let FSMODE=false,wl=null,voiceFor='cmd';
let pfState={},pfDiag={},pfLastSync=0,pfSyncing=false;
let PANE=(['control','screen','files','agent','more'].includes(qs.get('tab'))?qs.get('tab'):'control');
const $=id=>document.getElementById(id);
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function setStatus(txt,cls){const el=$('status');if(el)el.textContent=txt;const d=$('dot');if(d)d.className='dot'+(cls?' '+cls:'')}
function say(id,text,ok){const el=$(id);if(!el)return;el.textContent=text||'';el.className='msg '+(ok===true?'ok':(ok===false?'err':'muted'))+(el.classList.contains('small')?' small':'')}
function showPair(msg){if(typeof exitFullscreen==='function'){try{exitFullscreen()}catch(e){}} if(typeof stopView==='function'){try{stopView()}catch(e){}} if($('appMain'))$('appMain').style.display='none';$('pairSec').style.display='block';$('offlineBar').style.display='none';setStatus('not paired','off');if(msg)say('pairMsg',msg,false)}
function saveToken(t){tok=String(t||'').trim();try{tok?localStorage.setItem('deepToken',tok):localStorage.removeItem('deepToken')}catch(e){}}
function baseUrl(){return location.origin+'/'}
function parsePair(raw){
 raw=String(raw||'').trim();if(!raw)return null;
 if(raw.includes('token=')||raw.startsWith('http://')||raw.startsWith('https://')){
  try{const s=raw.includes('://')?raw:'http://'+raw;const u=new URL(s);const t=u.searchParams.get('token');if(!t)return null;return {base:u.origin+'/',token:t}}catch(e){return null}
 }
 if(/^[A-Za-z0-9_\-]{12,}$/.test(raw))return {base:null,token:raw};
 return null;
}
async function api(path,opt){
 if(!tok){showPair('Pehle pair karo — dashboard ka QR scan karo ya pairing link paste karo.');throw {unauthorized:true}}
 opt=opt||{};opt.headers=Object.assign({'X-Deep-Token':tok,'Content-Type':'application/json'},opt.headers||{});
 let r;try{r=await fetch(path,opt)}catch(e){throw new Error('network')}
 if(r.status===401){showPair('Pairing token galat ya expire ho gaya — dashboard se naya QR/link lo (ya token rotate kiya gaya ho).');throw {unauthorized:true}}
 if(!r.ok){let m='HTTP '+r.status;try{const j=await r.json();if(j&&j.error)m=j.error}catch(e){}throw new Error(m)}
 return r.json();
}
function setPane(p){
 if(!['control','screen','files','agent','more'].includes(p))p='control';PANE=p;
 document.querySelectorAll('.panel').forEach(el=>el.classList.toggle('active',el.dataset.pane===p));
 document.querySelectorAll('.navbtn').forEach(b=>b.classList.toggle('on',b.dataset.tab===p));
 if(p==='files'){loadFiles();try{nativeSyncNow(true)}catch(e){}}
 if(p==='agent')renderAgent();
 try{const u=new URL(location.href);if(p==='control')u.searchParams.delete('tab');else u.searchParams.set('tab',p);history.replaceState(null,'',u.pathname+(u.search||'')+(u.hash||''))}catch(e){}
}
document.querySelectorAll('.navbtn').forEach(b=>b.onclick=()=>setPane(b.dataset.tab));
function renderNotes(n){
 const box=$('notes');if(!box)return;n=n||[];
 box.innerHTML=n.length?n.slice().reverse().map(x=>`<div class="note"><b>${esc(x.title)}</b><br>${esc(x.text)}</div>`).join(''):'<span class="muted">None yet.</span>';
 const newest=Math.max(0,...n.map(x=>Number(x.ts||0)));
 if(!notesInit){lastNoteTs=newest;notesInit=true;return}
 if(newest>lastNoteTs){lastNoteTs=newest;const latest=n[n.length-1];
  if(latest&&(latest.kind==='files'||/^(?:files? ready)$/i.test(String(latest.title||''))||latest.files)){try{nativeSyncNow(true)}catch(e){}}
  if(('Notification' in window)&&Notification.permission==='granted'&&document.hidden){try{new Notification(latest.title||'Deep',{body:latest.text||'',icon:'/pwa-192.png',tag:'deep-phone-note'})}catch(e){}}
 }
}
function renderApprovals(a){
 const sec=$('approvals');if(!sec)return;a=a||[];sec.style.display=a.length?'block':'none';
 $('apx').innerHTML=a.map(x=>`<div class="notice"><b>Approval chahiye</b><br>${esc(x.question)}</div><div class="row"><button class="good" onclick="window.__decide('${esc(x.id)}',true)">Approve</button><button class="bad" onclick="window.__decide('${esc(x.id)}',false)">Deny</button></div>`).join('');
}
window.__decide=async function(id,allow){try{await api('/api/approve',{method:'POST',body:JSON.stringify({id:id,allow:!!allow})});refresh()}catch(e){}};
function renderAppInfo(s){
 const info=$('appinfo'),ub=$('updateBox');if(!info)return;
 const nativeVer=(window.DeepApp&&window.DeepApp.appVersion)?String(window.DeepApp.appVersion()||''):'';
 const serverVer=(ping&&ping.apk_version)||'';
 const mode=standalone?'Installed PWA (standalone)':(isNative?'Android app':'Browser tab');
 const pcMode=s.remote_only?'Remote-only (Deep app hidden)':'Active';
 const tun=(s.tunnel&&s.tunnel.state==='running')?'Public HTTPS (anywhere)':(location.protocol==='https:'?'HTTPS':'LAN');
 let extra='';
 if(serverVer){const latest=!nativeVer||nativeVer===serverVer;
  const canUpd=!!(isNative&&window.DeepApp&&window.DeepApp.updateInstall);
  extra=`<div class="upd${latest?'':' new'}"><div><b>Android app v${esc(nativeVer||serverVer)}</b> ${latest?'— latest ✓':('— update available (v'+esc(serverVer)+')')}<div class="muted tiny">${latest?'PC se naya APK push hote hi phone khud download karke install karega (0.30.3+).':'Naya APK PC se push hoga — phone khud download karke install karega (0.30.3+ me).'}</div></div>${latest?'':(canUpd?'<button class="btn small good" id="updateNowBtn">&#11014; Update now</button>':'<a class="btn small" id="updateBtn" href="/app.apk" download>Download update</a>')}</div>${(!latest&&canUpd)?'<div id="updateStatus" class="muted tiny" style="margin-top:4px"></div>':''}`;
 }
 if(ub){ub.style.display=extra?'block':'none';ub.innerHTML=extra;const unb=$('updateNowBtn');if(unb)unb.onclick=appUpdateNow;if(window.DeepApp&&window.DeepApp.updateStatus&&(serverVer&&nativeVer!==serverVer))setTimeout(pollUpdateStatus,300)}
 info.innerHTML=`<div class="kv"><b>PC app</b><span>Deep v${esc(s.version||'—')} · Phone ${esc(s.phone_version||'2.0')}</span><b>PC mode</b><span>${esc(pcMode)}</span><b>This app</b><span>${esc(mode)}${nativeVer?' · v'+esc(nativeVer):''}</span><b>Connection</b><span>${esc(tun)}</span><b>Server</b><span>${esc(location.host)}</span></div>`;
 const d=$('dashLink');if(d){if(s.dashboard_url){d.href=s.dashboard_url;d.style.display='inline-flex'}else d.style.display='none'}
}
function appUpdateNow(){
 const st=$('updateStatus');
 try{
  const r=JSON.parse(window.DeepApp.updateInstall()||'{}');
  if(r.need_permission){if(st)st.textContent=(r.message||'Install unknown apps allow karo')+' — Settings me Deep ko allow karke wapas aao, phir Update now dabao.';}
  else if(st)st.textContent=r.message||(r.ok?'Update shuru…':'Update fail');
  pollUpdateStatus();
 }catch(e){if(st)st.textContent='Update fail: '+e}
}
function pollUpdateStatus(){
 const st=$('updateStatus');if(!st||!window.DeepApp||!window.DeepApp.updateStatus)return;
 try{
  const u=JSON.parse(window.DeepApp.updateStatus()||'{}');
  const bits=[];if(u.message)bits.push(u.message);if(u.can_install===false)bits.push('Install unknown apps: OFF');if(u.busy)bits.push('…');
  st.textContent=bits.join(' · ');
  if(u.busy||u.status==='downloading'||u.status==='installing'||u.status==='confirm'||u.status==='confirming')setTimeout(pollUpdateStatus,1500);
 }catch(e){}
}
function renderState(s){
 $('pairSec').style.display='none';$('appMain').style.display='block';$('offlineBar').style.display='none';
 setStatus(s.paused?'paused':'online',s.paused?'paused':'on');
 renderAppInfo(s);
 const tasks=s.tasks||[];
 $('tasks').innerHTML=tasks.length?tasks.map(x=>`<div class="task">#${esc(x.id)} ${esc(x.command)}<span class="pill">${esc(x.status)}</span></div>`).join(''):'<span class="muted">No active tasks.</span>';
 const c=s.coding;
 $('live').innerHTML=c?`<div><b>Phase:</b> ${esc(c.phase_title||'—')} (${esc(c.phase||'')}/${esc(c.total||'')})</div><div class="muted">Elapsed ${esc(c.elapsed_s||0)}s · tests: ${esc(c.tests||'not run')} · ${esc(c.status||'')}</div>${c.latest_error?'<pre>'+esc(c.latest_error)+'</pre>':''}<div class="muted">${esc(c.next_prompt||'')}</div>`:'<span class="muted">Coding Companion abhi run nahi ho raha. Tasks/commands upar se kaam karte hain.</span>';
 renderApprovals(s.approvals||[]);
 renderNotes(s.notifications||[]);
 const p=$('pause');if(p){p.textContent=s.paused?'Resume':'Pause';p.dataset.paused=s.paused?'1':'0'}
 if(!shareApplied&&shared){shareApplied=true;const el=$('cmd');if(el){el.value=shared.slice(0,900);el.focus();say('cmdmsg','Phone se share hua — Send dabao (ya edit karo).',true)}}
 const rr=s.remote||{},rsec=$('remoteSec');
 if(rsec){rsec.style.display='block';const en=!!rr.enabled;$('remoteOff').style.display=en?'none':'block';$('screenToggle').style.display=en?'inline-flex':'none';const fb=$('fsBtn');if(fb)fb.style.display=en?'inline-flex':'none';if(!en&&FSMODE)exitFullscreen();if(!en&&viewing)stopView();$('remoteState').textContent=en?('Screen '+((rr.screen||[]).join('×')||'—')+' · frames '+(rr.frames||0)+' · input '+(rr.events||0)):'Off';}
}
async function refresh(){
 if(refreshing)return;refreshing=true;
 try{
  if(!tok){showPair();return}
  const s=await api('/api/state');renderState(s);
  if(isNative)try{nativeSyncNow(false)}catch(e){}
 }catch(e){
  if(e&&e.unauthorized)return;
  setStatus('offline','off');$('offlineBar').style.display='flex';
 }finally{refreshing=false}
}
async function sendCmd(text){
 text=String(text||'').trim();if(!text){say('cmdmsg','Pehle command likho.',false);return}
 const btn=$('send');if(btn)btn.disabled=true;
 try{const r=await api('/api/command',{method:'POST',body:JSON.stringify({text:text})});$('cmd').value='';say('cmdmsg',r.reply||'Sent.',true);refresh()}
 catch(e){if(!(e&&e.unauthorized))say('cmdmsg','Could not send: '+(e&&e.message||e),false)}
 finally{if(btn)btn.disabled=false}
}
async function remoteSend(kind,extra){
 try{const j=await api('/api/remote/input',{method:'POST',body:JSON.stringify(Object.assign({kind:kind},extra||{}))});if(!j.ok)say('remoteMsg',j.error||'Remote input failed',false);return j}
 catch(e){if(!(e&&e.unauthorized))say('remoteMsg','Remote input: '+(e.message||e),false);return {ok:false}}
}
function remoteCfg(){const q=$('remoteQuality')?$('remoteQuality').value:'balanced';return ({fast:{w:640,q:38,ms:320},balanced:{w:960,q:50,ms:500},sharp:{w:1440,q:66,ms:820}}[q])||{w:960,q:50,ms:500}}
function remoteMode(){return $('remoteMode')?$('remoteMode').value:'direct'}
function stopView(){viewing=false;if(screenTimer){clearTimeout(screenTimer);screenTimer=null}if($('remoteBox'))$('remoteBox').style.display='none';if($('screenToggle'))$('screenToggle').textContent='Screen dekho';if(objUrl){try{URL.revokeObjectURL(objUrl)}catch(e){}objUrl=null}}
async function loadFrame(){
 if(!viewing)return;const cfg=remoteCfg(),t0=performance.now();
 try{
  const r=await fetch('/api/screen/frame.jpg?w='+cfg.w+'&q='+cfg.q+'&t='+Date.now(),{headers:{'X-Deep-Token':tok},cache:'no-store'});
  if(r.status===401){showPair('Pairing token galat ya expire — dobara pair karo.');return}
  if(r.status===403){$('remoteInfo').textContent='Remote desktop PC par off hai.';stopView();return}
  if(!r.ok)throw new Error('HTTP '+r.status);
  const meta=JSON.parse(r.headers.get('X-Deep-Screen')||'{}');remoteMeta=meta;
  const blob=await r.blob(),u=URL.createObjectURL(blob),img=$('remoteScreen');
  await new Promise((res)=>{img.onload=()=>res();img.onerror=()=>res();img.src=u});
  if(objUrl){try{URL.revokeObjectURL(objUrl)}catch(e){}}
  objUrl=u;
  const lat=Math.max(0,Math.round(performance.now()-t0));
  const priv=!!meta.private||r.headers.get('X-Deep-Screen-Private')==='1';
  $('remoteInfo').textContent=(priv?'Private window — screen hidden. ':'')+'Laptop '+meta.full_width+'×'+meta.full_height+' · stream '+meta.width+'×'+meta.height+' · '+lat+' ms · '+(remoteMode()==='trackpad'?'Trackpad: drag = cursor, tap = click':'Direct: tap = click, drag, long-press = right click');
 }catch(e){if(!viewing)return;$('remoteInfo').textContent='Screen frame nahi mila: '+(e.message||e)}
 if(viewing){screenTimer=setTimeout(loadFrame,cfg.ms)}
}
function startView(){if(viewing)return;viewing=true;$('remoteBox').style.display='block';$('screenToggle').textContent='Screen band karo';loadFrame()}
async function acquireWake(){try{if('wakeLock' in navigator){wl=await navigator.wakeLock.request('screen')}}catch(e){}}
function releaseWake(){try{if(wl){wl.release();wl=null}}catch(e){}}
function setFsButtons(){const b=$('fsMode');if(b)b.textContent=remoteMode()==='trackpad'?'Trackpad':'Direct';const q=$('remoteQuality')?$('remoteQuality').value:'balanced';const qb=$('fsQuality');if(qb)qb.textContent=q[0].toUpperCase()+q.slice(1)}
function enterFullscreen(){
 const rsec=$('remoteSec');if(!rsec||rsec.style.display==='none'||$('remoteOff').style.display!=='none')return;
 setPane('screen');
 if(!viewing)startView();
 setFsButtons();FSMODE=true;document.body.classList.add('fs-mode');rsec.classList.add('fs');
 $('fsBar').style.display='flex';$('fsKbBar').style.display='none';
 acquireWake();
 try{if(screen.orientation&&screen.orientation.lock)screen.orientation.lock('landscape').catch(()=>{})}catch(e){}
 if(isNative&&window.DeepApp&&window.DeepApp.setFullscreen){try{window.DeepApp.setFullscreen(true)}catch(e){}}
 else{try{const el=document.documentElement;if(el.requestFullscreen)el.requestFullscreen().catch(()=>{})}catch(e){}}
}
function exitFullscreen(nativeExit){
 if(!FSMODE)return;FSMODE=false;document.body.classList.remove('fs-mode');
 const rsec=$('remoteSec');if(rsec)rsec.classList.remove('fs');
 if($('fsBar'))$('fsBar').style.display='none';if($('fsKbBar'))$('fsKbBar').style.display='none';
 releaseWake();
 try{if(screen.orientation&&screen.orientation.unlock)screen.orientation.unlock()}catch(e){}
 if(isNative&&window.DeepApp&&window.DeepApp.setFullscreen){try{window.DeepApp.setFullscreen(false)}catch(e){}}
 else if(nativeExit!==false){try{if(document.fullscreenElement&&document.exitFullscreen)document.exitFullscreen().catch(()=>{})}catch(e){}}
}
window.__exitFullscreen=function(){exitFullscreen()};
document.addEventListener('fullscreenchange',()=>{if(FSMODE&&!isNative&&!document.fullscreenElement)exitFullscreen(false)});
(function(){
 const img=$('remoteScreen');if(!img)return;
 function frac(e){const r=img.getBoundingClientRect();const nx=Math.max(0,Math.min(1,(e.clientX-r.left)/Math.max(1,r.width)));const ny=Math.max(0,Math.min(1,(e.clientY-r.top)/Math.max(1,r.height)));return {nx:nx,ny:ny}}
 function ripple(e){try{const box=img.parentElement,r=img.getBoundingClientRect();const d=document.createElement('span');d.className='ripple';d.style.left=(e.clientX-r.left)+'px';d.style.top=(e.clientY-r.top)+'px';box.appendChild(d);setTimeout(()=>d.remove(),480)}catch(_){}}
 let drag=null;
 img.addEventListener('contextmenu',e=>e.preventDefault());
 img.addEventListener('pointerdown',e=>{if(!viewing||!remoteMeta)return;e.preventDefault();try{img.setPointerCapture(e.pointerId)}catch(_){}const p=frac(e);lastXY=p;drag={id:e.pointerId,x0:e.clientX,y0:e.clientY,lx:e.clientX,ly:e.clientY,t0:Date.now(),started:false,moved:false,last:0};ripple(e);});
 img.addEventListener('pointermove',e=>{
  if(!drag||e.pointerId!==drag.id)return;const r=img.getBoundingClientRect();
  if(remoteMode()==='trackpad'){
   const dx=(e.clientX-drag.lx)/Math.max(1,r.width),dy=(e.clientY-drag.ly)/Math.max(1,r.height);
   if(Math.abs(dx)+Math.abs(dy)>=0.0015){drag.moved=true;drag.lx=e.clientX;drag.ly=e.clientY;const now=Date.now();if(now-drag.last>=45){drag.last=now;remoteSend('move_rel',{dx:dx,dy:dy})}}
   return;
  }
  const dx=e.clientX-drag.x0,dy=e.clientY-drag.y0;
  if(!drag.started&&Math.abs(dx)+Math.abs(dy)>8){drag.started=true;const p=frac(e);remoteSend('down',{button:'left',nx:p.nx,ny:p.ny});return}
  if(drag.started){const now=Date.now();if(now-drag.last>=70){drag.last=now;const p=frac(e);lastXY=p;remoteSend('move',p)}}
 });
 function endDrag(e){
  if(!drag||e.pointerId!==drag.id)return;const d=drag;drag=null;const p=frac(e);lastXY=p;
  if(remoteMode()==='trackpad'){
   if(d.moved)return;const held=Date.now()-d.t0;
   if(held>=520){remoteSend('click',{button:'right'});return}
   const now=Date.now();const dbl=now-lastTap<340&&Math.abs(e.clientX-lastTapX)<24&&Math.abs(e.clientY-lastTapY)<24;lastTap=dbl?0:now;lastTapX=e.clientX;lastTapY=e.clientY;
   remoteSend('click',{button:'left',double:dbl});return;
  }
  if(d.started){remoteSend('up',{button:'left',nx:p.nx,ny:p.ny});return}
  const held=Date.now()-d.t0;
  if(held>=520&&Math.abs(e.clientX-d.x0)+Math.abs(e.clientY-d.y0)<=8){remoteSend('click',{button:'right',nx:p.nx,ny:p.ny});return}
  const now=Date.now();const dbl=now-lastTap<340&&Math.abs(e.clientX-lastTapX)<24&&Math.abs(e.clientY-lastTapY)<24;lastTap=dbl?0:now;lastTapX=e.clientX;lastTapY=e.clientY;
  remoteSend('click',{button:'left',double:dbl,nx:p.nx,ny:p.ny});
 }
 img.addEventListener('pointerup',endDrag);img.addEventListener('pointercancel',endDrag);
 if($('screenToggle'))$('screenToggle').onclick=()=>{if(viewing)stopView();else startView()};
 if($('rRight'))$('rRight').onclick=()=>remoteSend('click',{button:'right',nx:lastXY.nx,ny:lastXY.ny});
 if($('rScrollUp'))$('rScrollUp').onclick=()=>remoteSend('scroll',{delta:3,nx:lastXY.nx,ny:lastXY.ny});
 if($('rScrollDown'))$('rScrollDown').onclick=()=>remoteSend('scroll',{delta:-3,nx:lastXY.nx,ny:lastXY.ny});
 [['rEnter','enter'],['rBack','backspace'],['rTab','tab'],['rEsc','escape'],['rAltTab','alt+tab'],['rWin','win'],['rCtrlC','ctrl+c'],['rCtrlV','ctrl+v'],['rCtrlA','ctrl+a'],['rCtrlZ','ctrl+z'],['rCtrlS','ctrl+s']].forEach(function(pair){if($(pair[0]))$(pair[0]).onclick=()=>remoteSend('key',{key:pair[1]})});
 if($('remoteType'))$('remoteType').onclick=()=>{const t=$('remoteText').value;if(t){remoteSend('text',{text:t}).then(r=>{if(r&&r.ok)$('remoteText').value=''})}};
 if($('remoteTypeEnter'))$('remoteTypeEnter').onclick=()=>{const t=$('remoteText').value;if(t){remoteSend('text',{text:t,press_enter:true}).then(r=>{if(r&&r.ok)$('remoteText').value=''})}};
 if($('clipGet'))$('clipGet').onclick=async()=>{try{const j=await api('/api/clipboard');const t=String(j.text||'');$('remoteText').value=t.slice(0,2000);try{if(navigator.clipboard&&t)await navigator.clipboard.writeText(t)}catch(_){} say('remoteMsg',t?('Laptop clipboard: '+t.length+' chars phone par aa gaye.'):'Laptop clipboard khali hai.',true)}catch(e){if(!(e&&e.unauthorized))say('remoteMsg','Clipboard lao failed: '+(e.message||e),false)}};
 if($('clipSend'))$('clipSend').onclick=async()=>{const t=$('remoteText').value;if(!t){say('remoteMsg','Pehle text box me kuch likho.',false);return}try{await api('/api/clipboard',{method:'POST',body:JSON.stringify({text:t})});say('remoteMsg','Text laptop clipboard me set ho gaya ('+t.length+' chars).',true)}catch(e){if(!(e&&e.unauthorized))say('remoteMsg','Clipboard bhejo failed: '+(e.message||e),false)}};
 if($('rLock'))$('rLock').onclick=async()=>{if(!confirm('Lock the laptop screen now?'))return;try{await api('/api/remote/lock',{method:'POST',body:'{}'});say('remoteMsg','Laptop lock ho gaya.',true)}catch(e){if(!(e&&e.unauthorized))say('remoteMsg','Lock failed: '+(e.message||e),false)}};
 if($('fsBtn'))$('fsBtn').onclick=()=>enterFullscreen();
 if($('fsExit'))$('fsExit').onclick=()=>exitFullscreen();
 if($('fsRight'))$('fsRight').onclick=()=>remoteSend('click',{button:'right',nx:lastXY.nx,ny:lastXY.ny});
 if($('fsUp'))$('fsUp').onclick=()=>remoteSend('scroll',{delta:3,nx:lastXY.nx,ny:lastXY.ny});
 if($('fsDown'))$('fsDown').onclick=()=>remoteSend('scroll',{delta:-3,nx:lastXY.nx,ny:lastXY.ny});
 if($('fsEnter'))$('fsEnter').onclick=()=>remoteSend('key',{key:'enter'});
 if($('fsBack'))$('fsBack').onclick=()=>remoteSend('key',{key:'backspace'});
 if($('fsMode'))$('fsMode').onclick=()=>{const s=$('remoteMode');if(!s)return;s.value=remoteMode()==='trackpad'?'direct':'trackpad';setFsButtons()};
 if($('fsQuality'))$('fsQuality').onclick=()=>{const s=$('remoteQuality');if(!s)return;const order=['fast','balanced','sharp'];const i=order.indexOf(s.value);s.value=order[(i+1)%3];setFsButtons()};
 if($('fsKb'))$('fsKb').onclick=()=>{const bar=$('fsKbBar');if(!bar)return;const show=bar.style.display==='none';bar.style.display=show?'flex':'none';if(show){const i=$('fsKbInput');if(i){i.value='';setTimeout(()=>{try{i.focus()}catch(e){}},50)}}};
 if($('fsKbHide'))$('fsKbHide').onclick=()=>{$('fsKbBar').style.display='none'};
 async function fsSendKb(withEnter){const i=$('fsKbInput');if(!i)return;const t=i.value;if(!t&&!withEnter)return;const r=await remoteSend('text',{text:t,press_enter:!!withEnter});if(r&&r.ok){i.value='';try{i.focus()}catch(e){}}}
 if($('fsKbSend'))$('fsKbSend').onclick=()=>fsSendKb(false);
 if($('fsKbSendEnter'))$('fsKbSendEnter').onclick=()=>fsSendKb(true);
 if($('fsKbInput'))$('fsKbInput').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();fsSendKb(true)}});
})();
function fmtSize(n){n=Number(n||0);if(n<1024)return n+' B';if(n<1048576)return (n/1024).toFixed(1)+' KB';return (n/1048576).toFixed(2)+' MB'}
function nativeFileCap(){return !!(window.DeepApp&&window.DeepApp.syncFiles&&window.DeepApp.savedFiles);}
function refreshNativeFileState(){
 if(!nativeFileCap())return;
 try{pfState=JSON.parse(window.DeepApp.savedFiles()||'{}')||{};}catch(e){pfState={};}
 renderNativeFileCtl();
}
function renderNativeFileCtl(){
 const box=$('phoneSaveBox');if(!box)return;const cap=nativeFileCap();box.style.display=cap?'block':'none';if(!cap)return;
 const on=!!pfState.auto_save,op=!!pfState.auto_open;
 const sp=$('pfSavePill'),opill=$('pfOpenPill'),bs=$('pfToggleSave'),bp=$('pfToggleOpen');
 if(sp){sp.textContent=on?'ON':'OFF';sp.className='pill '+(on?'done':'warn')}
 if(opill){opill.textContent=op?'ON':'OFF';opill.className='pill '+(op?'done':'warn')}
 if(bs)bs.textContent='Auto-save: '+(on?'ON':'OFF');
 if(bp)bp.textContent='Auto-open: '+(op?'ON':'OFF');
 if($('pfWhere'))$('pfWhere').textContent='Phone folder: '+(pfState.folder||'Download/DeepPhone')+(pfState.public_folder?' (Files app me dikhega)':'')+(pfSyncing?' · syncing…':'');
 const n=pfState.saved?Object.keys(pfState.saved).length:0;const last=pfState.last_message||'';
 if($('pfStatus'))$('pfStatus').textContent=(n?n+' file(s) phone par saved':'Abhi koi file saved nahi')+(last?' · '+last:'')+(pfState.last_sync_at?' · '+new Date(Number(pfState.last_sync_at)).toLocaleTimeString():'');
 try{refreshNativeDiag();}catch(e){}
 const fgOn=!!(pfDiag.fg_sync!==undefined?pfDiag.fg_sync:pfState.fg_sync);
 if($('pfFgBtn')){$('pfFgBtn').textContent='24×7 Sync: '+(fgOn?'ON':'OFF');$('pfFgBtn').className='small '+(fgOn?'good':'gray');}
 if($('pfDiag'))$('pfDiag').textContent='Sync health: Job '+((pfDiag.job_scheduled===true)?'✓ scheduled':'—')+' · 24×7 '+(pfDiag.fg_service_running?'running':(fgOn?'starting…':'off'))+' · Notifications '+(pfDiag.notification_allowed===false?'blocked — Allow dabao':'✓ allowed')+' · saved '+((pfDiag.saved_count!==undefined)?pfDiag.saved_count:n);
 if($('pfNotifBtn'))$('pfNotifBtn').style.display=(pfDiag.notification_allowed===false)?'inline-flex':'none';
}
function refreshNativeDiag(){
 if(!nativeFileCap()||!window.DeepApp.syncDiagnostics)return;
 try{pfDiag=JSON.parse(window.DeepApp.syncDiagnostics()||'{}')||{};}catch(e){pfDiag={};}
}
function nativeSyncNow(force){
 if(!nativeFileCap()||!tok)return;const now=Date.now();if(!force&&now-pfLastSync<3500)return;if(pfSyncing)return;
 pfLastSync=now;pfSyncing=true;renderNativeFileCtl();
 try{window.DeepApp.syncFiles(location.origin,tok,true,!!force);setTimeout(function(){if(pfSyncing){pfSyncing=false;renderNativeFileCtl();}},25000);}catch(e){pfSyncing=false;say('fileMsg','Phone auto-save error: '+(e&&e.message||e),false);}
}
window.__fileSyncResult=function(raw){
 pfSyncing=false;let j={};try{j=typeof raw==='string'?JSON.parse(raw):(raw||{});}catch(e){return}
 pfLastSync=Date.now();try{pfState=JSON.parse(window.DeepApp.savedFiles()||'{}')||pfState;}catch(e){}
 if(j.auto_save!==undefined)pfState.auto_save=!!j.auto_save;if(j.auto_open!==undefined)pfState.auto_open=!!j.auto_open;
 if(j.folder)pfState.folder=j.folder;if(j.public_folder!==undefined)pfState.public_folder=!!j.public_folder;
 if(j.last_sync_at)pfState.last_sync_at=j.last_sync_at;
 const saved=j.saved||[];const failed=j.failed||[];
 if(j.error){say('fileMsg','Phone auto-save: '+j.error,false);}
 else if(saved.length){let m='📥 Phone me saved: '+saved.map(x=>x.name).join(', ');if(j.opened&&j.opened.name)m+=' · Khul gaya: '+j.opened.name;else if(j.open_error)m+=' · '+j.open_error;say('fileMsg',m,true);}
 else if(j.open_error){say('fileMsg','Saved, par open nahi hua: '+j.open_error,false);}
 else if(failed.length){say('fileMsg','Phone save fail: '+failed.map(x=>x.name+' ('+x.error+')').join(', '),false);}
 else if(j.manual){say('fileMsg','Phone sync: sab up to date.',true);}
 renderNativeFileCtl();
 if(saved.length&&PANE==='files')loadFiles();
};
async function loadFiles(){
 const box=$('fileList');if(!box)return;
 try{
  refreshNativeFileState();
  const j=await api('/api/files');const fs=j.files||[];const idx=(pfState&&pfState.saved)||{};
  if($('fileFolder'))$('fileFolder').textContent=j.folder||'Downloads/DeepPhone';
  box.innerHTML=fs.length?fs.map(f=>{const sv=idx[f.name];const saved=!!(sv&&Number(sv.size)===Number(f.size)&&Math.abs(Number(sv.mtime||0)-Number(f.mtime||0))<0.2);const canPrev=!!(window.DeepApp&&window.DeepApp.previewSavedFile);const savedBtns=(canPrev?`<button class="rbtn" data-preview-saved="${esc(f.name)}">Preview</button><button class="rbtn" data-share-saved="${esc(f.name)}">Share</button>`:'')+`<button class="rbtn green" data-open-saved="${esc(f.name)}">Open</button><span class="pill done">✓ Phone me saved</span>`;const btns=(saved?savedBtns:`<a class="rbtn green" href="/api/files/download?name=${encodeURIComponent(f.name)}&token=${encodeURIComponent(tok)}" download>Download</a>`)+`<button class="rbtn red" data-del="${esc(f.name)}">Delete</button>`;return `<div class="frow"><div class="fmeta"><b>${esc(f.name)}</b><div class="muted tiny">${fmtSize(f.size)} · ${new Date((f.mtime||0)*1000).toLocaleString()}</div></div><div class="row" style="flex-wrap:wrap;justify-content:flex-end">${btns}</div></div>`}).join(''):'<span class="muted">Koi file nahi — phone se upload karo ya laptop ke Downloads/DeepPhone folder me rakho.</span>';
  box.querySelectorAll('[data-del]').forEach(b=>b.onclick=async()=>{if(!confirm('Delete '+b.dataset.del+'?'))return;try{await api('/api/files/delete',{method:'POST',body:JSON.stringify({name:b.dataset.del})});loadFiles()}catch(e){if(!(e&&e.unauthorized))say('fileMsg','Delete failed: '+(e.message||e),false)}});
  box.querySelectorAll('[data-open-saved]').forEach(b=>b.onclick=()=>{try{const r=JSON.parse(window.DeepApp.openSavedFile(b.dataset.openSaved)||'{}');if(!r.ok)say('fileMsg','Open fail: '+(r.error||'viewer nahi mila'),false);}catch(e){say('fileMsg','Open fail: '+e,false)}});
  box.querySelectorAll('[data-preview-saved]').forEach(b=>b.onclick=()=>{try{const r=JSON.parse(window.DeepApp.previewSavedFile(b.dataset.previewSaved)||'{}');if(!r.ok)say('fileMsg','Preview fail: '+(r.error||''),false);}catch(e){say('fileMsg','Preview fail: '+e,false)}});
  box.querySelectorAll('[data-share-saved]').forEach(b=>b.onclick=()=>{try{const r=JSON.parse(window.DeepApp.shareSavedFile(b.dataset.shareSaved)||'{}');if(!r.ok)say('fileMsg','Share fail: '+(r.error||''),false);}catch(e){say('fileMsg','Share fail: '+e,false)}});
 }catch(e){if(!(e&&e.unauthorized))say('fileMsg','Files list failed: '+(e.message||e),false)}
}
if($('pfSyncNow'))$('pfSyncNow').onclick=()=>{pfLastSync=0;nativeSyncNow(true)};
if($('pfToggleSave'))$('pfToggleSave').onclick=()=>{try{window.DeepApp.setFileAutoSave(!pfState.auto_save);}catch(e){}refreshNativeFileState();};
if($('pfToggleOpen'))$('pfToggleOpen').onclick=()=>{try{window.DeepApp.setFileAutoOpen(!pfState.auto_open);}catch(e){}refreshNativeFileState();};
if($('pfFgBtn'))$('pfFgBtn').onclick=()=>{
 if(!nativeFileCap()||!window.DeepApp.setFgSync){say('fileMsg','24×7 Sync ke liye native APK 0.38.0+ chahiye.',false);return}
 const want=!(pfDiag.fg_sync!==undefined?pfDiag.fg_sync:pfState.fg_sync);
 try{const r=window.DeepApp.setFgSync(want);try{pfDiag=JSON.parse(r||'{}')||{};}catch(_){} renderNativeFileCtl();say('fileMsg',want?'24×7 Sync ON — persistent notification ke saath ~40s me sync. Battery zyada lagegi.':'24×7 Sync OFF — JobScheduler + app-open sync wapas.',true);}catch(e){say('fileMsg','24×7 Sync fail: '+e,false)}
};
if($('pfNotifBtn'))$('pfNotifBtn').onclick=()=>{try{window.DeepApp.requestNotifications();setTimeout(()=>{try{refreshNativeFileState()}catch(e){}},800);}catch(e){say('fileMsg','Notification permission request fail: '+e,false)}};
function nativeLockCap(){return !!(window.DeepApp&&window.DeepApp.appLockEnabled&&window.DeepApp.setAppLock);}
function renderLockUi(){
 const st=$('lockStatus');if(!st)return;
 if(!nativeLockCap()){st.textContent='App lock native APK 0.38.0+ me milega.';return;}
 let on=false;try{on=!!window.DeepApp.appLockEnabled()}catch(e){}
 st.innerHTML=on?'<span class="pill done">App lock ON</span> PIN + device lock (fingerprint/screen lock) se app khulti hai.':'<span class="pill">App lock OFF</span> Set PIN dabao (4–8 digits).';
}
if($('lockSet'))$('lockSet').onclick=()=>{
 if(!nativeLockCap()){say('lockMsg','App lock ke liye native APK 0.38.0+ chahiye.',false);return}
 const p=($('lockPin').value||'').trim();
 if(!/^[0-9]{4,8}$/.test(p)){say('lockMsg','4–8 digit PIN daalo.',false);return}
 try{const ok=window.DeepApp.setAppLock(p);if(ok){$('lockPin').value='';say('lockMsg','App lock ON — agla open PIN ya fingerprint/screen lock maangega.',true);}else say('lockMsg','PIN set nahi hua (4–8 digits).',false);renderLockUi();}catch(e){say('lockMsg','Lock fail: '+e,false)}
};
if($('lockClear'))$('lockClear').onclick=()=>{
 if(!nativeLockCap()){say('lockMsg','Native APK 0.38.0+ chahiye.',false);return}
 const p=($('lockPin').value||'').trim();
 if(!p){say('lockMsg','Pehle current PIN daalo, phir Remove dabao.',false);return}
 try{const ok=window.DeepApp.clearAppLock(p);if(ok){$('lockPin').value='';say('lockMsg','App lock hata diya.',true);}else say('lockMsg','PIN galat hai — lock nahi hata.',false);renderLockUi();}catch(e){say('lockMsg','Remove fail: '+e,false)}
};
try{renderLockUi();}catch(e){}
function phBrainRender(j){
 const b=(j&&(j.brain||j))||{},s=b.settings||{},info=$('phBrainInfo');
 const set=(id,v)=>{const e=$(id);if(e&&document.activeElement!==e)e.value=v};
 set('phBrMode',s.mode||'auto');set('phBrModel',s.complex_model||'deepseek-v4.1-flash');set('phBrCap',s.strong_max_calls??3);
 set('phBrUrl',s.offline_url||'');set('phBrOffModel',s.offline_model||'');
 if($('phBrMulti'))$('phBrMulti').checked=s.multi_agent!==false;if($('phBrVerify'))$('phBrVerify').checked=s.verifier!==false;
 if(info)info.textContent='Strong: '+(b.strong_available?b.strong_model:'key nahi')+' · Free: '+((b.free_available||[]).join(', ')||'none')+' · Offline: '+(b.offline_model||'—')+' · '+(s.multi_agent!==false?'Multi-agent ON':'single');
}
async function phBrainAction(payload,label){
 try{const j=await api('/api/brain',{method:'POST',body:JSON.stringify(payload)}); if(j&&j.brain)phBrainRender(j); return j}catch(e){say('phBrMsg','Brain '+(label||'action')+' fail: '+(e.message||e),false);return null}
}
if($('phBrSave')){
 (async()=>{try{const j=await api('/api/brain');phBrainRender(j);}catch(e){if($('phBrainInfo'))$('phBrainInfo').textContent='PC brain load nahi hua — PC connected ho to refresh karo.'}})();
 $('phBrSave').onclick=async()=>{const j=await phBrainAction({action:'save',mode:$('phBrMode').value,complex_model:$('phBrModel').value,strong_max_calls:Number($('phBrCap').value||3),max_subagents:2,multi_agent:$('phBrMulti').checked,verifier:$('phBrVerify').checked,offline_url:$('phBrUrl').value,offline_model:$('phBrOffModel').value},'save');if(j)say('phBrMsg',j.message||'Brain saved',!!j.ok)};
 $('phBrTest').onclick=async()=>{const j=await phBrainAction({action:'test_offline'},'test');if(j)say('phBrMsg',j.message||'Offline test',!!(j.test&&j.test.ok))};
 $('phBrRun').onclick=async()=>{const goal=($('phBrGoal').value||'').trim();if(!goal){say('phBrMsg','Goal likho.',false);return}const out=$('phBrOut');if(out){out.style.display='block';out.textContent='⏳ Verified team chal rahi hai… (Supervisor → Workers → Critic)'}say('phBrMsg','Team chal rahi hai…',true);
  const j=await phBrainAction({action:'run',goal},'team');if(!j){if(out)out.textContent='Fail';return}const res=j.result||{};const v=res.verification||{};let txt='';
  if(res.ok){txt=(res.final||'')+'\n\n— '+(res.subtasks||[]).length+' subtask(s) · strong calls: '+(res.strong_calls||0)+' · verifier: '+(v.checked?(v.verified?'verified ✓':'issues: '+(v.issues||[]).join('; ')):'off');if(res.plan)txt+='\nPlan: '+res.plan}else txt=(j.error||res.error||'Team task fail');
  if(out){out.style.display='block';out.textContent=txt}say('phBrMsg',res.ok?('Team complete · '+(v.verified?'verified ✓':(v.checked?'critic issues':'verifier off'))):'Team fail',!!res.ok);
 };
}
if($('offlineModeBtn')){
 if(window.DeepApp&&window.DeepApp.openOfflineMode){$('offlineModeBtn').style.display='inline-flex';$('offlineModeBtn').onclick=()=>{try{const ok=window.DeepApp.openOfflineMode();if(!ok)say('offlineMsg','Offline mode open nahi hua.',false);}catch(e){say('offlineMsg','Offline mode fail: '+e,false)}};}
 else{$('offlineMsg').textContent='Offline Mode ke liye native APK 0.38.0+ chahiye.';}
}
if($('fileUpload'))$('fileUpload').onclick=async()=>{
 const f=$('fileInput')&&$('fileInput').files[0];
 if(!f){say('fileMsg','Pehle file select karo.',false);return}
 if(f.size>8000000){say('fileMsg','File 8 MB se badi hai — chhoti file bhejo.',false);return}
 say('fileMsg','Upload ho raha hai… '+fmtSize(f.size),true);
 try{
  const b64=await new Promise((res,rej)=>{const r=new FileReader();r.onload=()=>{const s=String(r.result||'');res(s.slice(s.indexOf(',')+1))};r.onerror=()=>rej(new Error('read failed'));r.readAsDataURL(f)});
  const j=await api('/api/files/upload',{method:'POST',body:JSON.stringify({name:f.name,data_b64:b64})});
  say('fileMsg','Saved: '+j.file.name+' ('+fmtSize(j.file.size)+') — laptop ke Downloads\\DeepPhone me.',true);
  $('fileInput').value='';loadFiles();
 }catch(e){if(!(e&&e.unauthorized))say('fileMsg','Upload failed: '+(e.message||e),false)}
};
if($('fileRefresh'))$('fileRefresh').onclick=()=>{pfLastSync=0;loadFiles();try{nativeSyncNow(true)}catch(e){}};
function setVoiceUi(){
 const b=$('voiceBtn');if(!b)return;
 const native=window.DeepApp&&window.DeepApp.startVoice;
 const SR=window.SpeechRecognition||window.webkitSpeechRecognition;
 if(native){b.style.display='inline-flex';b.onclick=()=>{voiceFor='cmd';say('cmdmsg','Sun raha hoon… bolo.',true);try{window.DeepApp.startVoice()}catch(e){say('cmdmsg','Mic start nahi hua: '+e,false)}};window.__voiceResult=function(text,err){text=String(text||'').trim();if(!text){say(voiceFor==='agent'?'agentMsg':'cmdmsg',String(err||'Voice cancel ho gaya — phir tap karo.'),false);voiceFor='cmd';return}if(voiceFor==='agent'){voiceFor='cmd';say('agentMsg','Suna: '+text,true);$('agentGoal').value=text;agentRunTask();return}say('cmdmsg','Suna: '+text,true);$('cmd').value=text;sendCmd(text)};return}
 if(SR){b.style.display='inline-flex';let rec=null,active=false,finalText='';
  const start=()=>{try{rec=new SR();rec.lang='en-IN';rec.interimResults=true;rec.continuous=false;rec.maxAlternatives=1;finalText='';
   rec.onresult=(ev)=>{let interim='';finalText='';for(let i=ev.resultIndex;i<ev.results.length;i++){const t=ev.results[i][0].transcript;if(ev.results[i].isFinal)finalText+=t;else interim+=t}$('cmd').value=(finalText||interim).trim();};
   rec.onerror=(ev)=>{active=false;b.textContent='\uD83C\uDFA4 Bol';say('cmdmsg','Voice error: '+(ev.error||'unknown')+' — HTTPS remote link ya keyboard mic try karo.',false)};
   rec.onend=()=>{active=false;b.textContent='\uD83C\uDFA4 Bol';const t=(finalText||'').trim();if(t){say('cmdmsg','Suna: '+t,true);sendCmd(t)}};
   active=true;b.textContent='Ruko';rec.start();
  }catch(e){active=false;b.textContent='\uD83C\uDFA4 Bol';say('cmdmsg','Voice start nahi hua: '+e,false)}};
  b.onclick=()=>{if(active&&rec){try{rec.stop()}catch(e){}}else start()};return}
 b.style.display='none';
}
if($('send'))$('send').onclick=()=>sendCmd($('cmd').value);
if($('cmd'))$('cmd').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();sendCmd($('cmd').value)}});
document.querySelectorAll('.chip').forEach(b=>b.onclick=()=>{$('cmd').value=b.dataset.cmd||'';sendCmd($('cmd').value)});
if($('pause'))$('pause').onclick=async()=>{const p=$('pause').dataset.paused==='1';try{await api('/api/pause',{method:'POST',body:JSON.stringify({paused:!p})});refresh()}catch(e){if(!(e&&e.unauthorized))say('cmdmsg','Pause failed',false)}};
if($('report'))$('report').onclick=async()=>{try{const r=await api('/api/report');$('reporttext').textContent=r.report||'';$('reportbox').style.display='block'}catch(e){if(!(e&&e.unauthorized))say('cmdmsg','Report failed',false)}};
if($('pairBtn'))$('pairBtn').onclick=()=>{
 const raw=$('pairInput').value.trim(),p=parsePair(raw);
 if(!p){say('pairMsg','Link sahi nahi lag raha. Example: http://192.168.1.5:47830/?token=... ya sirf token.',false);return}
 if(p.base&&p.base!==baseUrl()){location.href=p.base+'?token='+encodeURIComponent(p.token);return}
 saveToken(p.token);$('pairInput').value='';say('pairMsg','Paired! Deep se connect ho raha hai…',true);lastNoteTs=0;notesInit=false;refresh();
};
if($('pairInput'))$('pairInput').addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();$('pairBtn').click()}});
if($('notifBtn')){
 if(!('Notification' in window)){$('notifBtn').style.display='none'}
 else if(Notification.permission==='granted'){$('notifBtn').style.display='none'}
 else{$('notifBtn').style.display='inline-flex';$('notifBtn').onclick=async()=>{try{const p=await Notification.requestPermission();if(p==='granted')$('notifBtn').style.display='none'}catch(e){}}}
}
if($('changeLink'))$('changeLink').onclick=()=>{
 if(isNative&&window.DeepApp&&window.DeepApp.repair){window.DeepApp.repair();return}
 saveToken('');say('pairMsg','Pairing hata di — naya QR/link se pair karo.',true);showPair('Pairing hata di — naya QR/link se pair karo.');
};
function showInstall(){
 if(standalone||isNative)return;
 const bar=$('installBar'),txt=$('installText'),ib=$('installBtn'),ab=$('apkBtn');
 if(!bar)return;bar.style.display='flex';
 const hasApk=!!(ping&&ping.apk);
 if(ab)ab.style.display=hasApk?'inline-flex':'none';
 if(deferredPrompt){if(txt)txt.textContent='Deep app install karo — home screen se ek tap me khulega.';if(ib)ib.style.display='inline-flex';return}
 if(/android/i.test(navigator.userAgent)){if(txt)txt.textContent=hasApk?'Android app (APK) download karo — standalone app, voice + share-to-Deep ke saath. Ya Chrome menu ⋮ → Add to Home screen.':'Chrome menu ⋮ → Add to Home screen (app icon ban jayega).';if(ib)ib.style.display='none'}
 else{if(txt)txt.textContent='iPhone: Share → Add to Home Screen se Deep app icon banao.';if(ib)ib.style.display='none'}
}
window.addEventListener('beforeinstallprompt',e=>{e.preventDefault();deferredPrompt=e;showInstall()});
window.addEventListener('appinstalled',()=>{deferredPrompt=null;const bar=$('installBar');if(bar)bar.style.display='none'});
if($('installBtn'))$('installBtn').onclick=async()=>{if(!deferredPrompt)return;try{deferredPrompt.prompt();await deferredPrompt.userChoice}catch(e){}deferredPrompt=null;$('installBtn').style.display='none'};
// ---- 0.26.0: Android phone agent (native AccessibilityService runner) ----
function agentNative(){return !!(isNative&&window.DeepApp&&window.DeepApp.agentStatus)}
function agentSt(){try{return JSON.parse(window.DeepApp.agentStatus())||{}}catch(e){return {}}}
function agentPill(id,ok,txtOk,txtNo){const el=$(id);if(!el)return;el.textContent=ok?txtOk:txtNo;el.className='pill '+(ok?'done':'warn')}
function renderAgent(){
 const na=agentNative();const need=$('agentNeedApp');if(need)need.style.display=na?'none':'block';
 const runRow=$('agentRunRow');if(runRow)runRow.style.display=na?'flex':'none';
 const setup=$('agentSetup');if(setup)setup.style.display=na?'block':'none';
 if(!na)return;
 const a=agentSt();
 agentPill('agentA11yPill',!!a.a11y,'Accessibility: ON','Accessibility: OFF');
 agentPill('agentOverlayPill',!!a.overlay,'Bubble overlay: allowed','Bubble overlay: not allowed');
 agentPill('agentNotifPill',!!a.notif,'Notifications: ON','Notifications: OFF');
 agentPill('agentBatteryPill',!!a.battery,'Battery: unrestricted','Battery: restricted');
 const sst=a.stream||{};const psp=$('psPhonePill');if(psp){const on=!!sst.streaming;psp.textContent=on?('PC live watch: ON · '+((sst.frames||0))+' frames'+(sst.error?(' · '+sst.error):'')):('PC live watch: OFF'+(sst.error?(' · '+sst.error):''));psp.className='pill '+(on?'done':'')}
 const st=$('agentState');if(st){st.textContent=a.state||'idle';st.className='pill '+(['thinking','acting','confirm'].includes(a.state)?'warn':(a.state==='error'?'err':(a.state==='done'?'done':'')))}
 const mp=$('agentMirrorPill');if(mp){const on=!!a.mirror||!!(a.stream&&a.stream.streaming);mp.textContent=on?'Task mirror: LIVE':'Task mirror: auto';mp.className='pill '+(on?'done':'')}
 if($('agentSteps'))$('agentSteps').textContent=a.goal?('"'+a.goal+'" - step '+(a.steps||0)+((a.fast||a.mirror)?(' - '+(a.fast?'FAST ':'')+(a.mirror?'LIVE MIRROR':'')):'')):'';
 if($('agentConfirmBox'))$('agentConfirmBox').style.display=a.confirm?'flex':'none';
 const rzb=$('agentResumeBox');if(rzb){const rz=a.resumable,show=!!rz&&!a.running&&!a.confirm;rzb.style.display=show?'block':'none';if(show&&$('agentResumeText'))$('agentResumeText').textContent='?'+(rz.goal||'')+'? ? step '+(rz.steps||0)+(rz.age_s?' ? '+Math.max(1,Math.round((rz.age_s||0)/60))+' min pehle':'')+' ? yahin se continue hoga.';}
 const runBtn=$('agentRun');if(runBtn)runBtn.disabled=!!a.running&&!a.confirm;
 const lg=Array.isArray(a.log)?a.log:[];
 const txt=lg.map(x=>'• '+(x&&x.text?x.text:x)).join('\n');
 if($('agentLog')){$('agentLog').style.display=txt?'block':'none';$('agentLog').textContent=txt}
 const hs=Array.isArray(a.history)?a.history:[];
 const hb=$('agentHistory');
 if(hb){
  if(!hs.length){hb.innerHTML='<span class="muted">Abhi koi task nahi chala.</span>'}
  else{hb.innerHTML=hs.map(h=>{const stt=String((h&&h.state)||'');const cls=stt==='done'?'done':(stt==='error'?'err':'warn');return '<div class="hrow"><span class="pill '+cls+'">'+esc(stt)+'</span><span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'+esc((h&&h.goal)||'')+'</span><button class="goalchip" data-goal="'+esc((h&&h.goal)||'')+'">&#9654; Run</button></div>'}).join('')}
 }
}
function agentRunTask(){
 if(!agentNative()){say('agentMsg','Ye native app me available hai — APK update karo.',false);return}
 const g=($('agentGoal')?$('agentGoal').value:'').trim();if(!g){say('agentMsg','Kya karwana hai? Jaise: Instagram kholo, reels chalao 10 baar…',false);return}
 try{const r=JSON.parse(window.DeepApp.agentRun(g)||'{}');say('agentMsg',r.msg||(r.ok?'Task start ho gaya.':'Start nahi hua.'),!!r.ok);if(r.ok)renderAgent()}catch(e){say('agentMsg','Run fail: '+e,false)}
}
function initAgent(){
 const bind=(id,fn)=>{const b=$(id);if(b)b.onclick=fn};
 bind('agentA11yBtn',()=>{try{window.DeepApp.openAccessibilitySettings()}catch(e){say('agentMsg','Settings nahi khula: '+e,false)}});
 bind('agentOverlayBtn',()=>{try{window.DeepApp.openOverlaySettings()}catch(e){say('agentMsg','Settings nahi khula: '+e,false)}});
 bind('agentNotifBtn',()=>{try{window.DeepApp.requestNotifications()}catch(e){say('agentMsg','Permission fail: '+e,false)}});
 bind('agentBatteryBtn',()=>{try{window.DeepApp.openBatterySettings()}catch(e){say('agentMsg','Battery settings nahi khuli: '+e,false)}});
 bind('agentBubbleOn',()=>{try{const r=JSON.parse(window.DeepApp.bubbleOn()||'{}');say('agentMsg',r.msg||(r.ok?'Bubble ON — kahin bhi bubble tap karke bolo.':'Bubble ON nahi hua.'),!!r.ok);renderAgent()}catch(e){say('agentMsg','Bubble error: '+e,false)}});
 bind('agentBubbleOff',()=>{try{window.DeepApp.bubbleOff();say('agentMsg','Bubble band.',true);renderAgent()}catch(e){}});
 bind('psPhoneOn',()=>{try{const r=JSON.parse(window.DeepApp.screenStreamOn()||'{}');say('agentMsg',r.msg||(r.ok?'Phone screen PC par live ja rahi hai.':'Stream start nahi hua.'),!!r.ok);renderAgent()}catch(e){say('agentMsg','Stream fail: '+e,false)}});
 bind('psPhoneOff',()=>{try{window.DeepApp.screenStreamOff();say('agentMsg','Phone screen stream band.',true);renderAgent()}catch(e){}});
 bind('agentRun',()=>agentRunTask());
 bind('agentStop',()=>{try{const r=JSON.parse(window.DeepApp.agentStop()||'{}');say('agentMsg',r.msg||'Stopped.',r.ok!==false);renderAgent()}catch(e){say('agentMsg','Stop fail: '+e,false)}});
 bind('agentConfirm',()=>{try{window.DeepApp.agentConfirm();say('agentMsg','Confirm — chal raha hoon…',true);renderAgent()}catch(e){}});
 bind('agentCancel',()=>{try{window.DeepApp.agentCancel();say('agentMsg','Cancel kar diya.',true);renderAgent()}catch(e){}});
 bind('agentResumeBtn',()=>{try{const r=JSON.parse(window.DeepApp.agentResume()||'{}');say('agentMsg',r.msg||(r.ok?'Resume ho gaya.':'Resume nahi hua.'),!!r.ok);renderAgent()}catch(e){say('agentMsg','Resume fail: '+e,false)}});
 bind('agentDiscardBtn',()=>{try{const r=JSON.parse(window.DeepApp.agentDiscard()||'{}');say('agentMsg',r.msg||'Discard kar diya.',true);renderAgent()}catch(e){say('agentMsg','Discard fail: '+e,false)}});
 bind('agentVoice',()=>{voiceFor='agent';try{window.DeepApp.startVoice();say('agentMsg','Sun raha hoon… bolo.',true)}catch(e){voiceFor='cmd';say('agentMsg','Mic start nahi hua: '+e,false)}});
 const gi=$('agentGoal');if(gi)gi.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();agentRunTask()}});
 const bindChips=(id)=>{const box=$(id);if(!box)return;box.addEventListener('click',e=>{const b=e.target&&e.target.closest?e.target.closest('button[data-goal]'):null;if(!b)return;const gl=b.getAttribute('data-goal')||'';if(!gl)return;if($('agentGoal'))$('agentGoal').value=gl;agentRunTask()})};
 bindChips('agentChips');bindChips('agentHistory');
 renderAgent();setInterval(()=>{if(PANE==='agent')renderAgent()},1200);
}
(async function boot(){
 setPane(PANE);
 try{const r=await fetch('/api/ping',{cache:'no-store'});if(r.ok)ping=await r.json()}catch(e){}
 showInstall();setVoiceUi();try{initAgent()}catch(e){}
 if(isNative){if($('status'))$('status').textContent='app';try{refreshNativeFileState();nativeSyncNow(false);setInterval(function(){if(!document.hidden)nativeSyncNow(false)},7000);}catch(e){}}
 if(!tok){showPair(ping?'Paired nahi ho — dashboard ka QR scan karo ya pairing link paste karo.':'Deep PC se connection nahi mil raha — same Wi-Fi check karo. Phir bhi pair karna hai to link paste karo.');}
 else refresh();
 if('serviceWorker' in navigator){try{await navigator.serviceWorker.register('/sw.js')}catch(e){}}
 setInterval(refresh,3000);
 document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
 window.addEventListener('online',refresh);
})();
})();
</script></body></html>
"""

_MANIFEST_DICT: dict = {
    "id": "/", "name": "Deep Phone — Deepanshu's AI agent", "short_name": "Deep",
    "description": "Deepanshu Sharma's personal AI agent on your phone: commands, live tasks, approvals, reports.",
    "start_url": "/?source=pwa", "scope": "/", "display": "standalone",
    "display_override": ["standalone", "minimal-ui"], "orientation": "portrait",
    "background_color": "#0b1220", "theme_color": "#0f1729",
    "categories": ["productivity", "utilities"],
    "icons": [{"src": "/pwa-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
              {"src": "/pwa-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
              {"src": "/pwa-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
    "shortcuts": [{"name": "New command", "short_name": "Command", "url": "/shortcut?action=command",
                   "icons": [{"src": "/pwa-192.png", "sizes": "192x192", "type": "image/png"}]},
                  {"name": "Remote screen", "short_name": "Screen", "url": "/shortcut?tab=screen",
                   "icons": [{"src": "/pwa-192.png", "sizes": "192x192", "type": "image/png"}]}],
    "share_target": {"action": "/share", "method": "GET", "enctype": "application/x-www-form-urlencoded",
                     "params": {"title": "title", "text": "text", "url": "url"}},
}
_MANIFEST = json.dumps(_MANIFEST_DICT, ensure_ascii=False)

_SW = r"""// Deep Phone service worker: cached app shell for offline viewing; APIs always go to the PC.
const C = 'deep-phone-v9';
const SHELL = ['/', '/manifest.webmanifest', '/pwa-192.png', '/pwa-512.png', '/apple-touch-icon.png', '/icon.svg'];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(C).then(c => c.addAll(SHELL)).catch(() => {}).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== C).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin !== location.origin) return;
  if (u.pathname.startsWith('/api/')) {
    e.respondWith(fetch(req).catch(() => new Response(JSON.stringify({ok: false, error: 'Deep PC is offline'}),
      {status: 503, headers: {'Content-Type': 'application/json'}})));
    return;
  }
  if (req.mode === 'navigate') {
    e.respondWith(fetch(req).then(r => {
      const cp = r.clone();
      caches.open(C).then(c => c.put('/', cp)).catch(() => {});
      return r;
    }).catch(() => caches.match('/').then(r => r || caches.match(req))));
    return;
  }
  e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(r => {
    if (r && r.ok) { const cp = r.clone(); caches.open(C).then(c => c.put(req, cp)).catch(() => {}); }
    return r;
  })));
});
"""

_ICON = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#4F46E5"/>
<circle cx="32" cy="32" r="15" fill="#fff"/><circle cx="32" cy="32" r="7" fill="#4F46E5"/></svg>"""

_OFFLINE_HTML = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Deep Phone — offline</title><style>body{background:#0b1220;color:#e5e7eb;font:16px/1.5 system-ui,sans-serif;padding:28px}card{display:block;background:#111a2e;border:1px solid #22304d;border-radius:16px;padding:18px;max-width:520px;margin:auto}</style></head>
<body><card><h2>Deep Phone offline</h2><p>Deep PC se connection nahi mil raha. PC par Deep chalu ho aur phone same Wi-Fi par ho — phir retry karo.</p>
<p><a style="color:#a5b4fc" href="/">Retry</a></p></card></body></html>"""

_IMAGE_ROUTES = {
    "/pwa-192.png": ("pwa-192.png", "image/png"),
    "/pwa-512.png": ("pwa-512.png", "image/png"),
    "/apple-touch-icon.png": ("pwa-192.png", "image/png"),
    "/apple-touch-icon-precomposed.png": ("pwa-192.png", "image/png"),
}


class _Handler(BaseHTTPRequestHandler):
    server_version = "DeepPhone/2.0"

    def log_message(self, *a):
        pass

    def _client_ip(self) -> str:
        try:
            return str(self.client_address[0])
        except Exception:
            return "?"

    def _token_ok(self) -> bool:
        ip = self._client_ip()
        if auth_blocked(ip):  # 0.46.0: repeated bad tokens → temporary lockout (even a correct token waits it out)
            return False
        want = token()
        got = self.headers.get("X-Deep-Token", "") or (parse_qs(urlsplit(self.path).query).get("token") or [""])[0]
        if not (bool(want) and hmac.compare_digest(str(got), str(want))):
            record_auth_fail(ip)
            return False
        clear_auth_fails(ip)
        did = str(self.headers.get("X-Deep-Device") or "").strip()
        if did:  # 0.46.0: paired-device tracking + per-device revoke
            try:
                from . import devices as _dev
                if _dev.is_revoked(did):
                    return False
                _dev.touch(did, self.headers.get("X-Deep-Device-Name") or "", ip, throttle_s=15.0)
            except Exception as e:
                print(f"[phone] device touch failed: {str(e)[:80]}")
        return True

    def _send(self, code: int, body, ctype: str = "application/json; charset=utf-8", headers: dict | None = None,
              cache: str = "no-store"):
        if isinstance(body, (dict, list)):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        hdrs = {"Cache-Control": cache, "X-Content-Type-Options": "nosniff"}
        hdrs.update(headers or {})
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(data)
            except OSError:
                pass
        return code

    def do_HEAD(self):
        return self.do_GET()

    def _json_in(self, limit: int = 64_000) -> dict:
        try:
            n = min(int(limit), int(self.headers.get("Content-Length") or 0))
            raw = self.rfile.read(n) if n else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _drain_body(self) -> None:
        try:
            n = min(12_000_000, int(self.headers.get("Content-Length") or 0))
            if n > 0:
                self.rfile.read(n)
        except Exception:
            pass

    def do_GET(self):
        path = urlsplit(self.path).path
        if path in ("/", "/index.html", "/share", "/shortcut", "/offline"):
            return self._send(200, _PAGE, "text/html; charset=utf-8")
        if path == "/manifest.webmanifest":
            return self._send(200, _MANIFEST, "application/manifest+json; charset=utf-8")
        if path == "/sw.js":
            return self._send(200, _SW, "application/javascript; charset=utf-8")
        if path == "/icon.svg":
            return self._send(200, _ICON, "image/svg+xml", cache="public, max-age=86400")
        if path in _IMAGE_ROUTES:
            name, ctype = _IMAGE_ROUTES[path]
            try:
                return self._send(200, (ASSETS / name).read_bytes(), ctype, cache="public, max-age=86400")
            except OSError:
                return self._send(404, {"ok": False, "error": "icon not bundled"})
        if path == "/favicon.ico":
            try:
                return self._send(200, (ASSETS / "vani.ico").read_bytes(), "image/x-icon", cache="public, max-age=86400")
            except OSError:
                return self._send(204, b"", "image/x-icon")
        if path in ("/app.apk", "/deep-phone.apk"):
            apk = apk_path()
            if apk is None:
                return self._send(404, {"ok": False, "error": "DeepPhone.apk is not built yet"})
            return self._send(200, apk.read_bytes(), "application/vnd.android.package-archive",
                              headers={"Content-Disposition": 'attachment; filename="DeepPhone.apk"'}, cache="no-store")
        if path == "/api/ping":
            _m = apk_meta() if apk_path() is not None else {}
            return self._send(200, {"ok": True, "app": "Deep Phone", "version": PHONE_VERSION,
                                    "apk": apk_path() is not None,
                                    "apk_version": str(_m.get("versionName") or ""),
                                    "apk_code": str(_m.get("versionCode") or ""),
                                    "apk_sha256": str(_m.get("sha256") or "")[:16],
                                    "apk_size": int(_m.get("size") or 0),
                                    "agent": bool(features.on("android_agent"))})
        if path == "/api/phone/tts":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            qs = parse_qs(urlsplit(self.path).query)
            text = (qs.get("text") or [""])[0]
            if not str(text).strip():
                return self._send(400, {"ok": False, "error": "text chahiye"})
            try:
                wav = tts_wav(text)
            except ValueError as e:
                return self._send(400, {"ok": False, "error": str(e)[:160]})
            except Exception as e:
                return self._send(503, {"ok": False,
                                        "error": "PC voice abhi available nahi: " + (str(e)[:140] or type(e).__name__)})
            return self._send(200, wav, "audio/wav", headers={"X-Deep-Voice": "gemini"}, cache="no-store")
        if path == "/api/state":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            _STATE["last_poll"] = time.time()
            try:
                st = (_STATE.get("state") or _default_state)()
                if not isinstance(st, dict):
                    st = _default_state()
            except Exception as e:
                st = {"error": str(e)[:200]}
            st = dict(st)
            from . import trust
            st["paused"] = trust.paused()
            st["approvals"] = pending_approvals()
            st["notifications"] = recent_notes()
            st.setdefault("phone_version", PHONE_VERSION)
            try:
                from . import remote_desktop as _rd
                st["remote"] = _rd.status()
            except Exception:
                st["remote"] = {"enabled": False}
            try:
                from . import tunnel as _tun
                _ts = _tun.status()
                st["tunnel"] = {"state": _ts.get("state"), "url": _ts.get("url") or ""}
            except Exception:
                st["tunnel"] = {}
            try:
                from . import android_agent as _aa
                st["agent"] = _aa.status()
            except Exception:
                st["agent"] = {}
            st["screen_watch"] = screen_watch_status()
            st["update"] = update_status()
            return self._send(200, st)
        if path == "/api/phone/update-info":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            return self._send(200, {"ok": True, **latest_apk_info()})
        if path == "/api/phone/screen/frame.jpg":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            jpg, meta = screen_frame()
            if not jpg:
                return self._send(404, {"ok": False, "error": "no frame yet", **meta})
            return self._send(200, jpg, "image/jpeg",
                              headers={"X-Deep-Phone-Screen": json.dumps(meta, separators=(",", ":"))})
        if path == "/api/screen/frame.jpg":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            _STATE["last_poll"] = time.time()
            from . import remote_desktop as _rd
            qs = parse_qs(urlsplit(self.path).query)
            w = (qs.get("w") or ["1024"])[0]
            q = (qs.get("q") or ["55"])[0]
            try:
                jpeg, meta = _rd.frame_jpeg(max_width=w, quality=q)
            except PermissionError as e:
                return self._send(403, {"ok": False, "error": str(e)[:160]})
            except Exception as e:
                return self._send(500, {"ok": False,
                                        "error": f"Screen capture failed: {type(e).__name__}: {str(e)[:140]}"})
            return self._send(200, jpeg, "image/jpeg",
                              headers={"X-Deep-Screen": json.dumps(meta, separators=(",", ":")),
                                       "X-Deep-Screen-Private": "1" if meta.get("private") else "0"})
        if path == "/api/clipboard":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            from . import remote_desktop as _rd
            return self._send(200, {"ok": True, "text": _rd.clipboard_get()[:8000]})
        if path == "/api/files":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            try:
                folder = str(_files_dir())
            except OSError:
                folder = str(FILES_DIR)
            return self._send(200, {"ok": True, "files": _files_list(), "folder": folder})
        if path == "/api/files/download":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            name = (parse_qs(urlsplit(self.path).query).get("name") or [""])[0]
            got = read_file(name)
            if got is None:
                return self._send(404, {"ok": False, "error": "file not found"})
            data, safe = got
            ascii_name = re.sub(r"[^A-Za-z0-9._ ()-]+", "_", safe) or "file.bin"
            return self._send(200, data, "application/octet-stream",
                              headers={"Content-Disposition": f'attachment; filename="{ascii_name}"'})
        if path == "/api/brain":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            from . import brain as _brain
            return self._send(200, {"ok": True, **_brain.snapshot()})
        if path == "/api/agent/status":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            from . import android_agent as _aa
            return self._send(200, {"ok": True, **_aa.status()})
        if path == "/api/approvals":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            _STATE["last_poll"] = time.time()
            return self._send(200, {"ok": True, "pending": pending_approvals()})
        if path == "/api/report":
            if not self._token_ok():
                return self._send(401, {"ok": False, "error": "unauthorized"})
            try:
                from . import live
                text = live.session_report_md()
            except Exception as e:
                text = f"Report unavailable: {str(e)[:160]}"
            return self._send(200, {"ok": True, "report": text})
        return self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = urlsplit(self.path).path
        if not self._token_ok():
            self._drain_body()  # avoid TCP RST while the client is still sending the JSON body
            return self._send(401, {"ok": False, "error": "unauthorized"})
        _limit = (12_000_000 if path == "/api/files/upload" else
                  (4_000_000 if path == "/api/agent/step" else (1_500_000 if path == "/api/phone/screen" else 64_000)))
        data = self._json_in(_limit)
        if path == "/api/brain":
            from . import brain as _brain
            action = str(data.get("action") or "status").strip().lower()
            try:
                if action == "save":
                    fields = {}
                    for k in ("mode", "complex_model", "strong_max_calls", "multi_agent", "verifier", "max_subagents",
                              "offline_url", "offline_model"):
                        if k in data and data.get(k) is not None:
                            fields[k] = data.get(k)
                    cfg = _brain.save(fields)
                    return self._send(200, {"ok": True, "brain": _brain.snapshot(cfg), "message": "Brain settings saved."})
                if action == "test_offline":
                    res = _brain.ping_offline()
                    return self._send(200, {"ok": True, "test": res, "brain": _brain.snapshot(),
                                            "message": res.get("message") or res.get("error") or "Offline test."})
                if action == "run":
                    goal = str(data.get("goal") or "").strip()
                    if not goal:
                        raise ValueError("goal chahiye.")
                    res = _brain.run_team(goal, context=str(data.get("context") or ""))
                    return self._send(200, {"ok": bool(res.get("ok")), "result": res, "error": res.get("error", ""),
                                            "brain": _brain.snapshot()})
                if action == "status":
                    return self._send(200, {"ok": True, "brain": _brain.snapshot()})
                raise ValueError(f"Unknown brain action: {action}")
            except Exception as e:
                return self._send(400, {"ok": False, "error": str(e)[:220], "brain": _brain.snapshot()})
        if path == "/api/agent/status":
            from . import android_agent as _aa
            return self._send(200, {"ok": True, **(_aa.update_status(data) or _aa.status())})
        if path == "/api/agent/step":
            from . import android_agent as _aa
            if not features.on("android_agent"):
                return self._send(403, {"ok": False, "error": "Android agent feature off hai (Settings → Features → Android agent)."})
            fn = _AGENT_BRAIN.get("fn") or _aa.brain_step
            try:
                res = fn(data)
            except Exception as e:
                res = {"ok": False, "error": f"Agent brain failed: {type(e).__name__}: {str(e)[:120]}"}
            if not isinstance(res, dict):
                res = {"ok": False, "error": "Agent brain returned an invalid response."}
            _STATE["last_poll"] = time.time()
            try:
                acts = ", ".join(str(a.get("type") or "?") for a in (res.get("actions") or [])[:4] if isinstance(a, dict))
                _aa.note(f"step {res.get('step', data.get('step', 0))}: {res.get('planner', '?')} → "
                         f"{acts or ('done' if res.get('done') else 'no action')}{' (confirm)' if res.get('needs_confirm') else ''}")
            except Exception:
                pass
            return self._send(200 if res.get("ok", True) else 502, res)
        if path == "/api/phone/screen/poll":
            now = time.time()
            _STATE["last_poll"] = now
            dev = str(data.get("device") or "").strip()[:80]
            app_version = str(data.get("app_version") or "").strip()[:40]
            try:
                app_code = int(data.get("app_code") or 0)
            except (TypeError, ValueError):
                app_code = 0
            with _SCREEN["lock"]:
                _SCREEN["last_poll"] = now
                if dev:
                    _SCREEN["device"] = dev
                out = {"ok": True, "watch": bool(_SCREEN["watch"]), "open_seq": int(_SCREEN.get("open_seq") or 0),
                       "interval_ms": int(_SCREEN.get("interval_ms") or 1000), "width": int(_SCREEN.get("width") or 480),
                       "quality": int(_SCREEN.get("quality") or 50)}
            with _LOCK:
                _UPDATE["last_seen"] = now
                if dev:
                    _UPDATE["last_device"] = dev
                if app_code:
                    _UPDATE["last_code"] = app_code
                    _UPDATE["last_version"] = app_version
                push_active = now < float(_UPDATE.get("push_until") or 0.0)
                if push_active and app_code and _apk_code() and app_code >= _apk_code():
                    _UPDATE["push_until"] = 0.0  # already on this APK
                    push_active = False
            upd = update_payload_for(app_code, push_active)
            if upd:
                out["update"] = upd
            return self._send(200, out)
        if path == "/api/phone/screen":
            raw = str(data.get("jpeg_b64") or "")
            if raw.startswith("data:") and "," in raw:
                raw = raw.split(",", 1)[1]
            try:
                blob = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                return self._send(400, {"ok": False, "error": "invalid base64 frame"})
            if len(blob) < 100 or not blob.startswith(b"\xff\xd8"):
                return self._send(400, {"ok": False, "error": "not a JPEG frame"})
            if len(blob) > 900_000:
                return self._send(413, {"ok": False, "error": "frame too large"})
            now = time.time()
            _STATE["last_poll"] = now
            local_start = bool(data.get("local"))
            is_mirror = bool(data.get("mirror"))
            notify_mirror = False
            with _SCREEN["lock"]:
                if not _SCREEN["watch"]:
                    if local_start:  # phone-initiated (bubble voice / quick panel / Agent tab / task mirror) ? auto-enable watch
                        src = "phone_task" if is_mirror else "phone"
                        _SCREEN.update(watch=True, source=src, since=now, error="", streaming=False,
                                       frame=b"", seq=0, frames=0, last_frame=0.0,
                                       mirror=is_mirror, mirror_since=now if is_mirror else 0.0,
                                       open_seq=int(_SCREEN.get("open_seq") or 0) + 1)
                        notify_mirror = is_mirror
                    else:  # in-flight frame after PC stopped watching ? tell the phone to stop, don't store it
                        return self._send(200, {"ok": True, "watch": False, "seq": int(_SCREEN.get("seq") or 0),
                                                "interval_ms": int(_SCREEN.get("interval_ms") or 1000),
                                                "width": int(_SCREEN.get("width") or 480),
                                                "quality": int(_SCREEN.get("quality") or 50), "stopped": True,
                                                "source": str(_SCREEN.get("source") or ""), "mirror": False})
                if is_mirror and not _SCREEN.get("mirror"):
                    # 0.39.0: task mirror frame while watch was already on from a non-mirror source ? do not hijack
                    src_now = str(_SCREEN.get("source") or "")
                    if src_now in ("", "phone"):
                        _SCREEN.update(source="phone_task", mirror=True, mirror_since=now,
                                       open_seq=int(_SCREEN.get("open_seq") or 0) + 1)
                        notify_mirror = True
                _SCREEN["frame"] = blob
                _SCREEN["last_frame"] = now
                _SCREEN["last_poll"] = now
                _SCREEN["frames"] = int(_SCREEN.get("frames") or 0) + 1
                try:
                    _seq = int(data.get("seq") or 0)
                except (TypeError, ValueError):
                    _seq = 0
                _SCREEN["seq"] = _seq or _SCREEN["frames"]
                _SCREEN["streaming"] = True
                _SCREEN["error"] = ""
                dev = str(data.get("device") or "").strip()[:80]
                if dev:
                    _SCREEN["device"] = dev
                out = {"ok": True, "watch": True, "seq": _SCREEN["seq"],
                       "interval_ms": int(_SCREEN.get("interval_ms") or 1000),
                       "width": int(_SCREEN.get("width") or 480), "quality": int(_SCREEN.get("quality") or 50),
                       "source": str(_SCREEN.get("source") or ""), "mirror": bool(_SCREEN.get("mirror"))}
            if notify_mirror:
                cb = _STATE.get("on_mirror")
                if callable(cb):
                    try:
                        cb()
                    except Exception as e:
                        print(f"[phone] on_mirror callback: {type(e).__name__}: {str(e)[:120]}")
            return self._send(200, out)
        if path == "/api/phone/screen/state":
            now = time.time()
            _STATE["last_poll"] = now
            with _SCREEN["lock"]:
                _SCREEN["last_poll"] = now
                dev = str(data.get("device") or "").strip()[:80]
                if dev:
                    _SCREEN["device"] = dev
                if data.get("stop"):
                    _SCREEN.update(watch=False, streaming=False, error="", frame=b"", mirror=False,
                                   mirror_since=0.0, source="")
                else:
                    on = bool(data.get("streaming"))
                    _SCREEN["streaming"] = on
                    if on and data.get("local") and not _SCREEN["watch"]:
                        _SCREEN.update(watch=True, source="phone", since=now,
                                       open_seq=int(_SCREEN.get("open_seq") or 0) + 1)
                    if data.get("error"):
                        _SCREEN["error"] = str(data.get("error"))[:160]
            return self._send(200, {"ok": True, **screen_watch_status()})
        if path == "/api/phone/update/push":
            return self._send(200, {"ok": True, **push_update()})
        if path == "/api/clipboard":
            from . import remote_desktop as _rd
            text = str(data.get("text") or "")[:8000]
            ok = _rd.clipboard_set(text)
            return self._send(200 if ok else 500, {"ok": bool(ok), "chars": len(text),
                                                   "error": "" if ok else "clipboard busy"})
        if path == "/api/files/upload":
            raw = str(data.get("data_b64") or "")
            if "," in raw[:80] and raw.startswith("data:"):
                raw = raw.split(",", 1)[1]
            try:
                blob = base64.b64decode(raw, validate=True)
            except (binascii.Error, ValueError):
                return self._send(400, {"ok": False, "error": "invalid base64 data"})
            if not blob:
                return self._send(400, {"ok": False, "error": "empty file"})
            if len(blob) > MAX_UPLOAD_BYTES:
                return self._send(413, {"ok": False, "error": f"file too large (max {MAX_UPLOAD_BYTES // 1_000_000} MB)"})
            try:
                info = _files_save(str(data.get("name") or "file.bin"), blob)
            except OSError as e:
                return self._send(500, {"ok": False, "error": f"could not save: {type(e).__name__}: {str(e)[:80]}"})
            return self._send(200, {"ok": True, "file": info})
        if path == "/api/files/delete":
            name = str(data.get("name") or "")
            if delete_file(name):
                return self._send(200, {"ok": True})
            return self._send(404, {"ok": False, "error": "not found"})
        if path == "/api/remote/lock":
            from . import features as _features, remote_desktop as _rd
            if not _features.on("remote_desktop"):
                return self._send(403, {"ok": False, "error": "Remote desktop is off (Settings → Features → Remote desktop)."})
            ok = _rd.lock_screen()
            return self._send(200 if ok else 500, {"ok": bool(ok), "error": "" if ok else "lock failed"})
        if path == "/api/command":
            text = str(data.get("text") or "").strip()[:1000]
            if not text:
                return self._send(400, {"ok": False, "error": "empty command"})
            handler = _STATE.get("on_command")
            reply = "No command handler is connected."
            if handler is not None:
                try:
                    reply = str(handler(text) or "Sent.")
                except Exception as e:
                    reply = f"Command failed: {str(e)[:140]}"
            return self._send(200, {"ok": True, "reply": reply})
        if path == "/api/approve":
            pid, allow = str(data.get("id") or ""), bool(data.get("allow"))
            ok = resolve_approval(pid, allow)
            return self._send(200 if ok else 404, {"ok": ok})
        if path == "/api/remote/input":
            _STATE["last_poll"] = time.time()
            from . import remote_desktop as _rd
            kind = str(data.get("kind") or "").strip().lower()
            res = _rd.input_event(kind, {k: v for k, v in data.items() if k != "kind"})
            if res.get("ok"):
                return self._send(200, res)
            code = 403 if "off" in str(res.get("error", "")).lower() else 400
            return self._send(code, res)
        if path == "/api/pause":
            from . import trust
            if data.get("paused"):
                trust.pause("phone")
            else:
                trust.resume()
            return self._send(200, {"ok": True, "paused": trust.paused()})
        return self._send(404, {"ok": False, "error": "not found"})


def start(host: str | None = None, port: int | None = None, state=None, on_command=None, env=None,
          on_mirror=None) -> dict:
    """Start the phone app server (idempotent). Returns {url, host, port, token}. port=0 picks a free port.

    Default bind host is 0.0.0.0 so the QR/LAN link works from a phone on the same trusted Wi-Fi; set
    VANI_PHONE_HOST=127.0.0.1 (or pass host=) to keep it PC-only."""
    get = env if callable(env) else (env or os.environ).get
    with _LOCK:
        _AUTH_FAILS.clear()  # fresh server start → fresh lockout table (server restarts in tests get a clean slate)
        srv = _STATE.get("server")
        if srv is not None:
            return {"url": url(), "host": _STATE["host"], "port": _STATE["port"], "token": token(env)}
        h = (host if host is not None else ((get("VANI_PHONE_HOST") or "").strip() or DEFAULT_HOST))
        p = int(port if port is not None else int(get("VANI_PHONE_PORT") or 47830))
        if state is not None:
            _STATE["state"] = state
        if on_command is not None:
            _STATE["on_command"] = on_command
        _STATE["on_mirror"] = on_mirror if callable(on_mirror) else None  # 0.39.0: live task mirror started callback
        _STATE["token"] = token(env)
        srv = ThreadingHTTPServer((h, p), _Handler)
        srv.daemon_threads = True
        _STATE["server"], _STATE["host"], _STATE["port"] = srv, h, int(srv.server_address[1])
        _STATE["last_poll"] = 0.0
        _STATE["started"] = time.time()
        _DIAG_CACHE.update(at=0.0, data=None)
        threading.Thread(target=srv.serve_forever, daemon=True, name="deep-phone").start()
        return {"url": url(), "host": h, "port": _STATE["port"], "token": _STATE["token"]}


def stop() -> None:
    with _LOCK:
        srv = _STATE.get("server")
        _STATE["server"] = None
        _STATE["port"] = 0
        _STATE["started"] = 0.0
        _DIAG_CACHE.update(at=0.0, data=None)
        for p in list(_STATE["pending"].values()):
            p.event.set()  # release waiters; result stays None (no answer)
        _STATE["pending"].clear()
    if srv is not None:
        try:
            srv.shutdown()
            srv.server_close()
        except Exception:
            pass


def running() -> bool:
    return _STATE.get("server") is not None


def status_text() -> str:
    if not running():
        return "Phone Companion is off."
    u = url(with_token=True, lan=True)
    st = link_status(probe=False)
    where = f"LAN bound {st.get('host')}:{st.get('port')}" if st.get("lan_bound") else "localhost only"
    return (f"Phone Companion is on at {u} ({where}; token required: {token()[:4]}… – open the link with ?token=… on your "
            "phone or paste the token once). " + ("Approvals from phone are ON." if features.on("remote_approvals")
                                                  else "Remote approvals are off in Settings → Features."))


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    if action in ("status",):
        return status_text() if features.on("phone_companion") else "Phone Companion is off. Turn it on in Settings → Features."
    if action in ("link", "on"):
        if not features.on("phone_companion"):
            return "Phone Companion is off. Turn it on in Settings → Features."
        if not running():
            return "The phone server is not running yet. Restart Deep after enabling Phone Companion."
        return f"Phone link (same Wi-Fi, token-protected): {url(with_token=True, lan=True)}"
    if action == "off":
        stop()
        return "Phone Companion server stopped."
    if action == "rotate":
        if not running():
            return "Phone server is not running."
        rotate_token()
        return f"Naya phone pairing token ban gaya — purane phone ko dobara pair karna hoga. Link: {url(with_token=True, lan=True)}"
    if action in ("watch", "watch_on"):
        st = screen_watch_on(source="pc_voice")
        opened = _open_watch_viewer(st)
        msg = ("Theek hai — phone ki screen live dekh raha hoon (Live Dashboard → Phone tab"
               + (" khul gaya)." if opened else " me dikhega)."))
        if not st.get("listening"):
            msg += (" Phone se abhi signal nahi aaya — phone me Deep app 0.30.0+ update karke kholo "
                    "(paired + Accessibility ON + same Wi-Fi).")
        else:
            msg += " Phone se connect hote hi frames aane lagenge."
        msg += " Band karne ke liye bolo: 'phone ki screen dekhna band karo'."
        return msg
    if action in ("watch_off", "watch_stop"):
        screen_watch_off()
        return "Phone screen dekhna band kar diya."
    if action in ("watch_status",):
        st = screen_watch_status()
        if st["watch"]:
            if st["fresh"]:
                return (f"Phone screen live aa rahi hai — {st['frames']} frames, last frame "
                        f"{st['age_ms'] / 1000:.1f}s pehle, source {st['source'] or 'pc'}.")
            if st["listening"]:
                return ("Phone screen watch ON hai, par frames abhi nahi aa rahe — phone me Accessibility ON, "
                        "Deep app 0.30.0+ aur screen on check karo.")
            return ("Phone screen watch ON hai, par phone connected nahi hai — phone me Deep app 0.30.0+ kholo "
                    "(paired + Accessibility ON).")
        return "Phone screen watch OFF hai. Bolo 'phone ki screen dekhta raho' to shuru karun."
    return "I don't know that phone command."
