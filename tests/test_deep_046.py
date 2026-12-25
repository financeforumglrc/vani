"""0.49.0 — Scheduled Auto Research + Phone auto-save/open (APK 0.38.0/20).

Phase 1: persistent Auto Research schedules (daily / weekdays / weekends / fixed weekdays + time), catch-up window,
once-per-occurrence claiming, Hinglish/English voice+typed add/list/pause/resume/remove/run-now, dashboard Today tab
card + `/api/portal/research-schedule`, background scheduler thread in the live app.
Phase 2: APK 0.38.0 auto-saves PC-delivered `Downloads\\DeepPhone` files into the phone's `Download/DeepPhone`
(MediaStore on Android 10+, read-only DeepFileProvider on Android 8-9), auto-opens the newest new file, shows
`✓ Phone me saved` + Open in the Files tab, with auto-save / auto-open toggles.
"""
from __future__ import annotations

import json
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from vani import deskflow as df, phone, research, research_schedule as rs


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VANI_AUTO_RESEARCH_RUN", "1")
    monkeypatch.setenv("VANI_RESEARCH_AI", "true")
    monkeypatch.setenv("VANI_RESEARCH_WEB", "true")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    df.reset_for_tests()
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    rs.reset_for_tests()
    yield tmp_path
    df.reset_for_tests()
    rs.reset_for_tests()


def _sources():
    return [
        {"n": 1, "title": "Climate finance", "url": "https://en.wikipedia.org/wiki/Climate_finance",
         "snippet": "Climate finance refers to local, national or transnational financing drawn from public, private "
                    "and alternative sources and supports mitigation and adaptation projects.", "kind": "web",
         "source": "en.wikipedia.org"},
        {"n": 2, "title": "Climate Finance takes Centre Stage at Japan Weeks 2026",
         "url": "https://news.example/climate-finance-japan-2026",
         "snippet": "Climate Finance takes Centre Stage at Japan Weeks 2026 — Climate Bonds (Mon, 21 Dec 2026).",
         "kind": "web", "source": "Climate Bonds"},
        {"n": 3, "title": "2026 in Review: Turning ambition into action", "url": "https://news.example/unep-2026-review",
         "snippet": "UNEP Finance Initiative reviews 2026 as turning ambition into action on sustainable finance.",
         "kind": "web", "source": "UNEP Finance Initiative"},
    ]


_AI_MD = """# Deep Research: climate finance 2026

## Executive Summary
- Climate finance covers local, national and transnational financing for mitigation and adaptation [1].
- Japan Weeks 2026 put climate finance centre stage [2].
- UNEP's 2026 review frames the year around turning ambition into action [3].

## Key Findings
### Scope and definition
Climate finance draws on public, private and alternative sources [1]. It is broader than one instrument.

### 2026 momentum
Japan Weeks 2026 highlighted climate finance momentum [2] and UNEP reviewed progress [3].

### Implementation gap
The supplied sources stress translating pledges into funded projects [2][3].

## Evidence Snapshot
| Insight | Source | Citation |
| --- | --- | --- |
| Definition and scope | Wikipedia | [1] |
| Policy momentum | Climate Bonds | [2] |

## Practical Implications
- Track funded implementation, not only announcements [2].

## Limitations & Caveats
- The supplied sources are brief excerpts; verify amounts and dates before acting.

## References
1. Climate finance — https://en.wikipedia.org/wiki/Climate_finance
"""


def _fixture_research(monkeypatch, synth=_AI_MD):
    monkeypatch.setattr(research, "gather_web", lambda topic, limit=7, timeout=5.0: [dict(s) for s in _sources()])
    monkeypatch.setattr(research, "search_local", lambda topic, limit=4: [])
    monkeypatch.setattr(research, "synthesize_report", lambda topic, sources, style="APA 7", **kw: synth)


