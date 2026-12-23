"""Automatic work/study/meeting modes + Do-Not-Disturb (0.18.0).

Watches the foreground app and power state (cheap, local, every 2 s):
- Windows Camera running           → triggers the camera game (rising edge; handled by the app)
- Zoom / Teams / Google Meet       → meeting mode  (DND on)
- VS Code / Word in front          → study mode    (DND on)
- charger plugged in               → work mode     (DND off)
- otherwise                        → normal
DND suppresses phone/Telegram notifications (`phone.notify` checks `modes.dnd_active()`).
Mode changes are stored locally in %LOCALAPPDATA%\\Vani\\modes.json and can be overridden from the portal/voice.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .vault import data_dir

STORE = data_dir() / "modes.json"
DND_MODES = ("study", "meeting", "focus")
VALID_MODES = ("normal", "study", "work", "meeting", "focus")
_LOCK = threading.RLock()
_STATE: dict = {"mode": "normal", "auto": "normal", "manual": "", "manual_until": 0.0, "camera": False,
                "since": 0.0, "history": []}
_LOADED = False


def _load() -> dict:
    try:
        d = json.loads(STORE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            out = dict(_STATE)
            out.update({k: d[k] for k in ("auto", "manual", "manual_until", "history") if k in d})
            return out
    except Exception:
        pass
    return dict(_STATE)


def _save() -> None:
    try:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        data = {k: _STATE.get(k) for k in ("mode", "auto", "manual", "manual_until", "since", "camera", "history")}
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, STORE)
    except OSError as e:
        print(f"[modes] save: {e}")


def _initialized() -> None:
    global _LOADED
    with _LOCK:
        if not _LOADED:
            loaded = _load()
            _STATE.update(loaded)
            _STATE["since"] = float(_STATE.get("since") or time.time())
            _LOADED = True


def is_dnd(mode: str | None = None) -> bool:
    _initialized()
    return (mode if mode is not None else _STATE.get("mode", "normal")) in DND_MODES


def dnd_active() -> bool:
    """True while Deep should hold notifications (study/meeting/focus mode)."""
    return is_dnd()


def current() -> str:
    _initialized()
    with _LOCK:
        if _STATE.get("manual") and time.time() < float(_STATE.get("manual_until") or 0):
            return _STATE["manual"]
        if _STATE.get("manual"):
            _STATE["manual"] = ""
            _STATE["manual_until"] = 0.0
        return _STATE.get("mode", "normal")


def _effective(now: float) -> str:
    if _STATE.get("manual") and now < float(_STATE.get("manual_until") or 0):
        return _STATE["manual"]
    return _STATE.get("auto", "normal")


def detect(*, foreground_exe: str = "", foreground_title: str = "", processes=(), plugged=None) -> dict:
    """Pure mode detection from foreground/title/process names/power state."""
    exe = Path(str(foreground_exe or "").replace("/", "\\")).name.lower()
    title = str(foreground_title or "").lower()
    procs = {str(x or "").strip().lower() for x in (processes or ())}
    camera = (any(x in procs for x in ("windowscamera.exe", "windows camera.exe"))
              or any("windowscamera" in x for x in procs))
    if "windowscamera" in exe:
        camera = True
    meeting = (exe in ("zoom.exe", "ms-teams.exe", "teams.exe", "webexmta.exe", "webex.exe")
               or "google meet" in title or "zoom meeting" in title or "microsoft teams" in title
               or ("meet.google.com" in title and exe in ("chrome.exe", "msedge.exe", "firefox.exe")))
    study = exe in ("code.exe", "winword.exe") or "visual studio code" in title or title.endswith(" - word")
    if meeting:
        mode = "meeting"
    elif study:
        mode = "study"
    elif plugged:
        mode = "work"
    else:
        mode = "normal"
    return {"mode": mode, "auto": mode, "camera": bool(camera), "dnd": mode in DND_MODES,
            "foreground": exe, "plugged": bool(plugged)}


def _probe_foreground() -> tuple[str, str]:
    try:
        from . import context
        fg = context.foreground() or {}
        return str(fg.get("exe", "") or ""), str(fg.get("title", "") or "")
    except Exception:
        return "", ""


def _probe_processes():
    try:
        import psutil
        return [(p.info.get("name") or "") for p in psutil.process_iter(["name"])]
    except Exception:
        return []


def _probe_plugged():
    try:
        import psutil
        b = psutil.sensors_battery()
        return bool(b and b.power_plugged)
    except Exception:
        return None


def tick(info: dict, now: float | None = None, *, on_mode=None, on_camera=None) -> dict:
    """Apply one detection result: updates state/history, calls callbacks on changes. Returns snapshot."""
    now = now or time.time()
    _initialized()
    changed = None
    camera_edge = False
    with _LOCK:
        was_camera = bool(_STATE.get("camera"))
        prev_auto = _STATE.get("auto")
        prev_manual = (_STATE.get("manual"), _STATE.get("manual_until"))
        _STATE["auto"] = info.get("auto") or info.get("mode") or "normal"
        _STATE["camera"] = bool(info.get("camera"))
        mode = _effective(now)
        if _STATE.get("mode") != mode:
            changed = mode
            _STATE["mode"] = mode
            _STATE["since"] = now
            hist = list(_STATE.get("history") or [])
            hist.append({"ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), "mode": mode,
                         "auto": _STATE["auto"], "manual": bool(_STATE.get("manual") and now < float(_STATE.get("manual_until") or 0))})
            _STATE["history"] = hist[-30:]
        camera_edge = bool(_STATE["camera"] and not was_camera)
        dirty = (changed is not None or camera_edge or prev_auto != _STATE["auto"] or was_camera != _STATE["camera"]
                 or prev_manual != (_STATE.get("manual"), _STATE.get("manual_until")))
        snap = _snapshot_locked()
    if dirty:  # 2 s polls: only touch disk when something actually changed (was writing every tick)
        _save()
    if changed and on_mode:
        try:
            on_mode(changed, snap)
        except Exception as e:
            print(f"[modes] on_mode: {e}")
    if camera_edge and on_camera:
        try:
            on_camera()
        except Exception as e:
            print(f"[modes] on_camera: {e}")
    return snap


def _snapshot_locked() -> dict:
    mode = current()
    return {"mode": mode, "auto": _STATE.get("auto", "normal"), "dnd": mode in DND_MODES,
            "manual": bool(_STATE.get("manual") and time.time() < float(_STATE.get("manual_until") or 0)),
            "manual_until": float(_STATE.get("manual_until") or 0.0), "camera": bool(_STATE.get("camera")),
            "since": float(_STATE.get("since") or 0.0), "history": list(_STATE.get("history") or [])[-8:]}


def snapshot() -> dict:
    _initialized()
    with _LOCK:
        return _snapshot_locked()


def set_manual(mode: str, minutes: float = 30.0) -> dict:
    mode = (mode or "normal").strip().lower()
    if mode in ("auto", "off", "clear", "reset"):
        return clear_manual()
    if mode not in VALID_MODES:
        raise ValueError("Mode must be normal, study, work, meeting, focus or auto.")
    _initialized()
    with _LOCK:
        now = time.time()
        _STATE["manual"] = mode
        _STATE["manual_until"] = now + max(1.0, min(float(minutes or 30), 720.0)) * 60
        _STATE["mode"] = _effective(now)
        _STATE["since"] = now
        snap = _snapshot_locked()
    _save()
    return snap


def clear_manual() -> dict:
    """Drop the manual override and follow automatic detection again."""
    _initialized()
    with _LOCK:
        _STATE["manual"] = ""
        _STATE["manual_until"] = 0.0
        _STATE["mode"] = _effective(time.time())
        _STATE["since"] = time.time()
        snap = _snapshot_locked()
    _save()
    return snap


def reset_for_tests() -> None:
    global _LOADED
    with _LOCK:
        _STATE.clear()
        _STATE.update({"mode": "normal", "auto": "normal", "manual": "", "manual_until": 0.0, "camera": False,
                       "since": 0.0, "history": []})
        _LOADED = False


class AutoModes(threading.Thread):
    """Background watcher: foreground app + camera + power → mode changes (starts with the app)."""

    def __init__(self, on_mode=None, on_camera=None, stop_event=None, interval: float = 2.0,
                 foreground_fn=None, processes_fn=None, plugged_fn=None):
        super().__init__(daemon=True, name="deep-modes")
        self.on_mode, self.on_camera = on_mode, on_camera
        self.stop_event = stop_event or threading.Event()
        self.interval = interval
        self.foreground_fn = foreground_fn or _probe_foreground
        self.processes_fn = processes_fn or _probe_processes
        self.plugged_fn = plugged_fn or _probe_plugged

    def run(self) -> None:
        pending, count, applied = None, 0, False
        last_cam = False
        procs, poll_i = [], 0
        while not self.stop_event.is_set():
            try:
                exe, title = self.foreground_fn() or ("", "")
                if poll_i % 5 == 0:  # enumerating every process every 2 s is wasteful; foreground check still immediate
                    try:
                        procs = self.processes_fn() or []
                    except Exception:
                        procs = []
                poll_i += 1
                plugged = self.plugged_fn()
                info = detect(foreground_exe=exe, foreground_title=title, processes=procs, plugged=plugged)
                cam_now = bool(info.get("camera"))
                if cam_now != last_cam:
                    # camera open/close and the very first sample apply immediately (camera rising edge fires game)
                    last_cam, pending, count = cam_now, None, 0
                    applied = True
                    tick(info, on_mode=self.on_mode, on_camera=self.on_camera)
                else:
                    # hysteresis: alt-tabbing through another app for one poll shouldn't flip mode/DND noisily
                    if info.get("mode") == pending:
                        count += 1
                    else:
                        pending, count = info.get("mode"), 1
                    if count >= 2 or not applied:
                        applied = True
                        tick(info, on_mode=self.on_mode, on_camera=self.on_camera)
            except Exception as e:
                print(f"[modes] watch: {type(e).__name__}: {str(e)[:120]}")
            self.stop_event.wait(self.interval)
