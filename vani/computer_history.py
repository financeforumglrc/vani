"""Computer History timeline (0.29.0): a local, searchable record of which app/window was in front, when.

A lightweight collector samples the foreground window every ~15 s and stores ``(ts, app, title)`` rows in a local
SQLite file (``%LOCALAPPDATA%\\Vani\\computer_history.db`` — or ``VANI_DATA_DIR``). Identical consecutive windows
are merged, private/incognito/password/banking windows are skipped, and only the most recent rows are kept.
Everything stays on this PC (no cloud upload) and can be searched from the dashboard Overview tab or via the Deep
MCP server tool ``deep_computer_history``.
"""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

FEATURE_ID = "computer_history"
DB = data_dir() / "computer_history.db"
MAX_ROWS = 20000
MERGE_GAP_S = 90.0
COLLECT_INTERVAL = 15.0
_PRIVATE_WORDS = ("incognito", "inprivate", "private browsing", "password", "authenticator", "keepass",
                  "bank", "upi", "paytm", "phonepe")

_LOCK = threading.RLock()
_COLLECTOR: dict = {"thread": None, "stop": None}


def _clean(s, n: int) -> str:
    s = " ".join(str(s or "").replace("\x00", " ").split())
    return s[:n]


def _connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=5)
    con.execute("CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
                "app TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', detail TEXT NOT NULL DEFAULT '')")
    con.execute("CREATE INDEX IF NOT EXISTS idx_hist_ts ON history(ts)")
    return con


def _row(r) -> dict:
    return {"id": int(r[0]), "ts": float(r[1]), "app": str(r[2] or ""), "title": str(r[3] or ""), "detail": str(r[4] or "")}


def _is_private(app: str, title: str) -> bool:
    low = (app + " " + title).lower()
    return any(w in low for w in _PRIVATE_WORDS)


def record(app: str, title: str, detail: str = "", ts: float | None = None) -> dict | None:
    """Record/merge one foreground window entry. Returns the stored item, or None if skipped."""
    if not features.on(FEATURE_ID):
        return None
    app, title, detail = _clean(app, 60), _clean(title, 160), _clean(detail, 300)
    if not (app or title) or _is_private(app, title):
        return None
    now = float(ts if ts is not None else time.time())
    with _LOCK:
        con = _connect()
        try:
            last = con.execute("SELECT id, ts, app, title FROM history ORDER BY id DESC LIMIT 1").fetchone()
            if last and last[2] == app and last[3] == title and 0 <= now - float(last[1]) < MERGE_GAP_S:
                con.execute("UPDATE history SET ts=?, detail=? WHERE id=?", (now, detail, last[0]))
                hid = int(last[0])
            else:
                cur = con.execute("INSERT INTO history(ts, app, title, detail) VALUES(?,?,?,?)", (now, app, title, detail))
                hid = int(cur.lastrowid)
            con.execute("DELETE FROM history WHERE id <= (SELECT COALESCE(MAX(id), 0) - ? FROM history)", (MAX_ROWS,))
            con.commit()
        finally:
            con.close()
    return {"id": hid, "ts": now, "app": app, "title": title, "detail": detail}


def sample_once() -> dict | None:
    """Sample the current foreground window once (used by the collector and by tests with a patched getter)."""
    if not features.on(FEATURE_ID):
        return None
    try:
        from . import desktop
        w = desktop._foreground_info()
    except Exception:
        w = None
    if w is None:
        return None
    exe = str(getattr(w, "exe", "") or "")
    app = Path(exe).stem if exe else ""
    title = str(getattr(w, "title", "") or "")
    if not (app or title):
        return None
    return record(app, title, detail="")


