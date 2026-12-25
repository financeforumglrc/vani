"""Paired phone devices + per-device revoke (0.46.0 — Tier 4 security).

Storage: %LOCALAPPDATA%\\Vani\\phone_devices.json (atomic write, Windows PermissionError retry).
The phone app sends X-Deep-Device (stable random id) + X-Deep-Device-Name; every authenticated API call
touches the record (first_seen / last_seen / ip / name). A revoked device id is refused with 401 even when
the shared pairing token is still valid, until the owner restores it. Nothing is sent to any server.
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from .vault import data_dir

FILE = data_dir() / "phone_devices.json"
_LOCK = threading.RLock()


def _file() -> Path:
    return Path(FILE)


def _load() -> dict:
    import json
    try:
        d = json.loads(_file().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _save(d: dict) -> None:
    import json
    p = _file()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    last = None
    for _ in range(60):
        try:
            os.replace(tmp, p)
            return
        except PermissionError as e:  # dashboard poll may be reading at the same instant
            last = e
            time.sleep(0.025)
    try:
        tmp.unlink()
    except OSError:
        pass
    if last:
        raise last


def clean_id(raw) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "", str(raw or "").strip())[:64]
    return s


def clean_name(raw) -> str:
    s = re.sub(r"[^\w .()+\-]+", " ", str(raw or "").strip(), flags=re.U)
    return " ".join(s.split())[:60]


def _view(rec: dict) -> dict:
    out = dict(rec)
    out["revoked"] = bool(rec.get("revoked"))
    return out


def list_devices() -> list[dict]:
    with _LOCK:
        d = _load()
    rows = [_view(v) for v in d.values() if isinstance(v, dict) and v.get("id")]
    rows.sort(key=lambda r: (-float(r.get("last_seen") or 0), str(r.get("id"))))
    return rows


def get(device_id) -> dict | None:
    did = clean_id(device_id)
    if not did:
        return None
    with _LOCK:
        rec = _load().get(did)
    return _view(rec) if isinstance(rec, dict) else None


def touch(device_id, name: str = "", ip: str = "", throttle_s: float = 0.0) -> dict:
    """Record/refresh a paired phone. Keeps revoked flag; first_seen never changes.
    throttle_s avoids a JSON write on every 2 s page poll (last_seen/ip still refreshed every interval)."""
    did = clean_id(device_id)
    if not did:
        raise ValueError("device id chahiye")
    now = time.time()
    nm = clean_name(name)
    with _LOCK:
        d = _load()
        rec = d.get(did) if isinstance(d.get(did), dict) else {}
        if (throttle_s > 0 and rec.get("last_seen") and now - float(rec.get("last_seen") or 0) < float(throttle_s)
                and (not nm or rec.get("name") == nm) and (not ip or rec.get("last_ip") == str(ip)[:45])):
            rec["id"] = did
            return _view(rec)
        rec["id"] = did
        rec["first_seen"] = float(rec.get("first_seen") or now)
        rec["last_seen"] = now
        if nm:
            rec["name"] = nm
        elif not rec.get("name"):
            rec["name"] = did
        if ip:
            rec["last_ip"] = str(ip)[:45]
        rec["seen_count"] = int(rec.get("seen_count") or 0) + 1
        d[did] = rec
        _save(d)
        return _view(rec)


def set_revoked(device_id, revoked: bool = True) -> dict | None:
    did = clean_id(device_id)
    if not did:
        return None
    with _LOCK:
        d = _load()
        rec = d.get(did)
        if not isinstance(rec, dict):
            return None
        rec["revoked"] = bool(revoked)
        rec["revoked_at"] = time.time() if revoked else 0.0
        d[did] = rec
        _save(d)
        return _view(rec)


def revoke(device_id) -> dict | None:
    return set_revoked(device_id, True)


def restore(device_id) -> dict | None:
    return set_revoked(device_id, False)


def remove(device_id) -> bool:
    did = clean_id(device_id)
    with _LOCK:
        d = _load()
        if did not in d:
            return False
        d.pop(did, None)
        _save(d)
        return True


def is_revoked(device_id) -> bool:
    did = clean_id(device_id)
    if not did:
        return False
    with _LOCK:
        rec = _load().get(did)
    return bool(isinstance(rec, dict) and rec.get("revoked"))


def summary() -> dict:
    rows = list_devices()
    return {"count": len(rows), "revoked": sum(1 for r in rows if r.get("revoked")),
            "devices": rows[:20]}


def reset_for_tests(path=None) -> None:
    global FILE
    if path is not None:
        FILE = Path(path)
    with _LOCK:
        try:
            _file().unlink()
        except OSError:
            pass
