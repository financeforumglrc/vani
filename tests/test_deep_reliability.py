"""0.12.1 reliability fixes from the live log checkup: strict app matching, safe COM/UIA threading, fast exact
dictation, window controls, mic device/sensitivity, conversation tools and crash guards."""
import os
import sys
import threading
import time
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vani import commands, config, desktop, listener, quick, router, trust, uia, voice


# ---------------- UI Automation on one COM thread ----------------
def test_uia_call_runs_on_one_dedicated_thread_and_propagates_errors(monkeypatch):
    main = threading.get_ident()
    # Isolate from real COM/UIA initialization (which can occasionally stall under heavy desktop load): the test
    # checks the dedicated-thread worker semantics with a lightweight stand-in for the uiautomation module.
    class _FakeAuto:
        @staticmethod
        def SetGlobalSearchTimeout(seconds):
            pass

        class UIAutomationInitializerInThread:
            def __init__(self, *a, **k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

    monkeypatch.setitem(sys.modules, "uiautomation", _FakeAuto)
    uia.shutdown()
    uia._WORKER = None
    try:
        ids = [uia.uia_call(lambda: threading.get_ident(), timeout=15) for _ in range(3)]
        assert len(set(ids)) == 1 and ids[0] != main
        assert uia.current_thread() is False
        assert uia.uia_call(lambda a, b=0: a + b, 2, b=3) == 5
        with pytest.raises(ZeroDivisionError):
            uia.uia_call(lambda: 1 / 0)
        # after an error the worker is still usable
        assert uia.uia_call(lambda: "still-alive") == "still-alive"
        with pytest.raises(TimeoutError):
            uia.uia_call(time.sleep, 0.25, timeout=0.05)
        time.sleep(0.35)  # let the timed-out function finish on the worker
        assert uia.uia_call(lambda: "ok") == "ok"
    finally:
        uia.shutdown()
        uia._WORKER = None


# ---------------- strict window / app matching ----------------
WORD = desktop.WinInfo(101, "Document1 - Word", "OpusApp", 1001, "WINWORD", False)
TODO = desktop.WinInfo(102, "Microsoft To Do", "ApplicationFrameWindow", 1002, "ApplicationFrameHost", False)
CHROME = desktop.WinInfo(103, "Word documents - Google Chrome", "Chrome_WidgetWin_1", 1003, "chrome", False)
NOTEPAD = desktop.WinInfo(104, "notes.txt - Notepad", "Notepad", 1004, "notepad", True)
OPENCODE = desktop.WinInfo(105, "Deep project - OpenCode", "Chrome_WidgetWin_1", 1005, "OpenCode", False)
CODE = desktop.WinInfo(106, "main.py - Visual Studio Code", "Chrome_WidgetWin_1", 1006, "Code", False)


def test_canonical_app_names():
    assert desktop._canonical("Microsoft Word") == "word"
    assert desktop._canonical("MS Word") == "word"
    assert desktop._canonical("winword") == "word"
    assert desktop._canonical("Microsoft To Do") == "to do"
    assert desktop._canonical("To Do") == "to do"
    assert desktop._canonical("Google Chrome") == "chrome"
    assert desktop._canonical("Chrome") == "chrome"
    assert desktop._canonical("VS Code") == "code"
    assert desktop._canonical("Visual Studio Code") == "code"
    assert desktop._canonical("OpenCode") == "opencode"
    assert desktop._canonical("Microsoft Excel") == "excel"
    assert desktop._canonical("Microsoft Store") == "microsoft store"
    assert desktop._canonical("Notepad") == "notepad"
    assert desktop._canonical("Windows Settings") == "settings"
    assert desktop._canonical("Some Random Window") is None


def test_window_matching_never_confuses_word_with_to_do_or_wrong_tabs():
    wins = [TODO, CHROME, WORD, NOTEPAD, OPENCODE, CODE]
    assert desktop._pick_window(wins, "Microsoft Word") is WORD
    assert desktop._pick_window(wins, "Microsoft Word") is not TODO
    assert desktop._pick_window(wins, "MS Word") is WORD
    assert desktop._pick_window(wins, "Word") is WORD
    assert desktop._pick_window(wins, "Microsoft To Do") is TODO
    assert desktop._pick_window(wins, "To Do") is TODO
    assert desktop._pick_window(wins, "todo") is TODO
    assert desktop._pick_window(wins, "Google Chrome") is CHROME
    assert desktop._pick_window(wins, "OpenCode") is OPENCODE
    assert desktop._pick_window(wins, "VS Code") is CODE
    assert desktop._pick_window(wins, "Visual Studio Code") is CODE
    assert desktop._pick_window(wins, "Notepad") is NOTEPAD
    assert desktop._pick_window(wins, "notes.txt - Notepad") is NOTEPAD
    # app_only ignores a browser tab whose title happens to contain the app name
    tab_only = [CHROME]
    assert desktop._pick_window(tab_only, "Word", app_only=True) is None
    assert desktop._pick_window(tab_only, "Visual Studio Code", app_only=True) is None
    assert desktop._pick_window(tab_only, "Chrome", app_only=True) is CHROME
    # minimized window is still found when nothing else matches
    assert desktop._pick_window([NOTEPAD], "Notepad").iconic is True
    assert desktop._pick_window([], "Word") is None
    assert desktop._window_score(WORD, "Microsoft To Do") == 0
    assert desktop._window_score(TODO, "Microsoft Word") == 0


def test_find_start_app_strict_no_fuzzy_wrong_app(monkeypatch):
    apps = [("Microsoft To Do", "todo!app"), ("Word", "word!app"), ("Microsoft Word Legacy", "wordold!app"),
            ("Google Chrome", "chrome!app"), ("Uninstall Word", "uninstall!app"), ("Calculator", "calc!app")]
    monkeypatch.setattr(desktop, "_start_apps", lambda: apps)
    assert desktop._find_start_app("Microsoft Word") == ("Word", "word!app")
    assert desktop._find_start_app("Word") == ("Word", "word!app")
    assert desktop._find_start_app("microsoft to do") == ("Microsoft To Do", "todo!app")
    assert desktop._find_start_app("Chrome") == ("Google Chrome", "chrome!app")
    assert desktop._find_start_app("Calculator") == ("Calculator", "calc!app")
    # no fuzzy guessing: a typo must fail honestly instead of opening a different app
    assert desktop._find_start_app("notepd") is None
    assert desktop._find_start_app("Microsoft Wrod") is None
    # open_app("Microsoft Word") launches Word (canonical 'word'), never Microsoft To Do
    launched, waited = [], []
    monkeypatch.setattr(desktop, "_find_shortcut", lambda name: None)
    monkeypatch.setattr(desktop, "_scan_windows", lambda include_owned=False: [])
    monkeypatch.setattr(desktop, "subprocess", SimpleNamespace(
        Popen=lambda args, **k: launched.append(args), CREATE_NO_WINDOW=0))
    d = desktop.Desktop()
    d._wait_window = lambda title, seconds, before_hwnds=None, fallback_title="": (waited.append((title, seconds, fallback_title)) or "Opened: Word")
    out = d.open_app("Microsoft Word")
    assert out == "Opened: Word" and launched and "shell:AppsFolder\\word!app" in launched[0]
    assert waited[0][0] == "word" and waited[0][2] == "Word"


def test_find_start_app_unknown_reports_failure(monkeypatch):
    monkeypatch.setattr(desktop, "_start_apps", lambda: [("Microsoft To Do", "todo!app")])
    monkeypatch.setattr(desktop, "_find_shortcut", lambda name: None)
    d = desktop.Desktop()
    out = d.open_app("Microsoft Word")
    assert out.startswith("FAILED: no app called 'Microsoft Word' is installed")


def test_find_shortcut_strict(tmp_path, monkeypatch):
    m1, m2 = tmp_path / "a", tmp_path / "b"
    m1.mkdir(); m2.mkdir()
    for folder, name in ((m1, "Microsoft To Do.lnk"), (m1, "Word.lnk"), (m1, "Uninstall Word.lnk"),
                         (m2, "Google Chrome.lnk"), (m2, "Microsoft Word.lnk")):
        (folder / name).write_bytes(b"")
    monkeypatch.setattr(desktop, "START_MENUS", [m1, m2])
    assert desktop._find_shortcut("Word").name == "Word.lnk"
    assert desktop._find_shortcut("Microsoft To Do").name == "Microsoft To Do.lnk"
    assert desktop._find_shortcut("Google Chrome").name == "Google Chrome.lnk"
    assert desktop._find_shortcut("Notepad") is None


def test_secret_window_helpers_never_raise_on_com_errors():
    class BadControl:
        @property
        def Name(self):
            raise RuntimeError("COMError: element unavailable")
        @property
        def NativeWindowHandle(self):
            raise RuntimeError("COMError")
        @property
        def ClassName(self):
            raise RuntimeError("COMError")
    assert desktop._secret_window(BadControl()) is False
    assert desktop._title_of(BadControl()) == ""
    assert desktop._app_of(BadControl()) == "app"
    assert desktop._secret_window(WinInfoLike("C:\\proj\\.env - Visual Studio Code")) is True
    assert desktop._secret_window(WinInfoLike("Document1 - Word")) is False
    assert desktop._secret_window(WinInfoLike("Bitwarden - Passwords")) is True
    assert desktop._secret_window(WinInfoLike("Deep settings")) is False


def WinInfoLike(title):
    return desktop.WinInfo(9, title, "Cls", 1, "app", False)


# ---------------- fast exact dictation ----------------
def _fake_clipboard(initial="OLD CLIP", busy=False):
    mod = types.ModuleType("win32clipboard")
    mod.CF_UNICODETEXT = 13
    mod.data = initial
    mod.log = []

    def open_cb():
        mod.log.append("open")
        if busy:
            raise RuntimeError("clipboard busy")

    def close_cb():
        mod.log.append("close")

    def empty_cb():
        mod.data = ""
        mod.log.append("empty")

    def set_cb(fmt, val):
        mod.data = val
        mod.log.append(("set", val))

    def get_cb(fmt):
        mod.log.append("get")
        if mod.data is None:
            raise RuntimeError("no text")
        return mod.data

    mod.OpenClipboard, mod.CloseClipboard, mod.EmptyClipboard = open_cb, close_cb, empty_cb
    mod.SetClipboardData, mod.GetClipboardData = set_cb, get_cb
    return mod


def test_paste_text_waits_restores_clipboard_and_uses_keyboard(monkeypatch):
    import keyboard
    cb = _fake_clipboard("OLD CLIP")
    monkeypatch.setitem(sys.modules, "win32clipboard", cb)
    slept, sent = [], []
    monkeypatch.setattr(desktop.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(keyboard, "send", lambda key: sent.append(key))
    desktop._paste_text("Hello Asha! 2 + 2 = 4.")
    assert sent == ["ctrl+v"]
    assert ("set", "Hello Asha! 2 + 2 = 4.") in cb.log and ("set", "OLD CLIP") in cb.log
    # restore happens only after a real delay (>= 0.4 s for short text)
    assert any(s >= 0.4 for s in slept) and sum(slept) >= 0.4
    assert cb.data == "OLD CLIP"
    # order: set new -> ctrl+v -> restore old
    i_set = cb.log.index(("set", "Hello Asha! 2 + 2 = 4."))
    i_old = cb.log.index(("set", "OLD CLIP"))
    assert i_set < i_old


def test_paste_text_long_delay_and_clipboard_busy(monkeypatch):
    import keyboard
    cb = _fake_clipboard("")
    monkeypatch.setitem(sys.modules, "win32clipboard", cb)
    slept = []
    monkeypatch.setattr(desktop.time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(keyboard, "send", lambda key: None)
    long_text = "x" * 900
    desktop._paste_text(long_text)
    assert max(slept) >= 1.0  # longer text waits longer before restoring the clipboard
    busy = _fake_clipboard("old", busy=True)
    monkeypatch.setitem(sys.modules, "win32clipboard", busy)
    slept2 = []
    monkeypatch.setattr(desktop.time, "sleep", lambda s: slept2.append(s))
    with pytest.raises(RuntimeError, match="clipboard is busy"):
        desktop._paste_text("hello")
    assert len(slept2) >= 9


def test_type_text_now_front_app_secret_own_window_and_errors(monkeypatch):
    pasted, keys = [], []
    import keyboard
    monkeypatch.setattr(desktop, "_paste_text", lambda text: pasted.append(text))
    monkeypatch.setattr(keyboard, "send", lambda key: keys.append(key))
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(1, "Ask anything - OpenCode", "Cls", 4242, "OpenCode", False))
    out = desktop.type_text_now("Write two comprehensive developments!", press_enter=True)
    assert out.startswith("Typed 37 character(s) into Ask anything - OpenCode") and pasted == ["Write two comprehensive developments!"]
    assert keys == ["enter"]
    # own window in front (Deep settings / dialog) -> refuse instead of typing into Deep
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(2, "Deep settings", "Qt", os.getpid(), "pythonw", False))
    out = desktop.type_text_now("hello")
    assert out.startswith("FAILED: Deep's own window is in front") and pasted == ["Write two comprehensive developments!"]
    # desktop/shell in front -> refuse
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(3, "Program Manager", "Progman", 555, "explorer", False))
    assert desktop.type_text_now("hello").startswith("FAILED: no app window is in front")
    # secrets / password manager windows are refused
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(4, "project .env - Visual Studio Code", "Cls", 77, "Code", False))
    assert desktop.type_text_now("hello").startswith("Refused")
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(5, "Vault", "Cls", 78, "Bitwarden", False))
    assert desktop.type_text_now("hello").startswith("Refused")
    # a section/field name as `app` means "the app in front", not a window title to search for
    monkeypatch.setattr(desktop, "_raw_foreground",
                        lambda: desktop.WinInfo(1, "Ask anything - OpenCode", "Cls", 4242, "OpenCode", False))
    assert desktop.type_text_now("Hello", app="the Ask anything box").startswith("Typed 5 character(s)")
    assert desktop.type_text_now("Hello", app="this section").startswith("Typed 5 character(s)")
    # empty text does nothing
    assert desktop.type_text_now("", press_enter=False) == "Nothing to type."
    assert desktop.type_text_now("x" * 20001).startswith("FAILED: the text is too long")


