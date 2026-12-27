"""Deep 0.53. Voice routing, reviewed plans, quota boundaries and execution order."""
import json
import queue
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import numpy as np
import pytest

from vani import app, brain, listener, longtask as lt, plan_accounts as accounts, quick


def bare():
    w = app.Worker.__new__(app.Worker)
    w.cfg = NS(followup=10, awake_s=1200, api_key="mock", browser="separate")
    w._talking = w._asking = w.speak = False
    w.plan_token = w.talk = None
    w.jobs = queue.Queue()
    w._draft_lock, w._tasks_lock = threading.Lock(), threading.Lock()
    w._draft, w._last_sound, w.follow_until, w._expect_until = "", 0, 0, 0
    w._recent, w.tasks, w.history = [], {}, []
    w.busy, w.bridge, w.mouth = threading.Event(), Mock(), Mock()
    w._for_vani = Mock(return_value=False)
    return w


@pytest.mark.parametrize("spoken", ["Open YouTube!", "you tube kholo", "यूट्यूब खोलो", "Please open YouTube."])
def test_complete_sites_take_phone_queue_even_after_grace(spoken):
    w = bare()
    w.on_heard(spoken)
    assert w.jobs.empty()
    w.wake()
    w.on_heard(spoken)
    assert w.jobs.get_nowait() == ("text", "open " + ("you tube" if spoken == "you tube kholo" else "youtube"))
    assert not w._draft and not w._for_vani.called


def test_no_instant_partial_or_arbitrary_site():
    for s in ["open", "open https://example.org", "open YouTube and play music", "don't open Gmail",
              "open YouTube and Gmail", "open youtube then", "youtube.com", "close youtube"]:
        assert not quick.instant_site(s)
    w = bare()
    w._on_local_wake("Hey Deep, open YouTube.")
    assert w.jobs.get_nowait() == ("text", "open youtube")
    w.on_heard("open")
    w.on_heard("youtube and play music")
    assert w._draft == "open youtube and play music" and w.jobs.empty()


def test_hybrid_race_is_single_delivery_and_cannot_run_closed_drafts():
    data = np.ones(listener.RATE * 2, np.float32)
    ears = Mock()
    ears.transcribe.return_value = "Open YouTube"
    out = []
    l = listener.Listener(out.append, "gemini", "", "", whisper=ears)
    l.fast_sites = True
    session = NS(done=threading.Event(), error=None, text="")
    l._finish(session, data)
    session.text = "something else"
    session.done.set()
    assert out == ["Open YouTube"] and ears.transcribe.call_count == 1
    l.on_draft = Mock()
    l._finish(session, data, ("old", 1))
    assert out == ["Open YouTube"]
    assert l.on_draft.call_args.args[:2] == ("something else", ("old", 1))


def test_opening_is_never_approval():
    for s in ["Hey Deep, I want to do a long task.", "long task", "start a new long task", "लॉन्ग टास्क खोलो"]:
        assert lt.opening(s) == ""
    assert lt.opening("long task: Fix the tests") == "Fix the tests"
    assert lt.opening("explain what a long task is") is None
    assert lt.proceed("Okay, proceed now!")
    for s in ["don't proceed now", "yes", "okay", "text saying okay proceed now", "okay proceed now or wait"]:
        assert not lt.proceed(s)
    w = bare()
    w._on_local_wake("Hey Deep, I want to do a long task.")
    w.bridge.planner.emit.assert_called_once_with(("open", ""))
    assert not w._draft and w.jobs.empty()
    w.plan_token = ("new", 3)
    w.on_heard("Open YouTube")
    w._draft_voice("Okay proceed now", ("old", 3), None)
    assert w.bridge.planner.emit.call_count == 1 and w.jobs.empty()


def test_voiceprint_on_approval(monkeypatch):
    w = bare()
    w.plan_token = ("test", 1)
    monkeypatch.setattr("vani.voiceprint.handle_wake", lambda audio: (False, 0.1))
    w._draft_voice("Okay proceed now", w.plan_token, None)
    assert w.bridge.planner.emit.call_args.args[0][0] == "message"


