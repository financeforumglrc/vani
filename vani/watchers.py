"""Watch & Act: local page watchers, one-time reminders and scheduled routines.

Page watchers run a small read-only JavaScript expression in one Chrome tab every N seconds through the
Deep Bridge extension. Polling costs no model tokens. Routines and reminders are stored locally and fire
from one background thread while the Deep tray app is running.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .vault import data_dir

STORE = data_dir() / "watchers.json"
WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}

# Tokens that could change the page, leave it or read private data. Checked outside string literals.
_FORBIDDEN = re.compile(
    r"\b(fetch|XMLHttpRequest|WebSocket|EventSource|sendBeacon|importScripts|eval|Function|setTimeout|setInterval|"
    r"submit|click|dispatchEvent|remove|delete|replaceWith|appendChild|insertAdjacentHTML|write|open|close|"
    r"localStorage|sessionStorage|indexedDB|cookie|location|navigator|history|postMessage|alert|prompt|confirm)\b",
    re.I)


def _strip_strings(expr: str) -> str:
    return re.sub(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', '""', expr)


def validate_expr(expr: str) -> str:
    """Return '' if the watcher expression is safe read-only JavaScript, else a reason."""
    if not isinstance(expr, str):
        return "The page condition must be text."
    s = expr.strip()
    if not s or len(s) > 1500:
        return "The page condition must be between 1 and 1500 characters."
    if any(ch in s for ch in "\r\n`;"):
        return "The page condition must be one expression without line breaks or semicolons."
    bare = _strip_strings(s)
    if re.search(r"(?<![=!<>])=(?![=>])", bare):
        return "The page condition may only read the page; assignments are not allowed."
    m = _FORBIDDEN.search(bare)
    if m:
        return f"The page condition may only read the page (refused: {m.group(0)})."
    return ""


def normalize_hhmm(text: str) -> str | None:
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", text or "")
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return f"{h:02d}:{mi:02d}"


def parse_time_phrase(hour: str, minute: str | None, ampm: str | None, qualifier: str = "") -> str | None:
    try:
        h, mi = int(hour), int(minute or 0)
    except ValueError:
        return None
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    ap = (ampm or "").lower().replace(".", "")
    q = (qualifier or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    elif ap == "am" and h == 12:
        h = 0
    elif not ap:
        if q in ("evening", "night") and h < 12:
            h += 12
        elif q == "morning" and h == 12:
            h = 0
    if not (0 <= h <= 23):
        return None
    return f"{h:02d}:{mi:02d}"


def next_time_epoch(hhmm: str, now: datetime | None = None) -> float:
    now = now or datetime.now()
    h, m = (int(x) for x in hhmm.split(":"))
    due = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if due <= now:
        due += timedelta(days=1)
    return due.timestamp()


class WatchManager:
    def __init__(self, store: str | Path | None = None, evaluator=None, runner=None, notifier=None,
                 tick: float = 1.0, now_fn=None):
        self.store = Path(store) if store else STORE
        self.evaluator, self.runner, self.notifier = evaluator, runner, notifier
        self.tick = tick
        self.now = now_fn or datetime.now
        self._lock = threading.RLock()
        self._tick_lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.data = self._load()

    # ---------- persistence ----------
    def _blank(self) -> dict:
        return {"watchers": [], "routines": [], "reminders": [], "next_id": 1}

    def _load(self) -> dict:
        try:
            data = json.loads(self.store.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                out = self._blank()
                out.update({k: data[k] for k in ("watchers", "routines", "reminders", "next_id") if k in data})
                for k in ("watchers", "routines", "reminders"):
                    if not isinstance(out[k], list):
                        out[k] = []
                return out
        except Exception:
            pass
        return self._blank()

    def _save(self) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(self.store.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.store)

    def _new_id(self) -> int:
        n = int(self.data.get("next_id", 1))
        ids = [int(x.get("id", 0)) for k in ("watchers", "routines", "reminders") for x in self.data[k]]
        n = max([n] + [i + 1 for i in ids])
        self.data["next_id"] = n + 1
        return n

    # ---------- lifecycle ----------
    def configure(self, evaluator=None, runner=None, notifier=None, **kw) -> None:
        if evaluator is not None:
            self.evaluator = evaluator
        if runner is not None:
            self.runner = runner
        if notifier is not None:
            self.notifier = notifier
        for k, v in kw.items():
            if hasattr(self, k):
                setattr(self, k, v)
        self._wake.set()

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="deep-watchers")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def wake(self) -> None:
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick_once()
            except Exception as e:  # a bug or dead bridge must not kill the watcher thread
                print(f"[watch] tick failed: {type(e).__name__}: {e}")
            self._wake.wait(self.tick)
            self._wake.clear()

    # ---------- modifying items ----------
    def add_page_watcher(self, name: str, expr: str, tab_id: int, url: str, title: str = "",
                         interval: float = 30, notify_text: str = "") -> dict:
        why = validate_expr(expr)
        if why:
            raise ValueError(why)
        name = re.sub(r"\s+", " ", (name or "Page watch").strip())[:120] or "Page watch"
        with self._lock:
            item = {"id": self._new_id(), "kind": "page", "name": name, "expr": expr.strip(), "tab_id": int(tab_id),
                    "url": url or "", "title": (title or "")[:120], "interval": max(1.0, float(interval)),
                    "next_check": 0.0, "status": "active", "errors": 0, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "last_error": ""}
            self.data["watchers"].append(item)
            self._save()
        self.wake()
        return dict(item)

    def add_reminder(self, text: str, due_epoch: float) -> dict:
        text = re.sub(r"\s+", " ", (text or "").strip())[:500]
        if not text:
            raise ValueError("Tell me what to remind you about.")
        with self._lock:
            item = {"id": self._new_id(), "kind": "reminder", "text": text, "due": float(due_epoch),
                    "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.data["reminders"].append(item)
            self._save()
        self.wake()
        return dict(item)

    def add_routine(self, name: str, hhmm: str, command: str, days: list[int] | None = None) -> dict:
        when = normalize_hhmm(hhmm)
        if not when:
            raise ValueError("Use a time like 09:00 or 21:30.")
        command = re.sub(r"\s+", " ", (command or "").strip())[:500]
        if not command:
            raise ValueError("Tell me what to run for this routine.")
        if days is not None:
            days = sorted({int(d) for d in days if 0 <= int(d) <= 6})
            if not days:
                days = None
        with self._lock:
            item = {"id": self._new_id(), "kind": "routine", "name": (name or command)[:80], "time": when,
                    "command": command, "days": days, "enabled": True, "last_fired": "",
                    "created": time.strftime("%Y-%m-%d %H:%M:%S")}
            self.data["routines"].append(item)
            self._save()
        self.wake()
        return dict(item)

    def remove(self, item_id: int) -> bool:
        with self._lock:
            removed = False
            for k in ("watchers", "routines", "reminders"):
                before = len(self.data[k])
                self.data[k] = [x for x in self.data[k] if int(x.get("id", -1)) != int(item_id)]
                removed = removed or len(self.data[k]) != before
            if removed:
                self._save()
        return removed

    def clear(self, kind: str | None = None) -> int:
        with self._lock:
            keys = [kind] if kind in ("watchers", "routines", "reminders") else ["watchers", "routines", "reminders"]
            n = 0
            for k in keys:
                n += len(self.data[k])
                self.data[k] = []
            if n:
                self._save()
            return n

    def items(self) -> dict:
        with self._lock:
            return {k: [dict(x) for x in self.data[k]] for k in ("watchers", "routines", "reminders")}

    # ---------- the tick ----------
    def _notify(self, text: str) -> None:
        if self.notifier:
            try:
                self.notifier(text)
                return
            except Exception as e:
                print(f"[watch] notify failed: {e}")
        print(f"[watch] {text}")

    def tick_once(self, now: datetime | None = None) -> None:
        if not self._tick_lock.acquire(blocking=False):
            return
        try:
            self._tick_locked(now or self.now())
        finally:
            self._tick_lock.release()

    def _tick_locked(self, now: datetime) -> None:
        now_ts = now.timestamp()
        today = now.strftime("%Y-%m-%d")
        hhmm = now.strftime("%H:%M")
        weekday = now.weekday()
        notes: list[str] = []
        runs: list[str] = []

        # due page watchers: take the due snapshot, advance next_check, evaluate outside the lock
        with self._lock:
            due = []
            for w in self.data["watchers"]:
                if float(w.get("next_check", 0) or 0) <= now_ts:
                    w["next_check"] = now_ts + max(1.0, float(w.get("interval", 30)))
                    due.append(dict(w))
            fired_reminders = [dict(r) for r in self.data["reminders"] if float(r.get("due", 1e30)) <= now_ts]
            if fired_reminders:
                due_ids = {int(r["id"]) for r in fired_reminders}
                self.data["reminders"] = [r for r in self.data["reminders"] if int(r["id"]) not in due_ids]
            fired_routines = []
            for r in self.data["routines"]:
                days = r.get("days")
                if (r.get("enabled", True) and r.get("time") == hhmm and r.get("last_fired") != today
                        and (not days or weekday in days)):
                    r["last_fired"] = today
                    fired_routines.append(dict(r))
            if fired_reminders or fired_routines or due:
                self._save()

        for r in fired_reminders:
            notes.append(f"Reminder: {r['text']}")
        for r in fired_routines:
            runs.append(r["command"])
        for w in due:
            wid = int(w["id"])
            try:
                if self.evaluator is None:
                    raise RuntimeError("the watcher evaluator is not configured")
                value = self.evaluator(w)
                if value:
                    with self._lock:
                        self.data["watchers"] = [x for x in self.data["watchers"] if int(x["id"]) != wid]
                        self._save()
                    notes.append(f"Watch '{w['name']}' triggered.")
                else:
                    with self._lock:
                        for x in self.data["watchers"]:
                            if int(x["id"]) == wid:
                                x["errors"] = 0
                                x["last_error"] = ""
            except Exception as e:
                msg = str(e)[:160] or type(e).__name__
                permanent = bool(re.search(r"no tab|tab.*closed|not connected|bridge|requires", msg, re.I))
                with self._lock:
                    item = next((x for x in self.data["watchers"] if int(x["id"]) == wid), None)
                    stop = False
                    if item is not None:
                        item["errors"] = int(item.get("errors", 0)) + 1
                        item["last_error"] = msg
                        stop = permanent or item["errors"] >= 5
                        if stop:
                            self.data["watchers"] = [x for x in self.data["watchers"] if int(x["id"]) != wid]
                    if item is not None and stop:
                        self._save()
                if stop:
                    notes.append(f"Watcher '{w['name']}' stopped: {msg}")

        for text in notes:
            self._notify(text)
        for command in runs:
            try:
                if self.runner:
                    self.runner(command)
                else:
                    self._notify(f"Routine: {command}")
            except Exception as e:
                self._notify(f"Routine failed ({command[:60]}): {str(e)[:100]}")


def summary(data: dict, now: datetime | None = None) -> str:
    now = now or datetime.now()
    rows = []
    for w in data.get("watchers", []):
        rows.append(f"Watcher #{w['id']}: {w['name']} (checks every {int(w.get('interval', 30))}s on {w.get('url') or 'the page'})")
    for r in data.get("routines", []):
        days = r.get("days")
        when = "every day" if not days else "every " + ", ".join(
            next(k for k, v in WEEKDAYS.items() if v == d).title() for d in days)
        rows.append(f"Routine #{r['id']}: {when} at {r['time']} — {r['command']}")
    for r in data.get("reminders", []):
        due = datetime.fromtimestamp(float(r["due"]))
        rows.append(f"Reminder #{r['id']}: {due.strftime('%a %d %b, %I:%M %p').replace(' 0', ' ')} — {r['text']}")
    return "\n".join(rows) if rows else "No watchers, routines or reminders are set."


# ---------------- process-wide manager used by the tray app ----------------
MANAGER: WatchManager | None = None


def manager() -> WatchManager:
    global MANAGER
    if MANAGER is None:
        MANAGER = WatchManager()
    return MANAGER


def configure(evaluator=None, runner=None, notifier=None) -> WatchManager:
    m = manager()
    m.configure(evaluator=evaluator, runner=runner, notifier=notifier)
    return m


def add_page_watcher(*a, **k) -> dict:
    return manager().add_page_watcher(*a, **k)


def add_reminder(*a, **k) -> dict:
    return manager().add_reminder(*a, **k)


def add_routine(*a, **k) -> dict:
    return manager().add_routine(*a, **k)


def shutdown() -> None:
    if MANAGER is not None:
        MANAGER.stop()