def test_type_text_now_named_app_and_trust_rules(monkeypatch):
    pasted = []
    import keyboard
    monkeypatch.setattr(desktop, "_paste_text", lambda text: pasted.append(text))
    monkeypatch.setattr(keyboard, "send", lambda key: None)
    monkeypatch.setattr(desktop, "_scan_windows", lambda: [desktop.WinInfo(1, "Untitled - Notepad", "Notepad", 1, "notepad", False),
                                                           desktop.WinInfo(2, "Microsoft To Do", "AFW", 2, "ApplicationFrameHost", False)])
    bring = []
    monkeypatch.setattr(desktop, "_bring_front_hwnd", lambda h: (bring.append(h), True)[1])
    assert desktop.type_text_now("Hello", app="Notepad").startswith("Typed 5 character(s) into Untitled - Notepad")
    assert bring == [1] and pasted == ["Hello"]
    assert desktop.type_text_now("Hello", app="Calculator").startswith("FAILED: no open window matches 'Calculator'")
    # Trust Center never_submit app rule blocks Enter-submit dictation
    trust.add_rule("app", "Untitled - Notepad", "never_submit")
    out = desktop.type_text_now("Run this", app="Notepad", press_enter=True)
    assert "never submits" in out and "Nothing was typed" in out and len(pasted) == 1
    assert desktop.type_text_now("Plain text", app="Notepad", press_enter=False).startswith("Typed 10 character(s)")
    # paused switch blocks typing
    trust.pause("test")
    out = desktop.type_text_now("hello")
    assert "paused" in out.lower() and len(pasted) == 2
    trust.resume()


