"""Recorded workflows: catch actions during learning, never store typed text, replay with slots and confirmations."""
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import quick, workflows


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(workflows, "STORE", tmp_path / "workflows.json")
    workflows._ACTIVE = None
    workflows._REPLAYING = False
    yield
    workflows._ACTIVE = None
    workflows._REPLAYING = False


class FakeBrowser:
    def __init__(self, elements=None):
        self.elements = elements if elements is not None else [
            {"id": 1, "label": 'text "Roll number" placeholder="Roll number"'},
            {"id": 2, "label": 'button "Submit Results"'},
        ]
        self.calls = []
        self.url = ""

    def _label(self, eid):
        return next((e["label"] for e in self.elements if e["id"] == eid), "")

    def state(self):
        return f"URL: {self.url}\nVisible interactive elements:\n" + "\n".join(f'[{e["id"]}] {e["label"]}' for e in self.elements)

    def navigate(self, url):
        self.calls.append(("navigate", url))
        self.url = url
        workflows.capture({"op": "navigate", "url": url})
        return f"Opened {url}"

    def new_tab(self, url=""):
        self.calls.append(("new_tab", url))
        workflows.capture({"op": "new_tab", "url": url})
        return "Opened a new tab."

    def click(self, eid):
        label = self._label(eid)
        self.calls.append(("click", eid, label))
        workflows.capture({"op": "click", "target": label})
        return "Clicked."

    def type_text(self, eid, text, press_enter=False):
        label = self._label(eid)
        self.calls.append(("type_text", eid, text, bool(press_enter)))
        workflows.capture({"op": "type_text", "target": label, "text": text, "press_enter": bool(press_enter)})
        return "Typed."

    def select_option(self, eid, option):
        label = self._label(eid)
        self.calls.append(("select_option", eid, option))
        workflows.capture({"op": "select_option", "target": label, "option": option})
        return f"Selected {option}."

    def press_key(self, key):
        self.calls.append(("press_key", key))
        workflows.capture({"op": "press_key", "key": key})
        return f"Pressed {key}."

    def scroll(self, direction="down"):
        self.calls.append(("scroll", direction))
        workflows.capture({"op": "scroll", "direction": direction})
        return f"Scrolled {direction}."

    def go_back(self):
        self.calls.append(("go_back",))
        workflows.capture({"op": "go_back"})
        return "Went back."


def test_recording_captures_steps_without_saving_typed_text():
    assert workflows.start("Results Check") == "results check"
    with pytest.raises(ValueError):
        workflows.start("another")  # already learning
    b = FakeBrowser()
    assert b.navigate("https://portal.test/results").startswith("Opened")
    b.type_text(1, "2024CS101")
    b.click(2)
    entry = workflows.stop()
    assert entry["name"] == "results check"
    assert [s["op"] for s in entry["steps"]] == ["navigate", "type_text", "click"]
    type_step = entry["steps"][1]
    assert type_step["slot"] == "input1" and type_step["text"] == "{{input1}}"
    assert type_step["target"] == 'text "Roll number" placeholder="Roll number"'
    raw = workflows.STORE.read_text(encoding="utf-8")
    assert "2024CS101" not in raw  # typed text is never saved
    rows = workflows.list_workflows()
    assert rows == [{"name": "results check", "steps": 3, "updated": entry["updated"], "slots": ["input1"]}]
    assert workflows.is_recording() is None


def test_capture_ignored_outside_learning_and_replay():
    b = FakeBrowser()
    b.navigate("https://portal.test/")  # not learning: ignored
    workflows.start("x")
    workflows._REPLAYING = True
    b.click(2)
    workflows._REPLAYING = False
    with pytest.raises(ValueError, match="No browser steps"):
        workflows.stop()
    assert workflows.get("x") is None and workflows.is_recording() is None


def test_cancel_rename_multiple_slots_and_persistence():
    b = FakeBrowser()
    workflows.start("first")
    b.navigate("https://a.test/")
    assert workflows.cancel() == 1 and workflows.get("first") is None
    workflows.start("first")
    b.navigate("https://a.test/")
    b.type_text(1, "secret-one")
    b.type_text(1, "secret-two", press_enter=True)
    entry = workflows.stop(rename="Second Name")
    assert entry["name"] == "second name"
    assert workflows._needed_slots(entry["steps"]) == ["input1", "input2"]
    raw = workflows.STORE.read_text(encoding="utf-8")
    assert "secret-one" not in raw and "secret-two" not in raw
    assert workflows.get("SECOND name")["name"] == "second name"
    assert workflows.delete("Second Name") is True and workflows.delete("Second Name") is False


