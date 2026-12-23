"""Manual desktop recording + replay: record YOUR OWN clicks and typing, save as a named recording, replay it.

Global keyboard presses (keyboard library) and mouse clicks (Win32 low-level mouse hook) are captured while a
recording is active; consecutive typed characters are buffered into one 'type' step with Enter. Steps are saved
in %LOCALAPPDATA%\\Vani\\recordings\\<name>.json. Replay clicks, pastes text and presses shortcuts with safety:
max steps, stop-event support and a confirmation option. Switch: Settings → Features → Manual desktop recording.
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

REC_DIR = data_dir() / "recordings"
_MAX_WAIT = 6.0
_MODS = {"ctrl", "left ctrl", "right ctrl", "shift", "left shift", "right shift", "alt", "left alt", "right alt",
         "alt gr", "windows", "left windows", "right windows", "win"}
_MOD_MAP = {"left ctrl": "ctrl", "right ctrl": "ctrl", "left shift": "shift", "right shift": "shift",
            "left alt": "alt", "right alt": "alt", "alt gr": "alt", "left windows": "windows",
            "right windows": "windows", "win": "windows"}


def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9 _-]+", "", (name or "").strip()).strip().replace(" ", "-")[:50] or "recording"


class Recorder:
    """Pure recording state: feed key/click events (from real hooks or tests), produce workflow-like steps."""

    def __init__(self, name: str, now=None):
        self.name = (name or "recording").strip()[:60] or "recording"
        self.steps: list[dict] = []
        self._typed: list[str] = []
        self._mods: set[str] = set()
        self._now = now or time.time
        now0 = self._now()
        self._last_event = now0
        self._started = now0

    # ---- helpers ----
    def _gap(self) -> None:
        gap = self._now() - self._last_event
        if gap >= 1.2:
            self.steps.append({"type": "wait", "seconds": round(min(_MAX_WAIT, gap), 1)})
        self._last_event = self._now()

    def _flush(self, enter: bool = False) -> None:
        if self._typed:
            text = "".join(self._typed)
            self._typed = []
            if text:
                self.steps.append({"type": "type", "text": text, "enter": bool(enter)})
                return
        if enter:
            self.steps.append({"type": "key", "keys": "enter"})

    # ---- event feeds ----
    def key(self, name: str, down: bool = True) -> None:
        raw = (name or "").lower().strip()
        if not raw:
            return
        if raw in _MODS:
            if down:
                self._mods.add(_MOD_MAP.get(raw, raw))
            else:
                self._mods.discard(_MOD_MAP.get(raw, raw))
            return
        if not down:
            return
        mods = sorted(self._mods)
        if raw in ("enter", "return"):
            if mods:
                self._gap(); self._flush(False)
                self.steps.append({"type": "key", "keys": "+".join(mods + ["enter"])})
            elif self._typed:
                self._gap(); self._flush(True)
            else:
                self._gap(); self.steps.append({"type": "key", "keys": "enter"})
            return
        if mods:
            self._gap(); self._flush(False)
            self.steps.append({"type": "key", "keys": "+".join(mods + [raw])})
            return
        if raw == "space":
            if not self._typed:
                self._gap()
            self._typed.append(" ")
            return
        if raw == "backspace":
            if self._typed:
                self._typed.pop()
            else:
                self._gap(); self.steps.append({"type": "key", "keys": "backspace"})
            return
        if raw == "tab":
            self._gap(); self._flush(False); self.steps.append({"type": "key", "keys": "tab"})
            return
        if len(raw) == 1 and raw.isprintable():
            if not self._typed:
                self._gap()
            self._typed.append(raw)
            return
        # any other key (arrows, escape, function keys...)
        self._gap(); self._flush(False)
        self.steps.append({"type": "key", "keys": raw})

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        self._gap()
        self._flush(False)
        self.steps.append({"type": "click", "x": int(x), "y": int(y), "button": (button or "left").lower(),
                           "double": bool(double)})

    def stop(self) -> dict:
        self._flush(False)
        rec = {"name": self.name, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "duration_s": round(max(0.0, self._now() - self._started), 1), "steps": self.steps}
        return rec

    def text(self) -> str:
        out = []
        for s in self.steps:
            if s["type"] == "click":
                out.append(f"click ({s['x']},{s['y']}) {'double ' if s.get('double') else ''}{s.get('button', 'left')}")
            elif s["type"] == "type":
                out.append(f"type {s['text']!r}" + (" + Enter" if s.get("enter") else ""))
            elif s["type"] == "key":
                out.append(f"key {s['keys']}")
            elif s["type"] == "wait":
                out.append(f"wait {s['seconds']}s")
        return "; ".join(out) or "(no actions recorded)"


# ---------------- storage ----------------
def _path(name: str) -> Path:
    return REC_DIR / f"{_safe_name(name)}.json"


def save_recording(rec: dict) -> Path:
    REC_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(rec["name"])
    p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def list_recordings() -> list[dict]:
    out = []
    if REC_DIR.is_dir():
        for p in sorted(REC_DIR.glob("*.json")):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
                out.append({"name": d.get("name", p.stem), "created": d.get("created", ""),
                            "duration_s": d.get("duration_s", 0), "steps": len(d.get("steps") or []), "file": str(p)})
            except Exception:
                continue
    return out


def get_recording(name: str) -> dict | None:
    for cand in (_path(name), REC_DIR / f"{_safe_name(name)}.json"):
        if cand.is_file():
            try:
                return json.loads(cand.read_text(encoding="utf-8"))
            except Exception:
                pass
    # fuzzy by name
    q = (name or "").strip().lower()
    for r in list_recordings():
        if q and (q in r["name"].lower() or r["name"].lower() in q):
            try:
                return json.loads(Path(r["file"]).read_text(encoding="utf-8"))
            except Exception:
                pass
    return None


def delete_recording(name: str) -> bool:
    r = get_recording(name)
    if not r:
        return False
    try:
        _path(r["name"]).unlink()
        return True
    except OSError:
        return False


# ---------------- live capture (keyboard + Win32 mouse hook) ----------------
_ACTIVE: dict = {"rec": None, "kb": None, "thread": None, "stop": None, "mouse_ref": None}


def _default_click(x, y, button="left", double=False):
    try:
        import ctypes
        u = ctypes.windll.user32
        u.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}.get(button, (0x0002, 0x0004))
        for _ in range(2 if double else 1):
            u.mouse_event(down, 0, 0, 0, 0)
            u.mouse_event(up, 0, 0, 0, 0)
            time.sleep(0.06)
    except Exception as e:
        print(f"[recorder] click failed: {e}")


def _default_type(text, enter=False):
    from .desktop import _paste_text
    _paste_text(text)
    if enter:
        time.sleep(0.1)
        import keyboard
        keyboard.press_and_release("enter")


def _default_key(keys):
    import keyboard
    keyboard.press_and_release(keys)


def replay(name: str, *, stop_event=None, confirm=None, click=None, type_text=None, press_key=None,
           max_steps: int = 300) -> str:
    if not features.on("desktop_recording"):
        return "Manual desktop recording is off. Turn it on in Settings → Features."
    rec = get_recording(name)
    if not rec:
        return f"No recording called '{name}'. Say 'list recordings' to see them."
    steps = (rec.get("steps") or [])[:max_steps]
    if confirm is not None and not confirm(f"Replay recording '{rec['name']}' ({len(steps)} step(s))?"):
        return "Cancelled. Nothing was replayed."
    click, type_text, press_key = click or _default_click, type_text or _default_type, press_key or _default_key
    done = 0
    try:
        from . import trust
        trust.audit("replay_recording", rec["name"], f"{len(steps)} step(s)", True)
    except Exception:
        pass
    for s in steps:
        if stop_event is not None and stop_event.is_set():
            return f"Stopped replay of '{rec['name']}' after {done} step(s)."
        typ = s.get("type")
        try:
            if typ == "wait":
                time.sleep(max(0.0, min(_MAX_WAIT, float(s.get("seconds", 1)))))
            elif typ == "click":
                click(int(s.get("x", 0)), int(s.get("y", 0)), s.get("button", "left"), bool(s.get("double")))
            elif typ == "type":
                type_text(str(s.get("text", "")), bool(s.get("enter")))
            elif typ == "key":
                press_key(str(s.get("keys", "")))
            done += 1
        except Exception as e:
            return f"Replay of '{rec['name']}' failed at step {done + 1} ({typ}): {type(e).__name__}: {str(e)[:120]}"
        time.sleep(0.12)
    return f"Replayed '{rec['name']}': {done} step(s)."


def start(name: str) -> str:
    if not features.on("desktop_recording"):
        return "Manual desktop recording is off. Turn it on in Settings → Features."
    if active_name():
        return f"Already recording '{active_name()}'. Say 'stop recording' first."
    rec = Recorder(name)
    _ACTIVE.update({"rec": rec, "stop": threading.Event(), "mouse_ref": None})
    try:
        import keyboard

        def on_key(event):
            if _ACTIVE.get("rec") is rec:
                try:
                    rec.key(event.name, event.event_type == "down")
                except Exception:
                    pass

        _ACTIVE["kb"] = keyboard.hook(on_key, suppress=False)
    except Exception as e:
        print(f"[recorder] keyboard hook failed: {e}")
        _ACTIVE["kb"] = None

    def mouse_loop():
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            WH_MOUSE_LL, WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, WM_RBUTTONDOWN = 14, 0x0201, 0x0203, 0x0204
            class MSLLHOOKSTRUCT(ctypes.Structure):
                _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                            ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_void_p)]
            proc_type = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, ctypes.c_ssize_t, ctypes.c_ssize_t)

            def proc(code, wparam, lparam):
                if code >= 0 and _ACTIVE.get("rec") is rec:
                    try:
                        info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                        x, y = info.pt.x, info.pt.y
                        if wparam == WM_LBUTTONDOWN:
                            rec.click(x, y, "left", False)
                        elif wparam == WM_LBUTTONDBLCLK:
                            if rec.steps and rec.steps[-1].get("type") == "click" and \
                                    rec.steps[-1].get("x") == int(x) and rec.steps[-1].get("y") == int(y):
                                rec.steps[-1]["double"] = True
                            else:
                                rec.click(x, y, "left", True)
                        elif wparam == WM_RBUTTONDOWN:
                            rec.click(x, y, "right", False)
                    except Exception:
                        pass
                return user32.CallNextHookEx(0, code, wparam, lparam)

            cb = proc_type(proc)
            _ACTIVE["mouse_ref"] = cb  # keep the callback alive while the hook is installed
            hook = user32.SetWindowsHookExW(WH_MOUSE_LL, cb, 0, 0)
            if not hook:
                return
            msg = wintypes.MSG()
            while not _ACTIVE["stop"].is_set() and _ACTIVE.get("rec") is rec:
                if user32.PeekMessageW(ctypes.byref(msg), 0, 0, 0, 1):
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                else:
                    time.sleep(0.02)
            user32.UnhookWindowsHookEx(hook)
        except Exception as e:
            print(f"[recorder] mouse hook failed: {e}")

    _ACTIVE["thread"] = threading.Thread(target=mouse_loop, daemon=True, name="deep-recorder")
    _ACTIVE["thread"].start()
    return (f"Recording '{rec.name}' started — do your clicks and typing now (up to 60 s), then say "
            "'stop recording' and I'll save it.")


def active_name() -> str:
    rec = _ACTIVE.get("rec")
    return rec.name if rec is not None else ""


def stop() -> str:
    rec = _ACTIVE.get("rec")
    if rec is None:
        return "I am not recording anything. Say 'record my actions as <name>' to start."
    _ACTIVE["rec"] = None
    ev = _ACTIVE.get("stop")
    if ev is not None:
        ev.set()
    try:
        import keyboard
        if _ACTIVE.get("kb") is not None:
            keyboard.unhook(_ACTIVE["kb"])
    except Exception:
        pass
    _ACTIVE["kb"] = None
    data = rec.stop()
    if not data["steps"]:
        return "Recording stopped with no actions captured."
    path = save_recording(data)
    return f"Saved recording '{data['name']}' ({len(data['steps'])} step(s)): {path}\nSay 'replay recording {data['name']}' to run it."


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("desktop_recording"):
        return "Manual desktop recording is off. Turn it on in Settings → Features."
    try:
        if action == "start":
            return start((arg or "").strip() or "recording")
        if action == "stop":
            return stop()
        if action == "list":
            recs = list_recordings()
            if not recs:
                return "No recordings yet. Say 'record my actions as <name>'."
            return "Recordings:\n" + "\n".join(f"- {r['name']} — {r['steps']} step(s), {r['created']}" for r in recs[:25])
        if action == "show":
            rec = get_recording(arg or "")
            if not rec:
                return f"No recording called '{arg}'."
            return f"Recording '{rec['name']}' ({len(rec.get('steps') or [])} step(s)):\n" + \
                   "; ".join(f"{s['type']} {json.dumps({k: v for k, v in s.items() if k != 'type'})[:80]}"
                             for s in (rec.get("steps") or [])[:30])
        if action == "replay":
            return replay(arg or "")
        if action == "delete":
            return f"Deleted recording '{arg}'." if delete_recording(arg or "") else f"No recording called '{arg}'."
        if action == "status":
            return f"Recording '{active_name()}' is in progress." if active_name() else "Not recording."
    except Exception as e:
        return f"Recorder failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that recording command."
