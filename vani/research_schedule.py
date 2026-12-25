"""Auto Research schedules (0.44.0) — daily / weekday / fixed-time Auto Research → phone delivery.

Schedules are local JSON under ``%LOCALAPPDATA%\\Vani\\research_schedules.json`` (atomic writes). A scheduler thread
checks due schedules every ~20 s; the most recent scheduled occurrence is due if it is within the catch-up window
(default 120 min, so a sleeping/rebooted PC still catches the morning run once), was created before it, and that
occurrence date has not fired yet. Each due run creates a normal ``auto_research_document`` plan (source="schedule"),
approves it as ``auto_recipe`` (local-only lane) and runs the same research → DOCX/PDF/XLSX → phone Files tab flow.

Voice / typed commands are parsed here (``match_command``) and executed through ``deskflow.handle_text``:
  “Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo”
  “har din subah 7:30 baje climate finance 2026 par auto research karo aur PDF phone par bhejo”
  “auto research schedule dikhao” / “auto research schedule 2 hatao” / “schedule 2 pause karo”
  “auto research schedule 2 abhi chalao” / “schedule 2 resume karo”
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path

from .vault import data_dir
from .watchers import normalize_hhmm

STORE_NAME = "research_schedules.json"
FILE: Path | None = None
DEFAULT_CATCHUP_MIN = 120
DEFAULT_TICK_S = 20.0
_ALLOWED_FORMATS = ("docx", "pdf", "xlsx")
_FORMAT_LABEL = {"docx": "Word", "pdf": "PDF", "xlsx": "Excel"}
_DAYS_SHORT = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_LOCK = threading.RLock()
_RUN_GUARD = threading.Lock()
_RUNNING: set[int] = set()

_WEEKDAY_WORDS = {
    "monday": 0, "mon": 0, "somvar": 0, "somwar": 0, "सोमवार": 0,
    "tuesday": 1, "tue": 1, "tues": 1, "mangalvar": 1, "mangalwar": 1, "मंगलवार": 1,
    "wednesday": 2, "wed": 2, "budhvar": 2, "budhwar": 2, "बुधवार": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "guruvar": 3, "guruwar": 3, "वीरवार": 3, "बृहस्पतिवार": 3,
    "friday": 4, "fri": 4, "shukravar": 4, "shukrawar": 4, "शुक्रवार": 4,
    "saturday": 5, "sat": 5, "shanivar": 5, "shaniwar": 5, "शनिवार": 5,
    "sunday": 6, "sun": 6, "ravivar": 6, "raviwar": 6, "रविवार": 6,
}


# ------------------------------------------------------------------ storage
def _store() -> Path:
    return Path(FILE) if FILE is not None else data_dir() / STORE_NAME


def _blank() -> dict:
    return {"v": 1, "next_id": 1, "schedules": []}


def _load_data() -> dict:
    try:
        raw = json.loads(_store().read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("schedules"), list):
            out = _blank()
            out["next_id"] = max(1, int(raw.get("next_id") or 1))
            out["schedules"] = [s for s in raw["schedules"] if isinstance(s, dict) and s.get("id")]
            return out
    except Exception:
        pass
    return _blank()


def _save_data(data: dict) -> None:
    path = _store()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    last: Exception | None = None
    for _ in range(50):
        try:
            os.replace(str(tmp), str(path))
            return
        except PermissionError as e:  # concurrent dashboard poll on Windows
            last = e
            time.sleep(0.02)
    try:
        tmp.unlink()
    except OSError:
        pass
    if last:
        raise last


def reset_for_tests() -> None:
    with _LOCK:
        _save_data(_blank())
    with _RUN_GUARD:
        _RUNNING.clear()


# ------------------------------------------------------------------ validation & views
def normalize_days(days) -> list[int] | None:
    if days is None or days == "":
        return None
    if isinstance(days, str):
        key = days.strip().lower()
        if key in ("daily", "everyday", "every day", "all", "roz", "rozana", "*"):
            return None
        if key in ("weekdays", "weekday", "mon-fri", "office"):
            return [0, 1, 2, 3, 4]
        if key in ("weekends", "weekend", "sat-sun"):
            return [5, 6]
        days = [x for x in re.split(r"[,\s]+", key) if x]
    if not isinstance(days, (list, tuple, set)):
        raise ValueError("days must be a list of weekdays (0=Mon .. 6=Sun) or daily/weekdays/weekends.")
    out: set[int] = set()
    for d in days:
        if isinstance(d, str) and d.strip().lower() in _WEEKDAY_WORDS:
            out.add(_WEEKDAY_WORDS[d.strip().lower()])
            continue
        try:
            v = int(d)
        except Exception:
            raise ValueError("weekday values must be 0..6 (Mon..Sun).")
        if not 0 <= v <= 6:
            raise ValueError("weekday values must be 0..6 (Mon..Sun).")
        out.add(v)
    if not out:
        raise ValueError("Pick at least one weekday or leave empty for every day.")
    return sorted(out)


def normalize_formats(formats) -> list[str]:
    """Canonical deliverables: Word or PDF requests always give Word + matching PDF; Excel adds the workbook."""
    if formats is None or formats == "":
        vals = ["docx", "pdf"]
    elif isinstance(formats, str):
        vals = [x for x in re.split(r"[,\s+&/]+", formats.lower()) if x]
    else:
        vals = [str(x).lower() for x in formats]
    want = set()
    for v in vals:
        if v in ("word", "docx", "doc"):
            want.add("docx")
        elif v in ("pdf",):
            want.add("pdf")
        elif v in ("excel", "xlsx", "xls", "spreadsheet", "sheet"):
            want.add("xlsx")
    if "docx" in want or "pdf" in want:
        want.update(("docx", "pdf"))
    if not want:
        want.update(("docx", "pdf"))
    return [k for k in _ALLOWED_FORMATS if k in want]


def formats_label(formats) -> str:
    return " + ".join(_FORMAT_LABEL.get(k, k.upper()) for k in normalize_formats(formats))


def days_label(days) -> str:
    if not days:
        return "Every day"
    ds = sorted(set(int(x) for x in days))
    if ds == [0, 1, 2, 3, 4]:
        return "Weekdays"
    if ds == [5, 6]:
        return "Weekends"
    return ", ".join(_DAYS_SHORT[d] for d in ds)


def normalize_on_date(value) -> str | None:
    if value in (None, ""):
        return None
    s = str(value).strip()
    try:
        d = datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        raise ValueError("on_date YYYY-MM-DD format me do (e.g. 2026-12-26).")
    return d.isoformat()


def normalize_month_day(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        d = int(value)
    except Exception:
        raise ValueError("month_day 1..31 ke beech number hona chahiye.")
    if not 1 <= d <= 31:
        raise ValueError("month_day 1..31 ke beech number hona chahiye.")
    return d


def _hhmm_parts(hhmm: str) -> tuple[int, int]:
    h, m = str(hhmm or "08:00").split(":")
    return int(h), int(m)


def schedule_kind_label(s: dict) -> str:
    if s.get("on_date"):
        return f"Once · {s['on_date']}"
    if s.get("month_day"):
        return f"Monthly · day {int(s['month_day'])}"
    return days_label(s.get("days"))


def _allowed_date(s: dict, d: date) -> bool:
    on_date = str(s.get("on_date") or "").strip()
    if on_date:
        return d.isoformat() == on_date
    md = s.get("month_day")
    if md:
        import calendar
        last = calendar.monthrange(d.year, d.month)[1]
        return d.day == min(int(md), last)
    days = normalize_days(s.get("days"))
    return not days or d.weekday() in days


def _quiet_range(env=None) -> tuple[dtime, dtime] | None:
    get = env.get if (hasattr(env, "get") and not callable(env)) else ((env or os.environ).get)
    raw = str(get("VANI_QUIET_HOURS") or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})", raw)
    if not m:
        return None
    sh, sm, eh, em = (int(x) for x in m.groups())
    if not (0 <= sh <= 23 and 0 <= eh <= 23 and 0 <= sm <= 59 and 0 <= em <= 59):
        return None
    st, et = dtime(sh, sm), dtime(eh, em)
    return (st, et) if st != et else None


def _adjust_quiet(occ: datetime, qrange: tuple[dtime, dtime] | None) -> datetime:
    """Shift occurrences that fall inside quiet hours to the quiet window's end (same or next date)."""
    if not qrange:
        return occ
    st, et = qrange
    t = occ.time()
    inside = (st <= t < et) if st < et else (t >= st or t < et)
    if not inside:
        return occ
    if st < et:
        return datetime.combine(occ.date(), et)
    if t >= st:  # evening part of a window crossing midnight -> next day's end
        return datetime.combine(occ.date() + timedelta(days=1), et)
    return datetime.combine(occ.date(), et)


