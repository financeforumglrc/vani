"""Full-window plan review. Only this widget can submit a reviewed snapshot."""
from __future__ import annotations

import threading
import uuid

from PySide6.QtCore import QEvent, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from . import longtask as lt

_STYLE = """
QWidget { background:#0b101c; color:#eef2ff; font: 14px 'Segoe UI'; }
QLabel, QCheckBox { background:transparent; }
QLabel#title {font-size:25px; font-weight:700; letter-spacing:-0.6px;}
QLabel#section {font-size:16px; font-weight:650;}
QLabel#small {font-size:12px; color:#a7b5ce;}
QLabel#dim {color:#a7b5ce;}
QLabel#status {background:#182a35; color:#66e2cb; font-weight:600; border-radius:12px; padding:5px 14px;}
QLabel#num {font-weight:bold; font-size:12px; border-radius:8px; background:#2e3158; color:#c7bfff; padding:5px;}
QFrame#card {border:1px solid #304057; border-radius:14px; background:#141e30;}
QFrame#card[stage="Running"] {border:2px solid #a398ff; background:#201f40;}
QFrame#card[stage="Done"],QFrame#card[stage="Reviewed"] {border:1px solid #2cbfa6;}
QFrame#card[stage="Check"],QFrame#card[stage="Failed"] {border:1px solid #ffab76;}
QPlainTextEdit, QComboBox {color:#e3eaff; background:#101929; border:1px solid #36455d; border-radius:9px; padding:7px; selection-background-color:#5858ae;}
QPlainTextEdit#step {color:#d1dcee; background:transparent; border:1px solid transparent; padding:2px; font-size:13px;}
QPlainTextEdit:focus, QPlainTextEdit#step:focus {border:1px solid #938aff;}
QPushButton {font-weight:600; border:1px solid #34435f; border-radius:9px; background:#19243a; padding:8px 16px;}
QPushButton:hover {background:#253655; border-color:#8b88f3;}
QPushButton:checked {background:#302f56; border-color:#a99bff;}
QPushButton#go {background:#aca6ff; color:#100d2b; border:0; padding:11px 25px; font-size:15px;}
QPushButton#go:hover {background:#c5bfff;}
QPushButton#stop {background:#522736; border-color:#974054; color:#ffd0d9;}
QPushButton:disabled, QPushButton#go:disabled {background:#1a2335;color:#77849b;}
QScrollArea {border:0;}
QScrollBar:vertical {width:7px; background:transparent;}
QScrollBar::handle:vertical {background:#465472; border-radius:3px; min-height:14px;}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0;}
"""


def label(text, style="dim"):
    w = QLabel(text)
    w.setTextFormat(Qt.TextFormat.PlainText)
    w.setObjectName(style)
    return w


class Flow(QWidget):
    def __init__(self):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(12)
        self.nodes, self.fields, self.states = [], [], []
        for col in range(7):
            if col % 2:
                grid.setColumnMinimumWidth(col, 16)
            else:
                grid.setColumnStretch(col, 1)
        for i, (row, col) in enumerate(((1, 0), (0, 2), (2, 2), (1, 4), (1, 6))):
            node = QFrame()
            node.setObjectName("card")
            box = QVBoxLayout(node)
            box.setContentsMargins(11, 10, 11, 9)
            box.setSpacing(5)
            line = QHBoxLayout()
            line.setSpacing(7)
            line.addWidget(label(f"0{i + 1}", "num"))
            line.addWidget(label(lt.ROLES[i], "section"))
            line.addStretch()
            state = label("", "small")
            line.addWidget(state)
            box.addLayout(line)
            field = QPlainTextEdit()
            field.setObjectName("step")
            field.setAccessibleName(f"Step {i + 1} — {lt.ROLES[i]}")
            field.setTabChangesFocus(True)
            field.setMinimumHeight(68)
            field.setPlaceholderText(("Set the goal", "Find evidence", "Design a solution",
                                      "Create the result", "Check the work")[i])
            box.addWidget(field)
            grid.addWidget(node, row, col, 2, 1)
            self.nodes.append(node)
            self.fields.append(field)
            self.states.append(state)
        self.setMinimumHeight(252)
        for row in range(4):
            grid.setRowStretch(row, 1)

    def mark(self, i, state):
        self.states[i].setText(state)
        w = self.nodes[i]
        w.setProperty("stage", state)
        w.style().unpolish(w)
        w.style().polish(w)
        w.update()
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, j in ((0, 1), (0, 2), (1, 3), (2, 3), (3, 4)):
            a, b = self.nodes[i].geometry(), self.nodes[j].geometry()
            u = QPointF(a.right(), a.center().y())
            v = QPointF(b.left() - 3, b.center().y())
            color = "#42c5ac" if self.states[i].text() == "Done" else "#756db7"
            p.setPen(QPen(QColor(color), 2))
            path = QPainterPath(u)
            path.cubicTo(u + QPointF(22, 0), v - QPointF(22, 0), v)
            p.drawPath(path)
            for dy in (-4, 4):
                p.drawLine(v, v + QPointF(-6, dy))
        p.end()