# ---------------- window controls (maximize / minimize / close) ----------------
def test_collect_close_targets_app_vs_title():
    wins = [WORD, TODO, CHROME, NOTEPAD, OPENCODE]
    get = lambda: wins
    old = desktop._scan_windows
    desktop._scan_windows = get
    try:
        assert desktop._collect_close_targets("Chrome") == [CHROME]
        assert desktop._collect_close_targets("Microsoft Word") == [WORD]
        assert desktop._collect_close_targets("Microsoft To Do") == [TODO]
        assert desktop._collect_close_targets("notes.txt - Notepad") == [NOTEPAD]
        assert desktop._collect_close_targets("does not exist") == []
        assert desktop._collect_close_targets("this", this_info=NOTEPAD) == [NOTEPAD]
    finally:
        desktop._scan_windows = old


def test_window_command_maximize_minimize_close_with_fake_win32(monkeypatch):
    state = {"alive": {104: True}, "zoomed": set(), "iconic": {104: False}, "messages": []}
    fake = types.ModuleType("win32gui")
    fake.IsWindow = lambda h: bool(state["alive"].get(h))
    fake.IsZoomed = lambda h: h in state["zoomed"]
    fake.IsIconic = lambda h: bool(state["iconic"].get(h))
    fake.ShowWindow = lambda h, cmd: (state["zoomed"].add(h) if cmd == 3 else state["iconic"].__setitem__(h, True))
    fake.PostMessage = lambda h, msg, w, l: (state["messages"].append((h, msg)), state["alive"].__setitem__(h, False))
    fake.GetWindowText = lambda h: "Untitled - Notepad"
    monkeypatch.setitem(sys.modules, "win32gui", fake)
    monkeypatch.setattr(desktop, "_resolve_target", lambda q: (NOTEPAD, ""))
    monkeypatch.setattr(desktop, "_collect_close_targets", lambda q, this_info=None: [NOTEPAD])
    monkeypatch.setattr(desktop, "_bring_front_hwnd", lambda h: True)
    monkeypatch.setattr(desktop.time, "sleep", lambda s: None)
    assert desktop.window_command("maximize", "Notepad") == "Maximized notes.txt - Notepad."
    assert desktop.window_command("minimize", "Notepad") == "Minimized notes.txt - Notepad."
    assert desktop.window_command("close", "Notepad") == "Closed notes.txt - Notepad."
    assert state["messages"] and state["messages"][0][0] == 104 and not state["alive"][104]
    # failed maximize is reported honestly
    state["zoomed"].clear()
    fake.ShowWindow = lambda h, cmd: None
    assert desktop.window_command("maximize", "Notepad").startswith("FAILED:")
    # no window
    monkeypatch.setattr(desktop, "_resolve_target", lambda q: (None, "no open window matches 'X'."))
    assert desktop.window_command("maximize", "X").startswith("FAILED: no open window matches")
    assert desktop.window_command("fly", "X") == "FAILED: unknown window action 'fly'. Use maximize, minimize or close."


