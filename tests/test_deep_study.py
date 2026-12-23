"""Study mode: parsing, notes/quiz/flashcards/explain generation, local topic finding and source extraction."""
import csv
import json
import os
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import llm_util, quick, study


@pytest.mark.parametrize("text, plan", [
    ("make notes from this page", ("notes", None)), ("make notes from this video", ("notes", None)),
    ("lecture notes", ("notes", None)), ("notes banao", ("notes", None)), ("study notes", ("notes", None)),
    ("make notes", ("notes", None)),
    ("make flashcards from this page", ("flashcards", None)), ("flashcards banao", ("flashcards", None)),
    ("create flash cards", ("flashcards", None)),
    ("quiz me on this page", ("quiz", None)), ("quiz me", ("quiz", None)), ("make a quiz from this video", ("quiz", None)),
    ("start a quiz", ("quiz", None)), ("quiz banao", ("quiz", None)),
    ("find the part about normalization in this video", ("find", "normalization")),
    ("locate the section on photosynthesis", ("find", "photosynthesis")),
    ("where does the video talk about databases", ("find", "databases")),
    ("where does it mention normalization in this lecture", ("find", "normalization")),
    ("find normalization in this lecture", ("find", "normalization")),
    ("explain this page simply", ("explain", None)), ("explain this page", ("explain", None)),
    ("explain this like I'm 10", ("explain", None)), ("explain the topic simply", ("explain", None)),
    ("open latest notes", ("open_latest", None)), ("open my notes", ("open_latest", None)),
    ("Hey Deep, make notes from this page", ("notes", None)),
])
def test_study_parsing(text, plan):
    assert quick.parse(text) == ("study", plan)


def test_non_study_phrases_stay_out():
    for text in ("open notion", "summarize this page", "find my keys", "make notes and send them to Rahul"):
        plan = quick.parse(text)
        assert not (plan and plan[0] == "study"), (text, plan)


class FakeAgent:
    def __init__(self, replies=()):
        self.replies = list(replies)
        self.calls = []

        def create(**kw):
            self.calls.append(kw)
            if not self.replies:
                raise AssertionError("unexpected AI call")
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=self.replies.pop(0)))], usage=None)

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        self.backends = [(client, "deepseek-v4.1-flash")]
        self.browser = object()


SRC = {"title": "DBMS Lecture 3", "url": "https://www.youtube.com/watch?v=abc123",
       "text": "Welcome. Normalization removes redundancy. First normal form needs atomic values. Third normal form removes transitive dependencies.",
       "segments": [{"t": 0, "text": "Welcome to the lecture on databases."},
                    {"t": 65, "text": "Normalization removes redundancy and update anomalies."},
                    {"t": 130, "text": "First normal form requires atomic values."},
                    {"t": 200, "text": "Third normal form removes transitive dependencies."},
                    {"t": 310, "text": "Let us summarize normalization today."}],
       "transcript": True}


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(study, "NOTES_DIR", tmp_path / "notes")
    monkeypatch.setattr(study, "extract_source", lambda browser: dict(SRC))
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    return tmp_path / "notes"


def make_agent(replies=()):
    return FakeAgent(replies)


def test_notes_generation_saves_markdown(env):
    agent = make_agent(["# DBMS Lecture 3\n\n## Overview\nNormalization organizes tables.\n\n## Key Concepts\n- 1NF\n- 3NF"])
    out = study.run("notes", None, agent)
    assert out.startswith("Study notes ready. Saved to ")
    files = list(env.glob("*.md"))
    assert len(files) == 1
    text = files[0].read_text(encoding="utf-8")
    assert "# DBMS Lecture 3" in text and "Source: https://www.youtube.com/watch?v=abc123" in text
    assert "## Key Concepts" in text and "Normalization organizes tables." in out
    kw = agent.calls[0]
    assert kw["model"] == "deepseek-v4.1-flash" and kw["max_tokens"] >= 1800 and kw["reasoning_effort"] == "low"
    assert "YouTube lecture transcript" in kw["messages"][1]["content"]


