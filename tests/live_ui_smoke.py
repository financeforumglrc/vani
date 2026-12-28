"""Offscreen UI smoke test (no visible windows): tray icon variants, overlay states and Settings dialog.

Run: .venv\\Scripts\\python.exe tests\\live_ui_smoke.py
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main() -> int:
    from PySide6.QtWidgets import QApplication
    from vani import app as app_mod
    from vani.overlay import StatusPill
    from vani.settings import SettingsDialog
    from vani.gemini import VOICES

    app = QApplication.instance() or QApplication([])
    checks = []
    for state in ("idle", "listening", "working"):
        icon = app_mod.make_icon(state)
        checks.append((f"tray icon {state} renders", not icon.pixmap(64, 64).isNull()))
    pill = StatusPill()
    pill.show_status("working", "Working…")
    pill.show_heard("open youtube")
    pill.set_level(0.7)
    pill.show_answer("Done. Opened YouTube in Chrome.")
    pill.ask("Paste 18 characters from tab 1 into tab 2?")
    pill.answered, pill.stop_clicked  # signals exist
    pill.done()
    pill.idle()
    app.processEvents()
    checks.append(("overlay pill geometry and buttons", pill.width() > 0 and pill.height() > 0))
    pill.close()

    dlg = SettingsDialog()
    dlg.show()
    app.processEvents()
    ids = [dlg.provider.itemData(i) for i in range(dlg.provider.count())]
    models = [dlg.code_model.itemData(i) for i in range(dlg.code_model.count())]
    checks.append(("settings providers", {"opencode", "gemini", "openai"} <= set(ids)))
    checks.append(("settings models", models == ["deepseek-v4.1-flash", "deepseek-v4-pro"]))
    checks.append(("six local voices", dlg.voice_profile.count() == 6 and dlg.voice_engine.findData("natural") >= 0))
    checks.append(("settings voices", dlg.voice.count() == len(VOICES)))
    checks.append(("settings listen options", dlg.listen.count() == 3
                   and [dlg.listen.itemData(i) for i in range(3)] == ["gemini", "hybrid", "local"]))
    checks.append(("settings wake detector options", [dlg.wake_model.itemData(i) for i in range(dlg.wake_model.count())]
                   == ["tiny", "base", "same"]))
    need = {"sensenova", "opencode", "cerebras", "groq", "nvidia", "openrouter", "together", "mistral", "xai", "gemini", "openai"}
    checks.append(("settings multi-provider grid", need <= set(dlg.provider_keys) and need <= set(dlg.provider_models)
                   and len(dlg.provider_keys) == 16
                   and "sensenova-6.9-flash" in [dlg.provider_models["sensenova"].itemText(i)
                                                 for i in range(dlg.provider_models["sensenova"].count())]))
    checks.append(("settings fallback controls", dlg.fallback_on.isChecked() and dlg.custom_base is not None))
    _p0 = dlg.ai_preset.currentData()
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("deepseek"))
    _opt2 = (dlg.provider.currentData() == "opencode" and not dlg.fallback_on.isChecked()
             and dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
             and "Option 2:" in dlg.ai_preset_info.text())
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("chain"))
    _opt1 = (dlg.provider.currentData() == "sensenova" and dlg.fallback_on.isChecked()
             and dlg.fallback_order.text() == "nvidia,opencode"
             and dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
             and "Option 1:" in dlg.ai_preset_info.text())
    checks.append(("settings AI mode shortcut (2 options: free chain / only DeepSeek V4.1)",
                   _p0 in ("chain", "deepseek", "custom") and _opt2 and _opt1 and dlg.ai_preset.count() >= 2))
    checks.append(("settings feature switches", len(dlg.feature_checks) == len(__import__("vani.features", fromlist=["FEATURES"]).FEATURES)
                   and dlg.feature_checks["coding_companion"].isChecked()
                   and not dlg.feature_checks["auto_continue"].isChecked()
                   and dlg.pause_check is not None and not dlg.pause_check.isChecked()))
    checks.append(("settings language picker", dlg.ui_lang.count() == 3))
    checks.append(("settings microphone controls", dlg.mic_device.count() >= 1 and dlg.mic_sensitivity.count() == 3
                   and dlg.mic_sensitivity.currentData() in ("high", "normal", "low")))
    checks.append(("settings live partner controls", dlg.custom_instructions.toPlainText() is not None
                   and dlg.live_screen.isChecked() in (True, False) and dlg.action_speed.count() == 3
                   and dlg.type_hotkey.text().strip() != "" and dlg.quit_hotkey.text().strip() == "ctrl+alt+9"
                   and dlg.reply_language.count() == 4
                   and dlg.reply_language.currentData() in ("auto", "hinglish", "hindi", "english")
                   and dlg.orb_hotkey.text().strip() != "" and isinstance(dlg.orb_visible.isChecked(), bool)))
    checks.append(("settings budget controls", dlg.daily_budget.minimum() == 0.0 and dlg.hourly_budget.minimum() == 0.0
                   and dlg.daily_budget.specialValueText() == "No limit"
                   and dlg.hourly_budget.specialValueText() == "No limit"
                   and dlg.daily_budget.suffix().strip() == "/ day"))
    dlg.close()

    from vani import quick as _quick
    from vani import onboarding as _onb
    from vani import health as _health
    from vani import conversation as _conv
    checks.append(("feature plan parsing", _quick.parse("turn off auto continue") == ("features", ("set", "auto_continue", False))))
    checks.append(("doctor quick plan", _quick.parse("deep doctor") == ("health", ("doctor", None))))
    checks.append(("dictation quick plan", _quick.parse("write this: Hello world.") == ("dictate", ("Hello world.", None))))
    checks.append(("window quick plan", _quick.parse("maximize Word") == ("window", ("maximize", "Word"))))
    checks.append(("deep settings quick plan", _quick.parse("open Deep settings") == ("deepsettings", None)))
    checks.append(("conversation dictation tools", {"type_text", "open_settings"} <= set(
        t["name"] for t in _conv.TOOLS[0]["functionDeclarations"])))
    checks.append(("conversation art/game tools", {"screen_art", "play_game", "annotate_screen"} <= set(
        t["name"] for t in _conv.TOOLS[0]["functionDeclarations"])))
    checks.append(("draw quick plan", _quick.parse("make a drawing on my screen randomly") ==
                   ("draw", ("draw", "random", "random", None))))
    checks.append(("screen write quick plan", _quick.parse("write on the screen: Pancho is a real boss") ==
                   ("draw", ("write", "Pancho is a real boss", "random", None))))
    checks.append(("play game quick plans", _quick.parse("play tic tac toe") == ("play", ("start", "tic", "")) and
                   _quick.parse("zero kata") == ("play", ("start", "tic", "")) and
                   _quick.parse("play connect four") == ("play", ("start", "connect4", ""))))
    checks.append(("guide/restyle/session quick plans",
                   _quick.parse("point to the Save button") == ("draw", ("annotate", "Save button", "arrow", None, None, None))
                   and _quick.parse("make it bigger") == ("draw", ("restyle", None, None, 1.45))
                   and _quick.parse("reset your memory") == ("session", ("reset", None, None))
                   and _quick.parse("stop watching my screen") == ("session", ("screen_off", None, None))))
    checks.append(("budget quick plans",
                   _quick.parse("show my budget") == ("budget", ("status", None, None))
                   and _quick.parse("increase daily budget by 2") == ("budget", ("add_day", 2.0, None))
                   and _quick.parse("set daily budget to 6") == ("budget", ("set_day", 6.0, None))
                   and _quick.parse("remove all budget") == ("budget", ("off", None, None))
                   and _quick.parse("remove hourly budget") == ("budget", ("off_hour", None, None))))
    checks.append(("onboarding dialog builds", _onb.OnboardingDialog is not None))
    checks.append(("doctor produces report", _health.doctor_text().startswith("Deep Doctor")))

    # 0.12.2: transparent screen-art overlay + in-app game window (offscreen)
    import random
    import time
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    from vani import gamehub as _gh, screenart as _sa
    from vani.artoverlay import ArtOverlay
    from vani.gamewindow import GameWindow

    _sa.configure(sink=None)
    _sa._RECENT_BOXES.clear()
    _art = ArtOverlay()
    _art.setAttribute(Qt.WA_DontShowOnScreen, True)
    _art.apply({"op": "show", "scene": _sa.plan_drawing("cat", rng=random.Random(1), aspect=16 / 9)})
    _art.apply({"op": "show", "scene": _sa.plan_text("Pancho is a real boss!", aspect=16 / 9)})
    for _e in _art._entries:
        _e["t0"] -= _e["draw"] + 0.4
    _img = QImage(_art.width(), _art.height(), QImage.Format_ARGB32_Premultiplied)
    _img.fill(Qt.transparent)
    _art.render(_img)
    _ink = sum(1 for y in range(0, _img.height(), 8) for x in range(0, _img.width(), 8)
               if _img.pixelColor(x, y).alpha() > 20)
    checks.append(("art overlay draws click-through", _ink > 10 and _art.testAttribute(Qt.WA_TransparentForMouseEvents)
                   and bool(_art.windowFlags() & Qt.WindowTransparentForInput)))
    # persistent notes stay after a long time; restyle + clear_last (0.13.0)
    for _e in _art._entries:
        _e["t0"] -= 5000
    _art._tick()
    checks.append(("art overlay notes persist", _art.scene_count() == 2 and _art.isVisible()))
    _art.apply({"op": "restyle", "color": "#FF0000", "background": "#0000FF", "scale": 1.5})
    _last_el = _art._entries[-1]["scene"]["elements"][0]
    checks.append(("art overlay restyle note", _last_el["color"] == "#FF0000" and _last_el.get("background") == "#0000FF"))
    _art.apply({"op": "clear_last"})
    checks.append(("art overlay clear last", _art.scene_count() == 1))
    _art.apply({"op": "clear"})
    checks.append(("art overlay clear", _art.scene_count() == 0))
    _art.apply({"op": "show", "scene": _sa.plan_annotation((0.3, 0.3, 0.2, 0.08), label="Click here", style="arrow")})
    _art._entries[-1]["t0"] -= 2.0
    _aimg = QImage(_art.width(), _art.height(), QImage.Format_ARGB32_Premultiplied)
    _aimg.fill(Qt.transparent)
    _art.render(_aimg)
    _aink = sum(1 for y in range(0, _aimg.height(), 6) for x in range(0, _aimg.width(), 6)
                if _aimg.pixelColor(x, y).alpha() > 20)
    checks.append(("art overlay annotation renders", _aink > 10))
    _art.apply({"op": "clear"})
    _art.close()

    from vani.commandbar import CommandBar
    _bar = CommandBar()
    _bar.setAttribute(Qt.WA_DontShowOnScreen, True)
    _typed = []
    _bar.submitted.connect(_typed.append)
    _bar.open_bar("hello")
    _bar.edit.setText("open calculator")
    _bar.send_btn.click()
    checks.append(("command bar submits typed text", _typed == ["open calculator"] and not _bar.isVisible()))
    _bar.close()

    _gh.HUB.reset()
    _gw = GameWindow()
    _gw.setAttribute(Qt.WA_DontShowOnScreen, True)
    _gh.HUB.configure(_gw.update_state)
    _rendered = 0
    for _g in ("tic", "connect4", "rps", "guess", "hangman", "memory"):
        _gh.HUB.start(_g, "you guess" if _g == "guess" else "", rng=random.Random(3))
        if _g == "tic":
            _gh.HUB.click("cell", 4)
        _gi = QImage(_gw.width(), _gw.height(), QImage.Format_ARGB32_Premultiplied)
        _gi.fill(Qt.black)
        _gw.render(_gi)
        _lit = sum(1 for y in range(0, _gi.height(), 12) for x in range(0, _gi.width(), 12)
                   if sum(_gi.pixelColor(x, y).getRgb()[:3]) > 120)
        if _lit > 10:
            _rendered += 1
    checks.append(("game window renders 6 games", _rendered == 6))
    _gh.HUB.start("tic", rng=random.Random(1))
    _gh.HUB.click("cell", 4)
    _tic_st = _gh.HUB.state()
    _gw.close()
    checks.append(("game click plays both moves", _tic_st["cells"][4] == "X" and _tic_st["cells"].count("O") == 1))
    _gh.HUB.start("hangman", rng=random.Random(2))
    checks.append(("game keys/click state", len(_gw._layout(_gh.HUB.state())["hits"]) == 26))
    _gh.HUB.reset()
    _gw.hide()

    # 0.12.2: hotkeys use Win32 RegisterHotKey (no low-level keyboard hook that could crash on exit)
    import time as _t
    from vani.hotkeys import HotKeyThread
    _fired = []
    _hk = HotKeyThread({"ui-smoke": ("ctrl+alt+f12", lambda: _fired.append(1))})
    _hk.start()
    _hk.ready.wait(timeout=4)
    import keyboard as _kb
    if _hk.registered:
        _t.sleep(0.15)
        _kb.send("ctrl+alt+f12")
        for _ in range(30):
            if _fired:
                break
            _t.sleep(0.05)
    _hk.stop()
    checks.append(("global hotkey registers, fires and unregisters",
                   bool(_hk.registered) and bool(_fired) and not _hk.is_alive()))

    ok = True
    for name, passed in checks:
        print(("PASS  " if passed else "FAIL  ") + name)
        ok = ok and passed
    print("UI SMOKE RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
