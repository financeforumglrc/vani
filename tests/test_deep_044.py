"""0.46.0 — Deep desktop automation upgrade: quiet deterministic launches/greeting, editable plan + Run gate,
typed step registry, per-upload Allow once approvals, foreground serialization, durable resume, zero-extra-cost
role routing, parallel bounded workers, local multilingual ASR profiles and the ESG reporting fixture recipe."""
from __future__ import annotations

import json
import os
import threading
import time
import zipfile
from pathlib import Path

import pytest

from vani import asr_profiles, deskflow as df, features, office, quick


@pytest.fixture(autouse=True)
def _fresh_df(monkeypatch, tmp_path):
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    df.reset_for_tests()
    yield
    df.reset_for_tests()


# ---------------- phase 1: deterministic local command layer ----------------
def test_greeting_and_exact_launch_aliases_are_quiet_and_zero_planner():
    assert df.route("Hey Deep, hi") == {"kind": "greeting", "reply": "Hi.", "quiet": True, "planner_calls": 0}
    assert df.route("hii")["reply"] == "Hi." and df.route("namaste deep")["kind"] == "greeting"
    for text, services in (
        ("open LM Arena", ["arena"]), ("L M Arena kholo", ["arena"]), ("Elemarina open karo", ["arena"]),
        ("एलेमरीना खोलो", ["arena"]),
        ("Claude open karo", ["claude"]), ("क्लॉड खोलो", ["claude"]),
        ("open Chat G P T", ["chatgpt"]), ("ChatGPT kholo", ["chatgpt"]),
        ("open Qwen", ["qwen"]), ("Qwen kholo", ["qwen"]),
        ("open DeepSeek", ["deepseek"]), ("Deep Seek open karo", ["deepseek"]),
    ):
        r = df.route(text)
        assert r["kind"] == "launch" and r["services"] == services and r["planner_calls"] == 0 and r["quiet"] is True, text
    both = df.route("Open ChatGPT and Qwen")
    assert both["kind"] == "launch" and both["services"] == ["chatgpt", "qwen"]
    assert both["urls"] == ["https://chatgpt.com/", "https://chat.qwen.ai/"]
    agent = df.route("Arena Agent Mode kholo")
    assert agent["kind"] == "launch" and agent["urls"] == ["https://lmarena.ai/agent"]
    assert df.route("lmarena.ai kholo")["urls"] == ["https://lmarena.ai/"]
    # unknown/ambiguous names never launch
    assert df.route("open My Bank")["kind"] == "passthrough"
    assert df.route("open Arena then prepare a research plan")["kind"] == "draft"
    # unknown destinations get no fuzzy side effect
    assert df.route("kholo LM Arena")["kind"] == "passthrough"


def test_compound_request_enters_draft_and_never_partially_executes():
    text = ("Open Arena, go to Agent, and prepare a dissertation on ESG reporting from 2000 to 2026. "
            "Review sections, verify citations and give final Word and PDF.")
    r = df.route(text)
    assert r["kind"] == "draft"
    calls = []
    adapters = df.DefaultAdapters(fixture=True, recorder=calls)
    draft = df.create_draft(text, source="typed")
    p = df.preview(draft)
    assert p["status"] == "draft" and p["step_count"] >= 9 and p["conditional_count"] >= 2
    assert p["recipe_id"] == "esg_reporting_2000_2026" and p["approved"] is False
    assert "1,000-word" in p["repeat_estimate"] or "1,000-word" in str(p["repeat_estimate"])
    assert any(s["number"] == 1 and s["title"] for s in p["steps"])
    assert calls == []  # draft validation never executed anything
    # text field Enter cannot approve; stale/wrong revision rejected
    with pytest.raises(df.PlanNotApproved):
        df.approve_run(draft["id"], draft["revision"], method="enter_in_text")
    with pytest.raises(df.StaleRevision):
        df.approve_run(draft["id"], draft["revision"] + 1, method="run_button")
    with pytest.raises(df.PlanNotApproved):
        df.run_flow(draft["id"], adapters=adapters)
    assert calls == []
    # focused Run approves only the current validated revision
    appr = df.approve_run(draft["id"], draft["revision"], method="run_button")
    assert appr["approved_revision"] == appr["revision"]
    # editing the transcript regenerates steps, bumps revision and invalidates approval
    edited = df.edit_transcript(draft["id"], text + " MLA style chahiye title: ESG disclosure in India")
    assert edited["revision"] == 2 and edited["approved_revision"] is None and edited["status"] == "draft"
    assert edited["params"]["citation_style"] == "MLA" and edited["params"]["title"] == "ESG disclosure in India"
    with pytest.raises(df.StaleRevision):
        df.approve_run(draft["id"], 1, method="run_button")
    with pytest.raises(df.PlanNotApproved):
        df.run_flow(draft["id"], adapters=adapters)  # old approval cannot launch modified plan


