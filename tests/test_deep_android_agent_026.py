"""0.26.0 Android agent core: rule + LLM planner, guardrails/confirmations, phone agent endpoints + status,
Feature flag (48 features), live snapshot & portal Android-agent card (portal-v20), APK 0.26.0 (code 7) with
AccessibilityService runner / bubble / voice activity and matching source markers."""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from vani import android_agent as aa
from vani import dashboard, features, live, phone, vault

TREE = {
    "pkg": "com.android.settings", "title": "Settings", "nodes": [
        {"t": "Settings", "c": "TextView", "b": [0, 0, 1080, 90]},
        {"t": "Wi-Fi", "d": "Wi-Fi", "id": "wifi", "b": [0, 100, 1080, 240], "cl": True, "c": "TextView"},
        {"t": "Network & internet", "b": [0, 240, 1080, 360], "cl": True, "c": "TextView"},
        {"t": "Send", "b": [800, 2200, 1060, 2320], "cl": True, "c": "Button"},
        {"t": "Password", "b": [100, 600, 980, 700], "ed": True, "fc": True, "pw": True, "c": "EditText"},
    ],
}


def _step(goal, sess="s", step=0, tree=None, screenshot=None, llm=None):
    return aa.brain_step({"session": sess, "goal": goal, "step": step, "tree": tree or TREE,
                          "screen": [1080, 2400], "screenshot_b64": screenshot or ""}, llm=llm)


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
                         remote_only_state=None)
    aa.reset_for_tests()
    phone.set_agent_brain(None)
    yield env_sandbox
    phone.set_agent_brain(None)
    phone.stop()
    live.stop()
    live._CONTROL.clear()
    live._CONTROL.update(old)
    aa.reset_for_tests()


def _http(base, path, method="GET", data=None, token=None, timeout=10):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _json(raw):
    return json.loads(raw.decode("utf-8"))


