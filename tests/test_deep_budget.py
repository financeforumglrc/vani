"""Offline checks for 0.13.1 — budget guard UX: status, voice/typed top-up commands that work while paused,
Settings budget controls, and refusing to open a paid Live conversation when the budget is exhausted."""
from __future__ import annotations

import time
import types
from types import SimpleNamespace

import pytest

from vani import commands, quick, usage


# Budget tests use a fixed midday "now" so they are deterministic even just after local midnight
# (an old row 2 h ago and a recent row 2 min ago must both be today, with only the recent row in the hour).
_FIXED_NOW = time.mktime(time.strptime(time.strftime("%Y-%m-%d") + " 12:00:00", "%Y-%m-%d %H:%M:%S"))


def _frozen_time(now=_FIXED_NOW):
    return types.SimpleNamespace(
        time=lambda: now,
        localtime=time.localtime,
        mktime=time.mktime,
        strptime=time.strptime,
        strftime=lambda fmt, *a: time.strftime(fmt, time.localtime(now)) if not a else time.strftime(fmt, *a),
    )


def _cost_file(path, recent_usd=0.30, old_usd=2.80):
    now = _FIXED_NOW
    rows = ["time,model,audio_in,text_in,audio_out,text_out,usd"]
    for when, usd in ((now - 7200, old_usd), (now - 120, recent_usd)):
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(when))
        rows.append(f"{ts},gemini-4-live,1000,5000,200,100,{usd:.6f}")
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


@pytest.fixture
def budget(env_sandbox, monkeypatch):
    log = env_sandbox / "cost.csv"
    _cost_file(log)
    monkeypatch.setattr(usage, "LOG", log)
    monkeypatch.setattr(usage, "time", _frozen_time())
    monkeypatch.setenv("VANI_DAILY_BUDGET", "3")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "1")
    return env_sandbox


def test_budget_command_parsing():
    assert quick.parse("show my budget") == ("budget", ("status", None, None))
    assert quick.parse("check budget") == ("budget", ("status", None, None))
    assert quick.parse("budget status") == ("budget", ("status", None, None))
    assert quick.parse("how much budget is left") == ("budget", ("status", None, None))
    assert quick.parse("how much have I spent today") == ("budget", ("status", None, None))
    assert quick.parse("increase daily budget by 2") == ("budget", ("add_day", 2.0, None))
    assert quick.parse("raise my daily budget by $3") == ("budget", ("add_day", 3.0, None))
    assert quick.parse("top up budget by 1.5") == ("budget", ("add_day", 1.5, None))
    assert quick.parse("add 2 dollars to daily budget") == ("budget", ("add_day", 2.0, None))
    assert quick.parse("set daily budget to 6") == ("budget", ("set_day", 6.0, None))
    assert quick.parse("daily budget 6") == ("budget", ("set_day", 6.0, None))
    assert quick.parse("set my budget to 5") == ("budget", ("set_day", 5.0, None))
    assert quick.parse("increase hourly budget by 0.5") == ("budget", ("add_hour", 0.5, None))
    assert quick.parse("set hourly budget to 2") == ("budget", ("set_hour", 2.0, None))
    assert quick.parse("hourly budget 1.5") == ("budget", ("set_hour", 1.5, None))
    # ordinary commands are unaffected
    assert quick.parse("open notepad") == ("launch", "notepad")
    assert quick.parse("play tic tac toe") == ("play", ("start", "tic", ""))
    assert quick.parse("show me where is Save on screen")[0] == "draw"
    assert quick.parse("set daily budget to -5") is None


