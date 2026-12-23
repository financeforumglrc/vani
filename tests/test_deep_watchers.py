"""Watch & Act: page-condition validation, page watchers, reminders, scheduled routines and quick commands."""
import json
import threading
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import quick, watchers


@pytest.mark.parametrize("text, plan", [
    ("watch this page for Result declared", ("text", "Result declared", None)),
    ("watch this tab for text Price dropped and tell me when", ("text", "Price dropped", None)),
    ("tell me when this page shows Result declared", ("text", "Result declared", None)),
    ("notify me when it contains Offer live", ("text", "Offer live", None)),
    ("watch this page and tell me when the price drops below 50000", ("page_ai", "the price drops below 50000", None)),
    ("tell me when the price drops below 50000 on this page", ("page_ai", "the price drops below 50000", None)),
    ("list watchers", ("list", None, None)),
    ("show my routines", ("list", None, None)),
    ("stop watching", ("clear", "watchers", None)),
    ("stop all reminders", ("clear", "reminders", None)),
    ("stop routine 2", ("remove", "2", "routines")),
    ("cancel watcher #5", ("remove", "5", "watchers")),
    ("every day at 9 am open my college portal", ("routine", "09:00", ("open my college portal", None, "open my college portal"))),
    ("every night at 11 close youtube", ("routine", "23:00", ("close youtube", None, "close youtube"))),
    ("every morning at 9:15 open github", ("routine", "09:15", ("open github", None, "open github"))),
    ("every day at 21:30 open github", ("routine", "21:30", ("open github", None, "open github"))),
    ("every monday at 8:15 am open my portal", ("routine", "08:15", ("open my portal", [0], "open my portal"))),
    ("remind me in 10 minutes to take a break", ("remind_in", 600, "take a break")),
    ("remind me in 2 hours about the meeting", ("remind_in", 7200, "the meeting")),
    ("remind me at 4:30 pm to Submit the form", ("remind_at", "16:30", "Submit the form")),
])
def test_watch_parsing(text, plan):
    assert quick.parse(text) == ("watch", plan)


def test_bad_times_rejected():
    for text in ("remind me in 0 minutes to x", "remind me at 25:99 pm to x"):
        kind, msg = quick.parse(text)
        assert kind == "invalid" and msg


def test_expr_validation_accepts_safe_reads():
    for expr in [
        'document.body.innerText.includes("Result declared")',
        'document.body.innerText.toLowerCase().includes("open now")',
        'Number((document.querySelector("#price")?.innerText || "").replace(/[^0-9]/g, "")) < 50000',
        '[...document.querySelectorAll("tr")].some(r => r.innerText.includes("Selected"))',
        'document.querySelectorAll("a").filter(x => x.innerText.includes("Result")).length > 0',
        '(document.querySelector(".score")?.textContent || "0") !== "0"',
    ]:
        assert watchers.validate_expr(expr) == "", expr


@pytest.mark.parametrize("expr", [
    "", "x" * 1600, "document.cookie", "fetch('https://x')", "document.querySelector('button').click()",
    "document.forms[0].submit()", "location.href = 'https://x'", "let x = 1", "x = 2; x",
    "document.body.innerText\n.includes('a')", "localStorage.getItem('a')", "`abc`", "window.open('x')",
    "document.body.innerHTML = 'x'", "eval('1')",
])
def test_expr_validation_rejects_unsafe(expr):
    assert watchers.validate_expr(expr)


def test_time_helpers():
    assert watchers.parse_time_phrase("9", None, "am", "day") == "09:00"
    assert watchers.parse_time_phrase("9", "15", "pm", "day") == "21:15"
    assert watchers.parse_time_phrase("11", None, None, "night") == "23:00"
    assert watchers.parse_time_phrase("11", None, None, "morning") == "11:00"
    assert watchers.parse_time_phrase("12", None, "am", "day") == "00:00"
    assert watchers.parse_time_phrase("12", None, "pm", "day") == "12:00"
    assert watchers.parse_time_phrase("25", None, None, "day") is None