def test_plan_fanout_and_review_use_edits():
    both = threading.Barrier(2, timeout=3)
    plan = lt.Plan("Produce an outline", ("scope", "custom one", "custom two", "make output", "verify"), "agy")
    events = []

    def ask(engine, prompt, stop):
        assert engine == "agy" and "custom one" in prompt and "custom two" in prompt
        if "You are the Analyst" in prompt or "You are the Designer" in prompt:
            both.wait()
            return "A-note" if "You are the Analyst" in prompt else "D-note"
        if "You are the Builder" in prompt:
            assert "A-note" in prompt and "D-note" in prompt
            return "finished draft"
        if "You are the Reviewer" in prompt:
            assert "finished draft" in prompt
            return '{"verified":true,"notes":"good"}'
        return "scope note"

    result = lt.execute(plan, threading.Event(), lambda *x: events.append(x), ask=ask, check=lambda *_: None)
    assert result == ("finished draft", "good", True)
    assert len(events) == 10 and events[-1] == (4, "Reviewed", "good")


def test_desktop_once_and_negative_review():
    calls = []
    plan = lt.Plan("example", lt.draft("example"), "codex", True)
    result = lt.execute(plan, threading.Event(), lambda *_: None,
                        desktop=lambda *a: calls.append(a) or "no evidence", ask=lambda *_: "invalid review",
                        check=lambda *_: None)
    assert not result[2] and len(calls) == 1 and calls[0][0] == plan.brief()


def test_stop_and_failure_prevent_desktop():
    stop, pc = threading.Event(), Mock()
    plan = lt.Plan("task", lt.draft("task"), "deep", True)
    def ask(*_):
        stop.set()
        return "scope"
    with pytest.raises(lt.PlanError, match="Stopped"):
        lt.execute(plan, stop, Mock(), pc, ask=ask, check=lambda *_: None)
    stop.clear()
    with pytest.raises(lt.PlanError):
        lt.execute(plan, stop, Mock(), pc, ask=lambda *_: "", check=lambda *_: None)
    assert not pc.called


def test_paid_fallback_rejected(monkeypatch):
    monkeypatch.setattr(brain, "load", lambda: {"mode": "auto"})
    monkeypatch.setattr(brain, "_free_routes", lambda _: [])
    monkeypatch.setattr(brain, "_strong_route", lambda _: {"id": "opencode", "model": "deepseek-v4-pro",
                                                         "base_url": "https://opencode.ai/inference/openai/v1"})
    with pytest.raises(lt.PlanError):
        lt.deep_route()
    for limit in [{"credits": {"hasCredits": True}}, {"primary": {"usedPercent": 100}}, {"planType": "enterprise"}]:
        with pytest.raises(lt.PlanError):
            accounts._check_limits({"rateLimits": {"planType": "pro", "primary": {"usedPercent": 50}, **limit}})


def test_cli_uses_stdin_no_keys_or_shell(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "unused")
    monkeypatch.setenv("GEMINI_API_KEY", "unused")
    assert "OPENAI_API_KEY" not in accounts._env() and "GEMINI_API_KEY" not in accounts._env()
    monkeypatch.setattr(accounts, "executable", lambda name: name)
    monkeypatch.setattr(accounts, "_codex_check", Mock())
    def invoke(args, data, cwd, stop, timeout):
        assert "unique-brief" not in str(args) and "unique-brief" in data
        if args[0] == "agy":
            assert not json.loads(args[args.index("--settings") + 1])["useG1Credits"]
            assert json.loads(data)["event"] == "user"
            return '{"event":"result","result":{"status":"SUCCESS","response":"ok"}}'
        assert "read-only" in args and "--ignore-user-config" in args
        return "ok"
    monkeypatch.setattr(accounts, "_invoke", invoke)
    for key in ("codex", "agy"):
        assert accounts.complete(key, "unique-brief", threading.Event()) == "ok"


