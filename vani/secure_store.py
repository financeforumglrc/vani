"""Optional at-rest encryption for local Deep files (0.46.0 — Tier 4).

AES-256-GCM via `cryptography` (already a Deep dependency). Key comes from VANI_LOCAL_PASSPHRASE (scrypt)
or, when no passphrase is set, a random 256-bit key file %LOCALAPPDATA%\\Vani\\local.key (created on first use).
Encrypted file format: b"DEEPENC1" + 16-byte salt + 12-byte nonce + ciphertext+tag. Original stays untouched
unless remove_original=True; decrypt writes the original name (or given output). Nothing leaves the PC.
"""
from __future__ import annotations

import os
import secrets
import time
from pathlib import Path

from .vault import data_dir

MAGIC = b"DEEPENC1"
KEY_FILE = data_dir() / "local.key"


def _key_file() -> Path:
    return Path(KEY_FILE)


def _device_key(create: bool = True) -> bytes:
    p = _key_file()
    try:
        b = p.read_bytes()
        if len(b) == 32:
            return b
    except OSError:
        pass
    if not create:
        raise FileNotFoundError(f"Local encryption key nahi hai: {p}")
    k = secrets.token_bytes(32)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(k)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return k


def _derive(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    kdf = Scrypt(salt=salt, length=32, n=2 ** 14, r=8, p=1)
    return kdf.derive(str(passphrase).encode("utf-8"))


def passphrase_from_env(explicit: str | None = None) -> str:
    if explicit is not None:
        return str(explicit)
    return str(os.environ.get("VANI_LOCAL_PASSPHRASE") or os.environ.get("VANI_LOCAL_KEY") or "")


def encrypt_bytes(data: bytes, passphrase: str | None = None) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    pw = passphrase_from_env(passphrase)
    salt = secrets.token_bytes(16)
    key = _derive(pw, salt) if pw else _device_key(True)
    nonce = secrets.token_bytes(12)
    ct = AESGCM(key).encrypt(nonce, bytes(data), MAGIC)
    return MAGIC + salt + nonce + ct


def decrypt_bytes(blob: bytes, passphrase: str | None = None) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = bytes(blob or b"")
    if len(raw) < len(MAGIC) + 16 + 12 + 16 or not raw.startswith(MAGIC):
        raise ValueError("Ye Deep encrypted file nahi lagti (magic header missing).")
    salt = raw[len(MAGIC):len(MAGIC) + 16]
    nonce = raw[len(MAGIC) + 16:len(MAGIC) + 28]
    ct = raw[len(MAGIC) + 28:]
    pw = passphrase_from_env(passphrase)
    key = _derive(pw, salt) if pw else _device_key(False)
    try:
        return AESGCM(key).decrypt(nonce, ct, MAGIC)
    except Exception:
        raise ValueError("Decrypt fail — galat passphrase ya file corrupt hai.")


def is_encrypted(path) -> bool:
    try:
        with open(str(path), "rb") as f:
            return f.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def encrypt_path(path, passphrase: str | None = None, out_path=None, remove_original: bool = False) -> dict:
    p = Path(str(path)).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"File nahi mili: {p}"}
    if is_encrypted(p):
        return {"ok": False, "error": "File pehle se encrypted hai."}
    out = Path(out_path) if out_path else p.with_name(p.name + ".enc")
    try:
        blob = encrypt_bytes(p.read_bytes(), passphrase)
        tmp = out.with_name(out.name + f".{os.getpid()}.{time.time_ns()}.tmp")
        tmp.write_bytes(blob)
        os.replace(tmp, out)
        if remove_original:
            try:
                p.unlink()
            except OSError:
                pass
        mode = "passphrase" if passphrase_from_env(passphrase) else "device-key"
        return {"ok": True, "path": str(out), "bytes": out.stat().st_size, "mode": mode,
                "removed_original": bool(remove_original and not p.exists()),
                "message": f"Encrypted ({mode}) → {out} ({out.stat().st_size:,} bytes)"
                           + (" · original hata diya" if remove_original and not p.exists() else "")}
    except Exception as e:
        return {"ok": False, "error": f"Encrypt fail: {type(e).__name__}: {str(e)[:140]}"}


def decrypt_path(path, passphrase: str | None = None, out_path=None, remove_original: bool = False) -> dict:
    p = Path(str(path)).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"File nahi mili: {p}"}
    if not is_encrypted(p):
        return {"ok": False, "error": "Ye encrypted .enc file nahi hai."}
    if out_path:
        out = Path(out_path)
    else:
        name = p.name[:-4] if p.name.lower().endswith(".enc") else p.name + ".dec"
        out = p.with_name(name)
    if out.exists() and Path(out) != p:
        return {"ok": False, "error": f"Output pehle se hai: {out} (rename karo ya .enc hatao)."}
    try:
        data = decrypt_bytes(p.read_bytes(), passphrase)
    except Exception as e:
        return {"ok": False, "error": str(e)[:180]}
    try:
        tmp = out.with_name(out.name + f".{os.getpid()}.{time.time_ns()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        if remove_original:
            try:
                p.unlink()
            except OSError:
                pass
        return {"ok": True, "path": str(out), "bytes": len(data),
                "message": f"Decrypted → {out} ({len(data):,} bytes)" + (" · .enc hata di" if remove_original and not p.exists() else "")}
    except Exception as e:
        return {"ok": False, "error": f"Decrypt write fail: {type(e).__name__}: {str(e)[:120]}"}


def summary() -> str:
    mode = "passphrase (VANI_LOCAL_PASSPHRASE)" if passphrase_from_env() else f"device key ({_key_file()})"
    return (f"Local file encryption ON demand: 'encrypt file \"path\"' / 'decrypt file \"path.enc\"' — AES-256-GCM, key: {mode}.")