def _occurrence(schedule: dict, d: date) -> datetime:
    h, m = _hhmm_parts(str(schedule.get("time") or "08:00"))
    return datetime.combine(d, dtime(hour=h, minute=m))


def _due_occurrence(schedule: dict, now: datetime, qrange=None) -> tuple[datetime, datetime] | None:
    """(raw scheduled occurrence, quiet-adjusted due time) for the most recent occurrence still in catch-up."""
    try:
        created = float(schedule.get("created_ts") or 0.0)
        catchup = max(0, int(schedule.get("catchup_minutes", DEFAULT_CATCHUP_MIN))) * 60.0
    except Exception:
        return None
    if qrange is None:
        qrange = _quiet_range()
    now_ts = now.timestamp()
    for back in range(0, 63):
        d = (now - timedelta(days=back)).date()
        if not _allowed_date(schedule, d):
            continue
        occ = _occurrence(schedule, d)
        occ_ts = occ.timestamp()
        created_ok = not (created > 0 and occ_ts < created - 60)
        if not created_ok:
            return None
        due_at = _adjust_quiet(occ, qrange)
        if due_at.timestamp() > now_ts + 0.5:
            # today's/future occurrence not due yet; older allowed dates only matter for on_date schedules
            if schedule.get("on_date"):
                return None
            continue
        if now_ts - due_at.timestamp() > catchup:
            return None
        return occ, due_at
    return None


def _last_due_occurrence(schedule: dict, now: datetime) -> datetime | None:
    due = _due_occurrence(schedule, now)
    return due[0] if due else None


def next_run_dt(schedule: dict, now: datetime | None = None) -> datetime | None:
    if not schedule.get("enabled", True):
        return None
    now = now or datetime.now()
    qrange = _quiet_range()
    retry = float(schedule.get("next_retry_at") or 0.0)
    if retry > 0:
        return datetime.fromtimestamp(max(retry, now.timestamp() + 5))
    try:
        created = float(schedule.get("created_ts") or 0.0)
    except Exception:
        created = 0.0
    due = _due_occurrence(schedule, now, qrange)
    if due is not None and schedule.get("last_fired_date") != due[0].strftime("%Y-%m-%d"):
        return now + timedelta(seconds=20)
    on_date = str(schedule.get("on_date") or "").strip()
    if on_date:
        try:
            d = datetime.strptime(on_date, "%Y-%m-%d").date()
        except Exception:
            return None
        cand = _adjust_quiet(_occurrence(schedule, d), qrange)
        if cand.timestamp() > now.timestamp() + 0.5:
            return cand
        return None
    span = 63 if schedule.get("month_day") else 14
    for add in range(0, span):
        d = (now + timedelta(days=add)).date()
        if not _allowed_date(schedule, d):
            continue
        cand = _adjust_quiet(_occurrence(schedule, d), qrange)
        if cand.timestamp() <= now.timestamp() + 0.5:
            continue
        if created > 0 and _occurrence(schedule, d).timestamp() < created - 60:
            continue
        return cand
    return None


def get_schedule(schedule_id) -> dict | None:
    try:
        sid = int(schedule_id)
    except Exception:
        return None
    with _LOCK:
        for s in _load_data()["schedules"]:
            if int(s.get("id", -1)) == sid:
                return dict(s)
    return None


def _view(s: dict, now: datetime | None = None) -> dict:
    out = dict(s)
    out["formats"] = normalize_formats(s.get("formats"))
    out["formats_label"] = formats_label(out["formats"])
    out["days_label"] = schedule_kind_label(s)
    out["time_label"] = out["days_label"]
    out["only_new"] = bool(s.get("only_new"))
    out["running"] = is_running(s.get("id"))
    out["history"] = list(s.get("history") or [])[-10:]
    out["next_retry_at"] = float(s.get("next_retry_at") or 0.0)
    out["fail_count"] = int(s.get("fail_count") or 0)
    try:
        nxt = next_run_dt(s, now)
    except Exception:
        nxt = None
    out["next_run"] = nxt.strftime("%Y-%m-%d %H:%M") if nxt else ""
    out["next_run_label"] = nxt.strftime("%a %d %b, %H:%M") if nxt else ""
    out["next_run_ts"] = round(nxt.timestamp(), 1) if nxt else 0.0
    out["last_files"] = list(s.get("last_files") or [])
    out["last_status"] = str(s.get("last_status") or "never")
    out["last_new_sources"] = int(s.get("last_new_sources") or 0)
    out["last_source_history"] = len(s.get("last_source_keys") or [])
    return out


