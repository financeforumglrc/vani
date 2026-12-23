"""Android on-device agent brain (0.26.0): turns phone observations into safe actions.

Flow: the native Android app (AccessibilityService runner) captures the current screen (UI tree + screenshot)
and posts it to ``POST /api/agent/step`` on the phone server → :func:`brain_step` decides the next actions → the
phone executes them and posts the next observation. Two planners:

* **Rule planner (zero LLM, instant):** Hinglish/English commands for everyday tasks — open app, back/home,
  scroll / reels (N times or a duration), tap a visible label, type text, read the screen, wait.
* **LLM planner (vision + UI tree):** for open-ended tasks. Uses Deep's configured provider chain
  (vision-capable models are tried first when a screenshot is attached) and falls back cleanly. Images stay in
  memory only and are never logged or saved.

Guardrails: banking / UPI / password-manager packages are hard-blocked; actions that tap send / post / delete /
pay / call / submit need an explicit confirmation on the phone (the phone asks; saying "haan" or repeating the
same command confirms). Passwords and OTP fields are never typed into (the native service refuses as well).
"""
from __future__ import annotations

import collections
import json
import os
import re
import threading
import time
import uuid

from urllib.parse import quote_plus

from . import features, providers

FEATURE_ID = "android_agent"
# 0.37.1: no step-count cap and no time cap — the phone task runs until complete or the user presses Stop.
MAX_ACTIONS = 6
MAX_IMG_B64 = 3_000_000  # ~2.2 MB JPEG, memory only
MAX_GOAL = 500
MAX_SESSIONS = 60
SESSION_TTL = 24 * 60 * 60.0

# ----- guardrails: packages the agent never operates (banking / UPI / password managers / authenticators) -----
BLOCKED_PACKAGES: dict[str, str] = {
    "net.one97.paytm": "Paytm", "com.phonepe.app": "PhonePe", "com.google.android.apps.nbu.paisa.user": "Google Pay",
    "in.org.npci.upi": "BHIM UPI", "com.sbi.lotusintouch": "SBI YONO", "com.sbi.yono": "SBI YONO",
    "com.snapwork.hdfc": "HDFC Bank", "com.csam.icici.bank.imobile": "ICICI iMobile", "com.axis.mobile": "Axis Bank",
    "com.kotak.mob": "Kotak Bank", "com.bob.retail": "Bank of Baroda", "com.pnb.mobilebanking": "PNB",
    "com.onepassword.android": "1Password", "com.lastpass.ilock": "LastPass", "com.x8bit.bitwarden": "Bitwarden",
    "com.keepersecurity.passwordmanager": "Keeper", "com.dashlane": "Dashlane",
    "com.google.android.apps.authenticator2": "Authenticator", "com.microsoft.authenticator": "Authenticator",
    "com.azure.authenticator": "Authenticator", "com.authy.authy": "Authy",
}
PAYMENT_WORDS = ("pay", "payment", "upi", "pin", "otp", "cvv", "card number", "bank", "balance", "transfer")
RISKY_BUTTON_RE = re.compile(
    r"(?i)(?:^|[^a-z])(send|bhej(?:o|do|na|de)?|post|publish|share|comment|reply|delete|remove|uninstall|call|dial|"
    r"pay|buy|order|book|submit|apply|install|follow|unfollow|block|logout|log out|clear|erase|format|confirm|"
    r"checkout|transfer|place order)(?:[^a-z]|$)")
RISKY_GOAL_RE = re.compile(
    r"(?i)(send|bhej|post|publish|comment|delete|hata|remove|uninstall|call|dial|pay|buy|order|book|submit|"
    r"install|follow|unfollow|block|logout|checkout|transfer)")

APP_ALIASES: dict[str, tuple[str, ...]] = {
    "instagram": ("com.instagram.android",), "insta": ("com.instagram.android",), "reels": ("com.instagram.android",),
    "whatsapp": ("com.whatsapp", "com.whatsapp.w4b"), "youtube": ("com.google.android.youtube",),
    "shorts": ("com.google.android.youtube",), "chrome": ("com.android.chrome", "com.chrome.beta"),
    "browser": ("com.android.chrome",), "settings": ("com.android.settings",), "camera": ("com.android.camera2", "com.google.android.GoogleCamera", "com.samsung.android.camera"),
    "gallery": ("com.google.android.apps.photos", "com.sec.android.gallery3d", "com.miui.gallery", "com.coloros.gallery3d"),
    "photos": ("com.google.android.apps.photos",), "spotify": ("com.spotify.music",),
    "telegram": ("org.telegram.messenger",), "gmail": ("com.google.android.gm",), "maps": ("com.google.android.apps.maps",),
    "play store": ("com.android.vending",), "playstore": ("com.android.vending",), "clock": ("com.google.android.deskclock", "com.android.deskclock", "com.sec.android.app.clockpackage"),
    "calculator": ("com.google.android.calculator", "com.android.calculator2", "com.miui.calculator"),
    "files": ("com.google.android.documentsui", "com.android.documentsui", "com.mi.android.globalFileexplorer"),
    "phone": ("com.google.android.dialer", "com.android.dialer", "com.samsung.android.dialer"), "dialer": ("com.google.android.dialer", "com.android.dialer"),
    "messages": ("com.google.android.apps.messaging", "com.samsung.android.messaging", "com.android.mms"),
    "sms": ("com.google.android.apps.messaging", "com.android.mms"), "facebook": ("com.facebook.katana",),
    "snapchat": ("com.snapchat.android",), "twitter": ("com.twitter.android",), "x": ("com.twitter.android",),
    "linkedin": ("com.linkedin.android",), "flipkart": ("com.flipkart.android",), "amazon": ("in.amazon.mShop.android.shopping", "com.amazon.mShop.android.shopping"),
    "netflix": ("com.netflix.mediaclient",), "zoom": ("us.zoom.videomeetings",), "meet": ("com.google.android.apps.meetings", "com.google.android.apps.tachyon"),
    "truecaller": ("com.truecaller",), "paytm": ("net.one97.paytm",), "phonepe": ("com.phonepe.app",),
}
APP_STRIP_WORDS = ("please", "zara", "deep", "app", "application", "android", "phone", "mera", "meri", "the", "my", "ko", "mein", "me")
KEY_RE = re.compile(r"^(?:go\s+)?(?:back|wapas|home|home\s+screen|recents?|recent\s+apps?|notifications?|notification\s+panel)"
                    r"(?:\s+(?:karo|jao|chalo|par\s+jao|pe\s+jao|jaisa))?$", re.I)
READ_RE = re.compile(r"(?i)(screen\s+(?:padho|padh|batao|dikhao|summarize|read|summary)|read\s+(?:the\s+)?screen|"
                     r"what(?:'s|\s+is)\s+on\s+(?:the\s+)?screen|kya\s+dikh\s+raha|screen\s+par\s+kya)")
GAME_INTENT_RE = re.compile(r"(?i)\b(game|games|gameplay|clash\s*royale|clash\s*royal|clash\s*of\s*clans|coc|bgmi|free\s*fire|subway\s*surfers?)\b")
GAME_PLAY_RE = re.compile(r"(?i)(?:\bplay\b|auto\s*play|autoplay|auto-play|\bkhel\w*|khelna|shuru\s+se|\bstart\b|chalu\s+karo)")
VISION_HINTS = ("vl", "vision", "gemini", "gpt-4o", "gpt-5", "omni", "pixtral", "llava", "qwen-vl", "qwen2-vl",
                "qwen2.5-vl", "grok-2-vision", "grok-4", "claude", "internvl", "minicpm-v")

_LOCK = threading.RLock()
_SESSIONS: dict[str, dict] = {}
_CLIENTS: dict[tuple, object] = {}
_DEVICE: dict = {"state": "idle", "goal": "", "steps": 0, "session": "", "updated": 0.0, "device": {}, "log": [],
                 "planner": "", "last_say": "", "confirm": False}
_ACTIVITY: collections.deque = collections.deque(maxlen=16)