# ---------------- Phase 1: schedule store / due logic ----------------
def test_schedule_store_crud_validation_persistence_and_views():
    now = datetime(2026, 12, 25, 6, 0)  # Friday
    s1 = rs.add_schedule("climate finance 2026", "8:00", formats="pdf", now=now)
    assert s1["id"] == 1 and s1["time"] == "08:00" and s1["days"] is None and s1["formats"] == ["docx", "pdf"]
    assert s1["formats_label"] == "Word + PDF" and s1["days_label"] == "Every day"
    assert s1["style"] == "APA 7" and s1["enabled"] is True and s1["last_status"] == "never"
    assert s1["next_run"] == "2026-12-25 08:00" and "25 Dec, 08:00" in s1["next_run_label"]
    s2 = rs.add_schedule("gold prices", "07:15", days="weekdays", formats=["excel"], style="MLA", now=now)
    assert s2["id"] == 2 and s2["days"] == [0, 1, 2, 3, 4] and s2["days_label"] == "Weekdays"
    assert s2["formats"] == ["xlsx"] and s2["formats_label"] == "Excel" and s2["style"] == "MLA"
    s3 = rs.add_schedule("bitcoin", "10:30", days=[5, 6], formats=["pdf", "xlsx"], now=now)
    assert s3["days_label"] == "Weekends" and s3["formats"] == ["docx", "pdf", "xlsx"]
    assert s3["formats_label"] == "Word + PDF + Excel" and s3["next_run"] == "2026-12-26 10:30"
    # formats canonicalization
    assert rs.normalize_formats(None) == ["docx", "pdf"] and rs.normalize_formats("word") == ["docx", "pdf"]
    assert rs.normalize_formats(["pdf"]) == ["docx", "pdf"] and rs.normalize_formats(["excel"]) == ["xlsx"]
    assert rs.days_label([0, 4]) == "Mon, Fri" and rs.normalize_days("weekends") == [5, 6]
    # validation
    with pytest.raises(ValueError):
        rs.add_schedule("", "08:00")
    with pytest.raises(ValueError):
        rs.add_schedule("x topic", "25:99")
    with pytest.raises(ValueError):
        rs.add_schedule("x topic", "08:00", days=[7])
    with pytest.raises(ValueError):
        rs.update_schedule(999, topic="nope")
    # update time/days resets last_fired_date; pause/resume; persistence on disk
    # claim a due occurrence (daily 08:00 + weekday 07:15 catch-up within window); update resets last_fired_date
    claimed = rs.claim_due(datetime(2026, 12, 25, 8, 0))
    assert {c["id"] for c in claimed} == {1, 2}
    assert {c["id"] for c in rs.claim_due(datetime(2026, 12, 25, 8, 1))} == set()
    upd = rs.update_schedule(1, time="09:30", days=[0, 2, 4])
    assert upd["time"] == "09:30" and upd["days"] == [0, 2, 4] and upd["last_fired_date"] == ""
    paused = rs.update_schedule(1, enabled=False)
    assert paused["enabled"] is False and paused["next_run"] == "" and paused["next_run_ts"] == 0.0
    resumed = rs.update_schedule(1, enabled=True)
    assert resumed["enabled"] is True and resumed["next_run"].endswith("09:30")
    # JSON persisted with all three schedules; fresh reads work
    raw = json.loads((rs.FILE).read_text(encoding="utf-8"))
    assert raw["next_id"] == 4 and len(raw["schedules"]) == 3
    assert [s["id"] for s in rs.list_schedules(now)] == [2, 1, 3]  # sorted by time
    assert "Auto Research schedules (3)" in rs.summary_text(now) and "#2 [ON] Weekdays 07:15" in rs.summary_text(now)
    assert rs.remove_schedule(2) is True and rs.remove_schedule(2) is False
    assert len(rs.list_schedules(now)) == 2 and rs.clear_schedules() == 2 and rs.list_schedules() == []


