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


def _allowed_day(days, d: date) -> bool:
    return not days or d.weekday() in days


def _hhmm_parts(hhmm: str) -> tuple[int, int]:
    h, m = hhmm.split(":")
    return int(h), int(m)


def _occurrence(schedule: dict, d: date) -> datetime:
    h, m = _hhmm_parts(str(schedule.get("time") or "08:00"))
    return datetime.combine(d, dtime(hour=h, minute=m))


def _last_due_occurrence(schedule: dict, now: datetime) -> datetime | None:
    """Most recent scheduled occurrence <= now that is still inside the catch-up window and existed after creation."""
    try:
        created = float(schedule.get("created_ts") or 0.0)
        catchup = max(0, int(schedule.get("catchup_minutes", DEFAULT_CATCHUP_MIN))) * 60.0
        days = normalize_days(schedule.get("days"))
    except Exception:
        return None
    now_ts = now.timestamp()
    for back in range(0, 9):
        d = (now - timedelta(days=back)).date()
        if not _allowed_day(days, d):
            continue
        occ = _occurrence(schedule, d)
        occ_ts = occ.timestamp()
        if occ_ts > now_ts:
            continue
        if created > 0 and occ_ts < created - 60:
            return None
        if now_ts - occ_ts > catchup:
            return None
        return occ
    return None


def next_run_dt(schedule: dict, now: datetime | None = None) -> datetime | None:
    if not schedule.get("enabled", True):
        return None
    now = now or datetime.now()
    try:
        days = normalize_days(schedule.get("days"))
        created = float(schedule.get("created_ts") or 0.0)
        catchup = max(0, int(schedule.get("catchup_minutes", DEFAULT_CATCHUP_MIN))) * 60.0
    except Exception:
        return None
    # If an occurrence is currently due (catch-up window) and not yet fired, it will run on the next scheduler tick.
    occ = _last_due_occurrence(schedule, now)
    if occ is not None and schedule.get("last_fired_date") != occ.strftime("%Y-%m-%d"):
        return now + timedelta(seconds=20)
    for add in range(0, 9):
        d = (now + timedelta(days=add)).date()
        if not _allowed_day(days, d):
            continue
        cand = _occurrence(schedule, d)
        if cand.timestamp() <= now.timestamp() + 0.5:
            continue
        if created > 0 and cand.timestamp() < created - 60:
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
    out["days_label"] = days_label(s.get("days"))
    try:
        nxt = next_run_dt(s, now)
    except Exception:
        nxt = None
    out["next_run"] = nxt.strftime("%Y-%m-%d %H:%M") if nxt else ""
    out["next_run_label"] = nxt.strftime("%a %d %b, %H:%M") if nxt else ""
    out["next_run_ts"] = round(nxt.timestamp(), 1) if nxt else 0.0
    out["last_files"] = list(s.get("last_files") or [])
    out["last_status"] = str(s.get("last_status") or "never")
    return out