SYSTEM_PROMPT = """You are Deep, an Android phone-control agent. You see the phone's accessibility UI tree (and
sometimes a screenshot) and must complete the user's task on the phone one small step at a time.
Reply with ONLY one JSON object (no markdown, no code fence):
{"say":"<short Hinglish line>","actions":[...],"needs_confirm":false,"confirm_text":"","done":false}
Allowed actions:
{"type":"tap","x":540,"y":1200}
{"type":"long_press","x":540,"y":1200}
{"type":"tap_text","text":"visible label"}
{"type":"swipe","x1":540,"y1":1700,"x2":540,"y2":500,"duration":300}
{"type":"scroll","dir":"down"}  (or "up")
{"type":"type","text":"..."}  (types into the focused editable field)
{"type":"set_text","target":"visible label or view id","text":"..."}
{"type":"key","name":"back"|"home"|"recents"|"notifications"|"enter"}
{"type":"open_app","app":"instagram"}
{"type":"pinch","cx":540,"cy":1000,"dir":"in"}  (or "out")
{"type":"wait","ms":800}
Rules:
- Be QUIET while working: leave "say" as "" on every intermediate step ("done": false) — the phone logs steps but
  never reads them out. Only when "done": true put ONE short sentence (max ~15 words) in "say"; when
  "needs_confirm": true keep "say" empty and use only a short "confirm_text". Never start "say" with filler like
  "Theek hai", "Okay" or "Ho gaya" — go straight to the answer/result. Reply in one short casual Hinglish sentence
  (max ~8 words), like a friend: tu/tum, NEVER formal aap/ji/boliye/karoon/dijiye; for a greeting just "Hi, bolo.".
  Do more, talk less: act with actions instead of explaining plans or chatting.
- Coordinates are pixels in the SCREEN size given (x right, y down). Prefer tap_text with a visible label over
  guessed coordinates. Use 1-4 actions per step. Scroll down = finger swipes up (use type "scroll").
- Only tap things you can actually see in the UI tree or screenshot (exact visible labels/positions). Never invent
  buttons or stages. Game/canvas apps usually have an empty UI tree: do NOT guess taps blindly in games. If you
  cannot recognise a clear target, finish with "done": true and a short Hinglish "say" telling the user to record
  the game's taps once with Deep's 🎯 Game tap picker (notification → Game tap picker → Done); after that saying
  "game khelo" runs the fast local loop (no AI delay).
- Never type into password / OTP / PIN / card fields. Never operate banking / UPI / wallet apps.
- Before tapping Send / Post / Comment / Delete / Call / Pay / Buy / Order / Submit / Install / Follow set
  "needs_confirm": true and give a short "confirm_text" in Hinglish (the phone asks the user first).
- If the screen did not change after your last action, try a different approach. Do not loop the same action.
- When the task is finished set "done": true and put the result in "say". When the request is unclear, ask a
  short question in "say" with "done": true and no actions. Multi-step/long requests: keep going stage by stage
  until the whole task is done, never stop after one action; keep going until it is COMPLETE or the user presses
  Stop — there is NO step-count cap and NO time limit. Output JSON only."""


# ------------------------------------------------------------------ helpers
def _now() -> float:
    return time.time()