def test_quick_aliases_and_planner_validation():
    assert quick.parse("open LM Arena") == ("sites", ["https://lmarena.ai/"])
    assert quick.parse("Qwen kholo") == ("sites", ["https://chat.qwen.ai/"])
    assert quick.parse("Claude open karo") == ("sites", ["https://claude.ai/"])
    # planner steps are validated and untrusted permission/approval fields stripped
    steps = df.validate_steps([
        {"id": "open", "operation": "site.open", "inputs": {"url": "https://arena.ai/", "approved": True,
                                                            "permission": "all", "price": "free"}},
        {"id": "review", "operation": "manual.review", "depends_on": ["open", "ghost"], "inputs": {}},
    ])
    assert len(steps) == 2 and "approved" not in steps[0]["inputs"] and "permission" not in steps[0]["inputs"]
    assert steps[1]["depends_on"] == ["open"]
    with pytest.raises(df.DeskflowError):
        df.validate_steps([{"id": "x", "operation": "shell.exec", "inputs": {"cmd": "dir"}}])
    with pytest.raises(df.DeskflowError):
        df.validate_steps([{"id": "x", "operation": "site.open", "inputs": {}}])
    seen = {}

    def fake_complete(route, messages):
        seen["route"] = route
        return json.dumps({"steps": [{"id": "open_qwen", "operation": "site.open",
                                      "inputs": {"url": "https://chat.qwen.ai/", "permission": "admin"}}]})

    monkeypatch_env = {"OPENCODE_API_KEY": "test", "VANI_PLANNER_MODEL": "deepseek-v4.1-flash"}
    steps = df.plan_with_planner("open Qwen and plan something", complete=fake_complete, env=monkeypatch_env)
    assert seen["route"]["provider"] == "opencode" and seen["route"]["model"] == "deepseek-v4.1-flash"
    clean = df.validate_steps(steps)
    assert clean[0]["operation"] == "site.open" and "permission" not in clean[0]["inputs"]


# ---------------- phase 2/3: typed steps, approval, uploads, concurrency, resume ----------------
def _upload_draft():
    planner = lambda text: [{"id": "up", "operation": "site.upload",
                             "inputs": {"service": "example", "domain": "example.com", "artifact": "report.txt"}}]
    rec = df.create_draft("upload the report", planner=planner)
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    return rec


def test_per_upload_allow_once_bound_to_content_destination_and_use():
    calls = []
    adapters = df.DefaultAdapters(fixture=True, recorder=calls)
    rec = _upload_draft()
    p = df.run_flow(rec["id"], adapters=adapters, fixture=True)
    assert p["status"] == "awaiting_confirmation" and p["pending"]["kind"] == "upload"
    assert p["pending"]["service"] == "example" and p["pending"]["domain"] == "example.com"
    assert calls == []  # nothing transferred before approval
    pid = p["pending"]["id"]
    # deny/decline -> no bytes leave and step stops
    df.resolve_upload(rec["id"], pid, "skip")
    p2 = df.run_flow(rec["id"], adapters=adapters, fixture=True)
    assert p2["status"] == "completed" and calls == []  # optional/skipped upload did not transfer
    assert any(s["id"] == "up" and s["status"] in ("skipped", "done") for s in p2["steps"])
    # allow once -> exact fingerprint consumed once; replay/retry/destination change rejected
    rec2 = _upload_draft()
    pending = df.run_flow(rec2["id"], adapters=df.DefaultAdapters(fixture=True, recorder=[]), fixture=True)["pending"]
    df.resolve_upload(rec2["id"], pending["id"], "allow_once")
    cur = df.load_flow(rec2["id"])
    ap_id = next(iter(cur["approvals"]))
    step = cur["steps"][0]
    orig_fp = cur["approvals"][ap_id]["fingerprint"]
    with pytest.raises(df.UploadBlocked):
        df.authorize_transfer(cur, step, ap_id, fingerprint=orig_fp + "x", service="example", domain="example.com")
    with pytest.raises(df.UploadBlocked):
        df.authorize_transfer(cur, step, ap_id, fingerprint=orig_fp, service="example", domain="evil.example")
    with pytest.raises(df.UploadBlocked):
        df.authorize_transfer(cur, step, ap_id, fingerprint=orig_fp, service="example", domain="example.com", retry=True)
    ap = df.authorize_transfer(cur, step, ap_id, fingerprint=orig_fp, service="example", domain="example.com")
    assert ap["consumed"] is True
    with pytest.raises(df.UploadBlocked):
        df.authorize_transfer(cur, step, ap_id, fingerprint=orig_fp, service="example", domain="example.com")
    # changed plan revision invalidates approvals
    df.edit_transcript(rec2["id"], "upload the report again")
    with pytest.raises(df.UploadBlocked):
        df.resolve_upload(rec2["id"], pending["id"], "allow_once")
    # restart/session change invalidates restored approvals
    rec3 = _upload_draft()
    p = df.run_flow(rec3["id"], adapters=df.DefaultAdapters(fixture=True, recorder=[]), fixture=True)
    df.resolve_upload(rec3["id"], p["pending"]["id"], "allow_once")
    df._new_session()
    cur3 = df.load_flow(rec3["id"])
    with pytest.raises(df.UploadBlocked):
        df.authorize_transfer(cur3, cur3["steps"][0], next(iter(cur3["approvals"])), fingerprint="x",
                              service="example", domain="example.com")


