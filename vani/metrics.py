"""Local-only timing metrics for Deep (0.20.0).

Events are appended as JSON lines under %LOCALAPPDATA%\\Vani\\metrics\\events-YYYY-MM-DD.jsonl and kept for 14 days.
No prompts, commands, keys or screen contents are stored here — only event names, ids, durations and counts.
Nothing is sent over the network. DeepBench and the dashboard read these numbers.
"""
from __future__ import annotations

import json
import threading
import time
from collections import Counter
from pathlib import Path

from .vault import data_dir

DIR = data_dir() / "metrics"
MAX_DAYS = 14
_LOCK = threading.RLock()
_STARTS: dict[str, float] = {}


def _day(ts: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts if ts is not None else time.time()))


def _file_for(day: str) -> Path:
    return DIR / f"events-{day}.jsonl"


def _clean(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        try:
            if value != value or value in (float("inf"), float("-inf")):
                return 0
        except Exception:
            return 0
        return value
    return str(value)[:160].replace("\n", " ").replace("\r", " ")


def _prune(now: float) -> None:
    cutoff = now - MAX_DAYS * 86400
    try:
        for f in DIR.glob("events-*.jsonl"):
            day = f.stem.replace("events-", "")
            try:
                end = time.mktime(time.strptime(day, "%Y-%m-%d")) + 86400
            except Exception:
                continue
            if end < cutoff:
                try:
                    f.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def event(name: str, at: float | None = None, **fields) -> dict:
    """Append one local metric event (best-effort; never raises)."""
    ts = float(at) if at is not None else time.time()
    rec: dict = {"ts": round(ts, 3), "event": str(name)[:48]}
    for k, v in fields.items():
        if v is None or k == "ts":
            continue
        rec[str(k)[:32]] = _clean(v)
    try:
        with _LOCK:
            DIR.mkdir(parents=True, exist_ok=True)
            with _file_for(_day(ts)).open("a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _prune(ts)
    except OSError:
        pass
    return rec


def begin(kind: str, key) -> None:
    """Start a timer for (kind, key) and emit '<kind>_start'."""
    with _LOCK:
        _STARTS[f"{kind}:{key}"] = time.time()
    event(f"{kind}_start", key=str(key))


def first_action(kind: str, key, tool: str = "", **fields) -> float | None:
    """Mark the first real action of a timed unit; records latency_ms since begin(kind, key)."""
    k = f"{kind}:{key}"
    now = time.time()
    with _LOCK:
        t0 = _STARTS.get(k)
    latency = round((now - t0) * 1000.0, 1) if t0 else None
    event("first_action", at=now, kind=str(kind), key=str(key), tool=str(tool or "")[:48], latency_ms=latency, **fields)
    return latency


def finish(kind: str, key, ok: bool = True, **fields) -> float | None:
    """Finish a timed unit: emits '<kind>_done' with seconds since begin(); drops the pending timer."""
    k = f"{kind}:{key}"
    now = time.time()
    with _LOCK:
        t0 = _STARTS.pop(k, None)
    seconds = round(now - t0, 3) if t0 else None
    event(f"{kind}_done", at=now, key=str(key), ok=bool(ok), seconds=seconds, **fields)
    return seconds


def cancel(kind: str, key) -> None:
    with _LOCK:
        _STARTS.pop(f"{kind}:{key}", None)


def read(days: int = 7, now: float | None = None) -> list[dict]:
    now = float(now) if now is not None else time.time()
    days = max(1, min(int(days or 7), 90))
    out: list[dict] = []
    with _LOCK:
        for i in range(days):
            f = _file_for(_day(now - i * 86400))
            if not f.exists():
                continue
            try:
                text = f.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                try:
                    row = json.loads(line)
                except Exception:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    out.sort(key=lambda r: float(r.get("ts") or 0))
    return out


def percentile(values, p: float) -> float | None:
    vals = sorted(float(v) for v in values if isinstance(v, (int, float)))
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 2)
    k = (len(vals) - 1) * max(0.0, min(100.0, float(p))) / 100.0
    lo, hi = int(k), min(len(vals) - 1, int(k) + 1)
    return round(vals[lo] + (vals[hi] - vals[lo]) * (k - lo), 2)


def summarize_events(events: list[dict], days: int = 7) -> dict:
    """Pure summarizer over metric event dicts (used by summary() and tests)."""
    ev = Counter(str(e.get("event") or "") for e in events if isinstance(e, dict))
    done = [e for e in events if isinstance(e, dict) and e.get("event") == "task_done"]
    ok = [e for e in done if e.get("ok")]
    secs = [float(e["seconds"]) for e in done if isinstance(e.get("seconds"), (int, float))]
    fa = [e for e in events if isinstance(e, dict) and e.get("event") == "first_action"
          and isinstance(e.get("latency_ms"), (int, float))]
    ttf = [float(e["latency_ms"]) for e in fa]
    boots = [float(e["seconds"]) for e in events if isinstance(e, dict) and e.get("event") == "boot_ready"
             and isinstance(e.get("seconds"), (int, float))]
    return {
        "days": days,
        "events": sum(ev.values()),
        "event_counts": dict(ev.most_common(24)),
        "tasks_done": len(done),
        "tasks_ok": len(ok),
        "success_rate": round(100.0 * len(ok) / len(done), 1) if done else None,
        "avg_seconds": round(sum(secs) / len(secs), 2) if secs else None,
        "duration_p50_s": percentile(secs, 50),
        "first_actions": len(ttf),
        "ttfa_p50_ms": percentile(ttf, 50),
        "ttfa_p95_ms": percentile(ttf, 95),
        "ttfa_max_ms": round(max(ttf), 1) if ttf else None,
        "boots": len(boots),
        "boot_last_s": round(boots[-1], 2) if boots else None,
        "boot_p50_s": percentile(boots, 50),
    }


def summary(days: int = 7, now: float | None = None) -> dict:
    days = max(1, min(int(days or 7), 90))
    events = read(days=days, now=now)
    out = summarize_events(events, days=days)
    out["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now if now is not None else time.time()))
    out["event_counts"] = dict(list((out.get("event_counts") or {}).items())[:14])
    return out


def reset_for_tests() -> None:
    with _LOCK:
        _STARTS.clear()
        try:
            if DIR.exists():
                for f in DIR.glob("events-*.jsonl"):
                    f.unlink()
        except OSError:
            pass
