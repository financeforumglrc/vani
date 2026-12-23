"""Event triggers: start a command automatically when something happens — beyond a time or page watcher.

Kinds:
  downloads            a new file appears in your Downloads folder (optional extension condition like .pdf)
  battery_below        battery drops below N% (condition = number)
  battery_full         plugged in and charged to 98%+
  wifi_disconnected    network interface goes down
  wifi_connected       network interface comes up
  app_launch           a program starts (condition = process/app name like code or chrome)
  clipboard_change     clipboard text changes (optional substring condition)

Stored in %LOCALAPPDATA%\\Vani\\triggers.json. Each trigger has a cooldown so it doesn't spam. Fired through
the same command runner as scheduled routines (background task + notification). Switch in Settings → Features.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import features
from .vault import data_dir

FILE = data_dir() / "triggers.json"
KINDS = ("downloads", "battery_below", "battery_full", "wifi_disconnected", "wifi_connected", "app_launch",
         "clipboard_change")
_BAD_EXT = (".crdownload", ".part", ".tmp", ".download", ".opdownload")


def _load(file=None) -> list[dict]:
    p = Path(file) if file else FILE
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("triggers"), list):
            return d["triggers"]
    except Exception:
        pass
    return []


def _save(triggers: list[dict], file=None) -> None:
    p = Path(file) if file else FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"triggers": triggers}, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def validate_kind(kind: str) -> str:
    k = (kind or "").strip().lower().replace("-", "_").replace(" ", "_")
    if k not in KINDS:
        raise ValueError("Trigger kind must be one of: " + ", ".join(KINDS))
    return k


def add_trigger(kind: str, condition: str, command: str, cooldown_s: int = 90, file=None) -> dict:
    k = validate_kind(kind)
    cmd = (command or "").strip()
    cond = (condition or "").strip()
    if not cmd:
        raise ValueError("A trigger needs a command to run.")
    if k == "battery_below":
        if not cond.isdigit() or not (1 <= int(cond) <= 100):
            raise ValueError("battery_below needs a percentage 1-100.")
        cond = str(int(cond))
    elif k == "downloads" and cond and not cond.startswith("."):
        cond = "." + cond.lower()
    if k in ("wifi_disconnected", "wifi_connected", "battery_full"):
        cond = ""
    triggers = _load(file)
    t = {"id": (max((int(x.get("id", 0)) for x in triggers), default=0) + 1), "kind": k, "condition": cond[:120],
         "command": cmd[:400], "cooldown_s": max(5, int(cooldown_s or 90)), "last_fired": 0.0, "enabled": True,
         "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    triggers.append(t)
    _save(triggers, file)
    return t


def remove_trigger(ident, file=None) -> bool:
    triggers = _load(file)
    s = str(ident).strip().lower()
    keep = [t for t in triggers if not (str(t.get("id")) == s or s in (t.get("command") or "").lower())]
    if len(keep) == len(triggers):
        return False
    _save(keep, file)
    return True


def list_triggers(file=None) -> list[dict]:
    return _load(file)


def describe(t: dict) -> str:
    k, c = t.get("kind"), t.get("condition") or ""
    what = {
        "downloads": f"new download{' ' + c if c else ''}",
        "battery_below": f"battery below {c}%",
        "battery_full": "battery charged",
        "wifi_disconnected": "Wi-Fi disconnects",
        "wifi_connected": "Wi-Fi connects",
        "app_launch": f"{c or 'an app'} launches",
        "clipboard_change": f"clipboard changes{' (contains: ' + c + ')' if c else ''}",
    }.get(k, k)
    return f"- #{t.get('id')} when {what} → {t.get('command')}" + ("" if t.get("enabled", True) else " (off)")


def triggers_text(file=None) -> str:
    ts = _load(file)
    if not ts:
        return ("No event triggers yet. Say e.g. 'when a new pdf downloads do open the latest file in Downloads', "
                "'when battery drops below 25% do remind me to charge', 'when chrome opens do open dashboard', "
                "'when the clipboard changes do save it'.")
    return "Event triggers:\n" + "\n".join(describe(t) for t in ts)


# ---------------- default probes ----------------
def _downloads_dir() -> Path:
    try:
        from .config import ROOT  # noqa: F401
    except Exception:
        pass
    cand = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"
    return cand if cand.is_dir() else Path.home() / "Downloads"


def _default_probes() -> dict:
    def downloads():
        try:
            return {p.name for p in _downloads_dir().iterdir() if p.is_file() and not p.name.lower().endswith(_BAD_EXT)}
        except Exception:
            return set()

    def battery():
        try:
            import psutil
            b = psutil.sensors_battery()
            if b is None:
                return None
            return (int(round(b.percent)), bool(b.power_plugged))
        except Exception:
            return None

    def wifi_up():
        try:
            import psutil
            stats = psutil.net_if_stats()
            # any non-loopback interface that is up
            return any(v.isup for k, v in stats.items() if "loopback" not in k.lower())
        except Exception:
            return False

    def processes():
        try:
            import psutil
            names = set()
            for p in psutil.process_iter(["name"]):
                n = (p.info.get("name") or "").lower()
                if n:
                    names.add(n)
            return names
        except Exception:
            return set()

    def clipboard():
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                return str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            return ""

    return {"downloads": downloads, "battery": battery, "wifi_up": wifi_up, "processes": processes,
            "clipboard": clipboard}


class TriggerEngine:
    def __init__(self, file=None, runner=None, probes: dict | None = None, notifier=None):
        self.file = Path(file) if file else FILE
        self.runner = runner or (lambda command, trig: None)
        self.probes = probes if probes is not None else _default_probes()
        self.notifier = notifier
        self.baseline: dict[str, object] = {}
        self.primed = False
        self._last_check = 0.0

    def _prime(self) -> None:
        try:
            self.baseline["downloads"] = set(self.probes["downloads"]() or set())
        except Exception:
            self.baseline["downloads"] = set()
        try:
            self.baseline["processes"] = set(self.probes["processes"]() or set())
        except Exception:
            self.baseline["processes"] = set()
        try:
            self.baseline["clipboard"] = str(self.probes["clipboard"]() or "")
        except Exception:
            self.baseline["clipboard"] = ""
        try:
            up = self.probes["wifi_up"]()
            self.baseline["wifi_up"] = bool(up) if up is not None else None
        except Exception:
            self.baseline["wifi_up"] = None
        self.primed = True

    def _match(self, t: dict, snap: dict, prev: dict) -> tuple[bool, bool]:
        """Returns (matched, update_prev_only). Compares current snapshot with previous state."""
        k, cond = t.get("kind"), (t.get("condition") or "")
        if k == "downloads":
            cur = set(snap.get("downloads") or set())
            old = set(prev.get("downloads") or set())
            new = cur - old
            hit = any((not cond or n.lower().endswith(cond.lower())) for n in new)
            prev["downloads"] = cur
            return hit, False
        if k == "battery_below":
            b = snap.get("battery")
            if not b:
                return False, True
            pct, plugged = b
            below = pct < int(cond or 20)
            was = prev.get("battery_below", False)
            prev["battery_below"] = below
            return bool(below and not was and not plugged), False
        if k == "battery_full":
            b = snap.get("battery")
            if not b:
                return False, True
            pct, plugged = b
            full = plugged and pct >= 98
            was = prev.get("battery_full", False)
            prev["battery_full"] = full
            return bool(full and not was), False
        if k in ("wifi_disconnected", "wifi_connected"):
            up = snap.get("wifi_up")
            if up is None:
                return False, True
            key = f"{k}_up"  # separate previous state per trigger so both directions can fire in one check
            was = prev.get(key)
            prev[key] = bool(up)
            return (bool(was and not up) if k == "wifi_disconnected" else bool(was is False and up)), False
        if k == "app_launch":
            cur = set(snap.get("processes") or set())
            old = set(prev.get("processes") or set())
            new = cur - old
            prev["processes"] = cur
            wanted = cond.lower().replace(".exe", "")
            if not wanted:
                return False, False
            return any(wanted in n.lower() for n in new), False
        if k == "clipboard_change":
            cur = str(snap.get("clipboard") or "")
            old = str(prev.get("clipboard") or "")
            prev["clipboard"] = cur
            if cur and cur != old:
                return (cond.lower() in cur.lower()) if cond else True, False
            return False, False
        return False, False

    def check_once(self, now: float | None = None) -> list[dict]:
        """Check every enabled trigger; fire matching commands (respecting cooldown). Returns fired triggers."""
        if not features.on("event_triggers"):
            return []
        now = now if now is not None else time.time()
        triggers = _load(self.file)
        if not triggers:
            return []
        snap = {}
        for name, fn in self.probes.items():
            try:
                snap[name] = fn()
            except Exception:
                snap[name] = None
        if not self.primed:
            self._prime()
            return []
        prev = self.baseline
        fired = []
        changed = False
        for t in triggers:
            if not t.get("enabled", True):
                continue
            try:
                hit, _ = self._match(t, snap, prev)
            except Exception as e:
                print(f"[triggers] {t.get('kind')}: {e}")
                continue
            if not hit or (now - float(t.get("last_fired") or 0.0)) < float(t.get("cooldown_s") or 90):
                continue
            t["last_fired"] = now
            changed = True
            fired.append(t)
            try:
                self.runner(t["command"], t)
            except Exception as e:
                print(f"[triggers] runner: {e}")
            try:
                if self.notifier:
                    self.notifier(f"Trigger: {describe(t)[2:]}")
            except Exception:
                pass
        if changed:
            _save(triggers, self.file)
        return fired


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("event_triggers"):
        return "Event triggers are off. Turn them on in Settings → Features."
    try:
        if action == "list":
            return triggers_text()
        if action == "add":
            kind, _, cond = (arg or "").partition("|")
            cmd = extra if extra is not None else ""
            t = add_trigger(kind, cond, cmd)
            return "Trigger saved: " + describe(t)[2:]
        if action == "remove":
            return f"Removed trigger '{arg}'." if remove_trigger(arg or "") else f"No trigger matched '{arg}'."
    except Exception as e:
        return f"Triggers failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that trigger command."
