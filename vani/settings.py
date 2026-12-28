"""Deep's Settings window (tray menu → Settings…). Saves to .env and restarts Deep: no reinstall needed."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QGridLayout, QGroupBox, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout)

from .config import ROOT, save_setting
from .gemini import VOICES
from .language import REPLY_LANGUAGE_OPTIONS, normalize_reply_language
from .providers import PROVIDERS, provider_key, provider_model, resolve_pid
from . import features as _features
from . import i18n as _i18n

STARTUP = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Deep.lnk"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name) or default


SETTINGS_EVENT = r"Local\VaniShowSettings"


def signal_open_settings() -> bool:
    """Ask the running tray app's main thread to open its Settings dialog (safe from any thread)."""
    try:
        import win32event
        h = win32event.OpenEvent(win32event.EVENT_MODIFY_STATE, False, SETTINGS_EVENT)
        if not h:
            return False
        try:
            win32event.SetEvent(h)
        finally:
            win32event.CloseHandle(h)
        return True
    except Exception as e:
        print(f"[settings] could not signal the Settings window: {e}")
        return False


def _set_startup(on: bool) -> None:
    if on and not STARTUP.exists():
        pyw = Path(sys.executable).with_name("pythonw.exe")
        icon = ROOT / "assets" / "vani.ico"
        ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{STARTUP}');$s.TargetPath='{pyw}';"
              f"$s.Arguments='-m vani';$s.WorkingDirectory='{ROOT}';$s.IconLocation='{icon}';$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000)
    elif not on and STARTUP.exists():
        STARTUP.unlink()


class _Key(QLineEdit):
    """API key box: never shows the saved key; leave empty to keep it."""

    def __init__(self, saved: str):
        super().__init__()
        self.setEchoMode(QLineEdit.Password)
        self.setPlaceholderText(f"saved (…{saved[-4:]}) – paste a new key to replace" if saved else "paste your key")


class SettingsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(_i18n.t("window_title"))
        self.setWindowFlag(Qt.WindowStaysOnTopHint)
        self.setMinimumWidth(560)
        from PySide6.QtWidgets import QScrollArea, QWidget
        frame = QVBoxLayout(self)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.NoFrame)
        content = QWidget()
        area.setWidget(content)
        frame.addWidget(area)
        self.resize(max(660, self.screen().availableGeometry().width() // 3), min(780, self.screen().availableGeometry().height() - 85))
        lay = QVBoxLayout(content)

        # --- AI: main provider + API keys/models for every provider (automatic fallback chain)
        ai = QGroupBox(_i18n.t("ai_title"))
        outer = QVBoxLayout(ai)
        self.provider = QComboBox()
        for p in PROVIDERS:
            self.provider.addItem(p.name, p.id)
        cur_provider = resolve_pid(_env("VANI_PROVIDER")) or "opencode"
        self.provider.setCurrentIndex(max(0, self.provider.findData(cur_provider)))
        head = QFormLayout()
        head.addRow("Main AI (tried first)", self.provider)
        outer.addLayout(head)
        grid = QGridLayout()
        grid.addWidget(QLabel("<b>Provider</b>"), 0, 0)
        grid.addWidget(QLabel("<b>API key</b>"), 0, 1)
        grid.addWidget(QLabel("<b>Model</b>"), 0, 2)
        self.provider_keys: dict[str, _Key] = {}
        self.provider_models: dict[str, QComboBox] = {}
        for row, p in enumerate(PROVIDERS, start=1):
            saved = provider_key(p, _env)
            key = _Key(saved)
            key.setMinimumWidth(180)
            key.setPlaceholderText(f"saved (…{saved[-4:]}) – paste new to replace" if saved else "not set – paste key")
            model = QComboBox()
            model.setEditable(True)
            model.addItems(list(p.model_options) or [p.default_model])
            cur_model = provider_model(p, _env)
            if cur_model and model.findText(cur_model) < 0:
                model.insertItem(0, cur_model)
            model.setCurrentText(cur_model or p.default_model)
            model.setMinimumWidth(220)
            if p.id == "opencode":
                model.setEditable(False)
                model.clear()
                model.addItem("V4.1 Flash 1214 • everyday", "deepseek-v4.1-flash")
                model.addItem("V4 Pro • complex tasks", "deepseek-v4-pro")
                model.setCurrentIndex(max(0, model.findData(cur_model or "deepseek-v4.1-flash")))
            if p.id == "gemini":
                model.setToolTip("gemini-3.5-flash-lite: fastest (about 1 s a step). gemini-3.8-flash: smarter.")
            if p.id == "sensenova":
                key.setToolTip(p.note)
                model.setToolTip("sensenova-6.9-flash: stronger multimodal agent. sensenova-6.8-flash-lite: lighter, "
                                 "faster, and draws from the separate free Flash-Lite pool first.")
            self.provider_keys[p.id] = key
            self.provider_models[p.id] = model
            label = QLabel(p.name)
            label.setToolTip(p.note or p.name)
            grid.addWidget(label, row, 0)
            grid.addWidget(key, row, 1)
            grid.addWidget(model, row, 2)
        outer.addLayout(grid)
        # aliases kept for older code and tests
        self.opencode_key = self.provider_keys["opencode"]
        self.gemini_key = self.provider_keys["gemini"]
        self.openai_key = self.provider_keys["openai"]
        self.code_model = self.provider_models["opencode"]
        self.gemini_model = self.provider_models["gemini"]
        self.openai_model = self.provider_models["openai"]
        extra = QFormLayout()
        self.custom_base = QLineEdit(_env("VANI_BASE_URL"))
        self.custom_base.setPlaceholderText("optional custom endpoint for the OpenAI row, e.g. https://api.deepseek.com/v1")
        self.fallback_on = QCheckBox("Automatically try the next configured provider if one fails")
        self.fallback_on.setChecked((_env("VANI_FALLBACK", "true") or "true").lower() not in ("0", "false", "no", "off"))
        self.fallback_order = QLineEdit(_env("VANI_FALLBACK_ORDER"))
        self.fallback_order.setPlaceholderText("optional priority, e.g. sensenova, opencode, gemini")
        extra.addRow("Custom base URL", self.custom_base)
        extra.addRow("Fallback", self.fallback_on)
        extra.addRow("Fallback order", self.fallback_order)
        # 0.22.2 AI mode shortcut: two explicit options — Option 1 free chain, Option 2 only DeepSeek V4.1
        from . import aimode as _aimode
        self.ai_preset = QComboBox()
        self.ai_preset.setToolTip(
            "Option 1: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys.\n"
            "Option 2: only DeepSeek V4.1 via OpenCode (paid quality, no fallback).")
        self.ai_preset_info = QLabel("")
        self.ai_preset_info.setWordWrap(True)
        self.ai_preset_info.setStyleSheet("color: gray; font-size: 11px")
        extra.addRow("AI mode shortcut", self.ai_preset)
        extra.addRow("", self.ai_preset_info)
        outer.addLayout(extra)
        self._preset_guard = False
        self._fill_preset_combo(_aimode.preset())
        self.ai_preset.currentIndexChanged.connect(self._on_preset_changed)
        self.provider.currentIndexChanged.connect(self._sync_preset_from_form)
        self.fallback_on.toggled.connect(self._sync_preset_from_form)
        self.fallback_order.textChanged.connect(self._sync_preset_from_form)
        self.provider_models["opencode"].currentIndexChanged.connect(self._sync_preset_from_form)
        self._update_preset_info()
        hint = QLabel("Keys are saved locally in .env. Every provider that has a key joins the automatic fallback chain "
                      "after the Main AI, in the order above (or Fallback order first). Edit a model field to use another model name.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray; font-size: 11px")
        outer.addWidget(hint)
        lay.addWidget(ai)

        # --- Features: every optional capability has its own on/off switch (saved to .env)
        feats = QGroupBox(_i18n.t("features_title"))
        fv = QVBoxLayout(feats)
        self.feature_checks: dict = {}
        from . import trust as _trust
        self.pause_check = QCheckBox("Pause Deep — stop starting new AI tasks (emergency switch)")
        self.pause_check.setChecked(_trust.paused())
        self.pause_check.setToolTip("Persists until unchecked. Voice/typed local info still works; new AI tasks wait.")
        fv.addWidget(self.pause_check)
        for group, items in _features.groups():
            glabel = QLabel(f"<b>{_i18n.group_label(group)}</b>")
            glabel.setStyleSheet("margin-top: 6px")
            fv.addWidget(glabel)
            gg = QGridLayout()
            for i, feat in enumerate(items):
                cb = QCheckBox(feat.label)
                cb.setChecked(_features.on(feat.id))
                cb.setToolTip(feat.help or feat.label)
                cb.setStyleSheet("QCheckBox { font-size: 12px; }")
                self.feature_checks[feat.id] = cb
                gg.addWidget(cb, i // 2, i % 2)
            fv.addLayout(gg)
        lang_row = QFormLayout()
        self.ui_lang = QComboBox()
        for label, code in _i18n.LANGS:
            self.ui_lang.addItem(label, code)
        self.ui_lang.setCurrentIndex(max(0, self.ui_lang.findData(_i18n.norm_lang(_env("VANI_UI_LANG", "en")))))
        lang_row.addRow(_i18n.t("language"), self.ui_lang)
        fv.addLayout(lang_row)
        fhint = QLabel(_i18n.t("features_hint"))
        fhint.setWordWrap(True)
        fhint.setStyleSheet("color: gray; font-size: 11px")
        fv.addWidget(fhint)
        lay.addWidget(feats)

        # --- Listening
        ls = QGroupBox("Listening")
        f = QFormLayout(ls)
        self.listen = QComboBox()
        self.listen.addItem("Gemini Live – fastest, any language (Hindi, English, Bhojpuri…)", "gemini")
        self.listen.addItem("Gemini fast (hybrid) – local wake word + streaming Gemini transcription, replies by the agent", "hybrid")
        self.listen.addItem("Whisper on this PC – offline, slower on CPU", "local")
        # 0.50.0: three modes: gemini = live conversation, hybrid = streaming cloud transcription + agent replies,
        # local = fully local Whisper. VANI_TALK=false + VANI_LISTEN=gemini is the hybrid combination.
        _cur_listen = "local" if (_env("VANI_LISTEN") in ("local", "whisper") or not _env("GEMINI_API_KEY")) else (
            "gemini" if str(_env("VANI_TALK", "true")).strip().lower() in ("1", "true", "yes", "on") else "hybrid")
        self.listen.setCurrentIndex(max(0, self.listen.findData(_cur_listen)))
        self.wake_model = QComboBox()
        self.wake_model.addItem("Tiny – fastest local wake detector (recommended)", "tiny")
        self.wake_model.addItem("Base – a little more accurate", "base")
        self.wake_model.addItem("Same as speech model", "same")
        wi = self.wake_model.findData(_env("VANI_WAKE_MODEL", "tiny"))
        self.wake_model.setCurrentIndex(max(wi, 0))
        self.followup = QDoubleSpinBox()
        self.followup.setRange(0, 60)
        self.followup.setSuffix(" s")
        self.followup.setValue(float(_env("VANI_FOLLOWUP", "10")))
        self.mic_device = QComboBox()
        self.mic_device.addItem("System default microphone", "")
        try:
            import sounddevice as sd
            seen = set()
            for d in sd.query_devices():
                if d.get("max_input_channels", 0) > 0:
                    nm = (d.get("name") or "").strip()
                    if nm and nm not in seen:
                        seen.add(nm)
                        self.mic_device.addItem(nm[:70], nm)
        except Exception:
            pass
        mi = self.mic_device.findData(_env("VANI_MIC_DEVICE"))
        self.mic_device.setCurrentIndex(mi if mi >= 0 else 0)
        self.mic_device.setToolTip("The microphone Deep listens with. If your headset or mic is not the system default, pick it here.")
        self.mic_sensitivity = QComboBox()
        self.mic_sensitivity.addItem("High – picks up soft speech (recommended)", "high")
        self.mic_sensitivity.addItem("Normal", "normal")
        self.mic_sensitivity.addItem("Low – noisy room", "low")
        si = self.mic_sensitivity.findData((_env("VANI_MIC_SENSITIVITY", "high") or "high").lower())
        self.mic_sensitivity.setCurrentIndex(si if si >= 0 else 0)
        self.mic_sensitivity.setToolTip("How loud speech must be before Deep listens to it. High also catches quiet voices.")
        f.addRow("Listen with", self.listen)
        f.addRow("Microphone", self.mic_device)
        f.addRow("Mic sensitivity", self.mic_sensitivity)
        f.addRow("Wake detector (Ambient Voice)", self.wake_model)
        f.addRow("Follow-up without “Hey Deep”", self.followup)
        lay.addWidget(ls)

        # --- Live partner (Skydive-style): custom instructions, live screen view, action speed, typing bar key
        lp = QGroupBox("Live partner (Skydive-style)")
        f = QFormLayout(lp)
        self.custom_instructions = QPlainTextEdit()
        self.custom_instructions.setPlaceholderText("Standing rules and preferences, e.g. Use Apple Mail for email. Keep answers short.")
        self.custom_instructions.setPlainText((_env("VANI_CUSTOM_INSTRUCTIONS") or "").replace("\\n", "\n"))
        self.custom_instructions.setFixedHeight(76)
        self.custom_instructions.setToolTip("Given to the voice model and every background agent as standing instructions.")
        self.reply_language = QComboBox()
        for label, code in REPLY_LANGUAGE_OPTIONS:
            self.reply_language.addItem(label, code)
        rl = normalize_reply_language(_env("VANI_REPLY_LANGUAGE", "auto"))
        self.reply_language.setCurrentIndex(max(0, self.reply_language.findData(rl)))
        self.reply_language.setToolTip("Language Deep replies in (voice conversation and background agents). "
                                       "Auto matches your language; Hinglish always replies in short Roman Hindi + "
                                       "English.")
        self.orb_visible = QCheckBox("Show floating orb + on-screen answers")
        self.orb_visible.setChecked((_env("VANI_ORB_VISIBLE", "true") or "true").lower() in ("1", "true", "yes", "on"))
        self.orb_visible.setToolTip("Hide the floating orb when you don't want it on screen; voice, dictation and "
                                    "tray still work, and tasks needing your Yes/No still show their prompt. "
                                    "Toggle live with the tray menu or the orb shortcut.")
        self.startup_greeting = QCheckBox("Greet Deepanshu when Deep finishes loading")
        self.startup_greeting.setChecked((_env("VANI_STARTUP_GREETING", "true") or "true").lower() in ("1", "true", "yes", "on"))
        self.startup_greeting.setToolTip("Shows and speaks: 'Hello Deepanshu, how are you? I'm created by you. "
                                         "What kind of help do you need today?' once when Deep starts.")
        self.greeting_speak = QCheckBox("Speak the startup greeting aloud (even if replies are silent)")
        self.greeting_speak.setChecked((_env("VANI_GREETING_SPEAK", "true") or "true").lower() in ("1", "true", "yes", "on"))
        self.live_screen = QCheckBox("Show Deep live screen frames while the voice conversation is awake")
        self.live_screen.setChecked((_env("VANI_LIVE_SCREEN", "true") or "true").lower() in ("1", "true", "yes", "on"))
        self.live_screen.setToolTip("Small frames, kept in memory only and never saved. Unchanged frames are skipped "
                                    "and streaming pauses after 45 s idle to save Live tokens. Turn off for privacy.")
        self.action_speed = QComboBox()
        self.action_speed.addItem("Deliberate — slower, easier to follow", "deliberate")
        self.action_speed.addItem("Balanced (recommended)", "balanced")
        self.action_speed.addItem("Fast", "fast")
        spd_i = self.action_speed.findData((_env("VANI_ACTION_SPEED", "balanced") or "balanced").lower())
        self.action_speed.setCurrentIndex(spd_i if spd_i >= 0 else 1)
        self.action_speed.setToolTip("How fast Deep moves the mouse and pastes text. Independent of the AI model speed.")
        self.ultra = QComboBox()
        self.ultra.addItem("Auto — strong model for hard tasks when set", "auto")
        self.ultra.addItem("On — deep brain first for complex tasks", "on")
        self.ultra.addItem("Off — never auto-escalate", "off")
        self.ultra.setCurrentIndex(max(0, self.ultra.findData((_env("VANI_ULTRA", "auto") or "auto").lower())))
        self.ultra.setToolTip("Deep Ultra: complex/computer-use tasks can try a stronger model first. Auto keeps the "
                              "normal behaviour; On also starts the smart brain on complex tasks; Off disables escalation.")
        self.strong_model = QLineEdit(_env("VANI_STRONG_MODEL"))
        self.strong_model.setPlaceholderText("e.g. deepseek-v4-pro (same provider) — optional")
        self.strong_model.setToolTip("VANI_STRONG_MODEL: stronger model id available on the same provider as the main AI. "
                                     "Used first for complex tasks (fallback: active model).")
        self.type_hotkey = QLineEdit(_env("VANI_TYPE_HOTKEY", "ctrl+alt+t"))
        self.type_hotkey.setPlaceholderText("ctrl+alt+t")
        self.type_hotkey.setToolTip("Global shortcut that opens the floating typing bar (type to Deep, even mid voice chat).")
        self.quit_hotkey = QLineEdit(_env("VANI_QUIT_HOTKEY", "ctrl+alt+9"))
        self.quit_hotkey.setPlaceholderText("ctrl+alt+9")
        self.quit_hotkey.setToolTip("Global shortcut that completely quits Deep (mic, orb, hotkeys and background "
                                    "services stop; the supervisor does not restart it).")
        self.orb_hotkey = QLineEdit(_env("VANI_ORB_HOTKEY", "ctrl+alt+h"))
        self.orb_hotkey.setPlaceholderText("ctrl+alt+h")
        self.orb_hotkey.setToolTip("Global shortcut that shows/hides Deep's floating orb while Deep keeps running.")
        self.dashboard_hotkey = QLineEdit(_env("VANI_DASHBOARD_HOTKEY", "ctrl+alt+d"))
        self.dashboard_hotkey.setPlaceholderText("ctrl+alt+d")
        self.dashboard_hotkey.setToolTip("Global shortcut that opens the Deep dashboard (settings, features, phone link, "
                                         "routines, memory, everything) in your browser.")
        self.appshot_hotkey = QLineEdit(_env("VANI_APPSHOT_HOTKEY", "ctrl+alt+s"))
        self.appshot_hotkey.setPlaceholderText("ctrl+alt+s")
        self.appshot_hotkey.setToolTip("Global shortcut that shares the current window with Deep: local OCR reads "
                                       "what is visible and attaches it to the live conversation as an Appshot.")
        self.daily_budget = QDoubleSpinBox()
        self.daily_budget.setRange(0.0, 500.0)
        self.daily_budget.setDecimals(2)
        self.daily_budget.setSingleStep(0.5)
        self.daily_budget.setPrefix("$ ")
        self.daily_budget.setSuffix(" / day")
        self.daily_budget.setSpecialValueText("No limit")
        try:
            self.daily_budget.setValue(float(_env("VANI_DAILY_BUDGET", "3") or 0))
        except ValueError:
            self.daily_budget.setValue(3.0)
        self.daily_budget.setToolTip("Most Deep may spend per day on voice + AI tasks. Set to $0 (No limit) to remove "
                                     "the daily limit; mid-day you can type 'increase daily budget by 2' or "
                                     "'remove all budget' in the Ctrl+Alt+T bar.")
        self.hourly_budget = QDoubleSpinBox()
        self.hourly_budget.setRange(0.0, 200.0)
        self.hourly_budget.setDecimals(2)
        self.hourly_budget.setSingleStep(0.25)
        self.hourly_budget.setPrefix("$ ")
        self.hourly_budget.setSuffix(" / hour")
        self.hourly_budget.setSpecialValueText("No limit")
        try:
            self.hourly_budget.setValue(float(_env("VANI_HOURLY_BUDGET", "1") or 0))
        except ValueError:
            self.hourly_budget.setValue(1.0)
        self.hourly_budget.setToolTip("Most Deep may spend in any rolling hour. Set to $0 (No limit) to remove the "
                                      "hourly limit.")
        f.addRow("Custom instructions", self.custom_instructions)
        f.addRow("Reply language", self.reply_language)
        f.addRow(self.orb_visible)
        f.addRow("Show / hide orb shortcut", self.orb_hotkey)
        f.addRow("Open dashboard shortcut", self.dashboard_hotkey)
        f.addRow("Share this window shortcut (Appshot)", self.appshot_hotkey)
        f.addRow(self.startup_greeting)
        f.addRow(self.greeting_speak)
        f.addRow(self.live_screen)
        f.addRow("Action speed (mouse / paste)", self.action_speed)
        f.addRow("Deep Ultra (strong brain for hard tasks)", self.ultra)
        f.addRow("Strong model (same provider, optional)", self.strong_model)
        f.addRow("Type-to-Deep shortcut", self.type_hotkey)
        f.addRow("Quit Deep shortcut", self.quit_hotkey)
        f.addRow("Daily budget (voice + tasks)", self.daily_budget)
        f.addRow("Hourly budget", self.hourly_budget)
        lay.addWidget(lp)

        # --- Voice
        vo = QGroupBox("Deep's voice")
        f = QFormLayout(vo)
        self.speak = QCheckBox("Speak replies out loud (otherwise replies are shown as text)")
        self.speak.setChecked(_env("VANI_SPEAK", "false").lower() in ("1", "true", "yes", "on"))
        from . import natural_voice
        self.voice_engine = QComboBox()
        for key, label in natural_voice.ENGINES.items():
            self.voice_engine.addItem(label, key)
        self.voice_engine.setCurrentIndex(max(0, self.voice_engine.findData(_env("VANI_VOICE", "gemini"))))
        self.voice_profile = QComboBox()
        for key, profile in natural_voice.PROFILES.items():
            self.voice_profile.addItem(profile.label, key)
        self.voice_profile.setCurrentIndex(max(0, self.voice_profile.findData(_env("VANI_NATURAL_VOICE", natural_voice.DEFAULT))))
        self.voice_profile.activated.connect(lambda _: self.voice_engine.setCurrentIndex(self.voice_engine.findData("natural")))
        self.voice = QComboBox()
        for name, (g, character) in VOICES.items():
            self.voice.addItem(f"{name} – {g}, {character}", name)
        i = self.voice.findData(_env("GEMINI_VOICE", "Kore"))
        self.voice.setCurrentIndex(max(i, 0))
        self.style = QLineEdit(_env("VANI_VOICE_STYLE"))
        self.style.setPlaceholderText("e.g. Speak warmly with a friendly Indian English accent")
        f.addRow(self.speak)
        self.fast_voice = QCheckBox("Fast local speech · language-specific voices and early answers")
        self.fast_voice.setChecked(_env("VANI_FAST_VOICE", "false").lower() in ("1", "true", "on", "yes"))
        f.addRow("Reply voice engine", self.voice_engine)
        f.addRow(self.fast_voice)
        f.addRow("Natural voice", self.voice_profile)
        f.addRow(QLabel("Use Hybrid or Local. First download ~170 MB for Fast or 121 MB for Standard."))
        f.addRow("Gemini voice", self.voice)
        f.addRow("Gemini tone / accent", self.style)
        lay.addWidget(vo)

        # --- Chrome & Windows
        ch = QGroupBox("Chrome and Windows")
        f = QFormLayout(ch)
        self.profile = QComboBox()
        self.profile.setEditable(True)
        self.profile.addItem("(the Chrome window I'm using)", "")
        try:
            from .chrome_profiles import list_profiles
            for p in list_profiles():
                self.profile.addItem(f"{p.email or p.name}  ({p.name})", p.email or p.name)
        except Exception:
            pass
        i = self.profile.findData(_env("VANI_CHROME_PROFILE"))
        if i >= 0:
            self.profile.setCurrentIndex(i)
        elif _env("VANI_CHROME_PROFILE"):
            self.profile.setCurrentText(_env("VANI_CHROME_PROFILE"))
        self.startup = QCheckBox("Start Deep when Windows starts")
        self.startup.setChecked(STARTUP.exists())
        f.addRow("Default Chrome profile", self.profile)
        f.addRow(self.startup)
        lay.addWidget(ch)

        note = QLabel(_i18n.t("saved", path=str(ROOT / '.env')))
        note.setStyleSheet("color: gray; font-size: 11px")
        lay.addWidget(note)
        btns = QDialogButtonBox()
        btns.addButton(_i18n.t("save"), QDialogButtonBox.AcceptRole)
        btns.addButton(_i18n.t("cancel"), QDialogButtonBox.RejectRole)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        frame.addWidget(btns)

    def _fill_preset_combo(self, current: str) -> None:
        from . import aimode as _aimode
        items = [("Option 1 — Free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys", "chain"),
                 ("Option 2 — Only DeepSeek V4.1 via OpenCode (paid quality, no fallback)", "deepseek")]
        if current not in ("chain", "deepseek"):
            items.append(("Custom chain (manual settings below)", "custom"))
        self.ai_preset.blockSignals(True)
        self.ai_preset.clear()
        for label, key in items:
            self.ai_preset.addItem(label, key)
        self.ai_preset.setCurrentIndex(max(0, self.ai_preset.findData(current)))
        self.ai_preset.blockSignals(False)

    def _form_preset(self) -> str:
        from . import aimode as _aimode
        vals = {"VANI_PROVIDER": self.provider.currentData() or "",
                "VANI_FALLBACK": "true" if self.fallback_on.isChecked() else "false",
                "VANI_FALLBACK_ORDER": self.fallback_order.text().strip(),
                "OPENCODE_MODEL": self.provider_models["opencode"].currentData() or ""}
        return _aimode.preset(lambda k, d=None: vals.get(k, d))

    def _update_preset_info(self) -> None:
        key = self.ai_preset.currentData()
        if key == "chain":
            self.ai_preset_info.setText(
                "Option 1: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys (Groq, OpenRouter, Gemini…). "
                "OpenCode row DeepSeek V4.1 (deepseek-v4.1-flash) par set hota hai.")
        elif key == "deepseek":
            self.ai_preset_info.setText(
                "Option 2: sirf OpenCode DeepSeek V4.1 (deepseek-v4.1-flash) — free fallback chain band. "
                "Pay only OpenCode, no SenseNova/NVIDIA/Groq calls.")
        else:
            self.ai_preset_info.setText(
                "Custom chain — neeche Main AI / Auto fallback manually set hai. Shortcut se Option 1 ya Option 2 choose karo.")

    def _on_preset_changed(self, index: int) -> None:
        from . import aimode as _aimode
        key = self.ai_preset.itemData(index)
        if key not in ("chain", "deepseek"):
            self._update_preset_info()
            return
        pr = _aimode.PRESETS[key]
        self._preset_guard = True
        try:
            idx = self.provider.findData(pr["provider"])
            self.provider.setCurrentIndex(idx if idx >= 0 else 0)
            self.fallback_on.setChecked(bool(pr["fallback"]))
            if pr.get("fallback_order") is not None:
                self.fallback_order.setText(pr["fallback_order"])
            combo = self.provider_models["opencode"]
            mi = combo.findData(pr["opencode_model"])
            if mi >= 0:
                combo.setCurrentIndex(mi)
        finally:
            self._preset_guard = False
        self._update_preset_info()

    def _sync_preset_from_form(self, *_args) -> None:
        if getattr(self, "_preset_guard", False) or not hasattr(self, "ai_preset"):
            return
        cur = self._form_preset()
        if self.ai_preset.currentData() != cur:
            self._fill_preset_combo(cur)
        self._update_preset_info()

    def accept(self):
        any_key = any(k.text().strip() for k in self.provider_keys.values()) or any(provider_key(p, _env) for p in PROVIDERS)
        if not any_key:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(self, "Deep AI", "Paste at least one API key (Main AI or a fallback provider) to use AI features.")
            self.provider_keys[self.provider.currentData()].setFocus()
            return
        super().accept()

    def save(self) -> None:
        for p in PROVIDERS:
            text = self.provider_keys[p.id].text().strip()
            if text:
                save_setting(p.key_envs[0], text)
            model = self.provider_models[p.id]
            if p.id == "opencode":
                value = model.currentData() or "deepseek-v4.1-flash"
            else:
                value = model.currentText().strip() or p.default_model
            save_setting(p.model_env, value)
        save_setting("VANI_PROVIDER", self.provider.currentData() or "opencode")
        save_setting("VANI_BASE_URL", self.custom_base.text().strip())
        save_setting("VANI_FALLBACK", "true" if self.fallback_on.isChecked() else "false")
        save_setting("VANI_FALLBACK_ORDER", self.fallback_order.text().strip())
        for fid, cb in self.feature_checks.items():
            save_setting(_features.BY_ID[fid].env, "true" if cb.isChecked() else "false")
        save_setting("VANI_UI_LANG", self.ui_lang.currentData() or "en")
        from . import trust as _trust
        if self.pause_check.isChecked():
            _trust.pause("settings")
        else:
            _trust.resume()
        _listen = self.listen.currentData()
        save_setting("VANI_LISTEN", "local" if _listen == "local" else "gemini")
        save_setting("VANI_MIC_DEVICE", self.mic_device.currentData() or "")
        save_setting("VANI_MIC_SENSITIVITY", self.mic_sensitivity.currentData() or "high")
        save_setting("VANI_WAKE_MODEL", self.wake_model.currentData())
        save_setting("VANI_TALK", "true" if _listen == "gemini" else "false")
        ci = self.custom_instructions.toPlainText().strip().replace("\r\n", "\n").replace("\n", "\\n")
        save_setting("VANI_CUSTOM_INSTRUCTIONS", ci)
        save_setting("VANI_REPLY_LANGUAGE", self.reply_language.currentData() or "auto")
        save_setting("VANI_ORB_VISIBLE", "true" if self.orb_visible.isChecked() else "false")
        save_setting("VANI_ORB_HOTKEY", self.orb_hotkey.text().strip() or "ctrl+alt+h")
        save_setting("VANI_DASHBOARD_HOTKEY", self.dashboard_hotkey.text().strip() or "ctrl+alt+d")
        save_setting("VANI_APPSHOT_HOTKEY", self.appshot_hotkey.text().strip() or "ctrl+alt+s")
        save_setting("VANI_STARTUP_GREETING", "true" if self.startup_greeting.isChecked() else "false")
        save_setting("VANI_GREETING_SPEAK", "true" if self.greeting_speak.isChecked() else "false")
        save_setting("VANI_LIVE_SCREEN", "true" if self.live_screen.isChecked() else "false")
        save_setting("VANI_ACTION_SPEED", self.action_speed.currentData() or "balanced")
        save_setting("VANI_ULTRA", self.ultra.currentData() or "auto")
        save_setting("VANI_STRONG_MODEL", self.strong_model.text().strip())
        save_setting("VANI_TYPE_HOTKEY", self.type_hotkey.text().strip() or "ctrl+alt+t")
        save_setting("VANI_QUIT_HOTKEY", self.quit_hotkey.text().strip() or "ctrl+alt+9")
        save_setting("VANI_DAILY_BUDGET", f"{self.daily_budget.value():g}")
        save_setting("VANI_HOURLY_BUDGET", f"{self.hourly_budget.value():g}")
        save_setting("VANI_FOLLOWUP", f"{self.followup.value():g}")
        save_setting("VANI_SPEAK", "true" if self.speak.isChecked() else "false")
        save_setting("VANI_FAST_VOICE", "true" if self.fast_voice.isChecked() else "false")
        save_setting("VANI_VOICE", self.voice_engine.currentData())
        save_setting("VANI_NATURAL_VOICE", self.voice_profile.currentData())
        save_setting("GEMINI_VOICE", self.voice.currentData())
        save_setting("VANI_VOICE_STYLE", self.style.text().strip())
        prof = self.profile.currentData() if self.profile.currentIndex() >= 0 and \
            self.profile.currentText() == self.profile.itemText(self.profile.currentIndex()) else self.profile.currentText()
        save_setting("VANI_CHROME_PROFILE", (prof or "").strip())
        _set_startup(self.startup.isChecked())


def restart_vani() -> None:
    """Start a fresh Deep (it reads the new settings) and let this one quit."""
    if os.environ.get("VANI_SUPERVISED"):
        return  # the supervisor starts her again by itself
    pyw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pyw if pyw.exists() else sys.executable)
    subprocess.Popen([exe, "-m", "vani", "--wait-for-previous"], cwd=str(ROOT), creationflags=0x08000000)
