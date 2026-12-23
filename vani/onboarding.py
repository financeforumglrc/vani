"""First-run onboarding wizard: AI keys (any providers) -> Chrome Bridge check -> microphone test.

Shown once on a PC with no AI key configured (or with VANI_ONBOARDING_FORCE=true), only when Settings →
Features → First-run onboarding wizard is on. Finishing saves entered API keys to .env and sets
VANI_ONBOARDED=true. Everything can be skipped and changed later in Settings.
"""
from __future__ import annotations

import os
import socket

from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from . import features, i18n
from .config import save_setting
from .providers import PROVIDERS, provider_key, resolve_pid
from .settings import _Key

FLAG = "VANI_ONBOARDED"


def is_onboarded(env=None) -> bool:
    get = env if callable(env) else (env or os.environ).get
    return str(get(FLAG) or "").strip().lower() in ("1", "true", "yes", "on")


def needs_onboarding(cfg=None, env=None) -> bool:
    get = env if callable(env) else (env or os.environ).get
    if not features.on("onboarding", env=get):
        return False
    if is_onboarded(env):
        return False
    forced = str(get("VANI_ONBOARDING_FORCE") or "").strip().lower() in ("1", "true", "yes", "on")
    if cfg is not None and getattr(cfg, "api_key", ""):
        return forced
    return True


def _probe_bridge(port: int = 47821) -> tuple[bool, str]:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
            return True, f"Chrome Bridge is listening on port {port}."
    except Exception:
        return False, (f"Chrome Bridge is not connected on port {port}. Start the Deep tray app and keep Chrome open "
                       "with the Deep Bridge extension enabled; you can continue and fix it later.")


def _record_mic(seconds: float = 1.5) -> tuple[bool, str]:
    try:
        import numpy as np
        import sounddevice as sd
        devs = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
        if not devs:
            return False, "No microphone input device was found."
        rate = 16000
        rec = sd.rec(int(seconds * rate), samplerate=rate, channels=1, dtype="float32")
        sd.wait()
        peak = float(np.max(np.abs(rec))) if rec.size else 0.0
        if peak < 0.002:
            return False, "I heard silence. Check the Windows microphone privacy setting / mute button and try again."
        return True, f"Microphone works — heard sound (level {peak:.2f})."
    except Exception as e:
        return False, f"Microphone test failed: {type(e).__name__}: {str(e)[:120]}"


class OnboardingDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(i18n.t("welcome_title"))
        self.setMinimumWidth(560)
        self.resize(640, min(580, max(360, self.screen().availableGeometry().height() - 100)))
        self.bridge_ok: bool | None = None
        self.mic_ok: bool | None = None
        root = QVBoxLayout(self)
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # ---- page 0: welcome + language ----
        p0 = QWidget()
        v0 = QVBoxLayout(p0)
        self.welcome_title = QLabel("<h2>" + i18n.t("welcome_title") + "</h2>")
        self.welcome_body = QLabel(i18n.t("welcome_body"))
        self.welcome_body.setWordWrap(True)
        v0.addWidget(self.welcome_title)
        v0.addWidget(self.welcome_body)
        v0.addWidget(QLabel(i18n.t("language")))
        self.lang = QComboBox()
        for label, code in i18n.LANGS:
            self.lang.addItem(label, code)
        self.lang.setCurrentIndex(max(0, self.lang.findData(i18n.norm_lang(os.environ.get("VANI_UI_LANG", "en")))))
        self.lang.currentIndexChanged.connect(self._relabel)
        v0.addWidget(self.lang)
        v0.addStretch(1)
        self.stack.addWidget(p0)

        # ---- page 1: AI keys ----
        p1 = QWidget()
        v1 = QVBoxLayout(p1)
        self.keys_title = QLabel(i18n.t("keys_title"))
        v1.addWidget(self.keys_title)
        top = QFormLayout()
        self.provider = QComboBox()
        for p in PROVIDERS:
            self.provider.addItem(p.name, p.id)
        cur = resolve_pid(os.environ.get("VANI_PROVIDER")) or next(
            (p.id for p in PROVIDERS if provider_key(p, os.environ.get)), "opencode")
        self.provider.setCurrentIndex(max(0, self.provider.findData(cur)))
        top.addRow("Main AI (tried first)", self.provider)
        v1.addLayout(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        grid_w = QWidget()
        grid = QGridLayout(grid_w)
        grid.addWidget(QLabel("<b>Provider</b>"), 0, 0)
        grid.addWidget(QLabel("<b>API key</b>"), 0, 1)
        self.keys: dict[str, QLineEdit] = {}
        for r, p in enumerate(PROVIDERS, 1):
            saved = provider_key(p, os.environ.get)
            k = _Key(saved)
            k.setMinimumWidth(220)
            self.keys[p.id] = k
            lbl = QLabel(p.name)
            lbl.setToolTip(p.note or p.name)
            grid.addWidget(lbl, r, 0)
            grid.addWidget(k, r, 1)
        grid.setColumnStretch(1, 1)
        scroll.setWidget(grid_w)
        v1.addWidget(scroll, 1)
        self.stack.addWidget(p1)

        # ---- page 2: Chrome Bridge ----
        p2 = QWidget()
        v2 = QVBoxLayout(p2)
        self.bridge_title = QLabel("<h3>" + i18n.t("bridge_title") + "</h3>")
        self.bridge_body = QLabel(i18n.t("bridge_body"))
        self.bridge_body.setWordWrap(True)
        self.bridge_status = QLabel("Not checked yet.")
        self.bridge_status.setWordWrap(True)
        self.bridge_btn = QPushButton("Check Chrome Bridge")
        self.bridge_btn.clicked.connect(self._check_bridge)
        v2.addWidget(self.bridge_title)
        v2.addWidget(self.bridge_body)
        v2.addWidget(self.bridge_btn)
        v2.addWidget(self.bridge_status)
        v2.addStretch(1)
        self.stack.addWidget(p2)

        # ---- page 3: microphone ----
        p3 = QWidget()
        v3 = QVBoxLayout(p3)
        self.mic_title = QLabel("<h3>" + i18n.t("mic_title") + "</h3>")
        self.mic_body = QLabel(i18n.t("mic_body"))
        self.mic_body.setWordWrap(True)
        self.mic_status = QLabel("Not tested yet.")
        self.mic_status.setWordWrap(True)
        self.mic_btn = QPushButton("Test microphone (1.5 s)")
        self.mic_btn.clicked.connect(self._check_mic)
        v3.addWidget(self.mic_title)
        v3.addWidget(self.mic_body)
        v3.addWidget(self.mic_btn)
        v3.addWidget(self.mic_status)
        v3.addStretch(1)
        self.stack.addWidget(p3)

        # ---- nav ----
        nav = QHBoxLayout()
        self.back_btn = QPushButton(i18n.t("back"))
        self.next_btn = QPushButton(i18n.t("next"))
        self.skip_btn = QPushButton(i18n.t("skip"))
        self.back_btn.clicked.connect(self._back)
        self.next_btn.clicked.connect(self._next)
        self.skip_btn.clicked.connect(self._finish)
        nav.addWidget(self.skip_btn)
        nav.addStretch(1)
        nav.addWidget(self.back_btn)
        nav.addWidget(self.next_btn)
        root.addLayout(nav)
        self._update_nav()

    def _relabel(self):
        code = self.lang.currentData()
        self.setWindowTitle(i18n.t("welcome_title", code))
        self.back_btn.setText(i18n.t("back", code))
        self.skip_btn.setText(i18n.t("skip", code))
        self._update_nav()

    def _update_nav(self):
        i = self.stack.currentIndex()
        last = i == self.stack.count() - 1
        self.back_btn.setVisible(i > 0)
        self.next_btn.setText(i18n.t("finish") if last else i18n.t("next"))
        self.skip_btn.setVisible(not last)

    def _back(self):
        if self.stack.currentIndex() > 0:
            self.stack.setCurrentIndex(self.stack.currentIndex() - 1)
            self._update_nav()

    def _next(self):
        if self.stack.currentIndex() >= self.stack.count() - 1:
            return self._finish()
        self.stack.setCurrentIndex(self.stack.currentIndex() + 1)
        self._update_nav()

    def _finish(self):
        self.save()
        self.accept()

    def _check_bridge(self):
        try:
            port = int(os.environ.get("VANI_BRIDGE_PORT", "47821"))
        except ValueError:
            port = 47821
        ok, msg = _probe_bridge(port)
        self.bridge_ok = ok
        self.bridge_status.setText(("✔ " if ok else "• ") + msg)

    def _check_mic(self):
        self.mic_status.setText("Listening…")
        QApplication.processEvents()
        ok, msg = _record_mic()
        self.mic_ok = ok
        self.mic_status.setText(("✔ " if ok else "• ") + msg)

    def save(self) -> None:
        for p in PROVIDERS:
            w = self.keys.get(p.id)
            if w is not None and w.text().strip():
                save_setting(p.key_envs[0], w.text().strip())
        save_setting("VANI_PROVIDER", self.provider.currentData())
        save_setting("VANI_UI_LANG", self.lang.currentData() or "en")
        save_setting(FLAG, "true")


def maybe_run(cfg) -> bool:
    """Show the wizard when needed. Returns True when it was shown and finished."""
    if not needs_onboarding(cfg):
        return False
    dlg = OnboardingDialog()
    if dlg.exec():
        dlg.save()
        return True
    return False
