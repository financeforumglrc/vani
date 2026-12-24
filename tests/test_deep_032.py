"""0.39.0 — Phone-local fast brain (instant, no PC round-trip): LocalBrain parses everyday commands + game macro
combos; AgentRunner runs them on-device; faster PC-path timings + smaller screenshots; APK 0.32.3 (code 10; bumped in 0.39.0)."""
from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path

from vani import features, phone, providers
import vani


def test_version_032_and_apk_028_metadata():
    assert vani.__version__ == "0.39.0" and providers.VERSION == "0.39.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.39.0"
    assert '#define AppVersion "0.39.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.3" and meta["versionCode"] == "19"
    assert meta["size"] == apk.stat().st_size == 484651 and len(meta["sha256"]) == 64
    assert phone.apk_meta()["versionName"] == "0.32.3" and phone.apk_meta()["versionCode"] == "19"
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"LocalBrain", b"runLocalFast", b"localReadScreen", b"Local fast mode", b"scrolldown",
                       b"scrollup", b" (local)", b"(local, ", b"open_app", b"tap_text", b"deep-agent",
                       b"DeepAgentService", b"startVoice", b"appVersion", b"onDownloadStart"):
            assert needle in dex, needle
    assert len(features.FEATURES) == 53  # feature count unchanged


def test_local_brain_source_parsers_and_macros():
    src = Path("android/app/src/main/java/com/deep/phone/LocalBrain.java").read_text(encoding="utf-8")
    for marker in ("final class LocalBrain", "static List<Step> parse(String goal)", "P_TAP_XY", "P_SWIPE_XY",
                   "P_REELS", "P_SCROLL", "P_SCROLL_HI", "P_TYPE1", "P_OPEN1", "policyReels(",
                   'new Step("read"', 'new Step("reels"', 'new Step("tap_text"', 'new Step("swipe"',
                   'new Step("tap"', 'new Step("open"', 'new Step("key"', 'new Step("type"', "parseOne(", "parseTapText("):
        assert marker in src, marker


def test_runner_local_fast_path_and_faster_pc_timings():
    src = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    for marker in ("final List<LocalBrain.Step> localSteps = LocalBrain.parse(goal);",
                   "if (step == 0 && startStep == 0)", "runLocalFast(ctx, gen, svc, localSteps);",
                   "private static void runLocalFast(", "private static String localReadScreen(",
                   "svc.screenshotJpeg(640, 55)", "long pause = 160;", "pause = 1150;", "pause = 270;",
                   "pause = 200;", "pause = 230;", "sleep(70);", "sleep(50);", "Local fast mode"):
        assert marker in src, marker
    # local executor supports fast tap bursts, swipes, waits, keys, typing, screen read, fast reels
    for marker in ('"tap".equals(t)', '"swipe".equals(t)', '"wait".equals(t)', '"key".equals(t)',
                   '"type".equals(t)', '"tap_text".equals(t)', '"read".equals(t)', '"reels".equals(t)',
                   "svc.gestureTap(s.x1, s.y1);", "sleep(30);"):
        assert marker in src, marker


def test_phone_page_fast_mode_hint_and_chip():
    html = phone._PAGE
    for marker in ('data-goal="Reels chalao 5 baar"', "Fast reels ×5", "Fast local mode (PC ke bina, phone par hi instant)",
                   '"tap 540 1200 20 times"', '"swipe 540 1700 540 500 180 10 times"',
                   '"tap 540 1200; wait 300; swipe 500 1500 500 500 180"', "screen padho", "reels chalao 5 baar"):
        assert marker in html, marker


def test_ping_reports_apk_028(env_sandbox, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    phone.stop()
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{info['port']}/api/ping", timeout=8) as r:
            pj = json.loads(r.read().decode("utf-8"))
        assert pj["apk_version"] == "0.32.3" and pj["apk_code"] == "19" and pj["apk_size"] == 484651
        assert pj["apk_sha256"] == phone.apk_meta()["sha256"][:16]
    finally:
        phone.stop()