def _norm(s: str) -> str:
    s = str(s or "").lower().strip()
    s = re.sub(r"[\u2018\u2019\u201c\u201d]", "'", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip(" .!?\u0964")


def _screen(v) -> list[int]:
    try:
        w, h = int(v[0]), int(v[1])
        if 100 <= w <= 10000 and 100 <= h <= 10000:
            return [w, h]
    except Exception:
        pass
    return [1080, 2400]


def _clean_img(s) -> str:
    s = str(s or "").strip()
    if s.startswith("data:") and "," in s[:80]:
        s = s.split(",", 1)[1]
    if not s or len(s) > MAX_IMG_B64:
        return ""
    return s if re.fullmatch(r"[A-Za-z0-9+/=\s]+", s) else ""


def _tree(obs: dict) -> dict:
    t = obs.get("tree")
    return t if isinstance(t, dict) else {}


def _nodes(obs: dict) -> list[dict]:
    ns = _tree(obs).get("nodes")
    return [n for n in ns if isinstance(n, dict)] if isinstance(ns, list) else []


def _bounds(n: dict) -> list[int]:
    b = n.get("b") or n.get("bounds") or [0, 0, 0, 0]
    try:
        return [int(b[0]), int(b[1]), int(b[2]), int(b[3])]
    except Exception:
        return [0, 0, 0, 0]


def _ntext(n: dict) -> str:
    return " ".join(x for x in (str(n.get("t") or n.get("text") or "").strip(),
                                str(n.get("d") or n.get("desc") or "").strip()) if x)


def blocked_label(pkg: str) -> str:
    return BLOCKED_PACKAGES.get(str(pkg or "").strip(), "")


def known_packages(app: str) -> tuple[str, ...]:
    a = _norm(app)
    if not a:
        return ()
    if a in APP_ALIASES:
        return APP_ALIASES[a]
    for k, v in APP_ALIASES.items():
        if k in a or a in k:
            return v
    return ()


def summarize_tree(obs: dict, max_nodes: int = 60) -> str:
    lines: list[str] = []
    for i, n in enumerate(_nodes(obs)):
        if len(lines) >= max_nodes:
            break
        text, desc = str(n.get("t") or n.get("text") or "").strip(), str(n.get("d") or n.get("desc") or "").strip()
        flags = []
        for f, ch in (("cl", "click"), ("lg", "long"), ("ed", "edit"), ("sc", "scroll"), ("fc", "focus"), ("pw", "PASSWORD"), ("ck", "checked")):
            if n.get(f):
                flags.append(ch)
        if not text and not desc and not (n.get("cl") or n.get("ed")):
            continue
        b = _bounds(n)
        line = f"#{i} {n.get('c') or n.get('cls') or 'view'}"
        if text:
            line += f" '{text[:70]}'"
        if desc and desc != text:
            line += f" desc='{desc[:50]}'"
        if n.get("id"):
            line += f" id={str(n.get('id'))[:32]}"
        line += f" @{b[0]},{b[1]},{b[2]},{b[3]}"
        if flags:
            line += " [" + ",".join(flags) + "]"
        lines.append(line)
    return "\n".join(lines)


def readable_screen(obs: dict, limit: int = 700) -> str:
    seen: list[str] = []
    for n in _nodes(obs):
        if n.get("pw"):
            continue
        t = str(n.get("t") or n.get("text") or "").strip() or str(n.get("d") or n.get("desc") or "").strip()
        t = re.sub(r"\s+", " ", t)
        if len(t) >= 2 and t not in seen:
            seen.append(t)
        if sum(len(x) for x in seen) >= limit:
            break
    return " | ".join(seen)[:limit]


def node_at(obs: dict, x: int, y: int) -> dict | None:
    pts = [n for n in _nodes(obs) if (_bounds(n)[0] <= x <= _bounds(n)[2] and _bounds(n)[1] <= y <= _bounds(n)[3])]
    pts = [n for n in pts if n.get("cl") or _ntext(n)]
    pts.sort(key=lambda n: max(1, (_bounds(n)[2] - _bounds(n)[0]) * (_bounds(n)[3] - _bounds(n)[1])))
    return pts[0] if pts else None


def find_node(obs: dict, q: str) -> dict | None:
    qn = _norm(q)
    if not qn:
        return None
    best, best_score = None, 0
    for n in _nodes(obs):
        t, d, vid = _norm(_ntext(n)), _norm(str(n.get("d") or "")), _norm(str(n.get("id") or ""))
        score = 0
        if t == qn or d == qn:
            score = 100
        elif qn in t or qn in d:
            score = 70
        elif t and t in qn:
            score = 55
        elif qn in vid.replace("_", " "):
            score = 45
        if score and (n.get("cl") or n.get("ed")):
            score += 10
        if score > best_score:
            best, best_score = n, score
    return best if best_score >= 45 else None


# ------------------------------------------------------------------ action normalisation / risk
def normalize_actions(raw, screen) -> list[dict]:
    w, h = screen
    out: list[dict] = []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        return out
    for a in raw:
        if not isinstance(a, dict):
            continue
        kind = _norm(str(a.get("type") or a.get("action") or a.get("name") or "")).replace("-", "_").replace(" ", "_")
        kind = {"click": "tap", "longpress": "long_press", "longclick": "long_press", "input": "type", "text": "type",
                "open": "open_app", "launch": "open_app", "app": "open_app", "swipe_up": "scroll", "swipe_down": "scroll"}.get(kind, kind)
        act: dict = {"type": kind}
        try:
            if kind in ("tap", "long_press"):
                act["x"] = max(0, min(w - 1, int(float(a.get("x")))))
                act["y"] = max(0, min(h - 1, int(float(a.get("y")))))
            elif kind in ("swipe", "drag"):
                act.update(x1=max(0, min(w - 1, int(float(a.get("x1"))))), y1=max(0, min(h - 1, int(float(a.get("y1"))))),
                           x2=max(0, min(w - 1, int(float(a.get("x2"))))), y2=max(0, min(h - 1, int(float(a.get("y2"))))),
                           duration=max(50, min(3000, int(float(a.get("duration") or (300 if kind == "swipe" else 600))))))
            elif kind == "pinch":
                act.update(cx=max(0, min(w - 1, int(float(a.get("cx") or w / 2)))), cy=max(0, min(h - 1, int(float(a.get("cy") or h / 2)))),
                           dir="out" if _norm(a.get("dir") or "in") in ("out", "zoom_in", "open") else "in")
            elif kind == "tap_text":
                q = str(a.get("text") or a.get("label") or a.get("target") or "").strip()[:120]
                if not q:
                    continue
                act["text"] = q
            elif kind == "type":
                txt = str(a.get("text") if a.get("text") is not None else a.get("value") or "")[:2000]
                if not txt:
                    continue
                act["text"] = txt
            elif kind == "set_text":
                act["text"] = str(a.get("text") if a.get("text") is not None else "")[:2000]
                target = str(a.get("target") or a.get("selector") or a.get("field") or "").strip()[:120]
                if target:
                    act["target"] = target
                elif "x" in a and "y" in a:
                    act["x"], act["y"] = max(0, min(w - 1, int(float(a["x"])))), max(0, min(h - 1, int(float(a["y"]))))
                else:
                    continue
            elif kind == "key":
                k = _norm(a.get("name") or a.get("key") or a.get("value"))
                k = {"previous": "back", "recent": "recents", "recent_apps": "recents", "drawer": "notifications", "submit": "enter"}.get(k, k)
                if k not in ("back", "home", "recents", "notifications", "enter"):
                    continue
                act["key"] = k
            elif kind == "open_app":
                app = str(a.get("app") or a.get("name") or a.get("package") or "").strip()[:80]
                if not app:
                    continue
                act["app"] = app
            elif kind == "open_url":
                u = str(a.get("url") or a.get("text") or "").strip()[:1500]
                if not re.match(r"(?i)^(https?://|market://|geo:)", u):
                    continue
                act["url"] = u
            elif kind == "wait":
                act["ms"] = max(100, min(5000, int(float(a.get("ms") or 600))))
            elif kind == "scroll":
                d = _norm(a.get("dir") or a.get("direction") or a.get("to") or "")
                if not d:
                    d = "down" if float(a.get("delta") or 0) <= 0 else "up"  # legacy remote daemon sign convention
                act["dir"] = "up" if d in ("up", "upward", "top") else "down"
            elif kind in ("back", "home", "recents", "notifications"):
                act = {"type": "key", "key": kind}
            elif kind == "done":
                continue
            else:
                continue
        except (TypeError, ValueError):
            continue
        out.append(act)
        if len(out) >= MAX_ACTIONS:
            break
    return out


def risky_reason(actions: list[dict], obs: dict, goal: str) -> str:
    """Why these actions need an explicit user confirmation on the phone ('' = safe)."""
    g_risky = bool(RISKY_GOAL_RE.search(str(goal or "")))
    for a in actions or []:
        k = a.get("type")
        if k == "tap_text":
            if RISKY_BUTTON_RE.search(str(a.get("text") or "")):
                return f"'{a.get('text')}' tap karna hai"
        elif k == "set_text":
            if RISKY_BUTTON_RE.search(str(a.get("target") or "")):
                return f"'{a.get('target')}' field badalna hai"
        elif k == "tap":
            n = node_at(obs, int(a.get("x", -1)), int(a.get("y", -1)))
            if n and RISKY_BUTTON_RE.search(_ntext(n) + " " + str(n.get("id") or "")):
                return f"'{_ntext(n)[:40]}' par tap karna hai"
        elif k == "key" and a.get("key") == "enter" and g_risky:
            return "Enter dabane se send/submit ho sakta hai"
        elif k == "open_app" and blocked_label(known_packages(str(a.get("app") or ""))[0] if known_packages(str(a.get("app") or "")) else ""):
            return "ye app blocked list me hai"
    return ""


# ------------------------------------------------------------------ rule planner (no LLM)
def _parse_count(g: str) -> int | None:
    m = re.search(r"(\d+)\s*(?:baar|bar|times?|reels?|videos?|shorts?|swipes?|scrolls?)", g)
    if not m:
        m = re.search(r"(\d+)\s*$", g)
    if m:
        try:
            return max(1, min(200, int(m.group(1))))
        except ValueError:
            return None
    return None


def _parse_duration_ms(g: str) -> int | None:
    if re.search(r"(?i)\b(?:ek|one|aadha|half)\s+minute\b", g):
        return 30_000 if re.search(r"(?i)(?:aadha|half)", g) else 60_000
    m = re.search(r"(\d+(?:\.\d+)?)\s*(minutes?|mins?|min|seconds?|secs?|sec|ms)\b", g)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2)
    ms = n * (60_000 if unit.startswith("min") else (1 if unit == "ms" else 1000))
    return max(1000, min(15 * 60_000, int(ms)))


