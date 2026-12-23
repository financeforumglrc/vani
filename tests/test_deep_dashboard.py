"""Task history, command-learning shortcuts, habits and the HTML dashboard."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import dashboard, quick, vault, workflows


@pytest.fixture
def dash(tmp_path, monkeypatch):
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", tmp_path / "dashboard.html")
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(workflows, "STORE", tmp_path / "workflows.json")
    workflows._ACTIVE = None
    return tmp_path


def test_record_tasks_stats_and_tasks_text(dash, monkeypatch):
    assert dashboard.tasks_text() == "No tasks recorded yet. Ask me to do something first."
    t0 = time.time()
    i1 = dashboard.record_task("open YouTube", 1.234, "Opened youtube.com in Chrome.", source="local", status="done")
    i2 = dashboard.record_task("make notes from this page", 5.5, "Study notes ready.", source="local")
    i3 = dashboard.record_task("click the wrong button", 2.0, "I couldn't find that element.", source="agent")
    assert i1 < i2 < i3
    st = dashboard.stats(7)
    assert st["total"] == 3 and st["done"] == 2 and st["failed"] == 1 and st["stopped"] == 0
    assert abs(st["total_seconds"] - 8.73) < 0.02
    assert abs(st["avg_seconds"] - 2.91) < 0.02 and st["success_rate"] == 66.7
    assert st["all_time"] == 3
    rows = dashboard.recent_tasks(5)
    assert rows[0]["command"] == "click the wrong button" and rows[0]["duration_s"] == 2.0
    assert rows[0]["status"] == "failed" and rows[2]["duration_s"] == 1.23
    text = dashboard.tasks_text()
    assert "3 task(s)" in text and "open YouTube" in text and "1.23 s" in text and "failed" in text
    # status detection
    assert dashboard.record_task("x", 0.1, "Stopped.") and dashboard._outcome("Stopped.") == "stopped"
    assert dashboard._outcome("FAILED: nope") == "failed" and dashboard._outcome("All done.") == "done"


def test_top_commands_and_habits(dash):
    for _ in range(3):
        dashboard.record_task("open youtube and github", 1.0, "Opened")
    dashboard.record_task("open  youtube and   github", 3.0, "Opened")
    dashboard.record_task("what time is it", 0.2, "It's 9 AM.")
    tops = dashboard.top_commands(5)
    assert tops[0]["command"] == "open youtube and github" and tops[0]["count"] == 4
    assert abs(tops[0]["avg_seconds"] - 1.5) < 0.01
    hab = dashboard.habits()
    assert hab and hab[0]["command"] == "open youtube and github" and hab[0]["count"] == 4
    dashboard.learn_alias("morning", "open youtube and github")
    assert all(h["command"] != "open youtube and github" for h in dashboard.habits())  # already a shortcut


def test_alias_learning_expansion_and_cycles(dash):
    assert dashboard.expand_alias("morning") is None  # DB does not exist / no alias
    assert dashboard.learn_alias("Morning!", "Open YouTube and GitHub") == "morning"
    assert dashboard.expand_alias("morning") == "open youtube and github"  # normalized for command parsing
    a = dashboard.list_aliases()[0]
    assert a["phrase"] == "morning" and a["uses"] == 1 and a["expansion"] == "Open YouTube and GitHub"
    assert dashboard.expand_alias("Morning") == "open youtube and github"
    assert dashboard.list_aliases()[0]["uses"] == 2
    # chained shortcuts
    dashboard.learn_alias("study", "morning")
    assert dashboard.expand_alias("study") == "open youtube and github"
    # cycle is detected and returns None instead of looping
    dashboard.learn_alias("a", "b")
    dashboard.learn_alias("b", "a")
    assert dashboard.expand_alias("a") is None
    with pytest.raises(ValueError):
        dashboard.learn_alias("same", "same")
    with pytest.raises(ValueError):
        dashboard.learn_alias("", "x")
    with pytest.raises(ValueError):
        dashboard.learn_alias("x", "")
    assert dashboard.forget_alias("Morning") is True and dashboard.forget_alias("morning") is False
    assert dashboard.expand_alias("morning") is None


def test_learned_text_html_dashboard_and_open(dash, monkeypatch):
    v = vault.Vault()
    v.remember("roll number", "2024CS101")
    v.remember("email", "me@example.com")
    dashboard.record_task("open YouTube", 1.23, "Opened youtube.com in Chrome.", source="local", status="done")
    dashboard.record_task("make notes", 4.0, "I couldn't read the page.", source="local")
    dashboard.record_task("open YouTube", 1.0, "Opened youtube.com in Chrome.", source="local")
    dashboard.record_task("open YouTube", 1.1, "Opened youtube.com in Chrome.", source="local")
    dashboard.learn_alias("morning", "open youtube and github")
    workflows._save({"results check": {"name": "results check", "steps": [{"op": "navigate", "url": "https://x.test"}],
                                       "updated": "2026-12-20 10:00:00", "created": "2026-12-20 10:00:00"}})
    learned = dashboard.learned_text()
    assert "'morning' → open youtube and github" in learned
    assert "Remembered facts: 2" in learned and "roll number: 2024CS101" in learned
    assert "results check" in learned and "open youtube" in learned.lower()
    snap = dashboard.learned_snapshot()
    assert len(snap["facts"]) == 2 and len(snap["workflows"]) == 1 and len(snap["aliases"]) == 1
    path = dashboard.render_html()
    assert path == dash / "dashboard.html" and path.exists()
    html = path.read_text(encoding="utf-8")
    for expected in ("Deep Dashboard", "Recent tasks", "What Deep learned from you", "open YouTube",
                     "make notes", "1.23 s", "4.00 s", "morning", "open youtube and github",
                     "roll number", "2024CS101", "results check", "Top commands (30 days)", "failed", "done"):
        assert expected in html, expected
    assert "<script" not in html.lower()  # static, escaped HTML only
    started = Mock()
    monkeypatch.setattr(dashboard.os, "startfile", started, raising=False)
    out = dashboard.open_dashboard()
    assert out.startswith("Opened your dashboard:") and started.call_args.args[0] == str(path)


def test_quick_shortcut_commands_and_expansion(dash):
    agent = SimpleNamespace(stop_event=threading.Event(), confirm=Mock(return_value=True), browser=Mock())
    run = lambda text: quick.run(quick.parse(text), agent)
    plan = quick.parse("when I say morning do open youtube and github")
    assert plan == ("dashboard", ("alias", "morning", "open youtube and github"))
    assert run("when I say morning do open youtube and github") == "Learned shortcut: 'morning' → open youtube and github. Say 'morning' any time."
    assert quick.parse("Hey Deep, morning") == ("sites", ["https://youtube.com/", "https://github.com/"])
    assert run("when I say study time, make notes from this page").startswith("Learned shortcut: 'study time'")
    assert quick.parse("study time") == ("study", ("notes", None))
    assert run("from now on when I say morning tabs do open youtube and github").startswith("Learned shortcut: 'morning tabs'")
    assert quick.parse("morning tabs") == ("sites", ["https://youtube.com/", "https://github.com/"])
    assert "when I say ..." not in quick.parse("forget shortcut morning")[1]
    assert run("forget shortcut morning") == "Forgot shortcut 'morning'."
    assert quick.parse("morning") is None
    assert run("forget shortcut morning") == "I had no shortcut called 'morning'."
    learned = run("what have you learned")
    assert "Shortcuts:" in learned and "morning tabs" in learned and "study time" in learned
    assert quick.parse("open dashboard") == ("dashboard", ("open", None, None))
    assert quick.parse("show dashboard") == ("dashboard", ("open", None, None))
    assert quick.parse("what did you do today") == ("dashboard", ("tasks", None, None))
    assert quick.parse("show task history") == ("dashboard", ("tasks", None, None))
    assert quick.parse("dashboard") == ("dashboard", ("open", None, None))


def test_worker_records_finished_tasks_and_expands_alias(dash, monkeypatch):
    from vani import activity, app as app_mod
    monkeypatch.setattr(activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.bridge = Mock()
    w.talk = None
    w._reply = Mock()
    w._finished(1, "All done.", time.time() - 0.4, command="open youtube", source="local")
    rows = dashboard.recent_tasks(1)
    assert rows[0]["command"] == "open youtube" and abs(rows[0]["duration_s"] - 0.4) < 0.2 and rows[0]["status"] == "done"
    assert rows[0]["source"] == "local"
    w._reply.assert_called_once_with("All done.", block=True)

    # _run_command expands a learned shortcut before running it
    dashboard.learn_alias("what time", "what time is it")
    agent = SimpleNamespace(stop_event=threading.Event())
    w2 = app_mod.Worker.__new__(app_mod.Worker)
    w2._run_command = app_mod.Worker._run_command.__get__(w2, app_mod.Worker)
    w2._alias = app_mod.Worker._alias.__get__(w2, app_mod.Worker)
    w2.bridge = Mock()
    w2._finished = Mock()
    w2.talk = None
    w2._run_command("what time", agent=agent)
    args, kwargs = w2._finished.call_args
    assert args[1].startswith("It's ") and kwargs["command"] == "what time is it"
    assert w2._finished.call_args.args[2] > 0
    assert dashboard.list_aliases()[0]["uses"] == 1
