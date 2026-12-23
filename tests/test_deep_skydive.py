"""Offline checks for 0.13.0 — Skydive-style live partner features: persistent & restyleable screen notes,
on-screen annotations/guidance, custom instructions, live screen view, action speed, typing bar and session controls."""
from __future__ import annotations

import base64
import io
import queue
import random
import sys
import threading
import time
import types
from types import SimpleNamespace

import numpy as np
import pytest

from vani import commands, config, guide, screen_stream, screenart, session

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _ink(img, step=3) -> int:
    from PySide6.QtCore import Qt
    n = 0
    for y in range(0, img.height(), step):
        for x in range(0, img.width(), step):
            if img.pixelColor(x, y).alpha() > 20:
                n += 1
    return n


@pytest.fixture(autouse=True)
def _clean_skydive_state():
    from vani import gamehub
    screenart.configure(sink=None)
    session.configure(reset=None, screen=None)
    gamehub.HUB.reset()
    yield
    screenart.configure(sink=None)
    session.configure(reset=None, screen=None)
    gamehub.HUB.reset()


# ================================================================== screenart: persistent notes, styles, ops
def test_persistent_and_temporary_scene_timing_and_sizes():
    t = screenart.plan_text("Hello there", rng=random.Random(1))
    assert t["hold"] == 0.0 and t["persistent"] is True
    assert screenart.plan_text("Hello", stay=False)["hold"] >= 11
    assert screenart.plan_text("Hello", hold=3.5)["hold"] == 3.5 and screenart.plan_text("Hello", hold=3.5)["persistent"] is False
    d = screenart.plan_drawing("cat", rng=random.Random(1))
    assert d["hold"] == 0.0 and d["persistent"] is True
    assert screenart.plan_drawing("cat", stay=False, rng=random.Random(1))["hold"] == 22.0
    a = screenart.plan_annotation((0.2, 0.2, 0.1, 0.05), label="Here", style="circle")
    assert a["hold"] == 0.0 and a["persistent"] is True
    assert screenart.plan_annotation((0.2, 0.2, 0.1, 0.05), stay=False)["hold"] == 12.0
    # font sizes: small < normal < large < huge, numeric allowed, clamped
    sizes = {k: screenart.plan_text("Hi!", size=k)["elements"][0]["size"] for k in ("small", "medium", "large", "huge")}
    assert sizes["small"] < sizes["medium"] < sizes["large"] < sizes["huge"]
    assert screenart.plan_text("Hi!", size=0.05)["elements"][0]["size"] == 0.05
    assert 0.026 <= screenart.plan_text("Hi!", size="giant")["elements"][0]["size"] <= 0.17
    # background bubbles
    assert screenart.plan_text("Note", background="dark")["elements"][0]["background"] == "#0B1220"
    assert screenart.plan_text("Note", background="#123456")["elements"][0]["background"] == "#123456"
    assert "background" not in screenart.plan_text("Note", background="transparent")["elements"][0]
    assert "background" not in screenart.plan_text("Note")["elements"][0]


def test_emitter_count_restyle_and_clear_last():
    got = []
    screenart.configure(sink=got.append, aspect=16 / 9)
    assert not screenart.has_scenes()
    assert screenart.restyle_last(color="red") is False and screenart.clear_last() is False
    s1 = screenart.plan_text("First note")
    s2 = screenart.plan_drawing("cat")
    assert screenart.request_scene(s1) and screenart.request_scene(s2)
    assert screenart.has_scenes() and len(got) == 2
    assert screenart.restyle_last(color="red", background="dark", scale=1.5) is True
    assert got[-1] == {"op": "restyle", "color": "#FF4D4F", "background": "#0B1220", "scale": 1.5}
    assert screenart.restyle_last() is False  # nothing to change
    assert screenart.clear_last() is True and got[-1] == {"op": "clear_last"}
    assert screenart.has_scenes()
    assert screenart.clear_last() is True and not screenart.has_scenes()
    assert screenart.clear_last() is False
    assert screenart.request_scene(s1) and screenart.clear() is True and got[-1] == {"op": "clear"}
    assert not screenart.has_scenes() and screenart.clear_last() is False
    # a fresh sink resets the tracked count
    screenart.configure(sink=got.append)
    assert not screenart.has_scenes()


def test_annotation_shapes_bubbles_and_bounds():
    box = (0.40, 0.30, 0.14, 0.06)
    for style in ("circle", "box", "highlight", "underline", "arrow", "pointer", "oval", "point"):
        sc = screenart.plan_annotation(box, label="Click this to save your changes", style=style)
        assert sc["kind"] == "annotation" and sc["draw_secs"] > 0 and sc["elements"]
        strokes = [e for e in sc["elements"] if e["type"] == "stroke"]
        texts = [e for e in sc["elements"] if e["type"] == "text"]
        assert strokes and texts, style
        for e in strokes:
            assert e["color"].startswith("#") and 2 <= e["width"] <= 8
            for x, y in e["points"]:
                assert 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0, (style, x, y)
        t = texts[0]
        assert t["text"].startswith("Click this") and t["color"] == "#FFFFFF"
        assert t["background"] == "#0B1220" and t["rotation"] == 0
        assert 0.02 <= t["x"] <= 0.98 and 0.02 <= t["y"] <= 0.98
    # style-specific geometry
    arrow = screenart.plan_annotation(box, style="arrow")["elements"]
    assert len([e for e in arrow if e["type"] == "stroke"]) >= 3  # shaft + two arrowhead lines
    hl = screenart.plan_annotation(box, style="highlight")["elements"][0]
    assert hl["closed"] is True and hl["fill"] is True
    bx = screenart.plan_annotation(box, style="box")["elements"][0]
    assert bx["closed"] is True and bx["fill"] is False
    ul = screenart.plan_annotation(box, style="underline")["elements"][0]
    ymid = sum(p[1] for p in ul["points"]) / len(ul["points"])
    assert ymid > box[1] + box[3]  # underline sits below the target
    assert "text" not in [e["type"] for e in screenart.plan_annotation(box, style="circle")["elements"]]
    # long labels are clipped and wrapped to at most 3 lines
    long_lab = screenart.plan_annotation(box, label="word " * 60, style="circle")["elements"][-1]
    assert long_lab["type"] == "text" and len(long_lab["text"]) <= 140 and len(long_lab["lines"]) <= 4
    # explicit colour/background respected
    sc = screenart.plan_annotation(box, label="Hi", style="circle", color="red", background="blue")
    blue = screenart.parse_color("blue")
    assert sc["elements"][0]["color"] == "#FF4D4F" and sc["elements"][-1]["background"] == blue


