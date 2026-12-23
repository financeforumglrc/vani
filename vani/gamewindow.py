"""Deep's own game window: paints the active in-app game (tic-tac-toe, connect four, memory, hangman, RPS,
guess the number) and sends clicks to ``gamehub.HUB``. No browser, no web view — just QPainter."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, \
    QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

M = 22.0
HEADER_H = 62.0
FOOTER_H = 58.0

BG_TOP = QColor("#0B1220")
BG_BOTTOM = QColor("#111C33")
PANEL = QColor("#0F1B2F")
PANEL_BORDER = QColor(255, 255, 255, 26)
TEXT = QColor("#E5E7EB")
MUTED = QColor("#94A3B8")
SKY = QColor("#38BDF8")
ROSE = QColor("#FB7185")
AMBER = QColor("#FBBF24")
GREEN = QColor("#34D399")
PURPLE = QColor("#C084FC")
ORANGE = QColor("#FB923C")

_WINDOW_SIZES = {"tic": (560, 680), "connect4": (630, 660), "rps": (640, 620), "guess": (570, 650),
                 "hangman": (680, 760), "memory": (580, 690)}
_GLYPH_FONT = "Segoe UI Symbol"


class GameWindow(QWidget):
    def __init__(self):
        super().__init__(None, Qt.Window | Qt.WindowTitleHint | Qt.WindowCloseButtonHint | Qt.WindowStaysOnTopHint)
        self._state: dict | None = None
        self._hover: tuple | None = None
        self.on_action = None  # callback(result_text) when the user clicks a move
        self._place_initialized = False
        self._game_id = None
        self.setWindowTitle("Deep — Game")
        self.setMouseTracking(True)
        self.setMinimumSize(420, 480)
        self._hide_timer = QTimer(self, interval=1250, timeout=self._tick)
        self.hide()

    # ---------------- state / lifecycle ----------------
    def update_state(self, state) -> None:
        if not state or not isinstance(state, dict):
            self._state = None
            self._hover = None
            self._hide_timer.stop()
            self.hide()
            return
        self._state = state
        gid = state.get("game", "")
        first_show = (not self.isVisible()) or gid != self._game_id
        self.setWindowTitle(f"Deep — {state.get('title', 'Game')}")
        want_w, want_h = _WINDOW_SIZES.get(gid, (560, 660))
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else None
        if avail is not None:
            want_w = min(want_w, max(420, avail.width() - 40))
            want_h = min(want_h, max(480, avail.height() - 40))
        if (not self._place_initialized) or gid != self._game_id:
            self.resize(want_w, want_h)
            if avail is not None:
                x = avail.right() - want_w - 22
                y = avail.top() + max(24, (avail.height() - want_h) // 2)
                x = max(avail.left() + 8, x)
                y = max(avail.top() + 8, min(y, avail.bottom() - want_h - 8))
                self.move(int(x), int(y))
            self._place_initialized = True
            self._game_id = gid
        elif self.width() < 420 or self.height() < 480:
            self.resize(want_w, want_h)
        if gid == "memory":
            if not self._hide_timer.isActive():
                self._hide_timer.start()
        else:
            self._hide_timer.stop()
        if not self.isVisible():
            self.show()
        self.raise_()
        if first_show:
            self.activateWindow()  # don't steal keyboard focus again on every voice move
        self.update()

    def _tick(self) -> None:
        if self._state and self._state.get("game") == "memory":
            from . import gamehub
            gamehub.HUB.tick()

    def closeEvent(self, event) -> None:
        # the X button ends the current game; the window stays reusable
        try:
            from . import gamehub
            gamehub.HUB.stop()
        except Exception:
            pass
        self._hide_timer.stop()
        self._state = None
        self._hover = None
        self.hide()
        event.ignore()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            try:
                from . import gamehub
                gamehub.HUB.stop()
            except Exception:
                pass
            return
        super().keyPressEvent(event)

    # ---------------- geometry / hit testing ----------------
    def _content(self) -> QRectF:
        return QRectF(M, HEADER_H, max(50.0, self.width() - 2 * M), max(50.0, self.height() - HEADER_H - FOOTER_H))

    def _layout(self, st: dict) -> dict:
        """Compute content rects and clickable hits for the current state and window size."""
        c = self._content()
        kind = st.get("kind")
        out = {"content": c, "hits": []}
        hits = out["hits"]
        if kind == "grid":  # tic-tac-toe
            size = min(c.width(), c.height()) - 8
            size = max(60.0, size - (size % 3))
            cell = size / 3.0
            b = QRectF(c.center().x() - size / 2, c.center().y() - size / 2, size, size)
            out["board"] = b
            out["cell"] = cell
            for i in range(9):
                r, col = divmod(i, 3)
                hits.append((QRectF(b.left() + col * cell, b.top() + r * cell, cell, cell), "cell", i))
        elif kind == "connect4":
            cell = min(c.width() / 7.0, c.height() / 6.0)
            cell = max(30.0, cell)
            bw, bh = cell * 7.0, cell * 6.0
            b = QRectF(c.center().x() - bw / 2, c.center().y() - bh / 2, bw, bh)
            out["board"], out["cell"] = b, cell
            for col in range(7):
                hits.append((QRectF(b.left() + col * cell, b.top(), cell, bh), "col", col))
        elif kind == "memory":
            gap = 10.0
            cell = min((c.width() - 3 * gap) / 4.0, (c.height() - 3 * gap) / 4.0)
            cell = max(40.0, cell)
            gw = cell * 4 + gap * 3
            gh = cell * 4 + gap * 3
            x0 = c.center().x() - gw / 2
            y0 = c.center().y() - gh / 2
            out["grid_origin"], out["card"], out["gap"] = (x0, y0), cell, gap
            for i in range(16):
                r, col = divmod(i, 4)
                hits.append((QRectF(x0 + col * (cell + gap), y0 + r * (cell + gap), cell, cell), "cell", i))
        elif kind == "hangman":
            # top: gallows (left 40%) + word/lives info (right 60%); bottom: A-Z keyboard
            key_h = 34.0
            gap = 5.0
            rows = [list("ABCDEFGHI"), list("JKLMNOPQR"), list("STUVWXYZ")]
            kb_h = 3 * key_h + 2 * gap
            kb = QRectF(c.left(), c.bottom() - kb_h, c.width(), kb_h)
            out["keyboard"] = kb
            top = QRectF(c.left(), c.top(), c.width(), kb.top() - c.top() - 12)
            out["hang_top"] = top
            out["gallows"] = QRectF(top.left(), top.top(), top.width() * 0.40, top.height())
            out["hang_info"] = QRectF(top.left() + top.width() * 0.42, top.top(), top.width() * 0.58, top.height())
            used = set(st.get("guessed") or []) | set(st.get("wrong") or [])
            keys = []
            for ri, row in enumerate(rows):
                kw = (kb.width() - (len(row) - 1) * gap) / max(1, len(row))
                row_w = len(row) * kw + (len(row) - 1) * gap
                kx = kb.center().x() - row_w / 2
                ky = kb.top() + ri * (key_h + gap)
                for ci, ch in enumerate(row):
                    r = QRectF(kx + ci * (kw + gap), ky, kw, key_h)
                    keys.append((r, ch))
                    if ch not in used:
                        hits.append((r, "letter", ch))
            out["keys"] = keys
        elif kind == "rps":
            gap = 14.0
            cw = (c.width() - 2 * gap) / 3.0
            ch = min(240.0, c.height() * 0.52)
            y0 = c.top() + (c.height() - ch) * 0.42
            out["cards"] = []
            for i, choice in enumerate(("rock", "paper", "scissors")):
                r = QRectF(c.left() + i * (cw + gap), y0, cw, ch)
                out["cards"].append((r, choice))
                if not st.get("over"):
                    hits.append((r, "choice", choice))
            out["vs_y"] = c.top() + c.height() * 0.17
        elif kind == "guess":
            btn_w, btn_h, bgap = 148.0, 46.0, 14.0
            by = c.bottom() - btn_h
            total = 3 * btn_w + 2 * bgap
            bx = c.center().x() - total / 2
            out["buttons"] = {}
            if st.get("mode") == "guess" and not st.get("over"):
                for i, (label, val) in enumerate((("Lower", "lower"), ("Correct", "correct"), ("Higher", "higher"))):
                    r = QRectF(bx + i * (btn_w + bgap), by, btn_w, btn_h)
                    out["buttons"][val] = (r, label)
                    hits.append((r, "choice", val))
        return out

    def _hit_at(self, pos: QPointF):
        st = self._state
        if not st:
            return None
        for rect, kind, value in self._layout(st)["hits"]:
            if rect.contains(pos):
                return (kind, value)
        return None

    def mouseMoveEvent(self, event) -> None:
        h = self._hit_at(event.position())
        if h != self._hover:
            self._hover = h
            self.update()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            h = self._hit_at(event.position())
            if h:
                self.activate(h[0], h[1])
                return
        super().mousePressEvent(event)

    def activate(self, kind: str, value):
        """Apply a click/choice to the active game, refresh, and notify ``on_action`` (used for tests too)."""
        from . import gamehub
        res = gamehub.HUB.click(kind, value)
        if res:
            self.update_state(gamehub.HUB.state())
            if callable(self.on_action):
                try:
                    self.on_action(res)
                except Exception as e:
                    print(f"[game] action callback failed: {type(e).__name__}: {str(e)[:120]}")
        return res

    # ---------------- painting ----------------
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, BG_TOP)
        grad.setColorAt(1.0, BG_BOTTOM)
        p.fillRect(self.rect(), grad)
        st = self._state
        if not st:
            p.end()
            return
        self._paint_header(p, st)
        kind = st.get("kind")
        if kind == "grid":
            self._paint_tic(p, st)
        elif kind == "connect4":
            self._paint_c4(p, st)
        elif kind == "memory":
            self._paint_memory(p, st)
        elif kind == "hangman":
            self._paint_hangman(p, st)
        elif kind == "rps":
            self._paint_rps(p, st)
        elif kind == "guess":
            self._paint_guess(p, st)
        self._paint_footer(p, st)
        p.end()

    def _paint_header(self, p: QPainter, st: dict) -> None:
        f = QFont("Segoe UI", 1)
        f.setPixelSize(22)
        f.setBold(True)
        p.setFont(f)
        p.setPen(TEXT)
        p.drawText(QRectF(M, 14, self.width() - 2 * M, 34), Qt.AlignLeft | Qt.AlignVCenter, str(st.get("title", "Game")))
        f2 = QFont("Segoe UI", 1)
        f2.setPixelSize(14)
        f2.setBold(True)
        p.setFont(f2)
        status = str(st.get("status") or "")
        over = bool(st.get("over"))
        p.setPen(AMBER if over else QColor("#93C5FD"))
        p.drawText(QRectF(M, 38, self.width() - 2 * M, 22), Qt.AlignLeft | Qt.AlignVCenter, status)
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.drawLine(QPointF(M, HEADER_H - 6), QPointF(self.width() - M, HEADER_H - 6))

    def _paint_footer(self, p: QPainter, st: dict) -> None:
        y = self.height() - FOOTER_H + 8
        p.setPen(QPen(QColor(255, 255, 255, 20), 1))
        p.drawLine(QPointF(M, self.height() - FOOTER_H), QPointF(self.width() - M, self.height() - FOOTER_H))
        f = QFont("Segoe UI", 1)
        f.setPixelSize(13)
        p.setFont(f)
        p.setPen(MUTED)
        hint = str(st.get("hint") or "")
        p.drawText(QRectF(M, y, self.width() - 2 * M, FOOTER_H - 14), Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignVCenter,
                   hint)

    # ---- tic-tac-toe ----
    def _paint_tic(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        b: QRectF = lay["board"]
        cell = lay["cell"]
        p.setPen(QPen(PANEL_BORDER, 1.5))
        p.setBrush(PANEL)
        p.drawRoundedRect(b, 22, 22)
        cells = st.get("cells") or []
        win = set(st.get("win") or [])
        can = bool(st.get("can_click"))
        for i in range(9):
            r, c = divmod(i, 3)
            cr = QRectF(b.left() + c * cell, b.top() + r * cell, cell, cell)
            inner = cr.adjusted(8, 8, -8, -8)
            if i in win:
                p.setPen(QPen(AMBER, 3))
                p.setBrush(QColor(251, 191, 36, 40))
                p.drawRoundedRect(inner, 16, 16)
            if self._hover == ("cell", i) and can and not (i < len(cells) and cells[i] != "."):
                p.setPen(QPen(QColor(255, 255, 255, 60), 2))
                p.setBrush(QColor(255, 255, 255, 16))
                p.drawRoundedRect(inner, 16, 16)
            mark = cells[i] if i < len(cells) else "."
            cx, cy = cr.center().x(), cr.center().y()
            pad = cell * 0.24
            wpen = max(5.0, cell * 0.095)
            if mark == "X":
                p.setPen(QPen(SKY, wpen, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.drawLine(QPointF(cx - cell / 2 + pad, cy - cell / 2 + pad), QPointF(cx + cell / 2 - pad, cy + cell / 2 - pad))
                p.drawLine(QPointF(cx + cell / 2 - pad, cy - cell / 2 + pad), QPointF(cx - cell / 2 + pad, cy + cell / 2 - pad))
            elif mark == "O":
                p.setPen(QPen(ROSE, wpen, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                rad = cell / 2 - pad
                p.drawEllipse(QPointF(cx, cy), rad, rad)
        # grid lines
        p.setPen(QPen(QColor(148, 163, 184, 95), 3, Qt.SolidLine, Qt.RoundCap))
        for k in (1, 2):
            x = b.left() + k * cell
            y = b.top() + k * cell
            p.drawLine(QPointF(x, b.top() + 18), QPointF(x, b.bottom() - 18))
            p.drawLine(QPointF(b.left() + 18, y), QPointF(b.right() - 18, y))

    # ---- connect four ----
    def _paint_c4(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        b: QRectF = lay["board"]
        cell = lay["cell"]
        cells = st.get("cells") or []
        win = set(st.get("win") or [])
        grad = QLinearGradient(b.topLeft(), b.bottomRight())
        grad.setColorAt(0.0, QColor("#173B8F"))
        grad.setColorAt(1.0, QColor("#0C2358"))
        p.setPen(QPen(QColor(59, 130, 246, 120), 2))
        p.setBrush(grad)
        p.drawRoundedRect(b.adjusted(-10, -10, 10, 10), 24, 24)
        hov = self._hover if (self._hover and self._hover[0] == "col" and st.get("can_click")) else None
        if hov:
            col = int(hov[1])
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 22))
            p.drawRoundedRect(QRectF(b.left() + col * cell + 2, b.top() - 8, cell - 4, b.height() + 16), 14, 14)
        for idx in range(42):
            r, c = divmod(idx, 7)
            cx = b.left() + (c + 0.5) * cell
            cy = b.top() + (r + 0.5) * cell
            rad = cell * 0.39
            p.setPen(QPen(QColor(255, 255, 255, 22), 1.5))
            p.setBrush(QColor("#091430"))
            p.drawEllipse(QPointF(cx, cy), rad, rad)
            v = cells[idx] if idx < len(cells) else "."
            if v in ("R", "Y"):
                base = QColor("#EF4444") if v == "R" else QColor("#FACC15")
                g = QRadialGradient(QPointF(cx - rad * 0.35, cy - rad * 0.35), rad * 1.6)
                g.setColorAt(0.0, base.lighter(150))
                g.setColorAt(0.55, base)
                g.setColorAt(1.0, base.darker(140))
                p.setPen(Qt.NoPen)
                p.setBrush(g)
                p.drawEllipse(QPointF(cx, cy), rad * 0.94, rad * 0.94)
                if idx in win:
                    p.setPen(QPen(QColor("#FDE68A"), 4))
                    p.setBrush(Qt.NoBrush)
                    p.drawEllipse(QPointF(cx, cy), rad * 0.98, rad * 0.98)

    # ---- memory match ----
    def _paint_memory(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        x0, y0 = lay["grid_origin"]
        cell, gap = lay["card"], lay["gap"]
        cells = st.get("cells") or []
        for i in range(16):
            r, c = divmod(i, 4)
            rect = QRectF(x0 + c * (cell + gap), y0 + r * (cell + gap), cell, cell)
            card = cells[i] if i < len(cells) else {}
            matched = bool(card.get("matched"))
            up = bool(card.get("up"))
            hovered = self._hover == ("cell", i) and st.get("can_click") and not matched and not up
            if matched:
                p.setPen(QPen(QColor(52, 211, 153, 150), 2))
                p.setBrush(QColor(6, 78, 59, 120))
                p.drawRoundedRect(rect, 14, 14)
            elif up:
                p.setPen(QPen(QColor(255, 255, 255), 2))
                p.setBrush(QColor("#F8FAFC"))
                p.drawRoundedRect(rect, 14, 14)
            else:
                g = QLinearGradient(rect.topLeft(), rect.bottomRight())
                g.setColorAt(0.0, QColor("#1E3A8A") if not hovered else QColor("#2563EB"))
                g.setColorAt(1.0, QColor("#312E81") if not hovered else QColor("#4338CA"))
                p.setPen(QPen(QColor("#93C5FD") if hovered else QColor(96, 165, 250, 150), 2))
                p.setBrush(g)
                p.drawRoundedRect(rect, 14, 14)
                f = QFont("Segoe UI", 1)
                f.setPixelSize(int(cell * 0.34))
                f.setBold(True)
                p.setFont(f)
                p.setPen(QColor(191, 219, 254, 170))
                p.drawText(rect, Qt.AlignCenter, "?")
            if up or matched:
                sym = str(card.get("sym") or "")
                col = QColor(str(card.get("color") or "#38BDF8"))
                if matched:
                    col.setAlpha(175)
                f = QFont(_GLYPH_FONT, 1)
                f.setPixelSize(int(cell * 0.48))
                f.setBold(True)
                p.setFont(f)
                p.setPen(col)
                p.drawText(rect, Qt.AlignCenter, sym)
            # small card number in the corner for voice moves ("flip 5")
            fnum = QFont("Segoe UI", 1)
            fnum.setPixelSize(max(10, int(cell * 0.14)))
            p.setFont(fnum)
            p.setPen(QColor(255, 255, 255, 110) if (up or matched) else QColor(191, 219, 254, 130))
            p.drawText(rect.adjusted(7, 4, -4, -4), Qt.AlignLeft | Qt.AlignTop, str(i + 1))

    # ---- hangman ----
    def _paint_hangman(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        g: QRectF = lay["gallows"]
        info: QRectF = lay["hang_info"]
        stage = int(st.get("stage", 0) or 0)
        over = bool(st.get("over"))
        p.setPen(QPen(PANEL_BORDER, 1.5))
        p.setBrush(PANEL)
        p.drawRoundedRect(g, 18, 18)
        # gallows geometry
        gx = g.left() + g.width() * 0.5
        base_y = g.bottom() - g.height() * 0.12
        top_y = g.top() + g.height() * 0.10
        pole_x = g.left() + g.width() * 0.32
        beam_x = g.left() + g.width() * 0.78
        wood = QPen(QColor("#D97706"), max(5.0, g.width() * 0.035), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(wood)
        p.drawLine(QPointF(g.left() + g.width() * 0.12, base_y), QPointF(g.right() - g.width() * 0.10, base_y))
        p.drawLine(QPointF(pole_x, base_y), QPointF(pole_x, top_y))
        p.drawLine(QPointF(pole_x - 8, top_y), QPointF(beam_x, top_y))
        p.drawLine(QPointF(pole_x, top_y + g.height() * 0.16), QPointF(beam_x, top_y))
        rope_x = beam_x - g.width() * 0.05
        rope_y = top_y
        head_r = min(g.width(), g.height()) * 0.095
        head_cy = rope_y + g.height() * 0.16 + head_r
        figure = QPen(ROSE, max(4.0, g.width() * 0.03), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        body_top = head_cy + head_r
        body_len = g.height() * 0.16
        body_bot = body_top + body_len
        if stage >= 1:
            p.setPen(QPen(QColor("#E2E8F0"), 3))
            p.drawLine(QPointF(rope_x, rope_y + 2), QPointF(rope_x, head_cy - head_r))
            p.setPen(figure)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(rope_x, head_cy), head_r, head_r)
            if stage >= 2:
                p.drawLine(QPointF(rope_x, body_top), QPointF(rope_x, body_bot))
            if stage >= 3:
                p.drawLine(QPointF(rope_x, body_top + body_len * 0.22), QPointF(rope_x - head_r * 1.6, body_top + body_len * 0.56))
            if stage >= 4:
                p.drawLine(QPointF(rope_x, body_top + body_len * 0.22), QPointF(rope_x + head_r * 1.6, body_top + body_len * 0.56))
            if stage >= 5:
                p.drawLine(QPointF(rope_x, body_bot), QPointF(rope_x - head_r * 1.35, body_bot + body_len * 0.62))
            if stage >= 6:
                p.drawLine(QPointF(rope_x, body_bot), QPointF(rope_x + head_r * 1.35, body_bot + body_len * 0.62))
        if over:
            res = st.get("result")
            p.setPen(GREEN if res == "saved" else ROSE)
            f = QFont("Segoe UI", 1)
            f.setPixelSize(15)
            f.setBold(True)
            p.setFont(f)
            p.drawText(g.adjusted(8, 6, -8, -6), Qt.AlignHCenter | Qt.AlignTop,
                       "Saved!" if res == "saved" else "Hangman!")

        # right info panel
        p.setPen(QPen(PANEL_BORDER, 1.5))
        p.setBrush(PANEL)
        p.drawRoundedRect(info, 18, 18)
        fcat = QFont("Segoe UI", 1)
        fcat.setPixelSize(13)
        p.setFont(fcat)
        p.setPen(MUTED)
        p.drawText(info.adjusted(14, 10, -14, -10), Qt.AlignLeft | Qt.AlignTop, f"Hint: {st.get('category', '')}")
        pattern = str(st.get("pattern") or "")
        tokens = list(pattern.split()) if not over else list(str(st.get("word") or ""))
        # wait: when over and saved, word is revealed; on loss too. Show letters tiles
        fw = QFont("Segoe UI", 1)
        fw.setPixelSize(30)
        fw.setBold(True)
        p.setFont(fw)
        n = max(1, len(tokens))
        avail_w = info.width() - 24
        slot = min(48.0, avail_w / n)
        line_w = slot * n
        x0 = info.center().x() - line_w / 2
        wy = info.top() + info.height() * 0.47
        for i, tok in enumerate(tokens):
            cx = x0 + slot * (i + 0.5)
            if tok != "_":
                p.setPen(SKY if not over else (GREEN if st.get("result") == "saved" else AMBER))
                p.drawText(QRectF(cx - slot / 2, wy - 24, slot, 40), Qt.AlignCenter, tok)
            else:
                p.setPen(QPen(QColor(148, 163, 184, 160), 3, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(cx - slot * 0.32, wy + 12), QPointF(cx + slot * 0.32, wy + 12))
        # lives + wrong letters
        lives = max(0, int(st.get("max_wrong", 6)) - int(st.get("wrong_count", stage)))
        maxw = int(st.get("max_wrong", 6))
        ly = info.bottom() - 58
        p.setPen(Qt.NoPen)
        for i in range(maxw):
            col = ROSE if i < lives else QColor(71, 85, 105, 110)
            p.setBrush(col)
            p.drawEllipse(QPointF(info.left() + 22 + i * 22, ly), 7, 7)
        fsmall = QFont("Segoe UI", 1)
        fsmall.setPixelSize(13)
        p.setFont(fsmall)
        p.setPen(MUTED)
        wrong = st.get("wrong") or []
        p.drawText(info.adjusted(14, 0, -14, -12), Qt.AlignLeft | Qt.AlignBottom,
                   f"Lives: {lives}/{maxw}   Wrong: {', '.join(wrong) if wrong else '—'}")

        # keyboard: every key, used ones dimmed (green = correct, red = wrong)
        fk = QFont("Segoe UI", 1)
        used_good = set(st.get("guessed") or [])
        used_bad = set(ch for ch in (st.get("wrong") or []) if len(str(ch)) == 1)
        for rect, ch in lay.get("keys", []):
            hovered = self._hover == ("letter", ch)
            if ch in used_good:
                bg, bd, fg = QColor(6, 95, 70, 140), QColor(52, 211, 153, 160), QColor(167, 243, 208)
            elif ch in used_bad:
                bg, bd, fg = QColor(127, 29, 29, 110), QColor(248, 113, 113, 120), QColor(254, 202, 202, 150)
            else:
                bg = QColor("#1E3A5F") if hovered else QColor("#17233D")
                bd = QColor("#93C5FD") if hovered else QColor(148, 163, 184, 90)
                fg = TEXT
            p.setPen(QPen(bd, 1.3))
            p.setBrush(bg)
            p.drawRoundedRect(rect, 8, 8)
            fk.setPixelSize(int(rect.height() * 0.48))
            fk.setBold(True)
            p.setFont(fk)
            p.setPen(fg)
            p.drawText(rect, Qt.AlignCenter, ch)

    # ---- rock-paper-scissors ----
    def _paint_rps(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        c = lay["content"]
        colors = {"rock": ORANGE, "paper": SKY, "scissors": PURPLE}
        # last round
        pc, dc = st.get("player_choice"), st.get("deep_choice")
        fbig = QFont("Segoe UI", 1)
        fbig.setPixelSize(24)
        fbig.setBold(True)
        p.setFont(fbig)
        if pc and dc:
            p.setPen(TEXT)
            p.drawText(QRectF(c.left(), lay["vs_y"] - 46, c.width() * 0.44, 40), Qt.AlignRight | Qt.AlignVCenter,
                       f"You: {str(pc).capitalize()}")
            p.setPen(MUTED)
            fvs = QFont("Segoe UI", 1)
            fvs.setPixelSize(16)
            fvs.setBold(True)
            p.setFont(fvs)
            p.drawText(QRectF(c.center().x() - 30, lay["vs_y"] - 46, 60, 40), Qt.AlignCenter, "VS")
            p.setFont(fbig)
            p.setPen(TEXT)
            p.drawText(QRectF(c.center().x() + 30, lay["vs_y"] - 46, c.width() * 0.44, 40), Qt.AlignLeft | Qt.AlignVCenter,
                       f"Deep: {str(dc).capitalize()}")
        else:
            p.setPen(MUTED)
            f = QFont("Segoe UI", 1)
            f.setPixelSize(16)
            p.setFont(f)
            p.drawText(QRectF(c.left(), lay["vs_y"] - 40, c.width(), 34), Qt.AlignCenter,
                       "Pick your move — Deep picks at the same moment.")
        over = bool(st.get("over"))
        for rect, choice in lay["cards"]:
            col = colors[choice]
            hovered = self._hover == ("choice", choice) and not over
            fill = QColor(col)
            fill.setAlpha(105 if hovered else (38 if not over else 22))
            p.setPen(QPen(QColor(255, 255, 255) if hovered else col, 2.5))
            p.setBrush(fill)
            p.drawRoundedRect(rect, 22, 22)
            # icon
            icx, icy = rect.center().x(), rect.top() + rect.height() * 0.40
            isz = min(rect.width(), rect.height()) * 0.24
            icon_col = QColor(255, 255, 255) if over else col.lighter(125)
            if choice == "rock":
                g = QRadialGradient(QPointF(icx - isz * 0.3, icy - isz * 0.3), isz * 1.8)
                g.setColorAt(0, icon_col.lighter(140))
                g.setColorAt(1, icon_col.darker(135))
                p.setPen(Qt.NoPen)
                p.setBrush(g)
                path = QPainterPath()
                pts = []
                for k in range(10):
                    a = 2 * math.pi * k / 10
                    rr = isz * (0.86 if k % 2 == 0 else 0.94)
                    pts.append(QPointF(icx + rr * math.cos(a), icy + rr * math.sin(a) * 0.9))
                path.addPolygon(QPolygonF(pts))
                path.closeSubpath()
                p.drawPath(path)
            elif choice == "paper":
                p.setPen(Qt.NoPen)
                p.setBrush(icon_col)
                p.drawRoundedRect(QRectF(icx - isz * 0.72, icy - isz * 0.95, isz * 1.44, isz * 1.9), 8, 8)
                p.setPen(QPen(QColor(15, 23, 42, 150), 3, Qt.SolidLine, Qt.RoundCap))
                for k in range(3):
                    yy = icy - isz * 0.38 + k * isz * 0.42
                    p.drawLine(QPointF(icx - isz * 0.42, yy), QPointF(icx + isz * 0.42, yy))
            else:
                p.setPen(QPen(icon_col, max(5.0, isz * 0.28), Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(icx - isz * 0.72, icy - isz * 0.75), QPointF(icx + isz * 0.62, icy + isz * 0.72))
                p.drawLine(QPointF(icx + isz * 0.72, icy - isz * 0.75), QPointF(icx - isz * 0.62, icy + isz * 0.72))
                p.setBrush(QColor(15, 23, 42, 200))
                p.setPen(QPen(icon_col, 3))
                p.drawEllipse(QPointF(icx - isz * 0.62, icy + isz * 0.72), isz * 0.26, isz * 0.26)
                p.drawEllipse(QPointF(icx + isz * 0.62, icy + isz * 0.72), isz * 0.26, isz * 0.26)
            fl = QFont("Segoe UI", 1)
            fl.setPixelSize(19)
            fl.setBold(True)
            p.setFont(fl)
            p.setPen(TEXT if not over else MUTED)
            p.drawText(QRectF(rect.left(), rect.bottom() - 58, rect.width(), 40), Qt.AlignCenter, str(choice).capitalize())

    # ---- guess the number ----
    def _paint_guess(self, p: QPainter, st: dict) -> None:
        lay = self._layout(st)
        c = lay["content"]
        mode = st.get("mode", "think")
        over = bool(st.get("over"))
        has_buttons = bool(lay.get("buttons"))
        card_h = (c.bottom() - 62 - c.top()) if has_buttons else c.height()
        card = QRectF(c.left(), c.top(), c.width(), card_h)
        p.setPen(QPen(PANEL_BORDER, 1.5))
        p.setBrush(PANEL)
        p.drawRoundedRect(card, 24, 24)
        f = QFont("Segoe UI", 1)
        f.setBold(True)
        if mode == "think":
            p.setFont(f)
            f.setPixelSize(18)
            p.setPen(MUTED)
            p.drawText(QRectF(card.left() + 20, card.top() + 22, card.width() - 40, 28), Qt.AlignCenter,
                       "I'm thinking of a number")
            f.setPixelSize(72)
            p.setPen(SKY)
            p.setFont(f)
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.28, card.width(), 110), Qt.AlignCenter,
                       str(st.get("secret_display") or "?"))
            f.setPixelSize(20)
            p.setPen(TEXT)
            p.setFont(f)
            rng = st.get("range") or [st.get("lo"), st.get("hi")]
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.56, card.width(), 34), Qt.AlignCenter,
                       f"from {st.get('lo')} to {st.get('hi')}")
            f.setPixelSize(15)
            p.setPen(MUTED)
            p.setFont(f)
            extra = f"Attempts: {st.get('attempts', 0)}"
            if st.get("attempts"):
                extra += f"   ·   Still possible: {rng[0]} to {rng[1]}"
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.70, card.width(), 30), Qt.AlignCenter, extra)
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.80, card.width(), 30), Qt.AlignCenter,
                       "Say a number like 42")
        else:
            p.setFont(f)
            f.setPixelSize(18)
            p.setPen(MUTED)
            p.drawText(QRectF(card.left() + 20, card.top() + 22, card.width() - 40, 28), Qt.AlignCenter,
                       "I'm guessing your number")
            f.setPixelSize(22)
            p.setPen(TEXT)
            p.setFont(f)
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.18, card.width(), 34), Qt.AlignCenter,
                       "Is it")
            f.setPixelSize(118)
            p.setPen(AMBER if not over else GREEN)
            p.setFont(f)
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.26, card.width(), 140), Qt.AlignCenter,
                       str(st.get("current") if st.get("current") is not None else "?"))
            f.setPixelSize(16)
            p.setPen(MUTED)
            p.setFont(f)
            rng = st.get("range") or [st.get("lo"), st.get("hi")]
            p.drawText(QRectF(card.left(), card.top() + card.height() * 0.55, card.width(), 28), Qt.AlignCenter,
                       f"Possible range: {rng[0]} to {rng[1]}")
        if over:
            winner = st.get("winner")
            msg = {"you": "You got it!", "deep": "I got it!"}.get(winner, "Round over")
            fb = QFont("Segoe UI", 1)
            fb.setPixelSize(20)
            fb.setBold(True)
            p.setFont(fb)
            p.setPen(AMBER)
            p.drawText(card, Qt.AlignCenter, msg)
        # buttons
        for val, (rect, label) in (lay.get("buttons") or {}).items():
            hovered = self._hover == ("choice", val)
            base = {"lower": ROSE, "correct": GREEN, "higher": SKY}[val]
            p.setPen(QPen(base.lighter(125) if hovered else base, 2.2))
            col = QColor(base)
            col.setAlpha(95 if hovered else 38)
            p.setBrush(col)
            p.drawRoundedRect(rect, 16, 16)
            fb = QFont("Segoe UI", 1)
            fb.setPixelSize(16)
            fb.setBold(True)
            p.setFont(fb)
            p.setPen(TEXT)
            p.drawText(rect, Qt.AlignCenter, label)