def test_quiz_generation_renders_answer_key(env):
    quiz = [
        {"question": "What does normalization remove?", "options": ["Redundancy", "Indexes", "Tables", "Users"],
         "answer": 0, "explanation": "It reduces duplicate data."},
        {"question": "Which form needs atomic values?", "options": ["2NF", "1NF", "3NF", "BCNF"],
         "answer": 1, "explanation": "First normal form."},
    ]
    agent = make_agent(["```json\n" + json.dumps(quiz) + "\n```"])
    out = study.run("quiz", None, agent)
    assert out.startswith("Quiz ready (2 questions).")
    assert "1. What does normalization remove?" in out
    files = list(env.glob("*-quiz-*.md"))
    assert len(files) == 1
    body = files[0].read_text(encoding="utf-8")
    assert "**1. What does normalization remove?**" in body and "- A. Redundancy" in body
    assert "## Answer key" in body and "1. **A** Redundancy" in body and "2. **B** 1NF" in body


def test_flashcards_saved_as_csv(env):
    cards = [{"front": "What does normalization remove?", "back": "Redundancy and update anomalies."},
             {"front": "1NF requirement", "back": "Atomic values."}]
    agent = make_agent(["Here are your cards:\n" + json.dumps(cards)])
    out = study.run("flashcards", None, agent)
    assert out.startswith("Made 2 flashcards. Saved to ")
    assert "Redundancy and update anomalies." in out
    files = list(env.glob("*-flashcards-*.csv"))
    assert len(files) == 1
    with files[0].open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    assert rows == [["Front", "Back"], ["What does normalization remove?", "Redundancy and update anomalies."],
                    ["1NF requirement", "Atomic values."]]


def test_explain_saves_and_returns(env):
    agent = make_agent(["Think of normalization like organizing your wardrobe by type so you never buy duplicates."])
    out = study.run("explain", None, agent)
    assert out.startswith("Simple explanation:\nThink of normalization")
    assert "Saved to " in out
    files = list(env.glob("*-explain-*.md"))
    assert len(files) == 1 and "like organizing your wardrobe" in files[0].read_text(encoding="utf-8")


def test_find_transcript_uses_no_model(env):
    agent = make_agent([])  # any AI call fails the test
    out = study.run("find", "normalization", agent)
    assert "Found 2 moment(s) about 'normalization'" in out
    assert "At 1:05 (https://www.youtube.com/watch?v=abc123&t=65s): Normalization removes redundancy" in out
    assert not agent.calls
    out = study.run("find", "quantum entanglement", agent)
    assert "couldn't find anything about 'quantum entanglement'" in out
    out = study.run("find", "third normal form", agent)
    assert "At 3:20" in out and "Third normal form" in out


def test_find_page_text_without_transcript(env, monkeypatch):
    src = {"title": "DBMS notes", "url": "https://notes.test/dbms", "text": SRC["text"], "segments": [], "transcript": False}
    monkeypatch.setattr(study, "extract_source", lambda browser: dict(src))
    agent = make_agent([])
    out = study.run("find", "transitive dependencies", agent)
    assert "Closest parts on this page" in out and "Third normal form removes transitive dependencies." in out
    assert "couldn't find anything about 'cooking'" in study.run("find", "cooking", agent)


def test_budget_blocked_skips_model_and_extract(env, monkeypatch):
    monkeypatch.setattr(llm_util, "blocked", lambda: "today's budget is used up")
    agent = make_agent([])
    out = study.run("notes", None, agent)
    assert "I didn't run this because today's budget is used up" in out
    assert not agent.calls


def test_malformed_quiz_and_extract_errors(env, monkeypatch):
    agent = make_agent(["this is not json at all"])
    out = study.run("quiz", None, agent)
    assert out.startswith("I couldn't finish the study request:")
    assert list(env.glob("*-quiz-*.md")) == []

    monkeypatch.setattr(study, "extract_source", lambda browser: (_ for _ in ()).throw(RuntimeError("open a webpage first")))
    out = study.run("notes", None, make_agent([]))
    assert "I couldn't read this page or lecture: open a webpage first" in out


def test_open_latest_opens_newest_file(env, monkeypatch):
    assert study.open_latest().startswith("There are no study notes yet")
    env.mkdir(parents=True, exist_ok=True)
    old = env / "old-notes-20260101-000000.md"
    new = env / "new-notes-20261220-010000.md"
    old.write_text("old", encoding="utf-8")
    new.write_text("new", encoding="utf-8")
    os.utime(old, (1_700_000_000, 1_700_000_000))
    os.utime(new, (time.time(), time.time()))
    started = Mock()
    monkeypatch.setattr(study.os, "startfile", started, raising=False)
    assert study.open_latest() == "Opened new-notes-20261220-010000.md."
    started.assert_called_once_with(str(new))
    # works even when paid features are blocked and needs no AI/extract
    monkeypatch.setattr(llm_util, "blocked", lambda: "budget used")
    monkeypatch.setattr(study, "extract_source", lambda b: (_ for _ in ()).throw(AssertionError("should not extract")))
    agent = SimpleNamespace(stop_event=__import__("threading").Event(), browser=Mock(), backends=[])
    assert quick.run(("study", ("open_latest", None)), agent) == "Opened new-notes-20261220-010000.md."


