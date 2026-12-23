"""0.37.0 — Unlimited long-run mode (no budget / no step cap, 2-hour deadline) + phone keep-alive & screen-off.

* PC agent: time-limited mode (VANI_TASK_MINUTES default 120, 0 = until done/Stop) ignores max_steps — runs until
  finish/Stop/deadline. Local .env budget is 0/0 (unlimited); only a user-set cap would block.
* Phone APK 0.32.0 (code 16): AgentRunner runs by 2-hour deadline instead of MAX_STEPS=40; DeepKeepAliveService is a
  special-use foreground service holding PARTIAL_WAKE_LOCK + WIFI_MODE_FULL_HIGH_PERF with a countdown + Stop
  notification; WakeManager/WakeActivity wake the display and dismiss Swipe/None keyguard for actions while the
  screen may be off during waits (secure PIN/pattern lock cannot be automated by Android); local loops hold the
  screen on. Battery-unrestricted setup button/pill in the phone Agent tab; server brain has MAX_TASK_SECONDS=7200
  and a timeout guard instead of MAX_STEPS=40.
"""
from __future__ import annotations

import json
import queue
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import vani
from vani import agent as agent_mod, android_agent, config, phone, providers

ROOT = Path(".")
JAVA = ROOT / "android/app/src/main/java/com/deep/phone"


def _resp_tool(name, args, call_id, sleep_s=0.0):
    if sleep_s:
        time.sleep(sleep_s)
    tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
    msg = SimpleNamespace(content="", tool_calls=[tc], reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)


def test_version_0370_apk_0320_metadata():
    assert vani.__version__ == "0.37.0" and providers.VERSION == "0.37.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.37.0"
    assert '#define AppVersion "0.37.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.0" and meta["versionCode"] == "16"
    assert meta["size"] == apk.stat().st_size == 480555 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.0" and phone.apk_meta()["versionCode"] == "16"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"DeepKeepAliveService", b"WakeManager", b"WakeActivity", b"MAX_TASK_MS",
                       b"requestDismissKeyguard", b"WakeLock", b"openBatterySettings",
                       b"Deep:keepalive", b"Deep:wifi", b"Deep:screenhold"):
            assert needle in dex, needle
    for perm in (b"WAKE_LOCK", b"FOREGROUND_SERVICE", b"FOREGROUND_SERVICE_SPECIAL_USE",
                 b"REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"):
        assert (perm in man) or (perm.decode().encode("utf-16le") in man), perm
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.0"' in build and 'VERSION_CODE = "16"' in build