def list_schedules(now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    with _LOCK:
        rows = [s for s in _load_data()["schedules"] if isinstance(s, dict)]
    rows.sort(key=lambda s: (str(s.get("time") or "99:99"), int(s.get("id") or 0)))
    return [_view(s, now) for s in rows]


def add_schedule(topic: str, time_hhmm: str, *, days=None, formats=None, style: str = "APA 7", name: str = "",
                 enabled: bool = True, catchup_minutes: int = DEFAULT_CATCHUP_MIN, now: datetime | None = None) -> dict:
    topic = re.sub(r"\s+", " ", str(topic or "")).strip()[:200]
    if len(topic) < 2:
        raise ValueError("Research topic batao (at least 2 characters).")
    hhmm = normalize_hhmm(str(time_hhmm or ""))
    if not hhmm:
        raise ValueError("Time format HH:MM use karo (e.g. 08:00 or 19:30).")
    dlist = normalize_days(days)
    fmt = normalize_formats(formats)
    st = "MLA" if str(style or "").strip().lower() == "mla" else "APA 7"
    try:
        catch = max(0, min(720, int(catchup_minutes)))
    except Exception:
        catch = DEFAULT_CATCHUP_MIN
    now = now or datetime.now()
    with _LOCK:
        data = _load_data()
        nid = max([int(data.get("next_id") or 1)] + [int(s.get("id") or 0) + 1 for s in data["schedules"]])
        item = {"id": nid, "kind": "research", "name": (name or topic)[:80], "topic": topic, "time": hhmm,
                "days": dlist, "formats": fmt, "style": st, "enabled": bool(enabled),
                "catchup_minutes": catch, "created": now.strftime("%Y-%m-%d %H:%M:%S"),
                "created_ts": now.timestamp(), "updated_ts": now.timestamp(),
                "last_fired_date": "", "last_fired_at": 0.0, "last_run_at": 0.0,
                "last_status": "never", "last_message": "", "last_flow_id": "", "last_files": [], "run_count": 0}
        data["schedules"].append(item)
        data["next_id"] = nid + 1
        _save_data(data)
        return _view(item, now)


def update_schedule(schedule_id, **fields) -> dict:
    allowed = {"topic", "time", "days", "formats", "style", "name", "enabled", "catchup_minutes"}
    with _LOCK:
        data = _load_data()
        item = next((s for s in data["schedules"] if int(s.get("id", -1)) == int(schedule_id)), None)
        if item is None:
            raise ValueError(f"Research schedule #{schedule_id} nahi mila.")
        timing_changed = False
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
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
                dl = normalize_days(v)
                timing_changed = timing_changed or dl != item.get("days")
                item["days"] = dl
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
        if timing_changed:
            item["last_fired_date"] = ""  # new time/day may still run later today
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


def claim_due(now: datetime | None = None) -> list[dict]:
    """Atomically claim due schedules (marks last_fired_date before running) so each occurrence fires once."""
    now = now or datetime.now()
    claimed: list[dict] = []
    with _LOCK:
        data = _load_data()
        changed = False
        for s in data["schedules"]:
            if not s.get("enabled", True):
                continue
            occ = _last_due_occurrence(s, now)
            if occ is None:
                continue
            key = occ.strftime("%Y-%m-%d")
            if s.get("last_fired_date") == key:
                continue
            s["last_fired_date"] = key
            s["last_fired_at"] = now.timestamp()
            s["last_status"] = "started"
            s["last_message"] = f"Scheduled run started ({now.strftime('%H:%M')})"
            s["run_count"] = int(s.get("run_count") or 0) + 1
            changed = True
            c = dict(s)
            c["_occurrence"] = occ.strftime("%Y-%m-%d %H:%M")
            claimed.append(c)
        if changed:
            _save_data(data)
    return claimed


def mark_result(schedule_id, status: str, *, flow_id: str = "", message: str = "", outputs: dict | None = None,
                now: datetime | None = None) -> dict | None:
    now = now or datetime.now()
    outputs = outputs or {}
    files: list[str] = []
    for key in ("phone_files",):
        v = outputs.get(key)
        if isinstance(v, list):
            files += [Path(str(x)).name for x in v if x]
    for key in ("filename", "phone_file", "docx", "pdf", "xlsx"):
        v = outputs.get(key)
        if v and Path(str(v)).name not in files:
            files.append(Path(str(v)).name)
    with _LOCK:
        data = _load_data()
        item = next((s for s in data["schedules"] if int(s.get("id", -1)) == int(schedule_id)), None)
        if item is None:
            return None
        item["last_status"] = str(status or "failed")[:30]
        item["last_message"] = str(message or "")[:400]
        item["last_flow_id"] = str(flow_id or "")[:60]
        item["last_run_at"] = now.timestamp()
        item["last_files"] = files[:12]
        item["last_engine"] = str(outputs.get("engine") or "")[:30]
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
        lines.append(f"#{s['id']} [{st}] {s['days_label']} {s['time']} — {s['topic']} ({s['formats_label']})"
                     f"{nxt} · last: {last}")
    return "\n".join(lines)


def schedule_brief(s: dict) -> str:
    nxt = f" Next run: {s['next_run_label']}." if s.get("next_run_label") else ""
    return (f"Research schedule #{s['id']} set: {s['days_label']} {s['time']} — {s['topic']} ({s['formats_label']}) "
            f"→ phone Files tab.{nxt}")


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


def _strip_schedule_words(text: str, time_span: tuple[int, int, int] | None) -> str:
    t = text
    if time_span:
        _, a, b = time_span
        t = (t[:a] + " " + t[b:])
    # recurring / weekday phrases
    t = re.sub(r"\bhar\s+(?:(?:din|subah|shaam|raat|roz|weekday|weekend|monday|tuesday|wednesday|thursday|friday|"
               r"saturday|sunday|somvar|somwar|mangalvar|mangalwar|budhvar|budhwar|guruvar|guruwar|shukravar|"
               r"shukrawar|shanivar|shaniwar|ravivar|raviwar))\b", " ", t)
    t = re.sub(r"\b(?:rozana|roz|har\s+din|har\s+subah|har\s+shaam|har\s+raat|daily|every\s*day|every\s+morning|"
               r"every\s+evening|every\s+night|each\s+day|roz\s+subah|roz\s+shaam)\b", " ", t)
    t = re.sub(r"\b(?:weekdays?|weekends?|mon\s*[-–to]+\s*fri|sat\s*[-–to/]+\s*sun|office\s+days?)\b", " ", t)
    for w in sorted(_WEEKDAY_WORDS, key=len, reverse=True):
        t = re.sub(rf"(?<![\w]){re.escape(w)}(?![\w])", " ", t)
    # scheduling directives
    t = re.sub(r"\b(?:to\s+)?(?:auto\s+research\s+|research\s+)?schedul(?:e|ed|ing)\b"
               r"(?:\s+(?:karo|kar\s*do|kro|kar\s*de|kar\s+dena|karna|set\s*karo|set\s+kar\s*do|set\s+karna|"
               r"laga\s*do|lagao|lagana|me\s+daal\s*do|mein\s+daal\s+do))?", " ", t)
    t = re.sub(r"\b(?:set\s+kar\s*do|set\s*karo|set\s+karna|time\s+set\s+karo)\b", " ", t)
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
    # ---- add (needs research + schedule/recurring wording + a time)
    if not re.search(r"\b(?:research|auto\s+research)\b", low):
        return None
    sched_word = re.search(r"\bschedul(?:e|ed|ing)\b|\b(?:set\s+kar\s*do|set\s+karna|lagao|laga\s*do|set\s+karo)\b", low)
    recurring = re.search(r"\b(?:roz|rozana|har\s+din|har\s+subah|har\s+shaam|daily|every\s*day|every\s+morning|"
                          r"every\s+evening|every\s+night|weekdays?|weekends?)\b", low) or parse_days_from_text(low)
    time_hit = parse_time_from_text(low)
    if not (sched_word or recurring):
        return None
    if not time_hit:
        return {"action": "invalid", "error": "Time batao — e.g. “roz subah 8 baje” ya “daily 08:00”."}
    hhmm, _, _ = time_hit
    days = parse_days_from_text(low)
    # Build a clean research command, then reuse the proven Hinglish research parser for topic/formats/style.
    cleaned = _strip_schedule_words(low, time_hit)
    if not re.search(r"\bresearch\b", cleaned):
        cleaned = "auto research on " + cleaned
    try:
        from . import deskflow as _df
        params = _df._parse_research_params(cleaned, None)
        topic = str(params.get("topic") or "").strip()
        formats = list(params.get("formats") or ["docx", "pdf"])
        style = str(params.get("style") or "APA 7")
    except Exception:
        topic, formats, style = "", ["docx", "pdf"], "APA 7"
    if not topic or len(topic) < 2 or re.fullmatch(r"(?:on|it|this|ye|yeh|research|schedule|daily|every\s*day)", topic, re.I):
        return {"action": "invalid", "error": "Research topic bhi batao — e.g. “Auto research on climate finance 2026 roz subah 8 baje schedule karo”."}
    return {"action": "add", "topic": topic, "time": hhmm, "days": days, "formats": normalize_formats(formats),
            "style": style, "name": topic[:70]}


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
    return f"Auto research on {schedule.get('topic')} aur PDF bana ke phone bhejo"


def run_schedule_job(schedule: dict, worker=None) -> dict:
    """Run one schedule now: create + auto-approve an auto_research_document plan, execute, mark result, notify."""
    sid = int(schedule["id"])
    topic = str(schedule.get("topic") or "").strip()
    formats = normalize_formats(schedule.get("formats"))
    style = str(schedule.get("style") or "APA 7")
    from . import deskflow as df
    try:
        rec = df.create_draft(schedule_command_text(schedule), source="schedule", recipe_id="auto_research_document",
                              settings={"topic": topic, "formats": formats, "style": style,
                                        "title": f"Deep Research: {topic[:80]}"})
        # Defensive: make sure overrides survived any parser differences.
        rec["params"]["topic"] = topic
        rec["params"]["formats"] = formats
        rec["params"]["style"] = style
        rec["params"]["title"] = f"Deep Research: {topic[:80]}"
        for st in rec.get("steps") or []:
            if st.get("operation") == "research.gather_report":
                st["inputs"]["topic"] = topic
                st["inputs"]["style"] = style
            elif st.get("operation") == "document.render_auto":
                st["inputs"]["topic"] = topic
                st["inputs"]["title"] = rec["params"]["title"]
                st["inputs"]["style"] = style
                st["inputs"]["formats"] = formats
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
        status = str(p.get("status") or "failed")
        msg = df._research_result_text(p, topic)
        outputs = p.get("outputs") or {}
        mark_result(sid, status, flow_id=rec["id"], message=msg, outputs=outputs)
        if status == "completed":
            print(f"[sched] #{sid} completed · {topic[:60]} · {', '.join(Path(str(x)).name for x in outputs.get('phone_files', []))[:120]}")
        else:
            print(f"[sched] #{sid} {status} · {topic[:60]} · {msg[:140]}")
            try:
                from . import phone as _phone
                _phone.notify("Research schedule failed", f"#{sid} {topic[:50]}: {msg[:220]}", kind="schedule")
            except Exception:
                pass
        _set_worker_answer(worker, msg)
        return {"ok": status == "completed", "status": status, "message": msg, "flow_id": rec["id"],
                "schedule_id": sid, "outputs": outputs}
    except Exception as e:
        msg = f"Research schedule #{sid} failed: {type(e).__name__}: {str(e)[:180]}"
        print(f"[sched] {msg}")
        try:
            mark_result(sid, "failed", flow_id="", message=msg, outputs={})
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
