"""Skydive-style floating command bar: type to Deep from any app, even in the middle of a voice session.

Opens with the type hotkey (Ctrl+Alt+T by default) or tray → "Type to Deep". Enter sends; Esc hides. When the
Live voice conversation is awake the text steers it directly (same session as speaking); when it is asleep the
text starts a normal typed task.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLineEdit, QPushButton, QWidget


class CommandBar(QWidget):
    submitted = Signal(str)
    voice_requested = Signal()
    plan_requested = Signal(str)
    stop_requested = Signal()

    def __init__(self, width: int = 660):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setWindowTitle("Deep — type")
        self._base_w = width
        self.setFixedHeight(56)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 9, 10, 9)
        lay.setSpacing(8)
        self.edit = QLineEdit(self)
        self.edit.setPlaceholderText("Talk or type to Deep…   (Enter to send · Esc to close)")
        self.edit.setStyleSheet(
            "QLineEdit { background: transparent; border: none; color: #F8FAFC; font-size: 15px; "
            "font-family: 'Segoe UI'; selection-background-color: #2563EB; }")
        self.edit.returnPressed.connect(self.submit)
        self.send_btn = QPushButton("Send", self)
        self.send_btn.setCursor(Qt.PointingHandCursor)
        self.send_btn.setFixedHeight(34)
        self.send_btn.setStyleSheet(
            "QPushButton { background: #2563EB; color: white; border: none; border-radius: 12px; "
            "padding: 0 16px; font: 600 13px 'Segoe UI'; } QPushButton:hover { background: #3B82F6; }")
        self.send_btn.clicked.connect(self.submit)
        lay.addWidget(self.edit, 1)
        self.voice_btn = self.control("Voice", "Listen for a command", self.listen)
        self.plan_btn = self.control("Long task", "Review an editable plan on this PC", self.plan)
        lay.addWidget(self.send_btn)
        self.stop_btn = self.control("Stop", "Stop all running tasks", self.stop, "#ffa4ad")
        self.hide()

    def control(self, text, tip, callback, color="#c8d5ee"):
        button = QPushButton(text, self)
        button.setToolTip(tip)
        button.setCursor(Qt.PointingHandCursor)
        button.setStyleSheet("QPushButton {border:0; background:#1b283d; border-radius:10px; padding:8px 11px; "
                             f"color:{color}; font:600 13px 'Segoe UI';" + "} QPushButton:hover{background:#31425b}")
        button.clicked.connect(callback)
        self.layout().addWidget(button)
        return button

    def listen(self):
        self.hide_bar()
        self.voice_requested.emit()

    def plan(self):
        text = self.edit.text().strip()
        self.edit.clear()
        self.hide_bar()
        self.plan_requested.emit(text)

    def stop(self):
        self.hide_bar()
        self.stop_requested.emit()

    def open_bar(self, prefill: str = "") -> None:
        scr = QApplication.primaryScreen()
        avail = scr.availableGeometry() if scr is not None else None
        w = self._base_w
        if avail is not None:
            w = min(w, max(360, avail.width() - 40))
        self.setFixedWidth(w)
        if avail is not None:
            x = avail.center().x() - w // 2
            y = avail.top() + min(104, max(70, int(avail.height() * 0.09)))
            self.move(max(avail.left() + 8, x), y)
        self.edit.setText(prefill or "")
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()

    def hide_bar(self) -> None:
        self.hide()

    def submit(self) -> None:
        text = self.edit.text().strip()
        if not text:
            self.hide_bar()
            return
        self.edit.clear()
        self.hide_bar()
        self.submitted.emit(text)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key_Escape:
            self.hide_bar()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = self.rect().adjusted(1, 1, -1, -1)
        p.setPen(QPen(QColor(255, 255, 255, 45), 1.2))
        p.setBrush(QColor(15, 23, 42, 242))
        p.drawRoundedRect(r, 20, 20)
        # small accent dot on the left
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#38BDF8"))
        p.drawEllipse(10, self.height() // 2 - 3, 6, 6)
        p.end()
