"""Owner lock (0.18.0): face / voice / PIN confirmation before sensitive actions.

Sensitive commands (payments, bank/UPI, sending email/messages, deletes, settings changes, publishing…) require a
recent owner verification. PIN is stored as a salted PBKDF2 hash; the face descriptor is 24×24 greyscale statistics of
the camera frame; voice uses the enrolled voice print. Verification lasts ``VANI_OWNERLOCK_TTL`` seconds (default 180).
Everything stays local in %LOCALAPPDATA%\\Vani\\ownerlock.json; the lock only enforces once the feature is on and at
least one method (PIN / face / voice print) is enrolled (or ``VANI_OWNER_LOCK=require`` is set).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import numpy as np

from .vault import data_dir

FILE = data_dir() / "ownerlock.json"
_LOCK = threading.RLock()
_SESSION: dict = {"until": 0.0, "source": "", "count": 0}
_FAILS: dict = {"count": 0, "until": 0.0}  # PIN brute-force guard
_DEFAULT_TTL = 180

_SENSITIVE = re.compile(
    r"(?i)\b(pay|payment|payments|upi|neft|imps|transfer\s+(?:money|funds|amount)|bank|net\s?banking|withdraw|"
    r"place\s+(?:an?\s+)?order|checkout|buy|purchase|subscribe|recharge|book\s+(?:a\s+)?(?:ticket|flight|hotel|movie)|"
    r"send\s+(?:an?\s+)?(?:email|mail|message|msg|whatsapp|sms|telegram)|reply\s+to|post\s+(?:on|to)|publish|tweet|"
    r"delete\s+(?:all|my|the|this|these|files?|folder|account|memory)|format\s+(?:disk|drive|pc)|uninstall|"
    r"reset\s+(?:windows|pc|password)|change\s+(?:settings|password|pin)|set\s+(?:a\s+)?(?:password|pin)|"
    r"place\s+trade|invest|donate|confirm\s+(?:payment|order|purchase))\b")
_APPROVE_PIN = re.compile(r"^\s*(?:(?:confirm|verify|approve)\s+)?(?:owner|deep)(?:\s+lock)?\s+pin\s+(\d{4,8})\s*$", re.I)


def _truthy(name: str) -> bool:
    return str(os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on", "require", "force")


def ttl() -> int:
    try:
        return max(15, min(3600, int(os.environ.get("VANI_OWNERLOCK_TTL", str(_DEFAULT_TTL)))))
    except ValueError:
        return _DEFAULT_TTL


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, FILE)


def _feature_on() -> bool:
    try:
        from . import features
        return features.on("owner_lock")
    except Exception:
        return True


def pin_set() -> bool:
    d = _load()
    return bool(d.get("pin_hash") and d.get("pin_salt"))


def face_set() -> bool:
    return bool(_load().get("face"))


def voice_set() -> bool:
    try:
        from . import voiceprint
        return voiceprint.enrolled()
    except Exception:
        return False


def configured() -> bool:
    return pin_set() or face_set() or voice_set()


def enabled() -> bool:
    if not _feature_on():
        return False
    d = _load()
    if "enabled" in d:
        return bool(d.get("enabled"))
    return True  # feature on → default enabled (enforces once a method is set up or VANI_OWNER_LOCK=require)


def set_enabled(on: bool) -> dict:
    with _LOCK:
        d = _load()
        d["enabled"] = bool(on)
        _save(d)
    return status()


def active() -> bool:
    """True when a sensitive action must currently be verified."""
    if not enabled():
        return False
    return configured() or _truthy("VANI_OWNER_LOCK")


def _hash_pin(pin: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt, 120_000)
    return salt.hex(), h.hex()


def set_pin(pin: str) -> dict:
    pin = str(pin or "").strip()
    if not re.fullmatch(r"\d{4,8}", pin):
        raise ValueError("PIN must be 4 to 8 digits.")
    with _LOCK:
        d = _load()
        salt_hex, hash_hex = _hash_pin(pin)
        d["pin_salt"], d["pin_hash"] = salt_hex, hash_hex
        d.setdefault("enabled", True)
        _save(d)
    return status()


def clear_pin() -> bool:
    with _LOCK:
        d = _load()
        had = bool(d.pop("pin_hash", None) or d.pop("pin_salt", None))
        _save(d)
    return had


def _pin_lockout_s() -> float:
    return max(0.0, float(_FAILS.get("until", 0.0)) - time.time())


def verify_pin(pin: str) -> bool:
    d = _load()
    if not d.get("pin_hash") or not d.get("pin_salt"):
        return False
    pin = str(pin or "").strip()
    if not re.fullmatch(r"\d{4,8}", pin):
        return False
    if _pin_lockout_s() > 0:
        return False
    try:
        _, calc = _hash_pin(pin, bytes.fromhex(d["pin_salt"]))
    except Exception:
        return False
    ok = hmac.compare_digest(calc, str(d["pin_hash"]))
    with _LOCK:
        if ok:
            _FAILS.update(count=0, until=0.0)
        else:  # 5 wrong PINs → temporary lockout (env-tunable) against brute force from voice/portal
            _FAILS["count"] = int(_FAILS.get("count", 0)) + 1
            try:
                max_tries = max(3, int(os.environ.get("VANI_OWNERLOCK_MAX_TRIES", "5")))
            except ValueError:
                max_tries = 5
            if _FAILS["count"] >= max_tries:
                try:
                    lock_s = max(5, int(os.environ.get("VANI_OWNERLOCK_LOCKOUT", "60")))
                except ValueError:
                    lock_s = 60
                _FAILS.update(count=0, until=time.time() + lock_s)
    if ok:
        mark_verified("pin")
    return ok


def mark_verified(source: str = "owner", seconds: float | None = None) -> dict:
    with _LOCK:
        _SESSION["until"] = time.time() + (ttl() if seconds is None else float(seconds))
        _SESSION["source"] = str(source or "owner")[:20]
        _SESSION["count"] = int(_SESSION.get("count", 0)) + 1
    return status()


def clear_session() -> None:
    with _LOCK:
        _SESSION.update(until=0.0, source="", count=0)


def is_verified() -> bool:
    return time.time() < float(_SESSION.get("until", 0.0))


def is_sensitive(text: str) -> bool:
    return bool(_SENSITIVE.search(text or ""))


# ---------------- face (local OpenCV Haar cascade) ----------------
def _cascade():
    import cv2
    path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    c = cv2.CascadeClassifier(path)
    if c.empty():
        raise RuntimeError("OpenCV face cascade not available")
    return c


def _grab_frame():
    import cv2
    try:
        idx = int(os.environ.get("VANI_CAMERA_INDEX", "0"))
    except ValueError:
        idx = 0
    cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
    if not cap.isOpened():
        raise RuntimeError("camera could not be opened")
    try:
        for _ in range(3):
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError("camera gave no picture")
        return frame
    finally:
        cap.release()


def _face_descriptor(frame) -> list[float] | None:
    import cv2
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    faces = _cascade().detectMultiScale(cv2.equalizeHist(gray), 1.15, 5, minSize=(70, 70))
    if len(faces) == 0:
        return None
    x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
    crop = cv2.resize(gray[y:y + h, x:x + w], (24, 24), interpolation=cv2.INTER_AREA).astype(np.float32)
    crop = crop - float(crop.mean())
    n = float(np.linalg.norm(crop)) or 1.0
    return [round(float(v), 4) for v in (crop / n).reshape(-1)]


def enroll_face(frame=None) -> dict:
    frame = frame if frame is not None else _grab_frame()
    desc = _face_descriptor(frame)
    if desc is None:
        raise ValueError("No face found — look at the camera in good light and try again.")
    with _LOCK:
        d = _load()
        d["face"] = desc
        d["face_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d.setdefault("enabled", True)
        _save(d)
    return status()


def clear_face() -> bool:
    with _LOCK:
        d = _load()
        had = "face" in d
        d.pop("face", None)
        d.pop("face_at", None)
        _save(d)
    return had


def verify_face(frame=None, mark: bool = True) -> tuple[bool, float]:
    """Compare the camera frame with the enrolled face descriptor (face must be enrolled — no any-face bypass)."""
    d = _load()
    stored = d.get("face")
    if not stored:
        return False, 0.0
    frame = frame if frame is not None else _grab_frame()
    desc = _face_descriptor(frame)
    if desc is None:
        return False, 0.0
    if len(stored) != len(desc):
        return False, 0.0
    a, b = np.asarray(desc, dtype=np.float32), np.asarray(stored, dtype=np.float32)
    na, nb = float(np.linalg.norm(a)) or 1.0, float(np.linalg.norm(b)) or 1.0
    score = float(np.dot(a, b) / (na * nb))
    # Small grayscale statistics are a rough local hint only: require a clear face plus a decent correlation.
    ok = score >= 0.55
    if ok and mark:
        mark_verified("face")
    return ok, round(score, 3)


def verify_voice(audio) -> tuple[bool, float]:
    from . import voiceprint
    if not voiceprint.enrolled():
        return False, 0.0
    ok, score = voiceprint.verify(audio)
    if ok:
        mark_verified("voice")
    return ok, score


def verify_face_camera() -> tuple[bool, float]:
    return verify_face(None, mark=True)


def verify_voice_mic(seconds: float = 2.5) -> tuple[bool, float]:
    from . import voiceprint
    if not voiceprint.enrolled():
        return False, 0.0
    audio = voiceprint.capture(seconds)
    return verify_voice(audio)


# ---------------- command gate ----------------
_APPROVE_FACE = re.compile(r"^\s*(?:confirm|verify|approve)\s+(?:owner|deep)(?:\s+lock)?\s+face\s*$", re.I)
_APPROVE_VOICE = re.compile(r"^\s*(?:confirm|verify|approve)\s+(?:owner|deep)(?:\s+lock)?\s+voice\s*$", re.I)


def gate(text: str) -> str | None:
    """Check one command: None = allowed / run normally; str = answer to show instead of running the command."""
    t = (text or "").strip()
    m = _APPROVE_PIN.match(t)
    if m:
        if not pin_set():
            return "Owner lock PIN set nahi hai — portal → Privacy → Owner lock me PIN set karo."
        if _pin_lockout_s() > 0:
            return f"Bahut galat PIN — {int(_pin_lockout_s()) + 1}s ke liye locked hai. Thodi der baad try karo."
        if verify_pin(m.group(1)):
            return f"Owner verified (PIN) — ab {ttl() // 60} min tak sensitive actions allowed hain."
        if _pin_lockout_s() > 0:
            return "Galat PIN (5 attempts) — PIN verify thodi der ke liye locked hai."
        return "Galat PIN — action nahi hua. Dobara try karo."
    if _APPROVE_FACE.match(t):
        if not face_set():
            return "Face enroll nahi hai — pehle portal → Privacy → Owner lock me 'Enroll face' karo."
        try:
            ok, score = verify_face_camera()
        except Exception as e:
            return f"Face verify nahi ho paya: {type(e).__name__}: {str(e)[:90]}"
        return f"Owner verified (face, match {score:.2f})." if ok else "Face match nahi hua — phir se try karo ya PIN bolo."
    if _APPROVE_VOICE.match(t):
        if not voice_set():
            return "Voice print enrolled nahi hai — portal → Voice transcript me 'Enroll my voice' karo."
        try:
            ok, score = verify_voice_mic()
        except Exception as e:
            return f"Voice verify nahi ho paya: {type(e).__name__}: {str(e)[:90]}"
        return f"Owner verified (voice, match {score:.2f})." if ok else "Awaaz match nahi hui — phir se bolo ya PIN use karo."
    if not active():
        return None
    if not is_sensitive(t):
        return None
    if is_verified():
        return None
    return ("Ye sensitive action hai (payment/email/delete/settings) aur owner lock on hai. Pehle verify karo — "
            "portal → Privacy → Owner lock, ya bolo 'confirm owner pin <PIN>' / 'confirm owner face' / "
            "'confirm owner voice'.")


def status() -> dict:
    now = time.time()
    left = max(0.0, float(_SESSION.get("until", 0.0)) - now)
    methods = [m for m, ok in (("pin", pin_set()), ("face", face_set()), ("voice", voice_set())) if ok]
    return {"feature": _feature_on(), "enabled": enabled(), "configured": configured(),
            "active": active(), "pin_set": pin_set(), "face_set": face_set(), "voice_set": voice_set(),
            "methods": methods, "verified": left > 0, "verified_left_s": round(left, 1),
            "verified_source": _SESSION.get("source", "") if left > 0 else "", "ttl_s": ttl(),
            "verifications": int(_SESSION.get("count", 0)), "pin_locked_s": round(_pin_lockout_s(), 1),
            "face_threshold": 0.55}


def reset_for_tests() -> None:
    clear_session()
    with _LOCK:
        _FAILS.update(count=0, until=0.0)
