"""Missions — "Deep Dots" durable background goals (0.22.0).

A mission is a named goal with a few command steps (1–8), persisted in ``missions.json`` so it survives restarts.
Recurring missions have a local schedule (``time`` HH:MM + optional weekdays list, Monday=0) and run one step per due
slot (or per manual "run now"); one-off missions run all their steps on "run now" and then finish.
Built-in templates cover morning digest, job digest, Downloads cleanup, wellness check, learning plan and more.

Due steps are sent to the connected runner (in the live app: Deep's normal task queue) by ``MissionsThread``; without a
runner (offline tests) pass ``runner=callable`` / ``set_runner()`` explicitly. The store holds no secrets.
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .vault import data_dir

STORE = data_dir() / "missions.json"
_LOCK = threading.RLock()
_RUNNER = None

TEMPLATES: dict[str, dict] = {
    "morning_digest": {"name": "Morning digest", "goal": "Morning briefing + screen time + time",
                       "steps": ["morning briefing", "my screen time", "what time is it"],
                       "time": "08:00", "days": None},
    "job_digest": {"name": "Job digest", "goal": "Review tracked job applications",
                   "steps": ["show my job applications", "morning briefing"],
                   "time": "09:00", "days": [0, 2, 4]},
    "downloads_cleanup": {"name": "Downloads cleanup", "goal": "Keep the Downloads folder tidy",
                          "steps": ["organize my downloads"], "time": "18:00", "days": [6]},
    "wellness_check": {"name": "Wellness check", "goal": "Screen time check + eye break",
                       "steps": ["my screen time", "take a break"], "time": "15:00", "days": None},
    "learning_plan": {"name": "Learning plan", "goal": "Daily learning reminder + briefing",
                      "steps": ["morning briefing", "what time is it"], "time": "07:30", "days": [0, 1, 2, 3, 4]},
    "evening_wrap": {"name": "Evening wrap-up", "goal": "End-of-day screen time + brief look back",
                     "steps": ["my screen time", "morning briefing"], "time": "20:00", "days": None},
}

_WD = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2, "thursday": 3, "thu": 3,
       "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5, "sunday": 6, "sun": 6}
_DAYWORD = r"(?:mon(?:day)?|tue(?:sday|s)?|wed(?:nesday)?|thu(?:rsday|rs|r)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)"
_TIME_TAIL = (r"(?:\s+at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|\s+\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)|"
              r"\s+\d{1,2}\s*baje)?")
_WHEN_RE = re.compile(
    rf"\b(?:every\s+(?:day|morning|evening|night|weekdays?|weekends?|{_DAYWORD}(?:\s*(?:,|and|aur)\s*{_DAYWORD})*)"
    rf"|daily|weekdays?|weekends?|roz|har\s+(?:din|subah|shaam|raat))\b{_TIME_TAIL}", re.I)
_TIME_AFTER_RE = re.compile(r"\b(?:at|baje)\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje)?\b", re.I)
_TIME_AMPM_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje)\b", re.I)


# ---------------- runner + helpers ----------------
def set_runner(cb) -> None:
    """Register the callable that starts a mission command (live app: Worker queue). None disconnects."""
    global _RUNNER
    _RUNNER = cb if callable(cb) else None


def runner():
    return _RUNNER


def _now(now=None) -> float:
    return time.time() if now is None else float(now)


def parse_hhmm(value) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(value or ""))
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    return (h, mi) if 0 <= h <= 23 and 0 <= mi <= 59 else None


def normalize_days(days) -> list[int] | None:
    if days in (None, "", []):
        return None
    if isinstance(days, str):
        s = days.strip().lower()
        if s in ("", "daily", "every day", "everyday", "all"):
            return None
        if s in ("weekdays", "weekday", "mon-fri"):
            return [0, 1, 2, 3, 4]
        if s in ("weekends", "weekend", "sat-sun"):
            return [5, 6]
        if s in _WD:
            return [_WD[s]]
        days = [days]
    try:
        out = sorted({int(x) for x in days})
    except (TypeError, ValueError):
        raise ValueError("days must be weekday numbers 0 (Mon) to 6 (Sun).") from None
    if any(x < 0 or x > 6 for x in out):
        raise ValueError("days must be weekday numbers 0 (Mon) to 6 (Sun).")
    return out or None


def next_run_for(hhmm: str, days=None, now=None) -> float | None:
    """Epoch of the next local occurrence of `hhmm` on an allowed weekday (days None = any day)."""
    parsed = parse_hhmm(hhmm)
    if not parsed:
        return None
    h, mi = parsed
    dayset = set(normalize_days(days) or [0, 1, 2, 3, 4, 5, 6])
    base = datetime.fromtimestamp(_now(now))
    for add in range(0, 9):
        d = (base + timedelta(days=add)).date()
        if d.weekday() not in dayset:
            continue
        ts = datetime(d.year, d.month, d.day, h, mi, 0).timestamp()
        if ts > base.timestamp() + 1.0:
            return ts
    return None


def when_text(ts, now=None) -> str:
    if not ts:
        return "not scheduled"
    try:
        dt = datetime.fromtimestamp(float(ts))
        base = datetime.fromtimestamp(_now(now))
        delta = dt.date() - base.date()
        day = "today" if delta.days == 0 else ("tomorrow" if delta.days == 1 else dt.strftime("%a"))
        return f"{day} {dt.strftime('%H:%M')}"
    except Exception:
        return "?"


def _extract_time(text: str) -> str | None:
    for rx in (_TIME_AFTER_RE, _TIME_AMPM_RE):
        m = rx.search(text or "")
        if not m:
            continue
        h, mi, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").lower()
        if ap in ("pm",) and h < 12:
            h += 12
        elif ap in ("am",) and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}"
    return None


def _extract_schedule(text: str) -> dict:
    """Parse 'every morning at 8:30', 'every monday 9 am', 'daily', 'weekends at 10' out of the mission text."""
    m = _WHEN_RE.search(text or "")
    if not m:
        return {"recurring": False, "time": None, "days": None, "schedule": ""}
    phrase = m.group(0)
    low = phrase.lower()
    days: set[int] = set()
    for word in _WD:
        if re.search(rf"\b{re.escape(word)}\b", low):
            days.add(_WD[word])
    if "weekday" in low or "mon-fri" in low:
        days.update(range(0, 5))
    if "weekend" in low:
        days.update((5, 6))
    t = _extract_time(phrase)
    if not t:
        if "morning" in low or "subah" in low:
            t = "08:00"
        elif "evening" in low or "shaam" in low:
            t = "19:00"
        elif "night" in low or "raat" in low:
            t = "21:00"
        else:
            t = "09:00"
    return {"recurring": True, "time": t, "days": sorted(days) or None, "schedule": phrase.strip()}


# ---------------- store ----------------
def _blank() -> dict:
    return {"next_id": 1, "items": []}


def _load() -> dict:
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("items"), list):
            d.setdefault("next_id", 1 + max((int(x.get("id", 0)) for x in d["items"] if isinstance(x, dict)), default=0))
            return d
    except Exception:
        pass
    return _blank()


def _save(data: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STORE)


def reset_for_tests() -> None:
    global _RUNNER
    with _LOCK:
        _RUNNER = None
        try:
            if STORE.exists():
                STORE.unlink()
        except OSError:
            pass


def _find(data: dict, ident) -> dict | None:
    s = str(ident if ident is not None else "").strip()
    if not s:
        return None
    for m in data["items"]:
        if s.isdigit() and int(m.get("id", 0)) == int(s):
            return m
    low = s.lower()
    for m in data["items"]:
        if str(m.get("name", "")).lower() == low:
            return m
    for m in data["items"]:
        if low in str(m.get("name", "")).lower():
            return m
    return None


def _public(m: dict, now: float) -> dict:
    steps = list(m.get("steps") or [])
    total = len(steps)
    if total and m.get("status") == "done" and not m.get("recurring"):
        cur = total
    else:
        cur = int(m.get("step", 0)) % total if total else 0
    nr = m.get("next_run")
    return {"id": m.get("id"), "name": m.get("name", ""), "goal": m.get("goal", ""), "steps": steps,
            "step": cur, "progress": f"{cur}/{total}" if total else "0/0", "total": total,
            "status": m.get("status", "active"), "recurring": bool(m.get("recurring")), "time": m.get("time") or "",
            "days": m.get("days"), "next_run": nr, "next_run_in_s": max(0.0, round(float(nr) - now, 1)) if nr else None,
            "next_run_text": when_text(nr, now) if nr else "", "last_run": m.get("last_run"),
            "runs": int(m.get("runs") or 0), "created": m.get("created"), "template": m.get("template") or "",
            "last_step": (m.get("history") or [{}])[-1].get("command", "") if m.get("history") else ""}


def list_missions(status: str | None = None, now=None) -> list[dict]:
    now = _now(now)
    with _LOCK:
        items = list(_load()["items"])
    out = [_public(m, now) for m in items]
    if status:
        out = [m for m in out if m["status"] == status]
    out.sort(key=lambda m: (m["status"] != "active", m.get("next_run") or 1e18, m["id"]))
    return out


def template_list() -> list[dict]:
    return [{"key": k, "name": v["name"], "goal": v["goal"], "steps": list(v["steps"]), "time": v["time"],
             "days": v["days"]} for k, v in TEMPLATES.items()]


def add(name: str, goal: str = "", steps=None, template: str = "", time_str: str | None = None, days=None,
        recurring: bool | None = None, now=None) -> dict:
    """Create and persist a mission. Raises ValueError on bad input."""
    now = _now(now)
    tpl = TEMPLATES.get((template or "").strip().lower())
    if template and not tpl:
        raise ValueError(f"Unknown mission template: {template!r}")
    nm = (name or (tpl or {}).get("name") or "").strip()[:80]
    if not nm:
        raise ValueError("Give the mission a name, e.g. 'Morning digest'.")
    gl = (goal or (tpl or {}).get("goal") or nm).strip()[:400]
    if steps is None:
        steps = list((tpl or {}).get("steps") or [gl or nm])
    if isinstance(steps, str):
        steps = [steps]
    clean_steps = []
    for s in list(steps or []):
        t = " ".join(str(s or "").split())[:300]
        if t and t not in clean_steps:
            clean_steps.append(t)
    if not clean_steps:
        clean_steps = [gl or nm]
    clean_steps = clean_steps[:8]
    tstr = str(time_str if time_str is not None else (tpl or {}).get("time") or "").strip()
    if tstr and not parse_hhmm(tstr):
        raise ValueError("Mission time must look like 08:30 (24h).")
    ndays = normalize_days(days if days is not None else (tpl or {}).get("days"))
    rec = bool(tstr) if recurring is None else bool(recurring)
    if rec and not tstr:
        raise ValueError("A recurring mission needs a time like 08:30.")
    if not rec:
        tstr, ndays = "", None
    m = {"id": 0, "name": nm, "goal": gl, "steps": clean_steps, "step": 0, "status": "active", "recurring": rec,
         "time": tstr, "days": ndays, "next_run": next_run_for(tstr, ndays, now) if rec else None,
         "last_run": None, "created": round(now, 3), "template": (template or "").strip().lower(), "runs": 0,
         "history": []}
    with _LOCK:
        data = _load()
        m["id"] = int(data.get("next_id") or 1)
        data["next_id"] = m["id"] + 1
        data["items"].append(m)
        _save(data)
    return _public(m, now)


def create_from_text(name: str, text: str, now=None) -> dict:
    """'organize my downloads every morning at 8' -> recurring mission with the schedule removed from the step."""
    raw = " ".join(str(text or "").split())
    if not raw:
        raise ValueError("Tell me what the mission should do, e.g. 'start a mission: organize my downloads every morning'.")
    sched = _extract_schedule(raw)
    clean = _WHEN_RE.sub(" ", raw)
    clean = re.sub(r"\b(?:at|baje)\s+\d{1,2}(?::\d{2})?\s*(?:am|pm|baje)?\b", " ", clean, flags=re.I)
    clean = " ".join(clean.split()).strip(" .,:-")
    if not clean:
        clean = raw[:200]
    nm = (name or "").strip() or clean[:44].strip() or "Mission"
    if sched["recurring"]:
        return add(nm, goal=clean, steps=[clean], time_str=sched["time"], days=sched["days"], recurring=True, now=now)
    return add(nm, goal=clean, steps=[clean], recurring=False, now=now)


def add_from_template(key: str, name: str | None = None, now=None) -> dict:
    tpl = TEMPLATES.get((key or "").strip().lower())
    if not tpl:
        raise ValueError(f"Unknown mission template: {key!r}")
    return add(name or tpl["name"], goal=tpl["goal"], steps=list(tpl["steps"]), template=key,
               time_str=tpl["time"], days=tpl["days"], recurring=True, now=now)


def pause(ident, now=None) -> dict:
    with _LOCK:
        data = _load()
        m = _find(data, ident)
        if not m:
            return {"ok": False, "error": f"Mission '{ident}' not found."}
        if m.get("status") == "active":
            m["status"] = "paused"
            _save(data)
        return {"ok": True, "id": m["id"], "name": m["name"], "status": m["status"], "mission": _public(m, _now(now))}


def resume(ident, now=None) -> dict:
    now = _now(now)
    with _LOCK:
        data = _load()
        m = _find(data, ident)
        if not m:
            return {"ok": False, "error": f"Mission '{ident}' not found."}
        if m.get("status") in ("done", "cancelled"):
            return {"ok": False, "error": f"Mission '{m['name']}' is already {m['status']}; start a new one."}
        m["status"] = "active"
        if m.get("recurring"):
            nxt = next_run_for(m.get("time") or "09:00", m.get("days"), now=now)
            if not nxt or float(nxt) <= now:
                nxt = next_run_for("09:00", None, now=now)
            m["next_run"] = nxt
        _save(data)
        return {"ok": True, "id": m["id"], "name": m["name"], "status": "active", "mission": _public(m, now)}


def remove(ident) -> dict:
    with _LOCK:
        data = _load()
        m = _find(data, ident)
        if not m:
            return {"ok": False, "error": f"Mission '{ident}' not found."}
        data["items"] = [x for x in data["items"] if x is not m]
        _save(data)
        return {"ok": True, "id": m["id"], "name": m["name"]}


# ---------------- running ----------------
def _next_recurring_cmd(m: dict, now: float) -> str:
    steps = m.get("steps") or ["(empty)"]
    idx = int(m.get("step", 0)) % len(steps)
    cmd = steps[idx]
    m["step"] = (idx + 1) % len(steps)
    m["runs"] = int(m.get("runs") or 0) + 1
    m["last_run"] = round(now, 3)
    m["next_run"] = next_run_for(m.get("time") or "09:00", m.get("days"), now=now)
    m["history"] = ((m.get("history") or []) + [{"ts": round(now, 3), "command": cmd}])[-8:]
    return str(cmd)


def run_now(ident, now=None, runner=None) -> dict:
    """Queue a mission's step(s) immediately: one step for recurring, all remaining steps then 'done' for one-off."""
    now = _now(now)
    run_fn = runner if callable(runner) else _RUNNER
    with _LOCK:
        data = _load()
        m = _find(data, ident)
        if not m:
            return {"ok": False, "error": f"Mission '{ident}' not found."}
        if m.get("status") == "paused":
            return {"ok": False, "error": f"Mission '{m['name']}' is paused — say 'resume mission {m['name']}' first."}
        if m.get("status") in ("done", "cancelled"):
            return {"ok": False, "error": f"Mission '{m['name']}' is already {m['status']}."}
        if not callable(run_fn):
            return {"ok": False, "error": "Mission runner is not connected yet — is Deep running normally?"}
        if m.get("recurring"):
            cmds = [_next_recurring_cmd(m, now)]
        else:
            steps = m.get("steps") or ["(empty)"]
            start = int(m.get("step", 0))
            cmds = [str(c) for c in steps[start:]] or [str(steps[0])]
            m["step"] = len(steps)
            m["runs"] = int(m.get("runs") or 0) + 1
            m["last_run"] = round(now, 3)
            m["status"] = "done"
            m["next_run"] = None
            m["history"] = ((m.get("history") or []) + [{"ts": round(now, 3), "command": c} for c in cmds])[-8:]
        _save(data)
        info = {"id": m["id"], "name": m["name"], "status": m["status"], "next_run": m.get("next_run")}
    errs = []
    for cmd in cmds:
        try:
            run_fn(cmd)
        except Exception as e:
            errs.append(f"{type(e).__name__}: {str(e)[:100]}")
    if errs:
        return {**info, "ok": False, "error": "; ".join(errs), "commands": cmds,
                "message": f"Mission '{info['name']}' couldn't start: {errs[0]}"}
    msg = (f"Mission #{info['id']} '{info['name']}' — {len(cmds)} step(s) queued"
           + (f" · next {when_text(info.get('next_run'), now)}" if info.get("next_run") else " · completed")
           + ": " + "; ".join(cmds)[:140])
    return {**info, "ok": True, "commands": cmds, "message": msg}