def test_quick_run_workflow_substitutes_slots_and_confirms():
    b = FakeBrowser()
    workflows.start("results check")
    b.navigate("https://portal.test/results")
    b.type_text(1, "ignored")
    b.click(2)
    workflows.stop()
    replay_b = FakeBrowser()
    replay_b.url = "https://portal.test/"
    agent = SimpleNamespace(browser=replay_b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    plan = quick.parse("run workflow results check with AbC123")
    assert plan == ("workflow", ("run", "results check with AbC123", None))
    out = quick.run(plan, agent)
    assert out == "Ran workflow 'results check': 3 step(s) done."
    assert replay_b.calls == [("navigate", "https://portal.test/results"), ("type_text", 1, "AbC123", False),
                              ("click", 2, 'button "Submit Results"')]  # value case preserved
    agent.confirm.assert_called_once()
    assert "Submit Results" in agent.confirm.call_args.args[0]
    # replay did not record itself
    assert len(workflows.get("results check")["steps"]) == 3


def test_quick_workflow_lifecycle_and_messages(capsys=None):
    b = FakeBrowser()
    agent = SimpleNamespace(browser=b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    run = lambda text: quick.run(quick.parse(text), agent)
    assert "Learning 'results check'" in run("learn this as results check")
    b.navigate("https://portal.test/results")
    b.type_text(1, "2024CS101")
    out = run("save learning")
    assert "Saved workflow 'results check' with 2 step(s)" in out and "run workflow results check" in out
    assert "results check (2 steps, needs: input1)" in run("list workflows")
    assert "needs a value" in run("run workflow results check")
    assert "Ran workflow 'results check': 2 step(s) done." in run("run workflow results check for 2024CS101")
    assert "Cancelled learning" in run("cancel learning")
    assert run("delete workflow results check") == "Deleted workflow 'results check'."
    assert "don't know a workflow" in run("run workflow results check")
    assert "No workflows are saved yet" in run("list workflows")
    assert quick.parse("learn this")[0] == "invalid"


def test_replay_declined_risky_click_stops_before_clicking():
    b = FakeBrowser()
    workflows.start("risky")
    b.navigate("https://portal.test/")
    b.click(2)
    workflows.stop()
    replay_b = FakeBrowser()
    agent = SimpleNamespace(browser=replay_b, stop_event=threading.Event(), confirm=Mock(return_value=False))
    out = quick.run(quick.parse("run workflow risky"), agent)
    assert out.startswith("Cancelled before step 2") and "Nothing was clicked" in out
    assert [c[0] for c in replay_b.calls] == ["navigate"]


def test_replay_missing_element_reports_step_and_stops():
    b = FakeBrowser()
    workflows.start("needs button")
    b.navigate("https://portal.test/")
    b.click(2)
    workflows.stop()
    replay_b = FakeBrowser(elements=[{"id": 1, "label": 'text "Roll number"'}])
    agent = SimpleNamespace(browser=replay_b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("run workflow needs button"), agent)
    assert out.startswith("Workflow 'needs button' stopped at step 2 (click): could not find")
    assert replay_b.calls == [("navigate", "https://portal.test/")]


def test_multi_slot_named_values_and_url_slots():
    b = FakeBrowser()
    workflows.start("pair form")
    b.navigate("https://portal.test/search?q={{query}}")
    b.type_text(1, "a")
    b.type_text(1, "b")
    workflows.stop()
    replay_b = FakeBrowser()
    agent = SimpleNamespace(browser=replay_b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("run workflow pair form with query=python, input1=first, input2=second"), agent)
    assert out == "Ran workflow 'pair form': 3 step(s) done."
    assert replay_b.calls[0] == ("navigate", "https://portal.test/search?q=python")
    assert replay_b.calls[1][2] == "first" and replay_b.calls[2][2] == "second"
    # missing one of two slots is reported clearly
    assert "needs a value" in quick.run(quick.parse("run workflow pair form with plainvalue"), agent)


def test_find_element_id_matching():
    state = 'URL: https://x.test/\n[1] text "Name" value="A"\n[2] button "Next"\n[3] button "Next"\n[4] link "Help"'
    assert workflows.find_element_id(state, 'button "Next"') == 2
    assert workflows.find_element_id(state, 'button "Next"', 1) == 3
    assert workflows.find_element_id(state, '"Help"') == 4
    assert workflows.find_element_id(state, "Name") == 1  # label-only fallback
    with pytest.raises(LookupError):
        workflows.find_element_id(state, 'button "Missing"')


def test_record_and_replay_other_step_types(monkeypatch):
    b = FakeBrowser(elements=[{"id": 1, "label": 'button "Submit"'}, {"id": 2, "label": 'combobox "Sort by"'}])
    workflows.start("mixed steps")
    b.new_tab("https://portal.test/")
    b.select_option(2, "Newest")
    b.press_key("Enter")
    b.scroll("down")
    b.go_back()
    entry = workflows.stop()
    assert [s["op"] for s in entry["steps"]] == ["new_tab", "select_option", "press_key", "scroll", "go_back"]

    # add a literal wait step to the saved workflow
    data = workflows._load()
    data["mixed steps"]["steps"].append({"op": "wait", "seconds": 0.01})
    workflows._save(data)
    monkeypatch.setattr(workflows.time, "sleep", lambda s: None)
    replay_b = FakeBrowser(elements=[{"id": 2, "label": 'combobox "Sort by"'}])
    agent = SimpleNamespace(browser=replay_b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("run workflow mixed steps"), agent)
    assert out == "Ran workflow 'mixed steps': 6 step(s) done."
    assert replay_b.calls == [("new_tab", "https://portal.test/"), ("select_option", 2, "Newest"),
                              ("press_key", "Enter"), ("scroll", "down"), ("go_back",)]
    # capture during replay is ignored, so slots/steps did not change
    assert len(workflows.get("mixed steps")["steps"]) == 6


class FakeDesktop:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def _ret(self, op):
        if op in self.fail:
            return self.fail[op]
        return "ok"

    def open_app(self, name, target=""):
        self.calls.append(("open_app", name, target))
        return self._ret("open_app")

    def focus(self, title):
        self.calls.append(("focus", title))
        return self._ret("focus")

    def click_name(self, name, double=False):
        self.calls.append(("click_name", name, double))
        return self._ret("click_name")

    def type_into(self, i, text, enter=False):
        self.calls.append(("type_into", i, text, enter))
        return self._ret("type_into")

    def keys(self, keys):
        self.calls.append(("keys", keys))
        return self._ret("keys")

    def pick_file(self, path):
        self.calls.append(("pick_file", path))
        return self._ret("pick_file")


def _wire_desktop(monkeypatch, fake):
    import contextlib
    monkeypatch.setattr(workflows, "_desk_session", lambda: contextlib.nullcontext(fake))


def test_desktop_workflow_recording_hides_typed_text(monkeypatch):
    workflows.start("desktop note")
    workflows.capture({"op": "desk_open", "name": "Notepad", "target": ""})
    workflows.capture({"op": "desk_click", "target": 'Button "New"', "double": False})
    workflows.capture({"op": "desk_type", "target": 'Edit "Text editor"', "text": "Secret Notes 123", "press_enter": True})
    workflows.capture({"op": "desk_keys", "keys": "ctrl+s"})
    entry = workflows.stop()
    assert [s["op"] for s in entry["steps"]] == ["desk_open", "desk_click", "desk_type", "desk_keys"]
    assert entry["steps"][2]["text"] == "{{input1}}" and entry["steps"][2]["slot"] == "input1"
    raw = workflows.STORE.read_text(encoding="utf-8")
    assert "Secret Notes 123" not in raw and "{{input1}}" in raw
    assert workflows.needs_browser(entry) is False
    assert workflows.list_workflows()[0]["slots"] == ["input1"]


def test_desktop_workflow_replays_without_chrome(monkeypatch):
    workflows.start("desktop note")
    workflows.capture({"op": "desk_open", "name": "Notepad", "target": ""})
    workflows.capture({"op": "desk_click", "target": 'Button "New"', "double": False})
    workflows.capture({"op": "desk_type", "target": 'Edit "Text editor"', "text": "ignored", "press_enter": True})
    workflows.capture({"op": "desk_keys", "keys": "ctrl+s"})
    workflows.capture({"op": "desk_pick_file", "path": "C:/tmp/out.txt"})
    workflows.stop()
    fake = FakeDesktop()
    _wire_desktop(monkeypatch, fake)
    agent = SimpleNamespace(browser=None, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("run workflow desktop note with Alice"), agent)
    assert out == "Ran workflow 'desktop note': 5 step(s) done."
    assert fake.calls == [("open_app", "Notepad", ""), ("click_name", "Button 'New'", False),
                          ("click_name", "Edit 'Text editor'", False), ("type_into", None, "Alice", True),
                          ("keys", "ctrl+s"), ("pick_file", "C:/tmp/out.txt")]
    assert not agent.confirm.called  # none of these labels are risky


def test_desktop_workflow_risky_click_needs_confirm(monkeypatch):
    workflows.start("desk risky")
    workflows.capture({"op": "desk_click", "target": 'Button "Delete"', "double": False})
    workflows.stop()
    fake = FakeDesktop()
    _wire_desktop(monkeypatch, fake)
    agent = SimpleNamespace(browser=None, stop_event=threading.Event(), confirm=Mock(return_value=False))
    out = quick.run(quick.parse("run workflow desk risky"), agent)
    assert out.startswith("Cancelled before step 1") and fake.calls == [] and agent.confirm.called


def test_desktop_workflow_failure_reports_step(monkeypatch):
    workflows.start("desk fail")
    workflows.capture({"op": "desk_open", "name": "Notepad", "target": ""})
    workflows.capture({"op": "desk_focus", "title": "Missing Window"})
    workflows.stop()
    fake = FakeDesktop(fail={"focus": "FAILED: no open window matches"})
    _wire_desktop(monkeypatch, fake)
    agent = SimpleNamespace(browser=None, stop_event=threading.Event(), confirm=lambda q: True)
    out = quick.run(quick.parse("run workflow desk fail"), agent)
    assert out.startswith("Workflow 'desk fail' stopped at step 2 (desk_focus): FAILED")


def test_mixed_workflow_needs_browser_and_blocks_without_one(monkeypatch):
    workflows.start("mixed")
    workflows.capture({"op": "navigate", "url": "https://a.test/"})
    workflows.capture({"op": "desk_keys", "keys": "enter"})
    entry = workflows.stop()
    assert workflows.needs_browser(entry) is True
    agent = SimpleNamespace(browser=None, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("run workflow mixed"), agent)
    assert out == "I need Chrome to run this workflow."
    assert not agent.confirm.called


def test_agent_records_desktop_steps_during_learning(monkeypatch):
    from vani import app_memory, agent as agent_mod
    monkeypatch.setattr(app_memory, "recall", lambda *a, **k: "")
    monkeypatch.setattr(app_memory, "save", lambda *a, **k: None)
    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a._mode, a._command, a._app_steps, a._unverified, a._failed = "browser", "do it", [], [], []
    a._app_in = ""
    responses = {"label_of": 'Edit "Name"', "type_into": "Typed.", "open_app": "Opened Notepad.",
                 "app_name": "Notepad", "click_name": "Clicked."}
    a._desk_call = lambda method, *args: responses.get(method, "ok")
    workflows.start("agent desktop")
    assert a._execute_app("app_open", {"name": "Notepad", "target": ""}) == "Opened Notepad."
    assert a._execute_app("app_type", {"id": 1, "text": "Private Text", "press_enter": False}) == "Typed."
    a._execute_app("app_keys", {"keys": "ctrl+s"})
    a._execute_app("app_pick_file", {"path": "C:/tmp/a.txt"})
    entry = workflows.stop()
    assert [s["op"] for s in entry["steps"]] == ["desk_open", "desk_type", "desk_keys", "desk_pick_file"]
    assert entry["steps"][1]["text"] == "{{input1}}"
    raw = workflows.STORE.read_text(encoding="utf-8")
    assert "Private Text" not in raw


def test_replay_unknown_and_stopped():
    agent = SimpleNamespace(browser=FakeBrowser(), stop_event=threading.Event(), confirm=lambda q: True)
    out = quick.run(quick.parse("run workflow nope"), agent)
    assert "don't know a workflow called 'nope'" in out
    b = FakeBrowser()
    workflows.start("x")
    b.navigate("https://a.test/")
    workflows.stop()
    agent.stop_event.set()
    assert quick.run(quick.parse("run workflow x"), agent) == "Stopped."