def list_schedules(now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    with _LOCK:
        rows = [s for s in _load_data()["schedules"] if isinstance(s, dict)]
    rows.sort(key=lambda s: (str(s.get("time") or "99:99"), int(s.get("id") or 0)))
    return [_view(s, now) for s in rows]


def add_schedule(topic: str, time_hhmm: str, *, days=None, formats=None, style: str = "APA 7", name: str = "",
                 enabled: bool = True, catchup_minutes: int = DEFAULT_CATCHUP_MIN, now: datetime | None = None,
                 only_new: bool = False, on_date=None, month_day=None, language: str = "english",
                 template: str = "report", max_retries: int = 1, retry_delay_s: int = 180) -> dict:
    topic = re.sub(r"\s+", " ", str(topic or "")).strip()[:200]
    if len(topic) < 2:
        raise ValueError("Research topic batao (at least 2 characters).")
    hhmm = normalize_hhmm(str(time_hhmm or ""))
    if not hhmm:
        raise ValueError("Time format HH:MM use karo (e.g. 08:00 or 19:30).")
    on_date_n = normalize_on_date(on_date)
    month_day_n = normalize_month_day(month_day) if not on_date_n else None
    dlist = None if (on_date_n or month_day_n) else normalize_days(days)
    fmt = normalize_formats(formats)
    st = "MLA" if str(style or "").strip().lower() == "mla" else "APA 7"
    lang = "hinglish" if str(language or "").strip().lower() in ("hinglish", "hindi", "hi") else "english"
    tmpl = str(template or "report").strip().lower()
    tmpl = tmpl if tmpl in ("report", "brief", "memo", "assignment") else "report"
    try:
        catch = max(0, min(720, int(catchup_minutes)))
        mr = max(0, min(3, int(max_retries)))
        rd = max(30, min(3600, int(retry_delay_s)))
    except Exception:
        catch, mr, rd = DEFAULT_CATCHUP_MIN, 1, 180
    now = now or datetime.now()
    with _LOCK:
        data = _load_data()
        nid = max([int(data.get("next_id") or 1)] + [int(s.get("id") or 0) + 1 for s in data["schedules"]])
        item = {"id": nid, "kind": "research", "name": (name or topic)[:80], "topic": topic, "time": hhmm,
                "days": dlist, "on_date": on_date_n, "month_day": month_day_n, "formats": fmt, "style": st,
                "language": lang, "template": tmpl, "only_new": bool(only_new), "enabled": bool(enabled),
                "catchup_minutes": catch, "max_retries": mr, "retry_delay_s": rd, "fail_count": 0, "next_retry_at": 0.0,
                "created": now.strftime("%Y-%m-%d %H:%M:%S"), "created_ts": now.timestamp(), "updated_ts": now.timestamp(),
                "last_fired_date": "", "last_fired_at": 0.0, "last_run_at": 0.0,
                "last_status": "never", "last_message": "", "last_flow_id": "", "last_files": [], "run_count": 0,
                "last_source_keys": [], "last_new_sources": 0, "last_engine": "", "history": []}
        data["schedules"].append(item)
        data["next_id"] = nid + 1
        _save_data(data)
        return _view(item, now)


def update_schedule(schedule_id, **fields) -> dict:
    allowed = {"topic", "time", "days", "formats", "style", "name", "enabled", "catchup_minutes", "only_new",
               "on_date", "month_day", "language", "template", "max_retries", "retry_delay_s"}
    with _LOCK:
        data = _load_data()
        item = next((s for s in data["schedules"] if int(s.get("id", -1)) == int(schedule_id)), None)
        if item is None:
            raise ValueError(f"Research schedule #{schedule_id} nahi mila.")
        timing_changed = False
        for k, v in fields.items():
            if k not in allowed:
                continue
            if k == "days" and v is None:
                dl = None
            elif k == "days":
                dl = normalize_days(v)
            if k == "topic":
                tv = re.sub(r"\s+", " ", str(v)).strip()[:200]
                if len(tv) < 2:
                    raise ValueError("Research topic batao.")
                item["topic"] = tv
            elif k == "time":
                hhmm = normalize_hhmm(str(v))
                if not hhmm:
                    raise ValueError("Time format HH:MM use karo.")
                timing_changed = timing_changed or hhmm != item.get("time")
                item["time"] = hhmm
            elif k == "days":
                timing_changed = timing_changed or (dl != item.get("days") or bool(item.get("on_date") or item.get("month_day")))
                item["days"] = dl
                item["on_date"] = None
                item["month_day"] = None
            elif k == "on_date":
                od = normalize_on_date(v)
                timing_changed = timing_changed or od != item.get("on_date")
                item["on_date"] = od
                if od:
                    item["days"] = None
                    item["month_day"] = None
            elif k == "month_day":
                md = normalize_month_day(v)
                timing_changed = timing_changed or md != item.get("month_day")
                item["month_day"] = md
                if md:
                    item["days"] = None
                    item["on_date"] = None
            elif k == "formats":
                item["formats"] = normalize_formats(v)
            elif k == "style":
                item["style"] = "MLA" if str(v).strip().lower() == "mla" else "APA 7"
            elif k == "name":
                item["name"] = (str(v).strip() or item.get("topic") or "Research")[:80]
            elif k == "enabled":
                item["enabled"] = bool(v)
            elif k == "catchup_minutes":
                item["catchup_minutes"] = max(0, min(720, int(v)))
            elif k == "only_new":
                item["only_new"] = bool(v)
            elif k == "language":
                item["language"] = "hinglish" if str(v).strip().lower() in ("hinglish", "hindi", "hi") else "english"
            elif k == "template":
                tmpl = str(v).strip().lower()
                item["template"] = tmpl if tmpl in ("report", "brief", "memo", "assignment") else "report"
            elif k == "max_retries":
                item["max_retries"] = max(0, min(3, int(v)))
            elif k == "retry_delay_s":
                item["retry_delay_s"] = max(30, min(3600, int(v)))
        if timing_changed:
            item["last_fired_date"] = ""  # new time/day may still run later today
            item["next_retry_at"] = 0.0
            item["fail_count"] = 0
        item["updated_ts"] = time.time()
        _save_data(data)
        return _view(item)


def remove_schedule(schedule_id) -> bool:
    with _LOCK:
        data = _load_data()
        before = len(data["schedules"])
        data["schedules"] = [s for s in data["schedules"] if int(s.get("id", -1)) != int(schedule_id)]
        if len(data["schedules"]) == before:
            return False
        _save_data(data)
        return True


def clear_schedules() -> int:
    with _LOCK:
        data = _load_data()
        n = len(data["schedules"])
        if n:
            data["schedules"] = []
            _save_data(data)
        return n


def mark_running(schedule_id) -> dict | None:
    with _LOCK:
        data = _load_data()
        item = next((s for s in data["schedules"] if int(s.get("id", -1)) == int(schedule_id)), None)
        if item is None:
            return None
        item["last_status"] = "running"
        item["last_message"] = "Running…"
        item["last_run_at"] = time.time()
        _save_data(data)
        return _view(item)


def claim_due(now: datetime | None = None) -> list[dict]:
    """Atomically claim due schedules (marks last_fired_date before running) so each occurrence fires once.
    Also claims due failure retries (next_retry_at) without consuming a new occurrence."""
    now = now or datetime.now()
    now_ts = now.timestamp()
    qrange = _quiet_range()
    claimed: list[dict] = []
    with _LOCK:
        data = _load_data()
        changed = False
        for s in data["schedules"]:
            if not s.get("enabled", True):
                continue
            nra = float(s.get("next_retry_at") or 0.0)
            if nra > 0 and nra <= now_ts:
                s["next_retry_at"] = 0.0
                s["last_status"] = "started"
                s["last_message"] = f"Retry started ({now.strftime('%H:%M')})"
                s["last_fired_at"] = now_ts
                changed = True
                c = dict(s)
                c["_occurrence"] = "retry"
                c["_retry"] = True
                claimed.append(c)
                continue
            due = _due_occurrence(s, now, qrange)
            if due is None:
                continue
            occ = due[0]
            key = occ.strftime("%Y-%m-%d")
            if s.get("last_fired_date") == key:
                continue
            s["last_fired_date"] = key
            s["last_fired_at"] = now_ts
            s["last_status"] = "started"
            s["last_message"] = f"Scheduled run started ({now.strftime('%H:%M')})"
            s["run_count"] = int(s.get("run_count") or 0) + 1
            changed = True
            c = dict(s)
            c["_occurrence"] = occ.strftime("%Y-%m-%d %H:%M")
            c["_retry"] = False
            claimed.append(c)
        if changed:
            _save_data(data)
    return claimed


def mark_result(schedule_id, status: str, *, flow_id: str = "", message: str = "", outputs: dict | None = None,
                now: datetime | None = None, source_keys: list | None = None, new_sources: int | None = None,
                engine: str = "", language: str = "", template: str = "") -> dict | None:
    now = now or datetime.now()
    outputs = outputs or {}
    files: list[str] = []
    for key in ("phone_files",):
        v = outputs.get(key)
        if isinstance(v, list):
            files += [Path(str(x)).name for x in v if x]
    for key in ("filename", "phone_file", "docx", "pdf", "xlsx", "onepager"):
        v = outputs.get(key)
        if v and Path(str(v)).name not in files:
            files.append(Path(str(v)).name)
    st = str(status or "failed")[:30]
    with _LOCK:
        data = _load_data()
        item = next((s for s in data["schedules"] if int(s.get("id", -1)) == int(schedule_id)), None)
        if item is None:
            return None
        item["last_status"] = st
        item["last_message"] = str(message or "")[:400]
        item["last_flow_id"] = str(flow_id or "")[:60]
        item["last_run_at"] = now.timestamp()
        item["last_files"] = files[:12]
        eng = str(engine or outputs.get("engine") or "")[:30]
        item["last_engine"] = eng
        if language:
            item["last_language"] = str(language)[:20]
        if template:
            item["last_template"] = str(template)[:20]
        if source_keys is not None:
            item["last_source_keys"] = [str(x) for x in list(source_keys)[-120:]]
        if new_sources is not None:
            item["last_new_sources"] = int(new_sources)
        hist = list(item.get("history") or [])
        hist.append({"at": now.strftime("%Y-%m-%d %H:%M"), "status": st, "flow_id": str(flow_id or "")[:60],
                     "message": str(message or "")[:160], "files": files[:4], "engine": eng,
                     "new_sources": int(new_sources or 0)})
        item["history"] = hist[-10:]
        if st in ("completed", "no_change"):
            item["fail_count"] = 0
            item["next_retry_at"] = 0.0
            if item.get("on_date"):
                item["enabled"] = False  # one-time schedule done
        elif st == "failed":
            fc = int(item.get("fail_count") or 0) + 1
            item["fail_count"] = fc
            maxr = int(item.get("max_retries", 1) if item.get("max_retries") is not None else 1)
            if fc <= maxr:
                delay = max(30, min(3600, int(item.get("retry_delay_s") or 180)))
                item["next_retry_at"] = now.timestamp() + delay
                item["last_message"] = (str(message or "") + f" · retry {fc}/{maxr} in {delay // 60}m")[:400]
            else:
                item["next_retry_at"] = 0.0
                if item.get("on_date"):
                    item["enabled"] = False
        elif st in ("cancelled", "no_change", "skipped"):
            item["next_retry_at"] = 0.0
        _save_data(data)
        return _view(item, now)


def summary_text(now: datetime | None = None) -> str:
    rows = list_schedules(now)
    if not rows:
        return ("Koi Auto Research schedule set nahi hai. Bolo: “Auto research on climate finance 2026 roz subah "
                "8 baje schedule karo aur PDF phone bhejo”.")
    lines = [f"Auto Research schedules ({len(rows)}):"]
    for s in rows:
        st = "ON" if s.get("enabled") else "PAUSED"
        nxt = f" · next {s['next_run_label']}" if s.get("next_run_label") else ""
        last = s.get("last_status") or "never"
        if s.get("last_files"):
            last += f" ({', '.join(s['last_files'][:3])})"
        extra = " · delta" if s.get("only_new") else ""
        lang = " · Hinglish" if s.get("language") == "hinglish" else ""
        lines.append(f"#{s['id']} [{st}] {s['days_label']} {s['time']} — {s['topic']} ({s['formats_label']})"
                     f"{extra}{lang}{nxt} · last: {last}")
    return "\n".join(lines)


def schedule_brief(s: dict) -> str:
    nxt = f" Next run: {s['next_run_label']}." if s.get("next_run_label") else ""
    extra = ""
    if s.get("only_new"):
        extra += " · sirf naya content aane par report"
    if s.get("language") == "hinglish":
        extra += " · Hinglish"
    if s.get("template") and s.get("template") != "report":
        extra += f" · {s['template']} template"
    return (f"Research schedule #{s['id']} set: {s['days_label']} {s['time']} — {s['topic']} ({s['formats_label']}) "
            f"→ phone Files tab.{extra}{nxt}")


# ------------------------------------------------------------------ natural-language parsing
_TIME_QUAL = {
    "subah": "morning", "savere": "morning", "sawere": "morning", "morning": "morning", "सुबह": "morning",
    "सवेरे": "morning", "shaam": "evening", "sham": "evening", "shaam": "evening", "evening": "evening",
    "शाम": "evening", "dopahar": "afternoon", "afternoon": "afternoon", "दोपहर": "afternoon",
    "raat": "night", "night": "night", "रात": "night",
}


def parse_time_from_text(text: str) -> tuple[str, int, int] | None:
    """Return (HH:MM, start, end) for the first time phrase in normalized text, else None."""
    t = str(text or "").lower()
    # 1) explicit am/pm (optional leading at/@ is consumed so it doesn't pollute the topic)
    m = re.search(r"(?:(?:at|@)\s+)?(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?)(?![a-z])", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        ap = re.sub(r"[^apm]", "", m.group(3).replace(" ", "").replace(".", ""))
        if 1 <= h <= 12 and 0 <= mi <= 59:
            if ap == "pm" and h < 12:
                h += 12
            elif ap == "am" and h == 12:
                h = 0
            return f"{h:02d}:{mi:02d}", m.start(), m.end()
    # 2) qualifier first: "subah 8 baje", "shaam 6:30 baje", "raat 9"
    qpat = "|".join(re.escape(k) for k in sorted(_TIME_QUAL, key=len, reverse=True))
    m = re.search(rf"(?:^|[\s,])(?:(?:at|@)\s+)?({qpat})\s+(?:ke\s+|me\s+|mein\s+|se\s+)?(\d{{1,2}})(?::(\d{{2}}))?\s*"
                  r"(?:baje|bje|o'?clock|बजे)?(?![a-z\d])", t)
    if m:
        h, mi = int(m.group(2)), int(m.group(3) or 0)
        qual = _TIME_QUAL.get(m.group(1), "")
        if 0 <= h <= 23 and 0 <= mi <= 59:
            if qual in ("evening", "afternoon") and 0 < h < 12:
                h += 12
            elif qual == "night":
                if h == 12:
                    h = 0
                elif 0 < h < 12:
                    h += 12
            elif qual == "morning" and h == 12:
                h = 0
            return f"{h:02d}:{mi:02d}", m.start(1) if t[m.start()].isspace() else m.start(), m.end()
    # 3) "8 baje" / "8:30 baje" (optional at/@)
    m = re.search(r"(?:(?:at|@)\s+)?(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(?:baje|bje|o'?clock|बजे)(?![a-z])", t)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return f"{h:02d}:{mi:02d}", m.start(), m.end()
    # 4) 24h "20:30" or "at 20:30"
    m = re.search(r"(?:(?:at|@)\s+)?(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?!\d)", t)
    if m:
        return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}", m.start(), m.end()
    # 5) "at 8" / "@ 8" (no am/pm; assume 24h clock, 1..23; span includes the at/@)
    m = re.search(r"(?:^|\s)((?:at|@)\s+\d{1,2})(?![:\d])\s*(?:o'?clock)?(?![a-z])", t)
    if m:
        h = int(re.search(r"\d{1,2}", m.group(1)).group(0))
        if 0 <= h <= 23:
            s0 = m.start(1)
            return f"{h:02d}:00", s0, m.end()
    return None


def parse_days_from_text(text: str) -> list[int] | None:
    t = str(text or "").lower()
    if re.search(r"\b(?:weekdays?|mon\s*[-–to]+\s*fri|monday\s*(?:to|-|se)\s*friday|office\s+days?|kaam\s+ke\s+din)\b", t):
        return [0, 1, 2, 3, 4]
    if re.search(r"\b(?:weekends?|sat\s*[-–to/]+\s*sun|saturday\s*(?:and|aur|-|se)\s*sunday|sat[- ]sun)\b", t):
        return [5, 6]
    found: set[int] = set()
    for w, idx in sorted(_WEEKDAY_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<![\w]){re.escape(w)}(?![\w])", t):
            found.add(idx)
    return sorted(found) if found else None


_MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
           "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9, "sep": 9,
           "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}
_ONLY_NEW_RE = re.compile(
    r"\b(?:sirf\s+naya(?:\s+(?:content|sources?|data))?\s+(?:aane|aaye|aa\s+jaye)\s+(?:par|tabhi|to\s+hi|par\s+hi)|"
    r"naya\s+(?:kuch\s+|content\s+|kuch\s+bhi\s+)?(?:aaye|mile|ho)\s+(?:tabhi|to\s+hi|par\s+hi)|"
    r"only\s+(?:if\s+|when\s+)?(?:there(?:'s|\s+is)\s+)?new(?:\s+(?:content|sources?|data|changes?))?(?:\s+(?:is\s+available|comes|arrives))?|"
    r"only\s+new(?:\s+changes?)?|delta(?:\s+only)?|new\s+changes\s+only|sirf\s+naya\s+content|"
    r"नया\s+(?:कुछ\s+)?(?:आए|मिले)\s+तभी|सिर्फ\s+नया(?:\s+कंटेंट)?)\b", re.I)


def parse_monthly_from_text(text: str) -> tuple[int, int, int] | None:
    """Return (month_day 1..31, start, end) for 'har mahine ki 5 tarikh' / 'monthly on the 5th'."""
    t = str(text or "").lower()
    m = re.search(r"\b(?:har\s+mahine(?:\s+ki)?|monthly(?:\s+on)?|every\s+month(?:\s+on)?|महीने\s+की)\s+(?:the\s+)?"
                  r"(\d{1,2})\s*(?:st|nd|rd|th|tarikh|tareekh|तारीख)?\b", t)
    if not m:
        return None
    d = int(m.group(1))
    if 1 <= d <= 31:
        return d, m.start(), m.end()
    return None


def parse_on_date_from_text(text: str, now: datetime | None = None) -> tuple[str, int, int] | None:
    """Return (YYYY-MM-DD, start, end) for ISO dates, 'today/aaj', 'tomorrow/kal', 'parso' or '25 December [2026]'."""
    t = str(text or "").lower()
    now = now or datetime.now()
    m = re.search(r"\b(20\d{2})-(\d{1,2})-(\d{1,2})\b", t)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return d.isoformat(), m.start(), m.end()
        except ValueError:
            return None
    m = re.search(r"\b(aaj|today|kal|tomorrow|parso|parson|day\s+after\s+tomorrow)\b", t)
    if m:
        w = m.group(1)
        delta = 0 if w in ("aaj", "today") else (2 if w in ("parso", "parson", "day after tomorrow") else 1)
        return (now.date() + timedelta(days=delta)).isoformat(), m.start(), m.end()
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s./-]+([a-z]{3,9})(?:[\s,]+(20\d{2}))?\b", t)
    if m and m.group(2) in _MONTHS:
        day, mon = int(m.group(1)), _MONTHS[m.group(2)]
        year = int(m.group(3)) if m.group(3) else now.year
        try:
            d = date(year, mon, day)
            if not m.group(3) and d < now.date():
                d = date(year + 1, mon, day)
            return d.isoformat(), m.start(), m.end()
        except ValueError:
            return None
    m = re.search(r"\b([a-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(20\d{2}))?\b", t)
    if m and m.group(1) in _MONTHS:
        mon, day = _MONTHS[m.group(1)], int(m.group(2))
        year = int(m.group(3)) if m.group(3) else now.year
        try:
            d = date(year, mon, day)
            if not m.group(3) and d < now.date():
                d = date(year + 1, mon, day)
            return d.isoformat(), m.start(), m.end()
        except ValueError:
            return None
    return None