def test_window_edit_enter_voice_and_superseded_revision(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from vani.plan_window import PlanWindow
    qa = QApplication.instance() or QApplication([])
    w = bare()
    w._enqueue_agent_task = Mock(return_value=17)
    ui = PlanWindow(w)
    ui.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    monkeypatch.setattr(ui, "isActiveWindow", lambda: True)
    ui.handle(("open", ""))
    ui.handle(("speech", "Write a report", w.plan_token))
    qa.processEvents()
    old = w.plan_token
    ui.flow.fields[2].setPlainText("custom comparison")
    ui.handle(("speech", "okay proceed now", old))
    assert not w._enqueue_agent_task.called
    QTest.keyClick(ui.flow.fields[2], Qt.Key.Key_Return)
    ui.submit()
    assert w._enqueue_agent_task.call_count == 1
    assert w._enqueue_agent_task.call_args.kwargs["approved"].steps[2] == "custom comparison"
    ui.handle(("end", 17, "done", "Ready"))
    ui.begin("second")
    ui.handle(("speech", "okay proceed now", w.plan_token))
    assert w._enqueue_agent_task.call_count == 2
    ui.close()

def test_command_bar_plan_button_and_takeover():
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    from vani.commandbar import CommandBar
    from vani import agentcursor as cursor
    qa = QApplication.instance() or QApplication([])
    bar = CommandBar()
    bar.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    sent, opened = [], []
    bar.submitted.connect(sent.append)
    bar.plan_requested.connect(opened.append)
    bar.open_bar("Keep my brief")
    bar.plan_btn.click()
    assert opened == ["Keep my brief"] and not sent
    bar.close()
    cursor.reset_for_tests()
    cursor.publish(10, 20)
    cursor.begin_internal(.5)
    now = cursor.state()["ts"]
    cursor.observe_input(2, 3, now + .15)
    assert not cursor.is_paused()
    cursor.observe_input(3, 4, now + .9)
    assert cursor.is_paused()
    cursor.reset_for_tests()


def test_wake_alias_does_not_match_plain_mentions():
    from vani.voice import split_wake
    assert split_wake("Hey Agent, start a long task") == (True, "start a long task")
    assert not split_wake("the agent should help")[0]


def test_empty_live_uses_warm_site_before_cloud_fallback():
    ears = Mock()
    ears.transcribe.return_value = "Open Gmail"
    out = []
    l = listener.Listener(out.append, "gemini", "", "", whisper=ears)
    l.fast_sites = True
    l.cloud = Mock()
    session = NS(done=threading.Event(), error="offline", text="")
    session.done.set()
    l._finish(session, np.ones(listener.RATE * 2, np.float32))
    assert out == ["Open Gmail"] and not l.cloud.transcribe.called


def test_remote_cannot_approve_or_silently_lose_plans():
    w = bare()
    w.remote_only = True
    assert "Show Deep UI" in w._phone_command("long task")
    with pytest.raises(ValueError, match="Show Deep UI"):
        w.portal_command("long task: draft a note")
    w.remote_only = False
    w.plan_token = ("review", 3)
    assert "PC window" in w._phone_command("Okay proceed now")
    with pytest.raises(ValueError, match="PC window"):
        w.portal_command("Okay proceed now")
    assert w.jobs.empty()


def test_fast_site_probe_never_loads_an_unloaded_model():
    from vani.voice import Ears
    e = Ears("tiny", language=None)
    e.load = Mock()
    data = np.ones(listener.RATE * 2, np.float32)
    assert e.transcribe(data, site_probe=True) == "" and not e.load.called
    e._model = Mock()
    e._model.transcribe.return_value = ([NS(text="OpenYouTube")], None)
    assert quick.instant_site(e.transcribe(data, site_probe=True)) == "open youtube"
    assert e._model.transcribe.call_args.kwargs["beam_size"] == 1
    e.transcribe(data)
    assert e._model.transcribe.call_args.kwargs["language"] is None
