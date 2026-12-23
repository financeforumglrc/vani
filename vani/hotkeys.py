"""Global hotkeys through Windows RegisterHotKey (no low-level keyboard hook).

The ``keyboard`` library's low-level hook could still fire into Python while the interpreter was shutting down
(seen in ``vani.log`` as ``Windows fatal exception: access violation`` in a thread with ``<no Python frame>``
right after Quit Deep). RegisterHotKey is handled by our own tiny message-loop thread and unregistered cleanly
on exit, so no foreign callback ever runs during interpreter teardown.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import re
import threading
import time

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
PM_NOREMOVE = 0x0000
PM_REMOVE = 0x0001

_KEYS = {
    "space": 0x20, "spacebar": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE, "dot": 0xBE, "slash": 0xBF, "backtick": 0xC0,
    "grave": 0xC0, "semicolon": 0xBA, "quote": 0xDE, "bracketleft": 0xDB, "bracketright": 0xDD,
    "backslash": 0xDC, "printscreen": 0x2C, "pause": 0x13, "capslock": 0x14,
}


def parse_hotkey(spec: str):
    """'ctrl+alt+space' -> (modifiers, virtual-key) or None when the spec can't be used."""
    parts = [p.strip().lower() for p in re.split(r"\s*\+\s*", spec or "") if p.strip()]
    if not parts:
        return None
    mods, key = 0, None
    for p in parts:
        if p in ("ctrl", "control", "strg"):
            mods |= MOD_CONTROL
        elif p == "alt":
            mods |= MOD_ALT
        elif p == "shift":
            mods |= MOD_SHIFT
        elif p in ("win", "windows", "super", "meta", "cmd"):
            mods |= MOD_WIN
        elif key is None:
            key = p
        else:
            return None
    if not key or mods == 0:
        return None
    vk = _KEYS.get(key)
    if vk is None:
        if re.fullmatch(r"[a-z]", key):
            vk = ord(key.upper())
        elif re.fullmatch(r"[0-9]", key):
            vk = ord(key)
        else:
            m = re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", key)
            if m:
                vk = 0x70 + int(m.group(1)) - 1
    if vk is None:
        return None
    return mods, vk


class DoubleEscapeDetector:
    """Pressing Esc twice within `window` seconds triggers once (Skydive's emergency stop)."""

    def __init__(self, window: float = 1.0):
        self.window = float(window)
        self._was_down = False
        self._last = 0.0

    def feed(self, down: bool, now: float) -> bool:
        fire = False
        if down and not self._was_down:
            if self._last and 0.0 <= now - self._last <= self.window:
                fire = True
                self._last = 0.0
            else:
                self._last = now
        self._was_down = bool(down)
        return fire

    def reset(self) -> None:
        self._was_down, self._last = False, 0.0


class HotKeyThread(threading.Thread):
    """Registers global hotkeys on its own Win32 message loop and calls the callbacks on press."""

    def __init__(self, bindings: dict[str, tuple[str, object]] | None = None, double_escape=None):
        super().__init__(daemon=True, name="deep-hotkeys")
        self.bindings = dict(bindings or {})  # {"listen": ("ctrl+alt+space", callback), ...}
        self.ready = threading.Event()
        self.registered: list[tuple[str, str]] = []
        self.failed: list[str] = []
        self._stop_ev = threading.Event()
        self._ids: dict[int, tuple[str, object]] = {}
        self._thread_id = 0
        self._double_cb = double_escape
        self._esc = DoubleEscapeDetector(1.0)

    def run(self) -> None:
        user32 = ctypes.windll.user32
        msg = ctypes.wintypes.MSG()
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)  # make sure this thread has a message queue
        for i, (name, (spec, cb)) in enumerate(self.bindings.items(), start=1):
            parsed = parse_hotkey(spec)
            if parsed is None:
                self.failed.append(spec)
                print(f"[hotkey] invalid hotkey {spec!r}")
                continue
            mods, vk = parsed
            if user32.RegisterHotKey(None, i, mods | MOD_NOREPEAT, vk):
                self._ids[i] = (name, cb)
                self.registered.append((name, spec))
                print(f"[hotkey] {spec} -> {name}")
            else:
                self.failed.append(spec)
                print(f"[hotkey] could not register {spec!r} (already in use by another app?)")
        self.ready.set()
        try:
            while not self._stop_ev.is_set():
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    if msg.message == WM_HOTKEY:
                        entry = self._ids.get(int(msg.wParam))
                        if entry is not None:
                            # callbacks can do slow work (stop tasks, TTS): never block the hotkey loop
                            threading.Thread(target=self._invoke, args=(entry,), daemon=True,
                                             name=f"hotkey-{entry[0]}").start()
                    elif msg.message == WM_QUIT:
                        self._stop_ev.set()
                if self._double_cb is not None:
                    try:
                        down = bool(user32.GetAsyncKeyState(0x1B) & 0x8000)  # VK_ESCAPE
                        if self._esc.feed(down, time.time()):
                            threading.Thread(target=self._invoke, args=(("double-esc", self._double_cb),),
                                             daemon=True, name="hotkey-double-esc").start()
                    except Exception:
                        pass
                self._stop_ev.wait(0.02)
        finally:
            for hid in list(self._ids):
                try:
                    user32.UnregisterHotKey(None, hid)
                except Exception:
                    pass
            self._ids.clear()
            print("[hotkey] unregistered")

    @staticmethod
    def _invoke(entry) -> None:
        try:
            entry[1]()
        except Exception as e:
            print(f"[hotkey] {entry[0]} callback failed: {type(e).__name__}: {str(e)[:120]}")

    def stop(self, timeout: float = 1.5) -> None:
        self._stop_ev.set()
        try:
            if self._thread_id:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        except Exception:
            pass
        if self.is_alive():
            self.join(timeout=timeout)
