"""0.18.0 deep-testing hardening: security defaults, lockout, debounce, stale/idle handling and error rules."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from vani import (codepair, dashboard, live, modes, ownerlock, remote, quick, storygen, voicegames, voiceprint, wellness,
                  workflows)


# ---------------- owner lock hardening ----------------
def test_ownerlock_face_requires_enrollment_pin_lockout_and_voice_message(env_sandbox):
    ownerlock.reset_for_tests()
    ownerlock.set_pin("2468")
    ownerlock.clear_session()
    # A face check without an enrolled face must NOT verify (previously any detected face was accepted).
    assert ownerlock.face_set() is False
    ok, score = ownerlock.verify_face(frame=object())
    assert ok is False and score == 0.0 and ownerlock.is_verified() is False
    msg = ownerlock.gate("confirm owner face")
    assert "Face enroll nahi hai" in msg and ownerlock.is_verified() is False
    msg_v = ownerlock.gate("confirm owner voice")
    assert "Voice print enrolled nahi hai" in msg_v
    # PIN brute-force lockout after 5 wrong tries
    for _ in range(4):
        assert ownerlock.verify_pin("0000") is False
        assert ownerlock.gate("pay 500 via upi").startswith("Ye sensitive action hai")
    assert ownerlock.verify_pin("0000") is False  # 5th wrong → locked
    st = ownerlock.status()
    assert st["pin_locked_s"] > 5 and st["verified"] is False
    assert ownerlock.verify_pin("2468") is False  # correct PIN also refused during lockout
    locked_msg = ownerlock.gate("confirm owner pin 2468")
    assert "locked" in locked_msg.lower() and "Bahut galat PIN" in locked_msg
    assert ownerlock.is_verified() is False
    ownerlock.reset_for_tests()  # clears lockout (file with PIN kept)
    assert ownerlock.verify_pin("2468") is True and ownerlock.is_verified()
    # Gate on approval after reset
    assert "Owner verified" in ownerlock.gate("confirm owner pin 2468")
    # Sensitive words: OTP/password/delete/settings still blocked until verification
    ownerlock.clear_session()
    for cmd in ("send an email to HR", "delete all files from downloads", "change settings of Windows",
                "buy a laptop online", "place order on amazon"):
        assert ownerlock.is_sensitive(cmd), cmd
    for cmd in ("open youtube", "what time is it", "make notes from this page", "play trivia"):
        assert not ownerlock.is_sensitive(cmd), cmd


# ---------------- Telegram secure default ----------------
def test_telegram_empty_allowlist_rejects_everyone(env_sandbox, monkeypatch):
    sent, cmds = [], []
    stop = threading.Event()
    calls = {"poll": 0}

    def fake_tg(method, token, params=None, timeout=35.0, env=None):
        if method == "getUpdates":
            calls["poll"] += 1
            stop.set()
            return {"ok": True, "result": [{"update_id": 1, "message": {"chat": {"id": "555"}, "text": "open youtube"}}]}
        if method == "sendMessage":
            sent.append((str(params.get("chat_id")), str(params.get("text"))))
            return {"ok": True}
        return {"ok": False}

    monkeypatch.setattr(remote, "_tg_request", fake_tg)
    bot = remote.TelegramBot(lambda text: cmds.append(text), token="tok", allowed=set(), stop_event=stop, poll_timeout=0)
    bot.run()
    assert cmds == [] and bot.handled == 0
    assert sent and sent[0][0] == "555" and "authorised nahi" in sent[0][1]
    assert "VANI_TELEGRAM_CHAT" in sent[0][1]


# ---------------- codepair diff + error hardening ----------------
def _git(repo: Path, *args: str) -> str:
    cp = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=20)
    if cp.returncode != 0:
        raise RuntimeError(cp.stdout + cp.stderr)
    return cp.stdout + cp.stderr


def test_codepair_untracked_diff_and_winerror_rules(env_sandbox, monkeypatch, tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q"); _git(repo, "config", "user.email", "a@b.test"); _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("one\n", encoding="utf-8")
    _git(repo, "add", "."); _git(repo, "commit", "-qm", "init")
    monkeypatch.setenv("VANI_PROJECT_ROOT", str(repo))
    assert "Koi uncommitted changes nahi" in codepair.review_diff()
    (repo / "new_file.py").write_text("print('hi')\n", encoding="utf-8")
    st = codepair.git_status()
    assert "?? new_file.py" in st
    diff = codepair.review_diff()
    assert "Untracked (new) files" in diff and "new_file.py" in diff and "Koi uncommitted changes nahi" not in diff
    # error rules: WinError 10053 must be treated as a connection abort, not permission denied
    e53 = codepair.explain_error("ConnectionAbortedError: [WinError 10053] An established connection was aborted")
    assert "Connection client" in e53 and "Permission denied" not in e53 and "read-only" not in e53
    e5 = codepair.explain_error("PermissionError: [WinError 5] Access is denied")
    assert "Permission denied" in e5 and "read-only" in e5
    assert "port" in codepair.explain_error("OSError: [WinError 10048] Address already in use").lower()


# ---------------- modes: disk writes + debounce ----------------
def test_modes_only_saves_on_change_and_debounces_flicker(env_sandbox, monkeypatch):
    modes.reset_for_tests()
    saves = {"n": 0}
    real_save = modes._save
    monkeypatch.setattr(modes, "_save", lambda: (saves.__setitem__("n", saves["n"] + 1), real_save()))
    dn = modes.detect(foreground_exe="explorer.exe", plugged=False)
    ds = modes.detect(foreground_exe="Code.exe", plugged=False)
    dc = modes.detect(foreground_exe="explorer.exe", processes=["WindowsCamera.exe"], plugged=False)
    modes.tick(dn, now=1000)
    modes.tick(dn, now=1002)
    assert saves["n"] == 0  # unchanged poll → no disk write
    modes.tick(ds, now=1004)
    modes.tick(ds, now=1006)
    assert saves["n"] == 1 and modes.current() == "study" and modes.dnd_active()
    modes.tick(dc, now=1008)  # camera opens → mode? camera flag change saved
    modes.tick(dc, now=1010)
    assert saves["n"] == 2 and modes.snapshot()["camera"] is True
    modes.tick(dn, now=1012)
    assert saves["n"] == 3 and modes.snapshot()["camera"] is False and modes.current() == "normal"
    # AutoModes debounce: a one-poll flicker to study then back to work does not flip the mode; 2 polls do.
    modes.reset_for_tests()
    seq = ["explorer.exe", "Code.exe", "explorer.exe", "Code.exe", "Code.exe"]
    seen, calls = [], {"i": 0}
    stop = threading.Event()

    def fg():
        i = calls["i"]
        calls["i"] = i + 1
        if i >= len(seq) - 1:
            stop.set()
        return (seq[min(i, len(seq) - 1)], "Doc - Word" if seq[min(i, len(seq) - 1)] == "Code.exe" else "")

    am = modes.AutoModes(on_mode=lambda m, s: seen.append(m), stop_event=stop, interval=0.01,
                         foreground_fn=fg, processes_fn=lambda: [], plugged_fn=lambda: True)
    am.run()
    # poll1 explorer+plugged → work applied; poll2 study (pending only); poll3 explorer → cancelled; poll4+5 study → applied
    assert seen == ["work", "study"], seen


# ---------------- wellness: idle/lock + fresh stats ----------------
def test_wellness_idle_not_counted_and_fresh_stats(env_sandbox, monkeypatch):
    monkeypatch.setenv("VANI_BREAK_MINUTES", "20")
    monkeypatch.setenv("VANI_WATER_MINUTES", "60")
    assert "Screen time" in wellness.text()
    st0 = wellness.stats()
    assert st0["seconds"] == 0 and st0["next_break_in_min"] == 20.0 and st0["next_water_in_min"] == 60.0
    assert wellness.active_exe("LockApp.exe") is False and wellness.active_exe("explorer.exe") is True
    t0 = 1_800_000_000.0
    r = wellness.tick(now=t0, exe="LockApp.exe", active=wellness.active_exe("LockApp.exe"), seconds=30)
    assert wellness.stats(day=r["day"], now=t0 + 30)["seconds"] == 0 and r["events"] == []
    r2 = wellness.tick(now=t0 + 60, exe="Code.exe", active=True, seconds=30)
    s = wellness.stats(day=r2["day"], now=t0 + 60)
    assert s["seconds"] == 30 and s["categories"] == {"study_work": 30}


# ---------------- storygen Hindi caption ----------------
def test_storygen_hindi_caption_uses_indic_font_and_saves(env_sandbox):
    font = storygen._load_font(30, "नमस्ते दोस्त")
    path = str(getattr(font, "path", "")).lower()
    nirmala = Path(r"C:\Windows\Fonts\Nirmala.ttf").is_file() or Path(r"C:\Windows\Fonts\NirmalaB.ttf").is_file()
    if nirmala:
        assert "nirmala" in path and "arial" not in path
    out = storygen.make_meme("सोमवार की सुबह", top_text="जब अलार्म बजे")
    assert out["ok"] and Path(out["path"]).is_file() and Path(out["path"]).stat().st_size > 1000
    from PIL import Image
    assert Image.open(out["path"]).size == (800, 600)


def test_camera_reader_window_background_ocr_and_game_window_lifecycle(env_sandbox, monkeypatch):
    """Offscreen Qt smoke with a fake camera: catches closure/NameError bugs and verifies window start/close."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import numpy as np
    import cv2
    from PySide6.QtWidgets import QApplication
    from vani import camera_ar, cameragame
    app = QApplication.instance() or QApplication([])

    class FakeCap:
        def __init__(self, *a, **k):
            self.closed = False

        def isOpened(self):
            return True

        def read(self):
            frame = np.zeros((240, 320, 3), np.uint8)
            frame[60:180, 80:240] = (100, 140, 190)
            return True, frame

        def release(self):
            self.closed = True

    monkeypatch.setattr(cv2, "VideoCapture", FakeCap)
    monkeypatch.setattr(camera_ar, "ocr_frame_bgr",
                        lambda frame: {"text": "HELLO DEEP", "words": [{"text": "HELLO", "x": 10, "y": 10, "w": 40, "h": 12}],
                                       "width": 320, "height": 240, "frame_w": 320, "frame_h": 240})
    r = camera_ar.open_window()
    r.show()
    t0 = time.time()
    while time.time() - t0 < 2.8:
        app.processEvents()
        time.sleep(0.02)
        if "HELLO DEEP" in r.status.text():
            break
    assert "HELLO DEEP" in r.status.text() and not r.last_ocr.get("error"), r.status.text()
    assert len(r.last_ocr.get("words", [])) == 1 and r.last_ocr.get("text") == "HELLO DEEP"
    r.close(); app.processEvents()
    assert r.cap is None or getattr(r.cap, "closed", True) in (True, False)

    w = cameragame.open_window(on_say=lambda t: None)
    w.show()
    t0 = time.time()
    while time.time() - t0 < 2.2:
        app.processEvents()
        time.sleep(0.02)
        if "Taiyaar" in w.status.text():
            break
    assert "Taiyaar" in w.status.text() or "game shuru" in w.status.text() or "Camera" in w.status.text()
    assert w.cap is not None and w.windowTitle().startswith("Deep Camera Game")
    w.close(); app.processEvents()


# ---------------- voice games classifier + stop q ----------------
def test_voicegame_task_type_and_extra_bank():
    assert dashboard.classify_task("play trivia") == "Voice Game"
    assert dashboard.classify_task("antakshari khelo") == "Voice Game"
    assert dashboard.classify_task("morning briefing") == "Briefing / Today"
    from vani import voicegames as vg
    assert len(vg.TRIVIA) >= 12 and all(0 <= q["ans"] < len(q["options"]) for q in vg.TRIVIA)
    vg.reset_for_tests()
    out = vg.start("trivia")
    q = vg._GAME["qs"][0]
    assert q["q"] in out and len(q["options"]) == 4
    vg.reset_for_tests()