def start_collector(interval: float | None = None) -> bool:
    """Start the background sampler thread (idempotent)."""
    if not features.on(FEATURE_ID):
        return False
    gap = float(interval if interval is not None else COLLECT_INTERVAL)
    with _LOCK:
        t = _COLLECTOR.get("thread")
        if t is not None and t.is_alive():
            return True
        stop = threading.Event()

        def loop():
            while not stop.wait(max(0.05, gap)):
                try:
                    sample_once()
                except Exception:
                    pass

        t = threading.Thread(target=loop, daemon=True, name="deep-computer-history")
        _COLLECTOR.update(thread=t, stop=stop)
        t.start()
        return True


def stop_collector() -> None:
    with _LOCK:
        stop = _COLLECTOR.get("stop")
        t = _COLLECTOR.get("thread")
        _COLLECTOR.update(thread=None, stop=None)
    if stop is not None:
        try:
            stop.set()
        except Exception:
            pass
    if t is not None and t.is_alive():
        try:
            t.join(timeout=1.0)
        except Exception:
            pass


def running() -> bool:
    t = _COLLECTOR.get("thread")
    return bool(t is not None and t.is_alive())


def recent(limit: int = 30) -> list[dict]:
    try:
        n = max(1, min(200, int(limit or 30)))
        con = _connect()
        try:
            rows = con.execute("SELECT id, ts, app, title, detail FROM history ORDER BY ts DESC, id DESC LIMIT ?", (n,)).fetchall()
        finally:
            con.close()
        return [_row(r) for r in rows]
    except Exception:
        return []


def search(query: str, limit: int = 20) -> list[dict]:
    q = _clean(query, 80).lower()
    if not q:
        return []
    try:
        n = max(1, min(100, int(limit or 20)))
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        con = _connect()
        try:
            rows = con.execute("SELECT id, ts, app, title, detail FROM history WHERE lower(app || ' ' || title || ' ' || detail) "
                               "LIKE ? ESCAPE '\\' ORDER BY ts DESC, id DESC LIMIT ?", (like, n)).fetchall()
        finally:
            con.close()
        return [_row(r) for r in rows]
    except Exception:
        return []


def summary(hours: float = 24.0, limit: int = 15) -> dict:
    """Timeline summary for the last N hours: total entries, top apps, recent items + plain text."""
    try:
        h = max(0.1, min(24.0 * 30, float(hours or 24.0)))
        n = max(1, min(60, int(limit or 15)))
        since = time.time() - h * 3600.0
        con = _connect()
        try:
            total = int(con.execute("SELECT COUNT(*) FROM history WHERE ts >= ?", (since,)).fetchone()[0])
            apps = [{"app": str(a or "—"), "count": int(c)} for a, c in con.execute(
                "SELECT app, COUNT(*) AS c FROM history WHERE ts >= ? GROUP BY app ORDER BY c DESC LIMIT 8", (since,)).fetchall()]
            items = [_row(r) for r in con.execute(
                "SELECT id, ts, app, title, detail FROM history WHERE ts >= ? ORDER BY ts DESC, id DESC LIMIT ?",
                (since, n)).fetchall()]
        finally:
            con.close()
    except Exception:
        total, apps, items = 0, [], []
    lines = []
    for it in items:
        try:
            hm = time.strftime("%H:%M", time.localtime(it["ts"]))
        except Exception:
            hm = ""
        lines.append(f"{hm} · {it['app'] or '—'}" + (f" — {it['title'][:70]}" if it["title"] else ""))
    text = ("Pichhle {:.0f} ghante: {} entries. Top apps: {}.".format(h, total, ", ".join(f"{a['app']} ({a['count']})" for a in apps[:5]) or "—")
            + ("\n" + "\n".join(lines) if lines else ""))
    return {"hours": h, "total": total, "apps": apps, "items": items, "text": text[:1800], "collector": running()}


def timeline_text(hours: float = 24.0, limit: int = 15) -> str:
    return str(summary(hours=hours, limit=limit).get("text") or "")


def reset_for_tests() -> None:
    stop_collector()
    with _LOCK:
        _COLLECTOR.update(thread=None, stop=None)