def _remove_spans(text: str, spans: list[tuple[int, int]]) -> str:
    t = text
    for a, b in sorted([(int(a), int(b)) for a, b in spans if b > a], key=lambda x: -x[0]):
        t = t[:a] + " " + t[b:]
    return t


def _strip_schedule_words(text: str, spans: list[tuple[int, int]] | None = None) -> str:
    t = _remove_spans(text, spans or [])
    # recurring / weekday phrases
    t = re.sub(r"\bhar\s+(?:(?:din|subah|shaam|raat|roz|mahine|weekday|weekend|monday|tuesday|wednesday|thursday|friday|"
               r"saturday|sunday|somvar|somwar|mangalvar|mangalwar|budhvar|budhwar|guruvar|guruwar|shukravar|"
               r"shukrawar|shanivar|shaniwar|ravivar|raviwar))\b", " ", t)
    t = re.sub(r"\b(?:rozana|roz|har\s+din|har\s+subah|har\s+shaam|har\s+raat|daily|every\s*day|every\s+morning|"
               r"every\s+evening|every\s+night|each\s+day|roz\s+subah|roz\s+shaam)\b", " ", t)
    t = re.sub(r"\b(?:weekdays?|weekends?|mon\s*[-–to]+\s*fri|sat\s*[-–to/]+\s*sun|office\s+days?)\b", " ", t)
    for w in sorted(_WEEKDAY_WORDS, key=len, reverse=True):
        t = re.sub(rf"(?<![\w]){re.escape(w)}(?![\w])", " ", t)
    # monthly / once / only-new / scheduling directives
    t = re.sub(r"\b(?:har\s+mahine(?:\s+ki)?|monthly(?:\s+on)?|every\s+month(?:\s+on)?(?:\s+the)?)\b", " ", t)
    t = _ONLY_NEW_RE.sub(" ", t)
    t = re.sub(r"\b(?:to\s+)?(?:auto\s+research\s+|research\s+)?schedul(?:e|ed|ing)\b"
               r"(?:\s+(?:karo|kar\s*do|kro|kar\s*de|kar\s+dena|karna|set\s*karo|set\s+kar\s*do|set\s+karna|"
               r"laga\s*do|lagao|lagana|me\s+daal\s*do|mein\s+daal\s+do))?", " ", t)
    t = re.sub(r"\b(?:set\s+kar\s*do|set\s*karo|set\s+karna|time\s+set\s+karo|fix\s+kar\s*do)\b", " ", t)
    # Hindi helper words around time: "baje", "ke liye", "me", "par"
    t = re.sub(r"\b(?:baje|bje|o'?clock|बजे)\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.-")
    return t