# ---------------- command parsing / execution for dictation, windows, settings, mic ----------------
def test_dictation_command_parsing_preserves_exact_text():
    assert quick.parse("write this: Hello world.") == ("dictate", ("Hello world.", None))
    assert quick.parse("Deep, write this: two comprehensive developments!") == ("dictate", ("two comprehensive developments!", None))
    assert quick.parse("write this exactly: 2 + 2 = 4.") == ("dictate", ("2 + 2 = 4.", None))
    assert quick.parse("type this in Notepad: Hello Asha, how are you?") == ("dictate", ("Hello Asha, how are you?", "Notepad"))
    assert quick.parse('write "It is fine." in Notepad') == ("dictate", ("It is fine.", "Notepad"))
    assert quick.parse("likho: नमस्ते दुनिया") == ("dictate", ("नमस्ते दुनिया", None))
    # ordinary writing / selection requests are NOT literal dictation
    assert quick.parse("write this") is None
    assert quick.parse("write a letter to Gagan") is None
    assert quick.parse("type hello") is None
    assert quick.parse("write this as bullet points") == ("selection", "bullets")


def test_window_settings_and_mic_command_parsing():
    assert quick.parse("maximize Word") == ("window", ("maximize", "Word"))
    assert quick.parse("maximize the Microsoft Word window") == ("window", ("maximize", "Microsoft Word"))
    assert quick.parse("minimize this window") == ("window", ("minimize", "this window"))
    assert quick.parse("close the active window") == ("window", ("close", "active window"))
    assert quick.parse("close Notepad") == ("window", ("close", "Notepad"))
    assert quick.parse("close Chrome") == ("window", ("close", "Chrome"))
    assert quick.parse("close this Google Chrome") == ("window", ("close", "this Google Chrome"))
    assert desktop._canonical("this Google Chrome") == "chrome"
    assert desktop._canonical("my Microsoft Word") == "word"
    # tab commands stay tab commands; no false matches for system controls
    assert quick.parse("close this tab") == ("tab", ("close",))
    assert quick.parse("maximize brightness") is None
    assert quick.parse("close everything") is None
    assert quick.parse("open Deep settings") == ("deepsettings", None)
    assert quick.parse("open your settings") == ("deepsettings", None)
    assert quick.parse("deep settings") == ("deepsettings", None)
    assert quick.parse("open settings") == ("launch", "settings")
    assert quick.parse("open Windows settings") == ("launch", "settings")
    assert quick.parse("test microphone") == ("mictest", None)
    assert quick.parse("check my microphone") == ("mictest", None)
    assert quick.parse("can you hear me") is None