def test_schedule_due_claim_catchup_grace_once_per_day_and_weekdays():
    # Friday 2026-12-25 06:00 creation, daily 08:00 schedule
    created = datetime(2026, 12, 25, 6, 0)
    s = rs.add_schedule("climate finance 2026", "08:00", now=created)
    sid = s["id"]
    assert rs.claim_due(datetime(2026, 12, 25, 7, 59)) == []
    due = rs.claim_due(datetime(2026, 12, 25, 8, 0, 10))
    assert len(due) == 1 and due[0]["id"] == sid and due[0]["_occurrence"] == "2026-12-25 08:00"
    cur = rs.get_schedule(sid)
    assert cur["last_status"] == "started" and cur["last_fired_date"] == "2026-12-25" and cur["run_count"] == 1
    # no duplicate on later ticks same day / same occurrence
    assert rs.claim_due(datetime(2026, 12, 25, 8, 0, 40)) == [] and rs.claim_due(datetime(2026, 12, 25, 9, 0)) == []
    # mark result updates last_* metadata
    res = rs.mark_result(sid, "completed", flow_id="flow-x", message="Research ready: climate finance 2026",
                         outputs={"docx": "C:/x/a.docx", "phone_files": ["C:/phone/a.docx", "C:/phone/a.pdf"],
                                  "engine": "ai+extractive"}, now=datetime(2026, 12, 25, 8, 1))
    assert res["last_status"] == "completed" and res["last_flow_id"] == "flow-x"
    assert res["last_files"] == ["a.docx", "a.pdf"] and res["last_engine"] == "ai+extractive"
    assert res["next_run"] == "2026-12-26 08:00"
    # next day fires again (new occurrence date)
    due2 = rs.claim_due(datetime(2026, 12, 26, 8, 0, 5))
    assert len(due2) == 1 and due2[0]["id"] == sid and rs.get_schedule(sid)["run_count"] == 2

    # catch-up within 120 min, no catch-up beyond grace; not retroactive for occurrences before creation
    rs.clear_schedules()
    s2 = rs.add_schedule("upi fraud", "08:00", now=datetime(2026, 12, 24, 12, 0))
    s3 = rs.add_schedule("late topic", "08:00", catchup_minutes=30, now=datetime(2026, 12, 24, 12, 0))
    s4 = rs.add_schedule("created later", "08:00", now=datetime(2026, 12, 25, 10, 5))
    s5 = rs.add_schedule("paused topic", "11:00", enabled=False, now=datetime(2026, 12, 25, 6, 0))
    assert [x["id"] for x in rs.claim_due(datetime(2026, 12, 25, 9, 30))] == [s2["id"]]  # 90 min late within 120
    # at 10:15: s2 already fired today; s3 is 135 min late (outside its 30 min grace), s4 was created after 08:00 → none
    assert rs.claim_due(datetime(2026, 12, 25, 10, 15)) == [] and rs.get_schedule(s3["id"])["last_status"] == "never"
    # disabled schedules never fire (11:00 paused)
    assert rs.claim_due(datetime(2026, 12, 25, 11, 0, 30)) == []
    # weekdays-only schedule (Monday) does not fire Tuesday, fires Monday
    rs.clear_schedules()
    mon = rs.add_schedule("monday topic", "08:00", days=[0], now=datetime(2026, 12, 20, 6, 0))  # Sunday
    assert rs.claim_due(datetime(2026, 12, 22, 8, 1)) == []  # Tuesday
    due_mon = rs.claim_due(datetime(2026, 12, 21, 8, 1))
    assert [x["id"] for x in due_mon] == [mon["id"]]
    # Friday schedule: next run is the next upcoming Friday 08:00 (wall-clock independent, 0.49.0)
    fri = rs.update_schedule(mon["id"], days=[4], time="08:00")
    from datetime import timedelta as _td
    _now = datetime.now()
    _exp = _now.replace(hour=8, minute=0, second=0, microsecond=0)
    while _exp <= _now or _exp.weekday() != 4:
        _exp += _td(days=1)
    assert fri["next_run"].startswith(_exp.strftime("%Y-%m-%d %H:%M")), (fri["next_run"], _exp)
    # 23:50 occurrence caught up at 00:30 next day, keyed to occurrence date so the next night still runs
    rs.clear_schedules()
    late = rs.add_schedule("night topic", "23:50", catchup_minutes=120, now=datetime(2026, 12, 24, 10, 0))
    d1 = rs.claim_due(datetime(2026, 12, 25, 0, 30))
    assert [x["id"] for x in d1] == [late["id"]] and rs.get_schedule(late["id"])["last_fired_date"] == "2026-12-24"
    d2 = rs.claim_due(datetime(2026, 12, 25, 23, 51))
    assert [x["id"] for x in d2] == [late["id"]] and rs.get_schedule(late["id"])["last_fired_date"] == "2026-12-25"
    # next_run shows immediate pending catch-up while inside grace window
    rs.clear_schedules()
    pend = rs.add_schedule("pending", "08:00", now=datetime(2026, 12, 25, 6, 0))
    nr = rs.next_run_dt(rs.get_schedule(pend["id"]), datetime(2026, 12, 25, 9, 0))
    assert nr is not None and nr <= datetime(2026, 12, 25, 9, 1)