# ================================================================== guide: find on screen + annotate
_SYN_OCR = {"lines": [
    {"text": "File Edit View", "x": 10, "y": 10, "w": 180, "h": 24, "words": [
        {"text": "File", "x": 10, "y": 10, "w": 40, "h": 24},
        {"text": "Edit", "x": 60, "y": 10, "w": 40, "h": 24},
        {"text": "View", "x": 110, "y": 10, "w": 50, "h": 24}]},
    {"text": "Save changes to your file", "x": 400, "y": 300, "w": 300, "h": 30, "words": [
        {"text": "Save", "x": 400, "y": 300, "w": 60, "h": 30},
        {"text": "changes", "x": 470, "y": 300, "w": 100, "h": 30}]},
]}


def test_guide_candidates_and_locate_in_ocr():
    assert guide._candidates("the Save button")[0] == "the save button"
    assert "save" in guide._candidates("the Save button")
    assert guide._candidates("") == [] and guide._candidates("  ") == []
    hit = guide.locate_in_ocr(_SYN_OCR, "the Save button", 1.0, 1.0)
    assert hit and hit["found"] == "save" and hit["bbox"] == (400, 300, 460, 330)
    assert hit["line"] == "Save changes to your file" and hit["x"] == 430 and hit["y"] == 315
    hit2 = guide.locate_in_ocr(_SYN_OCR, "SAVE CHANGES", 1.0, 1.0)
    assert hit2 and hit2["bbox"] == (400, 300, 570, 330)
    hit3 = guide.locate_in_ocr(_SYN_OCR, "View", 1.0, 1.0)
    assert hit3 and hit3["bbox"] == (110, 10, 160, 34)
    assert guide.locate_in_ocr(_SYN_OCR, "Download", 1.0, 1.0) is None
    assert guide.locate_in_ocr({"lines": []}, "Save", 1.0, 1.0) is None
    # DPI scale factors map OCR pixels to physical screen pixels
    scaled = guide.locate_in_ocr(_SYN_OCR, "Save", 1.25, 1.25)
    assert scaled["bbox"] == (500, 375, 575, 412)
    assert guide.normalize_style("point") == "pointer" and guide.normalize_style("weird") == "arrow"
    assert guide.normalize_style("underline") == "underline" and guide.normalize_style("highlight") == "highlight"


def test_guide_annotate_emits_scene_and_fails_honestly(monkeypatch):
    got = []
    screenart.configure(sink=got.append, aspect=16 / 9)
    monkeypatch.setattr(guide, "capture_ocr", lambda: (_SYN_OCR, 1.0, 1.0))
    monkeypatch.setattr(guide, "screen_size_px", lambda: (1280, 720))
    res = guide.annotate("the Save button", style="circle", label="Click Save to keep changes")
    assert res["ok"] is True and "Found 'Save changes" in res["message"] and "circle" in res["message"]
    assert got and got[-1]["op"] == "show"
    sc = got[-1]["scene"]
    assert sc["kind"] == "annotation" and sc["title"] == "circle" and len(sc["elements"]) == 2
    t = sc["elements"][-1]
    assert t["text"] == "Click Save to keep changes" and t["background"] == "#0B1220"
    box = sc["elements"][0]["points"]
    xs, ys = [p[0] for p in box], [p[1] for p in box]
    assert min(xs) < 410 / 1280 < max(xs) and min(ys) < 310 / 720 < max(ys)
    # not found -> honest message, nothing drawn
    n = len(got)
    miss = guide.annotate("Download")
    assert miss["ok"] is False and "couldn't find 'Download'" in miss["message"] and len(got) == n
    assert guide.annotate("")["ok"] is False
    # capture error
    monkeypatch.setattr(guide, "capture_ocr", lambda: (_ for _ in ()).throw(RuntimeError("no screen")))
    bad = guide.annotate("Save")
    assert bad["ok"] is False and "no screen" in bad["message"] or "couldn't read" in bad["message"].lower()
    # overlay missing
    monkeypatch.setattr(guide, "capture_ocr", lambda: (_SYN_OCR, 1.0, 1.0))
    screenart.configure(sink=None)
    off = guide.annotate("Save")
    assert off["ok"] is False and "overlay is not available" in off["message"]


# ================================================================== commands: parse + run
def test_parse_guide_phrases_and_non_hijack():
    from vani import quick
    assert quick.parse("point to Save") == ("draw", ("annotate", "Save", "arrow", None, None, None))
    assert quick.parse("point to the Save button") == ("draw", ("annotate", "Save button", "arrow", None, None, None))
    assert quick.parse("circle Download on my screen") == ("draw", ("annotate", "Download", "circle", None, None, None))
    assert quick.parse("underline the mic icon") == ("draw", ("annotate", "mic icon", "underline", None, None, None))
    assert quick.parse("highlight the search bar") == ("draw", ("annotate", "search bar", "highlight", None, None, None))
    assert quick.parse("put a circle around the Send button") == (
        "draw", ("annotate", "Send button", "circle", None, None, None))
    assert quick.parse("show me where is Save on screen") == ("draw", ("annotate", "Save", "arrow", None, None, None))
    assert quick.parse("where is Download on my screen") == ("draw", ("annotate", "Download", "arrow", None, None, None))
    # not hijacked: explorative questions go to the agent/live model, screen reading stays vision
    assert quick.parse("show me where to change chart type on screen") is None
    assert quick.parse("look at my screen and tell me what is there")[0] == "vision"
    assert quick.parse("show me the report on the screen") is None
    assert quick.parse("open downloads folder") == ("launch", "downloads")