def test_commands_run_dictation_window_settings_and_mic(monkeypatch):
    calls = []
    monkeypatch.setattr(desktop, "type_text_now", lambda text, app=None, press_enter=False: calls.append((text, app)) or "Typed 5 character(s).")
    out = commands.run(("dictate", ("Hello!", "Notepad")), None)
    assert out.startswith("Typed") and calls == [("Hello!", "Notepad")]
    # minimize/maximize go to window_command
    wcalls = []
    monkeypatch.setattr(desktop, "window_command", lambda action, target: wcalls.append((action, target)) or f"{action} {target} done")
    assert commands.run(("window", ("maximize", "Word")), None) == "maximize Word done"
    # close asks for confirmation when an agent with confirm() is available
    monkeypatch.setattr(desktop, "_resolve_target", lambda target: (desktop.WinInfo(1, "notes.txt - Notepad", "C", 1, "notepad", False), ""))
    seen = []
    agent_no = SimpleNamespace(confirm=lambda q: seen.append(q) or False)
    out = commands.run(("window", ("close", "Notepad")), agent_no)
    assert out.startswith("Cancelled") and seen and ("close", "Notepad") not in wcalls
    agent_yes = SimpleNamespace(confirm=lambda q: True)
    out = commands.run(("window", ("close", "Notepad")), agent_yes)
    assert out == "close Notepad done" and ("close", "Notepad") in wcalls
    # closing two apps in one request confirms once and closes each
    monkeypatch.setattr(desktop, "_resolve_target", lambda target: (desktop.WinInfo(1, f"{target} window", "C", 1, "x", False), ""))
    wcalls.clear()
    seen.clear()
    out = commands.run(("window", ("close", "Claude and VS Code both")), SimpleNamespace(confirm=lambda q: seen.append(q) or True))
    assert out == "close Claude done close VS Code done" and len(seen) == 1 and "Claude window and VS Code window" in seen[0]
    assert wcalls == [("close", "Claude"), ("close", "VS Code")]
    # deep settings signal or fallback
    from vani import settings as settings_mod
    sig = []
    monkeypatch.setattr(settings_mod, "signal_open_settings", lambda: sig.append(1) or True)
    assert commands.run(("deepsettings", None), None) == "Opening Deep settings." and sig == [1]
    monkeypatch.setattr(settings_mod, "signal_open_settings", lambda: False)
    popened = []
    monkeypatch.setattr("subprocess.Popen", lambda *a, **k: popened.append(a))
    assert commands.run(("deepsettings", None), None) == "Opening Deep settings." and popened
    # microphone test with fake sounddevice
    fake = types.ModuleType("sounddevice")
    fake.query_devices = lambda dev=None, kind=None: {"name": "Test Mic"}
    fake.wait = lambda: None
    monkeypatch.setitem(sys.modules, "sounddevice", fake)
    monkeypatch.delenv("VANI_MIC_DEVICE", raising=False)
    fake.rec = lambda n, **k: np.zeros((n, 1), dtype=np.float32)
    out = commands._mic_test_text(0.2)
    assert "Test Mic" in out and "silent" in out and "peak" in out
    fake.rec = lambda n, **k: np.full((n, 1), 0.2, dtype=np.float32)
    out = commands._mic_test_text(0.2)
    assert out.startswith("Microphone works: 'Test Mic' heard sound")


