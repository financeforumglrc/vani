# -*- coding: utf-8 -*-
"""0.52.0 — Fast Voice: TTS style instruction (style words never read aloud), TTS rate-limit cooldown,
hybrid listening (local wake word asleep + streaming Gemini transcription awake), wake-grace (no classifier
round-trip), Windows-voice fallback on Gemini TTS failure, three listening modes in Settings."""
from __future__ import annotations

import base64
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from vani import app as app_mod
from vani import gemini, listener, live, voice


def _pcm_resp(n=240):
    return {"candidates": [{"content": {"parts": [{"inlineData": {
        "data": base64.b64encode(np.zeros(n, dtype=np.int16).tobytes()).decode()}}]}}]}


class _Resp:
    def __init__(self, code, payload=None):
        self.status_code = code
        self._payload = payload or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


# ---------------- TTS style prompt: the style words are never spoken ----------------
def test_tts_prompt_wraps_raw_style_as_one_instruction():
    style = "soft, warm, playful and flirty Indian English accent, sweet and gentle, never robotic or abrupt"
    text = "Ho gaya Deepanshu, YouTube khul gaya."
    p = gemini.tts_prompt(style, text)
    # 0.52.0 bug: the old prompt was f"{style}: {text}" -> Gemini TTS read "soft, warm, playful ..." aloud (~10 s)
    assert p == f"Speak in a {style}: {text}"
    assert p.endswith(text) and p.count(text) == 1 and p.count(":") == 1
    assert not p.startswith("soft, warm")
    assert gemini.tts_prompt("Speak warmly, with a friendly Indian English accent", text) == \
        "Speak warmly, with a friendly Indian English accent: " + text
    assert gemini.tts_prompt("with a friendly Indian English accent", text) == \
        "Speak with a friendly Indian English accent: " + text
    assert gemini.tts_prompt("in a cheerful voice", text) == "Speak in a cheerful voice: " + text
    assert gemini.tts_prompt("voice: calm and clear", text) == "Speak in a calm and clear: " + text
    assert gemini.tts_prompt("", text) == text
    assert gemini.tts_prompt("normal", text) == text and gemini.tts_prompt(" Default ", text) == text
    assert gemini.tts_prompt(None, text) == text
    src = Path("vani/gemini.py").read_text(encoding="utf-8")
    assert "tts_prompt(self.style, text)" in src and 'prompt = f"{self.style.rstrip(\': \')}: {text}"' not in src


def test_gemini_voice_synth_uses_style_instruction_and_skips_rate_limited_model(monkeypatch):
    calls = []

    def fake_post(url, json=None, headers=None, timeout=None):
        model = url.split("/models/")[1].split(":")[0]
        calls.append((model, json["contents"][0]["parts"][0]["text"]))
        if model == "gemini-3.8-flash-tts":
            return _Resp(429)
        return _Resp(200, _pcm_resp(240))

    gemini._TTS_RATE_LIMITED.clear()
    monkeypatch.setattr(gemini.requests, "post", fake_post)
    gv = gemini.GeminiVoice("k", "gemini-3.8-flash-tts", "Kore", "soft, warm, playful accent")
    a = gv.synth("Hello")
    assert len(a) == 240
    assert [c[0] for c in calls] == ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
    assert calls[0][1] == "Speak in a soft, warm, playful accent: Hello"
    assert calls[1][1] == calls[0][1]
    assert gemini._TTS_RATE_LIMITED.get("gemini-3.8-flash-tts", 0) > time.time()
    # inside the cooldown the known rate-limited primary is skipped completely: one request per reply
    calls.clear()
    gv.synth("Second")
    assert [c[0] for c in calls] == ["gemini-3.8-flash-lite-tts"]
    # after the cooldown the primary is tried again; a success clears the marker
    calls.clear()
    gemini._TTS_RATE_LIMITED["gemini-3.8-flash-tts"] = time.time() - 1
    monkeypatch.setattr(gemini.requests, "post",
                        lambda url, json=None, headers=None, timeout=None: (
                            calls.append((url.split("/models/")[1].split(":")[0],
                                          json["contents"][0]["parts"][0]["text"])) or _Resp(200, _pcm_resp(120))))
    gv.synth("Third")
    assert [c[0] for c in calls] == ["gemini-3.8-flash-tts"]
    assert "gemini-3.8-flash-tts" not in gemini._TTS_RATE_LIMITED
    # both down -> raises (Mouth then falls back to the Windows voice, see below)
    calls.clear()
    gemini._TTS_RATE_LIMITED.clear()
    monkeypatch.setattr(gemini.requests, "post", lambda *a, **k: _Resp(429))
    with pytest.raises(RuntimeError):
        gv.synth("Nope")
    gemini._TTS_RATE_LIMITED.clear()


