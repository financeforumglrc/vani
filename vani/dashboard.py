"""Task history, command learning (shortcuts + habits) and the local HTML dashboard.

Every finished task (quick or AI) is recorded with how long it took and how it ended. Explicit shortcuts learned
from phrases like "when I say morning do open youtube and github" are stored locally and expanded before a
command runs. The dashboard at %LOCALAPPDATA%\\Vani\\dashboard.html shows tasks, durations and everything Deep
has learned: shortcuts, remembered facts, workflows, plugins and repeated-command habits.
"""
from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

from .vault import data_dir

DB = data_dir() / "deep.db"
HTML_PATH = data_dir() / "dashboard.html"
_FAIL = re.compile(r"\b(couldn't|could not|failed|unable|can't|cannot|didn't work|error|not started)\b", re.I)
_ZERO_FAIL = re.compile(r"\b0\s+(?:failed|failures?|errors?)\b", re.I)  # "0 failed" is a success, not a failure


_TYPE_RULES = (
    ("Form / Autofill", r"\b(fill|autofill|auto-fill|form|google form|application form|registration)\b"),
    ("Screen Drawing / Guide", r"\b(draw|sketch|annotate|point to|circle|underline|highlight|clear the screen|write .*screen|screen par)\b"),
    ("Game", r"\b(game|tic ?tac ?toe|zero kata|connect four|rock paper|guess the number|hangman|memory match|2048|snake|breakout)\b"),
    ("Voice Game", r"\b(play trivia|trivia|antakshari|shayari|guess the animal|20 questions|voice game|guess game|start quiz)\b"),
    ("Coding / Project", r"\b(code|coding|debug|refactor|git|commit|repo|repository|function|bug|tests?|program|script)\b"),
    ("Documents / Office", r"\b(document|pdf|docx|excel|word|powerpoint|spreadsheet|slide|report|resume|cv|letter)\b"),
    ("Study / Research", r"\b(notes?|flashcards?|quiz|study|summari[sz]e|explain|lecture|research)\b"),
    ("Second Brain / Sources", r"\b(second brain|brain|index|source|github|search my|find .* (files|notes|documents))\b"),
    ("Memory / Owner", r"\b(remember|forget|memory|my profile|about me|who am i|my cv|my resume|my details|owner)\b"),
    ("Dashboard / Audit", r"\b(dashboard|audit|session report|doctor|benchmark|features? list)\b"),
    ("Briefing / Today", r"\b(briefing|brief me|reminders?|routines?|job applications?|follow[- ]?ups?)\b"),
    ("Voice / Chat", r"\b(wake|listen|speak|talk|voice|greet|hello|hi\b|budget|sleep)\b"),
    ("Browser / Web", r"\b(open|goto|go to|visit|search|youtube|gmail|chrome|tab|click|scroll|website|download|upload|login|link)\b"),
    ("Windows / System", r"\b(minimi[sz]e|maximi[sz]e|window|volume|brightness|wi-?fi|terminal|powershell|notepad|calculator|vscode|vs code|opencode|settings)\b"),
)


def classify_task(command: str) -> str:
    """Short human label for what kind of task a prompt was."""
    text = (command or "").lower()
    for label, pat in _TYPE_RULES:
        if re.search(pat, text):
            return label
    return "General"


def _connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, "
                "ts_epoch REAL NOT NULL, command TEXT, source TEXT, duration_s REAL, status TEXT, answer TEXT)")
    cols = {r[1] for r in con.execute("PRAGMA table_info(tasks)").fetchall()}
    for name, decl in (("task_type", "TEXT"), ("model", "TEXT"), ("steps", "INTEGER DEFAULT 0"),
                       ("tools", "TEXT"), ("error", "TEXT"), ("meta", "TEXT")):
        if name not in cols:
            try:
                con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {decl}")
            except sqlite3.OperationalError:
                pass
    con.execute("CREATE TABLE IF NOT EXISTS aliases (phrase TEXT PRIMARY KEY, expansion TEXT NOT NULL, "
                "created TEXT, uses INTEGER DEFAULT 0)")
    con.execute("CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, "
                "ts_epoch REAL NOT NULL, kind TEXT, name TEXT, detail TEXT, status TEXT, duration_ms REAL, "
                "model TEXT, task_id INTEGER DEFAULT 0, meta TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_audit_epoch ON audit_events(ts_epoch DESC)")
    con.execute("CREATE TABLE IF NOT EXISTS voice_turns (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, "
                "ts_epoch REAL NOT NULL, session_id TEXT, role TEXT, text TEXT, latency_ms REAL, model TEXT, "
                "prompt_tokens INTEGER DEFAULT 0, response_tokens INTEGER DEFAULT 0, cost_usd REAL DEFAULT 0, meta TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_voice_session ON voice_turns(session_id, id)")
    return con


