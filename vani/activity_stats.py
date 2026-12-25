"""Local-only activity stats (0.46.0 — Tier 6 polish). Reads local flow JSONs + schedules/receipts/reminders.

No telemetry, no network. Result is cached for a few seconds so dashboard polling stays cheap.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .vault import data_dir

_CACHE = {"at": 0.0, "key": "", "data": None}


def _flows_dir(flows_dir=None) -> Path:
    if flows_dir:
        return Path(flows_dir)
    try:
        from . import deskflow
        return Path(deskflow.DIR)
    except Exception:
        return data_dir() / "flows"


def stats(now=None, flows_dir=None, days: int = 7) -> dict:
    now = time.time() if now is None else float(now)
    d = _flows_dir(flows_dir)
    key = f"{d}|{int(now // 20)}|{days}"
    if _CACHE.get("data") is not None and _CACHE.get("key") == key:
        return dict(_CACHE["data"])
    since = now - max(1, int(days)) * 86400
    out = {"days": int(days), "flows": 0, "completed": 0, "failed": 0, "research_runs": 0,
           "docs": 0, "phone_files": 0, "latest": [], "recent_errors": []}
    try:
        files = sorted(d.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:400]
    except Exception:
        files = []
    for p in files:
        try:
            j = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(j, dict) or "status" not in j:
                continue
            ts = j.get("created_at") or j.get("created") or p.stat().st_mtime
            try:
                ts = float(ts)
                if ts > 1e12:
                    ts = ts / 1000.0  # ms epoch
            except Exception:
                ts = p.stat().st_mtime
            if ts < since:
                continue
            out["flows"] += 1
            st = str(j.get("status") or "")
            if st in ("completed", "done"):
                out["completed"] += 1
            elif st in ("failed", "error"):
                out["failed"] += 1
                out["recent_errors"].append({"id": j.get("id"), "recipe": j.get("recipe_id"),
                                             "title": str(j.get("title") or j.get("params", {}).get("title") or "")[:80]})
            if str(j.get("recipe_id") or "") == "auto_research_document":
                out["research_runs"] += 1
            o = j.get("outputs") or {}
            for k in ("docx", "pdf", "xlsx", "onepager", "summary", "review_summary"):
                if o.get(k):
                    out["docs"] += 1
            out["phone_files"] += len(o.get("phone_files") or [])
            if len(out["latest"]) < 6:
                out["latest"].append({"id": j.get("id"), "recipe": j.get("recipe_id"), "status": st,
                                      "title": str(j.get("title") or (j.get("params") or {}).get("title") or "")[:80],
                                      "when": time.strftime("%d %b %H:%M", time.localtime(ts))})
        except Exception:
            continue
    out["recent_errors"] = out["recent_errors"][:5]
    try:
        from . import research_schedule as rs
        sched = rs.list_schedules()
        out["schedules"] = len(sched)
        out["schedules_enabled"] = sum(1 for s in sched if s.get("enabled"))
        runs = sum(int(s.get("run_count") or 0) for s in sched)
        out["scheduled_runs"] = runs
    except Exception:
        out["schedules"], out["schedules_enabled"], out["scheduled_runs"] = 0, 0, 0
    try:
        from . import receipts
        out["receipts"] = len(receipts.list_receipts())
    except Exception:
        out["receipts"] = 0
    try:
        from . import watchers
        items = watchers.manager().items()
        out["reminders"] = len(items.get("reminders") or [])
    except Exception:
        out["reminders"] = 0
    _CACHE.update(at=now, key=key, data=out)
    return dict(out)


def text(now=None, flows_dir=None) -> str:
    s = stats(now=now, flows_dir=flows_dir)
    lines = [f"Deep activity (last {s['days']} days, local-only stats):",
             f"- Flows: {s['flows']} ({s['completed']} completed, {s['failed']} failed) · Auto Research runs: {s['research_runs']}",
             f"- Docs produced: {s['docs']} · Files sent to phone: {s['phone_files']}",
             f"- Schedules: {s['schedules_enabled']}/{s['schedules']} on · scheduled runs: {s['scheduled_runs']} · reminders: {s['reminders']} · receipts: {s['receipts']}"]
    for x in s["latest"][:4]:
        lines.append(f"- {x['when']} · {x['recipe'] or 'flow'} · {x['status']} · {x['title']}")
    for x in s["recent_errors"][:3]:
        lines.append(f"- recent error: {x['recipe'] or 'flow'} · {x['title']}")
    return "\n".join(lines)


def reset_for_tests() -> None:
    _CACHE.update(at=0.0, key="", data=None)