# ---------------- Phase 1: Hinglish/English command parsing ----------------
def test_schedule_command_parsing_hinglish_english_and_actions():
    cases = [
        ("Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo",
         "climate finance 2026", "08:00", None, ["docx", "pdf"], "APA 7"),
        ("har din subah 7:30 baje climate finance 2026 par auto research karo aur PDF phone par bhejo",
         "climate finance 2026", "07:30", None, ["docx", "pdf"], "APA 7"),
        ("schedule auto research on UPI fraud daily at 8:00 am PDF phone par bhejo",
         "upi fraud", "08:00", None, ["docx", "pdf"], "APA 7"),
        ("every day at 8 am auto research on renewable energy India 2026 and send PDF to phone",
         "renewable energy india 2026", "08:00", None, ["docx", "pdf"], "APA 7"),
        ("roz shaam 6 baje quantum computing 2026 par deep research karo aur Excel aur PDF phone bhejo",
         "quantum computing 2026", "18:00", None, ["docx", "pdf", "xlsx"], "APA 7"),
        ("Auto research on climate finance 2026 schedule karo daily 20:30",
         "climate finance 2026", "20:30", None, ["docx", "pdf"], "APA 7"),
        ("auto research on ESG reporting 2025 har Somvar subah 9 baje schedule karo word phone bhejo",
         "esg reporting 2025", "09:00", [0], ["docx", "pdf"], "APA 7"),
        ("auto research on gold prices weekdays at 7:15 am schedule karo PDF phone bhejo",
         "gold prices", "07:15", [0, 1, 2, 3, 4], ["docx", "pdf"], "APA 7"),
        ("auto research on bitcoin weekends 10 baje schedule karo phone bhejo",
         "bitcoin", "10:00", [5, 6], ["docx", "pdf"], "APA 7"),
        ("auto research on rupee Monday and Thursday shaam 5:45 baje schedule karo MLA style PDF phone bhejo",
         "rupee", [0, 3], None, ["docx", "pdf"], "MLA"),
    ]
    for text, topic, hhmm, days, formats, style in cases:
        sc = rs.match_command(text)
        assert sc is not None and sc["action"] == "add", (text, sc)
        if topic == "rupee":
            assert sc["topic"] == "rupee" and sc["time"] == "17:45" and sc["days"] == [0, 3]
            assert sc["style"] == "MLA" and sc["formats"] == ["docx", "pdf"]
        else:
            assert sc["topic"] == topic and sc["time"] == hhmm and sc["days"] == days, (text, sc)
            assert sc["formats"] == formats and sc["style"] == style, (text, sc)
    # actions
    assert rs.match_command("auto research schedule dikhao") == {"action": "list"}
    assert rs.match_command("list my auto research schedules") == {"action": "list"}
    assert rs.match_command("auto research schedule 2 pause karo") == {"action": "pause", "id": 2}
    assert rs.match_command("auto research schedule 2 resume karo") == {"action": "resume", "id": 2}
    assert rs.match_command("auto research schedule 2 hatao") == {"action": "remove", "id": 2}
    assert rs.match_command("delete research schedule #3") == {"action": "remove", "id": 3}
    assert rs.match_command("auto research schedule 2 abhi chalao") == {"action": "run_now", "id": 2}
    assert rs.match_command("run now research schedule 2") == {"action": "run_now", "id": 2}
    bad = rs.match_command("auto research schedule karo climate finance 2026")
    assert bad and bad["action"] == "invalid" and "Time batao" in bad["error"]
    # not schedule commands → None (normal Auto Research / Arena / unrelated stay untouched)
    assert rs.match_command("Auto research on climate finance 2026 aur PDF bana ke phone bhejo") is None
    assert rs.match_command("Arena se ESG reporting 2025 search karo aur PDF download karke phone par bhejo") is None
    assert rs.match_command("roz subah 8 baje weather schedule karo") is None
    assert rs.match_command("hello") is None


