"""Crash-proof task journal (0.38.0): long tasks survive Deep restarts, crashes and PC reboots.

Every AI task writes a lightweight checkpoint after each step to ``%LOCALAPPDATA%\\Vani\\tasks\\<id>.json``
(local only, never uploaded, never committed).  If Deep is killed mid-task the record stays ``running``;
on the next start it becomes ``interrupted`` and is auto-resumed (up to ``VANI_TASK_RESUME_MAX`` attempts,
default 3, within ``VANI_TASK_RESUME_MAX_AGE_H`` hours, default 24).  When the task finishes/stops/is
discarded the record is marked terminal so it is never replayed.

Design rules:
- No secrets are stored here beyond the task's own conversation (system prompt / tool output / page state),
  which already exists in memory while the task runs.  Screenshot base64 is stripped to ``[screenshot omitted]``
  so checkpoints stay small and contain no images.
- Manual resume always works (even after the auto-attempt cap); ``discard`` clears an interrupted task so the
  user stays in control.
- Atomic writes (tmp + replace) so a crash during checkpoint save never corrupts the previous checkpoint.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from pathlib import Path

from .vault import data_dir

# Overridable in tests (conftest / monkeypatch).  None = <data_dir>/tasks.
DIR: Path | None = None
LOCK = threading.RLock()

MAX_MESSAGES = 140
MAX_TEXT = 4000
MAX_COMMAND = 4000
MAX_RECENT = 8
MAX_FILES = 60
TERMINAL_DAYS = 7

_TERMINAL = ("done", "stopped", "failed", "timeout", "discarded", "blocked")
_ACTIVE = ("queued", "running", "resuming")
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,80}$")


def _now() -> float:
    return time.time()


def tasks_dir() -> Path:
    base = DIR if DIR is not None else (data_dir() / "tasks")
    p = Path(base)
    p.mkdir(parents=True, exist_ok=True)
    return p


def _file(ident: str) -> Path | None:
    ident = str(ident or "").strip()
    if not _ID_RE.fullmatch(ident):
        return None
    return tasks_dir() / f"{ident}.json"


def _env_int(name: str, default: int) -> int:
    try:
        return max(0, int(os.environ.get(name) or default))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    try:
        return max(0.0, float(os.environ.get(name) or default))
    except (TypeError, ValueError):
        return default


def enabled() -> bool:
    """Feature switch VANI_TASK_RESUME (default ON)."""
    try:
        from . import features
        return bool(features.on("task_resume"))
    except Exception:
        return True


def max_resumes() -> int:
    return max(1, _env_int("VANI_TASK_RESUME_MAX", 3))


def max_age_h() -> float:
    return max(0.1, _env_float("VANI_TASK_RESUME_MAX_AGE_H", 24.0))


def clean_messages(messages) -> list[dict]:
    """JSON-safe copy of the agent messages with image payloads stripped and oversize text capped."""
    if not isinstance(messages, list):
        return []
    out: list[dict] = []
    for m in messages[-MAX_MESSAGES:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "")
        if role not in ("system", "user", "assistant", "tool"):
            continue
        c = m.get("content")
        if isinstance(c, list):
            parts = []
            for part in c:
                if not isinstance(part, dict):
                    continue
                kind = part.get("type")
                if kind == "text":
                    parts.append(str(part.get("text") or "")[:MAX_TEXT])
                elif kind in ("image_url", "image", "input_image"):
                    parts.append("[screenshot omitted]")
            text = "\n".join(p for p in parts if p)[: MAX_TEXT * 2]
        elif isinstance(c, str):
            text = c[: MAX_TEXT * 2]
        else:
            text = ""
        nm = {"role": role, "content": text}
        calls = m.get("tool_calls")
        if isinstance(calls, list) and calls:
            nm["tool_calls"] = calls[:16]
        if m.get("tool_call_id"):
            nm["tool_call_id"] = str(m["tool_call_id"])[:120]
        if m.get("name"):
            nm["name"] = str(m["name"])[:80]
        if m.get("reasoning_content"):
            nm["reasoning_content"] = str(m["reasoning_content"])[:2000]
        out.append(nm)
    return out


def _read(path: Path) -> dict | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and d.get("id") else None
    except Exception:
        return None


def _write(rec: dict) -> None:
    path = _file(str(rec.get("id") or ""))
    if path is None:
        return
    rec["updated"] = _now()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def load(ident: str) -> dict | None:
    path = _file(ident)
    if path is None or not path.is_file():
        return None
    with LOCK:
        return _read(path)


def _all() -> list[dict]:
    out: list[dict] = []
    try:
        folder = tasks_dir()
    except Exception:
        return out
    for p in folder.glob("*.json"):
        r = _read(p)
        if r:
            out.append(r)
    out.sort(key=lambda r: float(r.get("updated") or r.get("created") or 0), reverse=True)
    return out


def create(command: str, hint: str = "", source: str = "task", status: str = "queued") -> str:
    """Create a queued checkpoint for a new task. Returns '' when journaling is disabled/empty."""
    if not enabled():
        return ""
    text = str(command or "").strip()
    if not text:
        return ""
    now = _now()
    ident = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    try:
        try:
            from . import __version__ as ver
        except Exception:
            ver = ""
        rec = {
            "id": ident, "command": text[:MAX_COMMAND], "hint": str(hint or "")[:MAX_TEXT],
            "source": str(source or "task")[:40], "created": now, "updated": now, "started": 0.0,
            "step": 0, "status": status if status in _ACTIVE else "queued", "resume_count": 0,
            "answer": "", "messages": [], "failed": [], "unverified": [], "mode": "", "app_in": "",
            "app_steps": [], "pid": os.getpid(), "version": str(ver),
        }
        with LOCK:
            _write(rec)
            _prune()
        return ident
    except Exception as e:
        print(f"[resume] could not create checkpoint: {type(e).__name__}: {e}")
        return ""


def save(ident: str, **snap) -> dict | None:
    """Update a checkpoint (messages/step/status/etc.). Never raises for a missing/bad id."""
    if not ident:
        return None
    path = _file(ident)
    if path is None:
        return None
    with LOCK:
        rec = _read(path) if path.is_file() else None
        if rec is None or rec.get("status") in _TERMINAL:
            return rec  # terminal records are final: late/interrupted checkpoints never resurrect them
        if snap.get("messages") is not None:
            rec["messages"] = clean_messages(snap.get("messages"))
        for key in ("step", "failed", "unverified", "answer", "app_in", "mode"):
            if key in snap and snap.get(key) is not None:
                rec[key] = snap.get(key)
        if "app_steps" in snap and isinstance(snap.get("app_steps"), list):
            rec["app_steps"] = snap.get("app_steps")[:80]
        if "answer" in snap and isinstance(rec.get("answer"), str):
            rec["answer"] = rec["answer"][:MAX_TEXT]
        st = str(snap.get("status") or "").strip()
        if st in _ACTIVE or st in _TERMINAL or st == "interrupted":
            rec["status"] = st
        if rec.get("status") in ("running", "resuming") and not rec.get("started"):
            rec["started"] = _now()
        try:
            _write(rec)
        except Exception as e:
            print(f"[resume] checkpoint save failed: {type(e).__name__}: {e}")
            return None
        return rec


def finish(ident: str, status: str = "done", answer: str = "") -> dict | None:
    """Mark a task terminal so it is never replayed (done/stopped/failed/timeout/blocked/discarded)."""
    if not ident:
        return None
    st = str(status or "done").strip()
    if st not in _TERMINAL:
        st = "done"
    path = _file(ident)
    if path is None:
        return None
    with LOCK:
        rec = _read(path) if path.is_file() else None
        if rec is None or rec.get("status") in _TERMINAL:
            return rec
        rec["status"] = st
        rec["answer"] = str(answer or rec.get("answer") or "")[:MAX_TEXT]
        rec["finished"] = _now()
        try:
            _write(rec)
            _prune()
        except Exception as e:
            print(f"[resume] finish save failed: {type(e).__name__}: {e}")
        return rec


def mark_boot() -> list[dict]:
    """At app boot: records left queued/running/resuming by a dead process become interrupted."""
    changed: list[dict] = []
    with LOCK:
        for rec in _all():
            if rec.get("status") in _ACTIVE:
                rec["status"] = "interrupted"
                rec["interrupted_at"] = _now()
                try:
                    _write(rec)
                except Exception:
                    continue
                changed.append(rec)
    changed.sort(key=lambda r: float(r.get("created") or 0))
    return changed


def interrupted() -> list[dict]:
    return sorted((r for r in _all() if r.get("status") == "interrupted"),
                  key=lambda r: float(r.get("created") or 0))


def _age_s(rec: dict) -> float:
    return max(0.0, _now() - float(rec.get("updated") or rec.get("created") or _now()))


def is_resumable(rec: dict | None) -> bool:
    if not rec or rec.get("status") != "interrupted":
        return False
    if int(rec.get("resume_count") or 0) >= max_resumes():
        return False
    return _age_s(rec) <= max_age_h() * 3600.0


def resume_candidates() -> list[dict]:
    if not enabled():
        return []
    return [r for r in interrupted() if is_resumable(r)]


def take_resume(ident: str, manual: bool = False) -> dict:
    """Claim an interrupted task for resume. Auto mode enforces the attempt cap + max age."""
    rec = load(ident)
    if rec is None:
        return {"ok": False, "error": "Task checkpoint nahi mila."}
    if rec.get("status") != "interrupted" and not (manual and rec.get("status") in _ACTIVE):
        return {"ok": False, "error": "Ye task ab adhura nahi hai (already complete/stopped)."}
    if not manual and not is_resumable(rec):
        if int(rec.get("resume_count") or 0) >= max_resumes():
            return {"ok": False, "error": f"Auto-resume limit ({max_resumes()} attempts) poora ho gaya — manually Resume dabao."}
        return {"ok": False, "error": "Checkpoint bahut purana hai — manually Resume dabao."}
    with LOCK:
        rec = load(ident) or rec
        rec["resume_count"] = int(rec.get("resume_count") or 0) + 1
        rec["status"] = "resuming"
        rec["last_resume_at"] = _now()
        _write(rec)
        return {**rec, "ok": True}


def discard(ident: str | None = None) -> list[str]:
    """Discard one interrupted task or all of them. Returns the ids that were discarded."""
    out: list[str] = []
    with LOCK:
        recs = [load(ident)] if ident else [r for r in _all() if r.get("status") in ("interrupted",) or r.get("status") in _ACTIVE]
        for rec in recs:
            if not rec:
                continue
            if rec.get("status") in _TERMINAL:
                continue
            rec["status"] = "discarded"
            rec["answer"] = str(rec.get("answer") or "")[:MAX_TEXT] or "Discarded by user"
            rec["finished"] = _now()
            try:
                _write(rec)
                out.append(str(rec.get("id")))
            except Exception:
                continue
    return out


def public(rec: dict) -> dict:
    created = float(rec.get("created") or 0)
    updated = float(rec.get("updated") or created)
    try:
        stamp = time.strftime("%H:%M:%S", time.localtime(updated)) if updated else ""
    except Exception:
        stamp = ""
    return {
        "id": str(rec.get("id") or ""),
        "command": str(rec.get("command") or "")[:320],
        "step": int(rec.get("step") or 0),
        "status": str(rec.get("status") or ""),
        "resume_count": int(rec.get("resume_count") or 0),
        "max_resumes": max_resumes(),
        "resumable": bool(rec.get("status") == "interrupted" and is_resumable(rec)),
        "updated": updated,
        "updated_text": stamp,
        "age_s": int(max(0.0, _now() - updated)),
        "elapsed_s": int(max(0.0, updated - created)) if created else 0,
        "answer": str(rec.get("answer") or "")[:240],
        "version": str(rec.get("version") or ""),
    }


def summary(limit: int = MAX_RECENT) -> dict:
    recs = _all()
    inter = [r for r in recs if r.get("status") == "interrupted"]
    recent = [r for r in recs if r.get("status") in _TERMINAL][:limit]
    return {
        "enabled": enabled(),
        "auto_resume": True,
        "max_resumes": max_resumes(),
        "max_age_h": max_age_h(),
        "counts": {
            "interrupted": len(inter),
            "resumable": sum(1 for r in inter if is_resumable(r)),
            "resumed": sum(1 for r in recs if int(r.get("resume_count") or 0) > 0),
            "done": sum(1 for r in recs if r.get("status") == "done"),
            "total": len(recs),
        },
        "interrupted": [public(r) for r in inter],
        "recent": [public(r) for r in recent],
    }


def _prune() -> None:
    """Keep the folder small: delete old terminal checkpoints and cap total files."""
    try:
        folder = tasks_dir()
    except Exception:
        return
    cutoff = _now() - TERMINAL_DAYS * 86400.0
    entries: list[tuple[float, Path, dict | None]] = []
    for p in folder.glob("*.json"):
        r = _read(p)
        if r and r.get("status") in _TERMINAL and float(r.get("finished") or r.get("updated") or 0) < cutoff:
            try:
                p.unlink()
            except Exception:
                pass
            continue
        entries.append((float((r or {}).get("updated") or 0), p, r))
    if len(entries) <= MAX_FILES:
        return
    entries.sort(key=lambda x: x[0])
    for _, p, r in entries[: len(entries) - MAX_FILES]:
        if (r or {}).get("status") in _TERMINAL:  # never delete active checkpoints
            try:
                p.unlink()
            except Exception:
                pass


def reset_for_tests() -> None:
    """Used by tests with DIR pointing at a temp folder."""
    try:
        folder = tasks_dir()
    except Exception:
        return
    for p in folder.glob("*.json"):
        try:
            p.unlink()
        except Exception:
            pass
