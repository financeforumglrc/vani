"""0.18.3 polish: batched wellness persistence + shutdown flush, cheaper AutoModes process polling,
camera-game replay loop (stays open, speaks the final result once, restart resets scores)."""
from __future__ import annotations

import json
import os
import threading
from types import SimpleNamespace

import pytest

from vani import cameragame, modes, wellness


def test_wellness_batches_disk_writes_and_flushes_latest(env_sandbox, monkeypatch):
    wellness.reset_for_tests()
    saves = {"n": 0}
    real_write = wellness._write

    def counting_write(d):
        saves["n"] += 1
        real_write(d)

    monkeypatch.setattr(wellness, "_write", counting_write)
    monkeypatch.setenv("VANI_BREAK_MINUTES", "20")
    monkeypatch.setenv("VANI_WATER_MINUTES", "60")
    t0 = 1_900_000_000.0
    r = wellness.tick(now=t0, exe="Code.exe", seconds=5)
    assert r["events"] == [] and saves["n"] == 1  # first tick creates the file
    day = r["day"]
    for i in range(1, 5):
        wellness.tick(now=t0 + i * 5, exe="Code.exe", seconds=5)
    assert saves["n"] == 1  # 20 s more of ticks inside the 30 s window: no extra disk writes
    assert wellness.stats(day=day, now=t0 + 25)["seconds"] == 25
    saved = json.loads(wellness.FILE.read_text(encoding="utf-8"))
    assert saved["days"][day]["seconds"] == 5  # disk catches up at most every SAVE_EVERY (30 s)
    wellness.flush()
    assert saves["n"] == 2
    saved = json.loads(wellness.FILE.read_text(encoding="utf-8"))
    assert saved["days"][day]["seconds"] == 25  # shutdown flush keeps the last seconds
    # throttle window elapsed → automatic write
    wellness._CACHE["last_save"] -= wellness.SAVE_EVERY + 1
    wellness.tick(now=t0 + 30, exe="Code.exe", seconds=5)
    assert saves["n"] == 3
    assert json.loads(wellness.FILE.read_text(encoding="utf-8"))["days"][day]["seconds"] == 30
    # reminder events write immediately even inside the throttle window
    r = wellness.tick(now=t0 + 30 + 20 * 60, exe="Code.exe", seconds=5)
    assert r["events"] == ["break"] and saves["n"] == 4
    assert wellness.stats(day=day, now=t0 + 1230)["breaks"] == 1
    # pause / take_break persist immediately
    wellness.pause(True)
    assert saves["n"] == 5 and json.loads(wellness.FILE.read_text(encoding="utf-8"))["paused"] is True
    assert "Break shuru" in wellness.take_break()
    assert saves["n"] == 6
    # paused ticks don't accrue screen time
    before = wellness.stats(day=day, now=t0 + 1300)["seconds"]
    wellness.tick(now=t0 + 1300, exe="Code.exe", seconds=60)
    assert wellness.stats(day=day, now=t0 + 1300)["seconds"] == before


def test_automodes_scans_processes_every_fifth_poll_and_handles_errors(env_sandbox):
    modes.reset_for_tests()
    seen, stop = [], threading.Event()
    calls = {"fg": 0, "proc": 0}

    def fg():
        i = calls["fg"]
        calls["fg"] = i + 1
        if i >= 12:
            stop.set()
        return ("explorer.exe", "")

    def procs():
        calls["proc"] += 1
        if calls["proc"] == 2:
            raise OSError("process scan failed")
        return []

    am = modes.AutoModes(on_mode=lambda m, s: seen.append(m), stop_event=stop, interval=0.01,
                         foreground_fn=fg, processes_fn=procs, plugged_fn=lambda: True)
    am.run()
    # 13 polls (0..12): the process list is sampled on polls 0, 5 and 10 only; a failed scan is tolerated
    assert calls["fg"] == 13 and calls["proc"] == 3, calls
    assert seen == ["work"]


def test_camera_game_stays_open_replays_and_speaks_result_once(env_sandbox, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import cv2
    import numpy as np
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])

    class FakeCap:
        def __init__(self, *a, **k):
            self.released = False

        def isOpened(self):
            return True

        def read(self):
            return True, np.zeros((240, 320, 3), np.uint8)

        def release(self):
            self.released = True

    caps: list[FakeCap] = []

    def make_cap(*a, **k):
        c = FakeCap()
        caps.append(c)
        return c

    monkeypatch.setattr(cv2, "VideoCapture", make_cap)
    monkeypatch.setattr(cameragame, "classify_frame", lambda frame: {"gesture": "rock", "confidence": 0.95})
    clock = {"t": 10_000.0}
    monkeypatch.setattr(cameragame, "time", SimpleNamespace(time=lambda: clock["t"]))

    class AlwaysScissors(cameragame.RPSGame):
        def play_round(self, player, deep=None):
            return super().play_round(player, deep or "scissors")

    lines: list[str] = []
    w = cameragame.open_window(on_say=lines.append)
    w.mx.stop()  # drive the state machine deterministically with the fake clock
    w.game = AlwaysScissors(cameragame.ROUNDS, on_say=w._say)
    w.show()
    app.processEvents()
    assert w.cap is not None and w.state == "starting"
    assert not w.play_btn.isVisible() and not w.close_btn.isVisible()

    def step(t: float, n: int = 1):
        clock["t"] = t
        for _ in range(n):
            w._tick()

    # round 1: starting -> countdown -> capture (3 agreeing samples) -> reveal
    step(10_001.3)
    assert w.state == "countdown"
    step(10_004.3)
    assert w.state == "capture"
    step(10_004.4); step(10_004.5); step(10_004.6)
    assert len(w.samples) >= 3
    step(10_005.5)
    assert w.state == "reveal" and w.game.scores == {"you": 1, "deep": 0}
    assert not w.play_btn.isVisible() and not w.close_btn.isVisible()
    # round 2
    step(10_007.8)
    assert w.state == "countdown"
    step(10_010.3)
    assert w.state == "capture"
    step(10_010.4); step(10_010.5); step(10_010.6)
    step(10_011.5)
    assert w.state == "reveal" and w.game.scores == {"you": 2, "deep": 0}
    # round 3 (match point): capture ends -> reveal; reveal ends -> over, buttons shown, no auto close
    step(10_013.8)
    step(10_016.3)
    step(10_016.4); step(10_016.5); step(10_016.6)
    step(10_017.5)
    assert w.state == "reveal" and w.game.done and w.game.scores == {"you": 3, "deep": 0}
    step(10_019.8)
    app.processEvents()
    assert w.state == "over" and w.play_btn.isVisible() and w.close_btn.isVisible()
    result = w.game.result_text()
    assert w.status.text() == result
    assert sum(result in ln for ln in lines) == 1  # final result spoken exactly once (not repeated at game over)
    # the old 5 s auto-close is gone: still open a minute later
    step(clock["t"] + 60, n=5)
    app.processEvents()
    assert w.isVisible() and w.state == "over"
    # replay button path resets the game and hides the buttons
    w.restart()
    app.processEvents()
    assert w.state == "countdown" and w.game.scores == {"you": 0, "deep": 0} and not w.game.done
    assert not w.play_btn.isVisible() and not w.close_btn.isVisible()
    assert w.score.text().startswith("Aap 0")
    # R key at game over also replays
    w.state = "over"
    w.keyPressEvent(QKeyEvent(QEvent.KeyPress, Qt.Key_R, Qt.NoModifier))
    assert w.state == "countdown" and w.game.scores == {"you": 0, "deep": 0}
    w.close()
    app.processEvents()
    assert caps[0].released