def test_schedule_handle_text_actions_and_route():
    r = df.route("Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo")
    assert r["kind"] == "research_schedule" and r["action"] == "add" and r["quiet"] is True and r["planner_calls"] == 0
    r_add = df.handle_text("Auto research on climate finance 2026 roz subah 8 baje schedule karo aur PDF phone bhejo",
                           source="voice")
    assert r_add["handled"] and r_add["action"] == "research_schedule_add" and r_add["quiet"] is True
    assert r_add["schedule"]["id"] == 1 and r_add["schedule"]["time"] == "08:00"
    assert "Research schedule #1 set: Every day 08:00 — climate finance 2026 (Word + PDF)" in r_add["answer"]
    r_add2 = df.handle_text("auto research on gold prices weekdays at 7:15 am schedule karo Excel phone bhejo")
    assert r_add2["action"] == "research_schedule_add" and r_add2["schedule"]["id"] == 2
    assert r_add2["schedule"]["formats"] == ["xlsx"] and r_add2["schedule"]["days"] == [0, 1, 2, 3, 4]
    r_list = df.handle_text("auto research schedule dikhao")
    assert r_list["action"] == "research_schedule_list" and len(r_list["schedules"]) == 2
    assert "#1 [ON] Every day 08:00 — climate finance 2026" in r_list["answer"]
    r_pause = df.handle_text("auto research schedule 2 pause karo")
    assert r_pause["action"] == "research_schedule_pause" and r_pause["schedule"]["enabled"] is False
    assert "PAUSED" in r_pause["answer"] and rs.get_schedule(2)["enabled"] is False
    r_res = df.handle_text("auto research schedule 2 resume karo")
    assert r_res["action"] == "research_schedule_resume" and rs.get_schedule(2)["enabled"] is True
    r_bad = df.handle_text("auto research schedule karo climate finance 2026")
    assert r_bad["action"] == "research_schedule_invalid" and "Time batao" in r_bad["answer"]
    r_missing = df.handle_text("auto research schedule 99 resume karo")
    assert r_missing["ok"] is False and "nahi mila" in r_missing["answer"]
    r_del = df.handle_text("auto research schedule 2 hatao")
    assert r_del["action"] == "research_schedule_remove" and r_del["ok"] is True and len(rs.list_schedules()) == 1
    # plain Auto Research (no schedule words) still routes to the immediate draft/auto lane
    assert df.route("Auto research on climate finance 2026 aur PDF bana ke phone bhejo")["kind"] == "draft"


# ---------------- Phase 1: execution + scheduler engine ----------------
def test_run_schedule_job_delivers_documents_to_phone_and_marks_result(monkeypatch, tmp_path):
    _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m, k)))
    s = rs.add_schedule("climate finance 2026", "08:00", formats=["docx", "pdf", "xlsx"],
                        now=datetime(2026, 12, 25, 6, 0))
    res = rs.run_schedule_job(rs.get_schedule(s["id"]))
    assert res["ok"] is True and res["status"] == "completed" and res["flow_id"]
    outs = res["outputs"]
    assert outs["engine"] == "ai+extractive" and {"docx", "pdf", "xlsx"} <= set(outs)
    rec = df.load_flow(res["flow_id"])
    assert rec["source"] == "schedule" and rec["recipe_id"] == "auto_research_document"
    assert rec["approval_method"] == "auto_recipe" and rec["params"]["topic"] == "climate finance 2026"
    assert rec["params"]["formats"] == ["docx", "pdf", "xlsx"] and rec["params"]["style"] == "APA 7"
    assert all(st["status"] == "done" for st in rec["steps"]), [(x["id"], x["status"]) for x in rec["steps"]]
    names = {Path(x).name for x in outs["phone_files"]}
    assert len(names) == 4 and {p.name for p in phone_dir.iterdir()} == names
    assert "onepager" in " ".join(names) and outs.get("onepager")
    assert notes and notes[-1][0] == "Files ready" and notes[-1][2].get("kind") == "files"
    assert set(notes[-1][2].get("files") or []) == names
    after = rs.get_schedule(s["id"])
    assert after["last_status"] == "completed" and after["last_flow_id"] == res["flow_id"]
    assert after["last_engine"] == "ai+extractive" and set(after["last_files"]) == names
    assert after["last_run_at"] > 0 and after["run_count"] == 0  # run_now path doesn't change claim counter
    # failure path: no sources → honest failure + schedule failure notification, nothing delivered
    monkeypatch.setattr(research, "gather_web", lambda *a, **k: [])
    s2 = rs.add_schedule("zzz unknown topic 2099", "09:00")
    res2 = rs.run_schedule_job(rs.get_schedule(s2["id"]))
    assert res2["ok"] is False and res2["status"] == "failed" and "Research plan failed" in res2["message"]
    after2 = rs.get_schedule(s2["id"])
    assert after2["last_status"] == "failed" and "No local or web sources" in after2["last_message"]
    assert notes[-1][0] == "Research schedule failed" and notes[-1][2].get("kind") == "schedule"
    assert len(list(phone_dir.iterdir())) == 4  # nothing new delivered