def match_command(text: str) -> dict | None:
    """Parse schedule voice/typed commands. Returns None if not a research-schedule command."""
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if not re.search(r"research", low):
        return None
    # ---- list
    if (re.search(r"\b(?:research|auto\s+research)\s+schedules?\b", low)
            and re.search(r"\b(?:list|show|dikhao|dikha\s*do|batao|bata\s*do|kya|what|which|status|kitne|all)\b", low)
            and not re.search(r"\b(?:add|banao|bana\s*do|set\s*karo|schedule\s+karo|hatao|remove|delete|pause|resume|chalao|run)\b", low)):
        return {"action": "list"}
    if re.fullmatch(r"\s*(?:list|show|dikhao|batao)?\s*(?:my\s+|mera\s+|mere\s+)?(?:auto\s+)?research\s+schedules?\s*(?:list|dikhao|batao|show)?\s*[?.!]*", low):
        return {"action": "list"}
    # ---- item actions with id
    sid: int | None = None
    verb = ""
    m = re.fullmatch(
        r"\s*(?:please\s+)?(?:(?:auto\s+)?research\s+)?schedul(?:e|ed)\s*(?:#|no\.?|number\s*)?(\d+)\s*(?:ko\s+)?"
        r"(hatao|hata\s+do|delete|remove|cancel|mita\s+do|khatam\s+karo|pause\s*karo|pause|roko|band\s+karo|"
        r"resume\s*karo|resume|chalu\s+karo|chalu\s+kar\s+do|on\s+karo|start\s+karo|abhi\s+chalao|chalao|chala\s+do|"
        r"run\s+now|run\s+karo|run)\s*[.!]*\s*", low)
    if m:
        sid, verb = int(m.group(1)), m.group(2)
    else:
        m2 = re.fullmatch(
            r"\s*(?:please\s+)?(hatao|delete|remove|cancel|pause|resume|chalao|abhi\s+chalao|run|run\s+now|"
            r"start\s+karo|band\s+karo|roko|chalu\s+karo)\s+(?:auto\s+)?research\s+schedul(?:e|ed)\s*#?(\d+)\s*[.!]*\s*",
            low)
        if m2:
            verb, sid = m2.group(1), int(m2.group(2))
    if sid is not None:
        if re.search(r"hatao|hata\s+do|delete|remove|cancel|mita\s+do|khatam", verb):
            return {"action": "remove", "id": sid}
        if re.search(r"resume|chalu|on\s+karo|start\s+karo|badhao|aage", verb):
            return {"action": "resume", "id": sid}
        if re.search(r"pause|roko|band\s+karo", verb):
            return {"action": "pause", "id": sid}
        return {"action": "run_now", "id": sid}
    # ---- add (needs research + schedule/recurring/once/monthly wording + a time)
    if not re.search(r"\b(?:research|auto\s+research)\b", low):
        return None
    sched_word = re.search(r"\bschedul(?:e|ed|ing)\b|\b(?:set\s+kar\s*do|set\s+karna|lagao|laga\s*do|set\s+karo)\b", low)
    recurring = re.search(r"\b(?:roz|rozana|har\s+din|har\s+subah|har\s+shaam|daily|every\s*day|every\s+morning|"
                          r"every\s+evening|every\s+night|weekdays?|weekends?|har\s+mahine|monthly|every\s+month)\b", low) \
        or parse_days_from_text(low)
    time_hit = parse_time_from_text(low)
    monthly_hit = parse_monthly_from_text(low)
    date_hit = None if monthly_hit else parse_on_date_from_text(low)
    only_new_hit = _ONLY_NEW_RE.search(low)
    one_or_monthly = bool(date_hit or monthly_hit)
    if not (sched_word or recurring or one_or_monthly):
        return None
    if not time_hit:
        return {"action": "invalid", "error": "Time batao — e.g. “roz subah 8 baje” ya “daily 08:00”."}
    hhmm, ts, te = time_hit
    days = None if (date_hit or monthly_hit) else parse_days_from_text(low)
    on_date = date_hit[0] if date_hit else None
    month_day = monthly_hit[0] if monthly_hit else None
    spans = [(ts, te)]
    if date_hit:
        spans.append((date_hit[1], date_hit[2]))
    if monthly_hit:
        spans.append((monthly_hit[1], monthly_hit[2]))
    if only_new_hit:
        spans.append((only_new_hit.start(), only_new_hit.end()))
    # Build a clean research command, then reuse the proven Hinglish research parser for topic/formats/style/lang.
    cleaned = _strip_schedule_words(low, spans)
    if not re.search(r"\bresearch\b", cleaned):
        cleaned = "auto research on " + cleaned
    try:
        from . import deskflow as _df
        params = _df._parse_research_params(cleaned, None)
        topic = str(params.get("topic") or "").strip()
        formats = list(params.get("formats") or ["docx", "pdf"])
        style = str(params.get("style") or "APA 7")
        language = str(params.get("language") or "english")
        template = str(params.get("template") or "report")
    except Exception:
        topic, formats, style, language, template = "", ["docx", "pdf"], "APA 7", "english", "report"
    topic = re.sub(r"^(?:only\s+new(?:\s+changes)?|sirf\s+naya(?:\s+content)?|delta)\b\s*", "", topic, flags=re.I).strip(" ,.-")
    if not topic or len(topic) < 2 or re.fullmatch(r"(?:on|it|this|ye|yeh|research|schedule|daily|every\s*day|kal|aaj)", topic, re.I):
        return {"action": "invalid", "error": "Research topic bhi batao — e.g. “Auto research on climate finance 2026 roz subah 8 baje schedule karo”."}
    return {"action": "add", "topic": topic, "time": hhmm, "days": days, "on_date": on_date, "month_day": month_day,
            "formats": normalize_formats(formats), "style": style, "language": language, "template": template,
            "only_new": bool(only_new_hit), "name": topic[:70]}