def test_status_and_raise_commands_apply_immediately(budget):
    assert usage.blocked().startswith("today's budget is used up ($3.10 of $3.00")
    st = commands.run(("budget", ("status", None, None)), None)
    assert "$3.10 of $3.00 daily" in st and "$0.30 of $1.00 hourly" in st
    assert "Voice is paused" in st and "Ctrl+Alt+T" not in st  # status text stays compact
    assert "increase daily budget by 2" in st and "Settings" in st
    out = commands.run(("budget", ("add_day", 2.0, None)), None)
    assert out.startswith("Daily budget raised by $2 to $5.00.") and "Voice is available again" in out
    assert usage.blocked() == "" and usage.limits()["day_usd"] == 5.0
    assert (budget / ".env").read_text(encoding="utf-8").count("VANI_DAILY_BUDGET=5") == 1
    st = commands.run(("budget", ("status", None, None)), None)
    assert "$3.10 of $5.00 daily" in st and "$1.90 left" in st and "Voice is available" in st
    # lowering below today's spending keeps her paused and says so honestly
    out = commands.run(("budget", ("set_day", 2.0, None)), None)
    assert "Daily budget set to $2.00." in out and "Still paused" in out and "$3.10" in out
    assert usage.blocked().startswith("today's budget is used up")
    # hourly controls
    out = commands.run(("budget", ("set_hour", 0.2, None)), None)
    assert "Hourly budget set to $0.20." in out and "Still paused" in out
    out = commands.run(("budget", ("set_hour", 1.0, None)), None)  # hourly fine, daily still too low
    assert "Hourly budget set to $1.00." in out and "Still paused" in out
    out = commands.run(("budget", ("set_day", 6.0, None)), None)
    assert "Daily budget set to $6.00." in out and "Voice is available." in out
    assert usage.blocked() == ""
    # hourly block while daily has room
    out = commands.run(("budget", ("set_hour", 0.2, None)), None)
    assert "Still paused" in out and usage.blocked().startswith("the hourly budget is used up")
    out = commands.run(("budget", ("add_hour", 0.5, None)), None)
    assert out.startswith("Hourly budget raised by $0.5 to $0.70.") and "Voice is available again" in out
    # clamps and invalid values
    assert usage.set_limits(day=9999)["day_usd"] == 500.0
    assert usage.set_limits(hour=0.001)["hour_usd"] == 0.1
    assert "budget change" in usage.run("bogus")
    assert "Say a dollar amount" in usage.run("add_day", "abc") or "budget change" in usage.run("add_day", "abc")


def test_quick_run_budget_works_while_paused(budget):
    assert usage.blocked() != ""
    plan = quick.parse("increase daily budget by 2")
    out = quick.run(plan, None)
    assert "Daily budget raised by $2" in out and usage.blocked() == ""
    plan = quick.parse("show my budget")
    assert "Budget: today $3.10 of $5.00 daily" in quick.run(plan, None)


def _fake_worker(monkeypatch):
    from vani import app as app_mod
    w = app_mod.Worker.__new__(app_mod.Worker)
    answers, notices, states, statuses = [], [], [], []
    w.bridge = SimpleNamespace(
        answer=SimpleNamespace(emit=answers.append), notice=SimpleNamespace(emit=notices.append),
        state=SimpleNamespace(emit=states.append), status=SimpleNamespace(emit=lambda *a: statuses.append(a)))

    class FakeTalk:
        def __init__(self):
            self.is_open = False
            self.heard = ""
            self.opens = 0
            self.interrupts = 0
            self.last_activity = 0.0

        def open(self):
            self.opens += 1
            self.is_open = True

        def interrupt(self, *a, **k):
            self.interrupts += 1

        def close(self):
            self.is_open = False

        def tell(self, text):
            pass

    w.talk = FakeTalk()
    w.listener = SimpleNamespace(stream=None)
    w.busy = SimpleNamespace(is_set=lambda: False)
    w.cfg = SimpleNamespace(talk_idle_s=900, followup=10, awake_s=3600, api_key="k")
    w.tasks = {}
    return w, answers, notices, states


def test_open_talk_and_request_listen_refuse_when_paused(monkeypatch, budget):
    monkeypatch.setattr(usage, "blocked", lambda: "today's budget is used up ($3.10 of $3.00; VANI_DAILY_BUDGET)")
    w, answers, notices, states = _fake_worker(monkeypatch)
    w.open_talk()
    assert w.talk.opens == 0 and w.listener.stream is None and "listening" not in states
    assert len(answers) == 1
    msg = answers[0]
    assert "Voice paused" in msg and "Ctrl+Alt+T" in msg and "increase daily budget by 2" in msg
    assert "Settings → Live partner → Budget" in msg and "midnight" in msg
    assert "remove all budget" in msg
    # an hourly pause suggests the hourly command instead of misleadingly suggesting daily
    hourly_help = w._budget_help("the hourly budget is used up ($1.01 of $1.00; VANI_HOURLY_BUDGET)")
    assert "increase hourly budget by 1" in hourly_help and "remove all budget" in hourly_help
    assert "increase daily budget by 2" not in hourly_help
    assert len(notices) == 1 and "budget" in notices[0].lower()
    w.open_talk()  # within the same minute: message again, notification not spammed
    assert len(answers) == 2 and len(notices) == 1
    # hotkey / tray Listen Now also must not open a paid conversation
    w.request_listen()
    assert w.talk.opens == 0 and len(answers) == 3
    # once the budget is raised (blocked() empty) it opens normally
    monkeypatch.setattr(usage, "blocked", lambda: "")
    w.open_talk()
    assert w.talk.opens == 1 and w.listener.stream is w.talk and states[-1] == "listening"