def _norm(text: str) -> str:
    s = " ".join((text or "").strip().lower().split())
    return s.strip(" .,!?।")


def _outcome(answer: str, status: str | None = None) -> str:
    if status:
        return status
    a = (answer or "").strip()
    if a.lower().startswith("stopped") or a.lower() == "cancelled.":
        return "stopped"
    if _FAIL.search(_ZERO_FAIL.sub("", a[:300])):
        return "failed"
    return "done"


# ---------------- records ----------------
def record_event(kind: str, name: str, detail: str = "", status: str = "ok", duration_ms: float = 0.0,
                 model: str = "", task_id: int = 0, meta: dict | None = None) -> int:
    """Append one structured audit-log entry (task, tool call, portal/memory/brain action...)."""
    now = time.time()
    try:
        meta_s = json.dumps(meta or {}, ensure_ascii=False, default=str)[:4000]
    except Exception:
        meta_s = "{}"
    con = _connect()
    try:
        cur = con.execute("INSERT INTO audit_events(ts,ts_epoch,kind,name,detail,status,duration_ms,model,task_id,meta) "
                          "VALUES(?,?,?,?,?,?,?,?,?,?)",
                          (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), now, (kind or "event")[:40],
                           (name or "")[:300], (detail or "")[:4000], (status or "ok")[:20],
                           round(max(0.0, float(duration_ms or 0.0)), 1), (model or "")[:120], int(task_id or 0), meta_s))
        con.commit()
        return int(cur.lastrowid)
    finally:
        con.close()


def record_tool(name: str, detail: str, ok: bool = True, duration_ms: float = 0.0, model: str = "",
                task_id: int = 0, blocked: bool = False) -> int:
    status = "blocked" if blocked else ("ok" if ok else "failed")
    return record_event("tool", name, detail, status=status, duration_ms=duration_ms, model=model, task_id=task_id)


def record_task(command: str, duration_s: float, answer: str = "", status: str | None = None, source: str = "",
                task_type: str | None = None, model: str = "", steps: int = 0, tools: list | None = None,
                error: str = "", latency_ms: float | None = None, meta: dict | None = None) -> int:
    now = time.time()
    out = _outcome(answer, status)
    kind = task_type or classify_task(command)
    dur_s = round(max(0.0, float(duration_s or 0)), 2)
    dur_ms = round(max(0.0, float(latency_ms if latency_ms is not None else dur_s * 1000)), 1)
    tools = list(tools or [])
    meta_all = dict(meta or {})
    meta_all.update({"source": source or "", "steps": int(steps or 0), "tools": tools, "prompt": (command or "")[:500]})
    con = _connect()
    try:
        try:
            tools_s = json.dumps(tools, ensure_ascii=False, default=str)[:8000]
            meta_s = json.dumps(meta_all, ensure_ascii=False, default=str)[:8000]
        except Exception:
            tools_s, meta_s = "[]", "{}"
        cur = con.execute(
            "INSERT INTO tasks(ts,ts_epoch,command,source,duration_s,status,answer,task_type,model,steps,tools,error,meta) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), now, (command or "")[:500], (source or "")[:40],
             dur_s, out, (answer or "")[:1200], kind, (model or "")[:120], int(steps or 0), tools_s,
             (error or "")[:500], meta_s))
        tid = int(cur.lastrowid)
        con.commit()
    finally:
        con.close()
    detail = (answer or "")[:2000]
    if error:
        detail += f"\nError: {error}"[:500]
    record_event("task", kind, detail, status=out, duration_ms=dur_ms, model=model, task_id=tid,
                 meta={"source": source or "", "steps": int(steps or 0), "tools": tools[:30], "prompt": command[:500]})
    return tid


