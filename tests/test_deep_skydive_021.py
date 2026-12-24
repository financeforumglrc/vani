"""0.21.0 Skydive-beater: adaptive live vision v2, Set-of-Mark vision_control + agent cursor/mouse pause,
safety review + journal, Appshots (Ctrl+Alt+S), walkthrough v2, Hinglish local routes + DeepBench coverage."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from vani import (agentcursor, appshots, bench, commands, config, conversation, dashboard, guide, launch, live,
                  quick, safety_review, screen_stream, screenart, vault, vision, vision_control)

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(port, path, method="GET", data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            if "json" in r.headers.get("Content-Type", ""):
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


# ---------------- adaptive live vision v2 ----------------
def test_adaptive_live_vision_v2_tiles_privacy_and_stats(env_sandbox, monkeypatch):
    from PIL import Image
    from vani import context
    a = Image.new("RGB", (320, 180), (20, 40, 80))
    b = Image.new("RGB", (320, 180), (220, 230, 240))
    c = a.copy()
    for x in range(0, 40):
        for y in range(0, 30):
            c.putpixel((x, y), (255, 255, 255))
    ta, tb, tc = screen_stream.tile_signature(a), screen_stream.tile_signature(b), screen_stream.tile_signature(c)
    assert screen_stream.dirty_tile_ratio(ta, ta) == 0.0
    assert screen_stream.dirty_tile_ratio(ta, tb) == 1.0
    r = screen_stream.dirty_tile_ratio(ta, tc)
    assert 0.0 < r < 0.5
    assert screen_stream.dirty_tile_ratio(ta, tc, threshold=1.0) >= r
    assert screen_stream.dirty_tile_ratio(ta, tb[:10]) == 1.0  # shape mismatch is treated as changed
    # privacy guard helper
    monkeypatch.setattr(context, "foreground", lambda: {"title": "Secret - InPrivate - Edge", "exe": "msedge.exe"})
    assert screen_stream.is_private_foreground(env={}) is True
    monkeypatch.setattr(context, "foreground", lambda: {"title": "Report - Word", "exe": "WINWORD.EXE"})
    assert screen_stream.is_private_foreground(env={}) is False
    monkeypatch.setattr(context, "foreground", lambda: {"title": "Passwords - KeePass", "exe": "KeePass.exe"})
    assert screen_stream.is_private_foreground(env={}) is True
    monkeypatch.setattr(context, "foreground", lambda: {"title": "MyBank", "exe": "bank.exe"})
    assert screen_stream.is_private_foreground(env={}) is False
    assert screen_stream.is_private_foreground(env={"VANI_VISION_PRIVATE_APPS": "mybank"}) is True
    monkeypatch.setattr(context, "foreground", lambda: {"title": "Deep", "exe": "deep", "own": True})
    assert screen_stream.is_private_foreground(env={"VANI_VISION_PRIVATE_APPS": "deep"}) is False

    class FakeTalk:
        is_open = True
        last_activity = 100.0

        def __init__(self):
            self.frames = []

        def send_frame(self, data):
            self.frames.append(data)
            return True

    talk = FakeTalk()
    private = {"on": True}
    s = screen_stream.ScreenStreamer(lambda: talk, interval=1.5, max_width=320, quality=50, vision_fps=4,
                                     privacy_fn=lambda: private["on"])
    assert s.fast_interval == 0.25 and s.adaptive is True and s.vision_fps == 4.0
    assert s.step(talk, image=a, now=100.0) is False and s.frames_skipped_private == 1 and not talk.frames
    private["on"] = False
    assert s.step(talk, image=a, now=100.0) is True and s.frames_sent == 1 and s._last_step_changed is True
    assert s._last_change_at == 100.0
    assert s.step(talk, image=a, now=100.8) is False and s.frames_skipped_same == 1
    assert s.step(talk, image=b, now=101.0) is True and s.frames_sent == 2 and s.last_tile_ratio > 0.5
    st = s.stats()
    assert st["vision_fps"] == 4.0 and st["frames_sent"] == 2 and st["frames_skipped_private"] == 1
    assert st["frames_skipped_same"] == 1 and st["adaptive"] is True and st["last_tile_ratio"] > 0.5
    # factory reads the env knobs + enables the privacy guard
    monkeypatch.setenv("VANI_LIVE_VISION_FPS", "4")
    monkeypatch.setenv("VANI_LIVE_VISION_V2", "true")
    fac = screen_stream.make_streamer(lambda: None, SimpleNamespace(
        live_screen=True, live_screen_interval=1.5, live_screen_idle_s=45, live_screen_heartbeat_s=12))
    assert fac.fast_interval == 0.25 and fac.adaptive is True and callable(fac.privacy_fn)
    monkeypatch.delenv("VANI_LIVE_VISION_FPS", raising=False)
    monkeypatch.setenv("VANI_LIVE_VISION_V2", "false")
    fac2 = screen_stream.make_streamer(lambda: None, SimpleNamespace())
    assert fac2.adaptive is False and fac2.interval == 1.5 and fac2.fast_interval == 0.5


# ---------------- agent cursor + mouse pause ----------------
def test_agentcursor_publish_pause_and_overlay(env_sandbox, monkeypatch):
    clock = {"t": 100.0}
    monkeypatch.setattr(agentcursor, "_now", lambda: clock["t"])
    agentcursor.reset_for_tests()
    assert agentcursor.is_paused() is False and agentcursor.active() is False
    agentcursor.publish(100, 200, label="Save")
    assert agentcursor.active() is True and agentcursor.state()["label"] == "Save"
    assert agentcursor.observe_mouse((100, 200)) is False
    agentcursor.begin_internal(0.2)
    clock["t"] = 100.1
    assert agentcursor.observe_mouse((120, 200)) is False  # inside the internal-move window (Deep moving)
    clock["t"] = 101.0
    assert agentcursor.observe_mouse((130, 200)) is True   # user moved after the internal window, within 8 s
    assert agentcursor.is_paused() is True and agentcursor.active() is False
    assert agentcursor.observe_mouse((130, 200)) is True   # stays paused
    agentcursor.resume()
    assert agentcursor.is_paused() is False
    clock["t"] = 120.0
    agentcursor.publish(10, 10)
    assert agentcursor.observe_mouse((10, 10)) is False
    clock["t"] = 135.0  # far later than RECENT_ACTION_S: ordinary mouse movement must not pause
    assert agentcursor.observe_mouse((50, 50)) is False and agentcursor.is_paused() is False
    agentcursor.clear()
    assert agentcursor.active() is False
    agentcursor.reset_for_tests()
    # Qt overlay can be created offscreen (click-through, hidden while inactive)
    _qapp()
    ov = agentcursor.create_overlay()
    if ov is not None:
        assert ov.SIZE == 96 and ov.isVisible() is False
        ov.close()


# ---------------- Set-of-Mark vision_control ----------------
def test_vision_control_targets_actions_and_wait(env_sandbox, monkeypatch):
    from PIL import Image
    agentcursor.reset_for_tests()
    ocr = {"width": 640, "height": 360, "lines": [
        {"text": "File", "x": 10, "y": 10, "w": 30, "h": 10},
        {"text": "Save As", "x": 100, "y": 40, "w": 60, "h": 12},
        {"text": "Save As", "x": 220, "y": 40, "w": 60, "h": 12},
        {"text": "Submit", "x": 300, "y": 200, "w": 50, "h": 14},
        {"text": "   ", "x": 1, "y": 1, "w": 10, "h": 10},
    ]}
    targets = vision_control.targets_from_ocr(ocr, sx=2.0, sy=2.0)
    assert [t["n"] for t in targets] == [1, 2, 3]
    assert targets[0]["text"] == "File" and targets[0]["x"] == 50 and targets[0]["y"] == 30
    assert targets[1]["bbox"] == (200, 80, 320, 104)  # 2x scaled screen pixels
    filt = vision_control.targets_from_ocr(ocr, sx=2.0, sy=2.0, filter_text="save")
    assert [t["text"] for t in filt] == ["Save As"] and filt[0]["n"] == 1
    txt = vision_control.format_targets(targets)
    assert "1. File" in txt and "3. Submit" in txt and "vision_click" in txt
    assert "No readable targets" in vision_control.format_targets([])
    assert vision_control.pick_target(targets, "2")["text"] == "Save As"
    assert vision_control.pick_target(targets, "#3")["text"] == "Submit"
    assert vision_control.pick_target(targets, "save as")["y"] == 92
    assert vision_control.pick_target(targets, "submit")["x"] == 650
    assert vision_control.pick_target(targets, "120,240") == {"n": 0, "text": "(120,240)", "x": 120, "y": 240, "bbox": None}
    assert vision_control.pick_target(targets, "9") is None and vision_control.pick_target(targets, "nope") is None
    monkeypatch.setattr(vision, "ocr_image", lambda img: ocr)
    monkeypatch.setattr(vision, "_scale_to_screen", lambda w, h: (2.0, 2.0))
    agentcursor.pause("test")
    assert agentcursor.is_paused() is True
    res = vision_control.read_targets(image=Image.new("RGB", (1280, 720)))
    assert res["ok"] and len(res["targets"]) == 3 and (res["width"], res["height"]) == (1280, 720)
    assert agentcursor.is_paused() is False and len(vision_control.recent_targets()) == 3
    calls = []
    monkeypatch.setattr(vision_control, "_set_cursor", lambda x, y: calls.append(("move", x, y)))
    monkeypatch.setattr(vision_control, "_mouse_event", lambda f, dx=0, dy=0, d=0: calls.append(("mouse", f)))
    r = vision_control.click_point(120, 240, label="Save As", settle=0.0)
    assert r["ok"] and "Clicked Save As on screen." in r["message"]
    assert ("move", 120, 240) in calls and ("mouse", 0x0002) in calls and ("mouse", 0x0004) in calls
    st = agentcursor.state()
    assert st["active"] is True and (st["x"], st["y"]) == (120, 240) and st["label"] == "Save As"
    calls.clear()
    r2 = vision_control.click_point(5, 6, button="right", dry_run=True)
    assert r2["ok"] and r2["dry_run"] and not calls
    r3 = vision_control.click_point(7, 8, double=True, settle=0.0)
    assert calls.count(("mouse", 0x0002)) == 2 and calls.count(("mouse", 0x0004)) == 2
    calls.clear()
    agentcursor.pause("user moved mouse")
    r4 = vision_control.click_point(9, 9, settle=0.0)
    assert r4["ok"] is False and r4["paused"] is True and "moved the mouse" in r4["message"] and not calls
    assert vision_control.scroll(2)["paused"] is True
    agentcursor.reset_for_tests()
    calls.clear()
    sr = vision_control.scroll(3)
    assert sr["ok"] and "Scrolled up 3" in sr["message"] and ("mouse", 0x0800) in calls
    # wait_for_change with virtual time
    ticks = {"n": 0, "t": 0.0}
    seq = [b"a", b"b"]

    def grab():
        i = min(ticks["n"], len(seq) - 1)
        ticks["n"] += 1
        return seq[i]

    def sleep(dt):
        ticks["t"] += dt

    wc = vision_control.wait_for_change(before=b"a", timeout=1.0, interval=0.2, grab=grab, sleep=sleep,
                                        now=lambda: ticks["t"])
    assert wc["changed"] is True and wc["waited_s"] == 0.4 and wc["signature"] == b"b"
    wc2 = vision_control.wait_for_change(before=b"a", timeout=0.5, interval=0.2, grab=lambda: b"a", sleep=sleep,
                                         now=lambda: ticks["t"])
    assert wc2["changed"] is False and wc2["waited_s"] >= 0.5


# ---------------- safety review + journal + Agent gate ----------------
def test_safety_review_rules_confirmation_journal_and_agent_gate(env_sandbox, monkeypatch):
    from vani.agent import Agent
    assert safety_review.mode() == "smart" and safety_review.mode("STRICT") == "strict"
    assert safety_review.mode("weird") == "smart"
    assert safety_review.classify("click", {"label": "Search", "id": 3})["risk"] == "low"
    high = safety_review.classify("click", {"label": "Send message", "irreversible": False})
    assert high["risk"] == "high" and high["irreversible"] is True and "Send" in high["label"]
    assert safety_review.classify("app_click", {"name": "Delete account"})["risk"] == "high"
    assert safety_review.classify("app_click", {"label": "Next", "irreversible": True})["risk"] == "high"
    typ = safety_review.classify("type_text", {"text": "my password is secret"})
    assert typ["risk"] == "medium" and "secret" not in typ["label"] and "chars" in typ["label"]
    assert safety_review.classify("terminal_run", {"command": "echo hello"})["risk"] == "medium"
    assert "echo hello" not in safety_review.classify("terminal_run", {"command": "echo hello"})["label"]
    assert safety_review.classify("terminal_run", {"command": "rm -rf C:\\temp"})["risk"] == "high"
    assert safety_review.classify("terminal_run", {"command": "git push --force origin main"})["risk"] == "high"
    asked = []

    def no(q):
        asked.append(q)
        return False

    def yes(q):
        asked.append(q)
        return True

    r = safety_review.review("app_click", {"label": "Submit form"}, confirm=no)
    assert r["decision"] == "deny" and r["asked"] is True and "high-risk" in asked[-1] and "Submit form" in asked[-1]
    rows = safety_review.recent(5)
    assert rows[0]["decision"] == "deny" and rows[0]["risk"] == "high" and rows[0]["tool"] == "app_click"
    assert rows[0]["label"] == "Submit form" and "Submit form" in json.dumps(rows[0])
    r2 = safety_review.review("app_click", {"label": "Submit form"}, confirm=yes)
    assert r2["decision"] == "allow" and len(asked) == 2
    r3 = safety_review.review("type_text", {"text": "hello"}, confirm=yes)
    assert r3["decision"] == "allow" and r3["asked"] is False
    r4 = safety_review.review("type_text", {"text": "hello world"}, confirm=no, mode_override="strict")
    assert r4["decision"] == "deny" and r4["asked"] is True and len(asked) == 3
    assert all("hello" not in (row.get("label") or "") for row in safety_review.recent(20))
    assert safety_review.review("app_click", {"label": "Delete"}, confirm=None)["decision"] == "deny"
    off = safety_review.review("app_click", {"label": "Delete"}, confirm=no, mode_override="off")
    assert off["decision"] == "allow" and off["asked"] is False and len(asked) == 3
    summ = safety_review.summary(5)
    assert summ["mode"] == "smart" and len(summ["recent"]) <= 5 and summ["denied_recent"] >= 1
    # Agent gate: high-risk action without confirmation is blocked before _execute; low risk passes
    a = Agent.__new__(Agent)
    a._trust_precheck = lambda name, args: None
    a.confirm = lambda q: False
    a.tools_used = []
    a.task_id = 0
    out = a._execute_traced("app_click", {"label": "Delete all", "irreversible": False})
    assert out.startswith("Blocked by safety review") and "Delete all" in out
    ran = []
    a.confirm = lambda q: True
    a._execute = lambda name, args: (ran.append(name), "ok")[1]
    a._trust_precheck = lambda name, args: None
    a._trust_post = lambda *args, **kw: None
    out2 = a._execute_traced("click", {"label": "Search", "id": 1})
    assert out2 == "ok" and ran == ["click"] and a.tools_used and a.tools_used[0]["name"] == "click"


# ---------------- Appshots ----------------
def test_appshots_capture_privacy_and_summary(env_sandbox, monkeypatch):
    from PIL import Image
    img = Image.new("RGB", (500, 300), (240, 240, 240))

    def fake_ocr(image):
        return {"lines": [{"text": "Quarterly Report", "x": 10, "y": 10, "w": 100, "h": 12},
                          {"text": "Quarterly Report", "x": 10, "y": 10, "w": 100, "h": 12},
                          {"text": "Total: 42", "x": 10, "y": 30, "w": 80, "h": 12}]}

    res = appshots.capture(image=img, fg={"title": "Report.docx - Word", "exe": "WINWORD.EXE"}, ocr_fn=fake_ocr)
    assert res["ok"] and res["title"] == "Report.docx - Word" and res["exe"] == "WINWORD.EXE"
    assert res["lines"] == ["Quarterly Report", "Total: 42"] and "Total: 42" in res["text"]
    assert res["jpeg"][:2] == b"\xff\xd8" and res["size"] == (500, 300)
    assert 'Appshot: "Report.docx - Word"' in res["summary"] and "Quarterly Report" in res["summary"]
    note = appshots.context_note(res)
    assert "Report.docx - Word" in note and "Total: 42" in note and "screenshot attached" in note
    assert appshots.context_note(res, short=True) == res["summary"]
    for fg in ({"title": "Secret - Incognito - Google Chrome", "exe": "chrome.exe"},
               {"title": "Passwords - Bitwarden", "exe": "Bitwarden.exe"}):
        pr = appshots.capture(image=img, fg=fg, ocr_fn=fake_ocr)
        assert pr["ok"] is False and "privacy" in pr["error"].lower() and pr["jpeg"] == b""

    def bad_ocr(image):
        raise RuntimeError("ocr down")

    res2 = appshots.capture(image=img, fg={"title": "Canvas", "exe": "app.exe"}, ocr_fn=bad_ocr)
    assert res2["ok"] and res2["lines"] == [] and "no readable text" in res2["summary"] and res2["jpeg"]
    monkeypatch.setattr(vision, "grab_screen", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no screen")))
    res3 = appshots.capture(fg={"title": "Notepad", "exe": "notepad.exe"})
    assert res3["ok"] is False and "Appshot failed" in res3["error"] and res3["jpeg"] == b""


# ---------------- walkthrough v2 ----------------
def test_guide_walkthrough_steps_commands_and_failures(env_sandbox, monkeypatch):
    assert guide.split_steps("File, Save As, then Save") == ["File", "Save As", "Save"]
    assert guide.split_steps(["1. Open", "2) Save", "Save", "open"]) == ["Open", "Save"]
    assert guide.split_steps("step 1: File -> Save As") == ["File", "Save As"]
    guide.stop_walkthrough()
    assert guide.walkthrough_status()["active"] is False
    ocr = {"width": 1000, "height": 1000, "text": "File Save", "lines": [
        {"text": "File", "x": 40, "y": 18, "w": 40, "h": 20},
        {"text": "Save As", "x": 380, "y": 45, "w": 80, "h": 20},
        {"text": "Save", "x": 700, "y": 780, "w": 50, "h": 20},
    ]}
    monkeypatch.setattr(guide, "capture_ocr", lambda: (ocr, 1.0, 1.0))
    monkeypatch.setattr(guide, "screen_size_px", lambda: (1000, 1000))
    scenes = []
    monkeypatch.setattr(screenart, "request_scene", lambda scene: (scenes.append(scene), True)[1])
    r1 = guide.walkthrough(["File", "Save As", "Save"])
    assert r1["ok"] and r1["step"] == 1 and r1["total"] == 3 and not r1["done"]
    assert "Step 1/3" in r1["message"] and "next step" in r1["message"].lower()
    assert guide.walkthrough_status() == {"active": True, "step": 1, "total": 3, "steps": ["File", "Save As", "Save"]}
    r2 = guide.next_step()
    assert r2["ok"] and r2["step"] == 2 and "Step 2/3" not in r2["message"]
    r3 = guide.next_step()
    assert r3["ok"] and r3["step"] == 3 and "last step" in r3["message"]
    r4 = guide.next_step()
    assert r4["ok"] and r4["done"] and "complete" in r4["message"].lower()
    assert guide.walkthrough_status()["active"] is False and len(scenes) == 3
    n0 = guide.next_step()
    assert n0["ok"] is False and "No walkthrough" in n0["message"]
    # a missing step holds its place so 'next step' retries it instead of skipping
    r = guide.walkthrough(["File", "Nonexistent Control", "Save"])
    assert r["ok"] and r["step"] == 1
    n = guide.next_step()
    assert n["ok"] is False and n["step"] == 2 and "Nonexistent Control" in n["message"]
    n2 = guide.next_step()
    assert n2["ok"] is False and n2["step"] == 2
    assert guide.walkthrough_status()["step"] == 1
    guide.stop_walkthrough()
    # quick/commands parse walkthrough phrases
    assert quick.parse("walk me through File, Save As, Save") == ("draw", ("walk", "File, Save As, Save", "arrow", None, None, None))
    assert quick.parse("next step")[1][0] == "walk_next" and quick.parse("stop walkthrough")[1][0] == "walk_stop"
    assert quick.parse("agla step")[1][0] == "walk_next"
    from vani import commands as _cmd
    monkeypatch.setattr(screenart, "sink_configured", lambda: True)
    out = _cmd.run(("draw", ("walk_stop", None, None, None, None, None)), None)
    assert "Walkthrough stopped" in out
    out2 = _cmd.run(("draw", ("walk", "File, Save As", "arrow", None, None, None)), None)
    assert out2.startswith("Step 1/2") and "next step" in out2.lower()
    out3 = _cmd.run(("draw", ("walk_next", None, None, None, None, None)), None)
    assert "last step" in out3.lower() or "step 2/2" in out3.lower()
    _cmd.run(("draw", ("walk_stop", None, None, None, None, None)), None)


# ---------------- Hinglish local routes + DeepBench coverage ----------------
def test_hinglish_quick_routes_and_deepbench_local_coverage(env_sandbox):
    assert quick.parse("Hey Deep, time kya hua?")[0] == "answer"
    assert quick.parse("Notepad band karo") == ("window", ("close", "Notepad"))
    assert quick.parse("Chrome me agla tab kholo") == ("tab", ("next",))
    assert quick.parse("Task Manager kholo") == ("launch", "taskmgr")
    assert quick.parse("Word window maximize karo") == ("window", ("maximize", "Word"))
    yt = quick.parse("YouTube kholo aur lofi chalao")
    assert yt[0] == "search" and yt[1][0] == "YouTube" and "lofi" in yt[1][1]
    assert launch.request("Notepad kholo") == "notepad" and launch.request("Calculator kholo") == "calculator"
    assert quick.parse("Settings kholo aur Bluetooth off karo") is None  # multi-step stays with the agent
    rep = bench.dry_run("core")
    assert rep["local_routed"] >= 8 and rep["local_route_coverage"] >= 26.0
    routes = {r["id"]: r["local_route"] for r in rep["results"] if r["local_route"]}
    assert {"A06", "A07", "A09", "B02", "C01", "C04", "E01"} <= set(routes)
    rep_all = bench.dry_run("all")
    assert rep_all["local_routed"] >= 9 and rep_all["local_route_coverage"] >= 18.0


# ---------------- Appshot hotkey + portal safety + live tool schemas ----------------
def test_appshot_hotkey_portal_safety_and_vision_tool_schemas(store, monkeypatch):
    cfg = config.load_config()
    assert cfg.appshot_hotkey == "ctrl+alt+s"
    monkeypatch.setenv("VANI_APPSHOT_HOTKEY", "ctrl+alt+w")
    assert config.load_config().appshot_hotkey == "ctrl+alt+w"
    c = conversation.Conversation("key", "m", "Kore", on_tool=lambda n, a: {})
    setup = c._setup()["setup"]
    decls = {t["name"]: t for t in setup["tools"][0]["functionDeclarations"]}
    assert {"screen_targets", "vision_click"} <= set(decls)
    assert set(decls["vision_click"]["parameters"]["required"]) == {"target", "user_words"}
    sys_txt = setup["systemInstruction"]["parts"][0]["text"]
    assert "screen_targets" in sys_txt and "vision_click" in sys_txt
    live.configure(command=lambda t: None)
    live.start(port=0)
    port = live._STATE["port"]
    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and data["portal"] == "portal-v22"
    assert data["safety"]["mode"] == "smart" and isinstance(data["safety"]["recent"], list)
    hk = data["settings"]["hotkeys"]
    assert hk["appshot"] == "ctrl+alt+w" and len(hk) == 7
    assert data["settings"]["hotkey_labels"]["appshot"] == "Share this window (Appshot)"
    safety_review.review("app_click", {"label": "Send email"}, confirm=lambda q: False)
    st, data, _ = _http(port, "/api/portal")
    assert data["safety"]["recent"][0]["decision"] == "deny" and data["safety"]["recent"][0]["tool"] == "app_click"
    assert data["safety"]["recent"][0]["label"] == "Send email"
    st, raw, _ = _http(port, "/")
    html = raw.decode("utf-8")
    assert "'appshot'" in html and "Safety review" in html
    # settings endpoint accepts the new hotkey and rejects duplicates against it
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"hotkeys": {"appshot": "ctrl+alt+x"}})
    assert st == 400  # duplicate of stop hotkey
    st, res, _ = _http(port, "/api/portal/settings", "POST", {"hotkeys": {"appshot": "ctrl+alt+j"}})
    assert st == 200 and res["settings"]["hotkeys"]["appshot"] == "ctrl+alt+j"