def test_schedule_run_now_sync_and_background_worker(monkeypatch, tmp_path):
    _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m, k)))
    s = rs.add_schedule("climate finance 2026", "08:00")
    emitted = []

    class Bridge:
        class _Sig:
            def emit(self, msg):
                emitted.append(msg)
        answer = _Sig()

    class Worker:
        bridge = Bridge()

    r_bg = df.handle_text("auto research schedule 1 abhi chalao", worker=Worker())
    assert r_bg["action"] == "research_schedule_run_now" and r_bg["ok"] is True and r_bg["background"] is True
    assert "shuru" in r_bg["answer"]
    deadline = time.time() + 25
    while time.time() < deadline and not (emitted and rs.get_schedule(1)["last_status"] == "completed"):
        time.sleep(0.05)
    assert emitted and "Research ready" in emitted[-1]
    assert rs.get_schedule(1)["last_status"] == "completed" and (phone_dir / Path(rs.get_schedule(1)["last_files"][0])).is_file()
    # sync run (unit test without worker) returns final flow preview + outputs
    r_sync = df.handle_text("auto research schedule 1 abhi chalao")
    assert r_sync["action"] == "research_schedule_run_now" and r_sync["ok"] is True and r_sync["background"] is False
    assert r_sync["flow"]["status"] == "completed" and r_sync["outputs"].get("docx")
    # missing schedule id
    r_miss = df.handle_text("run now research schedule 77")
    assert r_miss.get("ok") is False and "nahi mila" in r_miss["answer"]


def test_scheduler_tick_calls_runner_once_per_occurrence():
    s1 = rs.add_schedule("climate finance 2026", "08:00", now=datetime(2026, 12, 25, 6, 0))
    s2 = rs.add_schedule("upi fraud", "08:00", now=datetime(2026, 12, 25, 6, 0))
    calls = []

    def runner(sched, worker=None):
        calls.append((sched["id"], sched["_occurrence"], worker))
        return {"ok": True}

    class W:
        pass

    w = W()
    eng = rs.ResearchScheduler(worker=w, runner=runner, tick=5.0)
    assert eng.tick_once(datetime(2026, 12, 25, 7, 59)) == [] and calls == []
    ids = eng.tick_once(datetime(2026, 12, 25, 8, 0, 5))
    assert sorted(ids) == [s1["id"], s2["id"]]
    deadline = time.time() + 5
    while time.time() < deadline and len(calls) < 2:
        time.sleep(0.02)
    assert sorted(c[0] for c in calls) == [s1["id"], s2["id"]]
    assert all(c[1] == "2026-12-25 08:00" and c[2] is w for c in calls)
    assert eng.tick_once(datetime(2026, 12, 25, 8, 0, 40)) == [] and len(calls) == 2  # no duplicate
    assert eng.tick_once(datetime(2026, 12, 26, 8, 0, 10)) and len(calls) >= 4  # next day fires again
    # runner exception is recorded as a failed result (no crash)
    deadline = time.time() + 5
    while time.time() < deadline and any(rs.get_schedule(x)["last_status"] == "started" for x in (s1["id"], s2["id"])):
        time.sleep(0.02)

    def boom(sched, worker=None):
        raise RuntimeError("runner exploded")

    rs.clear_schedules()
    s3 = rs.add_schedule("boom topic", "10:00", now=datetime(2026, 12, 25, 6, 0))
    eng2 = rs.ResearchScheduler(runner=boom)
    assert eng2.tick_once(datetime(2026, 12, 25, 10, 0, 5)) == [s3["id"]]
    deadline = time.time() + 5
    while time.time() < deadline and rs.get_schedule(s3["id"])["last_status"] != "failed":
        time.sleep(0.02)
    assert rs.get_schedule(s3["id"])["last_status"] == "failed"
    assert "runner exploded" in rs.get_schedule(s3["id"])["last_message"]