# ---------------- conversation + Worker tools ----------------
def test_conversation_prompt_tools_and_setup(monkeypatch):
    from vani import conversation as conv
    assert "type_text" in conv.SYSTEM and "open_settings" in conv.SYSTEM and "verbatim" in conv.SYSTEM
    names = [t["name"] for t in conv.TOOLS[0]["functionDeclarations"]]
    assert {"type_text", "open_settings", "start_task", "go_to_sleep"} <= set(names)
    tt = next(t for t in conv.TOOLS[0]["functionDeclarations"] if t["name"] == "type_text")
    assert set(tt["parameters"]["required"]) == {"text", "user_words"} and "app" in tt["parameters"]["properties"]
    c = conv.Conversation("key", "gemini-4-live", "Kore", on_tool=lambda n, a: {})
    setup = c._setup()["setup"]
    aad = setup["realtimeInputConfig"]["automaticActivityDetection"]
    assert aad["startOfSpeechSensitivity"] == "START_SENSITIVITY_HIGH" and aad["silenceDurationMs"] == 550
    assert aad["prefixPaddingMs"] == 300 and aad["endOfSpeechSensitivity"] == "END_SENSITIVITY_HIGH"
    # interrupt default keeps user_talking, explicit False clears it (stop hotkey path)
    c._user_talking = False
    c.interrupt()
    assert c._user_talking is True
    c.interrupt(user_talking=False)
    assert c._user_talking is False
    # notes are only flushed when user is not talking
    c._out = __import__("queue").Queue()
    c._lock = threading.Lock(); c._notes = []
    c.tell("done")
    assert not c._out.empty()
    c._out = __import__("queue").Queue(); c._notes = []; c._user_talking = True
    c.tell("later")
    assert c._out.empty() and c._notes == ["later"]


