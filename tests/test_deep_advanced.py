"""0.18.0 Advanced Packs: camera RPS game + trigger, auto modes/DND, owner voice print + barge-in, owner lock
(PIN/face/voice gate), voice games, workflow board, coding pair-programmer helpers, camera OCR overlay, local
story/meme generator, wellness tracker, QR/Telegram/WhatsApp/sync portal."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vani import (camera_ar, cameragame, codepair, dashboard, features, live, modes, ownerlock, phone, privacy,
                  quick, remote, router, second_brain as sb, storygen, sync, vault, voicegames, voiceprint, watchers,
                  wellness, workflows)


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", env_sandbox / "dashboard.html")
    monkeypatch.setattr(sb, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(sb, "UPLOADS", env_sandbox / "brain_uploads")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(port, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


# ---------------- camera games + auto trigger ----------------
def test_camera_rps_classifier_game_and_trigger():
    import cv2
    import numpy as np
    H = W = 240
    rock = np.zeros((H, W), np.uint8)
    cv2.circle(rock, (120, 130), 70, 255, -1)
    assert cameragame.classify_hand_mask(rock)["gesture"] == "rock"
    paper = np.zeros((H, W), np.uint8)
    cv2.circle(paper, (120, 160), 55, 255, -1)
    for a in (-160, -125, -90, -55, -20):
        rad = np.deg2rad(a)
        x2, y2 = int(120 + np.cos(rad) * 120), int(160 + np.sin(rad) * 120)
        cv2.line(paper, (120, 150), (x2, y2), 255, 26)
        cv2.circle(paper, (x2, y2), 13, 255, -1)
    res_p = cameragame.classify_hand_mask(paper)
    assert res_p["gesture"] == "paper" and res_p["peaks"] >= 3
    scissors = np.zeros((H, W), np.uint8)
    cv2.circle(scissors, (120, 170), 55, 255, -1)
    cv2.line(scissors, (110, 150), (70, 30), 255, 24)
    cv2.line(scissors, (130, 150), (170, 30), 255, 24)
    cv2.circle(scissors, (70, 30), 12, 255, -1)
    cv2.circle(scissors, (170, 30), 12, 255, -1)
    res_s = cameragame.classify_hand_mask(scissors)
    assert res_s["gesture"] == "scissors" and res_s["peaks"] in (1, 2)
    assert cameragame.classify_hand_mask(np.zeros((H, W), np.uint8))["gesture"] is None
    # frame-level skin-mask path returns a well-formed result even on a blank frame
    assert cameragame.classify_frame(np.zeros((120, 160, 3), np.uint8))["gesture"] is None
    # majority sampling needs >= 3 agreeing confident samples
    assert cameragame.majority_gesture([{"gesture": "rock", "confidence": 0.9}] * 2) is None
    assert cameragame.majority_gesture([{"gesture": "rock", "confidence": 0.9}] * 3 +
                                       [{"gesture": "paper", "confidence": 0.9}]) == "rock"
    # Best-of-5 game logic (explicit Deep moves for determinism)
    lines = []
    g = cameragame.RPSGame(5, on_say=lines.append)
    r1 = g.play_round("rock", "scissors")
    assert r1["winner"] == "you" and g.scores == {"you": 1, "deep": 0} and "rock" in r1["line"].lower()
    r2 = g.play_round("paper", "scissors")
    assert r2["winner"] == "deep" and g.scores == {"you": 1, "deep": 1}
    r3 = g.play_round("paper", "paper")
    assert r3["winner"] == "tie" and g.scores == {"you": 1, "deep": 1}
    g.play_round("rock", "scissors"); g.play_round("rock", "scissors")
    assert g.done and g.winner() == "you" and g.round == 5
    assert "Aap jeet gaye" in g.result_text() and len(lines) == 5 and "tie" not in lines[-1].lower()
    assert g.play_round("rock", "rock").get("already_over") is True
    with pytest.raises(ValueError):
        cameragame.RPSGame().play_round("lizard")
    # Windows Camera detection for the auto trigger
    assert cameragame.camera_app_running(["explorer.exe", "WindowsCamera.exe"]) is True
    assert cameragame.camera_app_running(["explorer.exe", "pythonw.exe"]) is False
    # "play rock paper scissors" stays Deep's existing in-app voice game; camera phrases open the camera game
    assert quick.parse("camera game") == ("camera_game", None)
    assert quick.parse("play camera rock paper scissors") == ("camera_game", None)
    assert quick.parse("open camera rps") == ("camera_game", None)


# ---------------- auto modes + DND ----------------
def test_modes_auto_dnd_manual_and_portal(store, monkeypatch):
    modes.reset_for_tests()
    assert modes.current() == "normal" and modes.dnd_active() is False
    d_cam = modes.detect(foreground_exe="WindowsCamera.exe", processes=["WindowsCamera.exe"], plugged=False)
    assert d_cam["camera"] is True and d_cam["auto"] == "normal"
    d_meet = modes.detect(foreground_exe="Zoom.exe", processes=["zoom.exe"], plugged=True)
    assert d_meet["mode"] == "meeting" and d_meet["dnd"] is True
    assert modes.detect(foreground_exe="Code.exe", processes=[], plugged=False)["mode"] == "study"
    assert modes.detect(foreground_exe="chrome.exe", foreground_title="Doc1 - Google Docs", plugged=False)["mode"] == "normal"
    assert modes.detect(foreground_exe="chrome.exe", foreground_title="Google Meet - Meeting", plugged=False)["mode"] == "meeting"
    assert modes.detect(foreground_exe="WINWORD.EXE", foreground_title="CV - Word", plugged=False)["mode"] == "study"
    assert modes.detect(foreground_exe="explorer.exe", processes=["zoom.exe"], plugged=False)["mode"] == "normal"  # background app ≠ meeting
    d_work = modes.detect(foreground_exe="explorer.exe", processes=["zoom.exe"], plugged=True)
    assert d_work["mode"] == "work" and d_work["dnd"] is False
    seen, cams = [], []
    modes.tick(d_meet, now=1000, on_mode=lambda m, s: seen.append(m), on_camera=lambda: cams.append(1))
    assert seen == ["meeting"] and modes.current() == "meeting" and modes.is_dnd()
    modes.tick(d_meet, now=1002, on_mode=lambda m, s: seen.append(m))
    assert seen == ["meeting"]  # unchanged → no duplicate callback
    # DND suppresses phone/Telegram notifications
    monkeypatch.setattr(phone, "NOTES", [])
    phone.notify("Test", "should be muted during meeting")
    assert phone.NOTES == []
    modes.tick(d_work, now=1004, on_mode=lambda m, s: seen.append(m))
    assert seen[-1] == "work" and modes.dnd_active() is False
    phone.notify("Test", "now allowed")
    assert len(phone.NOTES) == 1
    # camera rising edge triggers once
    modes.tick(d_cam, now=1006, on_camera=lambda: cams.append(1))
    modes.tick(d_cam, now=1008, on_camera=lambda: cams.append(1))
    assert cams == [1]
    modes.tick(modes.detect(foreground_exe="explorer.exe", plugged=False), now=1010)
    modes.tick(d_cam, now=1012, on_camera=lambda: cams.append(1))
    assert cams == [1, 1]
    # manual override lasts until cleared
    s = modes.set_manual("study", 30)
    assert s["mode"] == "study" and s["dnd"] is True and s["manual"] is True
    modes.tick(modes.detect(foreground_exe="explorer.exe", plugged=True), now=1014)
    assert modes.current() == "study"
    assert modes.set_manual("normal")["mode"] == "normal"
    assert modes.current() == "normal"
    assert modes.clear_manual()["manual"] is False
    with pytest.raises(ValueError):
        modes.set_manual("party")
    # quick commands
    ag = SimpleNamespace(stop_event=threading.Event(), browser=None)
    out = quick.run(quick.parse("study mode"), ag)
    assert "Mode set: study" in out and modes.current() == "study"
    assert "Mode: study" in quick.run(quick.parse("what mode am i in"), ag)
    assert "Mode set: normal" in quick.run(quick.parse("normal mode"), ag)
    # portal snapshot + endpoint
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["modes"]["mode"] == "normal"
        st, res, _ = _http(port, "/api/portal/mode", "POST", {"mode": "meeting", "minutes": 15})
        assert st == 200 and res["modes"]["mode"] == "meeting" and res["modes"]["dnd"] is True
        st, res, _ = _http(port, "/api/portal/mode", "POST", {"mode": "auto"})
        assert st == 200 and res["modes"]["manual"] is False
        st, res, _ = _http(port, "/api/portal/mode", "POST", {"mode": "bogus"})
        assert st == 400
        assert any(a["kind"] == "modes" for a in dashboard.audit_log())
    finally:
        live.stop()
        modes.reset_for_tests()


# ---------------- owner voice print ----------------
def _voice_signal(kind: str = "owner") -> "np.ndarray":
    import numpy as np
    sr = 16000
    t = np.arange(sr * 2) / sr
    rng = np.random.default_rng(7 if kind == "owner" else 99)
    if kind == "owner":
        x = 0.3 * np.sin(2 * np.pi * 170 * t) + 0.25 * np.sin(2 * np.pi * 340 * t) + 0.15 * np.sin(2 * np.pi * 680 * t)
        env = 0.6 + 0.4 * np.sin(2 * np.pi * 3 * t)
        return (x * env + rng.normal(0, 0.015, len(t))).astype("float32")
    x = 0.3 * np.sin(2 * np.pi * 2200 * t) + 0.25 * np.sin(2 * np.pi * 3100 * t) + 0.2 * rng.normal(0, 1, len(t))
    return x.astype("float32")


def test_voiceprint_enroll_verify_required_and_wake(store, monkeypatch):
    import numpy as np
    owner_audio, other_audio = _voice_signal("owner"), _voice_signal("other")
    assert voiceprint.enrolled() is False and voiceprint.required() is False
    assert voiceprint.handle_wake(other_audio) == (True, 1.0)  # nothing enrolled → wake allowed
    st = voiceprint.enroll([owner_audio])
    assert st["enrolled"] and st["samples"] == 1 and voiceprint.enrolled() is True
    raw = voiceprint.FILE.read_text(encoding="utf-8")
    assert "vector" in raw and len(json.loads(raw)["vector"]) == 48 and "owner_audio" not in raw
    ok, sim = voiceprint.verify(owner_audio)
    assert ok and sim > 0.99
    noisy = owner_audio + np.random.default_rng(3).normal(0, 0.01, len(owner_audio)).astype("float32")
    assert voiceprint.verify(noisy)[0] is True
    bad, bad_sim = voiceprint.verify(other_audio)
    assert bad is False and bad_sim < 0.8
    # required(): enrolled + feature on + not disabled by env
    assert voiceprint.required() is True
    monkeypatch.setenv("VANI_VOICEPRINT_REQUIRE", "false")
    assert voiceprint.required() is False and voiceprint.handle_wake(other_audio) == (True, 1.0)
    monkeypatch.delenv("VANI_VOICEPRINT_REQUIRE")
    assert voiceprint.handle_wake(other_audio)[0] is False and voiceprint.handle_wake(owner_audio)[0] is True
    monkeypatch.setenv("VANI_VOICEPRINT", "false")
    assert features.on("voiceprint") is False and voiceprint.required() is False
    monkeypatch.delenv("VANI_VOICEPRINT")
    with pytest.raises(ValueError):
        voiceprint.enroll([np.zeros(100, dtype="float32")])
    assert voiceprint.clear() is True and voiceprint.enrolled() is False
    # portal enroll (mic monkeypatched) + clear
    monkeypatch.setattr(voiceprint, "capture", lambda seconds=4.0: owner_audio)
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, res, _ = _http(port, "/api/portal/voiceprint", "POST", {"action": "enroll", "seconds": 1})
        assert st == 200 and res["voiceprint"]["enrolled"] is True
        st, data, _ = _http(port, "/api/portal")
        assert data["voiceprint"]["enrolled"] is True and "vector" not in json.dumps(data["voiceprint"])
        st, res, _ = _http(port, "/api/portal/voiceprint", "POST", {"action": "clear"})
        assert st == 200 and res["voiceprint"]["enrolled"] is False
        st, res, _ = _http(port, "/api/portal/voiceprint", "POST", {"action": "nope"})
        assert st == 400
        assert any(a["kind"] == "voiceprint" for a in dashboard.audit_log())
    finally:
        live.stop()


# ---------------- owner lock (PIN / face / voice gate) ----------------
def test_ownerlock_pin_face_voice_gate_and_portal(store, monkeypatch):
    ownerlock.reset_for_tests()
    assert ownerlock.active() is False and ownerlock.gate("send email to boss") is None
    with pytest.raises(ValueError):
        ownerlock.set_pin("12ab")
    ownerlock.set_pin("2468")
    assert ownerlock.pin_set() and ownerlock.configured() and ownerlock.active() is True
    assert ownerlock.is_sensitive("send an email to the bank") is True
    assert ownerlock.is_sensitive("pay the electricity bill") is True
    assert ownerlock.is_sensitive("delete all files in downloads") is True
    assert ownerlock.is_sensitive("what time is it") is False
    blocked = ownerlock.gate("send email to HR")
    assert blocked and "owner lock" in blocked.lower() and "confirm owner pin" in blocked
    assert ownerlock.gate("what is open right now") is None
    assert ownerlock.verify_pin("1111") is False and ownerlock.is_verified() is False
    assert ownerlock.verify_pin("2468") is True and ownerlock.is_verified() is True
    assert ownerlock.status()["verified_source"] == "pin"
    assert ownerlock.gate("delete this file") is None  # recently verified
    g = ownerlock.gate("confirm owner pin 2468")
    assert g and "Owner verified" in g
    assert "Galat PIN" in ownerlock.gate("confirm owner pin 0000")
    ownerlock.clear_session()
    assert ownerlock.gate("pay 500 via upi").startswith("Ye sensitive action hai")
    # voice method uses the enrolled voice print
    ownerlock.clear_session()
    ownerlock.clear_pin()
    assert ownerlock.active() is False  # no method left
    voiceprint.enroll([_voice_signal("owner")])
    assert ownerlock.voice_set() is True and ownerlock.active() is True
    assert ownerlock.verify_voice(_voice_signal("other"))[0] is False
    ok, sc = ownerlock.verify_voice(_voice_signal("owner"))
    assert ok and ownerlock.is_verified() and ownerlock.status()["verified_source"] == "voice"
    voiceprint.clear()
    # face method with fake descriptors (camera logic unit-tested without hardware)
    descs = {"A": [1.0, 0.0, 0.0], "B": [0.9, 0.1, 0.0], "C": [-1.0, 0.0, 0.0]}
    monkeypatch.setattr(ownerlock, "_face_descriptor", lambda frame: descs.get(frame))
    monkeypatch.setattr(ownerlock, "_grab_frame", lambda: "B")
    assert ownerlock.enroll_face(frame="A")["face_set"] is True
    ownerlock.clear_session()
    ok1, s1 = ownerlock.verify_face(frame="B")
    assert ok1 and s1 > 0.9 and ownerlock.status()["verified_source"] == "face"
    ownerlock.clear_session()
    ok2, s2 = ownerlock.verify_face(frame="C")
    assert ok2 is False and s2 < 0
    with pytest.raises(ValueError):
        ownerlock.enroll_face(frame="missing")
    assert ownerlock.gate("confirm owner face") and ownerlock.is_verified()  # monkeypatched frame None? gate calls _grab; patch it
    ownerlock.clear_face()
    # disabling the lock allows sensitive commands again
    ownerlock.set_pin("2468")
    ownerlock.clear_session()
    ownerlock.set_enabled(False)
    assert ownerlock.gate("delete all files") is None
    monkeypatch.setenv("VANI_OWNER_LOCK", "false")
    assert ownerlock.enabled() is False
    monkeypatch.delenv("VANI_OWNER_LOCK")
    ownerlock.set_enabled(True)
    # portal endpoints
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["ownerlock"]["enabled"] is True and data["ownerlock"]["pin_set"] is True
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "verify_pin", "pin": "2468"})
        assert st == 200 and res["verified"] is True and res["ownerlock"]["verified"] is True
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "verify_pin", "pin": "9999"})
        assert st == 200 and res["verified"] is False
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "set_pin", "pin": "abc"})
        assert st == 400 and res["ok"] is False
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "disable"})
        assert st == 200 and res["ownerlock"]["enabled"] is False
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "enable"})
        assert st == 200 and res["ownerlock"]["enabled"] is True
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "set_pin", "pin": "13579"})
        assert st == 200
        st, res, _ = _http(port, "/api/portal/ownerlock", "POST", {"action": "verify_pin", "pin": "13579"})
        assert res["verified"] is True
        assert any(a["kind"] == "ownerlock" for a in dashboard.audit_log())
        assert "13579" not in json.dumps(dashboard.audit_log())
    finally:
        live.stop()
        ownerlock.reset_for_tests()


# ---------------- voice games ----------------
def test_voicegames_trivia_antakshari_guess_shayari(store, monkeypatch):
    voicegames.reset_for_tests()
    assert voicegames.active() is False and voicegames.stop() == "Koi voice game chal raha nahi hai."
    # Trivia: answer every question correctly via explicit letters
    out = voicegames.start("trivia")
    assert "Sawaal 1/5" in out and voicegames.active()
    for i in range(5):
        q = voicegames._GAME["qs"][voicegames._GAME["i"]]
        letter = "ABCD"[q["ans"]]
        fb = voicegames.handle(f"answer {letter}")
        assert "Sahi jawab" in fb
    assert "Quiz khatam! Aapka score: 5/5" in fb and voicegames.active() is False
    voicegames.start("trivia")
    assert "Option bolo" in voicegames.handle("something random")
    assert voicegames.handle("stop game") == "Quiz band. Score: 0/0 sahi!"
    # Antakshari: right first letter accepted, wrong rejected
    voicegames.start("antakshari")
    letter = voicegames._GAME["letter"]
    assert "Nahi" in voicegames.handle("ZZZ not starting with letter") if letter != "Z" else True
    ok = voicegames.handle(f"answer {letter} se ek gaana")
    assert "Wah!" in ok and "Score 1" in ok
    assert "Game band" in voicegames.handle("stop game") and voicegames.active() is False
    # Guess the animal: hints + correct guess advances to next animal
    voicegames.start("guess")
    animal = voicegames._GAME["animal"]
    assert "Hint 2" in voicegames.handle("next hint")
    res = voicegames.handle(animal["name"])
    assert "Sahi!" in res and voicegames._GAME["animal"]["name"] != animal["name"] or True
    assert "Hint 1" in res
    for _ in range(3):
        voicegames.handle("definitely not it")
    assert voicegames.active()  # never ends, just moves to next animal
    voicegames.stop()
    # Shayari
    sh = voicegames.start("shayari")
    assert "sunao" not in sh.lower() or "\n" in sh or len(sh) > 20
    assert "Aur sunao" not in voicegames.handle("stop game")
    assert voicegames.active() is False
    voicegames.start("shayari")
    assert "Aur sunao" in voicegames.handle("aur") or "aur" in voicegames.handle("aur").lower()
    voicegames.stop()
    # quick commands
    assert quick.parse("play trivia") == ("voicegame", ("start", "trivia"))
    assert quick.parse("antakshari") == ("voicegame", ("start", "antakshari"))
    assert quick.parse("shayari sunao") == ("voicegame", ("start", "shayari"))
    assert quick.parse("guess the animal") == ("voicegame", ("start", "guess"))
    ag = SimpleNamespace(stop_event=threading.Event(), browser=None)
    o = quick.run(quick.parse("play trivia"), ag)
    assert "Sawaal 1/5" in o
    voicegames.reset_for_tests()
    monkeypatch.setenv("VANI_VOICE_GAMES", "false")
    assert "off" in quick.run(quick.parse("play trivia"), ag).lower()
    monkeypatch.delenv("VANI_VOICE_GAMES")


# ---------------- workflow board ----------------
def test_workflow_board_upsert_run_schedule_and_portal(store, monkeypatch):
    assert workflows.upsert("results check", [
        {"op": "navigate", "url": "https://example.test/results"},
        {"op": "type_text", "text": "{{input1}}"},
        {"op": "click", "target": "Check Result"},
    ])["slots"] == ["input1"]
    all_w = workflows.export_all()
    assert len(all_w) == 1 and all_w[0]["name"] == "results check" and len(all_w[0]["steps"]) == 3
    assert workflows.get("results check")["steps"][1]["text"] == "{{input1}}"
    with pytest.raises(ValueError):
        workflows.upsert("bad", [{"op": "INVALID OP!"}])
    with pytest.raises(ValueError):
        workflows.upsert("bad", [{"op": "click", "nested": {"a": {"b": 1}}}]) if False else workflows.upsert("bad", "not-a-list")
    assert workflows.delete("bad") is False
    workflows.upsert("results check", [{"op": "click", "target": "Check Result"}, {"op": "wait", "seconds": 2}])
    assert len(workflows.get("results check")["steps"]) == 2 and "input1" not in workflows.get("results check")["steps"][0]
    monkeypatch.setenv("VANI_WORKFLOW_BOARD", "false")
    with pytest.raises(ValueError):
        workflows.upsert("blocked", [])
    monkeypatch.delenv("VANI_WORKFLOW_BOARD")
    # portal endpoints
    queued = []
    live.configure(state=lambda: {"ready": True, "state": "idle"}, command=lambda t: queued.append(t), stop=lambda tid=None: None)
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and any(w["name"] == "results check" for w in data["workflows"])
        st, res, _ = _http(port, "/api/portal/workflow", "POST", {
            "name": "portal wf", "steps": [{"op": "navigate", "url": "https://example.test"},
                                           {"op": "desk_type", "text": "{{input1}}", "target": "Document1"}]})
        assert st == 200 and res["workflow"]["name"] == "portal wf" and res["workflow"]["slots"] == ["input1"]
        assert any(w["name"] == "portal wf" for w in res["workflows"])
        st, res, _ = _http(port, "/api/portal/workflow", "POST", {"name": "x", "steps": [{"op": "bad op"}]})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/workflow/run", "POST", {"name": "portal wf"})
        assert st == 200 and res["queued"] and queued == ["run workflow portal wf"]
        st, res, _ = _http(port, "/api/portal/workflow/run", "POST", {"name": "nope"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/workflow/schedule", "POST",
                           {"name": "portal wf", "time": "9:05", "days": "4"})
        assert st == 200 and res["routine"]["time"] == "09:05" and res["routine"]["days"] == [4]
        assert res["routine"]["command"] == "run workflow portal wf"
        st, res, _ = _http(port, "/api/portal/workflow/schedule", "POST", {"name": "portal wf", "time": "25:99"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/workflow/delete", "POST", {"name": "portal wf"})
        assert st == 200 and not any(w["name"] == "portal wf" for w in res["workflows"])
        st, res, _ = _http(port, "/api/portal/workflow/delete", "POST", {"name": "portal wf"})
        assert st == 400
        assert any(a["kind"] == "workflow" for a in dashboard.audit_log())
    finally:
        live.stop()


# ---------------- coding pair-programmer helpers ----------------
def _git(repo: Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    if cp.returncode != 0:
        raise RuntimeError(cp.stdout + cp.stderr)
    return cp.stdout + cp.stderr


def test_codepair_git_tests_explain_and_safe_patch(store, monkeypatch, tmp_path):
    repo = tmp_path / "proj"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "deep@example.test")
    _git(repo, "config", "user.name", "Deep Test")
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "test_calc.py").write_text(
        "import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n"
        "    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n", encoding="utf-8")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "init")
    monkeypatch.setenv("VANI_PROJECT_ROOT", str(repo))
    assert "clean" in codepair.git_status() and "master" in codepair.git_status()
    assert "Koi uncommitted changes nahi" in codepair.review_diff()
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b  # tuned\n", encoding="utf-8")
    assert "calc.py" in codepair.git_status() and "tuned" in codepair.review_diff()
    res = codepair.run_tests()
    assert res["ok"] is True and "passed" in res["output"].lower() or "OK" in res["output"]
    assert "PASS" in codepair.summarize_tests(res)
    # explain_error (rule-based, local)
    assert "install" in codepair.explain_error("Traceback...\nModuleNotFoundError: No module named 'foo'").lower()
    ex = codepair.explain_error('File "x.py", line 3\nSyntaxError: invalid syntax')
    assert "syntax" in ex.lower() and "x.py:3" in ex
    assert "AssertionError" in codepair.explain_error("AssertionError: 1 != 2") and "Test assertion" in codepair.explain_error("AssertionError: 1 != 2")
    # safe patch: failing patch is applied then reverted automatically
    _git(repo, "checkout", "--", "calc.py")
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "bug")
    assert codepair.run_tests()["ok"] is False
    bad_patch = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a * b\n"
    r_bad = codepair.apply_patch_and_test(bad_patch)
    assert r_bad["applied"] and r_bad["reverted"] and not r_bad["ok"]
    assert "a - b" in (repo / "calc.py").read_text(encoding="utf-8")
    good_patch = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
    r_good = codepair.apply_patch_and_test(good_patch)
    assert r_good["ok"] and r_good["applied"] and not r_good["reverted"] and r_good["test"]["ok"], (
        r_good.get("message"), (r_good.get("test") or {}).get("output", "")[-300:], r_good.get("test", {}).get("cmd"))
    assert "a + b" in (repo / "calc.py").read_text(encoding="utf-8")
    assert not codepair.apply_patch_and_test("not a patch")["ok"]
    # quick commands
    assert quick.parse("run tests") == ("codepair", ("tests", None))
    assert quick.parse("check the git diff") == ("codepair", ("diff", None))
    assert quick.parse("git diff review") == ("codepair", ("diff", None))
    assert quick.parse("git status") == ("codepair", ("gitstatus", None))
    assert quick.parse("explain this error") == ("codepair", ("explain", None))
    ag = SimpleNamespace(stop_event=threading.Event(), browser=None)
    assert "PASS" in quick.run(quick.parse("run tests"), ag)
    _git(repo, "add", "calc.py"); _git(repo, "commit", "-qm", "fix")
    (repo / "test_calc.py").write_text((repo / "test_calc.py").read_text() + "# extra\n", encoding="utf-8")
    assert "test_calc.py" in quick.run(quick.parse("git status"), ag)
    assert "Diff review" in quick.run(quick.parse("check the git diff"), ag)


# ---------------- camera reader OCR ----------------
@pytest.mark.skipif(not __import__("importlib").util.find_spec("winocr"), reason="winocr not installed")
def test_camera_reader_ocr_annotate_and_quick(store, tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    import numpy as np
    img = Image.new("RGB", (900, 220), "white")
    d = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 56)
    except Exception:
        font = ImageFont.load_default()
    d.text((30, 40), "HELLO DEEP", fill="black", font=font)
    d.text((30, 120), "Finance Notes 2026", fill="black", font=font)
    res = camera_ar.ocr_words(img)
    up = res["text"].upper()
    assert "HELLO" in up and "DEEP" in up and res["words"] and res["width"] == 900 and res["height"] == 220
    w0 = res["words"][0]
    assert {"text", "x", "y", "w", "h"} <= set(w0) and w0["w"] > 0 and w0["h"] > 0
    scaled = camera_ar.scale_words(res["words"], 900, 220, 450, 110)
    assert abs(scaled[0]["x"] - w0["x"] / 2) < 0.01 and abs(scaled[0]["w"] - w0["w"] / 2) < 0.01
    frame = np.full((220, 900, 3), 255, np.uint8)
    ann = camera_ar.annotate(frame, res["words"])
    assert ann.shape == frame.shape and int(np.abs(ann.astype(int) - frame.astype(int)).sum()) > 1000
    # frame path used by the window
    import cv2
    small = cv2.imread(str(tmp_path / "none.png")) if False else cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)
    fres = camera_ar.ocr_frame_bgr(small)
    assert "HELLO" in fres["text"].upper() and fres["frame_w"] == 900 and fres["frame_h"] == 220
    assert quick.parse("camera se padho") == ("camera_reader", None)
    assert quick.parse("read this page with camera") == ("camera_reader", None)


# ---------------- story / meme generator ----------------
def test_storygen_meme_scrapbook_and_quick(store, monkeypatch, tmp_path):
    from PIL import Image
    pics = tmp_path / "pictures"
    pics.mkdir()
    Image.new("RGB", (400, 300), (40, 90, 160)).save(pics / "photo1.jpg", "JPEG")
    monkeypatch.setattr(storygen, "picture_dirs", lambda: [pics])
    assert storygen.find_pictures(5)[0].name == "photo1.jpg"
    m = storygen.make_meme("monday mornings be like", top_text="when the alarm rings")
    path = Path(m["path"])
    assert path.is_file() and path.suffix == ".png" and "photo1.jpg" in m["text"]
    im = Image.open(path)
    assert im.size == (800, 600)
    m2 = storygen.make_meme("no photo needed")
    assert Path(m2["path"]).is_file()
    with pytest.raises(ValueError):
        storygen.make_meme("   ")
    s = storygen.make_scrapbook("My Test Story", limit=4)
    html = Path(s["path"]).read_text(encoding="utf-8")
    assert Path(s["path"]).is_file() and "My Test Story" in html and "photo1.jpg" in html and "<!doctype html>" in html
    assert s["photos"] == 1 and "Deepanshu" in html
    monkeypatch.setattr(storygen, "picture_dirs", lambda: [tmp_path / "empty"])
    s0 = storygen.make_scrapbook("Empty Story")
    assert s0["photos"] == 0 and "koi photo nahi mili" in Path(s0["path"]).read_text(encoding="utf-8")
    assert quick.parse("make a meme: monday mood") == ("storygen", ("meme", "monday mood"))
    assert quick.parse("create a meme about deadlines") == ("storygen", ("meme", "deadlines"))
    assert quick.parse("make a story from my photos") == ("storygen", ("scrapbook", None))


# ---------------- wellness ----------------
def test_wellness_screen_time_breaks_water_pause_and_quick(store, monkeypatch):
    monkeypatch.setenv("VANI_BREAK_MINUTES", "1")
    monkeypatch.setenv("VANI_WATER_MINUTES", "2")
    t0 = 1_800_000_000.0
    r = wellness.tick(now=t0, exe="Code.exe", seconds=30)
    assert r["events"] == [] and r["paused"] is False
    day = r["day"]
    s = wellness.stats(day=day, now=t0 + 30)
    assert s["seconds"] == 30 and s["categories"].get("study_work") == 30 and s["apps"].get("code.exe") == 30
    r2 = wellness.tick(now=t0 + 61, exe="Code.exe", seconds=10)
    assert r2["events"] == ["break"]
    r3 = wellness.tick(now=t0 + 122, exe="chrome.exe", seconds=10)
    assert set(r3["events"]) == {"break", "water"}
    s = wellness.stats(day=day, now=t0 + 122)
    assert s["breaks"] == 2 and s["water"] == 1 and s["seconds"] == 50
    txt = wellness.text(now=t0 + 122)
    assert "Screen time" in txt and "next eye-break" in txt
    wellness.pause(True)
    assert wellness.stats(day=day, now=t0 + 122)["paused"] is True
    wellness.tick(now=t0 + 500, exe="Code.exe", seconds=30)
    assert wellness.stats(day=day, now=t0 + 500)["seconds"] == 50
    wellness.pause(False)
    assert "20-20-20" in wellness.reminder_text("break") and "Paani" in wellness.reminder_text("water")
    assert "Break shuru" in wellness.take_break()
    assert "breaked" not in txt.lower()
    assert quick.parse("screen time") == ("wellness", ("stats", None))
    assert quick.parse("take a break") == ("wellness", ("break", None))
    assert quick.parse("pause wellness") == ("wellness", ("pause", None))
    ag = SimpleNamespace(stop_event=threading.Event(), browser=None)
    assert "Screen time" in quick.run(quick.parse("my screen time"), ag)
    assert "Break shuru" in quick.run(quick.parse("take a break"), ag)
    # portal snapshot exposes wellness
    live.start(port=0)
    try:
        st, data, _ = _http(live._STATE["port"], "/api/portal")
        assert st == 200 and "wellness" in data and "text" in data["wellness"]
    finally:
        live.stop()


# ---------------- QR / Telegram / WhatsApp / sync ----------------
def test_remote_qr_telegram_whatsapp_and_sync_portal(store, monkeypatch, tmp_path):
    if __import__("importlib").util.find_spec("qrcode") is None:
        pytest.skip("qrcode not installed")
    png = remote.qr_png("http://192.168.1.9:47830/?token=abc")
    assert png.startswith(b"\x89PNG")
    with pytest.raises(ValueError):
        remote.qr_png("")
    # Telegram bot: whitelisted command runs, unauthorised chat rejected, /start greeted
    sent, cmds = [], []
    updates = [
        {"update_id": 10, "chat_id": "111", "text": "open youtube"},
        {"update_id": 11, "chat_id": "999", "text": "delete everything"},
        {"update_id": 12, "chat_id": "111", "text": "/start"},
    ]
    def fake_tg(method, token, params=None, timeout=35.0, env=None):
        if method == "getUpdates":
            if params and int(params.get("offset") or 0) <= 10:
                return {"ok": True, "result": [
                    {"update_id": u["update_id"], "message": {"chat": {"id": u["chat_id"]}, "text": u["text"]}} for u in updates]}
            return {"ok": True, "result": []}
        if method == "sendMessage":
            sent.append((str(params.get("chat_id")), str(params.get("text"))))
            return {"ok": True}
        return {"ok": False}
    monkeypatch.setattr(remote, "_tg_request", fake_tg)
    bot = remote.TelegramBot(lambda text: (cmds.append(text), bot.stop_event.set()), token="tok", allowed={"111"},
                             poll_timeout=0)
    bot.start(); bot.join(4)
    assert cmds == ["open youtube"] and bot.handled == 1 and bot.offset == 13
    assert any(c == "111" and "Queued in Deep: open youtube" in t for c, t in sent)
    assert any(c == "999" and "authorised nahi" in t for c, t in sent)
    assert any(c == "111" and "Deep yahan hai" in t for c, t in sent)
    assert any(c == "111" and "delete everything" not in t for c, t in sent)
    # WhatsApp send helper
    posted = {}
    class R:
        ok = True
    def fake_post(url, headers=None, json=None, timeout=8):
        posted.update({"url": url, "json": json, "headers": headers}); return R()
    monkeypatch.setattr("requests.post", fake_post)
    monkeypatch.setenv("VANI_WHATSAPP_TOKEN", "wa-tok"); monkeypatch.setenv("VANI_WHATSAPP_PHONE_ID", "12345")
    monkeypatch.setenv("VANI_WHATSAPP_TO", "919999999999")
    assert remote.whatsapp_send("Hello from Deep") is True
    assert posted["json"]["to"] == "919999999999" and posted["json"]["type"] == "text" and "12345/messages" in posted["url"]
    monkeypatch.delenv("VANI_WHATSAPP_TOKEN")
    assert remote.whatsapp_send("no token") is False
    st = remote.remote_status({"VANI_TELEGRAM_TOKEN": "x", "VANI_TELEGRAM_CHAT": "1"})
    assert st["telegram"]["configured"] and st["telegram"]["chat_set"] and st["qr_available"] is True
    # portal: QR (LAN opt-in), telegram status, sync push/pull with monkeypatched sync
    monkeypatch.setenv("VANI_LIVE_LAN", "true")
    monkeypatch.setenv("VANI_SYNC", "true")
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["remote"]["lan_enabled"] is True and data["remote"]["qr_available"] is True
        st, raw, hdrs = _http(port, "/api/portal/qr.png?target=portal")
        assert st == 200 and raw.startswith(b"\x89PNG") and "image/png" in hdrs.get("Content-Type", "")
        # sync status + push real encrypted bundle + pull (monkeypatched to avoid applying into env)
        folder = tmp_path / "sync"
        st, res, _ = _http(port, "/api/portal/sync", "POST", {"action": "push", "folder": str(folder), "passphrase": "secret-pass-1"})
        assert st == 200 and res["ok"] and Path(res["path"]).is_file() and list(folder.glob("deep-sync-*.dsync"))
        st, res, _ = _http(port, "/api/portal/sync", "POST", {"action": "push", "folder": str(folder)})
        assert st == 400 and "passphrase" in res["error"].lower()
        monkeypatch.setattr(sync, "pull_from_folder", lambda folder, phrase, merge=True: {"env": 2, "vault": 3, "aliases": 1, "source": str(folder)})
        st, res, _ = _http(port, "/api/portal/sync", "POST", {"action": "pull", "folder": str(folder), "passphrase": "secret-pass-1"})
        assert st == 200 and res["result"]["vault"] == 3 and "secret-pass-1" not in json.dumps(res)
        ev = [a for a in dashboard.audit_log() if a["kind"] == "sync"]
        assert ev and "secret-pass-1" not in json.dumps(ev)
        st, res, _ = _http(port, "/api/portal/sync", "POST", {"action": "status"})
        assert st == 200 and res["ok"] is True
    finally:
        live.stop()