def test_upload_allow_once_transfers_then_requires_fresh_approval_on_retry():
    calls = []
    adapters = df.DefaultAdapters(fixture=True, recorder=calls)
    rec = _upload_draft()
    p = df.run_flow(rec["id"], adapters=adapters, fixture=True)
    # fingerprint the runner generated is opaque; capture from pending and reuse via resolve_upload
    ap = p["pending"]
    df.resolve_upload(rec["id"], ap["id"], "allow_once")
    out = df.run_flow(rec["id"], adapters=adapters, fixture=True)
    # First run_flow's gate fingerprint differs from internal plan? resolve uses pending id so must match
    assert out["status"] == "completed" and any(c["op"] == "transfer_allowed" for c in calls), out
    assert any(s["id"] == "up" and s["status"] == "done" for s in out["steps"])


def test_foreground_lock_serializes_and_background_workers_are_bounded():
    adapters = df.DefaultAdapters(fixture=True)
    rec = df.create_draft("open Arena and prepare a research draft")
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    assert df._FOREGROUND_LOCK.acquire(blocking=False)
    try:
        with pytest.raises(df.ForegroundBusy):
            df.run_flow(rec["id"], adapters=adapters, fixture=True)
    finally:
        df._FOREGROUND_LOCK.release()
    barrier = threading.Barrier(2, timeout=5)
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def task():
        with lock:
            active["now"] += 1; active["max"] = max(active["max"], active["now"])
        barrier.wait()
        time.sleep(0.05)
        with lock:
            active["now"] -= 1
        return {"artifact": "ok"}

    out = df.run_parallel_workers([task, task], max_workers=2)
    assert len(out) == 2 and all(o["ok"] and o["result"] == {"artifact": "ok"} for o in out)
    assert active["max"] == 2
    bad = df.run_parallel_workers([lambda: (_ for _ in ()).throw(ValueError("boom"))], max_workers=2)
    assert bad[0]["ok"] is False and "boom" in bad[0]["error"]


def test_pause_resume_cancel_and_crash_resume_never_duplicates_upload():
    rec = _upload_draft()
    p = df.pause_flow(rec["id"])
    assert p["status"] == "paused"
    p = df.resume_flow(rec["id"])
    assert p["status"] == "ready"
    p = df.cancel_flow(rec["id"])
    assert p["status"] == "cancelled"
    calls = []
    p2 = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True, recorder=calls), fixture=True)
    assert p2["status"] == "cancelled" and calls == []  # cancelled plan never runs or uploads


# ---------------- phase 5: zero-extra-cost model roles ----------------
def test_zero_cost_role_routing_fails_closed_and_allows_go_and_verified_free():
    go = df.validate_route("opencode", "https://opencode.ai/inference/go/openai/v1", "deepseek-v4.1-flash", "go")
    assert go["incremental_usd"] == 0.0 and go["tariff"] == "go"
    assert df.choose_route("planner", {"OPENCODE_API_KEY": "k", "VANI_PLANNER_MODEL": "deepseek-v4.1-flash"})["provider"] == "opencode"
    with pytest.raises(df.QuotaBlocked):
        df.choose_route("planner", {"OPENCODE_API_KEY": "k", "VANI_PLANNER_MODEL": "deepseek-v4-pro-paid"})
    with pytest.raises(df.QuotaBlocked):
        df.validate_route("opencode", "https://opencode.ai/inference/openai/v1", "deepseek-v4.1-flash", "go")
    with pytest.raises(df.QuotaBlocked):
        df.validate_route("sensenova", "https://token.sensenova.ai/v1", "sensenova-6.9-flash", "paid")
    with pytest.raises(df.QuotaBlocked):
        df.validate_route("groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-20b", "free", env={})
    env = {"VANI_ZERO_COST_OK": "groq,cerebras"}
    assert df.choose_route("helper", env)["provider"] == "groq"
    with pytest.raises(df.QuotaBlocked):
        df.choose_route("helper", {})
    assert df.choose_route("citation", {})["provider"] == "local"
    assert df.choose_route("greeting", {})["provider"] == "local"
    with pytest.raises(df.QuotaBlocked):
        df.plan_with_planner("x", complete=None, env={"OPENCODE_API_KEY": "k"})