def test_talk_event_budget_stops_with_instructions(monkeypatch):
    from vani import app as app_mod
    w, answers, notices, states = _fake_worker(monkeypatch)
    timers = []

    class FakeTimer:
        def __init__(self, delay, fn, args=()):
            timers.append((delay, fn, args))

        def start(self):
            pass

    monkeypatch.setattr(app_mod.threading, "Timer", FakeTimer)
    w._talk_event("budget", "today's budget is used up ($3.10 of $3.00; VANI_DAILY_BUDGET)")
    assert answers and "increase daily budget by 2" in answers[0] and "Ctrl+Alt+T" in answers[0]
    assert timers == [(0.5, w.close_talk, ("cost guard",))]
    w._talk_event("budget_reset", "context trimmed")
    assert len(answers) == 1  # budget_reset note stays silent


def test_settings_budget_controls_save_and_limit_use(env_sandbox, monkeypatch):
    from unittest.mock import Mock
    from PySide6.QtWidgets import QApplication
    from vani import settings as settings_mod
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod, "_set_startup", Mock())
    monkeypatch.setattr(usage, "LOG", env_sandbox / "cost.csv")
    monkeypatch.setenv("VANI_DAILY_BUDGET", "3")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "1")
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.daily_budget.value() == 3.0 and dlg.hourly_budget.value() == 1.0
    dlg.daily_budget.setValue(6.5)
    dlg.hourly_budget.setValue(1.75)
    dlg.provider_keys["opencode"].setText("k-test")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_DAILY_BUDGET=6.5" in env_text and "VANI_HOURLY_BUDGET=1.75" in env_text
    assert usage.limits()["day_usd"] == 6.5 and usage.limits()["hour_usd"] == 1.75
    dlg.close()
    dlg2 = settings_mod.SettingsDialog()
    dlg2.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg2.show()
    app.processEvents()
    assert dlg2.daily_budget.value() == 6.5 and dlg2.hourly_budget.value() == 1.75
    dlg2.close()


def test_remove_all_budget_commands_and_no_limits(budget, monkeypatch):
    for phrase in ("remove all budget", "remove all budgets", "remove budget", "turn off budget", "disable budget",
                   "no budget", "unlimited budget", "remove budget limits", "remove all budget limits",
                   "turn off all budget limits", "no spending limit", "unlimited budget"):
        assert quick.parse(phrase) == ("budget", ("off", None, None)), phrase
    assert quick.parse("remove daily budget") == ("budget", ("off_day", None, None))
    assert quick.parse("turn off daily limit") == ("budget", ("off_day", None, None))
    assert quick.parse("remove hourly budget") == ("budget", ("off_hour", None, None))
    assert quick.parse("no hourly limit") == ("budget", ("off_hour", None, None))
    assert quick.parse("set daily budget to 0") == ("budget", ("set_day", 0.0, None))
    assert usage.blocked() != ""  # fixture starts over the $3 daily cap
    out = quick.run(quick.parse("remove all budget"), None)
    assert out.startswith("All budget limits removed") and "never paused" in out
    assert usage.limits()["day_usd"] == 0.0 and usage.limits()["hour_usd"] == 0.0
    assert usage.blocked() == ""
    env_text = (budget / ".env").read_text(encoding="utf-8")
    assert "VANI_DAILY_BUDGET=0" in env_text and "VANI_HOURLY_BUDGET=0" in env_text
    st = usage.budget_status_text()
    assert "no daily limit" in st and "no hourly limit" in st and "Voice is available" in st
    # even absurd spending never trips the guard once limits are removed; cost is still logged
    action, why = usage.check_turn({"promptTokenCount": 5000}, 99.0)
    assert action == "ok" and "expensive turn" in why
    action, why = usage.check_turn({"promptTokenCount": 50000}, 1.0)
    assert action == "reset"  # context-size hygiene remains, and it is not a money block
    # individual removals and setting 0
    monkeypatch.setenv("VANI_DAILY_BUDGET", "3")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "1")
    assert usage.blocked() != ""
    out = quick.run(quick.parse("remove hourly budget"), None)
    assert "Hourly budget limit removed" in out and "Still paused" in out
    out = quick.run(quick.parse("remove daily budget"), None)
    assert "Daily budget limit removed" in out and "Voice is available" in out and usage.blocked() == ""
    monkeypatch.setenv("VANI_DAILY_BUDGET", "3")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "1")
    out = usage.run("set_day", 0.0)
    assert "Daily budget limit removed" in out and usage.limits()["day_usd"] == 0.0
    out = usage.run("set_hour", 0.0)
    assert "Hourly budget limit removed" in out and usage.limits()["hour_usd"] == 0.0


