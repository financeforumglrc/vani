"""Meeting & Lecture Companion and Ambient Voice 2.0 checks (no real microphone needed)."""
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vani import config, meeting, quick
from vani.listener import BLOCK, RATE, Listener


# ---------------- question detection / parser ----------------
@pytest.mark.parametrize("text", [
    "What is photosynthesis?", "Can you explain normalization", "Tell us about your project",
    "How does an index speed up reads", "What's your biggest strength", "Explain the Calvin cycle",
    "yeh kya hai batao", "aap kaise hain", "why did the test fail", "Is there any question?",
])
def test_question_detection_positive(text):
    assert meeting.is_question(text) is True


@pytest.mark.parametrize("text", [
    "The next slide shows the diagram.", "We finished the report yesterday.", "Thank you everyone.",
    "Let us move to the next chapter.", "", "okay",
])
def test_question_detection_negative(text):
    assert meeting.is_question(text) is False


@pytest.mark.parametrize("text, action", [
    ("start meeting mode", "start"), ("start meeting notes", "start"), ("begin lecture companion", "start"),
    ("meeting mode on", "start"), ("meeting companion", "start"),
    ("stop meeting", "stop"), ("stop meeting mode", "stop"), ("end lecture notes", "stop"), ("meeting mode off", "stop"),
    ("open latest meeting notes", "open_latest"), ("show my last meeting notes", "open_latest"),
    ("meeting status", "status"), ("is meeting mode on", "status"),
])
def test_meeting_quick_parsing(text, action):
    assert quick.parse(text) == ("meeting", action)


def test_lecture_notes_still_study_notes():
    assert quick.parse("lecture notes") == ("study", ("notes", None))
    assert quick.parse("make notes from this lecture") == ("study", ("notes", None))


# ---------------- companion logic ----------------
def test_companion_answers_questions_and_saves_notes(tmp_path):
    seen_t, seen_a, status = [], [], []
    sent_messages = []

    def chat(messages, max_tokens=340):
        sent_messages.append((messages, max_tokens))
        return "Photosynthesis is how plants make glucose from sunlight, water and carbon dioxide."

    comp = meeting.MeetingCompanion(
        transcriber=lambda audio: "unused", chat=chat, on_transcript=seen_t.append,
        on_answer=lambda ans, q: seen_a.append((q, ans)), on_status=status.append,
        min_answer_gap=0, notes_dir=tmp_path)
    comp.handle_text("Today we discuss photosynthesis.")
    time.sleep(0.05)
    assert seen_t == ["Today we discuss photosynthesis."] and not sent_messages
    comp.handle_text("What is photosynthesis?")
    deadline = time.time() + 2
    while time.time() < deadline and not seen_a:
        time.sleep(0.02)
    assert len(seen_a) == 1 and "plants make glucose" in seen_a[0][1]
    msgs, max_tok = sent_messages[0]
    assert "Today we discuss photosynthesis." in msgs[1]["content"] and "What is photosynthesis?" in msgs[1]["content"]
    assert max_tok == 340 and "first person" in msgs[0]["content"]
    res = comp.stop()
    assert res["transcript"] == 2 and res["answers"] == 1 and Path(res["path"]).exists()
    body = Path(res["path"]).read_text(encoding="utf-8")
    assert "## Transcript" in body and "Today we discuss photosynthesis." in body
    assert "## Suggested answers" in body and "**Question:** What is photosynthesis?" in body
    assert "Photosynthesis is how plants make glucose" in body


def test_companion_cooldown_and_errors(tmp_path):
    calls = []

    def chat(messages, max_tokens=340):
        calls.append(1)
        raise RuntimeError("AI down")

    status = []
    comp = meeting.MeetingCompanion(transcriber=lambda a: "", chat=chat, on_status=status.append,
                                    min_answer_gap=60, notes_dir=tmp_path)
    comp.handle_text("What is A?")
    time.sleep(0.1)
    comp.handle_text("What is B?")
    time.sleep(0.1)
    assert len(calls) == 1 and any("Could not prepare an answer" in s for s in status)
    comp.handle_text("Just a statement.")
    assert len(comp.transcript) == 3 and comp.answers == []
    res = comp.stop()
    assert res["path"] and Path(res["path"]).exists()


def test_companion_vad_audio_loop(tmp_path):
    got = []
    comp = meeting.MeetingCompanion(transcriber=lambda audio: "What is the capital of France?",
                                    chat=lambda m, max_tokens=340: "Paris is the capital of France.",
                                    on_answer=lambda ans, q: got.append(ans), notes_dir=tmp_path)
    comp.start()
    try:
        for _ in range(12):
            comp.feed(np.full(BLOCK, 0.05, dtype=np.float32))
        for _ in range(35):
            comp.feed(np.zeros(BLOCK, dtype=np.float32))
        deadline = time.time() + 3
        while time.time() < deadline and not got:
            time.sleep(0.03)
    finally:
        res = comp.stop()
    assert got == ["Paris is the capital of France."]
    assert res["transcript"] == 1 and res["answers"] == 1


def test_open_latest_meeting_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(meeting, "MEETING_DIR", tmp_path / "meetings")
    assert meeting.open_latest().startswith("There are no meeting notes yet")
    d = tmp_path / "meetings"
    d.mkdir()
    old, new = d / "meeting-old.md", d / "meeting-new.md"
    old.write_text("old", encoding="utf-8")
    new.write_text("new", encoding="utf-8")
    import os
    os.utime(old, (1_700_000_000, 1_700_000_000))
    os.utime(new, (time.time(), time.time()))
    started = Mock()
    monkeypatch.setattr(meeting.os, "startfile", started, raising=False)
    assert meeting.open_latest() == "Opened meeting-new.md."
    started.assert_called_once_with(str(new))


