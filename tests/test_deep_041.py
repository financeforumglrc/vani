"""0.40.0 — No budget / no step cap / NO time limit: run until the task is complete or Stop.

* PC agent: VANI_TASK_MINUTES default 0 = unlimited (runs until done/Stop); optional >0 deadline still supported.
  Local .env budgets are 0/0 (unlimited); only a user-set cap would block.
* Phone APK 0.32.3 (code 17): AgentRunner has no MAX_STEPS and no MAX_TASK_MS — runs until done/Stop;
  DeepKeepAliveService is a special-use foreground service holding PARTIAL_WAKE_LOCK + WIFI_MODE_FULL_HIGH_PERF
  with an elapsed-time + Stop notification (no timeout); WakeManager/WakeActivity wake the display and dismiss
  Swipe/None keyguard for actions while waits can stay screen-off; local loops hold the screen on; Battery
  unrestricted button/pill in the phone Agent tab. Server brain has no MAX_STEPS / MAX_TASK_SECONDS timeout.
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
    assert vani.__version__ == "0.40.0" and providers.VERSION == "0.40.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.40.0"
    assert '#define AppVersion "0.40.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.3" and meta["versionCode"] == "19"
    assert meta["size"] == apk.stat().st_size == 484651 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.3" and phone.apk_meta()["versionCode"] == "19"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        man = z.read("AndroidManifest.xml")
        for needle in (b"DeepKeepAliveService", b"WakeManager", b"WakeActivity",
                       b"requestDismissKeyguard", b"WakeLock", b"openBatterySettings",
                       b"Deep:keepalive", b"Deep:wifi", b"Deep:screenhold", b"Jab tak task poora na ho"):
            assert needle in dex, needle
        assert b"MAX_TASK_MS" not in dex
    for perm in (b"WAKE_LOCK", b"FOREGROUND_SERVICE", b"FOREGROUND_SERVICE_SPECIAL_USE",
                 b"REQUEST_IGNORE_BATTERY_OPTIMIZATIONS"):
        assert (perm in man) or (perm.decode().encode("utf-16le") in man), perm
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.3"' in build and 'VERSION_CODE = "19"' in build


def test_java_keepalive_screen_wake_and_no_step_cap_source():
    ar = (JAVA / "AgentRunner.java").read_text(encoding="utf-8")
    assert "MAX_STEPS" not in ar and "MAX_TASK_MS" not in ar and "taskDeadlineMs" not in ar
    assert "2 ghante ka time" not in ar
    for marker in ('DeepKeepAliveService.start(ctx, "Phone task")', "stopKeepAlive(ctx)",
                   "DeepKeepAliveService.stop(ctx)", "WakeManager.releaseScreenHold()", "WakeManager.ensureScreenOn(ctx, 3000)",
                   "WakeManager.holdScreen(ctx);", "while (gen == runGen && !stopRequested)",
                   'o.put("unlimited", true)', "o.put(\"elapsed_s\", DeepKeepAliveService.elapsedMs() / 1000L)",
                   "static boolean batteryUnrestricted(Context ctx)"):
        assert marker in ar, marker
    assert ar.count("stopKeepAlive(ctx);") >= 5  # stopTask, cancelPending, finishDone, finishError, finishStopped
    ka = (JAVA / "DeepKeepAliveService.java").read_text(encoding="utf-8")
    for marker in ("extends Service", "CH_KEEP = \"deep_keepalive\"", "NOTIF_ID = 47212", "PARTIAL_WAKE_LOCK",
                   "WIFI_MODE_FULL_HIGH_PERF", "startForeground(NOTIF_ID, buildNotif())", "handler.post(ticker)",
                   "com.deep.phone.AGENT_STOP", "fmtElapsed()", "startedAtMs", "cpuLock.acquire();",
                   "wifiLock.acquire();", "STOP_FOREGROUND_REMOVE", "startForegroundService",
                   "Jab tak task poora na ho"):
        assert marker in ka, marker
    assert "deadlineMs" not in ka and "fmtRemaining" not in ka and "EXTRA_DEADLINE" not in ka
    wm = (JAVA / "WakeManager.java").read_text(encoding="utf-8")
    for marker in ("static boolean ensureScreenOn(Context ctx, long waitMs)", "ACQUIRE_CAUSES_WAKEUP",
                   "SCREEN_BRIGHT_WAKE_LOCK", "static void holdScreen(Context ctx)",
                   "static void releaseScreenHold()", "acquireCpuFallback(Context ctx)", "screenHold.acquire();"):
        assert marker in wm, marker
    assert "holdScreen(Context ctx, long durationMs)" not in wm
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
                   "Long task (jab tak task poora na ho", "koi time limit nahi"):
        assert marker in page, marker


def test_server_brain_no_time_or_step_limit():
    aa = android_agent
    assert not hasattr(aa, "MAX_STEPS") and not hasattr(aa, "MAX_TASK_SECONDS")
    src = Path("vani/android_agent.py").read_text(encoding="utf-8")
    assert "MAX_STEPS" not in src and "MAX_TASK_SECONDS" not in src and 'planner": "time"' not in src
    assert "NO step-count cap and NO time limit" in aa.SYSTEM_PROMPT
    aa.reset_for_tests()
    try:
        r1 = aa.brain_step({"goal": "scroll down", "session": "long-sess-1", "step": 0,
                            "tree": {"pkg": "com.android.settings", "nodes": []}, "screen": [1080, 2400]})
        assert r1["ok"] and r1["max_steps"] == 0 and r1["unlimited"] is True and r1["time_limit_s"] == 0
        with aa._LOCK:
            aa._SESSIONS["long-sess-1"]["created"] = time.time() - 5 * 24 * 3600
            aa._SESSIONS["long-sess-1"]["last"] = time.time()
        r2 = aa.brain_step({"goal": "scroll down", "session": "long-sess-1", "step": 1,
                            "tree": {"pkg": "com.android.settings", "nodes": []}, "screen": [1080, 2400]})
        assert r2["ok"] and r2.get("planner") != "time" and r2["unlimited"] is True and r2["max_steps"] == 0
        assert r2["time_limit_s"] == 0 and "2 ghante" not in str(r2.get("say") or "")
    finally:
        aa.reset_for_tests()


def test_pc_task_minutes_config_and_unlimited_defaults():
    assert "VANI_TASK_MINUTES" in Path("vani/config.py").read_text(encoding="utf-8")
    assert 'task_minutes: int = 0' in Path("vani/config.py").read_text(encoding="utf-8")
    ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_TASK_MINUTES=0" in ex and "VANI_DAILY_BUDGET=0" in ex and "VANI_HOURLY_BUDGET=0" in ex
    assert "time_limit_s=float(getattr(self.cfg, \"task_minutes\"" in Path("vani/app.py").read_text(encoding="utf-8")
    a = agent_mod.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                        step_timeout=2, time_limit_s=7200)
    assert a.time_limit_s == 7200.0
    assert agent_mod.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                           step_timeout=2).time_limit_s is None  # legacy fixed-budget/test mode
    assert agent_mod.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                           step_timeout=2, time_limit_s=0).time_limit_s == 0.0  # unlimited until done/Stop
    for marker in ("NO step-count cap", "NO time limit", "until the task is COMPLETE or the user presses Stop"):
        assert marker in agent_mod.SYSTEM_PROMPT, marker
        assert marker in agent_mod.BROWSER_PROMPT, marker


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
    a = _fake_agent(max_steps=2, time_limit_s=0.0)  # 0.40.0 default: unlimited until done / Stop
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
    assert ans.startswith("TIMEOUT: the 1 second deadline was reached") and calls["n"] == 1
