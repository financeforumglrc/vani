"""0.32.2 Android agent — smart flows: compound multi-step commands, deep links (YouTube/Play Store/Maps/Google/
websites, open_url), Reels Autopilot natural-language policies (like / save / skip ads / slow-fast dwell), phone
Agent tab quick chips + recent-task history (SW deep-phone-v9), bubble position persistence + native task history,
APK 0.32.2 (code 8)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from vani import android_agent as aa
from vani import dashboard, live, phone, vault

SETTINGS = {"pkg": "com.android.settings", "title": "Settings", "nodes": [
    {"t": "Settings", "c": "TextView", "b": [0, 0, 1080, 90]},
    {"t": "Network & internet", "d": "Network & internet", "b": [0, 300, 1080, 460], "cl": True, "c": "TextView"},
    {"t": "Wi-Fi", "d": "Wi-Fi", "id": "wifi", "b": [0, 100, 1080, 240], "cl": True, "c": "TextView"},
    {"t": "", "b": [100, 600, 900, 700], "ed": True, "fc": True, "c": "EditText"},
]}
SETTINGS_WITH_NODE = {"pkg": "com.android.settings", "title": "Settings", "nodes": [
    {"t": "Network & internet", "d": "Network & internet", "b": [0, 300, 1080, 460], "cl": True, "c": "TextView"},
    {"t": "Wi-Fi", "d": "Wi-Fi", "id": "wifi", "b": [0, 100, 1080, 240], "cl": True, "c": "TextView"},
]}
IG = {"pkg": "com.instagram.android", "nodes": [
    {"t": "Tech reel caption", "id": "caption"},
    {"t": "", "d": "Like", "id": "like", "cl": True},
    {"t": "", "d": "Save", "id": "save", "cl": True},
]}


def _step(goal, sess, step=0, tree=None, llm=None):
    return aa.brain_step({"session": sess, "goal": goal, "step": step, "tree": tree or SETTINGS,
                          "screen": [1080, 2400]}, llm=llm)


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


# ---------------- compound flows ----------------
def test_compound_flow_open_then_tap_and_three_parts():
    g = "Settings kholo aur Network & internet tap karo"
    r0 = _step(g, "f1", 0)
    assert r0["planner"] == "rule" and r0["actions"] == [{"type": "open_app", "app": "settings"}] and r0["done"] is False
    r1 = _step(g, "f1", 1, tree=SETTINGS_WITH_NODE)
    assert r1["done"] is True and r1["actions"] == [{"type": "tap_text", "text": "Network & internet"}]
    assert "tap" in r1["say"]

    g2 = "Settings kholo phir Wi-Fi tap karo phir type hello"
    a0 = _step(g2, "f2", 0)
    assert a0["actions"] == [{"type": "open_app", "app": "settings"}] and a0["done"] is False
    a1 = _step(g2, "f2", 1, tree=SETTINGS_WITH_NODE)
    assert a1["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}] and a1["done"] is False
    a2 = _step(g2, "f2", 2, tree=SETTINGS_WITH_NODE)
    assert a2["actions"] == [{"type": "type", "text": "hello"}] and a2["done"] is True

    # flow without an app to open: tap then type
    g3 = "Wi-Fi tap karo aur type hello"
    b0 = _step(g3, "f3", 0, tree=SETTINGS_WITH_NODE)
    assert b0["actions"] == [{"type": "tap_text", "text": "Wi-Fi"}] and b0["done"] is False
    b1 = _step(g3, "f3", 1, tree=SETTINGS_WITH_NODE)
    assert b1["actions"] == [{"type": "type", "text": "hello"}] and b1["done"] is True

    # missing label in the middle stops with a clear message
    g4 = "Settings kholo aur Bluetooth tap karo"
    c0 = _step(g4, "f4", 0)
    assert c0["actions"] == [{"type": "open_app", "app": "settings"}]
    c1 = _step(g4, "f4", 1, tree=SETTINGS_WITH_NODE)
    assert c1["done"] is True and not c1["actions"] and "nahi mila" in c1["say"]

    # blocked app as a part is refused
    r = _step("Paytm kholo aur Wi-Fi tap karo", "f5", 0)
    assert r["done"] is True and not r["actions"] and "blocked" in r["say"].lower()

    # comma / then separators
    r = _step("open settings, then tap Wi-Fi", "f6", 0)
    assert r["actions"] == [{"type": "open_app", "app": "settings"}] and r["done"] is False


# ---------------- deep links / open_url ----------------
def test_deep_links_youtube_playstore_maps_google_website():
    r = _step("YouTube par lofi songs search karo", "d1")
    assert r["done"] is True and r["planner"] == "rule"
    assert r["actions"] == [{"type": "open_url", "url": "https://www.youtube.com/results?search_query=lofi+songs"}]
    assert "YouTube" in r["say"]
    assert _step("youtube pe cricket highlights dikhao", "d2")["actions"][0]["url"] == \
        "https://www.youtube.com/results?search_query=cricket+highlights"
    assert _step("search youtube for python tutorial", "d3")["actions"][0]["url"] == \
        "https://www.youtube.com/results?search_query=python+tutorial"
    assert _step("arijit singh youtube par play karo", "d4")["actions"][0]["url"] == \
        "https://www.youtube.com/results?search_query=arijit+singh"
    # reels / youtube app open goal still opens the app, not a search URL
    r = _step("YouTube kholo", "d5")
    assert r["actions"] == [{"type": "open_app", "app": "youtube"}]

    r = _step("Play Store par whatsapp search karo", "d6")
    assert r["actions"] == [{"type": "open_url", "url": "market://search?q=whatsapp"}] and r["done"] is True
    r = _step("Maps me India Gate dikhao", "d7")
    assert r["actions"] == [{"type": "open_url", "url": "geo:0,0?q=india+gate"}] and r["done"] is True
    r = _step("connaught place ka rasta batao", "d8")
    assert r["actions"][0]["type"] == "open_url" and r["actions"][0]["url"] == "geo:0,0?q=connaught+place"

    r = _step("Google par weather search karo", "d9")
    assert r["actions"] == [{"type": "open_url", "url": "https://www.google.com/search?q=weather"}]
    r = _step("search karo python list", "d10")
    assert r["actions"] == [{"type": "open_url", "url": "https://www.google.com/search?q=python+list"}]

    for goal in ("example.com kholo", "open example.com", "website kholo example.com", "example.com open karo", "visit https://github.com/deep"):
        r = _step(goal, "d11-" + goal)
        assert r["done"] is True and r["actions"][0]["type"] == "open_url", goal
    assert _step("example.com kholo", "d12")["actions"][0]["url"] == "https://example.com"
    assert _step("open https://github.com/deep", "d13")["actions"][0]["url"] == "https://github.com/deep"

    # open_url normalisation: only safe schemes
    acts = aa.normalize_actions([
        {"type": "open_url", "url": "https://example.com/a?b=1"}, {"type": "open_url", "url": "javascript:alert(1)"},
        {"type": "open_url", "url": "file:///etc/passwd"}, {"type": "open_url", "url": "market://search?q=x"},
        {"type": "open_url", "url": "geo:0,0?q=delhi"}, {"type": "open_url", "url": "http://ok.test"},
    ], [1080, 2400])
    assert [a["url"] for a in acts] == ["https://example.com/a?b=1", "market://search?q=x", "geo:0,0?q=delhi", "http://ok.test"]


# ---------------- reels autopilot ----------------
def test_reels_autopilot_like_save_skip_ads_and_dwell():
    liked = {"pkg": "com.instagram.android", "nodes": [
        {"t": "Tech reel caption"}, {"t": "", "d": "Liked", "id": "like", "cl": True}, {"t": "", "d": "Save", "cl": True}]}
    saved = {"pkg": "com.instagram.android", "nodes": [
        {"t": "Tech reel caption"}, {"t": "", "d": "Liked", "cl": True}, {"t": "", "d": "Saved", "cl": True}]}
    ad = {"pkg": "com.instagram.android", "nodes": [{"t": "Sponsored", "id": "ad"}, {"t": "", "d": "Like", "cl": True}]}
    g = "reels chalao 2 baar like karo save karo skip ads"
    r0 = _step(g, "rp1", 0, tree=IG)
    assert r0["actions"] == [{"type": "tap_text", "text": "Like"}] and r0["done"] is False and r0.get("pause_ms") == 350
    r1 = _step(g, "rp1", 1, tree=liked)
    assert r1["actions"] == [{"type": "tap_text", "text": "Save"}] and r1["done"] is False and r1.get("pause_ms") == 350
    r2 = _step(g, "rp1", 2, tree=saved)
    assert r2["actions"] == [{"type": "scroll", "dir": "down"}] and r2["done"] is False and r2.get("pause_ms") == 2500
    r3 = _step(g, "rp1", 3, tree=ad)
    assert r3["actions"] == [{"type": "scroll", "dir": "down"}] and r3["done"] is True
    assert "pause_ms" not in r3  # ad skipped without dwell
    assert "2 baar scroll" in r3["say"] and "1 like, 1 save" in r3["say"]

    # like mat karo → no Like tap, plain dwell + ad skip without dwell
    g2 = "reels chalao 2 baar like mat karo skip sponsored"
    r = _step(g2, "rp2", 0, tree=IG)
    assert r["actions"] == [{"type": "scroll", "dir": "down"}] and r["done"] is False and r.get("pause_ms") == 2500
    r = _step(g2, "rp2", 1, tree=ad)
    assert r["actions"] == [{"type": "scroll", "dir": "down"}] and r["done"] is True and "pause_ms" not in r

    # slow / fast dwell words
    assert _step("reels chalao 3 baar slow", "rp3", 0, tree=IG).get("pause_ms") == 4500
    assert _step("reels chalao 3 baar jaldi", "rp4", 0, tree=IG).get("pause_ms") == 1200
    # save only
    r = _step("reels chalao 2 baar save karo", "rp5", 0, tree=IG)
    assert r["actions"] == [{"type": "tap_text", "text": "Save"}]
    # plain scroll program has no reels dwell
    r = _step("scroll down 2 times", "rp6", 0, tree=SETTINGS)
    assert "pause_ms" not in r and r["actions"] == [{"type": "scroll", "dir": "down"}]
    # reels with no policy still skips ads only if asked; default = reel swipes with dwell
    r = _step("reels chalao 3 baar", "rp7", 0, tree=IG)
    assert r["actions"] == [{"type": "scroll", "dir": "down"}] and r.get("pause_ms") == 2500 and r["done"] is False
    # no step cap and no time cap — phone tasks run until complete or Stop
    assert r["max_steps"] == 0 and r["unlimited"] is True and r["time_limit_s"] == 0


# ---------------- phone page v0.27 + SW v5 ----------------
def test_phone_page_agent_v27_chips_history_sw5(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.TOKEN_FILE.write_text("agent-027-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "Queued")
    base, tok = f"http://127.0.0.1:{info['port']}", info["token"]
    try:
        st, raw, _ = _http(base, "/api/ping")
        pj = json.loads(raw)
        assert st == 200 and pj["apk_version"] == "0.32.2" and pj["apk_code"] == "18" and pj["agent"] is True
        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-phone-v9" in raw.decode() and "deep-phone-v4" not in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="agentChips"', 'data-goal="Settings kholo"', 'data-goal="Reels chalao 10 baar"',
                       'data-goal="Reels chalao 3 baar like karo"', 'data-goal="Screen padho"',
                       'data-goal="YouTube par lofi songs search karo"', 'data-goal="example.com kholo"',
                       'id="agentHistory"', "Recent tasks", "const bindChips=", "bindChips('agentChips')",
                       "bindChips('agentHistory')", "goalchip", "a.history", "Abhi koi task nahi chala.",
                       "skip ads", "deep links", "Reels + like"):
            assert marker in html, marker
        assert html.count('class="goalchip"') >= 6
        # live step through the real endpoint (rule brain, no AI)
        st, raw, _ = _http(base, "/api/agent/step", "POST", {
            "session": "s-027", "goal": "YouTube par lofi songs search karo", "step": 0,
            "tree": {"pkg": "com.instagram.android", "nodes": []}, "screen": [1080, 2400]}, token=tok)
        j = json.loads(raw)
        assert st == 200 and j["actions"] == [{"type": "open_url", "url": "https://www.youtube.com/results?search_query=lofi+songs"}]
    finally:
        phone.stop()


# ---------------- live + APK 0.27 ----------------
def test_live_portal_v027_and_apk_027_artifacts(iso, monkeypatch):
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.TOKEN_FILE.write_text("portal-027-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.38.0" and data["portal"] == "portal-v20"
        assert data["remote"]["phone"]["apk_version"] == "0.32.2" and len(data["features_detail"]) == 53
        assert data["remote"]["phone"]["agent"]["enabled"] is True
    finally:
        phone.stop()
        live.stop()

    apk = Path("assets/DeepPhone.apk")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.2" and meta["versionCode"] == "18"
    assert meta["size"] == apk.stat().st_size and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"open_url", b"openUrl", b"Blocked URL scheme", b"agent_history", b"recordHistory",
                       b"loadHistory", b"saveHistory", b"agent_bubble_x", b"agent_bubble_y", b"DeepAgentService",
                       b"AgentRunner", b"AgentOverlay", b"startVoice", b"appVersion", b"onDownloadStart", b"setFullscreen"):
            assert needle in dex, needle
    runner = Path("android/app/src/main/java/com/deep/phone/AgentRunner.java").read_text(encoding="utf-8")
    for marker in ('DeepKeepAliveService.start(ctx, "Phone task")', '"open_url"', '"pause_ms"', "recordHistory(", "PREFS_HISTORY = \"agent_history\"",
                   "openUrl(Context ctx, String raw)", 'low.startsWith("market://")', 'low.startsWith("geo:")',
                   '"history"', "loadHistory(", "finishDone", '"stopped"', '"cancelled"'):
        assert marker in runner, marker
    overlay = Path("android/app/src/main/java/com/deep/phone/AgentOverlay.java").read_text(encoding="utf-8")
    for marker in ("agent_bubble_x", "agent_bubble_y", "putInt(\"agent_bubble_x\"", "putInt(\"agent_bubble_y\""):
        assert marker in overlay, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.32.2"' in build and 'VERSION_CODE = "18"' in build
    assert not hasattr(aa, "MAX_TASK_SECONDS") and not hasattr(aa, "MAX_STEPS")
    assert "NO step-count cap and NO time limit" in aa.SYSTEM_PROMPT
