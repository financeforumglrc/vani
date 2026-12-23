"""Encrypted sync across PCs: one passphrase-encrypted bundle of settings, API keys, vault facts and shortcuts.

Uses PBKDF2-HMAC-SHA256 (240k rounds) + Fernet (AES-128-CBC + HMAC). The passphrase is never stored; without
it the bundle is useless. Put the folder in OneDrive/Dropbox to sync between computers, or move the .dsync
file by hand. Only runs when enabled (Settings → Features → Encrypted sync) or when you call export/import.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import features
from .vault import data_dir

SYNC_DIR = data_dir() / "sync"
_MAGIC = b"DEEPSYNC1\n"
_ITERS = 240_000
_ENV_PREFIXES = ("VANI_", "GEMINI_", "OPENAI_", "OPENCODE_", "SENSENOVA_", "CEREBRAS_", "GROQ_", "NVIDIA_", "NEMOTRON_",
                 "OPENROUTER_", "TOGETHER_", "FIREWORKS_", "DEEPINFRA_", "SAMBANOVA_", "MISTRAL_", "XAI_",
                 "HYPERBOLIC_", "GITHUB_MODELS_", "TELEGRAM_")
_ENV_SKIP = ("VANI_SYNC_PASSPHRASE", "VANI_PHONE_TOKEN", "LANGFUSE_", "VANI_DATA_DIR", "VANI_PLUGINS_DIR")


def _fernet(passphrase: str, salt: bytes):
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    import base64
    if not passphrase or len(passphrase) < 4:
        raise ValueError("Use a passphrase of at least 4 characters.")
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=_ITERS)
    return Fernet(base64.urlsafe_b64encode(kdf.derive(passphrase.encode("utf-8"))))


def collect() -> dict:
    """Everything worth carrying to another PC (secrets included; the caller encrypts it)."""
    env = {k: v for k, v in os.environ.items()
           if v and k.startswith(_ENV_PREFIXES) and not k.startswith(_ENV_SKIP) and k != "VANI_SYNC_DIR"}
    vault_facts: dict[str, str] = {}
    try:
        from . import vault
        vault_facts = dict(vault.default_vault().list_all(limit=1000))
    except Exception as e:
        print(f"[sync] vault read: {e}")
    aliases = []
    try:
        from . import dashboard
        aliases = [{"phrase": a["phrase"], "expansion": a["expansion"]} for a in dashboard.list_aliases()]
    except Exception as e:
        print(f"[sync] aliases: {e}")
    return {"format": 1, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "env": env, "vault": vault_facts,
            "aliases": aliases}


def encrypt(payload: dict, passphrase: str, salt: bytes | None = None) -> bytes:
    salt = salt or os.urandom(16)
    token = _fernet(passphrase, salt).encrypt(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    return _MAGIC + salt + token


def decrypt(blob: bytes, passphrase: str) -> dict:
    if not blob.startswith(_MAGIC) or len(blob) < len(_MAGIC) + 16 + 32:
        raise ValueError("Not a Deep sync bundle.")
    salt, token = blob[len(_MAGIC):len(_MAGIC) + 16], blob[len(_MAGIC) + 16:]
    try:
        raw = _fernet(passphrase, salt).decrypt(token)
    except Exception as e:
        raise ValueError("Wrong passphrase or corrupted sync bundle.") from e
    data = json.loads(raw.decode("utf-8"))
    if not isinstance(data, dict) or data.get("format") != 1:
        raise ValueError("Unsupported sync bundle format.")
    return data


def export_bundle(passphrase: str) -> bytes:
    if not features.on("encrypted_sync"):
        raise RuntimeError("Encrypted sync is off. Turn it on in Settings → Features.")
    return encrypt(collect(), passphrase)


def apply_bundle(payload: dict, merge: bool = True) -> dict:
    from .config import save_setting
    envs = payload.get("env") or {}
    n_env = 0
    for k, v in envs.items():
        if k.startswith(_ENV_PREFIXES) and k not in _ENV_SKIP and isinstance(v, str):
            save_setting(k, v)
            n_env += 1
    vault_n, alias_n = 0, 0
    try:
        from . import vault
        v = vault.default_vault()
        if not merge:
            for k in list(dict(v.list_all(limit=1000))):
                v.forget(k)
        for k, val in (payload.get("vault") or {}).items():
            try:
                v.remember(k, val)
                vault_n += 1
            except Exception:
                pass
    except Exception as e:
        print(f"[sync] vault apply: {e}")
    try:
        from . import dashboard
        if not merge:
            for a in dashboard.list_aliases():
                dashboard.forget_alias(a["phrase"])
        for a in payload.get("aliases") or []:
            try:
                dashboard.learn_alias(a["phrase"], a["expansion"])
                alias_n += 1
            except Exception:
                pass
    except Exception as e:
        print(f"[sync] alias apply: {e}")
    return {"env": n_env, "vault": vault_n, "aliases": alias_n}


def sync_to_folder(folder: str | Path, passphrase: str) -> Path:
    d = Path(folder)
    d.mkdir(parents=True, exist_ok=True)
    blob = export_bundle(passphrase)
    path = d / f"deep-sync-{time.strftime('%Y%m%d-%H%M%S')}.dsync"
    path.write_bytes(blob)
    latest = d / "deep-sync-latest.dsync"
    tmp = latest.with_suffix(".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, latest)
    old = sorted(d.glob("deep-sync-*.dsync"), key=lambda p: p.stat().st_mtime, reverse=True)
    for extra in old[6:]:
        try:
            extra.unlink()
        except OSError:
            pass
    return path


def pull_from_folder(folder: str | Path, passphrase: str, merge: bool = True) -> dict:
    d = Path(folder)
    files = sorted(d.glob("deep-sync-*.dsync"), key=lambda p: p.stat().st_mtime, reverse=True) if d.is_dir() else []
    if not files:
        raise FileNotFoundError(f"No sync bundle found in {d}")
    payload = decrypt(files[0].read_bytes(), passphrase)
    res = apply_bundle(payload, merge=merge)
    res["source"] = str(files[0])
    res["created"] = payload.get("created", "")
    return res


def auto_start() -> None:
    """On app start: pull the newest bundle from VANI_SYNC_DIR (if passphrase is set), or push the first one."""
    folder = (os.environ.get("VANI_SYNC_DIR") or "").strip()
    phrase = os.environ.get("VANI_SYNC_PASSPHRASE") or ""
    if not folder or not phrase or not features.on("encrypted_sync"):
        return
    try:
        d = Path(folder)
        if any(d.glob("deep-sync-*.dsync")):
            res = pull_from_folder(d, phrase)
            print(f"[sync] imported {res['env']} settings, {res['vault']} vault facts, {res['aliases']} shortcuts")
        else:
            p = sync_to_folder(d, phrase)
            print(f"[sync] first encrypted sync bundle written: {p}")
    except Exception as e:
        print(f"[sync] {type(e).__name__}: {str(e)[:140]}")


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    if not features.on("encrypted_sync"):
        return "Encrypted sync is off. Turn it on in Settings → Features."
    phrase = (extra or "").strip() or (os.environ.get("VANI_SYNC_PASSPHRASE") or "").strip()
    folder = (os.environ.get("VANI_SYNC_DIR") or "").strip() if action in ("push_env", "pull_env") else (arg or "").strip()
    try:
        if action in ("push_env", "push"):
            if not folder:
                return "Tell me the sync folder, e.g. 'export encrypted sync to OneDrive/DeepSync' (and set VANI_SYNC_PASSPHRASE or add 'with passphrase <phrase>')."
            if not phrase:
                return "Set VANI_SYNC_PASSPHRASE in .env (or say 'with passphrase …') so the bundle can be encrypted."
            p = sync_to_folder(folder, phrase)
            return f"Encrypted sync bundle written: {p}. Copy the folder to your other PC and import with the same passphrase."
        if action in ("pull_env", "pull"):
            if not folder:
                return "Tell me the sync folder, e.g. 'import encrypted sync from OneDrive/DeepSync'."
            if not phrase:
                return "Set VANI_SYNC_PASSPHRASE in .env (or say 'with passphrase …')."
            res = pull_from_folder(folder, phrase)
            return (f"Imported encrypted sync from {res['source']}: {res['env']} setting(s), {res['vault']} vault "
                    f"fact(s), {res['aliases']} shortcut(s). Restart Deep to apply AI/voice settings.")
        if action == "status":
            return ("Encrypted sync is ON. Folder: " + ((os.environ.get("VANI_SYNC_DIR") or "(not set: VANI_SYNC_DIR)") +
                                                       " | Passphrase: " + ("set" if os.environ.get("VANI_SYNC_PASSPHRASE") else "not set (VANI_SYNC_PASSPHRASE)")))
    except Exception as e:
        return f"Encrypted sync failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that sync command."