_TASK_KEYS = ("id", "ts", "ts_epoch", "command", "source", "duration_s", "status", "answer",
              "task_type", "model", "steps", "tools", "error", "meta")


def _task_row(r) -> dict:
    d = dict(zip(_TASK_KEYS, r))
    for k in ("tools", "meta"):
        try:
            d[k] = json.loads(d[k]) if d.get(k) else ([] if k == "tools" else {})
        except Exception:
            d[k] = [] if k == "tools" else {}
    d["steps"] = int(d.get("steps") or 0)
    d["model"] = d.get("model") or ""
    d["task_type"] = d.get("task_type") or classify_task(d.get("command") or "")
    d["duration_ms"] = round(float(d.get("duration_s") or 0) * 1000, 1)
    return d


def recent_tasks(limit: int = 60, since_epoch: float | None = None) -> list[dict]:
    con = _connect()
    try:
        sql = ("SELECT id,ts,ts_epoch,command,source,duration_s,status,answer,task_type,model,steps,tools,error,meta "
               "FROM tasks ")
        if since_epoch is not None:
            rows = con.execute(sql + "WHERE ts_epoch>=? ORDER BY ts_epoch DESC, id DESC LIMIT ?",
                               (since_epoch, limit)).fetchall()
        else:
            rows = con.execute(sql + "ORDER BY ts_epoch DESC, id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        con.close()
    return [_task_row(r) for r in rows]


def record_voice_turn(role: str, text: str, *, latency_ms: float | None = None, model: str = "",
                      session_id: str = "", prompt_tokens: int = 0, response_tokens: int = 0,
                      cost_usd: float = 0.0, meta: dict | None = None, audit: bool = True) -> int:
    """Store one Gemini Live voice transcript line (user or assistant) with latency/tokens/cost; assistant turns
    also append a `voice` entry to the unified audit log."""
    role = "assistant" if str(role).lower().startswith("assist") else "user"
    text = (text or "").strip()[:2000]
    if not text:
        return 0
    now = time.time()
    ms = None if latency_ms is None else round(max(0.0, float(latency_ms)), 1)
    meta_s = json.dumps(meta or {}, ensure_ascii=False, default=str)[:3000]
    con = _connect()
    try:
        cur = con.execute(
            "INSERT INTO voice_turns(ts,ts_epoch,session_id,role,text,latency_ms,model,prompt_tokens,response_tokens,"
            "cost_usd,meta) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), now, (session_id or "voice")[:80], role, text,
             ms, (model or "")[:120], int(prompt_tokens or 0), int(response_tokens or 0), round(float(cost_usd or 0.0), 6),
             meta_s))
        vid = int(cur.lastrowid)
        con.commit()
    finally:
        con.close()
    if role == "assistant" and audit:
        try:
            record_event("voice", "assistant turn", text[:1200], status="ok", duration_ms=ms or 0.0, model=model,
                         task_id=vid, meta={"session_id": session_id, "prompt_tokens": int(prompt_tokens or 0),
                                            "response_tokens": int(response_tokens or 0),
                                            "cost_usd": round(float(cost_usd or 0.0), 6)})
        except Exception:
            pass
    return vid


def voice_transcript(limit: int = 200, session_id: str = "") -> list[dict]:
    """Voice transcript newest first: id, ts, session_id, role, text, latency_ms, model, tokens, cost_usd, meta."""
    con = _connect()
    try:
        if session_id:
            rows = con.execute("SELECT id,ts,ts_epoch,session_id,role,text,latency_ms,model,prompt_tokens,"
                               "response_tokens,cost_usd,meta FROM voice_turns WHERE session_id=? ORDER BY id DESC LIMIT ?",
                               (session_id, max(1, min(int(limit or 200), 1000)))).fetchall()
        else:
            rows = con.execute("SELECT id,ts,ts_epoch,session_id,role,text,latency_ms,model,prompt_tokens,"
                               "response_tokens,cost_usd,meta FROM voice_turns ORDER BY id DESC LIMIT ?",
                               (max(1, min(int(limit or 200), 1000)),)).fetchall()
    finally:
        con.close()
    keys = ("id", "ts", "ts_epoch", "session_id", "role", "text", "latency_ms", "model", "prompt_tokens",
            "response_tokens", "cost_usd", "meta")
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except Exception:
            d["meta"] = {}
        d["cost_usd"] = round(float(d.get("cost_usd") or 0.0), 6)
        d["prompt_tokens"] = int(d.get("prompt_tokens") or 0)
        d["response_tokens"] = int(d.get("response_tokens") or 0)
        out.append(d)
    return out


