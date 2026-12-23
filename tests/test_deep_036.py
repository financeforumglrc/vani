"""0.38.0 — No step-by-step chatter ("badbada") + fast local game auto-play: LLM planner keeps intermediate `say`
empty (phone only hears the final line), phone PC-loop no longer speaks intermediate `say`, "badbada mat/chup/quiet"
silences routine speech, and "game khelo / Clash Royale khelo 1 ghanta / start kar ... game khel" runs the saved
tap-picker macro as a silent on-device loop (no PC/LLM round-trips) until stopped; PC rule routes game intents to
that local loop instead of slow LLM steps; APK 0.32.2 (code 13)."""
from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path

from vani import android_agent as aa, phone, providers
import vani

TREE = {"pkg": "com.android.settings", "title": "Settings",
        "nodes": [{"t": "Wi-Fi", "d": "Wi-Fi", "b": [0, 100, 1080, 240], "cl": True}]}


def _step(goal, sess, llm=None, screenshot=None):
    body = {"session": sess, "goal": goal, "step": 0, "tree": TREE, "screen": [1080, 2400]}
    if screenshot:
        body["screenshot_b64"] = screenshot
    return aa.brain_step(body, llm=llm, env={})


def test_version_0342_and_apk_0302_metadata():
    assert vani.__version__ == "0.38.0" and providers.VERSION == "0.38.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.38.0"
    assert '#define AppVersion "0.38.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.2" and meta["versionCode"] == "18"
    assert meta["size"] == apk.stat().st_size == 480555 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.2" and phone.apk_meta()["versionCode"] == "18"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"gameplay", b"parseGameplay", b"P_GAME_NOUN", b"P_NOT_GAME", b"runGameplay",
                       b"Game auto-play (local)", b"quietGoal", b"QUIET_RE", b"speakForce", b"badbada",
                       b"Game tap picker se buttons record karo", b"agent_last_macro", b"ScreenStreamer"):
            assert needle in dex, needle
    assert len(phone.features.FEATURES) == 53


def test_local_brain_gameplay_parsing_source():
    src = Path("android/app/src/main/java/com/deep/phone/LocalBrain.java").read_text(encoding="utf-8")
    for marker in ("P_GAME_NOUN", "P_GAME_PLAY", "P_NOT_GAME", "P_GAME_DUR", "private static Step parseGameplay(String g)",
                   'Step gp = parseGameplay(g);', 'new Step("gameplay", 0, 0, 0, 0, dur, 0, app)',
                   '"clash royale"', '"clash of clans"', '"coc"', '"auto play"', "auto-play", "gameplay", "unitMs(m.group(2))"):
        assert marker in src, marker


def test_runner_quiet_mode_and_gameplay_source():
    src = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    for marker in ("private static volatile boolean quietGoal", "QUIET_RE", "badbada", "bakwas", "chup", "quiet",
                   "private static void speakForce(", "if (quietGoal) return;", "speakForce(ct +",
                   "speakForce(msg);", "quietGoal = false;", "private static String runGameplay(",
                   "Game auto-play (local)", 'getString("agent_last_macro", "")',
                   '"gameplay".equals(plan.get(0).type)', '"loop: " + macro', "for \" + Math.max(1, gs.ms / 1000) + \" seconds\"",
                   "jab tak main na rokun", "openApp(ctx, gs.text)", "Game tap picker se buttons record karo"):
        assert marker in src, marker
    # 0.38.0: the PC-brain loop never speaks intermediate `say` lines (log only); only the final line is spoken
    assert "speak(lastSay)" not in src
    assert 'log("Deep: " + lastSay);' in src
    assert "if (!say.isEmpty()) speak(say.length() > 200 ? say.substring(0, 200) : say);" in src
    # 0.38.0: no repeated "Theek hai..." spoken start acknowledgement on every task (final answer only)
    assert 'if (!quietGoal) speak(useGoal.length() > 48 ? "Theek hai, shuru karta hoon." : ("Theek hai. " + useGoal));' not in src
    assert '"Theek hai. " + useGoal' not in src and "shuru karta hoon" not in src


def test_android_agent_silent_intermediate_and_game_rule():
    # LLM planner: intermediate `say` is stripped server-side (phone can't blabber per step even on old APKs)
    r = _step("settings me wifi on karo", "q1", llm=lambda m, want_image=False: json.dumps(
        {"say": "Settings me Wi-Fi khol raha hoon, phir tap karunga", "actions": [{"type": "tap_text", "text": "Wi-Fi"}],
         "done": False}))
    assert r["planner"] == "llm" and r["done"] is False and r["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}]
    assert r["say"] == ""
    # final LLM line is kept but length-capped
    r = _step("kuch open-ended", "q2", llm=lambda m, want_image=False: json.dumps(
        {"say": "Kaam ho gaya. " + "x" * 400, "actions": [], "done": True}))
    assert r["done"] is True and r["say"].startswith("Kaam ho gaya") and len(r["say"]) <= 180
    # game intents are answered by a fast rule (no LLM call) pointing to the local macro loop
    called = []

    def boom(m, want_image=False):
        called.append(1)
        raise AssertionError("LLM must not be called for game play rule")

    for i, goal in enumerate(["Meri Baat Sun Le start kar aur badbada mat aur game khel bus",
                              "is game ko Shuru se khel bomb mat Thodi Ho Baki unko fod Deo start per click kar",
                              "Clash Royale khelo", "game khelo 1 ghanta", "auto play karo"]):
        r = _step(goal, f"g{i}", llm=boom)
        assert r["planner"] == "rule" and r["done"] is True and not r["actions"], (goal, r)
        assert "Game tap picker" in r["say"] and "game khelo" in r["say"] and "local loop" in r["say"], (goal, r)
    assert called == []
    # Play Store download/search tasks are NOT hijacked by the game rule (existing deep-link rule / LLM handle them)
    r = _step("Play Store se clash of clans download kar", "g9", llm=boom)
    assert r["planner"] == "rule" and r["done"] is True and "Game tap picker" not in r["say"]
    assert r["actions"] and r["actions"][0]["type"] == "open_url"
    assert ("play.google.com" in r["actions"][0]["url"]) or ("market://" in r["actions"][0]["url"])
    # a normal open-ended goal still goes to the LLM
    r = _step("tell me a joke about cats", "g10", llm=lambda m, want_image=False: json.dumps(
        {"say": "Why did the cat sit on the computer? To keep an eye on the mouse.", "actions": [], "done": True}))
    assert r["planner"] == "llm" and r["done"] is True and "cat" in r["say"].lower()
    # prompt updated: quiet while working + never invent buttons in games
    sp = aa.SYSTEM_PROMPT
    for marker in ("Be QUIET while working", 'leave "say" as ""', "Never invent", "Game tap picker", "needs_confirm"):
        assert marker in sp, marker


def test_phone_page_gameplay_hint_and_sw_v8():
    html = phone._PAGE
    for marker in ("Game auto-play (0.34.2)", "badbada mat", "auto play karo", "Game tap picker se game ke buttons",
                   "PC brain ab step-by-step nahi bolta"):
        assert marker in html, marker
    assert "const C = 'deep-phone-v9'" in phone._SW


def test_ping_reports_apk_0302(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.32.2" and pj["apk_code"] == "18" and pj["apk_size"] == 480555
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
