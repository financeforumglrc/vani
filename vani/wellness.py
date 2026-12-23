"""Health & focus wellness (0.18.0/0.18.3): local screen-time tracking + eye-break (20-20-20) and water reminders.

Data lives in memory and is written to ``wellness.json`` at most every 30 s (plus immediately on break/water events,
manual break or pause/resume) instead of rewriting the file every 5 s tick; ``flush()`` saves on shutdown."""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .vault import data_dir

FILE = data_dir() / "wellness.json"
_LOCK = threading.RLock()
_CACHE: dict = {"path": None, "data": None, "last_save": 0.0}
SAVE_EVERY = 30.0


def _break_min() -> float:
    try:
        return max(0.0, float(os.environ.get("VANI_BREAK_MINUTES", "20")))
    except ValueError:
        return 20.0


def _water_min() -> float:
    try:
        return max(0.0, float(os.environ.get("VANI_WATER_MINUTES", "60")))
    except ValueError:
        return 60.0


def _category(exe: str) -> str:
    e = Path(str(exe or "").replace("/", "\\")).name.lower()
    if e in ("code.exe", "winword.exe", "excel.exe", "powerpnt.exe", "notepad.exe", "pycharm64.exe", "devenv.exe",
             "idea64.exe", "opencode.exe", "notion.exe", "obsidian.exe"):
        return "study_work"
    if e in ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe"):
        return "browser"
    if e in ("zoom.exe", "ms-teams.exe", "teams.exe", "discord.exe", "slack.exe", "whatsapp.exe", "telegram.exe"):
        return "communication"
    if e in ("spotify.exe", "vlc.exe", "mpc-hc64.exe"):
        return "media"
    if e in ("explorer.exe", "python.exe", "pythonw.exe", "windowsterminal.exe", "cmd.exe", "powershell.exe"):
        return "work"
    return "other"


def _blank() -> dict:
    return {"days": {}, "last_break": 0.0, "last_water": 0.0, "paused": False}


def _load_file() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            d.setdefault("days", {})
            return d
    except Exception:
        pass
    return _blank()


def _data() -> dict:
    """In-memory state for the current FILE path (reloads when tests/settings switch the file)."""
    key = str(FILE)
    if _CACHE.get("data") is None or _CACHE.get("path") != key:
        _CACHE.update(path=key, data=_load_file(), last_save=0.0)
    return _CACHE["data"]


def _write(d: dict) -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, FILE)
        _CACHE["last_save"] = time.time()
    except OSError as e:
        print(f"[wellness] save: {e}")


def _save(d: dict, force: bool = False) -> None:
    if force or time.time() - float(_CACHE.get("last_save") or 0.0) >= SAVE_EVERY:
        _write(d)


def flush() -> None:
    """Persist the in-memory wellness state immediately (called on shutdown)."""
    with _LOCK:
        if _CACHE.get("data") is not None and _CACHE.get("path") == str(FILE):
            _write(_CACHE["data"])


def reset_for_tests() -> None:
    try:
        if FILE.exists():
            FILE.unlink()
    except OSError:
        pass
    _CACHE.update(path=None, data=None, last_save=0.0)


def tick(now: float | None = None, exe: str = "", active: bool = True, seconds: float = 2.0) -> dict:
    """Record active screen seconds and return due reminders (``events``: 'break' / 'water')."""
    now = now or time.time()
    events: list[str] = []
    day = time.strftime("%Y-%m-%d", time.localtime(now))
    with _LOCK:
        d = _data()
        first = not d.get("last_break") or not d.get("last_water")
        if not d.get("last_break"):
            d["last_break"] = now
        if not d.get("last_water"):
            d["last_water"] = now
        paused = bool(d.get("paused"))
        if active and not paused:
            info = d["days"].setdefault(day, {"seconds": 0.0, "breaks": 0, "water": 0, "categories": {}, "apps": {}})
            info["seconds"] = round(float(info.get("seconds", 0.0)) + float(seconds), 1)
            cat = _category(exe)
            info.setdefault("categories", {})[cat] = round(float(info["categories"].get(cat, 0.0)) + float(seconds), 1)
            name = (Path(str(exe or "").replace("/", "\\")).name.lower() or "unknown")[:40]
            info.setdefault("apps", {})[name] = round(float(info["apps"].get(name, 0.0)) + float(seconds), 1)
            bm, wm = _break_min(), _water_min()
            if bm > 0 and now - float(d.get("last_break", now)) >= bm * 60:
                d["last_break"] = now
                info["breaks"] = int(info.get("breaks", 0)) + 1
                events.append("break")
            if wm > 0 and now - float(d.get("last_water", now)) >= wm * 60:
                d["last_water"] = now
                info["water"] = int(info.get("water", 0)) + 1
                events.append("water")
        _save(d, force=first or bool(events))
    return {"events": events, "paused": paused, "day": day}