# ---------------- phase 3/4: ASR profiles ----------------
def test_asr_profiles_multilingual_cpu_default_and_benchmark_harness():
    p = asr_profiles.active({})
    assert p["id"] == "fast_cpu" and p["multilingual_only"] and p["push_to_talk"] is True
    assert asr_profiles.multilingual_model("small.en", p) == "small"
    kw = asr_profiles.faster_whisper_kwargs(p)
    assert kw["model_size"] in ("base", "small", "medium") and not kw["model_size"].endswith(".en")
    assert kw["device"] == "cpu" and kw["compute_type"] == "int8" and kw["beam_size"] == 1 and kw["language"] == "auto"
    ok, why = asr_profiles.vulkan_ready({})
    assert ok is False and "VANI_WHISPER_CLI" in why
    res = asr_profiles.transcribe_external(asr_profiles.PROFILES["vulkan"], "x.wav", env={})
    assert res["ok"] is False and res["fallback"] == "fast_cpu"
    assert asr_profiles.push_to_talk_available() is True
    lat = {"i": 0}

    def fake(audio):
        lat["i"] += 1
        time.sleep(0.005)
        return "ESG reporting 2000 to 2026"

    bench = asr_profiles.benchmark_profile(p, ["a", "b", "c"], fake, warmups=1)
    assert bench["samples"] == 3 and bench["warm_p50_ms"] >= 4.0 and bench["warm_p95_ms"] >= bench["warm_p50_ms"]
    assert lat["i"] == 4 and bench["outputs"][0].startswith("ESG")