def voice_stats() -> dict:
    """Summary of recorded live voice sessions for the portal."""
    con = _connect()
    try:
        row = con.execute("SELECT COUNT(*), COUNT(DISTINCT session_id), AVG(CASE WHEN role='assistant' THEN latency_ms END), "
                          "SUM(CASE WHEN role='assistant' THEN cost_usd ELSE 0 END), MAX(ts_epoch) FROM voice_turns").fetchone()
        sessions = con.execute("SELECT session_id, COUNT(*), MIN(ts), MAX(ts), SUM(CASE WHEN role='assistant' THEN cost_usd ELSE 0 END) "
                               "FROM voice_turns GROUP BY session_id ORDER BY MAX(ts_epoch) DESC LIMIT 12").fetchall()
    finally:
        con.close()
    return {"turns": int(row[0] or 0), "sessions": int(row[1] or 0),
            "avg_latency_ms": round(float(row[2] or 0.0), 1), "cost_usd": round(float(row[3] or 0.0), 6),
            "last_epoch": float(row[4] or 0.0),
            "recent_sessions": [{"session_id": s[0], "turns": int(s[1] or 0), "start": s[2], "end": s[3],
                                 "cost_usd": round(float(s[4] or 0.0), 6)} for s in sessions]}


def audit_log(limit: int = 200, status: str = "", kind: str = "", q: str = "") -> list[dict]:
    """Unified audit log newest first: tasks, tool calls and portal actions with status and latency."""
    where, args = [], []
    if status:
        where.append("status=?"); args.append(status)
    if kind:
        where.append("kind=?"); args.append(kind)
    if q:
        where.append("(name LIKE ? OR detail LIKE ? OR model LIKE ?)"); args += [f"%{q}%"] * 3
    sql = "SELECT id,ts,ts_epoch,kind,name,detail,status,duration_ms,model,task_id,meta FROM audit_events"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts_epoch DESC, id DESC LIMIT ?"
    args.append(max(1, min(int(limit or 200), 1000)))
    con = _connect()
    try:
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    keys = ("id", "ts", "ts_epoch", "kind", "name", "detail", "status", "duration_ms", "model", "task_id", "meta")
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        try:
            d["meta"] = json.loads(d.get("meta") or "{}")
        except Exception:
            d["meta"] = {}
        d["duration_ms"] = round(float(d.get("duration_ms") or 0), 1)
        out.append(d)
    return out