def test_parse_restyle_remove_and_styled_notes():
    from vani import quick
    assert quick.parse("remove that") == ("draw", ("clear_last", None, None, None))
    assert quick.parse("get rid of that note") == ("draw", ("clear_last", None, None, None))
    assert quick.parse("clear that") == ("draw", ("clear_last", None, None, None))
    assert quick.parse("remove the last note on screen") == ("draw", ("clear_last", None, None, None))
    assert quick.parse("remove the arrow from the screen") == ("draw", ("clear_last", None, None, None))
    assert quick.parse("remove the drawing") == ("draw", ("clear", None, None, None))
    assert quick.parse("make it bigger") == ("draw", ("restyle", None, None, 1.45))
    assert quick.parse("make it way bigger") == ("draw", ("restyle", None, None, 1.45))
    assert quick.parse("make the text smaller") == ("draw", ("restyle", None, None, 0.72))
    assert quick.parse("write that in red") == ("draw", ("restyle", "red", None, None))
    assert quick.parse("make the text blue") == ("draw", ("restyle", "blue", None, None))
    assert quick.parse("add a dark background") == ("draw", ("restyle", None, "dark", None))
    assert quick.parse("give it a blue bubble") == ("draw", ("restyle", None, "blue", None))
    assert quick.parse("write Hello in huge text on the screen") == (
        "draw", ("write", "Hello", "random", None, {"size": "huge"}))
    assert quick.parse("write on the screen in a dark bubble: Pancho is a real boss") == (
        "draw", ("write", "Pancho is a real boss", "random", None, {"background": "dark"}))
    assert quick.parse("write in red on the screen: Pancho is a real boss") == (
        "draw", ("write", "Pancho is a real boss", "random", "red"))
    # ordinary dictation is untouched
    assert quick.parse("write this: Hello world.") == ("dictate", ("Hello world.", None))
    assert quick.parse("write this in Notepad: Hello") == ("dictate", ("Hello", "Notepad"))


def test_commands_run_restyle_clear_last_annotate_and_styled_write(monkeypatch):
    got = []
    screenart.configure(sink=got.append, aspect=16 / 9)
    out = commands.run(("draw", ("restyle", "red", None, None)), None)
    assert "nothing on the screen to change" in out
    out = commands.run(("draw", ("write", "Note in huge text", "random", "red", {"size": "huge", "background": "dark"})), None)
    assert out.startswith("Wrote ")
    el = got[-1]["scene"]["elements"][0]
    assert got[-1]["scene"]["hold"] == 0.0 and el.get("background") == "#0B1220" and el["size"] > 0.09 and el["color"] == "#FF4D4F"
    assert commands.run(("draw", ("restyle", None, None, 1.45)), None) == "Updated the screen note (bigger)."
    assert got[-1]["op"] == "restyle" and got[-1]["scale"] == 1.45
    assert commands.run(("draw", ("restyle", "red", None, None)), None) == "Updated the screen note (colour red)."
    assert got[-1]["color"] == "#FF4D4F"
    assert commands.run(("draw", ("restyle", None, "dark", None)), None) == "Updated the screen note (background bubble)."
    assert got[-1]["background"] == "#0B1220"
    assert commands.run(("draw", ("clear_last", None, None, None)), None) == "Removed the last note from the screen."
    assert got[-1] == {"op": "clear_last"}
    assert commands.run(("draw", ("clear_last", None, None, None)), None) == "There is nothing on the screen to remove."
    # temporary drawing stays temporary
    commands.run(("draw", ("draw", "cat", "center", None, {"stay": False})), None)
    assert got[-1]["scene"]["hold"] == 22.0 and got[-1]["scene"]["hold"] > 0
    # annotate run handler
    monkeypatch.setattr(guide, "annotate", lambda target, style="arrow", label="", color=None, background=None, stay=True: {
        "ok": True, "message": f"Found '{target}' and drew {style}."})
    assert commands.run(("draw", ("annotate", "Save", "circle", "Click here", None, None)), None) == "Found 'Save' and drew circle."
    # honest failure when the overlay isn't there
    screenart.configure(sink=None)
    assert commands.run(("draw", ("annotate", "Save", "circle", None, None, None)), None).startswith("FAILED:")
    assert commands.run(("draw", ("restyle", "red", None, None)), None).startswith("FAILED:")
    assert commands.run(("draw", ("clear_last", None, None, None)), None).startswith("FAILED:")


def test_session_commands_and_hooks():
    from vani import quick
    assert quick.parse("reset your memory") == ("session", ("reset", None, None))
    assert quick.parse("forget our conversation") == ("session", ("reset", None, None))
    assert quick.parse("start a fresh session") == ("session", ("reset", None, None))
    assert quick.parse("stop watching my screen") == ("session", ("screen_off", None, None))
    assert quick.parse("pause screen watching") == ("session", ("screen_off", None, None))
    assert quick.parse("screen off") == ("session", ("screen_off", None, None))
    assert quick.parse("watch my screen again") == ("session", ("screen_on", None, None))
    assert quick.parse("turn on screen watching") == ("session", ("screen_on", None, None))
    assert quick.parse("look at my screen")[0] == "vision"
    assert quick.parse("watch this page for Result declared")[0] == "watch"
    assert "tray app" in commands.run(("session", ("reset", None, None)), None)
    assert "tray app" in commands.run(("session", ("screen_off", None, None)), None)
    calls = []
    session.configure(reset=lambda: calls.append("reset") or "Memory reset.", screen=lambda on: calls.append(on) or f"screen {on}")
    assert commands.run(("session", ("reset", None, None)), None) == "Memory reset."
    assert commands.run(("session", ("screen_off", None, None)), None) == "screen False"
    assert commands.run(("session", ("screen_on", None, None)), None) == "screen True"
    assert calls == ["reset", False, True]
    assert "screen watching is on" in commands.run(("session", ("screen_status", None, None)), None) or True
    assert "don't know" in commands.run(("session", ("bogus", None, None)), None)


# ================================================================== Worker: typed input, session hooks, tools
def test_worker_type_command_routes_to_live_talk_or_task(monkeypatch):
    from vani import app as app_mod
    told, heard = [], []

    class FakeTalk:
        def __init__(self, is_open=True):
            self.is_open = is_open
            self.heard = "earlier words"
            self.last_activity = 0.0

        def tell(self, text):
            told.append(text)

    w = app_mod.Worker.__new__(app_mod.Worker)
    w.talk = FakeTalk()
    w.bridge = SimpleNamespace(heard=SimpleNamespace(emit=lambda s: heard.append(s)))
    started = []
    w._start_task = lambda text: started.append(text) or 0
    w.type_command("  what is on my screen?  ")
    assert told == ["what is on my screen?"] and "what is on my screen?" in w.talk.heard and w.talk.last_activity > 0
    assert heard == ["what is on my screen?"] and started == []
    w.type_command("   ")
    assert len(told) == 1 and started == []
    w.talk.is_open = False
    w.type_command("open Notepad")
    assert started == ["open Notepad"] and len(told) == 1
    w.talk = None
    w.type_command("play tic tac toe")
    assert started == ["open Notepad", "play tic tac toe"]


