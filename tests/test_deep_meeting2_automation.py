"""Meeting Companion 2.0 (modes, speaker labels, summaries, action items, mock interview, system audio),
manual desktop recording/replay, event triggers, workspaces, and the plugin sandbox."""
import json
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vani import commands, features, llm_util, meeting, meeting2, plugins, quick, recorder, second_brain, triggers, workspaces


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(meeting, "MEETING_DIR", env_sandbox / "meetings")
    monkeypatch.setattr(meeting2, "INTERVIEW_FILE", env_sandbox / "interview.json")
    monkeypatch.setattr(second_brain, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(recorder, "REC_DIR", env_sandbox / "recordings")
    monkeypatch.setattr(triggers, "FILE", env_sandbox / "triggers.json")
    monkeypatch.setattr(workspaces, "FILE", env_sandbox / "workspaces.json")
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    return env_sandbox


# ---------------- meeting 2.0 ----------------
def test_speaker_tracker_diarization_and_audio_helpers():
    tr = meeting2.SpeakerTracker()
    t = np.arange(0, 1.0, 1 / 16000)
    low = (0.3 * np.sin(2 * np.pi * 120 * t)).astype(np.float32)
    high = (0.3 * np.sin(2 * np.pi * 310 * t)).astype(np.float32)
    assert tr.assign(low) == "Speaker 1"
    assert tr.assign(high) == "Speaker 2"
    assert tr.assign(low) == "Speaker 1" and tr.assign(high) == "Speaker 2"
    # silence / tiny audio keeps the fallback label
    assert tr.assign(np.zeros(480, dtype=np.float32), fallback="Speaker 9") == "Speaker 9"
    assert tr.assign(np.zeros(100, dtype=np.float32), fallback="Speaker ?") == "Speaker ?"
    assert tr.features(np.zeros(100, dtype=np.float32)) is None
    # max speakers cap
    tr2 = meeting2.SpeakerTracker(max_speakers=1)
    assert tr2.assign(low) == "Speaker 1" and tr2.assign(high) == "Speaker 1"
    # audio downmix + resample
    stereo = np.zeros((480, 2), dtype=np.float32)
    stereo[:, 0] = 0.5; stereo[:, 1] = -0.5
    mono = meeting2.to_mono16k(stereo, 16000)
    assert mono.shape == (480,) and np.allclose(mono, 0.0)
    assert meeting2.to_mono16k(np.ones((960, 1), dtype=np.float32), 32000).shape == (480,)
    assert meeting2.to_mono16k(np.full((100,), 2.0, dtype=np.float32), 16000).max() <= 1.0
    # modes
    assert set(meeting2.MODE_SYSTEM) >= {"meeting", "interview", "lecture", "sales", "hinglish"}
    assert meeting2.mode_from_text("start my interview mode") == "interview"
    assert meeting2.mode_from_text("class lecture") == "lecture" and meeting2.mode_from_text("nothing") is None


def test_summary_actions_and_companion_v2_notes(iso):
    turns = [(0.0, "Speaker 1", "Welcome everyone. Today we discuss the launch plan."),
             (1.0, "Speaker 1", "We will send the report by Friday. Thanks for joining."),
             (2.0, "Speaker 2", "I need to schedule a follow up with the client tomorrow."),
             (3.0, "Speaker 2", "Great, let's move on.")]
    acts = meeting2.extract_actions(turns)
    assert any("send the report" in a for a in acts) and any("schedule a follow up" in a for a in acts)
    assert not any(a.startswith("Great") for a in acts)
    summary = meeting2.local_summary(turns)
    assert "**Speaker 1:**" in summary and "**Speaker 2:**" in summary and "launch plan" in summary
    assert meeting2.local_summary([]) == "- (no clear content to summarize)"

    # MeetingCompanionV2 with diarization, summarizer stub, answers and notes
    seen_t, seen_a, status, sent, summarized = [], [], [], [], []
    answers = iter(["Photosynthesis converts light into glucose.", "Mention the Calvin cycle too."])

    def chat(messages, max_tokens=340):
        sent.append(messages)
        return next(answers, "ok")

    def summer(messages, max_tokens=500):
        summarized.append(messages)
        return "- The team discussed photosynthesis and the launch."

    comp = meeting2.MeetingCompanionV2(transcriber=lambda a: "unused", chat=chat, mode="interview",
                                       on_transcript=seen_t.append, on_answer=lambda a, q: seen_a.append((q, a)),
                                       on_status=status.append, summarizer=summer, notes_dir=iso / "meetings",
                                       min_answer_gap=0)
    assert comp.system == meeting2.MODE_SYSTEM["interview"]
    comp.handle_text("Today we discuss photosynthesis in plants.", speaker="Speaker 1")
    comp.handle_text("What is photosynthesis?", speaker="Speaker 2")
    deadline = time.time() + 2
    while time.time() < deadline and not seen_a:
        time.sleep(0.02)
    assert seen_a and "glucose" in seen_a[0][1]
    assert sent and sent[0][0]["content"] == meeting2.MODE_SYSTEM["interview"]
    assert "Speaker 1: Today we discuss" in sent[0][1]["content"] and "Speaker 2: What is photosynthesis?" in sent[0][1]["content"]
    comp.handle_text("We will send the summary by Friday.", speaker="Speaker 2")
    # audio transcription path labels the speaker
    comp._transcribe((np.sin(2 * np.pi * 150 * np.arange(0, 0.6, 1 / 16000)) * 0.3).astype(np.float32))
    assert comp.turns and comp.turns[-1][1].startswith("Speaker ")
    res = comp.stop()
    assert res["path"] and "Meeting notes" not in res["path"] and res["actions"] >= 1 and res.get("mode") == "interview"
    notes = open(res["path"], encoding="utf-8").read()
    assert "# Meeting / lecture notes — interview mode" in notes and "## Summary" in notes
    assert "The team discussed photosynthesis" in notes and "## Action items" in notes
    assert "- [ ] We will send the summary by Friday." in notes
    assert "**Speaker 1:**" in notes and "## Transcript" in notes and "## Suggested answers" in notes
    assert summarized and "Speaker 2: What is photosynthesis?" in summarized[0][1]["content"]
    # notes are ingested into the Second Brain
    assert second_brain.search("photosynthesis launch") or second_brain.search("Calvin cycle") or second_brain.search("photosynthesis")

    # diarization off: plain transcript, no speaker labels
    comp2 = meeting2.MeetingCompanionV2(transcriber=lambda a: "", chat=lambda m, max_tokens=340: "answer",
                                        diarize=False, notes_dir=iso / "meetings")
    comp2.handle_text("No labels here for this meeting.")
    res2 = comp2.stop()
    plain_notes = open(res2["path"], encoding="utf-8").read()
    assert "No labels here for this meeting." in plain_notes and "**Speaker 1:**" not in plain_notes
    assert "**Speaker ?:**" not in plain_notes


def test_system_audio_source_and_loopback(monkeypatch):
    monkeypatch.setattr(meeting2, "loopback_device", lambda: None)
    assert meeting2.system_audio_available() is False
    blocks = []
    src = meeting2.SystemAudioSource(blocks.append)
    assert src.start() is False and "no speaker loopback" in src.error and not src.alive

    class FakeRec:
        def record(self, numframes):
            return np.full((numframes, 1), 0.25, dtype=np.float32)

    class FakeDev:
        def recorder(self, **kw):
            assert kw["samplerate"] == 16000 and kw["channels"] == 1
            return self

        def __enter__(self):
            return FakeRec()

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(meeting2, "loopback_device", lambda: FakeDev())
    assert meeting2.system_audio_available() is True
    got = []
    src = meeting2.SystemAudioSource(lambda blk: got.append(blk))
    assert src.start() is True and src.alive
    deadline = time.time() + 2
    while time.time() < deadline and len(got) < 3:
        time.sleep(0.02)
    src.stop()
    assert len(got) >= 3 and got[0].shape == (meeting.BLOCK,) and abs(float(got[0][0]) - 0.25) < 0.01
    assert src.blocks >= 3 and not src.alive


def test_mock_interview_ai_local_and_commands(iso, monkeypatch):
    # AI-planned questions + scored answers
    calls = []

    def fake_chat(agent, messages, **kw):
        calls.append(messages)
        sysmsg = messages[0]["content"]
        if "mock interview questions" in sysmsg.lower():
            return "1. Explain Python decorators.\n2. How do you debug a slow SQL query?"
        if "interview coach" in sysmsg.lower():
            return "SCORE: 8\nGood concrete example with numbers; add the trade-off you chose."
        return "General answer."

    agent = SimpleNamespace(backends=[(Mock(), "m")])
    monkeypatch.setattr(llm_util, "chat", fake_chat)
    out = meeting2.mock_start("backend developer", agent, n=2)
    assert "Mock interview started for backend developer (2 questions)" in out and "Explain Python decorators" in out
    assert "mock interview — backend developer (1/2)".replace("mock", "Mock") in meeting2.mock_status()
    out = meeting2.mock_answer("I use decorators to wrap functions, for example logging 3 endpoints and saving 40 ms.", agent)
    assert "Feedback (8/10)" in out and "Good concrete example" in out and "Question 2: How do you debug" in out
    out = meeting2.mock_answer("I run EXPLAIN ANALYZE, add an index and cut query time from 2s to 50ms.", agent)
    assert "Feedback (8/10)" in out and "Mock interview finished: average 8.0/10" in out
    files = list((iso / "meetings").glob("interview-*.md"))
    assert files and "Average score: 8.0/10 (2/2 answered)" in files[0].read_text(encoding="utf-8")
    assert "reply to" not in meeting2.mock_status().lower() and "No mock interview running" in meeting2.mock_status()
    # local fallback without AI
    monkeypatch.setattr(llm_util, "chat", lambda *a, **k: "")
    out = meeting2.mock_start("data analyst", None, n=2)
    assert "Mock interview started" in out and "Tell me about yourself" in out
    assert "Tell me your answer" in meeting2.mock_answer("no", None)
    out = meeting2.mock_answer("I built a Python dashboard with 4 charts and reduced reporting time by 60% because I tested it carefully.", None)
    assert "Feedback (" in out and ("/10" in out)
    out = meeting2.mock_answer("In my project I led the team to clean 5000 rows and improved accuracy by 15 percent so reports were trusted.", None)
    assert "Mock interview finished" in out
    # commands
    assert quick.parse("start mock interview for backend developer") == ("meeting2", ("mock_start", "backend developer", None))
    assert quick.parse("my answer: I built an API") == ("meeting2", ("mock_answer", "I built an API", None))
    assert quick.parse("end mock interview") == ("meeting2", ("mock_finish", None, None))
    assert quick.parse("start interview mode") == ("meeting", "start:interview")
    assert quick.parse("start sales mode") == ("meeting", "start:sales")
    assert quick.parse("start hinglish mode") == ("meeting", "start:hinglish")
    out = quick.run(quick.parse("start mock interview for tester"), None)
    assert "Mock interview started for tester" in out
    out = quick.run(quick.parse("my answer: I have two years of testing APIs with pytest and found 30 bugs."), None)
    assert "Feedback (" in out
    out = quick.run(quick.parse("end mock interview"), None)
    assert "Mock interview finished" in out
    monkeypatch.setenv("VANI_MOCK_INTERVIEW", "false")
    assert "off" in meeting2.mock_start("x", None).lower() and "off" in quick.run(quick.parse("start mock interview"), None).lower()


# ---------------- recorder ----------------
def test_recorder_pure_steps_wait_and_replay(iso, monkeypatch):
    monkeypatch.setattr(recorder.time, "sleep", lambda s: None)  # replay wait steps don't slow the test
    clock = [1000.0]
    r = recorder.Recorder("login flow", now=lambda: clock[0])
    for ch in "hithere":
        r.key(ch)
    r.key("space"); r.key("y"); r.key("backspace"); r.key("x"); r.key("enter")
    clock[0] += 3.2
    r.click(100, 200)
    r.key("ctrl", True); r.key("s"); r.key("ctrl", False)
    r.click(150, 250, "right", True)
    r.key("left")
    rec = r.stop()
    types = [s["type"] for s in rec["steps"]]
    assert types == ["type", "wait", "click", "key", "click", "key"]
    assert rec["steps"][0] == {"type": "type", "text": "hithere x", "enter": True}
    assert rec["steps"][1] == {"type": "wait", "seconds": 3.2}
    assert rec["steps"][2] == {"type": "click", "x": 100, "y": 200, "button": "left", "double": False}
    assert rec["steps"][3]["keys"] == "ctrl+s"
    assert rec["steps"][4]["double"] is True and rec["steps"][4]["button"] == "right"
    assert rec["steps"][5]["keys"] == "left"
    assert rec["duration_s"] == 3.2 and rec["name"] == "login flow"
    assert "type 'hithere x' + Enter" in r.text() and "key ctrl+s" in r.text()
    # empty enter becomes a key step; shift+enter a hotkey; backspace alone a key
    r2 = recorder.Recorder("k")
    r2.key("enter"); r2.key("backspace"); r2.key("shift", True); r2.key("enter"); r2.key("shift", False); r2.key("tab")
    st = r2.stop()["steps"]
    assert [s.get("keys") for s in st] == ["enter", "backspace", "shift+enter", "tab"]
    assert recorder.Recorder("e").stop()["steps"] == []
    # replay with injected actions
    path = recorder.save_recording(rec)
    assert path.is_file() and recorder.get_recording("login flow")["name"] == "login flow"
    assert [x["name"] for x in recorder.list_recordings()] == ["login flow"]
    acts = []
    out = recorder.replay("login flow", click=lambda *a: acts.append(("click", a)), type_text=lambda *a: acts.append(("type", a)),
                          press_key=lambda *a: acts.append(("key", a)), confirm=lambda q: True)
    assert "Replayed 'login flow': 6 step(s)" in out
    assert acts[0] == ("type", ("hithere x", True)) and acts[1] == ("click", (100, 200, "left", False))
    assert acts[2] == ("key", ("ctrl+s",)) and acts[3] == ("click", (150, 250, "right", True))
    # confirmation False cancels; stop_event stops early
    acts2 = []
    assert "Cancelled" in recorder.replay("login flow", confirm=lambda q: False, click=lambda *a: acts2.append(a))
    assert acts2 == []
    ev = threading.Event(); ev.set()
    assert "Stopped replay" in recorder.replay("login flow", stop_event=ev, click=lambda *a: acts2.append(a))
    assert "No recording called" in recorder.replay("missing", confirm=lambda q: True)
    # commands parse/run without starting real hooks
    assert quick.parse("record my actions as login flow") == ("recorder", ("start", "login flow", None))
    assert quick.parse("stop action recording") == ("recorder", ("stop", None, None))
    assert quick.parse("replay recording login flow") == ("recorder", ("replay", "login flow", None))
    listing = quick.run(quick.parse("list recordings"), None)
    assert "login flow" in listing
    show = quick.run(quick.parse("show recording login flow"), None)
    assert "hithere x" in show
    assert recorder.run("stop").startswith("I am not recording")
    assert "Deleted recording" in recorder.run("delete", "login flow") and recorder.get_recording("login flow") is None
    assert "No recording called" in recorder.run("delete", "login flow")
    monkeypatch.setenv("VANI_DESKTOP_RECORDING", "false")
    assert "off" in recorder.replay("x").lower() and "off" in quick.run(quick.parse("list recordings"), None).lower()


# ---------------- triggers ----------------
def test_triggers_all_kinds_cooldown_and_validation(iso, monkeypatch):
    probes = {"downloads": lambda: set(), "battery": lambda: (80, False), "wifi_up": lambda: True,
              "processes": lambda: set(), "clipboard": lambda: "a"}
    fired = []
    eng = triggers.TriggerEngine(file=iso / "triggers.json", runner=lambda cmd, t: fired.append((cmd, t["kind"])), probes=probes)
    triggers.add_trigger("downloads", "pdf", "open pdf", cooldown_s=10, file=eng.file)
    triggers.add_trigger("battery_below", "20", "charge reminder", cooldown_s=10, file=eng.file)
    triggers.add_trigger("battery_full", "", "unplug charger", cooldown_s=10, file=eng.file)
    triggers.add_trigger("wifi_disconnected", "", "switch to hotspot", cooldown_s=10, file=eng.file)
    triggers.add_trigger("wifi_connected", "", "sync files", cooldown_s=10, file=eng.file)
    triggers.add_trigger("app_launch", "code", "open dashboard", cooldown_s=10, file=eng.file)
    triggers.add_trigger("clipboard_change", "secret", "clear clipboard", cooldown_s=10, file=eng.file)
    ts = triggers.list_triggers(eng.file)
    assert len(ts) == 7 and ts[0]["condition"] == ".pdf" and ts[5]["condition"] == "code"
    assert "when new download .pdf → open pdf" in triggers.describe(ts[0])
    texts = triggers.triggers_text(eng.file)
    assert "#1" in texts and "battery below 20%" in texts and "Wi-Fi disconnects" in texts and "code launches" in texts
    # first check primes baselines (no old downloads/processes fire)
    assert eng.check_once(now=1000.0) == [] and eng.primed
    # step 1: unrelated .png download does not fire; .pdf fires
    probes["downloads"] = lambda: {"new.png"}
    assert eng.check_once(now=1010.0) == []
    probes["downloads"] = lambda: {"new.png", "notes.pdf"}
    r = eng.check_once(now=1020.0)
    assert [(x["kind"], x["command"]) for x in r] == [("downloads", "open pdf")]
    # cooldown prevents refiring while the same event is still recent; a later new file fires again
    probes["downloads"] = lambda: {"new.png", "notes.pdf", "more.pdf"}
    assert eng.check_once(now=1025.0) == []
    probes["downloads"] = lambda: {"new.png", "notes.pdf", "more.pdf", "third.pdf"}
    assert [x["command"] for x in eng.check_once(now=1035.0)] == ["open pdf"]
    # step 2: battery drops below threshold, then full
    probes["battery"] = lambda: (15, False)
    assert [x["command"] for x in eng.check_once(now=1100.0)] == ["charge reminder"]
    assert eng.check_once(now=1110.0) == []
    probes["battery"] = lambda: (99, True)
    assert [x["command"] for x in eng.check_once(now=1200.0)] == ["unplug charger"]
    # step 3: wifi disconnect -> reconnect
    probes["wifi_up"] = lambda: False
    assert [x["command"] for x in eng.check_once(now=1300.0)] == ["switch to hotspot"]
    probes["wifi_up"] = lambda: True
    assert [x["command"] for x in eng.check_once(now=1400.0)] == ["sync files"]
    # step 4: app launch
    probes["processes"] = lambda: {"code.exe", "chrome.exe"}
    assert [x["command"] for x in eng.check_once(now=1500.0)] == ["open dashboard"]
    # step 5: clipboard changes without the substring -> no fire; with substring -> fires
    probes["clipboard"] = lambda: "hello"
    assert eng.check_once(now=1600.0) == []
    probes["clipboard"] = lambda: "my secret token"
    assert [x["command"] for x in eng.check_once(now=1700.0)] == ["clear clipboard"]
    assert len(fired) == 8
    # validation
    with pytest.raises(ValueError):
        triggers.add_trigger("weird", "", "x", file=eng.file)
    with pytest.raises(ValueError):
        triggers.add_trigger("battery_below", "150", "x", file=eng.file)
    with pytest.raises(ValueError):
        triggers.add_trigger("downloads", "", "", file=eng.file)
    t_ok = triggers.add_trigger("battery_full", "", "ok", file=eng.file)
    assert t_ok["condition"] == "" and triggers.remove_trigger(t_ok["id"], file=eng.file) is True
    assert triggers.remove_trigger("missing", file=eng.file) is False
    # feature off: check_once does nothing, commands report off
    monkeypatch.setenv("VANI_EVENT_TRIGGERS", "false")
    probes["downloads"] = lambda: {"brand-new.pdf"}
    assert eng.check_once(now=5000.0) == []
    assert "off" in triggers.run("list").lower()
    assert "off" in quick.run(quick.parse("when chrome opens do open dashboard"), None).lower()


def test_triggers_commands_and_default_engine(iso, monkeypatch):
    assert quick.parse("when a new pdf downloads do open the latest pdf") == ("triggers", ("add", "downloads|.pdf", "open the latest pdf"))
    assert quick.parse("when battery drops below 25% do remind me to charge") == ("triggers", ("add", "battery_below|25", "remind me to charge"))
    assert quick.parse("when the wifi disconnects do notify me") == ("triggers", ("add", "wifi_disconnected|", "notify me"))
    assert quick.parse("when chrome opens do open dashboard") == ("triggers", ("add", "app_launch|chrome", "open dashboard"))
    assert quick.parse("when the clipboard changes do save it") == ("triggers", ("add", "clipboard_change|", "save it"))
    out = quick.run(quick.parse("when a new docx downloads do open the latest file"), None)
    assert "Trigger saved" in out and "new download .docx" in out
    out = quick.run(quick.parse("when battery drops below 30% do remind me to charge"), None)
    assert "battery below 30%" in out
    listing = quick.run(quick.parse("list event triggers"), None)
    assert "#1" in listing and "docx" in listing and "#2" in listing
    out = quick.run(quick.parse("remove trigger 2"), None)
    assert "Removed trigger '2'" in out and len(triggers.list_triggers()) == 1
    assert "Removed trigger" in quick.run(quick.parse("remove trigger open the latest file"), None)
    assert "empty" in triggers.triggers_text().lower() or "No event triggers" in triggers.triggers_text()
    assert "No trigger matched" in triggers.run("remove", "unknown")
    # default engine (no triggers) is a harmless no-op
    eng = triggers.TriggerEngine(file=iso / "empty.json")
    assert eng.check_once() == []


# ---------------- workspaces ----------------
class _FB:
    def __init__(self):
        self.opened = []

    def _call_raw(self, kind):
        assert kind == "tabs"
        return {"active": 3, "tabs": [{"id": 1, "url": "https://a.example/", "title": "A"},
                                      {"id": 2, "url": "chrome://newtab", "title": "New"},
                                      {"id": 3, "url": "https://b.example/x", "title": "B"},
                                      {"id": 4, "url": "file:///c:/x.txt", "title": "File"}]}

    def new_tab(self, url):
        self.opened.append(url)
        return f"Opened {url}"


def test_workspaces_save_restore_auto_and_commands(iso, monkeypatch):
    monkeypatch.setattr(workspaces, "_visible_apps", lambda: [])  # never enumerate/launch real desktop apps in tests
    fb = _FB()
    ws = workspaces.save_workspace("study", fb, apps=[{"name": "Code.exe", "exe": "C:/nope/code.exe"}])
    assert [t["url"] for t in ws["tabs"]] == ["https://a.example/", "https://b.example/x"] and ws["active"] == 1
    assert ws["apps"] == [{"name": "Code.exe", "exe": "C:/nope/code.exe"}]
    listing = workspaces.list_workspaces()
    assert listing[0]["name"] == "study" and listing[0]["tabs"] == 2 and listing[0]["apps"] == 1
    assert "study — 2 tab(s), 1 app(s)" in workspaces.workspaces_text()
    shown = workspaces.restore_text("study")
    assert "https://a.example/" in shown and "Code.exe" in shown
    # restore opens tabs + launches apps through injectors
    fb2 = _FB()
    launched = []
    out = workspaces.restore_workspace("study", fb2, launcher=lambda app: launched.append(app["name"]))
    assert "Restored workspace 'study'" in out and "opened 2 tab(s)" in out and "launched 1 app(s)" in out
    assert fb2.opened == ["https://a.example/", "https://b.example/x"] and launched == ["Code.exe"]
    # opener fallback when no browser
    opened = []
    out = workspaces.restore_workspace("study", None, opener=opened.append, launcher=lambda a: None)
    assert "opened 2 tab(s)" in out and opened == ["https://a.example/", "https://b.example/x"]
    assert workspaces.get_workspace("stu")["name"] == "study" and workspaces.get_workspace("zzz") is None
    assert "No workspace called" in workspaces.restore_workspace("zzz", fb)
    assert "Say the workspace name" in workspaces.restore_workspace("", fb)
    with pytest.raises(ValueError):
        workspaces.save_workspace("   ", fb)
    # __last__ auto snapshot
    fb3 = _FB()
    auto = workspaces.auto_save(fb3)
    assert auto and auto["name"] == "__last__" and workspaces.get_workspace("__last__")["tabs"]
    assert workspaces.workspaces_text().count("__last__") == 0
    # commands through quick.run with an agent that has a browser
    agent = SimpleNamespace(browser=_FB(), stop_event=None, backends=None)
    assert quick.parse("save workspace revision") == ("workspaces", ("save", "revision", None))
    out = quick.run(quick.parse("save workspace revision"), agent)
    assert "Saved workspace 'revision'" in out and "2 tab(s)" in out
    out = quick.run(quick.parse("reopen yesterday's tabs and apps"), agent)
    assert "Restored workspace '__last__'" in out and len(agent.browser.opened) == 2
    out = quick.run(quick.parse("restore workspace revision"), agent)
    assert "Restored workspace 'revision'" in out and len(agent.browser.opened) == 4
    assert "revision" in quick.run(quick.parse("list workspaces"), agent)
    assert "https://a.example/" in quick.run(quick.parse("show workspace revision"), agent)
    assert "Deleted workspace 'revision'" in quick.run(quick.parse("delete workspace revision"), agent)
    assert "No workspace called" in workspaces.run("delete", "revision")
    monkeypatch.setenv("VANI_WORKSPACES", "false")
    assert "off" in workspaces.run("list").lower() and "off" in quick.run(quick.parse("list workspaces"), None).lower()
    assert workspaces.auto_save(fb3) is None


# ---------------- plugin sandbox + permissions ----------------
class _FakeClient:
    pass


def _write_plugin(root, pid="sbx", perms=("notify", "ai")):
    d = root / pid
    d.mkdir(parents=True)
    (d / "plugin.json").write_text(json.dumps({"id": pid, "name": "Sandbox Test", "version": "1.0.0",
                                               "permissions": list(perms)}), encoding="utf-8")
    (d / "plugin.py").write_text('''
import time

def register(api):
    @api.command(r"sandbox echo (.+)", name="echo")
    def echo(api, ctx):
        print("noisy stdout from plugin")
        return "echo:" + ctx.group(1)

    @api.command(r"sandbox ai (.+)", name="ai")
    def ask(api, ctx):
        return "AI:" + api.ai([{"role": "user", "content": ctx.group(1)}], max_tokens=20)

    @api.command(r"sandbox boom", name="boom")
    def boom(api, ctx):
        raise RuntimeError("kaboom from plugin")

    @api.command(r"sandbox hang", name="hang")
    def hang(api, ctx):
        time.sleep(30)
        return "never"

    @api.command(r"sandbox notify (.+)", name="notify")
    def note(api, ctx):
        api.notify("hello " + ctx.group(1))
        return "notified"
''', encoding="utf-8")
    return d


def test_plugin_permissions_and_sandbox(iso, monkeypatch):
    # manifest validation rejects undeclared/unknown permissions; notify is now permission-gated
    with pytest.raises(ValueError, match="unknown permission"):
        plugins.validate_manifest({"id": "p1", "name": "P", "permissions": ["network"]})
    assert plugins.validate_manifest({"id": "p1", "name": "P", "permissions": ["clipboard", "ai", "notify"]})["permissions"] == ["ai", "clipboard", "notify"]
    api = plugins.PluginAPI({"id": "p1", "name": "P", "permissions": []}, [])
    with pytest.raises(PermissionError):
        api.notify("x")
    with pytest.raises(PermissionError):
        api.clipboard_read()
    with pytest.raises(PermissionError):
        api.ai([{"role": "user", "content": "x"}])
    got = []
    api2 = plugins.PluginAPI({"id": "p2", "name": "P2", "permissions": ["notify"]}, [])
    api2._notifier = got.append
    api2.notify("hi")
    assert got == ["hi"]

    plug_dir = iso / "plugins"
    folder = _write_plugin(plug_dir)
    monkeypatch.setattr(plugins, "PLUGINS_DIR", plug_dir)
    monkeypatch.setattr(plugins, "_COMMANDS", [])
    monkeypatch.setattr(plugins, "_LOADED", False)
    # default: in-process (existing behaviour)
    assert [m["id"] for m in plugins.installed()] == ["sbx"]
    assert plugins.match("sandbox echo hi") == ("plugin", ("sbx", "echo", "sandbox echo hi"))
    assert plugins.run(("sbx", "echo", "sandbox echo hi")) == "echo:hi"

    # sandbox ON: plugins are probed/run in a separate process, stdout noise does not corrupt the reply
    monkeypatch.setenv("VANI_PLUGIN_SANDBOX", "true")
    plugins._COMMANDS = []
    plugins._LOADED = False
    plan = plugins.match("sandbox echo world")
    assert plan == ("plugin", ("sbx", "echo", "sandbox echo world"))
    assert plugins.run(plan[1]) == "echo:world"
    assert plugins.match("no plugin matches this text at all") is None
    # crash is contained and reported
    assert "kaboom from plugin" in plugins.run(("sbx", "boom", "sandbox boom"))
    assert plugins.match("sandbox boom") == ("plugin", ("sbx", "boom", "sandbox boom"))
    # AI permission proxies to the parent agent over the pipe
    monkeypatch.setattr(llm_util, "chat", lambda agent, messages, **k: "parent says hi")
    fake_agent = SimpleNamespace(backends=[_FakeClient()])
    assert plugins.run(("sbx", "ai", "sandbox ai hello"), fake_agent) == "AI:parent says hi"
    assert "no AI agent" in plugins.run(("sbx", "ai", "sandbox ai hello"), None)
    # notify permission works in the child
    assert plugins.run(("sbx", "notify", "sandbox notify asha")) == "notified"
    # timeout kills a hung plugin
    t0 = time.time()
    res = plugins._sandbox_call(folder, {"id": "sbx", "name": "Sandbox Test", "permissions": ["notify", "ai"]},
                                "sandbox hang", mode="run", timeout=1.5)
    assert res["kind"] == "error" and "timed out" in res["message"] and time.time() - t0 < 12
    # unknown plugin data
    assert "no longer installed" in plugins.run(("ghost", "x", "ghost cmd"))
    # feature off returns to in-process loading
    monkeypatch.setenv("VANI_PLUGIN_SANDBOX", "false")
    plugins._COMMANDS = []
    plugins._LOADED = False
    assert plugins.run(("sbx", "echo", "sandbox echo back")) == "echo:back"
    plugins._COMMANDS = []
    plugins._LOADED = False
