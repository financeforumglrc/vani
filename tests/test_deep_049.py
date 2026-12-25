# -*- coding: utf-8 -*-
"""0.48.0 — Multi-agent Brain Router (DeepSeek V4.1 complex / free keys / offline Ollama, settings + budget + critic)
and Deep Phone Dual Mode (PC Connected + Standalone Offline home) — APK 0.37.0/23 (517,419 bytes), portal-v29."""
from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from vani import brain, phone, quick, research_schedule as rs

KEYS = ("OPENCODE_API_KEY", "GROQ_API_KEY", "CEREBRAS_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "OPENAI_API_KEY",
        "XAI_API_KEY", "DEEPSEEK_API_KEY", "TOGETHER_API_KEY", "FIREWORKS_API_KEY", "MISTRAL_API_KEY")


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(brain, "FILE", tmp_path / "brain_settings.json")
    monkeypatch.delenv("VANI_AI_ROUTER", raising=False); monkeypatch.delenv("VANI_MULTI_AGENT", raising=False)
    monkeypatch.delenv("VANI_OLLAMA_URL", raising=False); monkeypatch.delenv("VANI_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("VANI_COMPLEX_MODEL", raising=False); monkeypatch.delenv("VANI_STRONG_MAX_CALLS", raising=False)
    monkeypatch.delenv("VANI_MAX_SUBAGENTS", raising=False); monkeypatch.delenv("VANI_BRAIN_VERIFIER", raising=False)
    for k in KEYS:
        monkeypatch.delenv(k, raising=False)
    brain._LAST.update(at=0.0, goal="", result=None)
    yield tmp_path


def _fake_env(monkeypatch):
    monkeypatch.setenv("OPENCODE_API_KEY", "oc-test-key")
    monkeypatch.setenv("OPENCODE_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")


def test_brain_settings_defaults_save_load_validation_and_snapshot_no_keys(monkeypatch):
    d = brain.defaults(env={"VANI_AI_ROUTER": "auto", "VANI_MULTI_AGENT": "on", "VANI_STRONG_MAX_CALLS": "4"})
    assert d["mode"] == "auto" and d["strong_max_calls"] == 4 and d["multi_agent"] is True
    assert d["complex_model"] == "deepseek-v4.1-flash" and d["offline_url"].startswith("http://127.0.0.1:11434")
    assert brain.defaults(env={"VANI_AI_ROUTER": "weird"})["mode"] == "auto"
    c0 = brain.load(); assert c0["mode"] == "auto" and c0["verifier"] is True and c0["max_subagents"] == 2
    c1 = brain.save({"mode": "strong", "complex_model": "deepseek-v4-pro", "strong_max_calls": 5, "max_subagents": 3,
                     "multi_agent": False, "verifier": False, "offline_url": "http://localhost:11434/v1/",
                     "offline_model": "qwen3:4b", "role_models": {"worker": "free", "bad": "x"}})
    assert c1["mode"] == "strong" and c1["complex_model"] == "deepseek-v4-pro" and c1["strong_max_calls"] == 5
    assert c1["max_subagents"] == 3 and c1["multi_agent"] is False and c1["verifier"] is False
    assert c1["offline_url"] == "http://localhost:11434/v1" and c1["role_models"] == {"worker": "free"}
    assert brain.load()["mode"] == "strong"  # persisted
    for bad in ({"mode": "cloud"}, {"complex_model": "gpt-5"}, {"strong_max_calls": "x"},
                {"offline_url": "ftp://x"}, {"offline_model": " "}):
        with pytest.raises(ValueError):
            brain.save(bad)
    assert brain.save({"max_subagents": 99})["max_subagents"] == 4 and brain.save({"max_subagents": 2})["max_subagents"] == 2
    _fake_env(monkeypatch)
    snap = brain.snapshot()
    assert snap["strong_available"] is True and snap["strong_model"] == "deepseek-v4-pro"
    assert snap["free_available"] == ["groq"] and snap["offline_configured"] is True
    raw = json.dumps(snap)
    assert "oc-test-key" not in raw and "groq-test-key" not in raw  # keys never in snapshot
    assert snap["settings"]["mode"] == "strong"


def test_brain_routing_matrix_auto_strong_free_offline_budget_roles(monkeypatch):
    _fake_env(monkeypatch)
    cfg = brain.load()
    simple = "open youtube"
    complex_goal = ("Research and compare UPI fraud trends in 2026 across banks, then design a multi-step action plan "
                    "with implementation steps and risks for each phase, and finally debug the reporting script.py code block")
    auto_simple = brain.routes_for(simple, "worker", cfg)
    assert [r["tier"] for r in auto_simple] == ["free", "offline"] and auto_simple[0]["id"] == "groq"
    auto_complex = brain.routes_for(complex_goal, "worker", cfg)
    assert [r["tier"] for r in auto_complex] == ["strong", "free", "offline"]
    st = auto_complex[0]; assert st["id"] == "opencode" and st["model"] == "deepseek-v4.1-flash"
    # strong budget: after 3 strong calls complex falls back to free first
    assert brain.routes_for(complex_goal, "worker", cfg, used_strong=3)[0]["tier"] == "free"
    brain.save({"mode": "free"})
    assert [r["tier"] for r in brain.routes_for(complex_goal, "worker", brain.load())] == ["free", "offline"]
    brain.save({"mode": "offline"})
    assert [r["tier"] for r in brain.routes_for(complex_goal, "worker", brain.load())] == ["offline"]
    brain.save({"mode": "strong", "strong_max_calls": 2})
    c = brain.load()
    assert [r["tier"] for r in brain.routes_for(simple, "worker", c, used_strong=0)] == ["strong", "free", "offline"]
    assert brain.routes_for(simple, "worker", c, used_strong=2)[0]["tier"] == "free"
    # role override: critic always offline even in auto
    brain.save({"mode": "auto", "role_models": {"critic": "offline"}})
    assert [r["tier"] for r in brain.routes_for(complex_goal, "critic", brain.load())] == ["offline"]
    assert brain.routes_for(complex_goal, "supervisor", brain.load())[0]["tier"] == "strong"
    # no opencode key → auto complex starts with free, never a fake strong
    monkeypatch.delenv("OPENCODE_API_KEY", raising=False)
    brain.save({"mode": "auto", "role_models": {}})
    assert brain.routes_for(complex_goal, "worker", brain.load())[0]["tier"] == "free"


def test_brain_complete_fallback_budget_and_offline_ping(monkeypatch):
    _fake_env(monkeypatch)
    cfg = brain.load(); trace = []; budget = {"strong": 0}
    seen = []

    def fn(route, messages, max_tokens, timeout):
        seen.append((route["tier"], route["model"]))
        if route["tier"] == "strong":
            raise RuntimeError("HTTP 402 balance empty")
        if route["tier"] == "free":
            return "free answer"
        return "offline answer"

    r = brain.complete([{"role": "user", "content": "open youtube"}], task="open youtube", role="worker",
                       cfg=cfg, complete_fn=fn, budget=budget, trace=trace)
    assert r["ok"] and r["text"] == "free answer" and r["route"]["tier"] == "free"
    assert budget["strong"] == 0 and seen == [("free", "openai/gpt-oss-120b")]
    # complex task with strong failing → recorded attempt then free succeeds
    seen.clear(); trace.clear()
    r2 = brain.complete([{"role": "user", "content": "x"}], task="Research and compare multi-step plan then debug code.py",
                        role="worker", cfg=cfg, complete_fn=fn, budget={"strong": 0}, trace=trace)
    assert r2["ok"] and r2["text"] == "free answer" and [a["tier"] for a in r2["attempts"]] == ["strong", "free"]
    assert r2["attempts"][0]["ok"] is False and "402" in r2["attempts"][0]["error"]
    # all free fail → offline used
    calls = []
    def only_offline(route, messages, max_tokens, timeout):
        calls.append(route["tier"])
        if route["tier"] != "offline":
            raise RuntimeError("down")
        return "local answer"
    brain.save({"mode": "auto"})
    r3 = brain.complete([{"role": "user", "content": "hi"}], task="hi", role="worker", cfg=brain.load(),
                        complete_fn=only_offline, trace=[])
    assert r3["ok"] and r3["route"]["tier"] == "offline" and r3["text"] == "local answer" and calls == ["free", "offline"]
    # strong success consumes budget
    b = {"strong": 0}
    r4 = brain.complete([{"role": "user", "content": "x"}], task="Research and compare multi-step plan then debug code.py",
                        role="supervisor", cfg=brain.load(), complete_fn=lambda route, m, mt, to: "strong answer", budget=b, trace=[])
    assert r4["ok"] and r4["route"]["tier"] == "strong" and b["strong"] == 1
    # offline mode only route; all fail → ok False
    brain.save({"mode": "offline"})
    r5 = brain.complete([{"role": "user", "content": "hi"}], task="hi", role="worker", cfg=brain.load(),
                        complete_fn=lambda route, m, mt, to: "offline ok", trace=[])
    assert r5["ok"] and r5["route"]["tier"] == "offline"
    r6 = brain.complete([{"role": "user", "content": "hi"}], task="hi", role="worker", cfg=brain.load(),
                        complete_fn=lambda route, m, mt, to: (_ for _ in ()).throw(RuntimeError("dead")), trace=[])
    assert r6["ok"] is False and r6["attempts"][0]["tier"] == "offline"
    # offline ping against a tiny local HTTP server (+ dead port)
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def do_GET(self):
            body = json.dumps({"data": [{"id": "qwen3:4b"}, {"id": "llama3.2:3b"}]}).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        brain.save({"offline_url": f"http://127.0.0.1:{srv.server_address[1]}/v1", "offline_model": "qwen3:4b"})
        p = brain.ping_offline(brain.load())
        assert p["ok"] and p["model_present"] is True and p["models"] == ["qwen3:4b", "llama3.2:3b"] and "reachable" in p["message"]
    finally:
        srv.shutdown(); srv.server_close()
    brain.save({"offline_url": "http://127.0.0.1:9/v1"})
    p2 = brain.ping_offline(brain.load(), timeout=0.7)
    assert p2["ok"] is False and p2["error"]


def test_run_team_supervisor_workers_critic_rewrite_and_verified_paths(monkeypatch):
    _fake_env(monkeypatch)
    monkeypatch.setenv("VANI_STRONG_MAX_CALLS", "4")
    cfg = brain.load()
    goal = "Research and compare UPI fraud trends 2026 across banks, then design a multi-step action plan and debug report.py"
    calls = []

    def fake(route, messages, max_tokens, timeout):
        text = " ".join(str(m.get("content") or "") for m in messages)
        if "Supervisor agent" in text:
            calls.append(("supervisor", route["tier"]))
            return 'Plan ready:\n```json\n{"summary":"Two-part plan","subtasks":[{"title":"Research","instruction":"Find UPI fraud 2026 facts"},{"title":"Plan","instruction":"Draft an action plan"}]}\n```'
        if "focused Deep worker" in text:
            calls.append(("worker", route["tier"]))
            return "worker evidence: " + ("fraud facts" if "Find UPI" in text else "action plan")
        if "strict Critic/Verifier" in text:
            calls.append(("critic", route["tier"]))
            if len([c for c in calls if c[0] == "critic"]) == 1:
                return "```json\n{\"verified\": false, \"issues\": [\"claim X unsupported\"]}\n```"
            return '{"verified": true, "issues": []}'
        if "Rewrite the FINAL" in text:
            calls.append(("writer_fix", route["tier"]))
            return "corrected final answer"
        if "Deep's writer" in text:
            calls.append(("writer", route["tier"]))
            return "draft final answer"
        return "misc"

    res = brain.run_team(goal, cfg=cfg, complete_fn=fake)
    roles = [c[0] for c in calls]
    assert res["ok"] and res["complex"] and res["plan"] == "Two-part plan"
    assert len(res["subtasks"]) == 2 and all(x["ok"] for x in res["subtasks"])
    assert "fraud facts" in res["subtasks"][0]["result"] and "action plan" in res["subtasks"][1]["result"]
    assert roles.count("supervisor") == 1 and roles.count("worker") == 2 and roles.count("critic") == 1 and roles.count("writer_fix") == 1
    assert res["final"] == "corrected final answer"
    assert res["verification"]["checked"] and res["verification"]["verified"] is False and res["verification"]["revised"] is True
    assert "claim X unsupported" in res["verification"]["issues"]
    assert [c for c in calls if c[0] == "supervisor"][0][1] == "strong"  # DeepSeek V4.1 for supervisor
    assert [c for c in calls if c[0] == "worker"][0][1] in ("free", "strong")
    assert res["strong_calls"] >= 1 and res["strong_calls"] <= 4
    # writer_fix should go through router (writer role on complex goal → strong if budget left)
    # verified path: critic approves → final kept, no rewrite
    calls.clear()
    def ok_fake(route, messages, max_tokens, timeout):
        text = " ".join(str(m.get("content") or "") for m in messages)
        if "Supervisor agent" in text:
            return '{"summary":"S","subtasks":[{"title":"A","instruction":"do A"}]}'
        if "focused Deep worker" in text:
            return "evidence A"
        if "strict Critic/Verifier" in text:
            return '{"verified": true, "issues": []}'
        if "Deep's writer" in text:
            return "final verified text"
        return "x"
    r2 = brain.run_team(goal, cfg=cfg, complete_fn=ok_fake)
    assert r2["ok"] and r2["verification"]["verified"] is True and r2["final"] == "final verified text" and len(r2["subtasks"]) == 1
    assert not any(x["role"] == "writer_fix" for x in r2["routes"])
    # single agent mode: no supervisor call, one worker, still verified
    calls.clear()
    brain.save({"multi_agent": False, "verifier": True})
    r3 = brain.run_team("Simple goal: summarize notes", cfg=brain.load(), complete_fn=ok_fake)
    assert r3["ok"] and r3["multi_agent"] is False and len(r3["subtasks"]) == 1
    assert not any(c[0] == "supervisor" for c in calls)
    # verifier off → no critic call
    brain.save({"multi_agent": True, "verifier": False})
    calls.clear()
    r4 = brain.run_team("Simple goal: summarize notes", cfg=brain.load(), complete_fn=ok_fake)
    assert r4["ok"] and r4["verification"]["checked"] is False and not any(c[0] == "critic" for c in calls)
    # all workers fail → ok False + error, no crash
    brain.save({"multi_agent": True, "verifier": True})
    def all_bad(route, messages, max_tokens, timeout):
        text = " ".join(str(m.get("content") or "") for m in messages)
        if "Supervisor agent" in text:
            return '{"summary":"S","subtasks":[{"title":"A","instruction":"do A"}]}'
        raise RuntimeError("network down")
    r5 = brain.run_team("goal x", cfg=brain.load(), complete_fn=all_bad)
    assert r5["ok"] is False and "workers" in r5["error"] and r5["final"] == ""
    assert brain.run_team("   ")["ok"] is False


def test_brain_quick_commands_and_summary(monkeypatch, tmp_path):
    _fake_env(monkeypatch)
    monkeypatch.setattr(brain, "FILE", tmp_path / "brain_settings.json")
    assert quick.parse("brain status") == ("ai_brain", ("status", None))
    assert quick.parse("offline mode on") == ("ai_brain", ("offline", None))
    assert quick.parse("offline band karo") == ("ai_brain", ("auto", None))
    assert quick.parse("sirf free keys se chalao") == ("ai_brain", ("free", None))
    assert quick.parse("complex tasks deepseek se karo") == ("ai_brain", ("strong", None))
    assert quick.parse("multi agent on karo") == ("ai_brain", ("multi_on", None))
    assert quick.parse("multi agent band karo") == ("ai_brain", ("multi_off", None))
    s = quick.run(("ai_brain", ("status", None)), None)
    assert "AI Brain mode=auto" in s and "multi-agent=ON" in s and "deepseek-v4.1-flash" in s and "free keys: groq" in s
    assert "mode → offline" in quick.run(("ai_brain", ("offline", None)), None)
    assert brain.load()["mode"] == "offline"
    assert "Multi-agent team OFF" in quick.run(("ai_brain", ("multi_off", None)), None) and brain.load()["multi_agent"] is False
    assert "Multi-agent team ON" in quick.run(("ai_brain", ("multi_on", None)), None) and brain.load()["multi_agent"] is True
    assert brain.load()["mode"] == "offline"


def test_portal_047_brain_api_ui_and_team_task(monkeypatch, tmp_path, env_sandbox):
    from vani import dashboard, live, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(brain, "FILE", tmp_path / "brain_settings.json")
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    _fake_env(monkeypatch)
    live.stop(); phone.stop(); live._STATE["token"] = ""

    def _http(base, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")

    live.start(port=0); base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        d = json.loads(_http(base, "/api/portal")[1])
        assert d["version"] == "0.48.0" and d["portal"] == "portal-v29"
        b = d["brain"]; assert b["strong_available"] and b["strong_model"] == "deepseek-v4.1-flash"
        assert b["free_available"] == ["groq"] and b["settings"]["mode"] == "auto" and b["settings"]["multi_agent"] is True
        assert "oc-test-key" not in json.dumps(d) and "groq-test-key" not in json.dumps(d)
        _, raw = _http(base, "/api/portal/ai-brain", "POST", {"action": "save", "mode": "free", "multi_agent": False,
                                                              "strong_max_calls": 2, "max_subagents": 3, "verifier": False,
                                                              "offline_url": "http://127.0.0.1:11434/v1", "offline_model": "qwen3:4b"})
        j = json.loads(raw); assert j["ok"] and j["brain"]["settings"]["mode"] == "free" and j["brain"]["settings"]["multi_agent"] is False
        assert brain.load()["strong_max_calls"] == 2 and brain.load()["max_subagents"] == 3 and brain.load()["verifier"] is False
        try:
            _http(base, "/api/portal/ai-brain", "POST", {"action": "save", "mode": "bogus"})
            assert False, "invalid mode should 400"
        except urllib.error.HTTPError as e:
            assert e.code == 400
        monkeypatch.setattr(brain, "ping_offline", lambda cfg=None, timeout=2.5: {"ok": True, "models": ["qwen3:4b"], "model_present": True, "message": "Offline model reachable"})
        j = json.loads(_http(base, "/api/portal/ai-brain", "POST", {"action": "test_offline"})[1])
        assert j["ok"] and j["test"]["ok"] and "reachable" in j["message"]
        monkeypatch.setattr(brain, "run_team", lambda goal, context="": {"ok": True, "goal": goal, "final": "verified team final", "verification": {"checked": True, "verified": True, "issues": []}, "subtasks": [{"title": "A"}], "strong_calls": 1, "plan": "P"})
        j = json.loads(_http(base, "/api/portal/team-task", "POST", {"goal": "compare UPI fraud 2026"})[1])
        assert j["ok"] and j["final"] == "verified team final" and j["verification"]["verified"] is True
        html = _http(base, "/")[1]
        for marker in ('id="brainCard"', 'id="brMode"', 'id="brComplex"', 'id="brCap"', 'id="brSubs"', 'id="brMulti"', 'id="brVerify"',
                       'id="brOffUrl"', 'id="brOffModel"', 'id="brSave"', 'id="brTest"', 'id="brGoal"', 'id="brRun"', 'id="brOut"',
                       "function renderBrain()", "renderBrain()", "Run verified team task", "Multi-agent Brain Router"):
            assert marker in html, marker
        sw = _http(base, "/sw.js")[1]
        assert "deep-portal-v29" in sw and "deep-portal-v27" not in sw
        try:
            _http(base, "/api/portal/team-task", "POST", {"goal": ""})
            assert False
        except urllib.error.HTTPError as e:
            assert e.code == 400
    finally:
        live.stop()


def test_apk_036_offline_mode_sources_and_dex_markers():
    root = Path("android/app/src/main/java/com/deep/phone")
    act = (root / "OfflineActivity.java").read_text(encoding="utf-8")
    for marker in ("OfflineHtml.PAGE", "OfflineAgent.run", "DeepFileSync.index", "DeepFileSync.openShare",
                   "FilePreviewActivity", "RecognizerIntent.EXTRA_PREFER_OFFLINE", "TextToSpeech", "listFiles",
                   "listNotes", "listReminders", "delNote", "delRem", "pcMode", "K_OFFLINE_MODE", "offline.deep.local"):
        assert marker in act, marker
    tools = (root / "OfflineTools.java").read_text(encoding="utf-8")
    for marker in ("OfflineStore.addNote", "OfflineStore.addReminder", "AlarmClock.ACTION_SET_ALARM",
                   "AlarmClock.ACTION_SET_TIMER", "ACTION_DIAL", "setTorchMode", "ACTION_WIFI_SETTINGS",
                   "getLaunchIntentForPackage", "BATTERY_CHANGED", "Immortals".replace("Immortals", "torch")):
        assert marker in tools, marker
    store = (root / "OfflineStore.java").read_text(encoding="utf-8")
    for marker in ("deep_offline", "K_NOTES", "K_REMS", "AlarmManager", "setExactAndAllowWhileIdle", "removeReminder"):
        assert marker in store, marker
    recv = (root / "OfflineAlarmReceiver.java").read_text(encoding="utf-8")
    assert "extends BroadcastReceiver" in recv and "deep_offline_reminders" in recv and "Deep offline reminder" in recv
    html = (root / "OfflineHtml.java").read_text(encoding="utf-8")
    for marker in ("Deep Offline", "STANDALONE", "PC Mode", "Saved files", "Notes", "Reminders", "window.OfflineApp",
                   "__offlineVoice", "open YouTube", "10 min baad yaad dilana"):
        assert marker in html, marker
    main = (root / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("K_OFFLINE_MODE", "OfflineActivity.class", "openOfflineMode", "offline_mode"):
        assert marker in main, marker
    manifest = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android:name=".OfflineActivity"', 'android:name=".OfflineAlarmReceiver"'):
        assert marker in manifest, marker
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ("Offline Mode (Standalone)", "offlineModeBtn", "openOfflineMode", "Switch to Offline Mode"):
        assert marker in page, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.37.0"' in build and 'VERSION_CODE = "24"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.37.0" and str(meta["versionCode"]) == "24"
    assert meta["size"] == apk.stat().st_size == 517419 and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        assert {"AndroidManifest.xml", "classes.dex", "resources.arsc", "META-INF/MANIFEST.MF"} <= set(z.namelist())
        dex = z.read("classes.dex")
        for needle in (b"OfflineActivity", b"OfflineTools", b"OfflineStore", b"OfflineAlarmReceiver", b"OfflineHtml",
                       b"offline_mode", b"Deep Offline", b"openOfflineMode"):
            assert needle in dex, needle


def test_version_047_env_and_docs():
    import vani
    from vani import providers
    assert vani.__version__ == "0.48.0" and providers.VERSION == "0.48.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.48.0"
    assert '#define AppVersion "0.48.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    for marker in ("VANI_AI_ROUTER", "VANI_COMPLEX_MODEL", "VANI_STRONG_MAX_CALLS", "VANI_OLLAMA_URL", "VANI_OLLAMA_MODEL",
                   "VANI_MULTI_AGENT", "VANI_MAX_SUBAGENTS"):
        assert marker in env_ex, marker
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.48.0", "Multi-agent Brain Router", "Offline Mode", "DeepSeek V4.1", "VANI_AI_ROUTER"):
        assert marker in readme, marker