# ---------------- Phase 1: dashboard API + UI ----------------
def test_schedule_portal_api_snapshot_and_today_card(monkeypatch, tmp_path, env_sandbox):
    from vani import dashboard, live, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    live.stop(); phone.stop()
    live._STATE["token"] = ""

    def _http(base, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode("utf-8", "replace")

    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.49.0" and data["portal"] == "portal-v30"
        assert data["research_schedules"] == [] and data["research_scheduler"]["catchup_minutes"] == 120
        st, raw = _http(base, "/api/portal/research-schedule", "POST",
                        {"action": "add", "topic": "climate finance 2026", "time": "08:00", "days": [0, 1, 2, 3, 4],
                         "formats": ["docx", "pdf", "xlsx"], "style": "APA 7"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["schedule"]["id"] == 1 and j["schedule"]["formats"] == ["docx", "pdf", "xlsx"]
        assert "Research schedule #1 set: Weekdays 08:00" in j["message"]
        assert j["schedules"][0]["topic"] == "climate finance 2026"
        st, raw = _http(base, "/api/portal")
        assert json.loads(raw)["research_schedules"][0]["time"] == "08:00"
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "pause", "id": 1})
        assert json.loads(raw)["schedules"][0]["enabled"] is False
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "resume", "id": 1})
        assert json.loads(raw)["schedules"][0]["enabled"] is True
        st, raw = _http(base, "/api/portal/research-schedule", "POST",
                        {"action": "update", "id": 1, "time": "09:15", "topic": "climate policy 2026"})
        ju = json.loads(raw)
        assert ju["schedule"]["time"] == "09:15" and ju["schedule"]["topic"] == "climate policy 2026"
        # invalid add → 400 with schedules snapshot still present
        try:
            _http(base, "/api/portal/research-schedule", "POST", {"action": "add", "topic": "", "time": "99:99"})
            assert False, "expected HTTP 400"
        except urllib.error.HTTPError as e:
            je = json.loads(e.read().decode("utf-8", "replace"))
            assert e.code == 400 and je["ok"] is False and "schedules" in je
        # run action spawns background job (monkeypatched to avoid network in this API test)
        called = []
        monkeypatch.setattr(rs, "spawn_run", lambda sid, worker=None, wait=False: (called.append((sid, wait)) or
                                                                                   {"ok": True, "message": "Schedule run started (test)."}))
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "run", "id": 1})
        jr = json.loads(raw)
        assert jr["ok"] and jr["started"] and called == [(1, False)]
        st, raw = _http(base, "/api/portal/research-schedule", "POST", {"action": "remove", "id": 1})
        assert json.loads(raw)["schedules"] == []
        st, html = _http(base, "/")
        for marker in ('id="rsCard"', "Auto Research schedules", 'id="rsTopic"', 'id="rsTime"', 'id="rsDays"',
                       'id="rsFormats"', 'id="rsAdd"', 'id="rsMonthDay"', 'id="rsDate"', 'id="rsOnlyNew"',
                       'id="rsLang"', 'id="rsTemplate"', "renderResearchSchedules()", "Run now", "rsAction('run'",
                       "rsAction('add'", "rsAction('remove'", "2 ghante"):
            assert marker in html, marker
        st, sw = _http(base, "/sw.js")
        assert "deep-portal-v30" in sw and "deep-portal-v24" not in sw
    finally:
        live.stop()


