"""0.34.3 — Game loops (repeat/1 hour/until stopped), reels by duration, game app aliases, bubble iPhone-style
punch-hole drag + edge/island dock, notification quick-features panel, in-overlay game tap picker → macro → loop;
APK 0.30.3 (code 10)."""
from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path

from vani import features, phone, providers
import vani


def test_version_033_and_apk_029_metadata():
    assert vani.__version__ == "0.34.3" and providers.VERSION == "0.34.3"
    assert providers.USER_AGENT == "Deep-Assistant/0.34.3"
    assert '#define AppVersion "0.34.3"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.30.3" and meta["versionCode"] == "14"
    assert meta["size"] == apk.stat().st_size == 472363 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.30.3" and phone.apk_meta()["versionCode"] == "14"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"LocalBrain", b"runLocalFast", b"runLocalLoop", b"execLocalSteps", b"P_LOOP_TIMES",
                       b"P_LOOP_FOR", b"P_LOOP_FOREVER", b"P_REELS_DUR", b"showQuickPanel", b"showTapPicker",
                       b"PickerView", b"runLastMacro", b"compactButton", b"agent_last_macro", b"agent_bubble_dock",
                       b"AGENT_PANEL", b"clashofclans", b"clashroyale", b"Game tap picker",
                       b"Last macro 1 ghanta", b"Last macro chalte raho", b"Loop chal raha hai",
                       b"DeepAgentService", b"deep-agent", b"agent_last_macro"):
            assert needle in dex, needle
    assert len(features.FEATURES) == 52  # no new feature flag in 0.34.3


def test_local_brain_loops_duration_and_game_verbs_source():
    src = Path("android/app/src/main/java/com/deep/phone/LocalBrain.java").read_text(encoding="utf-8")
    for marker in ("P_LOOP_TIMES", "P_LOOP_FOR", "P_LOOP_FOREVER", "P_REELS_DUR", "parseSteps(", "allowLoop",
                   "ghant", "for 60 minutes", "jab", "rok", "until", "nonstop", "khelo", "khel", "play",
                   "khelo|play|open", "unitMs(", "u.isEmpty() || u.startsWith(\"ms\")", "\"loop\"",
                   "new Step(\"loop\"", "new Step(\"reels\""):
        assert marker in src, marker


def test_runner_local_loop_aliases_and_faster_tts_source():
    src = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    for marker in ("private static void runLocalFast(", "private static String runLocalLoop(",
                   "private static boolean execLocalSteps(", "String[] opened", "opened[0] = s.text",
                   "Loop chal raha hai", "sleep(80);", "s.text.equals(opened[0])",
                   "useGoal.length() > 48", "Theek hai, shuru karta hoon.",
                   "com.supercell.clashofclans", "com.supercell.clashroyale", "com.pubg.imobile",
                   "com.dts.freefireth", "com.kiloo.subwaysurf", "com.mojang.minecraftpe", "com.roblox.client",
                   "svc.screenshotJpeg(640, 55)", "long pause = 260;", "pause = 1500;",
                   "new Intent(c, AgentActionReceiver.class).setAction(\"com.deep.phone.AGENT_PANEL\")"):
        assert marker in src, marker


def test_overlay_picker_quick_panel_and_punch_hole_source():
    ov = Path("android/app/src/main/java/com/deep/phone/AgentOverlay.java").read_text(encoding="utf-8")
    for marker in ("static void showQuickPanel(", "static void showTapPicker(", "private static final class PickerView",
                   "static void hideTapPicker(", "private static Button compactButton(", "private static void runLastMacro(",
                   "agent_last_macro", "agent_bubble_dock", "\"island\".equals(dock)", "\"island\".equals(dockMode)",
                   "iPhone-style camera punch-hole look", "Game tap picker (macro record)",
                   "Last macro chalte raho (jab tak na rokun)", "Last macro 1 ghanta", "Stop task / loop",
                   "jab tak main na rokun", " for 60 minutes", "if (moved) {", "pts.size() >= 16",
                   "tap \"", "wait 350; ", "agent_bubble_x", "agent_bubble_y"):
        assert marker in ov, marker
    rc = Path("android/app/src/main/java/com/deep/phone/AgentActionReceiver.java").read_text(encoding="utf-8")
    assert "com.deep.phone.AGENT_PANEL" in rc and "AgentOverlay.showQuickPanel(context)" in rc


def test_phone_page_game_loop_hints_and_sw_v6():
    html = phone._PAGE
    for marker in ('data-goal="COC kholo"', 'data-goal="Clash Royale khelo"', "Game tap picker",
                   "iPhone punch-hole", "Game loops (0.33)", "loop 100 times:", "for 60 minutes",
                   "jab tak main na rokun", "reels chalao 1 ghanta", "Last macro 1 ghanta",
                   "Dynamic Island"):
        assert marker in html, marker
    assert "const C = 'deep-phone-v9'" in phone._SW


def test_ping_reports_apk_029(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.30.3" and pj["apk_code"] == "14" and pj["apk_size"] == 472363
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