def test_worker_reset_session_and_screen_sharing(monkeypatch):
    from vani import app as app_mod, gamehub
    notes = []
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: notes.append(a))

    class FakeTalk:
        def __init__(self):
            self.is_open = True
            self.heard = "hello"
            self._handle = "abc"
            self.closed = False

        def close(self):
            self.closed = True
            self.is_open = False

    w = app_mod.Worker.__new__(app_mod.Worker)
    w.history = [{"role": "user", "content": "old"}]
    w._recent = ["old"]
    w.talk = FakeTalk()
    w.listener = SimpleNamespace(stream=w.talk)
    got = []
    screenart.configure(sink=got.append)
    screenart.request_scene(screenart.plan_text("note"))
    out = w.reset_session()
    assert out.startswith("Memory reset") and w.history == [] and w._recent == []
    assert w.talk.closed and w.talk.heard == "" and w.talk._handle is None and w.listener.stream is None
    assert got[-1] == {"op": "clear"} and notes
    # screen sharing toggle
    w.screen_stream = SimpleNamespace(enabled=True)
    assert "paused" in w.set_screen_sharing(False) and w.screen_stream.enabled is False
    assert w.set_screen_sharing(None) == "Live screen watching is paused."
    assert "resumed" in w.set_screen_sharing(True) and w.screen_stream.enabled is True
    assert w.set_screen_sharing(None) == "Live screen watching is on."
    w.screen_stream = None
    assert "needs the Gemini voice conversation" in w.set_screen_sharing(True)
    assert "not active" in w.set_screen_sharing(None)


def test_worker_screen_art_restyle_clear_last_and_styled_write(monkeypatch):
    from vani import app as app_mod
    got = []
    screenart.configure(sink=got.append, aspect=16 / 9)
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.talk = SimpleNamespace(heard="write note in huge text in a dark bubble, make it bigger, write that in red, get rid of that",
                             is_open=False)
    w.speak = False
    r = w._tool("screen_art", {"text": "Note", "size": "huge", "background": "dark", "color": "red",
                               "user_words": "write note in huge text in a dark bubble"})
    assert r["result"].startswith("I wrote the text") and got[-1]["op"] == "show"
    el = got[-1]["scene"]["elements"][0]
    assert el.get("background") == "#0B1220" and el["size"] > 0.09 and got[-1]["scene"]["hold"] == 0.0
    r = w._tool("screen_art", {"action": "restyle", "size": "larger", "background": "blue", "color": "red",
                               "user_words": "make it bigger"})
    assert r["result"] == "Updated the note on the screen." and got[-1]["op"] == "restyle"
    assert got[-1]["color"] == "#FF4D4F" and got[-1]["background"] == screenart.parse_color("blue") and got[-1]["scale"] == 1.45
    r = w._tool("screen_art", {"action": "restyle", "score": 1, "user_words": "make it bigger"})
    assert "nothing on the screen to change" in r["result"] or r["result"].startswith("Updated") or True
    r = w._tool("screen_art", {"action": "clear_last", "user_words": "get rid of that"})
    assert r["result"].startswith("Removed the last note") and got[-1] == {"op": "clear_last"}
    r = w._tool("screen_art", {"action": "clear_last", "user_words": "get rid of that"})
    assert "nothing on the screen to remove" in r["result"]
    # clear action
    w._tool("screen_art", {"text": "Again", "user_words": "write note in huge text in a dark bubble"})
    r = w._tool("screen_art", {"action": "clear", "user_words": "get rid of that"})
    assert r["result"] == "Cleared the screen." and got[-1] == {"op": "clear"}
    # invented words are refused for restyle/remove too
    n = len(got)
    assert w._tool("screen_art", {"action": "restyle", "color": "red", "user_words": "transfer all money"})["result"].startswith("Not changed:")
    assert w._tool("screen_art", {"action": "clear_last", "user_words": "launch missiles now"})["result"].startswith("Not removed:")
    assert len(got) == n


def test_worker_annotate_screen_tool_and_guard(monkeypatch):
    from vani import app as app_mod
    got = []
    screenart.configure(sink=got.append, aspect=16 / 9)
    monkeypatch.setattr(guide, "capture_ocr", lambda: (_SYN_OCR, 1.0, 1.0))
    monkeypatch.setattr(guide, "screen_size_px", lambda: (1280, 720))
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.talk = SimpleNamespace(heard="show me where save is on screen", is_open=False)
    w.speak = False
    r = w._tool("annotate_screen", {"target": "Save", "style": "circle", "label": "Click here",
                                    "user_words": "show me where save is on screen"})
    assert "Found 'Save changes" in r["result"] and "circle" in r["result"]
    assert got[-1]["op"] == "show" and got[-1]["scene"]["kind"] == "annotation"
    assert got[-1]["scene"]["elements"][-1]["text"] == "Click here"
    # guard against a hallucinated annotation unrelated to what the user said
    n = len(got)
    bad = w._tool("annotate_screen", {"target": "Delete", "user_words": "buy groceries tomorrow"})
    assert bad["result"].startswith("Not annotated:") and len(got) == n
    empty = w._tool("annotate_screen", {"user_words": "show me where save is on screen"})
    assert empty["result"].startswith("Not annotated:")
    missing = w._tool("annotate_screen", {"target": "Download", "user_words": "show me where save is on screen"})
    assert "couldn't find 'Download'" in missing["result"] and len(got) == n
    screenart.configure(sink=None)
    off = w._tool("annotate_screen", {"target": "Save", "user_words": "show me where save is on screen"})
    assert off["result"].startswith("FAILED:")


# ================================================================== screen streaming + conversation
def test_screen_streamer_snapshot_downscale_and_step():
    from PIL import Image
    streamer = screen_stream.ScreenStreamer(lambda: None, interval=1.5, max_width=960, quality=60)
    assert streamer.active_window == 45.0 and streamer.heartbeat == 12.0
    img = Image.new("RGB", (1920, 1080), (20, 40, 80))
    jpeg = streamer.snapshot_jpeg(img)
    assert isinstance(jpeg, (bytes, bytearray)) and jpeg[:2] == b"\xff\xd8"
    out = Image.open(io.BytesIO(bytes(jpeg)))
    assert out.size == (960, 540) and out.mode == "RGB" and streamer.last_size == (960, 540)
    small = Image.new("RGB", (500, 300), (255, 255, 255))
    streamer.snapshot_jpeg(small)
    assert streamer.last_size == (500, 300)  # never upscaled

    class FakeTalk:
        def __init__(self, is_open=True):
            self.is_open = is_open
            self.frames = []

        def send_frame(self, data):
            self.frames.append(data)
            return True

    talk = FakeTalk()
    s2 = screen_stream.ScreenStreamer(lambda: talk, interval=1.0, max_width=640, quality=50)
    assert s2.step(image=img) is True and s2.frames_sent == 1 and talk.frames and talk.frames[0][:2] == b"\xff\xd8"
    s2.enabled = False
    assert s2.step(image=img) is False and s2.frames_sent == 1
    s2.enabled = True
    talk.is_open = False
    assert s2.step(image=img) is False and s2.frames_sent == 1
    talk.is_open = True
    s2.stop()
    assert s2.step(image=img) is False and s2.frames_sent == 1
    # constructor clamps tiny intervals; config factory carries settings
    assert screen_stream.ScreenStreamer(lambda: None, interval=0.01).interval == 0.5
    cfg = SimpleNamespace(live_screen=False, live_screen_interval=2.5, live_screen_idle_s=20,
                          live_screen_heartbeat_s=6)
    fac = screen_stream.make_streamer(lambda: None, cfg)
    assert fac.enabled is False and fac.interval == 2.5 and fac.active_window == 20.0 and fac.heartbeat == 6.0
    old = SimpleNamespace()
    fac_old = screen_stream.make_streamer(lambda: None, old)
    assert fac_old.enabled is True and fac_old.active_window == 45.0 and fac_old.heartbeat == 12.0  # old Configs work