def poll(now=None, runner=None) -> list[dict]:
    """Run due recurring missions (one step each). Returns [{ok, id, name, command, error?}]."""
    now = _now(now)
    run_fn = runner if callable(runner) else _RUNNER
    if not callable(run_fn):
        return []
    due: list[tuple[int, str, str]] = []
    with _LOCK:
        data = _load()
        changed = False
        for m in data["items"]:
            if m.get("status") != "active" or not m.get("recurring"):
                continue
            nr = m.get("next_run")
            if nr is None or float(nr) > now + 0.5:
                continue
            due.append((int(m.get("id", 0)), str(m.get("name", "")), _next_recurring_cmd(m, now)))
            changed = True
        if changed:
            _save(data)
    out: list[dict] = []
    for mid, name, cmd in due:
        try:
            run_fn(cmd)
            out.append({"ok": True, "id": mid, "name": name, "command": cmd})
        except Exception as e:
            out.append({"ok": False, "id": mid, "name": name, "command": cmd, "error": f"{type(e).__name__}: {str(e)[:100]}"})
    return out


def counts(now=None) -> dict:
    items = list_missions(now=now)
    c = {"active": 0, "paused": 0, "done": 0}
    for m in items:
        c[m["status"]] = c.get(m["status"], 0) + 1
    c["total"] = len(items)
    return c