# ------------------------------------------------------------------ execution
def _set_worker_answer(worker, msg: str) -> None:
    if worker is None:
        return
    try:
        bridge = getattr(worker, "bridge", None)
        if bridge is not None:
            bridge.answer.emit(msg)
    except Exception:
        pass
    try:
        setattr(worker, "_last_answer", msg)
    except Exception:
        pass


def schedule_command_text(schedule: dict) -> str:
    topic = str(schedule.get("topic") or "").strip()
    lang = " Hinglish me" if schedule.get("language") == "hinglish" else ""
    return f"Auto research on {topic} aur PDF bana ke phone bhejo{lang}"


def run_schedule_job(schedule: dict, worker=None) -> dict:
    """Run one schedule now: create + auto-approve an auto_research_document plan, execute, mark result, notify."""
    sid = int(schedule["id"])
    topic = str(schedule.get("topic") or "").strip()
    formats = normalize_formats(schedule.get("formats"))
    style = str(schedule.get("style") or "APA 7")
    language = "hinglish" if schedule.get("language") == "hinglish" else "english"
    template = str(schedule.get("template") or "report")
    only_new = bool(schedule.get("only_new"))
    prev_sources = list(schedule.get("last_source_keys") or [])
    mark_running(sid)
    from . import deskflow as df
    try:
        rec = df.create_draft(schedule_command_text(schedule), source="schedule", recipe_id="auto_research_document",
                              settings={"topic": topic, "formats": formats, "style": style,
                                        "language": language, "template": template,
                                        "title": f"Deep Research: {topic[:80]}"})
        # Defensive: make sure overrides survived any parser differences.
        rec["params"]["topic"] = topic
        rec["params"]["formats"] = formats
        rec["params"]["style"] = style
        rec["params"]["language"] = language
        rec["params"]["template"] = template
        rec["params"]["title"] = f"Deep Research: {topic[:80]}"
        rec["params"]["only_new"] = only_new
        rec["params"]["previous_sources"] = prev_sources
        for st in rec.get("steps") or []:
            if st.get("operation") == "research.gather_report":
                st["inputs"].update({"topic": topic, "style": style, "language": language, "template": template,
                                     "only_new": only_new, "previous_sources": prev_sources})
            elif st.get("operation") == "document.render_auto":
                st["inputs"].update({"topic": topic, "title": rec["params"]["title"], "style": style,
                                     "formats": formats, "language": language, "template": template, "onepager": True})
        df._save(rec)
        df.approve_run(rec["id"], rec["revision"], method="auto_recipe")
        p = None
        for _ in range(300):  # wait up to ~10 min if another foreground flow holds the lock
            try:
                p = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=False), fixture=False)
                break
            except df.ForegroundBusy:
                cur = df.load_flow(rec["id"])
                if not cur or cur.get("status") == "cancelled":
                    p = df.preview(cur) if cur else df.preview(rec["id"])
                    break
                time.sleep(2.0)
        if p is None:
            p = df.preview(rec["id"])
        rec_now = df.load_flow(rec["id"]) or rec
        source_keys = rec_now.get("source_keys") or []
        gather_ev = next((s.get("evidence") or {} for s in (p.get("steps") or [])
                          if s.get("operation") == "research.gather_report"), {})
        if rec_now.get("no_change"):
            status = "no_change"
            msg = f"Research unchanged: {topic} — koi naya source nahi mila (delta schedule); report skip kiya."
            mark_result(sid, status, flow_id=rec["id"], message=msg, outputs={}, source_keys=source_keys,
                        new_sources=0, engine="", language=language, template=template)
            print(f"[sched] #{sid} no_change · {topic[:60]}")
            _set_worker_answer(worker, msg)
            return {"ok": True, "status": status, "message": msg, "flow_id": rec["id"], "schedule_id": sid, "outputs": {}}
        status = str(p.get("status") or "failed")
        msg = df._research_result_text(p, topic)
        outputs = p.get("outputs") or {}
        if status == "completed" and only_new and prev_sources:
            ns = int(gather_ev.get("new_sources") or 0)
            if ns:
                new_titles = [str(x)[:70] for x in (gather_ev.get("new_titles") or []) if str(x).strip()][:3]
                msg = f"{ns} naye source mile" + (f" ({'; '.join(new_titles)})" if new_titles else "") + " · " + msg
        mark_result(sid, status, flow_id=rec["id"], message=msg, outputs=outputs, source_keys=source_keys,
                    new_sources=(int(gather_ev.get("new_sources") or 0) if gather_ev else None),
                    engine=str(outputs.get("engine") or ""), language=language, template=template)
        if status == "completed":
            print(f"[sched] #{sid} completed · {topic[:60]} · {', '.join(Path(str(x)).name for x in outputs.get('phone_files', []))[:120]}")
        else:
            prev_state = get_schedule(sid) or {}
            retry_note = (f" · retry in {int(prev_state.get('retry_delay_s') or 180) // 60}m"
                          if float(prev_state.get("next_retry_at") or 0) > 0 else "")
            print(f"[sched] #{sid} {status} · {topic[:60]} · {msg[:140]}{retry_note}")
            try:
                from . import phone as _phone
                _phone.notify("Research schedule failed", f"#{sid} {topic[:50]}: {msg[:220]}{retry_note}", kind="schedule")
            except Exception:
                pass
        _set_worker_answer(worker, msg)
        return {"ok": status == "completed", "status": status, "message": msg, "flow_id": rec["id"],
                "schedule_id": sid, "outputs": outputs, "new_sources": int(gather_ev.get("new_sources") or 0)}
    except Exception as e:
        msg = f"Research schedule #{sid} failed: {type(e).__name__}: {str(e)[:180]}"
        print(f"[sched] {msg}")
        try:
            mark_result(sid, "failed", flow_id="", message=msg, outputs={}, language=language, template=template)
        except Exception:
            pass
        try:
            from . import phone as _phone
            _phone.notify("Research schedule failed", f"#{sid} {topic[:50]}: {str(e)[:180]}", kind="schedule")
        except Exception:
            pass
        _set_worker_answer(worker, msg)
        return {"ok": False, "status": "failed", "message": msg, "flow_id": "", "schedule_id": sid, "outputs": {}}