def analytics(days: int = 14) -> dict:
    """Aggregates for the dashboard charts: daily tasks, status/type/source pies, latency and top prompts."""
    days = max(1, min(int(days or 14), 90))
    now = time.time()
    since = now - days * 86400
    con = _connect()
    try:
        rows = con.execute("SELECT ts_epoch,duration_s,status,task_type,source,command FROM tasks WHERE ts_epoch>=? "
                           "ORDER BY ts_epoch", (since,)).fetchall()
        all_rows = con.execute("SELECT COUNT(*), AVG(duration_s) FROM tasks").fetchone()
    finally:
        con.close()
    day_keys = [time.strftime("%Y-%m-%d", time.localtime(now - i * 86400)) for i in range(days - 1, -1, -1)]
    series = {d: {"day": d, "label": d[5:], "total": 0, "done": 0, "failed": 0, "stopped": 0, "ms": 0.0} for d in day_keys}
    status_counts: dict[str, int] = {}
    type_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    prompt_counts: dict[str, dict] = {}
    durations: list[float] = []
    for ts, dur, status, kind, source, command in rows:
        d = time.strftime("%Y-%m-%d", time.localtime(ts))
        ms = float(dur or 0) * 1000.0
        if d in series:
            e = series[d]; e["total"] += 1; e["ms"] += ms
            if status in ("done", "failed", "stopped"):
                e[status] += 1
            else:
                e["done"] += 1
        status_counts[status or "unknown"] = status_counts.get(status or "unknown", 0) + 1
        kind = kind or "General"
        type_counts[kind] = type_counts.get(kind, 0) + 1
        source = source or "unknown"
        source_counts[source] = source_counts.get(source, 0) + 1
        durations.append(ms)
        key = _norm(command)[:80]
        if key:
            p = prompt_counts.setdefault(key, {"prompt": (command or "").strip()[:120], "count": 0, "ms": 0.0,
                                              "failed": 0})
            p["count"] += 1; p["ms"] += ms
            if status == "failed":
                p["failed"] += 1
    for e in series.values():
        e["avg_ms"] = round(e["ms"] / e["total"], 1) if e["total"] else 0.0
        e["ms"] = round(e["ms"], 1)
    durations.sort()
    p95 = round(durations[min(len(durations) - 1, int(len(durations) * 0.95))], 1) if durations else 0.0
    top = sorted(prompt_counts.values(), key=lambda x: (-x["count"], -x["ms"]))[:12]
    for p in top:
        p["avg_ms"] = round(p["ms"] / p["count"], 1) if p["count"] else 0.0
        p["ms"] = round(p["ms"], 1)
    return {
        "days": [series[d] for d in day_keys], "status": status_counts, "types": type_counts,
        "sources": source_counts, "prompts": top, "latency": {
            "avg_ms": round(sum(durations) / len(durations), 1) if durations else 0.0,
            "p95_ms": p95, "max_ms": round(max(durations), 1) if durations else 0.0,
            "total_ms": round(sum(durations), 1),
        },
        "all_time": int(all_rows[0] or 0), "window_days": days,
    }


def stats(days: int = 7) -> dict:
    since = time.time() - days * 86400
    con = _connect()
    try:
        rows = con.execute("SELECT duration_s, status, ts_epoch, task_type, source FROM tasks "
                           "WHERE ts_epoch>=? ORDER BY ts_epoch", (since,)).fetchall()
        all_time = con.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
    finally:
        con.close()
    total = len(rows)
    done = sum(1 for r in rows if r[1] == "done")
    failed = sum(1 for r in rows if r[1] == "failed")
    stopped = sum(1 for r in rows if r[1] == "stopped")
    total_s = sum(float(r[0] or 0) for r in rows)
    by_day: dict[str, int] = {}
    by_type: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for _d, _s, ts, kind, src in rows:
        day = time.strftime("%Y-%m-%d", time.localtime(ts))
        by_day[day] = by_day.get(day, 0) + 1
        k = kind or classify_task("")
        by_type[k] = by_type.get(k, 0) + 1
        so = src or "unknown"
        by_source[so] = by_source.get(so, 0) + 1
    return {"days": days, "total": total, "done": done, "failed": failed, "stopped": stopped, "all_time": all_time,
            "success_rate": round(100.0 * done / total, 1) if total else 0.0,
            "total_seconds": round(total_s, 2), "avg_seconds": round(total_s / total, 2) if total else 0.0,
            "by_day": by_day, "by_type": by_type, "by_source": by_source}


def top_commands(limit: int = 8, days: int = 30) -> list[dict]:
    since = time.time() - days * 86400
    con = _connect()
    try:
        rows = con.execute("SELECT command, duration_s FROM tasks WHERE ts_epoch>=?", (since,)).fetchall()
    finally:
        con.close()
    agg: dict[str, list[float]] = {}
    for cmd, dur in rows:
        key = _norm(cmd)
        if not key:
            continue
        agg.setdefault(key, []).append(float(dur or 0))
    out = [{"command": k, "count": len(v), "avg_seconds": round(sum(v) / len(v), 2)} for k, v in agg.items()]
    out.sort(key=lambda x: (-x["count"], x["command"]))
    return out[:limit]


def habits(min_count: int = 3, limit: int = 5) -> list[dict]:
    """Commands you repeat often that are not already shortcuts — candidates for learning."""
    aliases = {a["expansion"].strip().lower() for a in list_aliases()}
    out = [c for c in top_commands(limit=25, days=30) if c["count"] >= min_count and c["command"] not in aliases]
    return out[:limit]


