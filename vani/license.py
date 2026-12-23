"""Offline licence keys (Ed25519 signed, no server call). Free tier keeps every feature; Pro is a signed badge.

Key format: DEEP-<urlsafe_b64(payload JSON)>.<urlsafe_b64(Ed25519 signature)>
Payload: {"email": "...", "tier": "pro", "issued": "YYYY-MM-DD", "expires": "YYYY-MM-DD" or null, "license_id": "..."}

Creating keys (for the vendor / yourself):
  - Vendor wide: set VANI_LICENSE_PRIVATE_KEY (base64 raw Ed25519 private key) when issuing and
    VANI_LICENSE_PUBLIC_KEY (hex raw public key) on the PCs that verify.
  - Local quick start: python -c "from vani import license; print(license.issue('me@example.com'))" creates a
    local signing key in %LOCALAPPDATA%\\Vani\\license_signing.key and verifies against it on this PC.
Activate: Settings? no — say 'activate license DEEP-...' or set VANI_LICENSE_KEY. Switch: Settings → Features.
"""
from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

from . import features
from .vault import data_dir

FILE = data_dir() / "license.json"
SIGN_KEY_FILE = data_dir() / "license_signing.key"
SIGN_PUB_FILE = data_dir() / "license_signing.pub"
# Verification-only public key embedded for vendor builds (private key is not shipped in the repo).
EMBEDDED_PUBLIC_HEX = "b7a05ffd67ee158c79d78a3d3439f8721b45a833ec59cd4179214e6ba8e78b1a"


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64d(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _public_candidates() -> list[str]:
    out = []
    env_pub = (os.environ.get("VANI_LICENSE_PUBLIC_KEY") or "").strip()
    if env_pub:
        out.append(env_pub)
    try:
        if SIGN_PUB_FILE.is_file():
            out.append(SIGN_PUB_FILE.read_text(encoding="utf-8").strip())
    except OSError:
        pass
    if EMBEDDED_PUBLIC_HEX:
        out.append(EMBEDDED_PUBLIC_HEX)
    return [x for x in out if x]


def _private_from_env() -> bytes | None:
    v = (os.environ.get("VANI_LICENSE_PRIVATE_KEY") or "").strip()
    if not v:
        return None
    try:
        raw = _b64d(v)
        if len(raw) == 32:
            return raw
    except Exception:
        pass
    return None


def _local_private() -> bytes | None:
    try:
        if SIGN_KEY_FILE.is_file():
            raw = _b64d(SIGN_KEY_FILE.read_text(encoding="utf-8").strip())
            if len(raw) == 32:
                return raw
    except Exception:
        pass
    return None


def _pub_from_priv(priv: bytes) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    return Ed25519PrivateKey.from_private_bytes(priv).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()


def issue(email: str, tier: str = "pro", days: int | None = None, private_key: bytes | str | None = None,
          license_id: str | None = None) -> str:
    """Sign a licence key. Uses the given/env/local private key; creates a local signing key on first use."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = None
    if isinstance(private_key, bytes):
        raw = private_key
    elif isinstance(private_key, str) and private_key.strip():
        raw = _b64d(private_key.strip())
    raw = raw or _private_from_env() or _local_private()
    if raw is None:
        raw = os.urandom(32)
        SIGN_KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        SIGN_KEY_FILE.write_text(_b64e(raw), encoding="utf-8")
        try:
            SIGN_PUB_FILE.write_text(_pub_from_priv(raw), encoding="utf-8")
        except OSError:
            pass
    payload = {"email": (email or "").strip()[:120] or "local-user", "tier": (tier or "pro").strip().lower()[:16],
               "issued": time.strftime("%Y-%m-%d"),
               "expires": time.strftime("%Y-%m-%d", time.localtime(time.time() + days * 86400)) if days else None,
               "license_id": license_id or f"lic-{int(time.time()) % 10**8}"}
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    sig = Ed25519PrivateKey.from_private_bytes(raw).sign(body)
    return "DEEP-" + _b64e(body) + "." + _b64e(sig)


def verify(licence: str, public_key_hex: str | None = None, now: float | None = None) -> dict:
    """Verify a licence key offline. Returns the payload or raises ValueError."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.exceptions import InvalidSignature
    s = (licence or "").strip().strip("\"'")
    if s.lower().startswith("deep-"):
        s = s[5:]
    if "." not in s:
        raise ValueError("This is not a Deep licence key (expected DEEP-...).")
    body_s, sig_s = s.rsplit(".", 1)
    try:
        body, sig = _b64d(body_s), _b64d(sig_s)
    except Exception as e:
        raise ValueError("The licence key is damaged.") from e
    pubs = [public_key_hex] if public_key_hex else _public_candidates()
    verified = False
    for hx in pubs:
        try:
            Ed25519PublicKey.from_public_bytes(bytes.fromhex(hx.strip())).verify(sig, body)
            verified = True
            break
        except (InvalidSignature, ValueError):
            continue
    if not verified:
        raise ValueError("The licence signature is not valid for this Deep build.")
    try:
        payload = json.loads(body.decode("utf-8"))
    except Exception as e:
        raise ValueError("The licence payload is not readable.") from e
    if not isinstance(payload, dict):
        raise ValueError("The licence payload is not valid.")
    exp = payload.get("expires")
    if exp:
        try:
            end = time.mktime(time.strptime(exp, "%Y-%m-%d")) + 86400
            if (now if now is not None else time.time()) > end:
                raise ValueError(f"The licence expired on {exp}.")
        except ValueError as e:
            if "expired" in str(e):
                raise
            raise ValueError("The licence expiry date is not valid.")
    return payload


def activate(licence: str, public_key_hex: str | None = None) -> dict:
    payload = verify(licence, public_key_hex)
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps({"licence": licence.strip(), "activated": time.strftime("%Y-%m-%d %H:%M:%S")}, indent=1),
                    encoding="utf-8")
    return payload