# ---------------- phase 6: ESG recipe fixture, chunking, protected content, output files ----------------
def _esg_fixture_text(words_target: int = 9000) -> str:
    block = ("ESG reporting evolved through voluntary disclosure and adopted standards (ISSB, 2023) [1]. "
             "Critical analysis shows adoption grew 42% across jurisdictions while assurance remained uneven [2]. "
             "As Smith (2020) notes, “materiality matters,” and the quote must remain unchanged. ")
    paras = ["# ESG Reporting 2000-2026\n"]
    sections = ["## Introduction", "## Standards Evolution", "## Empirical Evidence", "## Comparative Analysis",
                "## Implementation Challenges", "## Conclusion"]
    rep = max(4, words_target // (len(sections) * 3 * df.word_count(block)))
    for i, head in enumerate(sections):
        paras.append(head + "\n")
        for _ in range(3):
            paras.append((block * rep).strip() + "\n")
        if i == 2:
            paras.append("| Year | Standard | Status |\n| --- | --- | --- |\n| 2000 | GRI | Early |\n| 2023 | ISSB | Adopted |\n")
    return "\n".join(paras)


def test_esg_recipe_chunking_merge_and_protected_content(tmp_path):
    text = _esg_fixture_text(9000)
    assert df.word_count(text) >= 8500
    chunks = df.split_chunks(text, 1000)
    assert len(chunks) >= 9 and all(c["words"] <= 1000 for c in chunks)
    assert [c["index"] for c in chunks] == list(range(1, len(chunks) + 1))
    # out-of-order completion merges by chunk index and preserves protected tokens/quotes/table/citations
    reviewed = [df.review_chunk_locally(c) for c in reversed(chunks)]
    out_of_order = [{"index": c["index"], "text": r["text"], "heading": c["heading"], "protected": c["protected"]}
                    for c, r in zip(reversed(chunks), reviewed)]
    merged = df.merge_chunks(out_of_order)
    assert merged["chunks"] == len(chunks)
    for token in ("(ISSB, 2023)", "[1]", "[2]", "42%", "“materiality matters,”", "| 2023 | ISSB | Adopted |"):
        assert token in merged["text"], token
    # a rewrite removing protected content is rejected by local review; previous text kept
    bad = dict(chunks[0]); bad["text"] = (bad.get("text") or "").replace("[1]", "")
    r = df.review_chunk_locally({**bad, "protected": chunks[0]["protected"]})
    assert r["accepted"] is False and "protected" in r["reason"]


def test_esg_fixture_run_produces_word_pdf_summary_and_styles(tmp_path):
    src = tmp_path / "esg-source.md"
    src.write_text(_esg_fixture_text(9000), encoding="utf-8")
    out = tmp_path / "out-apa"
    res = df.run_esg_fixture(str(src), out)
    assert res["status"] == "completed" and not res.get("pending"), res
    assert all(s["status"] == "done" for s in res["steps"]), [(s["id"], s["status"]) for s in res["steps"]]
    docx_p = Path(res["outputs"]["docx"]); pdf_p = Path(res["outputs"]["pdf"]); rs_p = Path(res["outputs"]["review_summary"])
    assert docx_p.is_file() and pdf_p.is_file() and rs_p.is_file()
    docx_doc = office.read_document(docx_p)
    assert "ESG" in docx_doc["text"] and "ISSB" in docx_doc["text"] and "42%" in docx_doc["text"]
    assert pdf_p.read_bytes()[:4] == b"%PDF"
    summary = rs_p.read_text(encoding="utf-8")
    assert "APA 7" in summary and "Citations detected" in summary and "human review" in summary
    split = next(s for s in res["steps"] if s["id"] == "extract_split")
    assert split["evidence"]["chunk_count"] >= 9 and split["evidence"]["total_words"] >= 8500
    assert res["adapter_calls"] and all(c["op"] in ("open_url", "manual_handoff") for c in res["adapter_calls"])
    # only optional formatting handoff opened Arena; no external document transfer occurred
    assert not any(c["op"] == "transfer_allowed" or c["op"] == "transfer_chunk" for c in res["adapter_calls"])

    # MLA style + university template parameter override reflected in outputs
    rec = df.create_draft("Open Arena, prepare ESG reporting dissertation 2000 to 2026 MLA style",
                          out_root=str(tmp_path / "out-mla"), source_path=str(src),
                          settings={"template": "C:/templates/university.docx"})
    assert rec["params"]["citation_style"] == "MLA" and rec["params"]["style"] == "university_template"
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    out2 = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True), fixture=True, fixture_source=str(src))
    assert out2["status"] in ("completed", "awaiting_confirmation")
    if out2["status"] == "awaiting_confirmation":
        df.resolve_handoff(rec["id"], confirmed=False)  # optional Arena format handoff skipped
        out2 = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True), fixture=True, fixture_source=str(src))
    assert out2["status"] == "completed"
    assert "MLA" in Path(out2["outputs"]["docx"]).name or Path(out2["outputs"]["docx"]).is_file()
    summary2 = Path(out2["outputs"]["review_summary"]).read_text(encoding="utf-8")
    assert "university_template" in summary2 or "MLA" in summary2


def test_esg_without_fixture_pauses_for_manual_handoff_and_optional_step_can_skip(tmp_path):
    src = tmp_path / "src.md"; src.write_text(_esg_fixture_text(1200), encoding="utf-8")
    rec = df.create_draft("prepare ESG reporting 2000 to 2026", source="voice", source_path=str(src),
                          out_root=str(tmp_path / "liveout"))
    df.approve_run(rec["id"], rec["revision"], method="focused_enter")
    p = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=False), fixture=False)
    assert p["status"] == "awaiting_confirmation" and p["pending"]["kind"] == "handoff"
    assert p["pending"]["service"] == "arena" and "message" in p["pending"]
    # decline/skip optional handoff; run continues locally with no external submission
    df.resolve_handoff(rec["id"], confirmed=False)
    p2 = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=False), fixture=False)
    assert p2["status"] in ("completed", "awaiting_confirmation")
    assert any(s["id"] == "arena_handoff" and s["status"] == "skipped" for s in p2["steps"])
    # answer route status text includes progress
    assert "step" in df.status_text(rec["id"]).lower()


def test_deskflow_handle_text_shared_router_and_worker_active_flow(tmp_path):
    class FakeBrowser:
        def __init__(self): self.opened = []
        def open_site(self, url): self.opened.append(url)

    agent = type("A", (), {"browser": FakeBrowser()})()
    r = df.handle_text("open Chat G P T and Qwen", agent=agent)
    assert r["handled"] and r["quiet"] is True and r["answer"] == ""
    assert agent.browser.opened == ["https://chatgpt.com/", "https://chat.qwen.ai/"]
    r2 = df.handle_text("Hi")
    assert r2["handled"] and r2["answer"] == "Hi."
    r3 = df.handle_text("Open Arena, go to Agent, and prepare a dissertation on ESG reporting 2000 to 2026")
    assert r3["handled"] and r3["action"] == "draft" and "Plan v1" in r3["answer"]
    assert r3["flow"]["step_count"] >= 9
    r4 = df.handle_text("what step are you on?")
    assert r4["handled"] and "Plan" in r4["answer"]
    r5 = df.handle_text("pause")
    assert r5["handled"] and df.latest_active()["status"] == "paused"
    r6 = df.handle_text("resume")
    assert r6["handled"] and df.latest_active()["status"] == "ready"
    r7 = df.handle_text("Deep, stop")
    assert r7["handled"] and df.all_flows()[0]["status"] == "cancelled"