# ---------------- Phase 2: APK auto-save/open + phone page ----------------
def test_apk_033_native_auto_save_open_sources_and_binary_markers():
    root = Path("android/app/src/main/java/com/deep/phone")
    sync_src = (root / "DeepFileSync.java").read_text(encoding="utf-8")
    for marker in ("MediaStore.Downloads", "Environment.DIRECTORY_DOWNLOADS", 'PUBLIC_FOLDER = "DeepPhone"',
                   "IS_PENDING", "saveMediaStore", "saveLegacy", "DeepFileProvider", "PROVIDER_AUTH",
                   "syncAsync", "openNewestUnopened", "openSavedNow", "Intent.ACTION_VIEW", "FLAG_GRANT_READ_URI_PERMISSION",
                   "autoSave", "autoOpen", "setAutoSave", "setAutoOpen", "MAX_FILE_BYTES", "size mismatch",
                   "Download/"):
        assert marker in sync_src, marker
    main_src = (root / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("syncFiles(final String origin", "savedFiles()", "setFileAutoSave(boolean on)",
                   "setFileAutoOpen(boolean on)", "openSavedFile(final String name)", "callFileSyncResult",
                   "DeepFileSync.syncAsync", "onResume()"):
        assert marker in main_src, marker
    prov_src = (root / "DeepFileProvider.java").read_text(encoding="utf-8")
    for marker in ("extends ContentProvider", "openFile(Uri uri, String mode)", "OpenableColumns.DISPLAY_NAME",
                   "MODE_READ_ONLY", "read-only"):
        assert marker in prov_src, marker
    manifest = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android:name=".DeepFileProvider"', 'android:authorities="com.deep.phone.files"',
                   'android:grantUriPermissions="true"'):
        assert marker in manifest, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.38.0"' in build and 'VERSION_CODE = "25"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.38.0" and str(meta["versionCode"]) == "25"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    assert apk.stat().st_size == 517419
    with zipfile.ZipFile(apk) as z:
        assert {"AndroidManifest.xml", "classes.dex", "resources.arsc", "META-INF/MANIFEST.MF"} <= set(z.namelist())
        dex = z.read("classes.dex")
        for needle in (b"DeepFileSync", b"DeepFileProvider", b"syncFiles", b"savedFiles", b"openSavedFile",
                       b"MediaStore$Downloads", b"Download/DeepPhone"):
            assert needle in dex, needle


def test_phone_page_auto_save_markers_and_notify_files_metadata(monkeypatch):
    t = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ('id="phoneSaveBox"', 'id="pfSavePill"', 'id="pfOpenPill"', 'id="pfSyncNow"', 'id="pfToggleSave"',
                   'id="pfToggleOpen"', "nativeFileCap()", "window.__fileSyncResult=function(raw)",
                   "window.DeepApp.syncFiles(location.origin,tok,true", "DeepApp.openSavedFile",
                   "DeepApp.setFileAutoSave", "DeepApp.setFileAutoOpen", "Phone me saved", "data-open-saved",
                   "nativeSyncNow(true)", "nativeSyncNow(false)", "latest.kind==='files'", "Download/DeepPhone"):
        assert marker in t, marker
    # phone.notify carries structured files metadata for the native auto-save trigger; other notifications stay plain
    notes = []
    monkeypatch.setattr(phone, "NOTES", notes)
    monkeypatch.setattr(phone, "NOTES", notes)
    from vani import features as _features
    monkeypatch.setattr(_features, "on", lambda *a, **k: True)
    try:
        import vani.modes as _modes
        monkeypatch.setattr(_modes, "dnd_active", lambda *a, **k: False)
    except Exception:
        pass
    env = {"VANI_TELEGRAM_TOKEN": "", "VANI_TELEGRAM_CHAT": ""}
    phone.notify("Files ready", "a.pdf, b.docx — Files tab", env=env, kind="files", files=["C:/x/a.pdf", "../b.docx"])
    assert notes[-1]["kind"] == "files" and notes[-1]["files"] == ["a.pdf", "b.docx"]
    phone.notify("Plain", "hello", env=env)
    assert "kind" not in notes[-1] and "files" not in notes[-1]
    phone.NOTES[:] = []
    phone.notify("Files ready", "x", env=env, kind="files", files=["a.pdf"])
    assert phone.recent_notes(5)[-1]["kind"] == "files"


def test_version_044_env_and_readme_markers():
    import vani
    from vani import providers
    assert vani.__version__ == "0.49.0" and providers.VERSION == "0.49.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.49.0"
    assert '#define AppVersion "0.49.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_RESEARCH_SCHEDULER=true" in env_ex and "VANI_AUTO_RESEARCH_RUN=true" in env_ex
    app_src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ("ResearchScheduler", "VANI_RESEARCH_SCHEDULER", 'name="deep-research-scheduler"' if False else "ResearchScheduler(worker=self)"):
        assert marker in app_src, marker
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ('portal-v30', 'deep-portal-v30', '"/api/portal/research-schedule"', 'id="rsCard"',
                   "renderResearchSchedules()", "research_schedules", "next_run_label"):
        assert marker in live_src, marker
    df_src = Path("vani/deskflow.py").read_text(encoding="utf-8")
    for marker in ("def _handle_research_schedule", 'kind == "research_schedule"', "research_schedule_"):
        assert marker in df_src, marker