def deactivate() -> bool:
    try:
        FILE.unlink()
        return True
    except OSError:
        return False


def status(now: float | None = None) -> dict:
    if not features.on("licensing"):
        return {"valid": False, "tier": "free", "reason": "Licensing is off in Settings → Features."}
    env_key = (os.environ.get("VANI_LICENSE_KEY") or "").strip()
    stored = env_key
    if not stored:
        try:
            stored = (json.loads(FILE.read_text(encoding="utf-8")).get("licence") or "").strip()
        except Exception:
            stored = ""
    if not stored:
        return {"valid": False, "tier": "free", "reason": "No licence activated (free tier: all features work)."}
    try:
        payload = verify(stored, now=now)
        return {"valid": True, "tier": payload.get("tier", "pro"), "email": payload.get("email", ""),
                "expires": payload.get("expires"), "license_id": payload.get("license_id", ""), "reason": ""}
    except Exception as e:
        return {"valid": False, "tier": "free", "reason": str(e)[:160]}


def is_pro() -> bool:
    return bool(status().get("valid"))


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    if not features.on("licensing"):
        return "Licensing is off. Turn it on in Settings → Features."
    try:
        if action == "status":
            st = status()
            if st["valid"]:
                return (f"Deep {st['tier'].title()} licence active ({st.get('email')})"
                        + (f", expires {st['expires']}" if st.get("expires") else ", no expiry") + ".")
            return f"Free tier ({st['reason']}). All built-in features work; Pro licence is an optional signed badge."
        if action == "activate":
            if not (arg or "").strip():
                return "Give me the licence key: activate license DEEP-…"
            payload = activate(arg or "")
            return f"Licence activated: {payload.get('tier', 'pro')} for {payload.get('email', '')}" + \
                   (f", expires {payload['expires']}." if payload.get("expires") else ".")
        if action == "deactivate":
            return "Licence deactivated." if deactivate() else "No licence was saved."
        if action == "issue":
            email = (arg or "").strip() or "local-user"
            key = issue(email)
            return f"Local licence issued for {email}: {key}\n(Say 'activate license <key>' to store it.)"
    except Exception as e:
        return f"Licensing: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that licence command."