def test_page_watcher_fires_once_then_removed(tmp_path):
    values = iter([False, True])
    seen = []
    now = [datetime(2026, 12, 20, 10, 0, 0)]

    def evaluator(item):
        seen.append((item["id"], item["expr"]))
        return next(values)

    m = watchers.WatchManager(store=tmp_path / "w.json", evaluator=evaluator,
                              notifier=lambda t: seen.append(("notify", t)), now_fn=lambda: now[0])
    item = m.add_page_watcher("price watch", 'Number(document.querySelector(".p").innerText) < 50', 77,
                              "https://shop.test/item", "Item", interval=30)
    assert item["id"] == 1 and item["tab_id"] == 77
    m.tick_once()
    assert m.items()["watchers"] and not [x for x in seen if x[0] == "notify"]
    now[0] = datetime(2026, 12, 20, 10, 0, 31)
    m.tick_once()
    assert ("notify", "Watch 'price watch' triggered.") in seen
    assert m.items()["watchers"] == []
    # persisted removal
    assert watchers.WatchManager(store=tmp_path / "w.json").items()["watchers"] == []


def test_watcher_errors_stop_it(tmp_path):
    notes = []
    m = watchers.WatchManager(store=tmp_path / "w.json", evaluator=Mock(side_effect=RuntimeError("No tab with id 5")),
                              notifier=notes.append)
    m.add_page_watcher("gone", "document.body.innerText.includes('x')", 5, "https://a.test/")
    m.tick_once()
    assert m.items()["watchers"] == [] and any("stopped" in n and "No tab" in n for n in notes)

    notes.clear()
    m2 = watchers.WatchManager(store=tmp_path / "w2.json", evaluator=Mock(side_effect=RuntimeError("page script error")),
                               notifier=notes.append)
    m2.add_page_watcher("flaky", "document.body.innerText.includes('x')", 5, "https://a.test/", interval=1)
    for i in range(4):
        m2.tick_once(datetime(2026, 12, 20, 10, 0, i * 2))
        assert len(m2.items()["watchers"]) == 1
    m2.tick_once(datetime(2026, 12, 20, 10, 0, 9))
    assert m2.items()["watchers"] == [] and any("stopped" in n for n in notes)


def test_reminders_fire_once(tmp_path):
    notes, runs = [], []
    now = [datetime(2026, 12, 20, 16, 0, 0)]
    m = watchers.WatchManager(store=tmp_path / "w.json", runner=runs.append, notifier=notes.append, now_fn=lambda: now[0])
    m.add_reminder("Submit the form", now[0].timestamp() + 300)
    m.tick_once()
    assert notes == []
    now[0] = now[0].replace(minute=5)
    m.tick_once()
    assert notes == ["Reminder: Submit the form"] and runs == []
    m.tick_once()
    assert notes == ["Reminder: Submit the form"] and m.items()["reminders"] == []


def test_daily_and_weekday_routines(tmp_path):
    runs = []
    now = [datetime(2026, 12, 20, 9, 0, 0)]  # Sunday
    m = watchers.WatchManager(store=tmp_path / "w.json", runner=runs.append, notifier=lambda t: None, now_fn=lambda: now[0])
    daily = m.add_routine("morning", "09:00", "open my college portal")
    monday = m.add_routine("monday routine", "09:00", "open weekly report", days=[0])
    m.tick_once()
    assert runs == ["open my college portal"]  # Sunday: only the daily routine
    now[0] = now[0].replace(second=30)
    m.tick_once()
    assert runs == ["open my college portal"]  # not twice in the same minute/day
    now[0] = datetime(2026, 12, 21, 9, 0, 0)  # Monday
    m.tick_once()
    assert runs == ["open my college portal", "open my college portal", "open weekly report"]
    # persistence and summary
    m2 = watchers.WatchManager(store=tmp_path / "w.json")
    assert len(m2.items()["routines"]) == 2
    text = watchers.summary(m2.items(), now=datetime(2026, 12, 21, 10, 0))
    assert "every day at 09:00" in text and "every Monday at 09:00" in text and "open weekly report" in text


