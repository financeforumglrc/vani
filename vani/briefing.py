"""Local proactive assistant: the morning briefing (reminders, routines, job follow-ups, task health, sources).

Everything here is computed on this PC with zero AI calls and zero cost. Used by the local quick command
("morning briefing" / "brief me" / "aaj ki briefing") and the portal's Today tab.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

FOLLOWUP_DAYS = 7
STALE_SOURCE_HOURS = 24


def _parse_ts(text: str) -> datetime | None:
    try:
        return datetime.strptime(str(text or "")[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None


def _owner_name() -> str:
    try:
        from . import owner
        return owner.OWNER_NAME
    except Exception:
        return "Owner"


def morning_briefing(now: datetime | None = None) -> dict:
    """Build the briefing as a dict (structured data + ready-to-say ``text``)."""
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    hour = now.hour
    part = "Good morning" if hour < 12 else ("Good afternoon" if hour < 17 else "Good evening")
    name = _owner_name()

    # ---- reminders, routines, watchers ----
    reminders: list[dict] = []
    routines: list[dict] = []
    watchers: list[dict] = []
    try:
        from . import watchers as _w
        items = _w.manager().items()
        for r in items.get("reminders", []):
            try:
                due = datetime.fromtimestamp(float(r.get("due", 0)))
            except Exception:
                continue
            reminders.append({"id": r.get("id"), "text": r.get("text", ""), "due": due.strftime("%Y-%m-%d %H:%M"),
                              "due_epoch": due.timestamp(), "today": due.strftime("%Y-%m-%d") == today,
                              "overdue": due.timestamp() < now.timestamp()})
        reminders.sort(key=lambda r: r["due_epoch"])
        weekday = now.weekday()
        for r in items.get("routines", []):
            days = r.get("days")
            if r.get("enabled", True) and (not days or weekday in days):
                routines.append({"id": r.get("id"), "name": r.get("name", ""), "time": r.get("time", ""),
                                 "command": r.get("command", ""), "days": days})
        routines.sort(key=lambda r: r.get("time", ""))
        for w in items.get("watchers", []):
            watchers.append({"id": w.get("id"), "name": w.get("name", ""), "url": w.get("url", "")})
    except Exception as e:
        print(f"[briefing] watchers: {e}")

    # ---- job applications + follow-ups ----
    jobs: list[dict] = []
    followups: list[dict] = []
    try:
        from . import career
        for a in career.list_applications():
            applied = _parse_ts(a.get("applied_at", ""))
            age = max(0, (now - applied).days) if applied else 0
            item = {"id": a.get("id"), "company": a.get("company", ""), "role": a.get("role", ""),
                    "status": a.get("status", ""), "age_days": age, "url": a.get("url", ""),
                    "followup": a.get("status") == "applied" and age >= FOLLOWUP_DAYS}
            jobs.append(item)
            if item["followup"]:
                followups.append(item)
    except Exception as e:
        print(f"[briefing] jobs: {e}")

    # ---- task health (last 24h + 7 days) ----
    tasks: dict = {"last24h": {}, "week": {}, "failed_24h": 0}
    try:
        from . import dashboard
        tasks["last24h"] = dashboard.stats(1)
        tasks["week"] = dashboard.stats(7)
        since = time.time() - 86400
        tasks["failed_24h"] = sum(1 for a in dashboard.audit_log(limit=200) if a.get("status") == "failed"
                                  and float(a.get("ts_epoch") or 0) >= since)
    except Exception as e:
        print(f"[briefing] tasks: {e}")

    # ---- Second Brain + stale web sources ----
    brain: dict = {"documents": 0, "sources": 0, "stale": [], "errors": []}
    try:
        from . import second_brain as sb
        st = sb.stats()
        brain["documents"] = int(st.get("documents", 0))
        srcs = sb.list_sources()
        brain["sources"] = len(srcs)
        cutoff = time.time() - STALE_SOURCE_HOURS * 3600
        for s in srcs:
            tag = str(s.get("tag") or "")
            if s.get("status") == "error":
                brain["errors"].append({"title": s.get("title", ""), "kind": s.get("kind", ""),
                                        "detail": str(s.get("detail", ""))[:160]})
            if s.get("kind") in ("github", "url") and not tag.startswith("owner:"):
                if float(s.get("last_indexed") or 0) < cutoff:
                    brain["stale"].append({"title": s.get("title", ""), "value": s.get("value", ""),
                                           "kind": s.get("kind", "")})
    except Exception as e:
        print(f"[briefing] brain: {e}")

    # ---- privacy ----
    privacy_cfg: dict = {"enabled": False, "blocked": []}
    try:
        from . import privacy
        p = privacy.snapshot()
        privacy_cfg = {"enabled": p["enabled"], "blocked": p["blocked"]}
    except Exception:
        pass

    # ---- action items + text ----
    items: list[str] = []
    for r in reminders:
        if r["today"] or r["overdue"]:
            items.append(("Overdue: " if r["overdue"] else "Reminder today: ") + r["text"])
    for f in followups:
        items.append(f"Follow up with {f['company']} for {f['role']} (applied {f['age_days']} days ago)")
    if brain["errors"]:
        items.append(f"{len(brain['errors'])} brain source(s) have errors")
    if brain["stale"]:
        items.append(f"{len(brain['stale'])} web/GitHub source(s) are stale — refresh from the portal")
    if tasks["failed_24h"]:
        items.append(f"{tasks['failed_24h']} failed action(s) in the last 24 h — check the Audit log")

    date_label = now.strftime("%A, %d %B %Y").replace(" 0", " ")
    lines = [f"{part}, {name}. Here is your briefing for {date_label}.", ""]
    lines.append(f"Reminders today: {sum(1 for r in reminders if r['today'] or r['overdue'])}")
    for r in reminders[:8]:
        flag = " (overdue)" if r["overdue"] else ""
        lines.append(f"- {r['due'][11:] if r['today'] else r['due']} — {r['text']}{flag}")
    lines.append("")
    lines.append(f"Routines today: {len(routines)}")
    for r in routines[:10]:
        lines.append(f"- {r['time']} — {r['name']}: {r['command']}")
    lines.append("")
    active_jobs = [j for j in jobs if j["status"] in ("saved", "applied", "interview")]
    lines.append(f"Job applications: {len(active_jobs)} active" + (f", {len(followups)} follow-up(s) due" if followups else ""))
    for j in active_jobs[:8]:
        tag = " → follow up" if j["followup"] else ""
        lines.append(f"- {j['company']} — {j['role']} [{j['status']}, {j['age_days']} day(s) ago]{tag}")
    lines.append("")
    l24 = tasks["last24h"] or {}
    wk = tasks["week"] or {}
    lines.append(f"Tasks last 24 h: {l24.get('total', 0)} ({l24.get('done', 0)} done, {l24.get('failed', 0)} failed); "
                 f"7-day success {wk.get('success_rate', 0)}%.")
    lines.append(f"Second Brain: {brain['documents']} indexed document(s), {brain['sources']} managed source(s)"
                 + (f"; {len(brain['stale'])} web source(s) stale" if brain["stale"] else "")
                 + (f"; {len(brain['errors'])} source error(s)" if brain["errors"] else "") + ".")
    if privacy_cfg["enabled"]:
        lines.append(f"Cloud privacy: {len(privacy_cfg['blocked'])} categor(y/ies) hidden from cloud AI.")
    if items:
        lines.append("")
        lines.append("Action items:")
        lines += [f"- {x}" for x in items[:10]]

    return {"generated": now.strftime("%Y-%m-%d %H:%M:%S"), "name": name, "greeting": part, "date": date_label,
            "reminders": reminders, "routines": routines, "watchers": watchers, "jobs": jobs, "followups": followups,
            "tasks": tasks, "brain": brain, "privacy": privacy_cfg, "items": items, "text": "\n".join(lines),
            "source": "local"}
