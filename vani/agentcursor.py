"""Agent cursor indicator + mouse-pause for live computer use (0.21.0).

While Deep drives the mouse (vision clicks / Set-of-Mark targets), `publish(x, y, label)` records the target here:
- `CursorOverlay` (PySide6) is a tiny click-through gold ring + label near that point, shown only while active;
- `observe_mouse(pos)` watches the real pointer: if the user moves the mouse while Deep was just acting
  (outside a short internal-move window), the session is PAUSED — tools refuse further actions until resumed,
  so the user can always take over like in Skydive;
- `vision_control` calls `begin_internal()` before moving the pointer and checks `is_paused()` before every action.

Everything is in memory; no cursor positions are logged or saved.
"""
from __future__ import annotations

import ctypes
import threading
import time

_LOCK = threading.RLock()
_STATE: dict = {"active": False, "x": 0, "y": 0, "label": "", "ts": 0.0, "ttl": 1.4}
_PAUSED: dict = {"paused": False, "since": 0.0}
_INTERNAL_UNTIL: float = 0.0
_LAST_MOUSE = None
RECENT_ACTION_S = 8.0


def _now() -> float:
    return time.time()


def get_cursor_pos():
    """Current real pointer position (x, y) or None."""
    try:
        class _Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
        pt = _Point()
        if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
    except Exception:
        pass
    return None


def begin_internal(seconds: float = 0.45) -> None:
    """Mark the next `seconds` as Deep's own pointer movement (not the user taking over)."""
    global _INTERNAL_UNTIL
    _INTERNAL_UNTIL = _now() + max(0.05, float(seconds))


def publish(x, y, label: str = "Deep", ttl: float = 1.4) -> None:
    """Show the agent ring at screen point (x, y) for `ttl` seconds."""
    with _LOCK:
        _STATE.update(active=True, x=int(x), y=int(y), label=str(label or "Deep")[:40], ts=_now(), ttl=float(ttl))


def clear() -> None:
    with _LOCK:
        _STATE["active"] = False


def state() -> dict:
    with _LOCK:
        return dict(_STATE)


def active() -> bool:
    with _LOCK:
        s = dict(_STATE)
    return bool(s["active"] and _now() - float(s["ts"]) <= float(s["ttl"]))


def is_paused() -> bool:
    with _LOCK:
        return bool(_PAUSED["paused"])


def pause(reason: str = "") -> None:
    with _LOCK:
        if not _PAUSED["paused"]:
            _PAUSED.update(paused=True, since=_now())
        _STATE["active"] = False


def resume() -> None:
    global _LAST_MOUSE
    with _LOCK:
        _PAUSED.update(paused=False, since=0.0)
        _LAST_MOUSE = None


def observe_mouse(pos, now: float | None = None) -> bool:
    """Watch real pointer moves. A user move around an agent action pauses the session; returns True when paused."""
    global _LAST_MOUSE
    if pos is None:
        return is_paused()
    now = _now() if now is None else float(now)
    with _LOCK:
        if _PAUSED["paused"]:
            return True
        last = _LAST_MOUSE
        _LAST_MOUSE = (int(pos[0]), int(pos[1]))
        if last is None:
            return False
        moved = abs(int(pos[0]) - last[0]) + abs(int(pos[1]) - last[1])
        since_action = now - float(_STATE.get("ts") or 0.0)
        if moved >= 4 and now > _INTERNAL_UNTIL and 0.0 <= since_action <= RECENT_ACTION_S:
            _PAUSED.update(paused=True, since=now)
            _STATE["active"] = False
            return True
    return False


def _last_input_tick():
    # Timestamp only. No keys, characters or foreground window titles.
    class LastInput(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint32), ("tick", ctypes.c_uint32)]
    value = LastInput(ctypes.sizeof(LastInput), 0)
    try:
        return value.tick if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(value)) else None
    except (AttributeError, OSError):
        return None


def observe_input(previous, current, now):
    """Typing or clicking can take over an active vision action even without pointer movement."""
    if previous is not None and current is not None and previous != current:
        with _LOCK:
            if now > _INTERNAL_UNTIL and 0 <= now - _STATE["ts"] <= RECENT_ACTION_S:
                pause("user input")


def reset_for_tests() -> None:
    global _INTERNAL_UNTIL, _LAST_MOUSE
    with _LOCK:
        _STATE.update(active=False, x=0, y=0, label="", ts=0.0, ttl=1.4)
        _PAUSED.update(paused=False, since=0.0)
        _INTERNAL_UNTIL = 0.0
        _LAST_MOUSE = None


def create_overlay():
    """Create the click-through cursor overlay on the Qt main thread (None when PySide6 / QApplication is absent)."""
    try:
        from PySide6.QtCore import QPointF, Qt, QTimer
        from PySide6.QtGui import QColor, QFont, QPainter, QPen
        from PySide6.QtWidgets import QApplication, QWidget
    except Exception:
        return None
    if QApplication.instance() is None:
        return None

    class CursorOverlay(QWidget):
        SIZE = 96

        def __init__(self):
            super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint
                             | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self._shown = False
            self._label = ""
            self._input_tick = None
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(50)

        def _tick(self):
            now = _now()
            if 0 <= now - state()["ts"] <= RECENT_ACTION_S:
                tick = _last_input_tick()
                observe_input(self._input_tick, tick, now)
                self._input_tick = tick
            else:
                self._input_tick = None
            pos = get_cursor_pos()
            if pos is not None:
                observe_mouse(pos)
            if is_paused() or not active():
                if self._shown:
                    self.hide()
                    self._shown = False
                return
            st = state()
            s = self.SIZE
            self.setGeometry(int(st["x"]) - s // 2, int(st["y"]) - s // 2, s, s)
            self._label = str(st.get("label") or "")
            if not self._shown:
                self.show()
                self._shown = True
            self.raise_()
            self.update()

        def paintEvent(self, ev):
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            cx, cy = self.width() / 2.0, self.height() / 2.0
            p.setPen(QPen(QColor("#e8c56b"), 3))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 17, 17)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(232, 197, 107, 230))
            p.drawEllipse(QPointF(cx, cy), 4, 4)
            if self._label:
                p.setFont(QFont("Segoe UI", 8, QFont.Bold))
                p.setPen(QColor("#e5e7eb"))
                p.drawText(6, self.height() - 5, self._label[:20])

        def closeEvent(self, ev):
            try:
                self.timer.stop()
            except Exception:
                pass
            super().closeEvent(ev)

    return CursorOverlay()