# ---------------- learned shortcuts ----------------
def learn_alias(phrase: str, expansion: str) -> str:
    p, e = _norm(phrase), " ".join((expansion or "").strip().split())
    if not p or len(p) > 100:
        raise ValueError("The shortcut phrase must be 1-100 characters.")
    if not e or len(e) > 300:
        raise ValueError("The shortcut action must be 1-300 characters.")
    if _norm(e) == p:
        raise ValueError("A shortcut cannot point to itself.")
    con = _connect()
    try:
        con.execute("INSERT INTO aliases(phrase,expansion,created,uses) VALUES(?,?,?,0) "
                    "ON CONFLICT(phrase) DO UPDATE SET expansion=excluded.expansion, created=excluded.created",
                    (p, e, time.strftime("%Y-%m-%d %H:%M:%S")))
        con.commit()
    finally:
        con.close()
    return p


def forget_alias(phrase: str) -> bool:
    con = _connect()
    try:
        cur = con.execute("DELETE FROM aliases WHERE phrase=?", (_norm(phrase),))
        con.commit()
        return cur.rowcount > 0
    finally:
        con.close()


def list_aliases() -> list[dict]:
    con = _connect()
    try:
        rows = con.execute("SELECT phrase,expansion,created,uses FROM aliases ORDER BY uses DESC, phrase").fetchall()
    finally:
        con.close()
    return [{"phrase": r[0], "expansion": r[1], "created": r[2], "uses": r[3]} for r in rows]


def expand_alias(text: str) -> str | None:
    """Expand a learned shortcut (up to 3 levels, cycle-safe). Returns None when the text is not a shortcut."""
    initial = _norm(text)
    if not initial or not DB.exists():
        return None
    cur, changed, seen = initial, False, set()
    con = _connect()
    try:
        for _ in range(3):
            if not cur or cur in seen:
                break
            seen.add(cur)
            row = con.execute("SELECT expansion FROM aliases WHERE phrase=?", (cur,)).fetchone()
            if not row:
                break
            con.execute("UPDATE aliases SET uses=uses+1 WHERE phrase=?", (cur,))
            con.commit()
            cur, changed = _norm(row[0]), True
    finally:
        con.close()
    return cur if changed and cur and cur != initial else None


# ---------------- text summaries (voice/typed) ----------------
def tasks_text(days: int | None = 1) -> str:
    since = time.time() - days * 86400 if days else None
    rows = list(reversed(recent_tasks(limit=120, since_epoch=since)))
    if not rows:
        return "No tasks recorded yet. Ask me to do something first."
    lines = [f"{len(rows)} task(s) — {stats(days or 1)['total_seconds']} s total:" if days else f"{len(rows)} recent task(s):"]
    for r in rows[-15:]:
        cmd = (r["command"] or "").replace("\n", " ")[:70]
        lines.append(f"- {r['ts'][11:16]} {cmd} — {r['duration_s']} s — {r['status']}")
    return "\n".join(lines)


def learned_snapshot() -> dict:
    aliases = list_aliases()
    facts = []
    try:
        from . import vault
        facts = vault.default_vault().list_all(limit=30)
    except Exception:
        pass
    workflows = []
    try:
        from . import workflows
        workflows = workflows.list_workflows()
    except Exception:
        pass
    plugins = []
    try:
        from . import plugins
        plugins = plugins.installed()
    except Exception:
        pass
    return {"aliases": aliases, "facts": facts, "workflows": workflows, "plugins": plugins, "habits": habits()}