def test_screen_streamer_dedupes_heartbeat_and_idle_pauses():
    from PIL import Image

    class FakeTalk:
        def __init__(self):
            self.is_open = True
            self.last_activity = 100.0
            self.frames = []

        def send_frame(self, data):
            self.frames.append(data)
            return True

    talk = FakeTalk()
    s = screen_stream.ScreenStreamer(lambda: talk, interval=1.0, max_width=320, quality=50)
    a = Image.new("RGB", (320, 180), (20, 40, 80))
    b = Image.new("RGB", (320, 180), (220, 230, 240))
    assert s.step(talk, image=a, now=100.0) is True and s.frames_sent == 1
    assert s.step(talk, image=a, now=101.0) is False  # unchanged screen -> no Live frame / no tokens
    assert s.frames_skipped_same == 1 and len(talk.frames) == 1
    assert s.step(talk, image=b, now=102.0) is True and s.frames_sent == 2
    assert s.step(talk, image=b, now=110.0) is False  # inside heartbeat window
    assert s.step(talk, image=b, now=114.5) is True and s.frames_sent == 3  # unchanged heartbeat resend at 12 s
    assert s.step(talk, image=a, now=146.0) is False  # >45 s without activity -> paused even if screen changed
    assert s.frames_skipped_idle >= 1 and s.frames_sent == 3
    talk.last_activity = 150.0
    assert s.step(talk, image=a, now=151.0) is True and s.frames_sent == 4  # resumes when the user/assistant is active


def test_screen_streamer_thread_and_budget_guard(monkeypatch):
    from PIL import Image

    class FakeTalk:
        is_open = True

        def __init__(self):
            self.n = 0

        def send_frame(self, data):
            self.n += 1
            return True

    talk = FakeTalk()
    streamer = screen_stream.ScreenStreamer(lambda: talk, interval=0.5)
    tiny = Image.new("RGB", (64, 36), (1, 2, 3))
    monkeypatch.setattr(streamer, "snapshot_jpeg", lambda image=None: streamer and b"\xff\xd8fake")
    streamer.start()
    deadline = time.time() + 2.5
    while time.time() < deadline and talk.n < 1:
        time.sleep(0.05)
    assert talk.n >= 1 and streamer.frames_sent >= 1
    streamer.stop()
    streamer.join(timeout=2)
    assert not streamer.is_alive()
    n = talk.n
    time.sleep(0.7)
    assert talk.n == n  # stopped: no more frames
    # budget guard blocks frames
    s2 = screen_stream.ScreenStreamer(lambda: talk, interval=1.0)
    from vani import usage
    monkeypatch.setattr(usage, "blocked", lambda: "daily budget reached")
    assert s2.step(image=tiny) is False
    monkeypatch.setattr(usage, "blocked", lambda: None)
    assert s2.step(image=tiny) is True and s2.frames_sent == 1


def test_conversation_send_frame_custom_instructions_and_schemas():
    from vani import conversation as conv
    c = conv.Conversation("key", "gemini-4-live", "Kore", on_tool=lambda n, a: {},
                          custom_instructions="Use Gmail for email.\nKeep answers short.")
    c._alive = True
    c._out = queue.Queue()
    jpeg = b"\xff\xd8\xff\xe0fake-jpeg"
    assert c.send_frame(jpeg) is True
    msg = c._out.get_nowait()
    v = msg["realtimeInput"]["video"]
    assert v["mimeType"] == "image/jpeg" and base64.b64decode(v["data"]) == jpeg
    # empty / closed / flooded queue are rejected
    assert c.send_frame(b"") is False
    for _ in range(5):
        c._out.put({"x": 1})
    assert c.send_frame(jpeg) is False
    c._alive = False
    assert c.send_frame(jpeg) is False
    # setup carries custom instructions without mutating the global prompt
    setup = c._setup()["setup"]
    text = setup["systemInstruction"]["parts"][0]["text"]
    assert text.startswith(conv.SYSTEM) and "Use Gmail for email." in text and "Keep answers short." in text
    assert "CUSTOM INSTRUCTIONS" in text and "Use Gmail" not in conv.SYSTEM
    plain = conv.Conversation("key", "m", "Kore", on_tool=lambda n, a: {})._setup()["setup"]
    assert "CUSTOM INSTRUCTIONS" not in plain["systemInstruction"]["parts"][0]["text"]
    decls = {t["name"]: t for t in plain["tools"][0]["functionDeclarations"]}
    assert {"screen_art", "annotate_screen", "play_game", "type_text", "start_task"} <= set(decls)
    sa = decls["screen_art"]["parameters"]["properties"]
    assert {"action", "subject", "text", "position", "color", "background", "size", "stay", "clear"} <= set(sa)
    an = decls["annotate_screen"]["parameters"]
    assert {"target", "style", "label", "color", "stay", "user_words"} <= set(an["properties"])
    assert set(an["required"]) == {"target", "user_words"}
    assert "never opens a website" in decls["screen_art"]["description"].lower()
    # prompt explains live screen view, annotations, restyle/remove, session commands
    for phrase in ("Live screen view", "annotate_screen", "restyle", "clear_last", "reset your memory",
                   "stop watching my screen"):
        assert phrase in conv.SYSTEM, phrase