def test_worker_meeting_lifecycle(monkeypatch, tmp_path):
    from vani import activity, app as app_mod
    monkeypatch.setattr(activity, "note", lambda *a, **k: None)
    monkeypatch.setattr(meeting, "MEETING_DIR", tmp_path)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w._meeting = None
    w.listener = SimpleNamespace(block_sink=None)
    w.ears = Mock()
    w.agent = Mock()
    w.close_talk = Mock()
    w.bridge = Mock()
    assert w._meeting_command("status") == "Meeting mode is off."
    out = w._meeting_command("start")
    assert "Meeting mode is on" in out and w._meeting is not None and w._meeting.alive
    assert w.listener.block_sink == w._meeting.feed
    w.close_talk.assert_called_once_with("meeting mode")
    assert "Meeting mode is on:" in w._meeting_command("status")
    # listener thread wiring: audio blocks go to the companion queue, not the wake logic
    w._meeting.feed(np.ones(BLOCK, dtype=np.float32) * 0.01)
    out = w._meeting_command("stop")
    assert out.startswith("Heard 0 line(s)") and w._meeting is None and w.listener.block_sink is None
    assert w._meeting_command("stop") == "Meeting mode is not running."


def test_worker_request_stop_stops_meeting(monkeypatch):
    from vani import activity, app as app_mod
    monkeypatch.setattr(activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.mouth = Mock()
    w.talk = None
    w._meeting = Mock()
    w._meeting.stop.return_value = {"message": "Meeting notes saved."}
    w.listener = SimpleNamespace(block_sink=object())
    w.bridge = Mock()
    w._tasks_lock = threading.Lock()
    w.tasks = {}
    w.agent = None
    w.jobs = __import__("queue").Queue()
    w.busy = threading.Event()
    w._answer_ev = threading.Event()
    w.request_stop()
    assert w._meeting is None and w.listener.block_sink is None
    w.bridge.answer.emit.assert_called_with("Meeting notes saved.")


# ---------------- Ambient Voice 2.0 ----------------
def test_listener_wake_check_prefers_fast_wake_model(monkeypatch):
    wake = Mock()
    wake.transcribe.return_value = "Hey Deep open camera"
    main = Mock()
    main.transcribe.return_value = "wrong model used"
    got = []
    l = Listener(lambda t: None, "local", "", "auto", whisper=main, wake_whisper=wake)
    l.on_wake = lambda text, audio: got.append(text)
    audio = np.zeros(RATE, dtype=np.float32)
    l._wake_check(audio)
    wake.transcribe.assert_called_once()
    main.transcribe.assert_not_called()
    assert got == ["Hey Deep open camera"]
    # falls back to the main Whisper model when no dedicated wake model is loaded
    l2 = Listener(lambda t: None, "local", "", "auto", whisper=main)
    got2 = []
    l2.on_wake = lambda text, audio: got2.append(text)
    main.transcribe.return_value = "Hey Vani, open notepad"
    l2._wake_check(audio)
    assert got2 == ["Hey Vani, open notepad"]
    # ignores calls that are not a wake phrase
    wake.transcribe.return_value = "just talking about deep learning"
    got.clear()
    l._wake_check(audio)
    assert got == []


def test_conversation_interrupt_and_request_listen_barge_in(monkeypatch):
    from vani import activity, app as app_mod
    from vani.conversation import Conversation
    monkeypatch.setattr(activity, "note", lambda *a, **k: None)
    c = Conversation.__new__(Conversation)
    c._user_talking = False
    c.player = Mock()
    c.interrupt()
    c.player.clear.assert_called_once()
    assert c._user_talking is True
    c.player = None
    c.interrupt()  # no player is harmless

    w = app_mod.Worker.__new__(app_mod.Worker)
    w.cfg = SimpleNamespace(api_key="k", followup=8)
    w.talk = Mock()
    w.talk.is_open = True
    w.mouth = Mock()
    w.listener = Mock()
    w.bridge = Mock()
    w.request_listen()
    w.talk.interrupt.assert_called_once()
    w.mouth.stop.assert_not_called()
    w.bridge.state.emit.assert_called_with("listening")


def test_wake_config_defaults_and_overrides(tmp_path, monkeypatch):
    for name in list(__import__("os").environ):
        if name.startswith(("VANI_", "OPENAI_", "OPENCODE_", "SENSENOVA_", "GEMINI_")):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setenv("VANI_PROVIDER", "gemini")
    cfg = config.load_config()
    assert cfg.wake_model == "tiny" and cfg.wake_end_silence == 0.45
    monkeypatch.setenv("VANI_WAKE_MODEL", "base")
    monkeypatch.setenv("VANI_WAKE_END_SILENCE", "0.3")
    cfg = config.load_config()
    assert cfg.wake_model == "base" and cfg.wake_end_silence == 0.3


def test_worker_start_task_intercepts_meeting_plan():
    from vani import app as app_mod
    w = app_mod.Worker.__new__(app_mod.Worker)
    w._reply = Mock()
    w._meeting_command = Mock(return_value="Meeting started.")
    assert w._start_task("start meeting mode") == 0
    w._meeting_command.assert_called_once_with("start")
    w._reply.assert_called_once_with("Meeting started.")