def test_manager_background_thread_fires_reminder(tmp_path):
    notes = []
    m = watchers.WatchManager(store=tmp_path / "thread.json", notifier=notes.append, tick=0.05)
    m.add_reminder("ping", time.time() + 0.15)
    m.start()
    try:
        deadline = time.time() + 3
        while time.time() < deadline and not notes:
            time.sleep(0.02)
    finally:
        m.stop()
    assert notes == ["Reminder: ping"] and m.items()["reminders"] == []


def test_manager_background_thread_evaluates_page_watcher(tmp_path):
    notes, calls = [], []

    def evaluator(item):
        calls.append(item["id"])
        return len(calls) >= 2

    m = watchers.WatchManager(store=tmp_path / "thread2.json", evaluator=evaluator,
                              notifier=notes.append, tick=0.05)
    m.add_page_watcher("slow flag", "document.body.innerText.includes('done')", 4, "https://x.test/", interval=1)
    m.start()
    try:
        deadline = time.time() + 4
        while time.time() < deadline and not notes:
            time.sleep(0.03)
    finally:
        m.stop()
    assert len(calls) >= 2 and any("triggered" in n for n in notes) and m.items()["watchers"] == []


def test_clear_and_remove(tmp_path):
    m = watchers.WatchManager(store=tmp_path / "w.json")
    a = m.add_reminder("a", time.time() + 100)
    b = m.add_routine("b", "10:00", "open youtube")
    c = m.add_page_watcher("c", "document.body.innerText.includes('x')", 1, "https://a.test/")
    assert m.remove(a["id"]) and not m.remove(999)
    assert m.clear("routines") == 1
    assert [x["id"] for x in m.items()["watchers"]] == [c["id"]]
    assert m.clear() == 1 and m.clear() == 0


class FakeWatchBrowser:
    def __init__(self):
        self.page_text = "Welcome. Result declared: Pass."

    def _call_raw(self, op, **kw):
        if op == "tabs":
            return {"active": 5, "tabs": [{"id": 5, "index": 0, "url": "https://college.test/results", "title": "Results"}]}
        if op == "cdp":
            expr = kw.get("params", {}).get("expression", "")
            if "result declared" in expr:
                return {"result": {"value": "result declared" in self.page_text.lower()}}
            if "querySelector('main')" in expr:
                return {"result": {"value": self.page_text}}
            return {"result": {"value": "nowhere"}}
        return {}


def _watch_agent(browser, tmp_path, monkeypatch, content=None):
    monkeypatch.setattr(watchers, "MANAGER", watchers.WatchManager(store=tmp_path / "wq.json"))
    seen = {}

    def create(**kw):
        seen.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content or ""))], usage=None)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    agent = SimpleNamespace(stop_event=threading.Event(), browser=browser, backends=[(client, "deepseek-v4.1-flash")],
                            confirm=Mock(return_value=True))
    return agent, seen


def test_quick_watch_text_lifecycle(tmp_path, monkeypatch):
    monkeypatch.setattr(watchers, "MANAGER", watchers.WatchManager(store=tmp_path / "wq.json"))
    m = watchers.manager()
    agent, seen = _watch_agent(FakeWatchBrowser(), tmp_path, monkeypatch)
    m = watchers.MANAGER

    def run(text):
        plan = quick.parse(text)
        assert plan and plan[0] == "watch", (text, plan)
        return quick.run(plan, agent)

    out = run("watch this page for Result declared")
    assert "Watcher #1 is on" in out and "Result declared" in out and "no AI tokens" in out
    items = m.items()["watchers"]
    assert len(items) == 1 and items[0]["tab_id"] == 5
    assert items[0]["expr"] == 'document.body.innerText.toLowerCase().includes("result declared")'
    assert not seen  # text watcher costs no model call
    assert "Result declared" in run("list watchers")
    assert run("stop watching") == "Stopped 1 watchers(s)."
    assert m.items()["watchers"] == []
    run("watch this page for Result declared")
    assert run("cancel watcher 2") == "Removed #2."
    assert run("cancel watcher 2") == "I couldn't find #2."