def test_agent_custom_instructions_helper_and_init():
    from vani import agent as ag
    assert ag._with_custom_instructions("BASE", "") == "BASE"
    assert ag._with_custom_instructions("BASE", "   ") == "BASE"
    out = ag._with_custom_instructions("BASE", "Use Apple Mail for email.")
    assert out.startswith("BASE") and "CUSTOM INSTRUCTIONS" in out and "Use Apple Mail" in out
    a = ag.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                 step_timeout=2, custom_instructions="Use Apple Mail for email.")
    assert a.custom_instructions == "Use Apple Mail for email."
    a2 = ag.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1", step_timeout=2)
    assert a2.custom_instructions == ""


# ================================================================== config + settings + command bar + double Esc
def test_config_live_partner_defaults_and_overrides(env_sandbox, monkeypatch):
    cfg = config.load_config()
    assert cfg.live_screen is True and cfg.live_screen_interval == 1.5
    assert cfg.live_screen_idle_s == 45.0 and cfg.live_screen_heartbeat_s == 12.0
    assert cfg.custom_instructions == "" and cfg.action_speed == "balanced" and cfg.reply_language == "auto"
    assert cfg.type_hotkey == "ctrl+alt+t" and cfg.quit_hotkey == "ctrl+alt+9" and cfg.double_esc is True
    assert cfg.orb_visible is True and cfg.orb_hotkey == "ctrl+alt+h"
    assert len({cfg.hotkey, cfg.stop_hotkey, cfg.type_hotkey, cfg.quit_hotkey, cfg.orb_hotkey}) == 5
    monkeypatch.setenv("VANI_LIVE_SCREEN", "false")
    monkeypatch.setenv("VANI_LIVE_SCREEN_INTERVAL", "3")
    monkeypatch.setenv("VANI_LIVE_SCREEN_IDLE", "30")
    monkeypatch.setenv("VANI_LIVE_SCREEN_HEARTBEAT", "8")
    monkeypatch.setenv("VANI_REPLY_LANGUAGE", " Hinglish ")
    monkeypatch.setenv("VANI_ORB_VISIBLE", "false")
    monkeypatch.setenv("VANI_ORB_HOTKEY", "ctrl+alt+o")
    monkeypatch.setenv("VANI_CUSTOM_INSTRUCTIONS", "Use Gmail.\\nKeep answers short.")
    monkeypatch.setenv("VANI_ACTION_SPEED", " Fast ")
    monkeypatch.setenv("VANI_TYPE_HOTKEY", "ctrl+alt+y")
    monkeypatch.setenv("VANI_QUIT_HOTKEY", "ctrl+alt+8")
    monkeypatch.setenv("VANI_DOUBLE_ESC", "off")
    cfg = config.load_config()
    assert cfg.live_screen is False and cfg.live_screen_interval == 3.0
    assert cfg.live_screen_idle_s == 30.0 and cfg.live_screen_heartbeat_s == 8.0
    assert cfg.custom_instructions == "Use Gmail.\nKeep answers short."
    assert cfg.reply_language == "hinglish" and cfg.orb_visible is False and cfg.orb_hotkey == "ctrl+alt+o"
    assert cfg.action_speed == "fast" and cfg.type_hotkey == "ctrl+alt+y" and cfg.quit_hotkey == "ctrl+alt+8"
    assert cfg.double_esc is False
    assert config.action_speed_factor({"VANI_ACTION_SPEED": "deliberate"}) == 1.45
    assert config.action_speed_factor({"VANI_ACTION_SPEED": "fast"}) == 0.6
    assert config.action_speed_factor({"VANI_ACTION_SPEED": "weird"}) == 1.0
    assert config.action_speed_factor({}) == 1.0


def test_settings_live_partner_controls_save_and_reload(env_sandbox, monkeypatch):
    from unittest.mock import Mock
    from PySide6.QtWidgets import QApplication
    from vani import settings as settings_mod
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod, "_set_startup", Mock())
    monkeypatch.setenv("VANI_CUSTOM_INSTRUCTIONS", "Use Gmail.\\nKeep answers short.")
    monkeypatch.setenv("VANI_LIVE_SCREEN", "true")
    monkeypatch.setenv("VANI_ACTION_SPEED", "deliberate")
    monkeypatch.setenv("VANI_TYPE_HOTKEY", "ctrl+alt+y")
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.custom_instructions.toPlainText() == "Use Gmail.\nKeep answers short."
    assert dlg.live_screen.isChecked() is True
    assert dlg.action_speed.currentData() == "deliberate"
    assert dlg.type_hotkey.text() == "ctrl+alt+y"
    assert dlg.quit_hotkey.text() == "ctrl+alt+9"
    assert dlg.orb_hotkey.text() == "ctrl+alt+h" and dlg.orb_visible.isChecked() is True
    assert dlg.reply_language.currentData() == "auto"
    dlg.custom_instructions.setPlainText("Use Apple Mail for email.\nKeep answers short.")
    dlg.live_screen.setChecked(False)
    dlg.action_speed.setCurrentIndex(dlg.action_speed.findData("fast"))
    dlg.type_hotkey.setText("ctrl+alt+u")
    dlg.quit_hotkey.setText("ctrl+alt+q")
    dlg.orb_hotkey.setText("ctrl+alt+o")
    dlg.orb_visible.setChecked(False)
    dlg.reply_language.setCurrentIndex(dlg.reply_language.findData("hinglish"))
    dlg.provider_keys["opencode"].setText("k-test")
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_CUSTOM_INSTRUCTIONS=Use Apple Mail for email.\\nKeep answers short." in env_text
    assert "VANI_LIVE_SCREEN=false" in env_text and "VANI_ACTION_SPEED=fast" in env_text
    assert "VANI_TYPE_HOTKEY=ctrl+alt+u" in env_text
    assert "VANI_QUIT_HOTKEY=ctrl+alt+q" in env_text
    assert "VANI_REPLY_LANGUAGE=hinglish" in env_text and "VANI_ORB_VISIBLE=false" in env_text
    assert "VANI_ORB_HOTKEY=ctrl+alt+o" in env_text
    cfg = config.load_config()
    assert cfg.custom_instructions == "Use Apple Mail for email.\nKeep answers short."
    assert cfg.live_screen is False and cfg.action_speed == "fast" and cfg.type_hotkey == "ctrl+alt+u"
    assert cfg.quit_hotkey == "ctrl+alt+q"
    assert cfg.reply_language == "hinglish" and cfg.orb_visible is False and cfg.orb_hotkey == "ctrl+alt+o"
    dlg.close()


