"""Session-level Skydive-style switches: reset memory / pause or resume live screen watching.

``commands.run(('session', ...))`` calls the hooks the running tray app registers in ``Worker.run``. Without the
tray app (CLI tests) the functions return an honest message instead of pretending.
"""
from __future__ import annotations

import threading

_LOCK = threading.Lock()
_HOOKS: dict = {"reset": None, "screen": None}


def configure(reset=None, screen=None) -> None:
    with _LOCK:
        _HOOKS["reset"] = reset
        _HOOKS["screen"] = screen


def _hook(name: str):
    with _LOCK:
        return _HOOKS.get(name)


def reset() -> str:
    fn = _hook("reset")
    if fn is None:
        return "This needs the Deep tray app running so I can reset our conversation memory."
    try:
        return fn()
    except Exception as e:
        return f"Couldn't reset the session: {type(e).__name__}: {str(e)[:120]}"


def screen(on) -> str:
    fn = _hook("screen")
    if fn is None:
        return "This needs the Deep tray app running to control live screen watching."
    try:
        return fn(on)
    except Exception as e:
        return f"Couldn't change screen watching: {type(e).__name__}: {str(e)[:120]}"


def run(action: str, arg=None) -> str:
    a = (action or "").strip().lower()
    if a == "reset":
        return reset()
    if a == "screen_off":
        return screen(False)
    if a == "screen_on":
        return screen(True)
    if a == "screen_status":
        fn = _hook("screen")
        return fn(None) if fn is not None else "This needs the Deep tray app running to check screen watching."
    return "I don't know that session command."