def take_break(seconds: float = 20.0) -> str:
    with _LOCK:
        d = _data()
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.localtime(now))
        info = d["days"].setdefault(day, {"seconds": 0.0, "breaks": 0, "water": 0, "categories": {}, "apps": {}})
        d["last_break"] = now
        info["breaks"] = int(info.get("breaks", 0)) + 1
        _save(d, force=True)
    return f"Break shuru — {int(seconds)} second ke liye screen se door dekho, aankhon ko rest do. 🧘"


def pause(on: bool = True) -> None:
    with _LOCK:
        d = _data()
        d["paused"] = bool(on)
        if not on:
            d["last_break"] = d["last_water"] = time.time()
        _save(d, force=True)


def reminder_text(kind: str) -> str:
    if kind == "break":
        return "20-20-20 break: 20 second ke liye screen se door, 20 feet par dekho aur aankhein blink karo. 🧘"
    if kind == "water":
        return "Paani peene ka time — ek glass paani pi lo. 💧"
    return f"Wellness: {kind}"


_IDLE_EXES = ("", "lockapp.exe", "logonui.exe", "searchhost.exe", "shellexperiencehost.exe",
              "startmenuexperiencehost.exe")


def active_exe(exe: str) -> bool:
    """False when Windows is locked / Start menu is in front (not real screen work)."""
    return Path(str(exe or "").replace("/", "\\")).name.lower() not in _IDLE_EXES


def stats(day: str | None = None, now: float | None = None) -> dict:
    now = now or time.time()
    day = day or time.strftime("%Y-%m-%d", time.localtime(now))
    with _LOCK:
        d = _data()
    info = d.get("days", {}).get(day, {})
    secs = float(info.get("seconds", 0.0))
    bm, wm = _break_min(), _water_min()
    last_b = float(d.get("last_break") or 0.0) or now  # first run before any tick: don't show a huge overdue value
    last_w = float(d.get("last_water") or 0.0) or now
    return {"day": day, "seconds": round(secs, 1), "minutes": round(secs / 60.0, 1),
            "categories": dict(info.get("categories", {})), "apps": info.get("apps", {}),
            "breaks": int(info.get("breaks", 0)), "water": int(info.get("water", 0)),
            "paused": bool(d.get("paused")), "break_every_min": bm, "water_every_min": wm,
            "next_break_in_min": max(0.0, round((bm * 60 - (now - last_b)) / 60.0, 1)) if bm else None,
            "next_water_in_min": max(0.0, round((wm * 60 - (now - last_w)) / 60.0, 1)) if wm else None}


def text(now: float | None = None) -> str:
    s = stats(now=now)
    cats = ", ".join(f"{k}: {int(v // 60)}m" for k, v in sorted(s["categories"].items(), key=lambda kv: -kv[1])) or "abhi data nahi"
    out = (f"Screen time aaj: {s['minutes']:.0f} min ({cats}). Breaks: {s['breaks']}, paani: {s['water']}"
           + (" · wellness paused" if s["paused"] else ""))
    if s["next_break_in_min"] is not None and not s["paused"]:
        out += f" · next eye-break ~{s['next_break_in_min']:.0f} min me"
    return out


class WellnessThread(threading.Thread):
    """Background screen-time tracker: foreground app every 5 s → wellness.tick → break/water reminders."""

    def __init__(self, on_event=None, stop_event=None, interval: float = 5.0, foreground_fn=None):
        super().__init__(daemon=True, name="deep-wellness")
        self.on_event = on_event
        self.stop_event = stop_event or threading.Event()
        self.interval = interval
        self.foreground_fn = foreground_fn or (lambda: (__import__("vani.context", fromlist=["foreground"]).foreground() or {}).get("exe", ""))

    def run(self) -> None:
        try:
            while not self.stop_event.is_set():
                try:
                    exe = self.foreground_fn() or ""
                    res = tick(exe=str(exe), active=active_exe(str(exe)), seconds=self.interval)
                    for ev in res.get("events", []):
                        msg = reminder_text(ev)
                        print(f"[wellness] {ev}")
                        if self.on_event:
                            self.on_event(msg)
                except Exception as e:
                    print(f"[wellness] loop: {type(e).__name__}: {str(e)[:100]}")
                self.stop_event.wait(self.interval)
        finally:
            flush()