# ---------------- rule planner (no LLM) ----------------
def test_rule_planner_open_back_read_tap_type_wait():
    r = _step("Instagram kholo", "r1")
    assert r["ok"] and r["planner"] == "rule" and r["done"] is True
    assert r["actions"] == [{"type": "open_app", "app": "instagram"}]

    r = _step("back", "r2")
    assert r["actions"] == [{"type": "key", "key": "back"}] and r["done"] and r["planner"] == "rule"
    assert _step("home", "r3")["actions"] == [{"type": "key", "key": "home"}]
    assert _step("notifications", "r4")["actions"] == [{"type": "key", "key": "notifications"}]

    r = _step("screen padho", "r5")
    assert r["done"] and not r["actions"] and "Wi-Fi" in r["say"] and "Network & internet" in r["say"]
    assert "Password" not in r["say"]  # password node text is never read out

    r = _step("Wi-Fi tap karo", "r6")
    assert r["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}] and r["done"]

    r = _step("Bluetooth tap karo", "r7")
    assert r["done"] and not r["actions"] and "nahi dikha" in r["say"]

    r = _step("type hello world", "r8")
    assert r["actions"] == [{"type": "type", "text": "hello world"}] and r["done"]

    r = _step("wait 2 sec", "r9")
    assert r["actions"] == [{"type": "wait", "ms": 2000}] and r["done"]


def test_rule_planner_scroll_reels_counts_and_app_open():
    # single scroll
    r = _step("scroll down", "sc1")
    assert r["actions"] == [{"type": "scroll", "dir": "down"}] and r["done"]
    # N scrolls: one swipe per step, finishes on the Nth step
    outs = [_step("scroll down 3 times", "sc3", step=i) for i in range(3)]
    assert [o["actions"] for o in outs] == [[{"type": "scroll", "dir": "down"}]] * 3
    assert [o["done"] for o in outs] == [False, False, True]
    assert outs[0]["say"] == "" and "Ho gaya" in outs[-1]["say"]
    # extra step after finishing: fresh rule (done False -> N swipes) -> step 3 starts a new run; not needed

    # reels opens Instagram first when another app is foreground, then swipes N times
    r0 = _step("reels chalao 2 baar", "rl", step=0, tree={"pkg": "com.android.settings", "nodes": []})
    assert r0["actions"] == [{"type": "open_app", "app": "instagram"}] and r0["done"] is False
    r1 = _step("reels chalao 2 baar", "rl", step=1, tree={"pkg": "com.instagram.android", "nodes": []})
    assert r1["actions"] == [{"type": "scroll", "dir": "down"}] and r1["done"] is False
    r2 = _step("reels chalao 2 baar", "rl", step=2, tree={"pkg": "com.instagram.android", "nodes": []})
    assert r2["actions"] == [{"type": "scroll", "dir": "down"}] and r2["done"] is True and "Ho gaya" in r2["say"]

    # shorts default to YouTube; duration-based reels loops until time is up
    r = _step("shorts chalao", "sh", tree={"pkg": "com.android.settings", "nodes": []})
    assert r["actions"] == [{"type": "open_app", "app": "youtube"}]
    r = _step("reels chalao 1 minute", "rd", tree={"pkg": "com.instagram.android", "nodes": []})
    assert r["actions"] == [{"type": "scroll", "dir": "down"}] and r["done"] is False and "second" in r["say"]


def test_rule_planner_blocked_apps_and_guardrails():
    r = _step("Paytm kholo", "b1")
    assert r["done"] and not r["actions"] and "blocked" in r["say"].lower()
    r = _step("open phonepe", "b2")
    assert r["done"] and not r["actions"] and "blocked" in r["say"].lower()
    # blocked foreground package → guard planner, no action
    r = _step("send 100 rupees", "b3", tree={"pkg": "com.phonepe.app", "nodes": []})
    assert r["planner"] == "guard" and r["done"] and not r["actions"] and "PhonePe" in r["say"]
    # unknown apps are not in the blocklist
    r = _step("open zomato", "b4")
    assert r["actions"] == [{"type": "open_app", "app": "zomato"}]


def test_risk_confirmation_and_action_normalisation():
    screen = [1080, 2400]
    acts = aa.normalize_actions([
        {"type": "tap", "x": "5000", "y": -20}, {"type": "click", "x": 10, "y": 20},
        {"type": "tap_text", "text": "Send"}, {"action": "longpress", "x": 1, "y": 2},
        {"type": "swipe", "x1": 0, "y1": 100, "x2": 0, "y2": 2000, "duration": 99999},
        {"type": "scroll", "dir": "up"}, {"type": "key", "name": "submit"}, {"type": "key", "name": "bogus"},
    ], screen)
    assert len(acts) == aa.MAX_ACTIONS  # capped at 6 per step
    assert acts[0] == {"type": "tap", "x": 1079, "y": 0}
    assert acts[1] == {"type": "tap", "x": 10, "y": 20}
    assert acts[2] == {"type": "tap_text", "text": "Send"}
    assert acts[3] == {"type": "long_press", "x": 1, "y": 2}
    sw = acts[4]
    assert sw["type"] == "swipe" and sw["duration"] == 3000 and sw["y2"] == 2000
    assert acts[5] == {"type": "scroll", "dir": "up"}
    acts2 = aa.normalize_actions([
        {"type": "key", "name": "submit"}, {"type": "key", "name": "bogus"}, {"type": "open_app", "app": "instagram"},
        {"type": "wait", "ms": 99999}, {"type": "unknown"}, {"type": "pinch", "cx": 100, "cy": 200, "dir": "out"},
    ], screen)
    assert {"type": "key", "key": "enter"} in acts2
    assert not any(a.get("key") == "bogus" for a in acts2)
    assert {"type": "open_app", "app": "instagram"} in acts2
    assert {"type": "wait", "ms": 5000} in acts2
    assert {"type": "pinch", "cx": 100, "cy": 200, "dir": "out"} in acts2
    acts3 = aa.normalize_actions([
        {"type": "type", "text": "hi"}, {"type": "set_text", "target": "Search", "text": "hello"}, {"type": "back"},
    ], screen)
    assert acts3 == [{"type": "type", "text": "hi"}, {"type": "set_text", "target": "Search", "text": "hello"},
                     {"type": "key", "key": "back"}]

    obs = {"tree": TREE, "screen": screen}
    why = aa.risky_reason([{"type": "tap_text", "text": "Send"}], obs, "hello bhejo")
    assert why and "Send" in why
    why = aa.risky_reason([{"type": "tap", "x": 900, "y": 2250}], obs, "message")
    assert why and "Send" in why  # coordinate tap on the Send button is detected via the tree
    assert aa.risky_reason([{"type": "tap_text", "text": "Wi-Fi"}], obs, "wifi on karo") == ""
    assert aa.risky_reason([{"type": "key", "key": "enter"}], obs, "send it") != ""
    assert aa.risky_reason([{"type": "key", "key": "enter"}], obs, "search karo") == ""

    r = _step("tap Send", "risk1")
    assert r["actions"] == [{"type": "tap_text", "text": "Send"}] and r["needs_confirm"] is True
    assert "Send" in r["confirm_text"] and r["done"] is True


# ---------------- LLM planner (fake, offline) ----------------
def test_llm_planner_json_retry_vision_and_fallback():
    calls = []
    img = "aGVsbG8="  # tiny valid base64

    def fake_llm(messages, want_image=False):
        calls.append((messages, want_image))
        return ('```json\n{"say":"Settings me Wi-Fi khol raha hoon","actions":[{"type":"tap_text","text":"Wi-Fi"}],'
                '"needs_confirm":false,"done":true}\n```')

    r = _step("settings me wifi on karo", "l1", screenshot=img, llm=fake_llm)
    assert r["planner"] == "llm" and r["ok"] and r["done"] and r["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}]
    assert calls and calls[0][1] is True
    content = calls[0][0][1]["content"]
    assert isinstance(content, list) and content[0]["type"] == "text" and content[1]["type"] == "image_url"
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "settings me wifi on karo" in content[0]["text"] and "Wi-Fi" in content[0]["text"]
    assert calls[0][0][0]["role"] == "system" and "needs_confirm" in calls[0][0][0]["content"]

    # LLM claims done with a risky action → server-side confirm guard is added
    r = _step("send hi to mom", "l2", llm=lambda m, want_image=False: '{"say":"bhej raha hoon","actions":[{"type":"tap_text","text":"Send"}],"done":true}')
    assert r["planner"] == "llm" and r["needs_confirm"] is True and "Send" in r["confirm_text"]

    # rule goals never call the LLM
    called = []
    r = _step("back", "l3", llm=lambda m, want_image=False: called.append(1) or "{}")
    assert r["planner"] == "rule" and not called

    # first call (with image) fails → retried text-only, then succeeds
    tries = []

    def flaky(messages, want_image=False):
        tries.append(want_image)
        if want_image:
            raise RuntimeError("image not supported")
        return '{"say":"Ho gaya","actions":[],"done":true}'

    r = _step("kuch bhi open-ended task", "l4", screenshot=img, llm=flaky)
    assert tries == [True, False] and r["done"] and r["actions"] == [] and r["say"] == "Ho gaya"

    # LLM returns garbage → graceful done message, no crash
    r = _step("kuch aur open-ended", "l5", llm=lambda m, want_image=False: "not json at all")
    assert r["done"] and not r["actions"] and "AI planner" in r["say"]

    # no LLM + unknown goal → helpful 'none' reply, not an exception
    r = aa.brain_step({"session": "l6", "goal": "write a poem about cats", "step": 0, "tree": TREE, "screen": [1080, 2400]},
                      llm=None, env={})
    assert r["ok"] and r["planner"] == "none" and r["done"] and "Instagram kholo" in r["say"]

    # empty goal / bad body
    assert aa.brain_step({}, llm=None)["ok"] is False
    assert aa.brain_step({"goal": "   "}, llm=None)["ok"] is False


def test_default_llm_provider_chain_vision_order_and_fallbacks(monkeypatch):
    chain = [
        {"id": "sensenova", "name": "Sense", "key": "k1", "base_url": "https://a/v1", "model": "sensenova-6.9-flash"},
        {"id": "nvidia", "name": "NVIDIA", "key": "k2", "base_url": "https://b/v1", "model": "nvidia/nemotron-3.5-super-vl-120b-a12b"},
    ]
    monkeypatch.setattr(aa.providers, "provider_chain", lambda env=None: list(chain))
    monkeypatch.setattr(aa, "_client_for", lambda entry: "client-" + entry["id"])
    seen = []

    def fake_raw(client, model, messages):
        seen.append((client, model, aa._has_image(messages)))
        if "vl" in model:
            raise RuntimeError("vl provider down")
        return "ok-from-" + client

    monkeypatch.setattr(aa, "_raw_chat", fake_raw)
    msgs = aa.build_llm_messages("goal", 0, {"tree": TREE, "screen": [1080, 2400], "screenshot_b64": "aGVsbG8="}, [])
    out = aa.default_llm(msgs, want_image=True, env={})
    # vision-capable model tried first WITH the image; when it fails the text model gets images stripped
    assert seen == [("client-nvidia", "nvidia/nemotron-3.5-super-vl-120b-a12b", True),
                    ("client-sensenova", "sensenova-6.9-flash", False)]
    assert out == "ok-from-client-sensenova" and aa.vision_capable("gemini-3.5-flash-lite")
    assert not aa.vision_capable("deepseek-v4.1-flash") and aa.vision_capable("nvidia/nemotron-3.5-super-vl:free")

    monkeypatch.setattr(aa.providers, "provider_chain", lambda env=None: [])
    with pytest.raises(RuntimeError):
        aa.default_llm(msgs, want_image=False, env={})


# ---------------- phone server endpoints + page ----------------
def test_phone_agent_endpoints_status_ping_state_and_page(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.delenv("VANI_ANDROID_AGENT", raising=False)
    tok0 = "agent-phone-token-0123456789"
    phone.TOKEN_FILE.write_text(tok0, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": [], "remote_only": False},
                       on_command=lambda t: "Queued")
    base, tok = f"http://127.0.0.1:{info['port']}", info["token"]
    got = {}

    def fake_brain(body):
        got["body"] = body
        return {"ok": True, "say": "Tap kar raha hoon", "actions": [{"type": "tap_text", "text": "Wi-Fi"}],
                "needs_confirm": False, "confirm_text": "", "done": True, "planner": "llm", "step": body.get("step", 0)}

    phone.set_agent_brain(fake_brain)
    try:
        st, raw, _ = _http(base, "/api/ping")
        pj = _json(raw)
        assert st == 200 and pj["agent"] is True and pj["apk_version"] == "0.32.2" and pj["apk_code"] == "18"

        # auth required
        assert _http(base, "/api/agent/step", "POST", {"goal": "x"})[0] == 401
        assert _http(base, "/api/agent/status")[0] == 401

        # step forwards the observation (with image) to the brain and records activity
        body = {"session": "sess-1", "goal": "Settings me Wi-Fi kholo", "step": 0, "tree": TREE,
                "screen": [1080, 2400], "screenshot_b64": "aGVsbG8=", "device": {"model": "Pixel 8", "android": "15"}}
        st, raw, _ = _http(base, "/api/agent/step", "POST", body, token=tok)
        j = _json(raw)
        assert st == 200 and j["ok"] and j["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}] and j["planner"] == "llm"
        assert got["body"]["goal"] == "Settings me Wi-Fi kholo" and got["body"]["screenshot_b64"] == "aGVsbG8="

        # status registry posted by the phone runner (memory only; unknown keys ignored)
        st, raw, _ = _http(base, "/api/agent/status", "POST", {
            "state": "thinking", "goal": "Settings me Wi-Fi kholo", "steps": 1, "session": "sess-1", "planner": "llm",
            "screenshot_b64": "SHOULD_NOT_BE_STORED", "device": {"model": "Pixel 8", "android": "15", "app_version": "0.32.2"},
            "log": [{"ts": "10:00:01", "text": "Task: Settings me Wi-Fi kholo"}, {"ts": "10:00:02", "text": "✓ tap 'Wi-Fi'"}]},
            token=tok)
        sj = _json(raw)
        assert st == 200 and sj["ok"] and sj["state"] == "thinking" and sj["goal"] == "Settings me Wi-Fi kholo"
        assert sj["steps"] == 1 and sj["connected"] is True and sj["enabled"] is True
        assert sj["device"] == {"model": "Pixel 8", "android": "15", "app_version": "0.32.2"}
        assert len(sj["log"]) == 2 and "tap 'Wi-Fi'" in sj["log"][-1]["text"]
        assert "SHOULD_NOT_BE_STORED" not in json.dumps(sj) and "screenshot" not in json.dumps(sj)

        st, raw, _ = _http(base, "/api/agent/status", token=tok)
        assert st == 200 and _json(raw)["state"] == "thinking"
        st, raw, _ = _http(base, "/api/state", token=tok)
        stj = _json(raw)
        assert st == 200 and stj["agent"]["state"] == "thinking" and stj["agent"]["connected"] is True

        # brain crash → 502 JSON (phone shows the error)
        phone.set_agent_brain(lambda b: (_ for _ in ()).throw(RuntimeError("boom")))
        st, raw, _ = _http(base, "/api/agent/step", "POST", body, token=tok)
        assert st == 502 and _json(raw)["ok"] is False and "boom" in _json(raw)["error"]

        # feature off → 403
        phone.set_agent_brain(fake_brain)
        monkeypatch.setenv("VANI_ANDROID_AGENT", "false")
        st, raw, _ = _http(base, "/api/agent/step", "POST", body, token=tok)
        assert st == 403 and "off" in _json(raw)["error"].lower()
        monkeypatch.delenv("VANI_ANDROID_AGENT", raising=False)

        # page: new Agent tab (5 tabs), setup + run + confirm + bubble controls, SW v4, ping shows agent flag
        assert phone._PAGE.count("data-tab=\"agent\"") == 1
        for marker in ('id="pane-agent"', 'id="agentA11yPill"', 'id="agentOverlayPill"', 'id="agentNotifPill"',
                       'id="agentBubbleOn"', 'id="agentBubbleOff"', 'id="agentGoal"', 'id="agentRun"', 'id="agentStop"',
                       'id="agentConfirm"', 'id="agentCancel"', 'id="agentLog"', 'id="agentNeedApp"', "function initAgent()",
                       "function agentRunTask()", "function renderAgent()", "DeepApp.agentStatus", "DeepApp.agentRun",
                       "DeepApp.bubbleOn", "DeepApp.openAccessibilitySettings", "DeepApp.openOverlaySettings",
                       "DeepApp.requestNotifications", "voiceFor='agent'", "Confirm chahiye", "2 baar",
                       "data-tab=\"agent\""):
            assert marker in phone._PAGE, marker
        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-phone-v9" in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        assert html.count('class="navbtn') == 5 and "Agent</span>" in html
    finally:
        phone.stop()


# ---------------- live snapshot + portal card + feature flag ----------------
def test_live_snapshot_agent_card_portal_v14_and_feature_flag(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.TOKEN_FILE.write_text("portal-agent-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    r = aa.brain_step({"session": "live-1", "goal": "scroll down", "step": 0, "tree": TREE, "screen": [1080, 2400]})
    assert r["ok"] and r["planner"] == "rule"
    aa.update_status({"state": "acting", "goal": "reels chalao 10 baar", "steps": 3, "planner": "rule",
                      "device": {"model": "Pixel 8", "android": "15", "app_version": "0.32.2"},
                      "log": [{"ts": "10:00:03", "text": "✓ scroll down"}]})
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = _json(raw)
        assert st == 200 and data["portal"] == "portal-v20" and data["version"] == "0.38.0"
        assert len(data["features_detail"]) == 53
        ids = [f["id"] for f in data["features_detail"]]
        assert "android_agent" in ids and len(features.FEATURES) == 53
        assert features.on("android_agent", env={}) is True
        assert features.on("android_agent", env={"VANI_ANDROID_AGENT": "off"}) is False
        ag = data["remote"]["phone"]["agent"]
        assert ag["state"] == "acting" and ag["goal"] == "reels chalao 10 baar" and ag["steps"] == 3
        assert ag["connected"] is True and ag["enabled"] is True and ag["device"]["model"] == "Pixel 8"
        assert len(ag["activity"]) >= 1
        st, raw, _ = _http(base, "/sw.js")
        assert "deep-portal-v20" in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="androidAgentBox"', "Android agent (phone control)", "ph.agent||{}", "phone connected",
                       "no phone activity yet", "reels chalao 10 baar"):
            assert marker in html, marker
    finally:
        phone.stop()
        live.stop()


# ---------------- APK + source artifacts ----------------
def test_android_apk_026_agent_artifacts_and_sources():
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.2" and meta["versionCode"] == "18"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.2" and phone.apk_meta()["versionCode"] == "18"
    with zipfile.ZipFile(apk) as z:
        names = z.namelist()
        dex = z.read("classes.dex")
        for need in ("AndroidManifest.xml", "res/xml/accessibility_service_config.xml", "classes.dex"):
            assert need in names, need
        for needle in (b"DeepAgentService", b"AgentRunner", b"AgentOverlay", b"AgentVoiceActivity",
                       b"AgentActionReceiver", b"AgentApi", b"captureTreeJson", b"takeScreenshot",
                       b"dispatchGesture", b"performGlobalAction", b"agentStatus",
                       b"agentRun", b"bubbleOn", b"openAccessibilitySettings", b"requestNotifications",
                       b"confirmPending", b"sameCommand", b"startVoice", b"appVersion", b"onDownloadStart",
                       b"setFullscreen"):
            assert needle in dex, needle

    man = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android.permission.SYSTEM_ALERT_WINDOW', 'android.permission.POST_NOTIFICATIONS',
                   'android.permission.BIND_ACCESSIBILITY_SERVICE', '.DeepAgentService', '.AgentVoiceActivity',
                   '.AgentActionReceiver', 'android.accessibilityservice', '@xml/accessibility_service_config',
                   '<queries>', 'android.accessibilityservice.AccessibilityService', 'Theme.Translucent.NoTitleBar'):
        assert marker in man, marker
    cfg = Path("android/app/src/main/res/xml/accessibility_service_config.xml").read_text(encoding="utf-8")
    for marker in ('canPerformGestures="true"', 'canRetrieveWindowContent="true"', 'canTakeScreenshot="true"',
                   'flagReportViewIds', 'flagRetrieveInteractiveWindows', 'typeWindowStateChanged'):
        assert marker in cfg, marker

    svc = Path("android/app/src/main/java/com/deep/phone/DeepAgentService.java").read_text(encoding="utf-8")
    for marker in ("extends AccessibilityService", "public JSONObject captureTreeJson()", "public byte[] screenshotJpeg(",
                   "takeScreenshot(", "dispatchGesture(", "ACTION_SET_TEXT", "isPassword()", "ACTION_CLICK",
                   "performGlobalAction(GLOBAL_ACTION_BACK)", "ACTION_IME_ENTER", "gesturePinch", "searchNode("):
        assert marker in svc, marker
    runner = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    for marker in ('BLOCKED.put("com.phonepe.app"', 'BLOCKED.put("net.one97.paytm"', "blockedLabel(", "static String confirmPending(",
                   "static void onVoiceCommand(", "sameCommand(", "isConfirmPending()", "isLocked(", "/api/agent/step",
                   "/api/agent/status", 'DeepKeepAliveService.start(ctx, "Phone task")', "Confirm ke liye haan bolo"):
        assert marker in runner, marker
    overlay = Path("android/app/src/main/java/com/deep/phone/AgentOverlay.java").read_text(encoding="utf-8")
    for marker in ("TYPE_APPLICATION_OVERLAY", "isConfirmPending()", "confirmPending(c)", "stopTask(c)",
                   "AgentVoiceActivity.class", "open_agent"):
        assert marker in overlay, marker
    main = Path("android/app/src/main/java/com/deep/phone/MainActivity.java").read_text(encoding="utf-8")
    for marker in ("public String agentStatus()", "public String agentRun(final String goal)", "public String bubbleOn()",
                   "public String bubbleOff()", "openAccessibilitySettings()", "openOverlaySettings()",
                   "requestNotifications()", 'getBooleanExtra("open_agent", false)', 'sb.append("&tab=agent")',
                   "DeepApp"):
        assert marker in main, marker
    voice = Path("android/app/src/main/java/com/deep/phone/AgentVoiceActivity.java").read_text(encoding="utf-8")
    assert "RecognizerIntent.ACTION_RECOGNIZE_SPEECH" in voice and "AgentRunner.onVoiceCommand" in voice
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.2"' in build and 'VERSION_CODE = "18"' in build