def test_deskflow_portal_api_and_card(monkeypatch, tmp_path, env_sandbox):
    import base64
    import urllib.error
    import urllib.request
    from vani import dashboard, live, phone, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    live.stop(); phone.stop()
    live._STATE["token"] = ""

    def _http(base, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")

    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["portal"] == "portal-v27" and data["deskflow"]["enabled"] is True
        for k in ("active", "flows", "uploads", "budget"):
            assert k in data["deskflow"]
        # draft preview through API never runs anything until focused Run approval
        st, raw = _http(base, "/api/portal/deskflow", "POST",
                        {"action": "draft", "text": "Open Arena, go to Agent, and prepare a dissertation on ESG reporting from 2000 to 2026"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["deskflow"]["active"]["step_count"] >= 9
        assert j["deskflow"]["active"]["approved"] is False and j["deskflow"]["active"]["revision"] == 1
        fid = j["deskflow"]["active"]["id"]
        assert j["deskflow"]["active"]["repeat_estimate"]
        # edit bumps revision and invalidates approval
        st, raw = _http(base, "/api/portal/deskflow", "POST", {"action": "edit", "id": fid, "text": "prepare ESG reporting 2000 to 2026 MLA style"})
        j = json.loads(raw)
        assert st == 200 and j["deskflow"]["active"]["revision"] == 2 and j["deskflow"]["active"]["approved"] is False
        # Enter inside the text field cannot run
        st, raw = _http(base, "/api/portal/deskflow", "POST", {"action": "run", "id": fid, "revision": 2, "method": "enter_in_text"})
        j = json.loads(raw)
        assert st == 400 and j["ok"] is False and "Enter inside the transcript" in j["error"]
        # stale revision rejected
        st, raw = _http(base, "/api/portal/deskflow", "POST", {"action": "run", "id": fid, "revision": 1, "method": "run_button"})
        assert st == 400 and json.loads(raw)["ok"] is False
        # cancel cleans the active plan
        st, raw = _http(base, "/api/portal/deskflow", "POST", {"action": "cancel", "id": fid})
        assert st == 200 and json.loads(raw)["deskflow"]["active"] is None
        st, raw = _http(base, "/")
        html = raw
        for marker in ('id="dfCard"', 'id="dfTranscript"', 'id="dfRun"', "renderDeskflow()", "Allow once",
                       "Desktop Upgrade", "Save edits", "Pause", "Resume", "Cancel", "reward" if False else "editable plan"):
            assert marker in html, marker
    finally:
        live.stop()


def test_arena_search_download_recipe_fixture_and_manual_handoff_delivery(tmp_path, monkeypatch):
    from vani import phone
    dl = tmp_path / "Downloads"; dl.mkdir()
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda title, msg, **k: notes.append((title, msg)))
    # 1) fixture run: prompt prepared + open Arena Agent Mode + manual handoff + import chosen PDF + deliver to phone Files
    rec = df.create_draft("Arena se ESG reporting 2025 search karo aur PDF download karke phone par bhejo",
                          source="typed", settings={"downloads_dir": str(dl)})
    p = df.preview(rec)
    assert p["recipe_id"] == "arena_search_download" and p["step_count"] == 5
    assert rec["params"]["query"] == "ESG reporting 2025" and rec["params"]["output_format"] == "PDF", rec["params"]
    assert "Research and answer this request: ESG reporting 2025" in rec["params"]["prompt"]
    pdf = dl / "esg-result.pdf"; pdf.write_bytes(b"%PDF-1.4 test arena result\n")
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    out = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True), fixture=True, fixture_source=str(pdf))
    assert out["status"] == "completed", [(s["id"], s["status"]) for s in out["steps"]]
    assert out["outputs"]["downloaded_file"] == str(pdf) and Path(out["outputs"]["phone_file"]).is_file()
    delivered = Path(out["outputs"]["phone_file"])
    assert delivered.read_bytes() == pdf.read_bytes() and delivered.parent == phone_dir and delivered.name == "esg-result.pdf"
    assert notes and "esg-result.pdf" in notes[-1][1] and "Files" in notes[-1][1]
    steps = {s["id"]: s for s in out["steps"]}
    assert steps["prepare_prompt"]["evidence"]["prompt_file"] and "query" in steps["prepare_prompt"]["evidence"]
    assert steps["open_arena"]["evidence"]["opened"] == "https://lmarena.ai/agent"
    assert steps["arena_handoff"]["evidence"]["selected_file"] == str(pdf)
    assert steps["deliver_phone"]["evidence"]["filename"] == "esg-result.pdf"

    # 2) non-fixture: manual handoff pauses, then auto-detects newest new download in Downloads and delivers it
    dl2 = tmp_path / "Downloads2"; dl2.mkdir()
    rec2 = df.create_draft("LM Arena me climate finance 2026 search karo aur Excel download karke phone par bhejo",
                           source="voice", settings={"downloads_dir": str(dl2)})
    assert rec2["params"]["output_format"] == "Excel (XLSX)" and "climate finance 2026" in rec2["params"]["query"], rec2["params"]
    (dl2 / "old.pdf").write_bytes(b"%PDF old"); os.utime(dl2 / "old.pdf", (time.time() - 3600, time.time() - 3600))
    df.approve_run(rec2["id"], rec2["revision"], method="focused_enter")
    calls = []
    out2 = df.run_flow(rec2["id"], adapters=df.DefaultAdapters(fixture=False, recorder=calls), fixture=False)
    assert out2["status"] == "awaiting_confirmation" and out2["pending"]["kind"] == "handoff"
    assert any(c["op"] == "open_url" and c["url"] == "https://lmarena.ai/agent" for c in calls)
    # user downloads a fresh xlsx and confirms without selecting a file → watcher imports newest (not old.pdf)
    fresh = dl2 / "climate-finance.xlsx"; fresh.write_bytes(b"PK\x03\x04 fake xlsx data")
    os.utime(fresh, (time.time() + 2, time.time() + 2))
    df.resolve_handoff(rec2["id"], confirmed=True, selected_file="")
    out3 = df.run_flow(rec2["id"], adapters=df.DefaultAdapters(fixture=False, recorder=calls), fixture=False)
    assert out3["status"] == "completed", [(s["id"], s["status"]) for s in out3["steps"]]
    assert out3["outputs"]["filename"] == "climate-finance.xlsx" and out3["outputs"]["downloaded_file"] == str(fresh)
    assert (phone_dir / "climate-finance.xlsx").read_bytes() == fresh.read_bytes()