class PlanWindow(QWidget):
    refined = Signal(object)

    def __init__(self, worker):
        super().__init__()
        self.worker = worker
        self.setWindowTitle("Deep  ·  Long task")
        self.setStyleSheet(_STYLE)
        self.tid = self.pending = self.generation = None
        self.revision = 0
        self.automatic = True
        self.updating = False
        self.results = [""] * 5
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 18, 28, 18)
        root.setSpacing(13)
        header = QHBoxLayout()
        header.addWidget(label("Deep   /   Long task", "title"))
        header.addSpacing(14)
        self.badge = label("Draft", "status")
        header.addWidget(self.badge)
        header.addStretch()
        self.fresh = QPushButton("New plan")
        self.fresh.clicked.connect(lambda: self.begin(""))
        header.addWidget(self.fresh)
        root.addLayout(header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setMinimumWidth(950)
        scroll.setWidget(body)
        root.addWidget(scroll, 1)
        content = QVBoxLayout(body)
        content.setContentsMargins(0, 0, 10, 0)
        content.setSpacing(10)
        controls = QHBoxLayout()
        controls.addWidget(label("Task brief", "section"))
        controls.addStretch()
        self.pc = QCheckBox("Allow Deep PC tools at step 4")
        controls.addWidget(self.pc)
        controls.addSpacing(20)
        controls.addWidget(label("Team provider"))
        self.provider = QComboBox()
        for key, name in lt.ENGINES.items():
            self.provider.addItem(name, key)
        self.provider.setMinimumWidth(154)
        controls.addWidget(self.provider)
        content.addLayout(controls)
        self.goal = QPlainTextEdit()
        self.goal.setAccessibleName("Task brief")
        self.goal.setPlaceholderText("Speak or type your task here. Include the outcome, constraints and format.")
        self.goal.setFixedHeight(76)
        self.goal.setTabChangesFocus(True)
        content.addWidget(self.goal)
        row = QHBoxLayout()
        row.addWidget(label("Execution plan", "section"))
        self.flow_hint = label("", "small")
        row.addWidget(self.flow_hint)
        row.addStretch()
        self.reset_steps = QPushButton("Rebuild locally")
        self.reset_steps.clicked.connect(self.rebuild)
        row.addWidget(self.reset_steps)
        self.improve = QPushButton("Refine with Deep")
        self.improve.setToolTip("Send the brief to the verified Deep model for a text-only plan.")
        self.improve.clicked.connect(self.refine)
        row.addWidget(self.improve)
        content.addLayout(row)
        self.flow = Flow()
        content.addWidget(self.flow, 3)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.agents = []
        for i, role in enumerate(lt.ROLES):
            button = QPushButton(role)
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, n=i: self.detail(n))
            row.addWidget(button, 1)
            self.agents.append(button)
        content.addLayout(row)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(125)
        self.output.setAccessibleName("Agent output")
        content.addWidget(self.output, 2)
        footer = QHBoxLayout()
        messages = QVBoxLayout()
        messages.setSpacing(3)
        self.note = label("")
        self.note.setWordWrap(True)
        self.usage = label("", "small")
        self.usage.setWordWrap(True)
        messages.addWidget(self.note)
        messages.addWidget(self.usage)
        footer.addLayout(messages, 1)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.cancel_or_stop)
        self.go = QPushButton("Proceed   ↵")
        self.go.setObjectName("go")
        self.go.clicked.connect(self.submit)
        footer.addWidget(self.cancel)
        footer.addWidget(self.go)
        root.addLayout(footer)
        self.goal.textChanged.connect(self.brief_changed)
        for edit in [self.goal, *self.flow.fields]:
            edit.installEventFilter(self)
            if edit is not self.goal:
                edit.textChanged.connect(self.customized)
        self.provider.currentIndexChanged.connect(self.changed)
        self.pc.toggled.connect(self.changed)
        self.refined.connect(self.refine_done)

    def eventFilter(self, obj, event):
        if (event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers()):
            if not event.isAutoRepeat():
                self.submit()
            return True
        return super().eventFilter(obj, event)

    def begin(self, goal):
        if self.tid:
            return
        self.generation = uuid.uuid4().hex
        self.badge.setText("Review")
        self.fresh.hide()
        self.output.hide()
        self.go.show()
        self.cancel.setText("Cancel")
        self.cancel.setObjectName("cancel")
        self.cancel.setStyleSheet("")
        self.pending = None
        self.results = [""] * 5
        self.editable(True)
        self.pc.setChecked(False)
        self.automatic = True
        self.goal.setPlainText(goal)
        if getattr(self.worker, "plan_token", None) is None:
            self.rebuild()
        for i, btn in enumerate(self.agents):
            self.flow.mark(i, "")
            btn.setChecked(False)
            btn.setEnabled(False)
        self.worker.close_talk("long task review")
        self.showMaximized()
        self.raise_()
        self.activateWindow()
        self.goal.setFocus()
        self.goal.moveCursor(self.goal.textCursor().MoveOperation.End)

    def editable(self, on):
        self.flow_hint.setText("   Steps 2 and 3 run in parallel." + (" Click any instruction to edit." if on else " Approved plan locked."))
        for field in [self.goal, *self.flow.fields]:
            field.setReadOnly(not on)
        for w in [self.provider, self.pc, self.reset_steps, self.improve]:
            w.setEnabled(on)

    def changed(self, *_):
        if self.updating or self.tid or not self.generation:
            return
        self.revision += 1
        self.worker.plan_token = (self.generation, self.revision)
        ready = bool(self.goal.toPlainText().strip()) and all(f.toPlainText().strip() for f in self.flow.fields)
        self.go.setEnabled(ready and not self.pending)
        self.improve.setEnabled(bool(self.goal.toPlainText().strip()) and not self.pending)
        self.note.setText("Review all five steps. Enter or say “Okay proceed now”.   Shift+Enter adds a line."
                          if ready else "Listening for your brief. You can also type here.")
        name = self.provider.currentText()
        for i, b in enumerate(self.agents):
            b.setText(lt.ROLES[i] + "  ·  " + ("Deep PC" if i == 3 and self.pc.isChecked() else name))
        self.usage.setText(("Deep PC tools run with normal permission checks. " if self.pc.isChecked()
                            else "Text output only. ") + (f"Brief and results go to {name} using your plan quota."
                            if self.provider.currentData() != "deep" else "Deep uses your verified model. Nothing runs before approval."))

    def customized(self):
        if not self.updating:
            self.automatic = False
            self.changed()

    def brief_changed(self):
        if self.automatic:
            self.rebuild()
        else:
            self.changed()
            self.note.setText("Brief changed. Review your custom steps or rebuild them before proceeding.")

    def set_steps(self, steps):
        self.updating = True
        for field, step in zip(self.flow.fields, steps):
            field.setPlainText(step)
        self.updating = False
        self.changed()

    def rebuild(self):
        self.automatic = True
        goal = self.goal.toPlainText().strip()
        self.set_steps(lt.draft(goal) if goal else [""] * 5)

    def refine(self):
        goal = self.goal.toPlainText().strip()
        if not self.generation or not goal or self.pending:
            return
        token = self.worker.plan_token
        stop = self.pending = threading.Event()
        self.go.setEnabled(False)
        self.improve.setEnabled(False)
        self.note.setText("Drafting a more specific plan with Deep… No tools are running.")

        def work():
            try:
                result = lt.refine(goal, stop)
            except lt.PlanError as e:
                result = str(e)
            except Exception:
                result = "Could not refine the plan."
            if not stop.is_set():
                self.refined.emit((token, result))
        threading.Thread(target=work, daemon=True, name="deep-refine").start()

    def refine_done(self, payload):
        token, result = payload
        if not self.generation or self.generation != token[0]:
            return
        self.pending = None
        current = token == self.worker.plan_token
        self.changed()
        if not current:
            self.note.setText("Your edits were kept. Refine again to include them.")
        elif isinstance(result, str):
            self.note.setText(result)
        else:
            self.automatic = False
            self.set_steps(result)

    def submit(self):
        if not self.generation or self.tid or self.pending or not self.go.isEnabled():
            return
        try:
            plan = lt.Plan(self.goal.toPlainText().strip(), tuple(f.toPlainText().strip() for f in self.flow.fields),
                           self.provider.currentData(), self.pc.isChecked())
            tid = self.worker._enqueue_agent_task(plan.goal, approved=plan)
            if not tid:
                raise lt.PlanError("Queue full. Try again when a task finishes.")
        except lt.PlanError as e:
            self.note.setText(str(e))
            return
        except Exception:
            self.note.setText("Deep could not start the task. Check your provider and PC settings.")
            return
        self.tid = tid
        self.worker.plan_token = self.generation = None
        self.editable(False)
        self.go.hide()
        self.cancel.setText("Stop task")
        self.cancel.setObjectName("stop")
        self.cancel.setStyleSheet("")
        self.badge.setText(f"Running  ·  #{tid}")
        self.note.setText("Select a team member to inspect their output. Double Esc stops all tasks.")
        self.output.show()
        self.selected = None
        for i in range(5):
            self.flow.mark(i, "Queued")

    def detail(self, i):
        self.selected = i
        for n, b in enumerate(self.agents):
            b.setChecked(i == n)
        self.output.setPlainText(self.results[i] or "Waiting for this step…")

    def cancel_or_stop(self):
        if self.tid:
            self.worker.request_stop(self.tid)
            self.note.setText("Stopping…")
        else:
            self.close()

    def closeEvent(self, event):
        if self.pending:
            self.pending.set()
            self.pending = None
        self.worker.plan_token = self.generation = None
        super().closeEvent(event)

    def handle(self, payload):
        action, *args = payload
        if action in ("append", "open"):
            if getattr(self.worker, "remote_only", False):
                return
            if action == "append" and self.generation:
                self.goal.appendPlainText(args[0])
            if not self.tid and not self.generation:
                self.begin(args[0])
            else:
                self.showMaximized()
                self.raise_()
                self.activateWindow()
            return
        if action == "cancel":
            if self.generation:
                self.close()
            return
        if action == "message":
            self.note.setText(args[0])
            return
        if action == "speech":
            text, token = args
            if not self.generation or token[0] != self.generation or not self.isActiveWindow() or self.isMinimized():
                return
            if lt.proceed(text):
                if token == self.worker.plan_token:
                    self.submit()
                else:
                    self.note.setText("Plan changed. Review it and say “Okay proceed now” again.")
            elif text.strip(" .,!?।").lower() in ("cancel", "cancel task", "cancel long task", "stop", "रद्द करो"):
                self.close()
            elif text.strip():
                self.goal.appendPlainText(text.strip())
            return
        if not self.tid or args[0] != self.tid:
            return
        if action == "phase":
            _, i, state, value = args
            self.flow.mark(i, state)
            if value:
                self.results[i] = value
                self.agents[i].setEnabled(True)
                if self.selected in (None, i):
                    self.detail(i)
            if i == 3 and state == "Running" and self.pc.isChecked() and self.isActiveWindow():
                self.showMinimized()
        elif action == "end":
            _, status, answer = args
            self.tid = None
            self.badge.setText(status.capitalize())
            self.fresh.show()
            self.cancel.setText("Close")
            self.cancel.setObjectName("cancel")
            self.cancel.setStyleSheet("")
            for i, state in enumerate(self.flow.states):
                if state.text() in ("Queued", "Running"):
                    self.flow.mark(i, "Skipped" if state.text() == "Queued" else "Stopped")
                self.agents[i].setChecked(False)
            self.note.setText("Select a team member to inspect their work. Choose New plan to start again.")
            self.usage.setText("The reviewer is a model. Confirm important results independently.")
            self.output.setPlainText(answer)