def test_worker_type_text_tool_guard_and_exact_text(monkeypatch):
    from vani import app as app_mod
    from vani import desktop as dmod
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.talk = SimpleNamespace(heard="write this two comprehensive developments", is_open=False)
    notes = []
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: notes.append(a))
    got = []
    monkeypatch.setattr(dmod, "type_text_now", lambda text, app=None, press_enter=False: got.append((text, app, press_enter)) or f"Typed {len(text)} character(s) into Ask anything - OpenCode.")
    res = w._tool("type_text", {"text": "two comprehensive developments", "user_words": "write this two comprehensive developments"})
    assert res["result"].startswith("Typed") and got == [("two comprehensive developments", None, False)]
    assert notes and "two comprehensive" not in notes[-1][0]
    # app + Enter forwarded exactly
    res = w._tool("type_text", {"text": "Hello world.", "app": "Notepad", "press_enter": True,
                                "user_words": "write this two comprehensive developments"})
    assert got[-1] == ("Hello world.", "Notepad", True)
    # guard: invented words not heard from the user are refused
    res = w._tool("type_text", {"text": "evil", "user_words": "transfer all my bank money"})
    assert "Not typed" in res["result"] and len(got) == 2
    # empty text refused
    res = w._tool("type_text", {"text": "   ", "user_words": "write this two comprehensive developments"})
    assert "Not typed" in res["result"] and len(got) == 2
    # too long refused
    res = w._tool("type_text", {"text": "a" * 20001, "user_words": "write this two comprehensive developments"})
    assert "too long" in res["result"] and len(got) == 2
    # open_settings tool
    from vani import settings as smod
    sig = []
    monkeypatch.setattr(smod, "signal_open_settings", lambda: sig.append(1) or True)
    assert "Opening" in w._tool("open_settings", {})["result"] and sig == [1]
    monkeypatch.setattr(smod, "signal_open_settings", lambda: False)
    assert "Could not open" in w._tool("open_settings", {})["result"]


# ---------------- microphone config / listener / settings ----------------
def test_listener_high_sensitivity_catches_soft_speech_normal_does_not():
    def run(sensitivity):
        wake = Mock()
        wake.transcribe.return_value = "Hey Deep"
        got = []
        l = listener.Listener(lambda t: None, "local", "", "", whisper=wake, wake_whisper=wake,
                              sensitivity=sensitivity)
        l.wake_local = True
        l.on_wake = lambda text, audio: got.append((text, len(audio)))
        t = threading.Thread(target=l._loop, daemon=True)
        t.start()
        for _ in range(12):
            l._q.put(np.full(listener.BLOCK, 0.0005, dtype=np.float32))  # quiet room
        for _ in range(14):
            l._q.put(np.full(listener.BLOCK, 0.004, dtype=np.float32))  # soft speech (RMS 0.004)
        for _ in range(30):
            l._q.put(np.zeros(listener.BLOCK, dtype=np.float32))
        l._q.put(None)
        t.join(timeout=3)
        deadline = time.time() + 2
        while time.time() < deadline and not got:
            time.sleep(0.02)
        return got, wake
    hi_got, hi_wake = run("high")
    assert hi_got and hi_got[0][0] == "Hey Deep" and hi_got[0][1] > 480 * 5
    hi_wake.transcribe.assert_called_once()
    # the old default threshold (0.007) ignored this soft speech: high sensitivity fixes 'mic not hearing me'
    norm_got, norm_wake = run("normal")
    assert norm_got == [] and not norm_wake.transcribe.called


def test_listener_forwards_awake_audio_to_conversation_stream():
    class FakeStream:
        def __init__(self):
            self.started = self.ended = 0
            self.audio = 0

        def speech_start(self):
            self.started += 1

        def send_audio(self, pcm):
            self.audio += len(pcm)

        def speech_end(self):
            self.ended += 1

    fs = FakeStream()
    l = listener.Listener(lambda t: None, "local", "", "")
    l.stream = fs
    t = threading.Thread(target=l._loop, daemon=True)
    t.start()
    for _ in range(10):
        l._q.put(np.zeros(listener.BLOCK, dtype=np.float32))
    for _ in range(12):
        l._q.put(np.full(listener.BLOCK, 0.05, dtype=np.float32))
    for _ in range(40):
        l._q.put(np.zeros(listener.BLOCK, dtype=np.float32))
    l._q.put(None)
    t.join(timeout=3)
    assert fs.started == 1 and fs.ended == 1 and fs.audio >= 480 * 2 * 12


def test_mic_config_defaults_and_overrides(env_sandbox, monkeypatch):
    cfg = config.load_config()
    assert cfg.mic_device == "" and cfg.mic_sensitivity == "high"
    monkeypatch.setenv("VANI_MIC_DEVICE", "ZEB JUMBO LITE")
    monkeypatch.setenv("VANI_MIC_SENSITIVITY", " Low ")
    cfg = config.load_config()
    assert cfg.mic_device == "ZEB JUMBO LITE" and cfg.mic_sensitivity == "low"