def test_limits_zero_or_off_words_mean_unlimited(env_sandbox, monkeypatch, tmp_path):
    from vani import usage as u
    monkeypatch.setattr(u, "LOG", tmp_path / "cost.csv")
    monkeypatch.setattr(u, "time", _frozen_time())
    _cost_file(tmp_path / "cost.csv", recent_usd=10.0, old_usd=100.0)
    for word in ("0", "off", "none", "unlimited", "no", "false", "disabled", "no limit"):
        monkeypatch.setenv("VANI_DAILY_BUDGET", word)
        monkeypatch.setenv("VANI_HOURLY_BUDGET", word)
        assert u.limits()["day_usd"] == 0.0 and u.limits()["hour_usd"] == 0.0, word
        assert u.blocked() == "", word
    monkeypatch.setenv("VANI_DAILY_BUDGET", "not-a-number")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "2")
    assert u.limits()["day_usd"] == 3.0 and u.limits()["hour_usd"] == 2.0
    assert u.blocked().startswith("today's budget is used up ($110.00 of $3.00")


def test_settings_no_limit_budget_controls(env_sandbox, monkeypatch, tmp_path):
    from unittest.mock import Mock
    from PySide6.QtWidgets import QApplication
    from vani import settings as settings_mod, usage as u
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod, "_set_startup", Mock())
    monkeypatch.setattr(u, "LOG", tmp_path / "cost.csv")
    monkeypatch.setattr(u, "time", _frozen_time())
    _cost_file(tmp_path / "cost.csv", recent_usd=1.0, old_usd=5.0)
    monkeypatch.setenv("VANI_DAILY_BUDGET", "0")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "0")
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.daily_budget.minimum() == 0.0 and dlg.hourly_budget.minimum() == 0.0
    assert dlg.daily_budget.specialValueText() == "No limit" and dlg.hourly_budget.specialValueText() == "No limit"
    assert dlg.daily_budget.value() == 0.0 and dlg.hourly_budget.value() == 0.0
    assert u.blocked() == ""  # $6 spent today, no limits -> voice available
    dlg.provider_keys["opencode"].setText("k-test")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_DAILY_BUDGET=0" in env_text and "VANI_HOURLY_BUDGET=0" in env_text
    assert u.limits()["day_usd"] == 0.0 and u.limits()["hour_usd"] == 0.0 and u.blocked() == ""
    # picking a real limit again works from the same dialog
    dlg.daily_budget.setValue(4.5)
    dlg.hourly_budget.setValue(2.0)
    dlg.save()
    assert u.limits()["day_usd"] == 4.5 and u.limits()["hour_usd"] == 2.0
    assert u.blocked().startswith("today's budget is used up ($6.00 of $4.50")
    dlg.close()


def test_worker_start_task_locally_raises_budget_even_when_paused(monkeypatch, budget):
    """The typing bar path: type_command -> _start_task -> local quick command runs without any AI call."""
    from vani import app as app_mod
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    # Simulate the local side of _run_command without constructing a real Agent/browser.
    assert usage.blocked() != ""
    answer = quick.run(quick.parse("set daily budget to 4"), None)
    assert "Daily budget set to $4.00" in answer and usage.blocked() == ""
    assert usage.limits()["day_usd"] == 4.0
    # _dispatch treats budget as a local job that never needs the AI router
    src = __import__("inspect").getsource(app_mod.Worker._dispatch)
    assert '"budget"' in src
