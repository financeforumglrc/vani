"""Transparent click-through overlay that draws Deep's screen art and handwriting over any open app.

The window never takes focus and never receives mouse clicks (WS_EX_TRANSPARENT on Windows via
Qt.WindowTransparentForInput + WA_TransparentForMouseEvents), so whatever app is underneath keeps working.
Strokes appear one by one like a pen drawing; text writes itself in a handwriting font, then fades.
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QApplication, QWidget

_HAND = ("Segoe Print", "Ink Free", "Comic Sans MS", "Bradley Hand ITC", "Segoe UI")


def _hand_family() -> str:
    try:
        families = set(QFontDatabase.families())
        for name in _HAND:
            if name in families:
                return name
    except Exception:
        pass
    return "Segoe UI"


def _scene_entry(scene: dict, now: float) -> dict:
    draw_secs = max(0.0, float(scene.get("draw_secs", 2.6) or 0.0))
    hold_raw = scene.get("hold", 0.0)
    persistent = hold_raw is None or float(hold_raw or 0.0) <= 0.0  # hold 0 = stays until cleared
    hold = 0.0 if persistent else max(0.2, float(hold_raw))
    fade = max(0.1, float(scene.get("fade", 1.0) or 1.0))
    elements = [e for e in scene.get("elements", []) if isinstance(e, dict)]
    weights = []
    for el in elements:
        if el.get("type") == "text":
            chars = sum(len(str(x)) for x in (el.get("lines") or [el.get("text", "")]))
            weights.append(max(0.4, chars * 0.04))
        else:
            pts = el.get("points") or []
            length = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
            weights.append(max(0.22, length * 0.9 + len(pts) * 0.004))
    total_w = sum(weights) or 1.0
    timeline, acc = [], 0.0
    for el, w in zip(elements, weights):
        frac = w / total_w
        start = draw_secs * acc
        dur = draw_secs * frac
        timeline.append((el, start, dur))
        acc += frac
    total = None if persistent else draw_secs + hold + fade + 0.05
    return {"scene": scene, "t0": now, "timeline": timeline, "draw": draw_secs, "hold": hold, "fade": fade,
            "total": total, "persistent": persistent}


class ArtOverlay(QWidget):
    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.NoFocus)
        self._entries: list[dict] = []
        self._font_family: str | None = None
        self._timer = QTimer(self, interval=33, timeout=self._tick)
        self.hide()

    # ---------------- public API ----------------
    def apply(self, payload) -> None:
        """Apply a payload from screenart: show / clear / clear_last / restyle."""
        if not isinstance(payload, dict):
            return
        op = payload.get("op")
        if op == "clear":
            self.clear()
            return
        if op == "clear_last":
            self.clear_last()
            return
        if op == "restyle":
            self.restyle(payload)
            return
        scene = payload.get("scene")
        if op == "show" and isinstance(scene, dict):
            self._ensure_geometry()
            now = time.monotonic()
            self._entries.append(_scene_entry(scene, now))
            if len(self._entries) > 8:
                self._entries = self._entries[-8:]
            if not self.isVisible():
                self.show()
            self.raise_()
            self._timer.setInterval(33)
            if not self._timer.isActive():
                self._timer.start()
            self.update()

    def clear(self) -> None:
        self._entries.clear()
        self._timer.stop()
        self.hide()
        self.update()

    def clear_last(self) -> None:
        """Remove only the newest drawing/note/annotation."""
        if self._entries:
            self._entries.pop()
        if not self._entries:
            self._timer.stop()
            self.hide()
        self.update()

    def restyle(self, payload: dict) -> None:
        """Recolour / resize / add a background bubble to the newest screen note ('write that in red')."""
        if not self._entries:
            return
        entry = self._entries[-1]
        elements = entry["scene"].get("elements") or []
        color = payload.get("color")
        bg = payload.get("background")
        scale = payload.get("scale")
        texts = [el for el in elements if el.get("type") == "text"]
        strokes = [el for el in elements if el.get("type") == "stroke"]
        if color:
            for el in texts:
                el["color"] = color
            if not texts:  # a drawing or arrow: recolour its strokes too
                for el in strokes:
                    el["color"] = color
        if bg:
            for el in texts:
                el["background"] = bg
        if scale:
            for el in texts:
                el["size"] = round(max(0.026, min(0.18, float(el.get("size", 0.07)) * float(scale))), 4)
        self.update()
        if not self.isVisible():
            self.show()

    def scene_count(self) -> int:
        return len(self._entries)

    # ---------------- internals ----------------
    def _ensure_geometry(self) -> None:
        scr = QApplication.primaryScreen()
        if scr is None:
            return
        rect = scr.geometry()
        if self.geometry() != rect:
            self.setGeometry(rect)

    def _tick(self) -> None:
        now = time.monotonic()
        self._entries = [e for e in self._entries
                         if e["total"] is None or now - e["t0"] < e["total"]]
        if not self._entries:
            self._timer.stop()
            self.hide()
            self.update()
            return
        animating = slow = False
        for e in self._entries:
            elapsed = now - e["t0"]
            if elapsed < e["draw"] + 0.15:
                animating = True
            if e["total"] is not None:
                if elapsed < e["draw"] + e["hold"] - 0.05:
                    slow = True
                else:
                    animating = True  # fading out
        if animating:
            if self._timer.interval() != 33:
                self._timer.setInterval(33)
            if not self._timer.isActive():
                self._timer.start()
            self.update()
        elif slow:
            if self._timer.interval() != 120:
                self._timer.setInterval(120)
            self.update()
        else:  # persistent notes have finished drawing: stop burning CPU, keep them on screen
            self._timer.stop()
            self.update()

    def paintEvent(self, _event) -> None:
        if not self._entries:
            return
        w, h = max(1, self.width()), max(1, self.height())
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        now = time.monotonic()
        if self._font_family is None:
            self._font_family = _hand_family()
        for entry in self._entries:
            elapsed = now - entry["t0"]
            if elapsed < 0 or (entry["total"] is not None and elapsed >= entry["total"]):
                continue
            alpha = 1.0
            if elapsed < 0.18:
                alpha = elapsed / 0.18
            tail = entry["draw"] + entry["hold"]
            if entry["total"] is not None and elapsed > tail:
                alpha *= max(0.0, 1.0 - (elapsed - tail) / entry["fade"])
            if alpha <= 0.003:
                continue
            p.setOpacity(min(1.0, alpha))
            for el, start, dur in entry["timeline"]:
                if elapsed <= start:
                    continue
                prog = 1.0 if dur <= 0 else min(1.0, (elapsed - start) / dur)
                p.setOpacity(min(1.0, alpha * (0.25 + 0.75 * min(1.0, prog / 0.12))))
                if el.get("type") == "text":
                    self._draw_text(p, el, prog, w, h)
                else:
                    self._draw_stroke(p, el, prog, w, h)
        p.setOpacity(1.0)
        p.end()

    def _draw_stroke(self, p: QPainter, el: dict, prog: float, w: int, h: int) -> None:
        pts = [(float(x) * w, float(y) * h) for x, y in (el.get("points") or [])]
        if len(pts) < 2 or prog <= 0:
            return
        col = QColor(str(el.get("color") or "#38BDF8"))
        if not col.isValid():
            col = QColor("#38BDF8")
        unit = max(0.7, min(2.6, h / 1080.0))
        width = max(1.8, float(el.get("width", 5.0)) * unit)
        closed = bool(el.get("closed"))
        fill = bool(el.get("fill"))
        # soft glow halo so strokes stay visible over any background
        halo = QPen(QColor(0, 0, 0, 105), width + max(3.0, width * 0.8), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        main = QPen(col, width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        if fill and prog >= 0.985 and len(pts) >= 3:
            fc = QColor(col)
            fc.setAlpha(58)
            p.setPen(Qt.NoPen)
            p.setBrush(fc)
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        # reveal the stroke up to `prog` of its total length
        if prog >= 0.999:
            shown = list(pts)
            if closed and (shown[0] != shown[-1]):
                shown.append(shown[0])
            path = QPainterPath(QPointF(*shown[0]))
            for x, y in shown[1:]:
                path.lineTo(x, y)
        else:
            total = sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))
            if total <= 0.01:
                return
            target = total * prog
            acc = 0.0
            path = QPainterPath(QPointF(*pts[0]))
            last = pts[0]
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                seg = math.hypot(b[0] - a[0], b[1] - a[1])
                if acc + seg <= target:
                    path.lineTo(b[0], b[1])
                    acc += seg
                    last = b
                else:
                    remain = target - acc
                    if seg > 0:
                        t = max(0.0, min(1.0, remain / seg))
                        px, py = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
                        path.lineTo(px, py)
                        last = (px, py)
                    break
            if last == pts[0]:
                return
        p.setBrush(Qt.NoBrush)
        p.setPen(halo)
        p.drawPath(path)
        p.setPen(main)
        p.drawPath(path)

    def _draw_text(self, p: QPainter, el: dict, prog: float, w: int, h: int) -> None:
        lines = [str(x) for x in (el.get("lines") or [el.get("text", "")])]
        if not lines:
            return
        size = max(12, int(round(float(el.get("size", 0.075)) * h)))
        font = QFont(self._font_family or "Segoe UI")
        font.setPixelSize(size)
        font.setBold(bool(int(el.get("weight", 600)) >= 650) or self._font_family in ("Segoe Print", "Ink Free",
                                                                                       "Comic Sans MS", "Bradley Hand ITC"))
        fm = QFontMetricsF(font)
        col = QColor(str(el.get("color") or "#FFD60A"))
        if not col.isValid():
            col = QColor("#FFD60A")
        x, y = float(el.get("x", 0.5)) * w, float(el.get("y", 0.5)) * h
        rot = float(el.get("rotation", 0.0) or 0.0)
        line_h = fm.height() * 1.08
        total_h = line_h * len(lines)
        top = -total_h / 2 + fm.ascent()
        total_chars = sum(max(1, len(ln)) for ln in lines)
        show_n = max(1, int(round(prog * total_chars))) if prog > 0 else 0
        p.save()
        p.translate(x, y)
        if abs(rot) > 0.01:
            p.rotate(rot)
        bg_hex = el.get("background")
        if bg_hex:
            bg_col = QColor(str(bg_hex))
            if bg_col.isValid():
                widths = [fm.horizontalAdvance(line) for line in lines] or [0.0]
                max_w = max(widths)
                pad_x = max(8.0, size * 0.42)
                pad_y = max(6.0, size * 0.24)
                top_y = top - fm.ascent() - pad_y * 0.45
                bottom_y = top + (len(lines) - 1) * line_h + fm.descent() + pad_y * 0.55
                rect = QRectF(-max_w / 2 - pad_x, top_y, max_w + 2 * pad_x, bottom_y - top_y)
                bg_col.setAlpha(228)
                p.setPen(QPen(QColor(255, 255, 255, 70), max(1.5, size * 0.018)))
                p.setBrush(bg_col)
                radius = min(rect.height() / 2.2, max(10.0, size * 0.42))
                p.drawRoundedRect(rect, radius, radius)
        halo_pen = QPen(QColor(0, 0, 0, 165), max(3.0, size * 0.09), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        fill_col = QColor(col)
        remaining = show_n
        for i, line in enumerate(lines):
            baseline = top + i * line_h
            full_w = fm.horizontalAdvance(line)
            x0 = -full_w / 2
            k = min(len(line), remaining)
            remaining = max(0, remaining - len(line))
            if k > 0:
                part = line[:k]
                path = QPainterPath()
                path.addText(QPointF(x0, baseline), font, part)
                p.setPen(halo_pen)
                p.setBrush(fill_col)
                p.drawPath(path)
            if el.get("underline") and prog > 0.75 and line.strip():
                pen = QPen(col, max(2.0, size * 0.055), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                base_y = baseline + fm.descent() * 0.45
                path2 = QPainterPath(QPointF(x0, base_y))
                n = max(6, int(full_w / max(8.0, size * 0.22)))
                for j in range(1, n + 1):
                    px = x0 + full_w * j / n
                    py = base_y + math.sin(j * 1.7) * max(1.6, size * 0.045)
                    path2.lineTo(px, py)
                p.drawPath(path2)
        p.restore()