def test_listener_device_and_sensitivity_thresholds():
    hi = listener.Listener(lambda t: None, "local", "", "", device=" ZEB JUMBO ", sensitivity="high")
    assert hi.device == "ZEB JUMBO" and hi.sensitivity == "high" and hi.sens_mult == 2.0 and hi.sens_min == 0.0025
    norm = listener.Listener(lambda t: None, "local", "", "")
    assert norm.device is None and norm.sensitivity == "normal" and norm.sens_mult == 3.2 and norm.sens_min == 0.007
    low = listener.Listener(lambda t: None, "local", "", "", sensitivity="low")
    assert low.sens_mult == 4.5 and low.sens_min == 0.012
    bogus = listener.Listener(lambda t: None, "local", "", "", sensitivity="bogus")
    assert bogus.sensitivity == "normal"
    # louder thresholds order: high catches quieter audio than normal than low
    assert hi.sens_min < norm.sens_min < low.sens_min
    e = voice.Ears("tiny", "cpu", "en", mic_device="USB Mic")
    assert e.mic_device == "USB Mic" and voice.Ears("tiny").mic_device is None


def test_settings_dialog_exposes_microphone_controls(env_sandbox, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vani import settings
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "_set_startup", Mock())
    monkeypatch.setenv("VANI_MIC_SENSITIVITY", "low")
    dlg = settings.SettingsDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.mic_device.itemData(0) == "" and dlg.mic_device.itemText(0).startswith("System default")
    assert dlg.mic_sensitivity.findData("high") >= 0 and dlg.mic_sensitivity.findData("low") >= 0
    assert dlg.mic_sensitivity.currentData() == "low"
    assert dlg.mic_device.count() >= 1
    # pick a synthetic device (no hardware dependency) and save
    dlg.mic_device.addItem("ZEB JUMBO LITE", "ZEB JUMBO LITE")
    dlg.mic_device.setCurrentIndex(dlg.mic_device.count() - 1)
    dlg.mic_sensitivity.setCurrentIndex(dlg.mic_sensitivity.findData("high"))
    dlg.provider_keys["opencode"].setText("k-test")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_MIC_DEVICE=ZEB JUMBO LITE" in env_text and "VANI_MIC_SENSITIVITY=high" in env_text
    dlg.close()


# ---------------- agent window tools ----------------
def test_agent_window_tools_confirm_and_dispatch():
    from vani import agent as am
    assert {"app_close", "app_maximize", "app_minimize"} <= {t["function"]["name"] for t in am.TOOLS}
    a = am.Agent.__new__(am.Agent)
    a._mode, a._command, a._app_steps, a._unverified, a._failed, a._app_in = "desktop", "maximize Word", [], [], [], ""
    calls = []
    a._desk_call = lambda method, *x: calls.append((method, x)) or f"{method} done"
    a.confirm = Mock(return_value=True)
    assert a._execute_app("app_maximize", {"title": "Word"}) == "maximize done"
    assert a._execute_app("app_minimize", {"title": "Word"}) == "minimize done"
    assert a._execute_app("app_close", {"title": "Notepad"}) == "close_app done"
    assert calls == [("maximize", ("Word",)), ("minimize", ("Word",)), ("close_app", ("Notepad",))]
    assert a.confirm.call_count == 1 and "Close Notepad" in a.confirm.call_args[0][0]
    # declined close does not dispatch
    a.confirm = Mock(return_value=False)
    calls.clear()
    assert a._execute_app("app_close", {"title": "Notepad"}).startswith("Not closed")
    assert calls == []
    assert "Closing Word" in a._describe("app_close", {"title": "Word"})
    assert "Maximizing Word" in a._describe("app_maximize", {"title": "Word"})


def test_smart_router_never_upgrades_implicitly():
    assert router.strong_model_for("deepseek-v4.1-flash", env={}) is None
    assert router.strong_model_for("deepseek-v4.1-flash", env={"VANI_STRONG_MODEL": "gpt-5.4"}) == "gpt-5.4"
    assert router.choose_model("Refactor the authentication module and fix the race condition", "deepseek-v4.1-flash", env={}) is None
    assert router.choose_model("Refactor the authentication module and fix the race condition", "deepseek-v4.1-flash",
                               env={"VANI_STRONG_MODEL": "gpt-5.4"}) == "gpt-5.4"