def learned_text() -> str:
    snap = learned_snapshot()
    lines = ["What I have learned from you:"]
    if snap["aliases"]:
        lines.append("Shortcuts:")
        for a in snap["aliases"][:12]:
            lines.append(f"- '{a['phrase']}' → {a['expansion']} (used {a['uses']} time(s))")
    else:
        lines.append("- Shortcuts: none yet. Say: when I say morning do open youtube and github.")
    lines.append(f"- Remembered facts: {len(snap['facts'])}" + (
        " (" + "; ".join(f"{k}: {v[:40]}" for k, v in snap["facts"][:6]) + ")" if snap["facts"] else ""))
    if snap["workflows"]:
        lines.append("- Workflows: " + ", ".join(w["name"] for w in snap["workflows"][:8]))
    if snap["plugins"]:
        lines.append("- Plugins: " + ", ".join(p.get("name", p.get("id", "?")) for p in snap["plugins"][:8]))
    if snap["habits"]:
        lines.append("- Repeated commands I noticed: " + "; ".join(
            f"'{h['command']}' x{h['count']}" for h in snap["habits"]))
    return "\n".join(lines)


# ---------------- HTML dashboard ----------------
def _e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def render_html(path: str | Path | None = None) -> Path:
    out = Path(path) if path else HTML_PATH
    st = stats(7)
    tasks = recent_tasks(limit=80)
    tops = top_commands(limit=8, days=30)
    snap = learned_snapshot()
    max_count = max([t["count"] for t in tops] + [1])
    bars = "".join(
        f'<div class="bar-row"><div class="bar-label">{_e(t["command"][:60])}</div>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{t["count"] / max_count * 100:.1f}%"></div></div>'
        f'<div class="bar-val">{t["count"]}× · {t["avg_seconds"]}s avg</div></div>' for t in tops) or "<p class='muted'>No tasks yet.</p>"
    alias_rows = "".join(
        f"<tr><td><code>{_e(a['phrase'])}</code></td><td>{_e(a['expansion'])}</td><td>{a['uses']}</td></tr>"
        for a in snap["aliases"]) or "<tr><td colspan='3' class='muted'>No shortcuts yet.</td></tr>"
    fact_rows = "".join(f"<tr><td>{_e(k)}</td><td>{_e(v)}</td></tr>" for k, v in snap["facts"]) or \
        "<tr><td colspan='2' class='muted'>No remembered facts yet.</td></tr>"
    wf_list = ", ".join(_e(w["name"]) for w in snap["workflows"]) or "<span class='muted'>none</span>"
    pl_list = ", ".join(_e(p.get("name", p.get("id", "?"))) for p in snap["plugins"]) or "<span class='muted'>none</span>"
    habit_items = "".join(f"<li><code>{_e(h['command'])}</code> — used {h['count']} times, "
                          f"{h['avg_seconds']}s average</li>" for h in snap["habits"]) or \
        "<li class='muted'>No repeated-command habits noticed yet.</li>"
    task_rows = "".join(
        f"<tr class='{_e(t['status'])}'><td>{_e(t['ts'])}</td><td>{_e((t['command'] or '')[:120])}</td>"
        f"<td class='num'>{t['duration_s']:.2f} s</td><td><span class='pill {_e(t['status'])}'>{_e(t['status'])}</span></td>"
        f"<td>{_e((t['answer'] or '')[:200])}</td></tr>" for t in tasks) or \
        "<tr><td colspan='5' class='muted'>No tasks recorded yet.</td></tr>"
    css = """
    :root{color-scheme:dark}*{box-sizing:border-box}body{margin:0;font:14px/1.5 Segoe UI,system-ui,sans-serif;
    background:#0b1220;color:#e5e7eb}h1{font-size:24px;margin:0}header{padding:22px 28px;background:#111a2e;
    border-bottom:1px solid #22304d;display:flex;justify-content:space-between;align-items:center;gap:16px;flex-wrap:wrap}
    .muted{color:#8b9bb4}.wrap{padding:22px 28px;max-width:1300px;margin:auto}.cards{display:grid;
    grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px;margin-bottom:20px}.card{background:#111a2e;
    border:1px solid #22304d;border-radius:14px;padding:14px 16px}.card .v{font-size:24px;font-weight:700;margin-top:4px}
    .k{font-size:12px;color:#8b9bb4;text-transform:uppercase;letter-spacing:.06em}.grid{display:grid;
    grid-template-columns:1fr 1fr;gap:18px}@media(max-width:900px){.grid{grid-template-columns:1fr}}
    section{background:#111a2e;border:1px solid #22304d;border-radius:14px;padding:16px 18px;margin-bottom:18px}
    h2{font-size:16px;margin:0 0 12px}table{width:100%;border-collapse:collapse}td,th{padding:7px 8px;
    border-bottom:1px solid #1e2c46;text-align:left;vertical-align:top}th{color:#9fb0c9;font-size:12px;
    text-transform:uppercase;letter-spacing:.04em}.num{white-space:nowrap;font-variant-numeric:tabular-nums}
    code{background:#0b1220;border:1px solid #22304d;border-radius:6px;padding:1px 5px;font-size:12px}
    .pill{padding:2px 8px;border-radius:999px;font-size:12px;font-weight:600}.pill.done{background:#064e3b;color:#6ee7b7}
    .pill.failed{background:#7f1d1d;color:#fecaca}.pill.stopped{background:#78350f;color:#fde68a}
    .bar-row{display:grid;grid-template-columns:minmax(140px,38%) 1fr auto;gap:10px;align-items:center;margin:6px 0}
    .bar-label{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.bar-track{height:11px;background:#0b1220;
    border-radius:999px;overflow:hidden;border:1px solid #22304d}.bar-fill{height:100%;background:linear-gradient(90deg,#6366f1,#22d3ee)}
    .bar-val{font-size:12px;color:#9fb0c9;white-space:nowrap}ul{margin:0;padding-left:20px}.scroll{max-height:440px;overflow:auto}
    """
    doc = f"""<!doctype html><html><head><meta charset="utf-8"><title>Deep Dashboard</title>
<meta http-equiv="refresh" content="30"><style>{css}</style></head><body>
<header><div><h1>Deep Dashboard</h1><div class="muted">What Deep did, how long it took, and what it learned from you</div></div>
<div class="muted">Generated {_e(time.strftime('%a %d %b %Y, %I:%M:%S %p'))} · auto-refresh 30 s</div></header>
<div class="wrap">
<div class="cards">
 <div class="card"><div class="k">Tasks (7 days)</div><div class="v">{st['total']}</div><div class="muted">{st['all_time']} all time</div></div>
 <div class="card"><div class="k">Average time</div><div class="v">{st['avg_seconds']} s</div><div class="muted">per task</div></div>
 <div class="card"><div class="k">Total time (7d)</div><div class="v">{st['total_seconds']} s</div><div class="muted">{st['total_seconds']/60:.1f} min</div></div>
 <div class="card"><div class="k">Done rate</div><div class="v">{st['success_rate']}%</div><div class="muted">{st['done']} done · {st['failed']} failed · {st['stopped']} stopped</div></div>
 <div class="card"><div class="k">Learned shortcuts</div><div class="v">{len(snap['aliases'])}</div></div>
 <div class="card"><div class="k">Remembered facts</div><div class="v">{len(snap['facts'])}</div></div>
</div>
<div class="grid">
 <section><h2>Top commands (30 days)</h2>{bars}</section>
 <section><h2>What Deep learned from you</h2>
  <h3 style="font-size:13px;margin:10px 0 4px;color:#9fb0c9">Shortcuts</h3>
  <table><tr><th>When you say</th><th>Deep does</th><th>Uses</th></tr>{alias_rows}</table>
  <h3 style="font-size:13px;margin:14px 0 4px;color:#9fb0c9">Repeated commands (habits)</h3><ul>{habit_items}</ul>
  <h3 style="font-size:13px;margin:14px 0 4px;color:#9fb0c9">Remembered facts (encrypted vault)</h3>
  <table><tr><th>Key</th><th>Value</th></tr>{fact_rows}</table>
  <p style="margin-top:12px"><b>Workflows:</b> {wf_list}</p>
  <p><b>Plugins:</b> {pl_list}</p>
 </section>
</div>
<section><h2>Recent tasks — what Deep did and how many seconds it took</h2>
<div class="scroll"><table><tr><th>Time</th><th>Command</th><th>Duration</th><th>Status</th><th>Result</th></tr>
{task_rows}</table></div></section>
</div></body></html>"""
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(doc, encoding="utf-8")
    os.replace(tmp, out)
    return out


def open_dashboard() -> str:
    path = render_html()
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return f"Opened your dashboard: {path}"
    except Exception as e:
        return f"Your dashboard is saved at {path}, but I couldn't open it: {str(e)[:100]}"