def test_mouth_falls_back_to_windows_voice_when_gemini_tts_fails():
    src = Path("vani/voice.py").read_text(encoding="utf-8")
    assert '"[voice] Gemini voice unavailable — using the Windows local voice for this reply"' in src
    assert "VANI_TTS_FALLBACK" in src and "voice.Speak(text, 1)" in src
    m = voice.Mouth(rate=1, engine="gemini", gemini_voice=SimpleNamespace(synth=lambda t: (_ for _ in ()).throw(RuntimeError("429"))))
    errs = []
    m.on_error = errs.append
    assert m._speak_gemini("hi") is False and errs  # the failure is reported (and _run speaks with SAPI instead)


# ---------------- hybrid listening: asleep local wake only, awake streaming cloud text ----------------
def _feed(l, blocks):
    th = threading.Thread(target=l._loop, daemon=True)
    th.start()
    for b in blocks:
        l._q.put(b)
    l._q.put(None)
    th.join(timeout=4)
    assert not th.is_alive()


def test_listener_hybrid_asleep_local_wake_awake_streams_cloud_text(monkeypatch):
    from vani import voiceprint
    monkeypatch.setattr(voiceprint, "handle_wake", lambda audio: (True, 1.0))
    monkeypatch.setattr("vani.metrics.event", lambda *a, **k: None)
    created = []

    class FakeLive:
        def __init__(self, api_key, model):
            self.api_key, self.model = api_key, model
            self.sent = []
            self.finished = 0
            self.text, self.error = "open youtube", None
            self.done = threading.Event()
            self.done.set()
            created.append(self)

        def send(self, pcm):
            self.sent.append(pcm)

        def finish(self):
            self.finished += 1

        def cancel(self):
            pass

    monkeypatch.setattr(listener, "_LiveSession", FakeLive)
    loud = np.full(listener.BLOCK, 0.05, dtype=np.float32)
    quiet = np.zeros(listener.BLOCK, dtype=np.float32)
    blocks = [quiet] * 10 + [loud] * 12 + [quiet] * 40

    # asleep: local wake detector only; no cloud session opened, no local command transcript
    wake = Mock()
    wake.transcribe.return_value = "Hey Deep"
    woke, texts = [], []
    awake = {"on": False}
    l1 = listener.Listener(texts.append, "gemini", "key", "model", whisper=wake, wake_whisper=wake,
                           muted=lambda: False, sensitivity="high", awake_fn=lambda: awake["on"])
    l1.wake_local = True
    l1.on_wake = lambda text, audio: woke.append(text)
    _feed(l1, blocks)
    deadline = time.time() + 3
    while time.time() < deadline and not woke:
        time.sleep(0.02)
    assert woke == ["Hey Deep"] and created == [] and texts == []
    assert wake.transcribe.call_count == 1

    # awake: no local wake check — the sentence streams into Gemini Live transcription and its text is the command
    awake["on"] = True
    wake.reset_mock()
    l2 = listener.Listener(texts.append, "gemini", "key", "model", whisper=wake, wake_whisper=wake,
                           muted=lambda: False, sensitivity="high", awake_fn=lambda: awake["on"])
    l2.wake_local = True
    l2.on_wake = lambda text, audio: woke.append(text)
    _feed(l2, blocks)
    deadline = time.time() + 3
    while time.time() < deadline and not texts:
        time.sleep(0.02)
    assert texts == ["open youtube"] and len(created) == 1
    assert created[0].finished == 1 and len(created[0].sent) >= 2
    assert wake.transcribe.call_count == 0  # local Whisper not used for awake speech
    assert woke == ["Hey Deep"]  # on_wake not called a second time