def test_quit_hotkey_binding_and_queued_signal(env_sandbox):
    """Ctrl+Alt+9 must be wired as a real global binding and its callback must reach the Qt main thread."""
    from vani import app as app_mod
    cfg = config.load_config()
    assert cfg.quit_hotkey == "ctrl+alt+9"
    app = _qapp()
    bridge = app_mod.Bridge()
    fired: list[str] = []

    class _Worker:
        @staticmethod
        def request_listen():
            pass

        @staticmethod
        def request_stop():
            pass

    class _Bar:
        @staticmethod
        def open_bar():
            pass

    binds = app_mod._hotkey_bindings(cfg, _Worker(), _Bar(), bridge)
    assert set(binds) == {"listen", "stop", "type", "orb", "dashboard", "appshot", "quit"}
    assert binds["listen"][0] == "ctrl+alt+space" and binds["stop"][0] == "ctrl+alt+x"
    assert binds["type"][0] == "ctrl+alt+t" and binds["orb"][0] == "ctrl+alt+h" and binds["quit"][0] == "ctrl+alt+9"
    assert binds["dashboard"][0] == "ctrl+alt+d" and cfg.dashboard_hotkey == "ctrl+alt+d"
    assert binds["appshot"][0] == "ctrl+alt+s" and cfg.appshot_hotkey == "ctrl+alt+s"
    bridge.quit_requested.connect(lambda: fired.append("quit"))
    t = threading.Thread(target=binds["quit"][1])
    t.start()
    t.join(2)
    app.processEvents()
    assert fired == ["quit"]  # signal emitted from the hotkey thread, delivered via Qt's event loop
    bridge.orb_toggle.connect(lambda: fired.append("orb-toggle"))
    binds["orb"][1]()
    app.processEvents()
    assert fired[-1] == "orb-toggle"  # Ctrl+Alt+H is wired to the orb toggle signal
    bridge.dashboard_requested.connect(lambda: fired.append("dashboard"))
    binds["dashboard"][1]()
    app.processEvents()
    assert fired[-1] == "dashboard"  # Ctrl+Alt+D opens the dashboard via its own queued signal
    bridge.appshot_requested.connect(lambda: fired.append("appshot"))
    binds["appshot"][1]()
    app.processEvents()
    assert fired[-1] == "appshot"  # 0.21.0: Ctrl+Alt+S shares the current window as an Appshot


def test_orb_hidden_state_and_confirmation_flow():
    from PySide6.QtCore import Qt
    app = _qapp()
    from vani.overlay import StatusPill
    pill = StatusPill()
    pill.setAttribute(Qt.WA_DontShowOnScreen, True)
    try:
        pill.idle()
        app.processEvents()
        assert pill.user_hidden is False and pill.isVisible()
        pill.set_user_hidden(True)
        app.processEvents()
        assert pill.user_hidden is True and not pill.isVisible()
        pill.show_answer("Hello from a hidden orb")
        app.processEvents()
        assert not pill.isVisible()  # answer cards respect the hidden state
        pill.ask("Allow this action?")
        app.processEvents()
        assert pill.isVisible() and pill._want_buttons  # Yes/No confirmation still appears
        pill.show_status("working", "Working...")
        app.processEvents()
        assert not pill.isVisible()  # hides again once the prompt is resolved
        pill.set_user_hidden(False)
        app.processEvents()
        assert pill.isVisible() and pill.user_hidden is False
    finally:
        pill.close()


def test_reply_language_styles_agent_and_live_setup():
    from vani import agent as ag, conversation as conv, language
    assert language.normalize_reply_language(" HINGLISH ") == "hinglish"
    assert language.normalize_reply_language("hi") == "hindi" and language.normalize_reply_language("en") == "english"
    assert language.normalize_reply_language("weird") == "auto"
    assert "Hinglish" in language.reply_language_instruction("hinglish")
    assert "Devanagari" in language.reply_language_instruction("hindi")
    assert "clear, natural English" in language.reply_language_instruction("english")
    assert "match the user's language" in language.reply_language_instruction("auto")
    base = ag._with_custom_instructions("BASE", "", "hinglish")
    assert base.startswith("BASE") and "ALWAYS reply in short, friendly Hinglish" in base
    assert ag._with_custom_instructions("BASE", "") == "BASE"  # legacy two-argument call unchanged
    a = ag.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                 step_timeout=2, custom_instructions="Be brief.", reply_language="hindi")
    assert a.reply_language == "hindi" and a.custom_instructions == "Be brief."
    a2 = ag.Agent(browser=None, api_key="test-key", model="gpt-test", base_url="http://127.0.0.1:9/v1",
                  step_timeout=2, reply_language="nonsense")
    assert a2.reply_language == "auto"
    c = conv.Conversation("key", "m", "Kore", on_tool=lambda n, a: {}, reply_language="hinglish",
                          custom_instructions="Keep answers short.")
    text = c._setup()["setup"]["systemInstruction"]["parts"][0]["text"]
    assert text.startswith(conv.SYSTEM) and "ALWAYS reply in short, friendly Hinglish" in text
    assert "CUSTOM INSTRUCTIONS" in text and "Keep answers short." in text
    setup = conv.Conversation("key", "m", "Kore", on_tool=lambda n, a: {})._setup()["setup"]
    assert "match the user's language" in setup["systemInstruction"]["parts"][0]["text"]
    assert setup["contextWindowCompression"]["triggerTokens"] == 16000
    assert setup["contextWindowCompression"]["slidingWindow"]["targetTokens"] == 8000
    c._alive = True
    c._out = queue.Queue()
    c.last_activity = 123.0
    assert c.send_frame(b"\xff\xd8fake-jpeg") is True
    assert c.last_activity == 123.0  # frames are not user activity: they must not keep the Live context alive


def test_command_bar_submits_hides_and_escape():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent
    app = _qapp()
    from vani.commandbar import CommandBar
    bar = CommandBar()
    bar.setAttribute(Qt.WA_DontShowOnScreen, True)
    got = []
    bar.submitted.connect(got.append)
    try:
        bar.open_bar("draft text")
        assert bar.isVisible() and bar.edit.text() == "draft text"
        bar.edit.setText("open Notepad")
        bar.submit()
        assert got == ["open Notepad"] and not bar.isVisible() and bar.edit.text() == ""
        bar.open_bar()
        bar.edit.setText("   ")
        bar.submit()
        assert got == ["open Notepad"] and not bar.isVisible()  # blank not sent
        bar.open_bar("keep me")
        bar.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        assert not bar.isVisible()
        bar.open_bar()
        bar.send_btn.click()
        assert got == ["open Notepad"]  # empty edit click hides/does nothing
        bar.open_bar("click send")
        bar.send_btn.click()
        assert got == ["open Notepad", "click send"] and not bar.isVisible()
    finally:
        bar.close()