def test_arena_recipe_without_download_gives_honest_error(tmp_path, monkeypatch):
    from vani import phone
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "PhoneFiles")
    monkeypatch.setattr(phone, "notify", lambda *a, **k: None)
    dl = tmp_path / "EmptyDownloads"; dl.mkdir()
    rec = df.create_draft("Arena se unique topic 2026 search karo aur word file phone par bhejo",
                          settings={"downloads_dir": str(dl)})
    assert rec["recipe_id"] == "arena_search_download" and rec["params"]["output_format"].startswith("Word")
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    out = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True), fixture=True, fixture_source="")
    # no downloaded file provided and Downloads empty → failed at import with clear message, nothing delivered
    assert out["status"] == "failed" or any(s["status"] == "failed" for s in out["steps"])
    imp = next(s for s in out["steps"] if s["id"] == "import_download")
    assert imp["status"] == "failed" and ("nahi mili" in str(imp.get("error", "")) or "nahi mili" in str((imp.get("result") or {}).get("error", "")))


def test_auto_deliver_newest_download_without_confirm_click(tmp_path, monkeypatch):
    from vani import phone
    dl = tmp_path / "Downloads"; dl.mkdir()
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m)))
    monkeypatch.setenv("VANI_AUTO_DELIVER", "1")
    rec = df.create_draft("Arena se renewable energy 2026 search karo aur PDF download karke phone par bhejo",
                          settings={"downloads_dir": str(dl)})
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    p = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=False, recorder=[]), fixture=False)
    assert p["status"] == "awaiting_confirmation"
    # old file before the task started is ignored; no new file → stays waiting
    old = dl / "old-report.pdf"; old.write_bytes(b"%PDF old"); os.utime(old, (time.time() - 3600, time.time() - 3600))
    assert df.auto_scan_pending_downloads(downloads_dir=str(dl)) == []
    assert df.load_flow(rec["id"])["status"] == "awaiting_confirmation"
    # user submits manually on Arena and downloads a new PDF → watcher auto-imports + auto-delivers to phone, no Confirm click
    fresh = dl / "renewable-energy-2026.pdf"; fresh.write_bytes(b"%PDF-1.4 automatic delivery test")
    os.utime(fresh, (time.time() + 3, time.time() + 3))
    res = df.auto_scan_pending_downloads(downloads_dir=str(dl))
    assert len(res) == 1 and res[0]["file"] == str(fresh) and res[0]["status"] == "completed"
    rec_done = df.load_flow(rec["id"])
    assert rec_done["status"] == "completed" and rec_done["outputs"]["filename"] == "renewable-energy-2026.pdf"
    assert rec_done["outputs"]["downloaded_file"] == str(fresh)
    assert (phone_dir / "renewable-energy-2026.pdf").read_bytes() == fresh.read_bytes()
    assert notes and "renewable-energy-2026.pdf" in notes[-1][1]
    # no duplicate delivery on next scans
    assert df.auto_scan_pending_downloads(downloads_dir=str(dl)) == []
    # watcher can be disabled with VANI_AUTO_DELIVER=0
    dl3 = tmp_path / "Downloads3"; dl3.mkdir()
    rec3 = df.create_draft("LM Arena me ocean plastic 2026 search karo aur excel download karke phone par bhejo",
                           settings={"downloads_dir": str(dl3)})
    df.approve_run(rec3["id"], rec3["revision"], method="run_button")
    df.run_flow(rec3["id"], adapters=df.DefaultAdapters(fixture=False, recorder=[]), fixture=False)
    f3 = dl3 / "ocean.xlsx"; f3.write_bytes(b"PK data"); os.utime(f3, (time.time() + 3, time.time() + 3))
    monkeypatch.setenv("VANI_AUTO_DELIVER", "0")
    assert df.auto_scan_pending_downloads(downloads_dir=str(dl3)) == []
    assert df.load_flow(rec3["id"])["status"] == "awaiting_confirmation"
    monkeypatch.setenv("VANI_AUTO_DELIVER", "1")
    assert df.auto_scan_pending_downloads(downloads_dir=str(dl3))[0]["status"] == "completed"