# ---------------- wake grace: no "for deep?" classifier round-trip right after waking ----------------
def _bare_worker():
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.cfg = SimpleNamespace(followup=10.0, awake_s=3600.0, api_key="k")
    w.busy = threading.Event()
    w.follow_until, w._expect_until = 0.0, 0.0
    w._draft, w._draft_started, w._last_sound, w._asking = "", 0.0, 0.0, False
    w._draft_lock, w._tasks_lock = threading.Lock(), threading.Lock()
    w.tasks, w._recent, w.history = {}, [], []
    w.talk = None
    events = []
    emit = lambda *a, **k: events.append(a)
    w.bridge = SimpleNamespace(state=SimpleNamespace(emit=emit), status=SimpleNamespace(emit=emit),
                               answer=SimpleNamespace(emit=emit), done=SimpleNamespace(emit=emit))
    w.mouth = SimpleNamespace(stop=lambda: None)
    w.events = events
    w.classifier_calls, w.drafts = [], []
    w._for_vani = lambda text: (w.classifier_calls.append(text) or False)  # False would reject if it were called
    w._start_draft = lambda cmd: w.drafts.append(cmd)
    return w


def test_on_local_wake_and_grace_skip_classifier(monkeypatch):
    w = _bare_worker()
    w._on_local_wake("Hey Deep")
    assert w.follow_until > time.time() + 3000 and w._expect_until > time.time()
    # first sentence right after the wake word is Deep's without the cloud "for deep?" classifier call
    w.on_heard("open youtube")
    assert w.drafts == ["open youtube"] and w.classifier_calls == []
    # grace expires -> classifier decides again (room talk is ignored)
    w._expect_until = time.time() - 1
    w.on_heard("random room chatter here")
    assert w.classifier_calls == ["random room chatter here"] and w.drafts == ["open youtube"]
    # wake + command in one sentence: handled directly
    w.drafts.clear()
    w._on_local_wake("Hey Deep, open YouTube")
    assert w.drafts == ["open YouTube"]
    # "Deep, sleep" puts her back to sleep (no draft)
    w.drafts.clear()
    w._on_local_wake("Deep, sleep")
    assert w.follow_until == 0.0 and w.drafts == []
    # request_listen (hotkey / tray) arms both windows so the next sentence skips the classifier too
    w.request_listen()
    assert w._expect_until == w.follow_until > time.time()


def test_hybrid_wiring_in_app_and_listening_modes(monkeypatch):
    src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ("self.listener.wake_local = True",
                   "self.listener.awake_fn = lambda: (time.time() < self.follow_until) or bool(self.busy.is_set())",
                   "self.listener.on_wake = self._on_local_wake",
                   "CloudEars(self.cfg.gemini_key, self.cfg.translate_model)",
                   "listening: hybrid", "def _on_local_wake", "self._expect_until"):
        assert marker in src, marker
    assert "CloudEars(self.cfg.gemini_key, self.cfg.model)" not in src
    lsrc = Path("vani/listener.py").read_text(encoding="utf-8")
    for marker in ("awake_fn", "def _awake", 'mode = "wake"', 'mode = "live"', 'mode = "stream"', 'mode == "wake"'):
        assert marker in lsrc, marker
    # settings snapshot exposes three listening modes
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("VANI_LISTEN", "gemini")
    monkeypatch.setenv("VANI_TALK", "false")
    snap = live._settings_snapshot()
    assert snap["listen"] == "hybrid"
    opts = [o["value"] for o in snap["options"]["listen"]]
    assert opts == ["gemini", "hybrid", "local"]
    monkeypatch.setenv("VANI_TALK", "true")
    assert live._settings_snapshot()["listen"] == "gemini"
    monkeypatch.setenv("VANI_LISTEN", "local")
    assert live._settings_snapshot()["listen"] == "local"
    lsrc = Path("vani/live.py").read_text(encoding="utf-8")
    assert 'if val not in ("gemini", "hybrid", "local")' in lsrc
    assert 'stage("VANI_TALK", "true" if val == "gemini" else "false")' in lsrc
    ssrc = Path("vani/settings.py").read_text(encoding="utf-8")
    assert '"hybrid"' in ssrc and 'save_setting("VANI_TALK", "true" if _listen == "gemini" else "false")' in ssrc
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_TALK=false" in env_ex and "hybrid" in env_ex and "VANI_LISTEN=gemini" in env_ex


def test_version_050_docs_and_markers():
    import vani
    from vani import providers
    assert vani.__version__ == "0.53.0" and providers.VERSION == "0.53.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.53.0"
    assert '#define AppVersion "0.53.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    assert "portal-v34" in live_src and "deep-portal-v34" in live_src
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.53.0", "Fast Voice", "hybrid", "tts_prompt", "style words", "rate-limit"):
        assert marker.lower() in readme.lower(), marker