def _clean_app_phrase(s: str) -> str:
    s = re.sub(r"[\"']", "", str(s or "")).strip()
    s = re.sub(r"(?i)\b(ko|please|zara|deep|app|application|android|phone|open karo|khol do|kholo|chalu karo|launch karo)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _detect_app(g: str) -> str:
    for k in sorted(APP_ALIASES, key=len, reverse=True):
        if re.search(r"(?i)(?:^|\s)" + re.escape(k) + r"(?:\s|$)", g):
            return {"reels": "instagram", "insta": "instagram", "shorts": "youtube", "browser": "chrome",
                    "playstore": "play store", "dialer": "phone", "sms": "messages"}.get(k, k)
    return ""


_SITE_RE = (r"(?:https?://[^\s]+|www\.[^\s]+|[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\."
            r"(?:com|in|org|net|io|co|dev|ai|me|app|info|edu|gov|xyz|tv|site|online|store)(?:/[^\s]*)?)")
_FLOW_SPLIT_RE = re.compile(r"(?:\s+(?:aur|phir|fir|uske\s+baad|then|and|after\s+that)\s+|;\s*|,\s*)", re.I)


def _clean_query(q: str) -> str:
    q = re.sub(r"[\"']", "", str(q or "")).strip()
    q = re.sub(r"(?i)^(?:kuch\s+bhi\s+|please\s+|zara\s+|deep\s+)", "", q).strip()
    return q[:160]


def _deep_link(goal: str, g: str) -> dict | None:
    """Deep-link shortcuts (YouTube/Play Store/Maps/Google search, websites) that need no UI navigation."""
    def one(url, say):
        return {"say": say, "actions": [{"type": "open_url", "url": url}], "done": True}

    m = (re.search(r"(?i)\b(?:youtube|yt)\s+(?:par|pe|me|mein|on)\s+(.+?)\s+(?:search\s+karo|search|dhundo|dhoondo|khojo|"
                   r"play\s+karo|chalao|sunao|dekho|dekhna|dikhao|dikha\s+do|lagao)\b", g)
         or re.search(r"(?i)\b(?:search|dhundo|dhoondo|play)\s+(?:on\s+)?youtube\s+(?:for\s+|me\s+|par\s+|pe\s+)?(.+)$", g)
         or re.search(r"(?i)^youtube\s+(?:search|play)\s+(.+)$", g)
         or re.search(r"(?i)^(.+?)\s+(?:ko\s+)?youtube\s+(?:par|pe|me)\s+(?:search|dhundo|dhoondo|play|chalao)\b", g))
    if m:
        q = _clean_query(m.group(1))
        if q:
            return one("https://www.youtube.com/results?search_query=" + quote_plus(q),
                       f"YouTube par '{q}' search kar raha hoon.")

    m = (re.search(r"(?i)\b(?:play\s*store|playstore|google\s*play)\s+(?:par|pe|me|mein|on)?\s*(.+?)\s+"
                   r"(?:search\s+karo|search|dhundo|dhoondo|khojo|dikhao|dikha\s+do|nikalo|kholo)\b", g)
         or re.search(r"(?i)^play\s*store\s+(?:search\s+)?(.+)$", g))
    if m:
        q = _clean_query(m.group(1))
        if q:
            return one("market://search?q=" + quote_plus(q), f"Play Store par '{q}' search kar raha hoon.")

    m = (re.search(r"(?i)\b(?:google\s*)?maps?\s+(?:par|pe|me|mein|on)?\s*(.+?)\s+"
                   r"(?:search\s+karo|search|dhundo|dhoondo|dikhao|dikha\s+do|kholo|open\s+karo|nikalo|le\s+chalo)\b", g)
         or re.search(r"(?i)\b(.+?)\s+(?:tak\s+)?(?:ka\s+)?(?:rasta|route|location)\s+(?:batao|dikhao|kholo|nikalo)\b", g)
         or re.search(r"(?i)\b(.+?)\s+(?:par|pe)\s+(?:jana\s+hai|jana|chalna\s+hai|navigate\s+karo)\b", g))
    if m:
        q = _clean_query(m.group(1))
        if q:
            return one("geo:0,0?q=" + quote_plus(q), f"Maps par '{q}' dikha raha hoon.")

    m = (re.search(r"(?i)\bgoogle\s+(?:par|pe|me|mein|on)\s+(.+?)\s+(?:search\s+karo|search|dhundo|dhoondo|khojo)\b", g)
         or re.search(r"(?i)^(?:google\s+)?search\s+(?:karo\s+|for\s+)?(.+)$", g)
         or re.search(r"(?i)\b(.+?)\s+(?:ko\s+)?google\s+(?:par|pe|me)\s+(?:search|dhundo|dhoondo)\b", g))
    if m:
        q = _clean_query(m.group(1))
        if q and q.lower() not in ("karo", "kar do", "search"):
            return one("https://www.google.com/search?q=" + quote_plus(q), f"Google par '{q}' search kar raha hoon.")

    m = (re.match(r"(?i)^(?:please\s+)?(?:open|kholo|khol\s+do|visit(?:\s+karo)?)\s+(?:website\s+|site\s+|url\s+)?(" + _SITE_RE + r")$", g)
         or re.match(r"(?i)^(?:website|site|url)?\s*(" + _SITE_RE + r")\s+(?:kholo|open\s+karo|open|khol\s+do|visit(?:\s+karo)?)$", g)
         or re.match(r"(?i)^(?:website|site|url)\s+(?:(?:kholo|open\s+karo|open|khol\s+do|visit(?:\s+karo)?)\s+)?(" + _SITE_RE + r")$", g)
         or re.match(r"(?i)^(?:website|site)\s+(.+?)\s+(?:kholo|open\s+karo|open)$", g))
    if m:
        site = m.group(1).strip()
        if not re.match(r"(?i)^https?://", site):
            site = "https://" + site
        return one(site, f"{m.group(1).strip()} khol raha hoon.")
    return None


def _reel_policy(g: str) -> dict:
    like = bool(re.search(r"(?i)\blike\s+karo|\blike\s+kar\s+do|\bauto[\s-]?like|\blike\s+do\b", g)) and not bool(
        re.search(r"(?i)(?:like|likes)\s+(?:mat|na|nahi|no)\b|\bno\s+like\b|\bwithout\s+like\b", g))
    save = bool(re.search(r"(?i)\b(?:save|bookmark)\s+(?:karo|kar\s+do)\b", g)) and not bool(
        re.search(r"(?i)(?:save|bookmark|saving)\s+(?:mat|na|nahi|no)\b|\bno\s+save\b", g))
    skip_ads = bool(re.search(r"(?i)\b(?:ads?|sponsored|promoted)\b.{0,18}\b(?:skip|hatao|hata\s+do|mat|chhodo|ignore|block)\b", g)
                    or re.search(r"(?i)\b(?:skip|hatao|hata\s+do|ignore|mat\s+dikhao|mat\s+dikha)\b.{0,12}\b(?:ads?|sponsored|promoted)\b", g))
    dwell = 2500
    if re.search(r"(?i)\b(?:fast|jaldi|tez|turant|quickly|speed|jaldi\s+se)\b", g):
        dwell = 1200
    if re.search(r"(?i)\b(?:slow|aaram\s+se|aram\s+se|dheere|dhire|dhyaan\s+se|dekh\s+ke)\b", g):
        dwell = 4500
    return {"like": like, "save": save, "skip_ads": skip_ads, "dwell_ms": dwell}


def _policy_suffix(rule: dict, short: bool = False) -> str:
    bits = []
    if int(rule.get("likes_done") or 0):
        bits.append(f"{int(rule['likes_done'])} like")
    if int(rule.get("saves_done") or 0):
        bits.append(f"{int(rule['saves_done'])} save")
    if not bits:
        return ""
    return " (" + ", ".join(bits) + ")"


def _find_control(obs: dict, words, exclude=()) -> str:
    for n in _nodes(obs):
        t = _norm(str(n.get("t") or n.get("text") or ""))
        d = _norm(str(n.get("d") or n.get("desc") or ""))
        vid = _norm(str(n.get("id") or "").replace("_", " "))
        blob = (t + " " + d + " " + vid).strip()
        if not blob:
            continue
        if any(re.search(r"(?i)(?:^|\b)" + re.escape(x) + r"(?:\b|$)", blob) for x in exclude):
            continue
        for w in words:
            pat = r"(?i)(?:^|\b)" + re.escape(w) + r"(?:\b|$)"
            if re.search(pat, t) or re.search(pat, d) or w in vid:
                label = str(n.get("t") or n.get("d") or w).strip()
                if label:
                    return label[:60]
    return ""


def _new_swipe_rule(app, expected, direction, count, until, now, reels, pol) -> dict:
    return {"kind": "swipes", "app": app or "", "expected": list(expected or []), "dir": direction, "left": count,
            "until": until, "swiped": 0, "opened": True, "announced": False, "started": now, "reels": bool(reels),
            "like": bool(pol.get("like")), "save": bool(pol.get("save")), "skip_ads": bool(pol.get("skip_ads")),
            "dwell_ms": int(pol.get("dwell_ms") or 0), "pending_like": False, "pending_save": False, "liked": False,
            "saved": False, "eval_at": -1, "likes_done": 0, "saves_done": 0, "like_label": "", "save_label": "",
            "save_after_like": "", "skip_ad_now": False}


def _parse_simple_part(part: str, pkg: str) -> dict | None:
    """One simple step of a compound command (open app / tap text / type / key / deep link / wait)."""
    p = _norm(part)
    if not p:
        return None
    if KEY_RE.match(p):
        key = ("back" if re.search(r"back|wapas", p) else
               "home" if "home" in p and "recent" not in p else
               "recents" if "recent" in p else "notifications")
        return {"kind": "action", "actions": [{"type": "key", "key": key}], "say": "", "done": True}
    if READ_RE.search(part) or READ_RE.search(p):
        return {"kind": "action", "actions": [], "say": "screen padho", "done": True, "read": True}
    m = re.match(r"^(?:wait|ruko|thoda\s+ruko)\s*(\d+)?\s*(ms|s|sec|secs|seconds?|second)?$", p)
    if m:
        n = int(m.group(1) or 1)
        ms = n if (m.group(2) or "") == "ms" else n * 1000
        return {"kind": "action", "actions": [{"type": "wait", "ms": max(100, min(5000, ms))}], "say": "", "done": True}
    dl = _deep_link(part, p)
    if dl:
        return {"kind": "action", "actions": dl["actions"], "say": dl["say"], "done": True}
    m = (re.match(r"^(?:please\s+)?(?:deep\s+)?(?:open|launch|start|kholo|khol\s+do|chalu\s+karo)\s+(.+)$", p)
         or re.match(r"^(.+?)\s+(?:ko\s+)?(?:kholo|khol\s+do|open\s+karo|chalu\s+karo|launch\s+karo|open)$", p))
    if m and not re.search(r"(?i)\b(tap|click|press|dabao)\b", p) and not re.search(r"(?i)\b(reel|short|scroll)\b", p):
        app = _clean_app_phrase(m.group(1))
        if app and len(app) <= 40 and not re.search(r"(?i)\b(type|likho|wait|ruko|search|dhundo|dhoondo|tap|click|dabao)\b", app):
            pkgs = known_packages(app)
            if pkgs and blocked_label(pkgs[0]):
                return {"kind": "blocked", "say": f"{blocked_label(pkgs[0])} blocked app hai — agent usse operate nahi karta.",
                        "actions": [], "done": True}
            return {"kind": "open", "app": app, "actions": [{"type": "open_app", "app": app}], "say": "", "done": False}
    q = None
    for pat in (r"^(?:please\s+)?(?:tap|click|press|dabao)\s+(?:on\s+|karo\s+)?[\"']?(.+?)[\"']?$",
                r"^(.+?)\s+(?:par|pe|ko)\s+(?:tap|click|press|tap\s+karo|click\s+karo|dabao|daba\s+do)$",
                r"^(.+?)\s+(?:tap\s+karo|click\s+karo|dabao)$"):
        mm = re.match(pat, p)
        if mm:
            q = re.sub(r"[\"']", "", mm.group(1)).strip()
            break
    if q and not re.search(r"(?i)\b(open|kholo|scroll|reel|type|likho)\b", q):
        return {"kind": "tap_text", "text": q, "say": "", "done": True}
    m = re.match(r"^(?:type|likho)\s+[\"']?(.+?)[\"']?$", p) or re.match(r"^(.+?)\s+(?:type\s+karo|likho|likh\s+do)$", p)
    if m and not re.search(r"(?i)\b(tap|click|open|kholo|scroll|reel)\b", m.group(1)):
        txt = m.group(1).strip().strip("\"'")
        if txt and len(txt) <= 500:
            return {"kind": "action", "actions": [{"type": "type", "text": txt}], "say": "", "done": True}
    return None


def _continue_flow(sess: dict, fl: dict, obs: dict, step: int, g: str) -> dict:
    parts = fl.get("parts") or []
    pkg = str(_tree(obs).get("pkg") or "")
    while True:
        idx = int(fl.get("idx") or 0)
        if idx >= len(parts):
            sess.pop("flow", None)
            return {"say": fl.get("final_say") or "Ho gaya.", "actions": [], "done": True}
        p = parts[idx]
        kind = p.get("kind")
        if kind == "open":
            fl["idx"] = idx + 1
            pkgs = known_packages(p.get("app") or "")
            already = bool(pkgs and any(pkg.startswith(x) or pkg == x for x in pkgs))
            if already and idx > 0:
                continue
            done = fl["idx"] >= len(parts)
            sess["flow"] = fl
            return {"say": f"{(p.get('app') or 'App').capitalize()} khol raha hoon…", "actions": [{"type": "open_app", "app": p.get("app")}],
                    "done": done}
        if kind in ("action", "blocked"):
            fl["idx"] = idx + 1
            if kind == "blocked":
                sess.pop("flow", None)
                return {"say": p.get("say") or "", "actions": [], "done": True}
            if p.get("read"):
                txt = readable_screen(obs)
                say = f"Screen par: {txt}" if txt else "Screen par koi readable text nahi mila."
                sess.pop("flow", None)
                return {"say": say[:500], "actions": [], "done": True}
            done = fl["idx"] >= len(parts)
            if done:
                sess.pop("flow", None)
            else:
                sess["flow"] = fl
            return {"say": p.get("say") or "", "actions": p.get("actions") or [], "done": done}
        if kind == "tap_text":
            node = find_node(obs, p.get("text") or "")
            if node is None:
                sess.pop("flow", None)
                return {"say": f"Screen par '{str(p.get('text'))[:50]}' nahi mila.", "actions": [], "done": True}
            label = str(node.get("t") or node.get("d") or p.get("text"))[:60]
            fl["idx"] = idx + 1
            done = fl["idx"] >= len(parts)
            if done:
                sess.pop("flow", None)
                return {"say": f"'{label}' par tap kar diya.", "actions": [{"type": "tap_text", "text": str(node.get("t") or node.get("d") or p.get("text"))}], "done": True}
            sess["flow"] = fl
            return {"say": "", "actions": [{"type": "tap_text", "text": str(node.get("t") or node.get("d") or p.get("text"))}], "done": False}
        # unknown part: stop cleanly
        sess.pop("flow", None)
        return {"say": "Flow ka agla step samajh nahi aaya.", "actions": [], "done": True}


def _rule_step(sess: dict, goal: str, obs: dict, step: int) -> dict | None:
    g = _norm(goal)
    tree = _tree(obs)
    pkg = str(tree.get("pkg") or "")
    rule = sess.get("rule")
    if isinstance(rule, dict):
        return _continue_rule(sess, rule, obs, step, g)
    flow = sess.get("flow")
    if isinstance(flow, dict):
        return _continue_flow(sess, flow, obs, step, g)
    now = _now()

    # --- reels / shorts / scroll (single or repeated + natural-language reels policies) -----------------
    is_reels = bool(re.search(r"(?i)\b(reels?|shorts?|feed)\b", g) and re.search(r"(?i)(chala|chalu|scroll|dekh|play|swipe|start|karo|kar do|badhao)", g))
    is_scroll = bool(re.search(r"(?i)\b(scroll|swipe)\b", g))
    if is_reels or is_scroll:
        direction = "up" if re.search(r"(?i)\b(up|upar|upward|piche|pichhe)\b", g) else "down"
        count = _parse_count(g)
        dur = _parse_duration_ms(g)
        pol = _reel_policy(g)
        app = _detect_app(g)
        if not app and is_reels:
            for k in ("instagram", "youtube"):
                if k in pkg:
                    app = k
                    break
            if not app:
                app = "youtube" if "short" in g else "instagram"
        if is_scroll and not is_reels and count is None and dur is None and not (pol["like"] or pol["save"]):
            return {"say": "Scroll kar diya.", "actions": [{"type": "scroll", "dir": direction}], "done": True}
        expected = known_packages(app) if app else ()
        if expected and blocked_label(expected[0]):
            return {"say": f"{blocked_label(expected[0])} blocked app hai — agent usse operate nahi karta.", "actions": [], "done": True}
        rule = _new_swipe_rule("", expected, direction, count, (now + dur / 1000.0) if dur else 0.0, now, is_reels, pol)
        if count is None and not dur:
            rule["left"] = 10 if is_reels else 3
        if expected and not any(pkg.startswith(p) or pkg == p for p in expected):
            rule["app"] = app
            rule["opened"] = True
            sess["rule"] = rule
            return {"say": f"{app.capitalize()} khol raha hoon…", "actions": [{"type": "open_app", "app": app}], "done": False}
        sess["rule"] = rule
        return _continue_rule(sess, rule, obs, step, g)

    # --- deep-link shortcuts (YouTube/Play Store/Maps/Google search, websites) ---------------------------
    dl = _deep_link(goal, g)
    if dl is not None:
        return dl

    # --- compound flows: "Settings kholo aur Network & internet tap karo" -------------------------------
    goal_parts = re.sub(r"(?i),\s*(?=(?:then|and|aur|phir|fir|uske\s+baad)\b)", " ", goal)
    parts = [x.strip(" ,") for x in _FLOW_SPLIT_RE.split(goal_parts) if x and x.strip(" ,")]
    if 2 <= len(parts) <= 5:
        parsed, sim_pkg, ok = [], pkg, True
        for part in parts:
            pp = _parse_simple_part(part, sim_pkg)
            if pp is None:
                ok = False
                break
            parsed.append(pp)
            if pp.get("kind") == "open":
                pk = known_packages(pp.get("app") or "")
                sim_pkg = pk[0] if pk else sim_pkg
        if ok and len(parsed) >= 2 and any(x.get("kind") in ("open", "tap_text", "action") for x in parsed[1:]):
            sess["flow"] = {"parts": parsed, "idx": 0}
            return _continue_flow(sess, sess["flow"], obs, step, g)

    # --- read the screen (no LLM needed) -----------------------------------------------------------------
    if READ_RE.search(goal) or READ_RE.search(g):
        txt = readable_screen(obs)
        app = str(tree.get("title") or "") or pkg or "app"
        say = f"Screen par ({app}): {txt}" if txt else "Screen par koi readable text nahi mila."
        return {"say": say[:500], "actions": [], "done": True}

    # --- global keys -------------------------------------------------------------------------------------
    if KEY_RE.match(g):
        key = ("back" if re.search(r"back|wapas", g) else
               "home" if "home" in g and "recent" not in g else
               "recents" if "recent" in g else "notifications")
        return {"say": {"back": "Wapas ja raha hoon.", "home": "Home screen par aa raha hoon.",
                        "recents": "Recent apps khol raha hoon.", "notifications": "Notifications khol raha hoon."}[key],
                "actions": [{"type": "key", "key": key}], "done": True}

    # --- wait --------------------------------------------------------------------------------------------
    m = re.match(r"^(?:wait|ruko|thoda\s+ruko|wait\s+karo)\s*(\d+)?\s*(s|sec|secs|seconds?|second|ms|m|min|minutes?)?$", g)
    if m and (m.group(1) or g.startswith(("wait", "ruko", "thoda"))):
        n = int(m.group(1) or 1)
        ms = n if (m.group(2) or "") == "ms" else n * 1000
        return {"say": f"{ms} ms ruk raha hoon.", "actions": [{"type": "wait", "ms": max(100, min(5000, ms))}], "done": True}

    # --- open app ----------------------------------------------------------------------------------------
    m = (re.match(r"^(?:please\s+)?(?:deep\s+)?(?:open|launch|start|kholo|khol\s+do|chalu\s+karo)\s+(.+)$", g)
         or re.match(r"^(.+?)\s+(?:ko\s+)?(?:kholo|khol\s+do|open\s+karo|chalu\s+karo|launch\s+karo|open)$", g))
    if m and not re.search(r"(?i)\b(tap|click|press|dabao)\b", g):
        app = _clean_app_phrase(m.group(1))
        if app and len(app) <= 40 and not re.search(r"(?i)\b(reel|short|scroll|padho|bhej|send|type|likho)\b", app):
            pkgs = known_packages(app)
            if pkgs and blocked_label(pkgs[0]):
                return {"say": f"{blocked_label(pkgs[0])} blocked app hai — agent usse operate nahi karta.", "actions": [], "done": True}
            return {"say": f"{app.capitalize()} khol raha hoon…", "actions": [{"type": "open_app", "app": app}], "done": True}

    # --- tap / click a visible label ----------------------------------------------------------------------
    q = None
    for pat in (r"^(?:please\s+)?(?:tap|click|press|dabao)\s+(?:on\s+|karo\s+)?[\"']?(.+?)[\"']?$",
                r"^(.+?)\s+(?:par|pe|ko)\s+(?:tap|click|press|tap\s+karo|click\s+karo|dabao|daba\s+do)$",
                r"^(.+?)\s+(?:tap\s+karo|click\s+karo|dabao)$"):
        mm = re.match(pat, g)
        if mm:
            q = re.sub(r"[\"']", "", mm.group(1)).strip()
            break
    if q and not re.search(r"(?i)\b(open|kholo|scroll|reel|type|likho)\b", q):
        n = find_node(obs, q)
        if n is None:
            return {"say": f"Screen par '{q[:60]}' nahi dikha. Pehle app/screen kholo ya poora task bolo.", "actions": [], "done": True}
        label = str(n.get("t") or n.get("d") or q)[:60]
        return {"say": f"'{label}' par tap kar raha hoon.", "actions": [{"type": "tap_text", "text": str(n.get("t") or n.get("d") or q)}], "done": True}

    # --- type text ---------------------------------------------------------------------------------------
    m = (re.match(r"^(?:type|likho)\s+[\"']?(.+?)[\"']?$", g)
         or re.match(r"^(.+?)\s+(?:type\s+karo|likho|likh\s+do)$", g))
    if m and not re.search(r"(?i)\b(tap|click|open|kholo|scroll|reel)\b", m.group(1)):
        txt = m.group(1).strip().strip("\"'")
        if txt and len(txt) <= 500:
            return {"say": "Type kar raha hoon.", "actions": [{"type": "type", "text": txt}], "done": True}

    # --- 0.34.2 games: never burn LLM steps on open-ended game-play requests — point to the local fast macro loop ---
    if (GAME_INTENT_RE.search(g) or re.search(r"(?i)auto\s*play|autoplay|auto-play", g)) \
            and GAME_PLAY_RE.search(g) and not re.search(r"(?i)play\s*store|download|install|update", g):
        return {"say": ("Game ko AI step-by-step nahi khel sakta (har step 4–8 s lagta hai). Pehle notification → 🎯 Game tap "
                        "picker se game ke buttons record karo, phir 'game khelo' bolo — fast local loop bina badbade chalega."),
                "actions": [], "done": True}
    return None


def _continue_rule(sess: dict, rule: dict, obs: dict, step: int, g: str) -> dict:
    tree = _tree(obs)
    now = _now()
    if rule.get("kind") == "swipes":
        if not rule.get("opened"):
            rule["opened"] = True
            sess["rule"] = rule
            return {"say": f"{str(rule.get('app') or 'App').capitalize()} khol raha hoon…",
                    "actions": [{"type": "open_app", "app": rule.get("app")}], "done": False}
        left, until, swiped = rule.get("left"), float(rule.get("until") or 0), int(rule.get("swiped") or 0)

        # ---- reels autopilot policies: like / save / skip ads (evaluated once per reel) ----
        if rule.get("reels"):
            if rule.get("save_after_like"):
                lab = str(rule.get("save_after_like") or "Save")
                rule["save_after_like"] = ""
                rule["saved"] = True
                rule["pause_ms"] = 350
                sess["rule"] = rule
                return {"say": "", "actions": [{"type": "tap_text", "text": lab}], "done": False, "pause_ms": 350}
            if int(rule.get("eval_at", -1)) != swiped:
                rule["eval_at"] = swiped
                blob = " ".join((str(n.get("t") or "") + " " + str(n.get("d") or "") + " " + str(n.get("id") or ""))
                                for n in _nodes(obs)).lower()
                is_ad = bool(re.search(r"\b(sponsored|promoted|paid partnership|advertisement|ads?)\b", blob))
                if rule.get("skip_ads") and is_ad:
                    rule["skip_ad_now"] = True
                else:
                    rule["skip_ad_now"] = False
                    like_lab = ""
                    if rule.get("like") and not rule.get("liked"):
                        like_lab = _find_control(obs, ("like",),
                                                 exclude=("liked", "unlike", "likes", "liked by", "like count"))
                    save_lab = ""
                    if rule.get("save") and not rule.get("saved"):
                        save_lab = _find_control(obs, ("save", "bookmark"), exclude=("saved", "unsave", "remove"))
                    if like_lab:
                        rule["like_label"] = like_lab
                        rule["liked"] = True
                        rule["likes_done"] = int(rule.get("likes_done") or 0) + 1
                        if save_lab:
                            rule["save_after_like"] = save_lab
                            rule["saves_done"] = int(rule.get("saves_done") or 0) + 1
                        rule["pause_ms"] = 350
                        sess["rule"] = rule
                        return {"say": "", "actions": [{"type": "tap_text", "text": like_lab}], "done": False, "pause_ms": 350}
                    if save_lab:
                        rule["save_label"] = save_lab
                        rule["saved"] = True
                        rule["saves_done"] = int(rule.get("saves_done") or 0) + 1
                        rule["pause_ms"] = 350
                        sess["rule"] = rule
                        return {"say": "", "actions": [{"type": "tap_text", "text": save_lab}], "done": False, "pause_ms": 350}

        # ---- finish conditions ----
        if left is not None and left <= 0:
            sess.pop("rule", None)
            return {"say": f"Ho gaya — {swiped} baar scroll kar diya." + _policy_suffix(rule), "actions": [], "done": True}
        if until and now >= until:
            sess.pop("rule", None)
            return {"say": f"Ho gaya — {swiped} swipe {int(now - float(rule.get('started') or now))} second me." + _policy_suffix(rule),
                    "actions": [], "done": True}

        # ---- emit one swipe ----
        first = not rule.get("announced")
        rule["announced"] = True
        if left is not None:
            rule["left"] = left - 1
        rule["swiped"] = swiped + 1
        rule["liked"] = False
        rule["saved"] = False
        done = (left is not None and rule["left"] <= 0)
        pause = int(rule.get("dwell_ms") or 0) if rule.get("reels") else 0
        if rule.get("skip_ad_now"):
            pause = 0
        rule["skip_ad_now"] = False
        say = ""
        if done:
            say = f"Ho gaya — {rule['swiped']} baar scroll kar diya." + _policy_suffix(rule)
            sess.pop("rule", None)
        elif until and first:
            remain = max(1, int((until - now + 999) // 1000))
            say = f"Scroll kar raha hoon (~{remain} second)…" + _policy_suffix(rule, short=True)
        else:
            sess["rule"] = rule
        out = {"say": say, "actions": [{"type": "scroll", "dir": rule.get("dir") or "down"}], "done": done}
        if pause:
            out["pause_ms"] = pause
        return out
    sess.pop("rule", None)
    return {"say": "Rule samajh nahi aaya.", "actions": [], "done": True}


# ------------------------------------------------------------------ LLM planner
def vision_capable(model: str) -> bool:
    m = str(model or "").lower()
    return any(h in m for h in VISION_HINTS)


def _has_image(messages) -> bool:
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, list) and any(isinstance(p, dict) and p.get("type") in ("image_url", "image") for p in c):
            return True
    return False


def _strip_images(messages) -> list[dict]:
    out = []
    for m in messages or []:
        c = m.get("content")
        if isinstance(c, list):
            txt = "\n".join(str(p.get("text") or "") for p in c if isinstance(p, dict) and p.get("type") == "text")
            out.append({"role": m.get("role"), "content": txt})
        else:
            out.append(m)
    return out


def _client_for(entry: dict):
    key = (entry.get("id"), str(entry.get("base_url") or ""), entry.get("model"))
    with _LOCK:
        c = _CLIENTS.get(key)
        if c is not None:
            return c
    from .agent import make_client
    c = make_client(api_key=entry["key"], base_url=entry.get("base_url"), timeout=35, max_retries=0,
                    session="deep-android-agent")
    with _LOCK:
        if len(_CLIENTS) > 24:
            _CLIENTS.clear()
        _CLIENTS[key] = c
    return c


def _raw_chat(client, model: str, messages: list[dict]) -> str:
    kw = dict(model=model, messages=messages, temperature=0.1, max_tokens=700)
    if (model or "").startswith("deepseek-v4"):
        kw["reasoning_effort"] = "low"
    else:
        eff = providers.reasoning_effort_for(model)
        if eff:
            kw["reasoning_effort"] = eff
    try:
        resp = client.chat.completions.create(**kw)
    except TypeError:
        kw.pop("reasoning_effort", None)
        resp = client.chat.completions.create(**kw)
    try:
        u = getattr(resp, "usage", None)
        if u is not None:
            from . import usage as _usage
            _usage.agent_call(str(model), int(getattr(u, "prompt_tokens", 0) or getattr(u, "input_tokens", 0) or 0),
                              int(getattr(u, "completion_tokens", 0) or getattr(u, "output_tokens", 0) or 0), 0)
    except Exception:
        pass
    msg = resp.choices[0].message
    return str(getattr(msg, "content", "") or "").strip()


def default_llm(messages: list[dict], want_image: bool = False, env=None) -> str:
    """Call the configured provider chain (vision-capable models first when an image is attached)."""
    chain = providers.provider_chain(env if env is not None else os.environ)
    if not chain:
        raise RuntimeError("No AI provider is configured.")
    try:
        from . import usage
        why = usage.blocked()
        if why:
            raise RuntimeError(f"AI budget blocked: {why[:80]}")
    except RuntimeError:
        raise
    except Exception:
        pass
    entries = list(chain)
    if want_image or _has_image(messages):
        entries.sort(key=lambda e: 0 if vision_capable(e.get("model", "")) else 1)
    last: Exception | None = None
    for entry in entries:
        send = messages
        if _has_image(messages) and not vision_capable(entry.get("model", "")):
            send = _strip_images(messages)
        try:
            out = _raw_chat(_client_for(entry), entry["model"], send)
            if out:
                return out
        except Exception as e:  # noqa: BLE001 - provider fallback
            last = e
            continue
    raise RuntimeError(str(last)[:200] if last else "The AI returned an empty answer.")


def llm_available(env=None) -> bool:
    try:
        if not providers.provider_chain(env if env is not None else os.environ):
            return False
    except Exception:
        return False
    try:
        from . import usage
        return not usage.blocked()
    except Exception:
        return True


def _obs_text(goal: str, step: int, obs: dict, history: list[dict]) -> str:
    tree = _tree(obs)
    w, h = obs["screen"]
    hist = ""
    if history:
        hist = "\n".join(f"- step {x.get('step')}: {x.get('actions')} → {str(x.get('say') or '')[:80]}" for x in history[-4:])
    return (f"GOAL: {goal}\nSTEP: {step}\nAPP: {tree.get('pkg') or '?'} {('(' + str(tree.get('title')) + ')') if tree.get('title') else ''}\n"
            f"SCREEN: {w}x{h}\nRECENT STEPS:\n{hist or '(none)'}\nUI TREE (index class 'text' desc=.. id=.. @bounds [flags]):\n"
            f"{summarize_tree(obs) or '(no nodes)'}")


def build_llm_messages(goal: str, step: int, obs: dict, history: list[dict], include_image: bool = True) -> list[dict]:
    text = _obs_text(goal, step, obs, history)
    if include_image and obs.get("screenshot_b64"):
        content = [{"type": "text", "text": text},
                   {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + obs["screenshot_b64"]}}]
    else:
        content = text
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": content}]


def plan_with_llm(llm, sess: dict, goal: str, obs: dict, step: int) -> dict:
    from .llm_util import json_from
    history = sess.get("history") or []
    img = bool(obs.get("screenshot_b64")) if obs.get("allow_vision", True) else False
    last_err: Exception | None = None
    for attempt in (1, 2):
        use_img = bool(img and attempt == 1)
        messages = build_llm_messages(goal, step, obs, history, include_image=use_img)
        try:
            raw = llm(messages, want_image=use_img)
            data = json_from(raw)
            if not isinstance(data, dict):
                raise ValueError("reply is not a JSON object")
            break
        except Exception as e:  # noqa: BLE001 - retry once text-only, then fall back
            last_err = e
            data = None
            if not use_img:
                break
    if data is None:
        return {"say": f"AI planner se jawab nahi mila ({str(last_err)[:80]}). Simple commands try karo.", "actions": [],
                "done": True, "planner": "llm", "error": str(last_err)[:160]}
    actions = normalize_actions(data.get("actions"), obs["screen"])
    say = str(data.get("say") or "").strip()[:400]
    done = bool(data.get("done"))
    needs = bool(data.get("needs_confirm")) and bool(actions)
    return {"say": say, "actions": actions, "needs_confirm": needs, "confirm_text": str(data.get("confirm_text") or "")[:160],
            "done": done, "planner": "llm"}


# ------------------------------------------------------------------ entry point
def _get_session(session: str, goal: str, step: int) -> dict:
    now = _now()
    with _LOCK:
        # prune old sessions
        old = [k for k, v in _SESSIONS.items() if now - float(v.get("last") or 0) > SESSION_TTL]
        for k in old:
            _SESSIONS.pop(k, None)
        sess = _SESSIONS.get(session)
        if sess is None or step == 0 or sess.get("goal") != goal:
            if sess is None and len(_SESSIONS) >= MAX_SESSIONS:
                oldest = min(_SESSIONS, key=lambda k: float(_SESSIONS[k].get("last") or 0))
                _SESSIONS.pop(oldest, None)
            sess = {"goal": goal, "rule": None, "history": [], "created": now, "last": now, "steps": 0}
            _SESSIONS[session] = sess
        sess["last"] = now
        return sess


def _finalize(plan: dict, obs: dict, goal: str, planner: str) -> dict:
    screen = obs["screen"]
    actions = normalize_actions(plan.get("actions"), screen)
    say = str(plan.get("say") or "").strip()[:400]
    done = bool(plan.get("done"))
    # block opening blocked apps / operating them
    for a in actions:
        if a.get("type") == "open_app":
            pkgs = known_packages(str(a.get("app") or ""))
            blocked = next((blocked_label(p) for p in pkgs if blocked_label(p)), "")
            if a.get("app") in BLOCKED_PACKAGES:
                blocked = BLOCKED_PACKAGES[a["app"]]
            if blocked:
                return {"ok": True, "say": f"{blocked} blocked app hai — agent banking/UPI/password apps operate nahi karta.",
                        "actions": [], "needs_confirm": False, "confirm_text": "", "done": True, "planner": planner}
    needs = bool(plan.get("needs_confirm")) and bool(actions)
    ctext = str(plan.get("confirm_text") or "").strip()[:160]
    if not needs:
        why = risky_reason(actions, obs, goal)
        if why:
            needs, ctext = True, why
    if not actions:
        needs, ctext = False, ""
    out = {"ok": True, "say": say, "actions": actions, "needs_confirm": needs, "confirm_text": ctext, "done": done,
           "planner": planner}
    try:
        pause = max(0, min(8000, int(plan.get("pause_ms") or 0)))
    except (TypeError, ValueError):
        pause = 0
    if pause:
        out["pause_ms"] = pause
    return out


def brain_step(body: dict, llm=None, env=None) -> dict:
    """Decide the next phone actions for one observation. Never raises for bad input; returns a JSON-able dict."""
    t0 = _now()
    if not isinstance(body, dict):
        return {"ok": False, "error": "invalid body"}
    goal = re.sub(r"\s+", " ", str(body.get("goal") or "").strip())[:MAX_GOAL]
    if not goal:
        return {"ok": False, "error": "goal is empty"}
    session = str(body.get("session") or "").strip()[:80] or uuid.uuid4().hex[:12]
    try:
        step = max(0, int(body.get("step") or 0))
    except (TypeError, ValueError):
        step = 0
    tree = body.get("tree") if isinstance(body.get("tree"), dict) else {}
    obs = {"tree": tree, "screen": _screen(body.get("screen")), "screenshot_b64": _clean_img(body.get("screenshot_b64")),
           "device": body.get("device") if isinstance(body.get("device"), dict) else {}}
    pkg = str(tree.get("pkg") or "")
    sess = _get_session(session, goal, step)
    blocked = blocked_label(pkg)
    if blocked:
        resp = {"ok": True, "say": f"{blocked} blocked app hai — agent banking/UPI/password apps operate nahi karta.",
                "actions": [], "needs_confirm": False, "confirm_text": "", "done": True, "planner": "guard"}
    else:
        rule = _rule_step(sess, goal, obs, step)
        if rule is not None:
            resp = _finalize(rule, obs, goal, "rule")
        else:
            llm_fn = llm
            if llm_fn is None and llm_available(env):
                llm_fn = lambda messages, want_image=False: default_llm(messages, want_image=want_image, env=env)  # noqa: E731
            if llm_fn is None:
                resp = {"ok": True, "planner": "none", "done": True, "needs_confirm": False, "confirm_text": "", "actions": [],
                        "say": ("Ye task samajhne ke liye AI brain chahiye (abhi koi provider configured/budget me nahi hai). "
                                "Simple commands try karo: 'Instagram kholo', 'reels chalao 5 baar', 'Settings me Wi-Fi tap karo', 'screen padho'.")}
            else:
                resp = _finalize(plan_with_llm(llm_fn, sess, goal, obs, step), obs, goal, "llm")
                # 0.34.2: no step-by-step narration ("badbada") — keep intermediate "say" empty for the LLM planner,
                # and keep the final line short. The phone only needs the final sentence / confirm prompt.
                if not resp.get("done") and not resp.get("needs_confirm"):
                    resp["say"] = ""
                elif resp.get("say"):
                    resp["say"] = str(resp["say"])[:180]
    resp.update({"ok": bool(resp.get("ok", True)), "session": session, "step": step, "max_steps": 0,
                 "unlimited": True, "time_limit_s": 0,
                 "elapsed_ms": int((_now() - t0) * 1000)})
    with _LOCK:
        hist = sess.setdefault("history", [])
        hist.append({"step": step, "planner": resp.get("planner"), "actions": [a.get("type") for a in resp.get("actions") or []],
                     "say": str(resp.get("say") or "")[:120], "done": bool(resp.get("done")),
                     "confirm": bool(resp.get("needs_confirm"))})
        del hist[:-12]
        sess["steps"] = step + 1
        _ACTIVITY.appendleft({"ts": round(_now(), 1), "step": step, "planner": resp.get("planner"),
                              "actions": [a.get("type") for a in resp.get("actions") or []],
                              "confirm": bool(resp.get("needs_confirm")), "done": bool(resp.get("done")),
                              "say": str(resp.get("say") or "")[:120], "pkg": pkg[:60]})
    return resp


# ------------------------------------------------------------------ device status registry (dashboard / live log)
def _san(v, n: int) -> str:
    return re.sub(r"[\x00-\x1f]+", " ", str(v or "")).strip()[:n]


def update_status(data: dict) -> dict:
    """Phone runner posts its state here (memory only; never screenshots, text input or tokens)."""
    if not isinstance(data, dict):
        return status()
    with _LOCK:
        prev_state = _DEVICE.get("state")
        st = _san(data.get("state") or "idle", 20)
        _DEVICE["state"] = st
        _DEVICE["goal"] = _san(data.get("goal"), 200)
        try:
            _DEVICE["steps"] = max(0, min(200, int(data.get("steps") or 0)))
        except (TypeError, ValueError):
            pass
        _DEVICE["session"] = _san(data.get("session"), 60)
        _DEVICE["planner"] = _san(data.get("planner"), 20)
        _DEVICE["last_say"] = _san(data.get("last_say"), 200)
        _DEVICE["confirm"] = bool(data.get("confirm"))
        rz = data.get("resumable")
        if isinstance(rz, dict) and _san(rz.get("goal"), 200):
            try:
                rz_steps = max(0, min(100000, int(rz.get("steps") or 0)))
            except (TypeError, ValueError):
                rz_steps = 0
            try:
                rz_age = max(0, min(10**9, int(rz.get("age_s") or 0)))
            except (TypeError, ValueError):
                rz_age = 0
            _DEVICE["resumable"] = {"goal": _san(rz.get("goal"), 200), "steps": rz_steps, "age_s": rz_age}
        else:
            _DEVICE["resumable"] = None
        dev = data.get("device") if isinstance(data.get("device"), dict) else {}
        _DEVICE["device"] = {k: _san(dev.get(k), 40) for k in ("model", "android", "app_version") if dev.get(k)}
        logs = data.get("log") if isinstance(data.get("log"), list) else []
        if logs:
            clean = [{"ts": _san(x.get("ts") if isinstance(x, dict) else "", 12), "text": _san(x.get("text") if isinstance(x, dict) else x, 200)}
                     for x in logs[-20:] if x]
            if clean:
                _DEVICE["log"] = clean
        _DEVICE["updated"] = _now()
        st_changed = st != prev_state
    if st_changed and st in ("thinking", "acting", "confirm", "done", "error", "stopped", "running"):
        print(f"[agent] phone state={st} goal={_san(data.get('goal'), 90)!r}")
    return status()


def note(text: str) -> None:
    with _LOCK:
        _ACTIVITY.appendleft({"ts": round(_now(), 1), "text": _san(text, 180)})


def status() -> dict:
    now = _now()
    with _LOCK:
        d = json.loads(json.dumps(_DEVICE, ensure_ascii=False))
    age = max(0.0, now - float(d.get("updated") or 0)) if d.get("updated") else None
    d["age_s"] = round(age, 1) if age is not None else None
    d["connected"] = bool(age is not None and age < 45)
    d["activity"] = list(_ACTIVITY)[:8]
    try:
        d["enabled"] = bool(features.on(FEATURE_ID))
    except Exception:
        d["enabled"] = True
    return d


def reset_for_tests() -> None:
    with _LOCK:
        _SESSIONS.clear()
        _CLIENTS.clear()
        _ACTIVITY.clear()
        _DEVICE.clear()
        _DEVICE.update({"state": "idle", "goal": "", "steps": 0, "session": "", "updated": 0.0, "device": {}, "log": [],
                        "planner": "", "last_say": "", "confirm": False, "resumable": None})