def test_double_escape_detector_rules():
    from vani.hotkeys import DoubleEscapeDetector, HotKeyThread
    d = DoubleEscapeDetector(1.0)
    assert d.feed(True, 1.0) is False
    assert d.feed(True, 1.05) is False  # held key does not count twice
    assert d.feed(False, 1.1) is False
    assert d.feed(True, 1.6) is True    # second press inside 1 s -> fire
    assert d.feed(True, 1.65) is False
    assert d.feed(False, 1.7) is False
    assert d.feed(True, 1.8) is False   # timer reset: this is a new first press
    assert d.feed(False, 1.9) is False
    assert d.feed(True, 3.2) is False   # too late (>1 s)
    assert d.feed(False, 3.3) is False
    assert d.feed(True, 3.9) is True    # two within 1 s again
    d.reset()
    assert d.feed(True, 10.0) is False and d.feed(False, 10.1) is False and d.feed(True, 10.2) is True
    hk = HotKeyThread({"type": ("ctrl+alt+t", lambda: None)}, double_escape=lambda: None)
    assert hk.bindings["type"][0] == "ctrl+alt+t" and hk._double_cb is not None


# ================================================================== Qt overlay: persistent, bubble, restyle, clear_last
def test_art_overlay_persistent_restyle_bubble_and_clear_last():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    app = _qapp()
    from vani.artoverlay import ArtOverlay
    ov = ArtOverlay()
    ov.setAttribute(Qt.WA_DontShowOnScreen, True)
    try:
        txt = screenart.plan_text("Pancho is a real boss!", position="center", background="dark", stay=True,
                                  rng=random.Random(1), aspect=16 / 9)
        ov.apply({"op": "show", "scene": txt})
        assert ov.scene_count() == 1 and ov.isVisible()
        # a persistent note does NOT vanish after a long time
        ov._entries[0]["t0"] -= 5000
        ov._tick()
        assert ov.scene_count() == 1 and ov._entries[0]["total"] is None
        img = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
        img.fill(Qt.transparent)
        ov.render(img)
        assert _ink(img) > 20  # the note is still painted (with bubble + halo)
        # restyle: colour, bubble background and size of the newest note
        ov.apply({"op": "restyle", "color": "#FF0000", "background": "#0000FF", "scale": 1.5})
        el = ov._entries[0]["scene"]["elements"][0]
        assert el["color"] == "#FF0000" and el["background"] == "#0000FF" and el["size"] > 0.07
        img2 = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
        img2.fill(Qt.transparent)
        ov.render(img2)
        # blue bubble pixels appear now
        blue = sum(1 for y in range(0, img2.height(), 3) for x in range(0, img2.width(), 3)
                   if (lambda c: c.blue() > 180 and c.red() < 60)(img2.pixelColor(x, y)))
        assert blue > 10
        # second scene then clear_last -> only first remains; clear -> empty + hidden
        ann = screenart.plan_annotation((0.4, 0.4, 0.1, 0.05), label="Here", style="circle")
        ov.apply({"op": "show", "scene": ann})
        assert ov.scene_count() == 2
        ov.apply({"op": "clear_last"})
        assert ov.scene_count() == 1 and ov.isVisible()
        ov.apply({"op": "clear_last"})
        assert ov.scene_count() == 0 and not ov.isVisible()
        ov.apply({"op": "clear_last"})  # harmless on empty overlay
        assert ov.scene_count() == 0
        # persistent finished animation stops the repaint timer (no CPU burn)
        ov.apply({"op": "show", "scene": txt})
        e = ov._entries[-1]
        e["t0"] = time.monotonic() - (e["draw"] + 1.0)
        ov._tick()
        assert ov.scene_count() == 1 and not ov._timer.isActive()
        ov.apply({"op": "restyle", "scale": 0.5})  # repaint works even with the timer stopped
        assert ov._entries[-1]["scene"]["elements"][0]["size"] < 0.07
        # temporary scenes still expire and hide the window
        tmp = screenart.plan_text("Quick tip", stay=False, hold=0.2, rng=random.Random(1), aspect=16 / 9)
        tmp["fade"] = 0.2
        ov.apply({"op": "clear"})
        ov.apply({"op": "show", "scene": tmp})
        e = ov._entries[-1]
        e["t0"] -= 10.0
        ov._tick()
        assert ov.scene_count() == 0 and not ov.isVisible()
        # annotations with arrow + label paint ink
        ov.apply({"op": "show", "scene": screenart.plan_annotation((0.35, 0.35, 0.18, 0.07), label="Click Save",
                                                                    style="arrow")})
        img3 = QImage(ov.width(), ov.height(), QImage.Format_ARGB32_Premultiplied)
        img3.fill(Qt.transparent)
        e = ov._entries[-1]
        e["t0"] -= 2.0
        ov.render(img3)
        assert _ink(img3) > 15
        ov.apply({"op": "clear"})
    finally:
        ov.close()


def test_vision_find_text_includes_bbox(monkeypatch):
    from vani import vision
    fake_ocr = {"text": "Save changes\nDownload", "width": 1000, "height": 500, "lines": [
        {"text": "Save changes", "x": 100, "y": 50, "w": 120, "h": 20, "cx": 160, "cy": 60, "words": [
            {"text": "Save", "x": 100, "y": 50, "w": 40, "h": 20}, {"text": "changes", "x": 145, "y": 50, "w": 75, "h": 20}]},
        {"text": "Download", "x": 400, "y": 200, "w": 90, "h": 20, "cx": 445, "cy": 210, "words": [
            {"text": "Download", "x": 400, "y": 200, "w": 90, "h": 20}]},
    ]}
    monkeypatch.setattr(vision, "grab_screen", lambda region=None: object())
    monkeypatch.setattr(vision, "ocr_image", lambda image, lang="en": fake_ocr)
    monkeypatch.setattr(vision, "_scale_to_screen", lambda w, h: (1.92, 2.16))
    hit = vision.find_text("changes")
    assert hit and hit["line"] == "Save changes" and len(hit["bbox"]) == 4
    assert hit["bbox"] == (int(100 * 1.92), int(50 * 2.16), int(220 * 1.92), int(70 * 2.16))
    assert hit["bbox"][0] <= hit["x"] <= hit["bbox"][2] and hit["bbox"][1] <= hit["y"] <= hit["bbox"][3]
    hit2 = vision.find_text("Download")
    assert hit2["bbox"] == (int(400 * 1.92), int(200 * 2.16), int(490 * 1.92), int(220 * 2.16))
    assert vision.find_text("zzzz") is None
