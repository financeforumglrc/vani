"""0.45.0 — Crash-proof long tasks: PC task journal + auto/manual resume, portal card/API, phone resume.

Covers:
* task_journal: per-step atomic checkpoints, screenshot stripping, boot marking interrupted, auto-resume cap
  (VANI_TASK_RESUME_MAX) + age limit, manual resume past the cap, discard, terminal records never resurrected.
* Agent.run: checkpoint callback after every completed step + final status; resume_state continues from saved
  messages at the saved step (no system duplication, resume note appended), then clears resume_state.
* Worker: normal task creates a queued journal record; _task_thread marks running -> done and stores the answer;
  Stop marks the checkpoint stopped immediately (killed/slow task never auto-resumed); auto boot resume queues
  interrupted tasks; manual API resume works past the cap; full _task_thread resume path finishes done.
* Live portal: task_resume snapshot + POST /api/portal/task-resume (resume/discard) + dashboard card markers.
* Voice/typed commands: resume interrupted task / show interrupted tasks / discard interrupted task.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

import vani
from vani import agent as agent_mod, app as app_mod, features, live, phone, task_journal as tj


def _resp_tool(name, args, call_id):
    tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
    msg = SimpleNamespace(content="", tool_calls=[tc], reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)


def _fake_agent(max_steps=2, time_limit_s=0.0):
    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a.browser = SimpleNamespace(state=lambda: "URL: https://example.test/page", bridge_fallback=False, link=None,
                                _call=lambda *args, **k: {"url": "https://example.test/page"},
                                label_of=lambda i: "", read_page=lambda: "ok")
    a.max_steps = max_steps
    a.time_limit_s = time_limit_s
    a.on_status = lambda s: None
    a.on_say = lambda s: None
    a.confirm = lambda q: False
    a.confirm_risky = False
    a.stop_event = threading.Event()
    a.inbox = queue.Queue()
    a.history = []
    a.task_id = 0
    a.custom_instructions = ""
    a.reply_language = "hinglish"
    a.smart = None
    a.smart_always = False
    a._smart_on = False
    a.backends = [(None, "test-model")]
    a.client = None
    a._backend = 0
    a._main_failed_at = 0.0
    a.model = "test-model"
    a._app_in = ""
    a._app_steps = []
    a._unverified = []
    a._failed = []
    a._last_js = None
    a._action_js = 0
    a._used_skill = False
    a._visits = {}
    a._opened_links = False
    a._clicked_on = None
    a._pending_image = ""
    a.tools_used = []
    a.steps_run = 0
    a.last_error = ""
    a.cached_tokens = 0
    a.on_checkpoint = None
    a.resume_state = None
    return a


@pytest.fixture
def offline_agent(monkeypatch):
    monkeypatch.setattr("vani.launch.request", lambda *a, **k: "")
    monkeypatch.setattr("vani.vault.default_vault", lambda: SimpleNamespace(context_for=lambda q: ""))
    monkeypatch.setattr("vani.owner.context_for", lambda q: "")
    monkeypatch.setattr("vani.owner.owner_block", lambda: "")
    monkeypatch.setattr("vani.context.current_context", lambda b: "")
    monkeypatch.setattr("vani.second_brain.search_context", lambda q: "")
    monkeypatch.setattr("vani.dashboard.record_tool", lambda *a, **k: None)
    monkeypatch.setattr("vani.metrics.first_action", lambda *a, **k: None)
    monkeypatch.setattr("vani.usage.blocked", lambda *a, **k: "")
    monkeypatch.setattr("vani.usage.agent_call", lambda *a, **k: None)


# ---------------- task journal ----------------
def test_task_journal_checkpoints_boot_caps_and_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(tj, "DIR", tmp_path / "tasks")
    monkeypatch.delenv("VANI_TASK_RESUME", raising=False)
    monkeypatch.setenv("VANI_TASK_RESUME_MAX", "2")
    monkeypatch.setenv("VANI_TASK_RESUME_MAX_AGE_H", "24")
    assert tj.enabled() is True and tj.max_resumes() == 2
    jid = tj.create("research three laptops and write a comparison report", source="task", status="queued")
    assert jid and tj.load(jid)["status"] == "queued" and tj.load(jid)["step"] == 0
    # checkpoint after a step: screenshots stripped, tool output capped, step/state restored
    big = "x" * 12000
    msgs = [
        {"role": "system", "content": "SYS PROMPT"},
        {"role": "user", "content": "research three laptops"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function",
                                                              "function": {"name": "read_page", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": big},
        {"role": "user", "content": [{"type": "text", "text": "[screenshot]"},
                                     {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,QUJDRA=="}}]},
    ]
    saved = tj.save(jid, step=4, status="running", messages=msgs, failed=["click x"], unverified=["Enter"],
                    mode="browser", app_in="", app_steps=["Notepad"])
    assert saved and saved["step"] == 4 and saved["status"] == "running" and saved["failed"] == ["click x"]
    rec = tj.load(jid)
    raw = (tmp_path / "tasks" / f"{jid}.json").read_text(encoding="utf-8")
    assert "QUJDRA" not in raw and "data:image" not in raw and "[screenshot omitted]" in raw
    assert len(rec["messages"][3]["content"]) <= tj.MAX_TEXT * 2 and rec["messages"][0]["content"] == "SYS PROMPT"
    # app restarted without finishing the step: running -> interrupted -> resumable
    changed = tj.mark_boot()
    assert len(changed) == 1 and tj.load(jid)["status"] == "interrupted"
    assert len(tj.resume_candidates()) == 1 and tj.summary()["counts"]["interrupted"] == 1
    assert tj.summary()["counts"]["resumable"] == 1
    assert "messages" not in tj.summary()["interrupted"][0]  # API payload never carries the conversation
    # auto resume attempt 1 (simulate crash again while resuming)
    t1 = tj.take_resume(jid)
    assert t1.get("ok") and t1["resume_count"] == 1 and t1["step"] == 4 and t1["status"] == "resuming"
    assert tj.mark_boot() and tj.load(jid)["status"] == "interrupted"  # crashed again during resume
    t2 = tj.take_resume(jid)
    assert t2.get("ok") and t2["resume_count"] == 2
    tj.mark_boot()  # third crash: auto cap (2) reached
    assert tj.resume_candidates() == []
    blocked = tj.take_resume(jid)
    assert not blocked.get("ok") and "Auto-resume limit" in blocked.get("error", "")
    manual = tj.take_resume(jid, manual=True)
    assert manual.get("ok") and manual["resume_count"] == 3
    # finish terminal (Stop) -> late checkpoints can never resurrect it
    tj.finish(jid, "stopped", "Stopped by user")
    assert tj.load(jid)["status"] == "stopped" and not tj.is_resumable(tj.load(jid))
    tj.save(jid, status="running", step=99, messages=[{"role": "user", "content": "late"}])
    assert tj.load(jid)["status"] == "stopped" and tj.load(jid)["step"] == 4
    tj.finish(jid, "done", "late done")  # cannot overwrite a terminal record
    assert tj.load(jid)["status"] == "stopped" and tj.load(jid)["answer"] == "Stopped by user"
    assert tj.summary()["interrupted"] == [] and tj.summary()["recent"][0]["status"] == "stopped"
    # discard all interrupted records
    j2 = tj.create("second interrupted task")
    j3 = tj.create("third interrupted task")
    tj.mark_boot()
    assert len(tj.interrupted()) == 2
    gone = tj.discard()
    assert set(gone) == {j2, j3} and tj.interrupted() == [] and tj.load(j2)["status"] == "discarded"
    # stale record beyond max age is not auto-resumed but manual resume still works
    old = tj.create("old interrupted task")
    rec_old = tj.load(old)
    rec_old.update(status="interrupted", updated=time.time() - 30 * 3600, created=time.time() - 30 * 3600 - 60)
    (tmp_path / "tasks" / f"{old}.json").write_text(json.dumps(rec_old), encoding="utf-8")
    monkeypatch.setenv("VANI_TASK_RESUME_MAX", "5")
    assert tj.load(old)["status"] == "interrupted" and not tj.is_resumable(tj.load(old))
    assert tj.take_resume(old, manual=True).get("ok")
    # feature switch off: nothing created/resumed
    monkeypatch.setenv("VANI_TASK_RESUME", "0")
    assert tj.enabled() is False and tj.create("ignored while off") == "" and tj.resume_candidates() == []
    monkeypatch.setenv("VANI_TASK_RESUME", "true")


# ---------------- Agent checkpoint + resume ----------------
def test_agent_checkpoints_every_step_and_resumes_from_saved_messages(offline_agent, monkeypatch):
    monkeypatch.setenv("VANI_TASK_RESUME", "true")
    a = _fake_agent()
    snaps = []
    a.on_checkpoint = lambda s: snaps.append({**s, "messages": __import__("copy").deepcopy(s["messages"])})
    calls = {"n": 0}

    def complete(messages):
        calls["n"] += 1
        n = calls["n"]
        if n <= 2:
            return _resp_tool("read_page", {}, f"c{n}")
        return _resp_tool("finish", {"message": "Research report ready."}, f"c{n}")

    a._complete = complete
    a._execute_traced = lambda name, args: "Read page."
    run = getattr(agent_mod.Agent.run, "__wrapped__", agent_mod.Agent.run)
    ans = run(a, "research three laptops and write a comparison report")
    assert ans == "Research report ready." and a.steps_run == 3
    assert [(s["step"], s["status"]) for s in snaps] == [(1, "running"), (2, "running"), (3, "running"), (3, "done")]
    assert snaps[-1]["answer"] == "Research report ready."
    mid = snaps[1]  # checkpoint after step 2 (before finish); simulate a crash here
    jid = tj.create("research three laptops and write a comparison report")
    tj.save(jid, status="running", **{k: v for k, v in mid.items() if k != "status"})
    tj.mark_boot()
    rec = tj.take_resume(jid, manual=True)
    # resume in a fresh agent: must reuse saved messages, NOT rebuild from the system prompt, and continue at step 2
    b = _fake_agent()
    b.resume_state = rec
    b.snaps = []
    b.on_checkpoint = lambda s: b.snaps.append({**s, "messages": __import__("copy").deepcopy(s["messages"])})
    seen = {}

    def complete2(messages):
        seen["messages"] = __import__("copy").deepcopy(messages)
        return _resp_tool("finish", {"message": "Resumed and finished."}, "r1")

    b._complete = complete2
    b._execute_traced = lambda name, args: "Read page."
    ans2 = run(b, "research three laptops and write a comparison report")
    assert ans2 == "Resumed and finished." and b.steps_run == 3 and b.resume_state is None
    msgs = seen["messages"]
    assert msgs[0]["role"] == "system" and "SYS" not in msgs[0]["content"][:3]
    assert "resumed after Deep restarted at step 2" in msgs[-2]["content"]  # note sits right before the fresh state
    assert msgs[-1]["role"] == "user" and "[browser state]" in msgs[-1]["content"]
    assert any(m.get("role") == "tool" and "Read page." in m.get("content", "") for m in msgs[:12])
    assert b.snaps[-1]["status"] == "done" and b.snaps[-1]["answer"] == "Resumed and finished."
    tj.finish(jid, "done", ans2)


def test_agent_stop_before_step_returns_stopped(offline_agent):
    a = _fake_agent()
    snaps = []
    a.on_checkpoint = lambda s: snaps.append(s)
    a.stop_event.set()
    run = getattr(agent_mod.Agent.run, "__wrapped__", agent_mod.Agent.run)
    assert run(a, "long task") == "Stopped."
    assert snaps == [] and a.steps_run == 0  # no step started; the Worker/Stop path finalizes the journal


# ---------------- Worker integration ----------------
def _fake_worker(monkeypatch, agent_factory):
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.cfg = SimpleNamespace(model="test-model", browser="chrome")
    w.jobs = queue.Queue()
    w.tasks = {}
    w._tasks_lock = threading.RLock()
    w._draft_lock = threading.Lock()
    w._task_ids = iter(range(1, 1000))
    w._task_journals = {}
    w._task_results = {}
    w.busy = threading.Event()
    w.agent = None
    w.talk = None
    w.follow_until = 0.0
    w.speak = False
    w._answer = None
    w._answer_ev = threading.Event()
    w._meeting = None
    w.mouth = SimpleNamespace(stop=lambda: None)
    w.replies = []
    w._reply = lambda text, block=False: w.replies.append(str(text))
    w.bridge = SimpleNamespace(answer=SimpleNamespace(emit=lambda *a, **k: None),
                               notice=SimpleNamespace(emit=lambda *a, **k: None),
                               state=SimpleNamespace(emit=lambda *a, **k: None),
                               done=SimpleNamespace(emit=lambda *a, **k: None))
    w.pool = SimpleNamespace(submit=lambda fn, *a, **k: SimpleNamespace(cancel=lambda: False, fn=fn, args=a))

    def _new_agent(tid, task=None):
        a = agent_factory(tid, task)
        return a

    w._new_agent = _new_agent
    w._alias = lambda t: None
    for name in ("_start_task", "_resume_status_text", "_queue_resume_on_boot", "resume_interrupted",
                 "task_resume_api", "_enqueue_agent_task", "_task_thread", "request_stop"):
        setattr(w, name, getattr(app_mod.Worker, name).__get__(w, app_mod.Worker))
    return w


def test_worker_task_journal_lifecycle_resume_and_stop(monkeypatch):
    monkeypatch.setattr(tj, "DIR", Path(__import__("tempfile").mkdtemp(prefix="vanitj-w-")))
    monkeypatch.setenv("VANI_TASK_RESUME", "true")
    monkeypatch.setenv("VANI_TASK_RESUME_MAX", "1")
    agents = []

    def factory(tid, task):
        a = _fake_agent()
        agents.append(a)
        return a

    w = _fake_worker(monkeypatch, factory)
    text = "research three laptops and write a comparison report"
    tid = w._start_task(text)
    assert tid == 1 and 1 in w.tasks
    jid = w.tasks[1]["journal_id"]
    assert jid and tj.load(jid)["status"] == "queued" and tj.load(jid)["command"] == text
    assert w.jobs.empty() and w.busy.is_set()
    # _task_thread: queued -> running, agent gets checkpoint hook, answer -> journal done
    w._run_command = lambda text_, agent_, tid_: w._task_results.__setitem__(tid_, "Done via journal.")
    w._task_thread(1, text, agents[0])
    rec = tj.load(jid)
    assert rec["status"] == "done" and rec["answer"] == "Done via journal." and w.tasks == {} and not w.busy.is_set()
    assert agents[0].on_checkpoint is not None
    # simulate a crashed task: queued/running record left behind + messages checkpoint
    j2 = tj.create(text, source="task", status="queued")
    tj.save(j2, status="running", step=5, messages=[{"role": "system", "content": "SYS"},
                                                    {"role": "user", "content": text},
                                                    {"role": "tool", "content": "step output"}],
            failed=["x"], mode="browser")
    # boot scan marks it interrupted and queues auto-resume
    w._queue_resume_on_boot()
    assert tj.load(j2)["status"] == "interrupted"
    kind, payload = w.jobs.get_nowait()
    assert (kind, payload) == ("resume", j2)
    res = w.resume_interrupted(payload, manual=False)
    assert res["count"] == 1 and tj.load(j2)["resume_count"] == 1
    new_tid = max(w.tasks)
    new_agent = w.tasks[new_tid]["agent"]
    assert w.tasks[new_tid]["resumed"] is True and w.tasks[new_tid]["journal_id"] == j2
    assert isinstance(new_agent.resume_state, dict) and new_agent.resume_state["step"] == 5
    assert len(new_agent.resume_state["messages"]) == 3
    # crash again while resuming -> interrupted, but auto cap (1) is now reached
    tj.mark_boot()
    assert tj.load(j2)["status"] == "interrupted"
    w._queue_resume_on_boot()
    assert w.jobs.empty()  # auto-resume cap reached
    # manual API resume still queues (manual flag in payload) and resumes past the cap
    api = w.task_resume_api("resume", j2)
    assert api["ok"] and api["queued"] == 1
    kind, payload = w.jobs.get_nowait()
    assert kind == "resume" and isinstance(payload, tuple) and payload == (j2, True)
    res2 = w.resume_interrupted(payload[0], manual=payload[1])
    assert res2["count"] == 1 and tj.load(j2)["resume_count"] == 2
    # finish the resumed task through _task_thread -> journal done
    tids = [i for i, t in w.tasks.items() if t.get("journal_id") == j2]
    assert tids
    w._run_command = lambda text_, agent_, tid_: w._task_results.__setitem__(tid_, "Resumed work finished.")
    w._task_thread(tids[0], text, w.tasks[tids[0]]["agent"])
    assert tj.load(j2)["status"] == "done" and tj.load(j2)["answer"] == "Resumed work finished."
    # Stop cancels the checkpoint immediately (slow agent / app quit can never auto-resume it)
    w.tasks.clear()
    w.busy.clear()
    tid3 = w._start_task("another long research task")
    j3 = w.tasks[tid3]["journal_id"]
    # make the future cancellable so request_stop drops the queued task
    w.tasks[tid3]["future"] = SimpleNamespace(cancel=lambda: True)
    w.request_stop(None)
    assert tj.load(j3)["status"] == "stopped" and w.tasks == {} and not w.busy.is_set()
    assert "another long research task" not in [r.get("command") for r in tj.interrupted()]
    # discard via API
    j4 = tj.create("interrupted leftover")
    tj.mark_boot()
    d = w.task_resume_api("discard_all")
    assert d["ok"] and d["count"] == 1 and d["discarded"] == [j4]
    assert tj.interrupted() == [] and tj.load(j4)["status"] == "discarded"


def test_voice_resume_discard_list_commands(monkeypatch):
    monkeypatch.setattr(tj, "DIR", Path(__import__("tempfile").mkdtemp(prefix="vanitj-c-")))
    monkeypatch.setenv("VANI_TASK_RESUME", "true")
    w = _fake_worker(monkeypatch, lambda tid, task: _fake_agent())
    j = tj.create("voice interrupted task")
    tj.mark_boot()
    assert w._start_task("show interrupted tasks") == 0 and "voice interrupted task" in w.replies[-1]
    # resume with no running task: starts a real resumed task (agent.resume_state preserved)
    assert w._start_task("resume interrupted task") == 0
    assert w.tasks and any(t.get("resumed") for t in w.tasks.values())
    assert "Resume kar diya" in w.replies[-1]
    # discard a fresh interrupted checkpoint
    j2 = tj.create("discard me task")
    tj.mark_boot()
    # (j2 is covered by mark_boot only when created before mark_boot; ensure status interrupted)
    rec = tj.load(j2)
    if rec["status"] != "interrupted":
        rec["status"] = "interrupted"
        tj._write(rec)
    assert w._start_task("discard interrupted task") == 0
    assert tj.load(j2)["status"] == "discarded" and "discard" in w.replies[-1].lower()


# ---------------- Live portal API + page markers ----------------
def _http(base, path, method="GET", data=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_live_portal_task_resume_api_and_card(monkeypatch):
    monkeypatch.setattr(tj, "DIR", Path(__import__("tempfile").mkdtemp(prefix="vanitj-live-")))
    monkeypatch.setenv("VANI_TASK_RESUME", "true")
    w = _fake_worker(monkeypatch, lambda tid, task: _fake_agent())
    j = tj.create("live portal interrupted research task")
    tj.mark_boot()
    live.stop()
    old = dict(live._CONTROL)
    live.configure(task_resume=w.task_resume_api)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["portal"] == "portal-v26"
        tr = data["task_resume"]
        assert tr["enabled"] is True and tr["counts"]["interrupted"] == 1 and tr["interrupted"][0]["id"] == j
        assert tr["interrupted"][0]["command"] == "live portal interrupted research task"
        assert "messages" not in tr["interrupted"][0]
        # discard via POST API
        st, raw = _http(base, "/api/portal/task-resume", "POST", {"action": "discard", "id": j})
        out = json.loads(raw)
        assert st == 200 and out["ok"] and out["count"] == 1 and tj.load(j)["status"] == "discarded"
        assert out["task_resume"]["interrupted"] == []
        # create another interrupted record; manual resume queues for the worker
        j2 = tj.create("second live interrupted task")
        tj.mark_boot()
        st, raw = _http(base, "/api/portal/task-resume", "POST", {"action": "resume", "id": j2})
        out = json.loads(raw)
        assert st == 200 and out["ok"] and out["queued"] == 1 and out["ids"] == [j2]
        assert w.jobs.get_nowait() == ("resume", (j2, True))
        st, raw = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="resumeCard"', 'id="resumeBox"', "renderResume()", "/api/portal/task-resume",
                       "Crash-proof task resume", "data-resume-act", "Resume interrupted task"):
            assert marker in html, marker
    finally:
        live.stop()
        live._CONTROL.clear()
        live._CONTROL.update(old)


def test_version_0380_apk_0322_phone_resume_markers():
    import zipfile
    from vani import providers
    assert vani.__version__ == "0.45.0" and providers.VERSION == "0.45.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.45.0"
    assert '#define AppVersion "0.45.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.34.0" and meta["versionCode"] == "21"
    assert meta["size"] == apk.stat().st_size == 501035 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.34.0" and phone.apk_meta()["versionCode"] == "21"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"agent_task_resume", b"resumableRecord", b"resumeTask", b"discardResumable",
                       b"agentResume", b"agentDiscard", b"AGENT_RESUME", b"AGENT_DISCARD",
                       b"Resume task", b"task adhura tha", b"DeepKeepAliveService", b"MAX_TASK_MS"):
            if needle == b"MAX_TASK_MS":
                assert needle not in dex
            else:
                assert needle in dex, needle
        for perm in (b"WAKE_LOCK", b"FOREGROUND_SERVICE_SPECIAL_USE", b"REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"):
            assert (perm in man) or (perm.decode().encode("utf-16le") in man), perm
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.34.0"' in build and 'VERSION_CODE = "21"' in build
    java = Path("android/app/src/main/java/com/deep/phone")
    ar = (java / "AgentRunner.java").read_text(encoding="utf-8")
    for marker in ('PREFS_RESUME = "agent_task_resume"', "saveActiveRecord(ctx);", "clearActiveRecord(ctx);",
                   "touchActiveRecord(c);", "static JSONObject resumableRecord(Context ctx)",
                   "static String resumeTask(Context ctx)", "static String discardResumable(Context ctx)",
                   "startTaskInternal(ctx, g, fromVoice", "resumeSession", "startTaskInternal(ctx, g, true, s, st, true)",
                   "Resume task: ", "AGENT_RESUME", "AGENT_DISCARD", 'o.put("resume_available", rz != null)',
                   'payload.put("resumable", rz)', "rz.optInt(\"steps\", 0)",
                   "step++;\n            if (gen == runGen) saveActiveRecord(ctx);"):
        assert marker in ar, marker
    recv = (java / "AgentActionReceiver.java").read_text(encoding="utf-8")
    for marker in ('"com.deep.phone.AGENT_RESUME"', "AgentRunner.resumeTask(context)",
                   '"com.deep.phone.AGENT_DISCARD"', "AgentRunner.discardResumable(context)"):
        assert marker in recv, marker
    ma = (java / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("public String agentResume()", "public String agentDiscard()", "AgentRunner.resumeTask(getApplicationContext())"):
        assert marker in ma, marker
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ('id="agentResumeBox"', 'id="agentResumeBtn"', 'id="agentDiscardBtn"', "agentResume()",
                   "agentDiscard()", "Adhura task", "Resume task", "a.resumable", "renderAgent()"):
        assert marker in page, marker


def test_server_agent_status_resumable_roundtrip():
    from vani import android_agent as aa
    aa.reset_for_tests()
    try:
        st = aa.update_status({"state": "idle", "goal": "reels chalao", "steps": 9, "session": "s1",
                               "resumable": {"goal": "Reels chalao 10 baar", "steps": 7, "age_s": 45,
                                             "session": "should-not-leak"}})
        assert st["resumable"] == {"goal": "Reels chalao 10 baar", "steps": 7, "age_s": 45}
        st = aa.update_status({"state": "thinking", "goal": "new task", "steps": 1})
        assert st["resumable"] is None  # active/no-resume heartbeat clears it
        st = aa.update_status({"state": "idle", "resumable": {"goal": "x" * 400, "steps": 999999, "age_s": 10**12}})
        assert len(st["resumable"]["goal"]) == 200 and st["resumable"]["steps"] == 100000 and st["resumable"]["age_s"] == 10**9
        st = aa.update_status({"state": "idle", "resumable": {"goal": "", "steps": 2}})
        assert st["resumable"] is None
    finally:
        aa.reset_for_tests()
    assert aa.status()["resumable"] is None


def test_resume_feature_flag_and_command_parser():
    assert "task_resume" in features.BY_ID and features.BY_ID["task_resume"].env == "VANI_TASK_RESUME"
    assert len(features.FEATURES) == 54
    for text, want in (("resume interrupted task", "resume"), ("resume my last task", "resume"),
                       ("continue the unfinished task", "resume"), ("adhura task resume karo", "resume"),
                       ("show interrupted tasks", "list"), ("list pending tasks", "list"),
                       ("discard interrupted task", "discard"), ("adhura task hatao", "discard"),
                       ("cancel interrupted task", "discard"), ("open notepad", ""),
                       ("stop everything", ""), ("list tasks", "")):
        assert app_mod._resume_command(text) == want, text