class FakeYTBrowser:
    def __init__(self, cdp_value, page_text="", url="https://www.youtube.com/watch?v=abc123"):
        self.link = object()
        self.cdp_value = cdp_value
        self.page_text = page_text
        self.url = url
        self.calls = []

    def _call_raw(self, op, **kw):
        self.calls.append((op, kw))
        if op == "tabs":
            return {"active": 9, "tabs": [{"id": 9, "index": 0, "url": self.url, "title": "Lecture video"}]}
        if op == "cdp":
            params = kw.get("params", {})
            assert params.get("awaitPromise") is True and "fmt=json3" in params.get("expression", "")
            return {"result": {"value": self.cdp_value}}
        raise AssertionError(op)

    def read_page(self):
        return self.page_text


def test_extract_source_youtube_transcript():
    segs = json.dumps({"segments": [{"t": 5, "text": " Hello  world "}, {"t": 12, "text": "Welcome"}]})
    b = FakeYTBrowser(segs)
    src = study.extract_source(b)
    assert src["transcript"] is True and src["segments"] == [{"t": 5, "text": "Hello world"}, {"t": 12, "text": "Welcome"}]
    assert src["text"] == "Hello world Welcome" and src["url"].endswith("v=abc123") and src["title"] == "Lecture video"


def test_extract_source_youtube_falls_back_to_page_text():
    b = FakeYTBrowser(json.dumps({"segments": []}), page_text="Video description and comments.")
    src = study.extract_source(b)
    assert src["transcript"] is False and src["segments"] == [] and src["text"] == "Video description and comments."


def test_extract_source_follows_task_tab_not_other_active_tab():
    # The physical active tab changed (user clicked another tab) but this task still owns tab 9.
    class ClaimedTabBrowser(FakeYTBrowser):
        def _call(self, op, **kw):  # thread-aware lookup used by read_page
            assert op == "tabs"
            return {"active": 9, "tabs": [{"id": 9, "index": 0, "url": self.url, "title": "Lecture video"},
                                          {"id": 10, "index": 1, "url": "https://youtube.com/watch?v=other",
                                           "title": "Other video"}]}

        def _call_raw(self, op, **kw):
            if op == "tabs":  # raw physical state says another tab is active
                return {"active": 10, "tabs": [{"id": 9, "index": 0, "url": self.url, "title": "Lecture video"},
                                               {"id": 10, "index": 1, "url": "https://youtube.com/watch?v=other",
                                                "title": "Other video"}]}
            return super()._call_raw(op, **kw)

    segs = json.dumps({"segments": [{"t": 1, "text": "Fixture transcript text"}]})
    src = study.extract_source(ClaimedTabBrowser(segs, page_text="claim fallback"))
    assert src["title"] == "Lecture video" and src["url"].endswith("v=abc123")
    assert src["text"] == "Fixture transcript text"


def test_extract_source_generic_page_and_non_web():
    page = SimpleNamespace(url="https://example.test/article", title=lambda: "Example article")
    b = SimpleNamespace(_active=lambda: page, read_page=lambda: " Body text here. ")
    src = study.extract_source(b)
    assert src == {"title": "Example article", "url": "https://example.test/article", "text": " Body text here. ",
                   "segments": [], "transcript": False}
    bad = SimpleNamespace(_active=lambda: SimpleNamespace(url="chrome://extensions", title=lambda: "x"), read_page=lambda: "x")
    with pytest.raises(RuntimeError, match="open a webpage"):
        study.extract_source(bad)
    with pytest.raises(RuntimeError, match="no readable text"):
        study.extract_source(SimpleNamespace(_active=lambda: SimpleNamespace(url="https://x.test/", title=lambda: "t"),
                                             read_page=lambda: "   "))


def test_format_stamp_and_parse_cards_dict():
    assert study.format_stamp(0) == "0:00" and study.format_stamp(65) == "1:05" and study.format_stamp(3661) == "1:01:01"
    cards = study._parse_cards('{"cards": [{"front": "Q1", "back": "A1"}, ["Q2", "A2"], {"front": "", "back": "no"}]}')
    assert cards == [("Q1", "A1"), ("Q2", "A2")]