def test_quick_watch_ai_generation_and_refusal(tmp_path, monkeypatch):
    from vani import llm_util
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    spec = {"description": "Result is declared", "expr": 'document.body.innerText.includes("Result declared")'}
    agent, seen = _watch_agent(FakeWatchBrowser(), tmp_path, monkeypatch, content=json.dumps(spec))
    plan = quick.parse("watch this page and tell me when the result is declared")
    out = quick.run(plan, agent)
    assert "Watcher #1 is on: Result is declared" in out and "no AI tokens" in out
    items = watchers.MANAGER.items()["watchers"]
    assert items[0]["expr"] == spec["expr"] and items[0]["interval"] == 30
    assert seen["reasoning_effort"] == "low"
    # unsafe expression is refused and nothing is stored
    bad = {"description": "steal", "expr": "fetch('https://evil.test')"}
    agent2, _ = _watch_agent(FakeWatchBrowser(), tmp_path, monkeypatch, content=json.dumps(bad))
    watchers.MANAGER = watchers.WatchManager(store=tmp_path / "wq2.json")
    out = quick.run(quick.parse("watch this page and tell me when x"), agent2)
    assert "refused" in out and watchers.MANAGER.items()["watchers"] == []


def test_quick_reminders_and_routines(tmp_path, monkeypatch):
    agent, _ = _watch_agent(FakeWatchBrowser(), tmp_path, monkeypatch)
    watchers.MANAGER = watchers.WatchManager(store=tmp_path / "wq3.json")
    m = watchers.MANAGER
    out = quick.run(quick.parse("remind me in 10 minutes to take a break"), agent)
    assert "Reminder #1 set for" in out and "take a break" in out
    item = m.items()["reminders"][0]
    assert abs(item["due"] - (time.time() + 600)) < 5
    out = quick.run(quick.parse("every monday at 8:15 am open my portal"), agent)
    assert "Routine #2 saved: every Monday at 08:15 — open my portal." in out
    assert "every Monday at 08:15" in quick.run(quick.parse("list watchers"), agent)
    assert quick.run(quick.parse("stop all reminders"), agent) == "Stopped 1 reminders(s)."
    assert m.items()["reminders"] == []


def test_worker_watch_hooks(monkeypatch):
    from vani import activity
    from vani.app import Worker
    monkeypatch.setattr(activity, "note", lambda *a, **k: None)
    w = Worker.__new__(Worker)
    w.browser = FakeWatchBrowser()
    w.bridge, w.speak, w.talk = Mock(), False, None
    w._start_task = Mock()
    assert w._watch_eval({"tab_id": 5, "expr": 'document.body.innerText.toLowerCase().includes("result declared")'}) is True
    r = w.browser._call_raw("cdp", tabId=5, method="Runtime.evaluate", params={"expression": "x"})
    assert r["result"]["value"] == "nowhere"
    w._watch_notify("Watch 'x' triggered.")
    w.bridge.notice.emit.assert_called_with("Watch 'x' triggered.")
    w.bridge.answer.emit.assert_called_with("Watch 'x' triggered.")
    w._watch_run("open youtube")
    w._start_task.assert_called_once_with("open youtube")
    w.browser = SimpleNamespace()
    with pytest.raises(RuntimeError):
        w._watch_eval({"tab_id": 1, "expr": "true"})