def spawn_run(schedule_id, worker=None, *, wait: bool = False) -> dict:
    """Run a schedule now in a daemon thread (or wait for completion). Never blocks the caller unless wait=True."""
    sched = get_schedule(schedule_id)
    if not sched:
        return {"ok": False, "error": f"Research schedule #{schedule_id} nahi mila."}
    sid = int(sched["id"])
    with _RUN_GUARD:
        if sid in _RUNNING:
            return {"ok": False, "error": f"Research schedule #{sid} already chal raha hai."}
        _RUNNING.add(sid)
    result_box: dict = {}

    def work():
        try:
            result_box["res"] = run_schedule_job(sched, worker=worker)
        finally:
            with _RUN_GUARD:
                _RUNNING.discard(sid)

    if wait:
        work()
        return result_box.get("res") or {"ok": False, "status": "failed", "message": "No result"}
    t = threading.Thread(target=work, daemon=True, name=f"deep-research-sched-{sid}")
    t.start()
    return {"ok": True, "started": True, "schedule_id": sid,
            "message": f"Research schedule #{sid} shuru: {sched.get('topic')} ({sched.get('formats_label') or formats_label(sched.get('formats'))}). "
                       "Report ready hote hi phone Files tab + notification aa jayega."}


def is_running(schedule_id) -> bool:
    try:
        return int(schedule_id) in _RUNNING
    except Exception:
        return False


