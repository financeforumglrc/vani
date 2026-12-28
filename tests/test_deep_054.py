# -*- coding: utf-8 -*-
"""0.52.0 — Self-improving memory (evolve): lessons from mistakes (recalled for similar tasks, credited when a
later run succeeds), frequently asked commands with verified answers / working steps, old-task hygiene
(history window, Second Brain task-doc hiding + purge + retention, stricter job recall), backfill from deep.db,
quick commands + dashboard card/API; portal-v36."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

from vani import evolve, quick, second_brain, vector_memory


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setattr(evolve, "FILE", tmp_path / "evolve.json")
    monkeypatch.setattr(second_brain, "DB", tmp_path / "second_brain.db")
    vector_memory._search_cache.clear()
    yield tmp_path


def test_lessons_recorded_deduped_recalled_and_credited():
    cmd = "Book train ticket on IRCTC for Delhi to Jaipur"
    evolve.record_job(cmd, "Couldn't click the Pay button — failed", "failed",
                      failed=["click Pay button: FAILED (element not found)"], tools=["navigate", "click"])
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    assert len(d["lessons"]) == 1
    les = d["lessons"][0]
    assert "Pay button" in les["text"] and les["seen"] == 1 and les["hits"] == 1 and les["helped"] == 0
    # unrelated command: no lesson, no hint
    assert evolve.recall_lessons("what is the weather in Mumbai") == []
    assert evolve.learned_hint("write a poem about the sea") == ""
    # similar command recalls the lesson + hint, and marks it used (hits++)
    got = evolve.recall_lessons("book train ticket on irctc")
    assert got and got[0]["sig"] == les["sig"]
    hint = evolve.lessons_hint("Book train ticket on IRCTCi")
    assert "lessons from earlier mistakes" in hint and "Pay button" in hint and "do not repeat" in hint.lower()
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    assert d["lessons"][0]["hits"] >= 3 and d["lessons"][0].get("last_used", 0) > 0
    # the same mistake again: no duplicate lesson, seen++
    evolve.record_job(cmd, "Couldn't click the Pay button — failed", "failed",
                      failed=["click Pay button: FAILED (element not found)"])
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    assert len(d["lessons"]) == 1 and d["lessons"][0]["seen"] == 2
    # a later successful run after the lesson was recalled credits helped++
    evolve.recall_lessons(cmd)
    evolve.record_job(cmd, "Booked the train ticket Delhi to Jaipur.", "done", tools=["navigate", "click"])
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    assert d["lessons"][0]["helped"] == 1
    # an unrelated success does not credit it
    evolve.record_job("open notepad", "Opened Notepad.", "done")
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    assert d["lessons"][0]["helped"] == 1


def test_frequent_commands_verified_answers_and_working_steps():
    q = "what is the GST rate on books?"
    evolve.record_job(q, "Books are exempt (0% GST).", "done")
    assert evolve.frequent_hint(q) == ""            # 1x
    evolve.record_job(q, "GST on books is 0%.", "done")
    assert evolve.frequent_hint(q) == ""            # 2x
    evolve.record_job(q, "Books: 0% GST (exempt).", "done")
    h = evolve.frequent_hint(q)
    assert "frequent request" in h and "asked 3 times" in h and "0% GST (exempt)" in h
    # a failed run counts in `count` but not in `wins`, and never overwrites the verified answer
    evolve.record_job(q, "failed to search", "failed")
    h = evolve.frequent_hint(q)
    assert "asked 4 times" in h and "0% GST (exempt)" in h
    top = {x["command"]: x for x in evolve.snapshot()["top_frequent"]}
    assert top[q]["count"] == 4 and top[q]["wins"] == 3 and top[q]["kind"] == "question"
    assert "Frequently asked" in evolve.frequent_text() and "GST" in evolve.frequent_text()
    # action commands remember the tool steps that worked
    a = "open sales report in excel"
    for _ in range(3):
        evolve.record_job(a, "Opened the sales report.", "done", tools=["app_open(Excel)", "app_click(Sales)"])
    ah = evolve.frequent_hint(a)
    assert "Steps that worked before" in ah and "app_open(Excel)" in ah
    assert "frequent request" in evolve.learned_hint(a)
    # stopped / blocked runs never count as wins
    s = "export monthly invoice pdf"
    for _ in range(3):
        evolve.record_job(s, "Stopped.", "stopped")
    assert evolve.frequent_hint(s) == ""


def test_history_window_only_recent_or_followup():
    now = time.time()
    old = [{"role": "user", "content": "old task: book train ticket", "ts": now - 7200},
           {"role": "assistant", "content": "Booked old train ticket", "ts": now - 7190},
           {"role": "user", "content": "another old task", "ts": now - 7000},
           {"role": "assistant", "content": "old answer", "ts": now - 6990}]
    # fresh unrelated command: old tasks are NOT sent to the model any more (not even for a follow-up: too old)
    assert evolve.history_messages(old, "write a python script for fibonacci") == []
    assert evolve.history_messages(old, "make it shorter and fix that error") == []
    # legacy history without timestamps: never for a fresh task, ok for a follow-up
    legacy = [{"role": "user", "content": "old q"}, {"role": "assistant", "content": "old a"}]
    assert evolve.history_messages(legacy, "open youtube") == []
    assert len(evolve.history_messages(legacy, "continue that")) == 2
    # very recent pair (5 min window): included as conversational continuation
    recent = [{"role": "user", "content": "open youtube", "ts": now - 20},
              {"role": "assistant", "content": "Opened.", "ts": now - 19}]
    assert evolve.history_messages(recent, "search for lofi music")[0]["content"] == "open youtube"
    # older than 5 minutes + not a follow-up: excluded; follow-up works up to 30 minutes
    mid = [{"role": "user", "content": "open youtube", "ts": now - 900},
           {"role": "assistant", "content": "Opened.", "ts": now - 899}]
    assert evolve.history_messages(mid, "open gmail") == []
    follow_mid = evolve.history_messages(mid, "scroll it down")
    assert len(follow_mid) == 2 and follow_mid[0]["content"] == "open youtube"
    assert all(set(m) == {"role", "content"} for m in follow_mid)  # ts stripped for the chat API
    assert evolve.asks_past("what did you do last time?") and not evolve.asks_past("what is the time")
    assert evolve.is_followup("phir se karo") and not evolve.is_followup("open gmail")
    # agent wiring: evolver used for history + learned hint, shared history is timestamped and bounded
    src = Path("vani/agent.py").read_text(encoding="utf-8")
    for marker in ("_evolve.history_messages(self.history, command)", '"ts": _now', "del self.history[:-24]",
                   "_evolve.learned_hint(command)"):
        assert marker in src, marker
    assert "*self.history[-4:]" not in src


def test_second_brain_hides_task_docs_by_default_and_purge_removes_them():
    second_brain.ingest_text("Task: fix bug in chrome extension",
                             "Command: fix bug in chrome extension\nAnswer: patched manifest v3 issue",
                             kind="task", key="t1")
    second_brain.ingest_text("GST Note", "GST on books is zero percent; chrome extension not related",
                             kind="note", key="n1")
    assert second_brain.count_kind("task") == 1
    # explicit search sees everything
    assert any(r["kind"] == "task" for r in second_brain.search("fix bug in chrome extension", limit=5))
    # automatic hint: task docs are excluded for fresh commands
    assert all(r["kind"] != "task" for r in second_brain.search("fix bug in chrome extension", limit=5,
                                                                  exclude_kinds=("task",)))
    assert "Task: fix bug" not in second_brain.search_context("fix bug in chrome extension")
    # …but asking about the past ("last time") brings them back
    assert "Task: fix bug" in second_brain.search_context("what did I do last time about chrome extension bug")
    # purge
    assert second_brain.purge_kind("task") == 1 and second_brain.count_kind("task") == 0
    assert second_brain.search("fix bug in chrome extension", limit=5, exclude_kinds=("task",))  # note still there
    # keep_newest keeps only the newest N task docs
    for i in range(4):
        second_brain.ingest_text(f"Task: t{i} alpha", f"body alpha {i}", kind="task", key=f"tk{i}")
    assert second_brain.purge_kind("task", keep_newest=2) == 2 and second_brain.count_kind("task") == 2
    assert evolve.forget_tasks() == 2 and second_brain.count_kind("task") == 0
    # live.ingest_task retention: bounded task docs
    lsrc = Path("vani/live.py").read_text(encoding="utf-8")
    assert 'purge_kind("task", keep_newest=120)' in lsrc and "count_kind(\"task\") > 150" in lsrc
    # harness: stricter job recall + records outcomes into evolve
    hsrc = Path("vani/harness.py").read_text(encoding="utf-8")
    for marker in ("min_score=(0.45 if past else 0.72)", "_evolve.record_job(", '"failed": failed, "tools": tools'):
        assert marker in hsrc, marker


def test_backfill_from_tasks_actions_and_clean(tmp_path):
    db = tmp_path / "deep.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, ts_epoch REAL, command TEXT, status TEXT, answer TEXT, "
                "error TEXT, tools TEXT)")
    now = time.time()
    rows = [(now - 300, "open youtube teach me", "done", "Opened YouTube.", "",
             json.dumps([{"name": "navigate"}])),
            (now - 200, "open youtube teach me", "done", "Opened YouTube.", "", json.dumps([{"name": "navigate"}])),
            (now - 100, "open youtube teach me", "done", "Opened YouTube.", "", json.dumps([{"name": "navigate"}])),
            (now - 90, "book train ticket on irctc", "failed", "Couldn't click Pay button",
             "click Pay button: FAILED", "[]"),
            (now - 80, "stopped task", "stopped", "Stopped.", "", "[]"),
            (now - 70, "what is gst rate on books", "done", "Books: 0% GST.", "", "[]")]
    con.executemany("INSERT INTO tasks(ts_epoch,command,status,answer,error,tools) VALUES (?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    n = evolve.backfill_from_tasks(db_path=db)
    assert n == 5  # stopped task skipped
    h = evolve.frequent_hint("open youtube teach me")
    assert h and "navigate" in h and "asked 3 times" in h
    lessons = evolve.recall_lessons("book train ticket on irctc")
    assert lessons and "Pay button" in lessons[0]["text"]
    assert evolve.frequent_hint("what is gst rate on books") == ""   # only 1x so far
    assert evolve.backfill_from_tasks(db_path=db) == 0               # once only
    snap = evolve.snapshot()
    assert snap["lessons"] >= 1 and snap["frequent"] >= 3
    # add stale entries → clean removes them
    d = json.loads(evolve.FILE.read_text(encoding="utf-8"))
    d["lessons"].append({"sig": "old", "task": "x", "text": "old lesson", "hits": 0, "seen": 1, "helped": 0,
                         "created": 1, "last": 1})
    d["frequent"].append({"key": "once", "display": "once cmd", "count": 1, "wins": 1, "kind": "action",
                          "last": 1, "first": 1})
    evolve.FILE.write_text(json.dumps(d), encoding="utf-8")
    res = evolve.run_action("clean")
    assert res["ok"] and res["removed"]["lessons_removed"] >= 1 and res["removed"]["frequent_removed"] >= 1
    # report / frequent / lessons views
    assert "Memory & learning" in evolve.run_action("report")["message"]
    assert "Frequently" in evolve.run_action("frequent")["message"]
    assert "Lessons" in evolve.run_action("lessons")["message"]
    # forget actions
    assert evolve.run_action("forget_lessons")["ok"] and evolve.snapshot()["lessons"] == 0
    assert evolve.run_action("forget_frequent")["ok"] and evolve.snapshot()["frequent"] == 0
    assert evolve.run_action("nope")["ok"] is False


def test_quick_parse_and_run_for_memory_commands():
    assert quick.parse("frequently asked") == ("evolve", ("frequent", None))
    assert quick.parse("what do i ask often") == ("evolve", ("frequent", None))
    assert quick.parse("show frequent commands") == ("evolve", ("frequent", None))
    assert quick.parse("what mistakes did you learn") == ("evolve", ("lessons", None))
    assert quick.parse("show lessons") == ("evolve", ("lessons", None))
    assert quick.parse("forget old task memory") == ("evolve", ("forget_tasks", None))
    assert quick.parse("purane tasks bhool jao") == ("evolve", ("forget_tasks", None))
    assert quick.parse("clear my old task history") == ("evolve", ("forget_tasks", None))
    assert quick.parse("self improvement report") == ("evolve", ("report", None))
    assert quick.parse("memory clean") == ("evolve", ("clean", None))
    # existing vault memory commands still work untouched
    assert quick.parse("remember my roll number is 123") == ("vault", ("remember", "my roll number", "123"))
    assert quick.parse("forget my memory of old address")[0] == "vault"
    out = quick.run(("evolve", ("frequent", None)), None)
    assert "Frequently" in out or "record nahi" in out
    out = quick.run(("evolve", ("lessons", None)), None)
    assert "lessons" in out.lower() or "mistake" in out.lower()


def test_version_052_docs_routes_and_dashboard_card():
    src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ('if u.path == "/api/portal/evolve"', 'if path == "/api/portal/evolve"', 'id="evolveCard"',
                   "evolveAction('forget_tasks')", 'out["evolve"] = _evolve.snapshot()', "renderEvolve();",
                   "renderEvolve();renderMissions()"):
        assert marker in src, marker
    json.dumps(evolve.snapshot())  # JSON-serializable for the portal
    import vani
    from vani import providers
    assert vani.__version__ == "0.55.0" and providers.VERSION == "0.55.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.55.0"
    assert '#define AppVersion "0.55.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    assert "portal-v36" in src and "deep-portal-v36" in src
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.55.0", "Self-improving memory", "lessons from mistakes", "frequently asked",
                   "forget old task memory"):
        assert marker.lower() in readme.lower(), marker