def test_fast_voice_config_base_multilingual_auto_language(env_sandbox, monkeypatch):
    from vani import config
    monkeypatch.delenv("VANI_LANGUAGE", raising=False)
    monkeypatch.setenv("VANI_WHISPER_MODEL", "small.en")
    monkeypatch.setenv("VANI_WHISPER_BEAM", "1")
    monkeypatch.setenv("VANI_ASR_PROFILE", "fast_cpu")
    monkeypatch.setenv("VANI_LISTEN", "local")
    cfg = config.load_config()
    assert cfg.whisper_model == "small" and cfg.language is None and cfg.listen_engine == "local"
    monkeypatch.setenv("VANI_LANGUAGE", "en")
    cfg2 = config.load_config()
    assert cfg2.language == "en" and cfg2.whisper_model == "small"


def test_version_040_release_feature_and_integration_markers(env_sandbox, monkeypatch):
    import vani
    from vani import config, providers
    assert vani.__version__ == "0.46.0" and providers.VERSION == "0.46.0"
    assert '#define AppVersion "0.46.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.35.0" and meta["versionCode"] == "22" and meta["size"] == 509227
    assert "desktop_upgrade" in features.BY_ID and features.BY_ID["desktop_upgrade"].env == "VANI_DESKTOP_UPGRADE"
    assert len(features.FEATURES) == 54
    app_src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ("def _deskflow_handle(self", "0.40.0 shared local router", "self._deskflow_handle(command",
                   "active_flow", "set_browser_provider(self._deskflow_browser)",
                   "0.40.0: known local/greeting/plan commands never wait for or get acked by Gemini Live",
                   "Handled locally on screen. Stay silent and do not acknowledge.",
                   "quiet: bool = False"):
        assert marker in app_src, marker
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ("portal-v27", "deep-portal-v27", "def _deskflow_snapshot", 'path == "/api/portal/deskflow"',
                   'id="dfCard"', 'id="dfTranscript"', 'id="dfRun"', "renderDeskflow()", "Allow once"):
        assert marker in live_src, marker
    env = dict(os.environ)
    for k in list(env):
        if k.startswith(("VANI_", "OPENCODE_")): env.pop(k, None)
    env["PYTHON_DOTENV_DISABLED"] = "1"
    monkeypatch.delenv("VANI_LANGUAGE", raising=False)
    cfg = config.load_config()
    assert cfg.whisper_model == "small" and cfg.language is None  # multilingual auto-detect default in 0.46.0 fast path
    assert config.load_config is not None
    assert ".env.example" and "VANI_DESKTOP_UPGRADE=true" in Path(".env.example").read_text(encoding="utf-8")