def text(now=None) -> str:
    now = _now(now)
    items = list_missions(now=now)
    if not items:
        return ("No missions yet. Say 'start a mission: organize my downloads every morning' or use Dashboard → "
                "Today → Missions (Deep Dots).")
    c = counts(now=now)
    lines = [f"Missions — {c['active']} active, {c['paused']} paused, {c['done']} done:"]
    for m in items[:10]:
        bits = [m["status"], m["progress"]]
        if m["recurring"]:
            bits.append(f"daily {m['time']}" if not m["days"] else f"{m['time']} on {m['days']}")
            if m["status"] == "active":
                bits.append(f"next {m['next_run_text']}")
        if m["last_step"]:
            bits.append(f"last: {m['last_step'][:34]}")
        lines.append(f" #{m['id']} {m['name']} — " + " · ".join(bits))
    return "\n".join(lines)


def summary(now=None) -> dict:
    now = _now(now)
    return {"items": list_missions(now=now), "templates": template_list(), "counts": counts(now=now),
            "text": text(now)}


class MissionsThread(threading.Thread):
    """Background scheduler: every `interval` s (default 10 s) queue due recurring mission steps."""

    def __init__(self, runner=None, on_notify=None, stop_event=None, interval: float = 10.0):
        super().__init__(daemon=True, name="deep-missions")
        self.runner = runner
        self.on_notify = on_notify
        self.stop_event = stop_event or threading.Event()
        self.interval = max(0.2, float(interval or 10.0))

    def run(self) -> None:
        while not self.stop_event.wait(self.interval):
            try:
                results = poll(runner=self.runner)
                for r in results:
                    print(f"[mission] #{r.get('id')} {r.get('name')}: {r.get('command', '')[:120]}"
                          + (f" (error: {r.get('error')})" if not r.get("ok") else ""))
                    if callable(self.on_notify):
                        try:
                            self.on_notify(f"Mission '{r.get('name')}' ran: {str(r.get('command') or '')[:120]}")
                        except Exception:
                            pass
            except Exception as e:
                print(f"[missions] loop: {type(e).__name__}: {str(e)[:120]}")