class ResearchScheduler:
    """Daemon scheduler that checks due Auto Research schedules every ``tick`` seconds."""

    def __init__(self, *, worker=None, runner=None, tick: float = DEFAULT_TICK_S, now_fn=None):
        self.worker = worker
        self.runner = runner or (lambda sched, worker=None: run_schedule_job(sched, worker=worker))
        self.tick = max(1.0, float(tick))
        self.now = now_fn or datetime.now
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="deep-research-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick_once()
            except Exception as e:
                print(f"[sched] tick failed: {type(e).__name__}: {str(e)[:140]}")
            self._stop.wait(self.tick)

    def tick_once(self, now: datetime | None = None) -> list[int]:
        claimed = claim_due(now or self.now())
        ids: list[int] = []
        for sched in claimed:
            sid = int(sched["id"])
            ids.append(sid)
            print(f"[sched] due #{sid}: {sched.get('topic')} ({sched.get('time')})")

            def work(s=sched, i=sid):
                try:
                    self.runner(s, self.worker)
                except Exception as e:
                    msg = f"Research schedule #{i} failed: {type(e).__name__}: {str(e)[:160]}"
                    print(f"[sched] {msg}")
                    try:
                        mark_result(i, "failed", message=msg)
                    except Exception:
                        pass
                    _set_worker_answer(self.worker, msg)

            threading.Thread(target=work, daemon=True, name=f"deep-research-sched-{sid}").start()
        return ids