def test_java_keepalive_screen_wake_and_no_step_cap_source():
    ar = (JAVA / "AgentRunner.java").read_text(encoding="utf-8")
    assert "MAX_STEPS" not in ar
    for marker in ("MAX_TASK_MS = 2L * 60L * 60L * 1000L", "taskDeadlineMs = System.currentTimeMillis() + MAX_TASK_MS",
                   'DeepKeepAliveService.start(ctx, "Phone task", taskDeadlineMs)', "stopKeepAlive(ctx)",
                   "DeepKeepAliveService.stop(ctx)", "WakeManager.releaseScreenHold()", "WakeManager.ensureScreenOn(ctx, 3000)",
                   "WakeManager.holdScreen(ctx, holdMs)", '"2 ghante ka time poora ho gaya', "while (gen == runGen && !stopRequested)",
                   "static boolean batteryUnrestricted(Context ctx)"):
        assert marker in ar, marker
    assert ar.count("stopKeepAlive(ctx);") >= 5  # stopTask, cancelPending, finishDone, finishError, finishStopped
    ka = (JAVA / "DeepKeepAliveService.java").read_text(encoding="utf-8")
    for marker in ("extends Service", "CH_KEEP = \"deep_keepalive\"", "NOTIF_ID = 47212", "PARTIAL_WAKE_LOCK",
                   "WIFI_MODE_FULL_HIGH_PERF", "startForeground(NOTIF_ID, buildNotif())", "handler.post(ticker)",
                   "com.deep.phone.AGENT_STOP", "fmtRemaining()", "STOP_FOREGROUND_REMOVE", "startForegroundService"):
        assert marker in ka, marker
    wm = (JAVA / "WakeManager.java").read_text(encoding="utf-8")
    for marker in ("static boolean ensureScreenOn(Context ctx, long waitMs)", "ACQUIRE_CAUSES_WAKEUP",
                   "SCREEN_BRIGHT_WAKE_LOCK", "static void holdScreen(Context ctx, long durationMs)",
                   "static void releaseScreenHold()", "acquireCpuFallback(Context ctx)"):
        assert marker in wm, marker
    wa = (JAVA / "WakeActivity.java").read_text(encoding="utf-8")
    for marker in ("requestDismissKeyguard(this", "setShowWhenLocked(true)", "setTurnScreenOn(true)", "finishSoon()"):
        assert marker in wa, marker
    man = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android:name=".DeepKeepAliveService"', 'android:foregroundServiceType="specialUse"',
                   "PROPERTY_SPECIAL_USE_FGS_SUBTYPE", 'android:name=".WakeActivity"', 'android:showWhenLocked="true"',
                   'android:turnScreenOn="true"', "android.permission.WAKE_LOCK",
                   "android.permission.FOREGROUND_SERVICE_SPECIAL_USE", "REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"):
        assert marker in man, marker
    ma = (JAVA / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("public boolean batteryUnrestricted()", "public void openBatterySettings()",
                   "ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS", "ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS"):
        assert marker in ma, marker
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ('id="agentBatteryPill"', 'id="agentBatteryBtn"', "openBatterySettings()", "Battery: unrestricted",
                   "Long task (2 ghante tak)"):
        assert marker in page, marker


def test_server_brain_time_limit_instead_of_step_cap():
    aa = android_agent
    assert aa.MAX_TASK_SECONDS == 7200 and not hasattr(aa, "MAX_STEPS")
    assert "MAX_STEPS" not in Path("vani/android_agent.py").read_text(encoding="utf-8")
    assert "there is NO step-count" in aa.SYSTEM_PROMPT and "2 hours" in aa.SYSTEM_PROMPT
    aa.reset_for_tests()
    try:
        r1 = aa.brain_step({"goal": "scroll down", "session": "long-sess-1", "step": 0,
                            "tree": {"pkg": "com.android.settings", "nodes": []}, "screen": [1080, 2400]})
        assert r1["ok"] and r1["max_steps"] == 0 and r1["task_seconds"] == 7200 and r1["remaining_s"] >= 7195
        with aa._LOCK:
            aa._SESSIONS["long-sess-1"]["created"] = time.time() - aa.MAX_TASK_SECONDS - 10
            aa._SESSIONS["long-sess-1"]["last"] = time.time()
        r2 = aa.brain_step({"goal": "scroll down", "session": "long-sess-1", "step": 1,
                            "tree": {"pkg": "com.android.settings", "nodes": []}, "screen": [1080, 2400]})
        assert r2["ok"] and r2["done"] is True and r2["planner"] == "time" and r2["remaining_s"] == 0
        assert "2 ghante ka time poora" in r2["say"] and r2["actions"] == []
    finally:
        aa.reset_for_tests()


def test_pc_task_minutes_config_and_unlimited_defaults():
    assert "VANI_TASK_MINUTES" in Path("vani/config.py").read_text(encoding="utf-8")
    assert 'task_minutes: int = 120' in Path("vani/config.py").read_text(encoding="utf-8")
    ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_TASK_MINUTES=120" in ex and "VANI_DAILY_BUDGET=0" in ex and "VANI_HOURLY_BUDGET=0" in ex
    assert "time_limit_s=float(getattr(self.cfg, \"task_minutes\"" in Path("vani/app.py").read_text(encoding="utf-8")
    a = agent_mod.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                        step_timeout=2, time_limit_s=7200)
    assert a.time_limit_s == 7200.0
    assert agent_mod.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                           step_timeout=2).time_limit_s == 0.0
    assert "NO step-count cap" in agent_mod.SYSTEM_PROMPT and "NO step-count cap" in agent_mod.BROWSER_PROMPT
    assert "2 hours" in agent_mod.SYSTEM_PROMPT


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
    a.client = a.backends[0][0]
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
    return a


@pytest.fixture
def offline_agent(monkeypatch, tmp_path):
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
    return tmp_path


def test_pc_agent_time_mode_has_no_step_cap_until_done(offline_agent):
    a = _fake_agent(max_steps=2, time_limit_s=60.0)
    notes = []

    def complete(messages):
        notes.append([m.get("content") for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)])
        n = len(notes)
        if n <= 5:
            return _resp_tool("read_page", {}, f"t{n}")
        return _resp_tool("finish", {"message": "Ho gaya — poora long task."}, f"t{n}")

    a._complete = complete
    a._execute_traced = lambda name, args: "Read."
    cmd = "first open Chrome, search site, switch to agent mode, research paper, download and send to Rahul"
    ans = agent_mod.Agent.run.__wrapped__(a, cmd) if hasattr(agent_mod.Agent.run, "__wrapped__") else agent_mod.Agent.run(a, cmd)
    assert ans == "Ho gaya — poora long task." and a.steps_run == 6  # max_steps=2 was ignored in time mode
    assert not any("step budget extended" in str(n) for n in notes)
    assert "Finish within the next" not in "\n".join(str(x) for n in notes for x in n)


def test_pc_agent_time_mode_honest_timeout(offline_agent, monkeypatch):
    a = _fake_agent(max_steps=2, time_limit_s=0.35)
    a._honest_stop = lambda messages, why: "TIMEOUT: " + why
    calls = {"n": 0}

    def complete(messages):
        calls["n"] += 1
        if calls["n"] == 1:
            return _resp_tool("read_page", {}, "t1", sleep_s=0.42)
        return _resp_tool("finish", {"message": "never"}, "t2")

    a._complete = complete
    a._execute_traced = lambda name, args: "Read."
    ans = agent_mod.Agent.run.__wrapped__(a, "long task that runs out of time") if hasattr(agent_mod.Agent.run, "__wrapped__") else agent_mod.Agent.run(a, "long task that runs out of time")
    assert ans.startswith("TIMEOUT: the 1 second time limit was reached") and calls["n"] == 1
