# -*- coding: utf-8 -*-
"""0.52.0 — Lean memory / system-friendly Deep: single Whisper model policy (no two ~0.8-1.1 GB models in RAM),
ONE-THREAD OpenBLAS before numpy (saves ~350 MB private), memory guard (low-RAM log + idle working-set trim),
VANI_DUAL_MODEL escape hatch; portal-v36."""
from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from vani import app as app_mod
from vani import listener, voice


def _cfg(**kw):
    base = dict(listen_engine="gemini", gemini_key="k", talk=False, whisper_model="base", wake_model="tiny")
    base.update(kw)
    return SimpleNamespace(**base)


def test_openblas_single_thread_is_set_before_numpy_in_the_package():
    init = Path("vani/__init__.py").read_text(encoding="utf-8")
    assert 'setdefault("OPENBLAS_NUM_THREADS", "1")' in init
    assert init.index("OPENBLAS_NUM_THREADS") < init.index("__version__")
    # real measurement in a fresh interpreter: OpenBLAS with 1 thread keeps numpy's private memory ~20x smaller
    code = ("import vani, os, numpy, psutil; m = psutil.Process().memory_info(); "
            "print(os.environ.get('OPENBLAS_NUM_THREADS'), m.private // (1024 * 1024), m.rss // (1024 * 1024))")
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, text=True, timeout=60,
                       cwd=str(Path.cwd()))
    assert r.returncode == 0, r.stderr[-300:]
    threads, priv_mb, rss_mb = r.stdout.strip().splitlines()[-1].split()
    assert threads == "1"
    assert int(priv_mb) < 150, f"numpy via vani should stay ~17 MB private, got {priv_mb} MB"
    # without the cap numpy imported directly (no vani) is hundreds of MB on this many-core CPU
    code_raw = "import os, numpy, psutil; m = psutil.Process().memory_info(); print(m.private // (1024 * 1024))"
    env = {k: v for k, v in __import__("os").environ.items() if not k.upper().startswith("OPENBLAS")}
    r2 = subprocess.run([sys.executable, "-X", "utf8", "-c", code_raw], capture_output=True, text=True, timeout=60,
                        cwd=str(Path.cwd()), env=env)
    if r2.returncode == 0 and r2.stdout.strip().isdigit():
        assert int(r2.stdout.strip()) >= int(priv_mb)  # capped import is never bigger than uncapped


def test_voice_model_plan_keeps_exactly_one_model():
    # hybrid listening (the default): ONE small wake model, also the local fallback; the big speech model is skipped
    p = app_mod._voice_model_plan(_cfg())
    assert p == {"cloud": True, "live": True, "shared": True, "wake": "tiny", "single": "tiny"}
    # live conversation mode: same single tiny model
    p = app_mod._voice_model_plan(_cfg(talk=True))
    assert p["shared"] is True and p["single"] == "tiny" and p["wake"] == "tiny"
    # fully local listening: ONE speech model (base) does wake + commands; no separate wake model loaded
    p = app_mod._voice_model_plan(_cfg(listen_engine="local"))
    assert p == {"cloud": False, "live": False, "shared": False, "wake": None, "single": "base"}
    # local listening + talk (conversation when awake): still one model — the wake/speech model
    p = app_mod._voice_model_plan(_cfg(listen_engine="local", talk=True))
    assert p["cloud"] is True and p["shared"] is True and p["single"] == "tiny"
    # no Gemini key -> cannot listen in the cloud -> one local speech model
    p = app_mod._voice_model_plan(_cfg(gemini_key=""))
    assert p["cloud"] is False and p["wake"] is None and p["single"] == "base"
    # wake model set to "same"/"off"/equal to the speech model -> no second model
    for wm in ("same", "off", "default", "base", ""):
        p = app_mod._voice_model_plan(_cfg(wake_model=wm))
        assert p["wake"] is None and p["single"] == "base" and p["shared"] is False, wm
    # escape hatch: VANI_DUAL_MODEL=true restores the old two-model behaviour explicitly
    p = app_mod._voice_model_plan(_cfg(), dual=True)
    assert p["shared"] is False and p["wake"] == "tiny" and p["single"] == "base"


def test_single_model_wiring_memory_guard_and_markers():
    src = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in (
        "def _voice_model_plan(cfg, dual: bool = False) -> dict:",
        'plan = _voice_model_plan(self.cfg, dual=_dual)',
        'os.environ.get("VANI_DUAL_MODEL", "")',
        "if plan[\"shared\"]:\n                        self.ears = wake_ears",
        "voice models: single",
        "plan[\"shared\"] and wake_ears is not None",
        "def _memory_guard(self) -> None:",
        "def _memory_pressure_snapshot() -> dict:",
        'threading.Thread(target=self._memory_guard, daemon=True, name="deep-memory-guard").start()',
        "EmptyWorkingSet",
        "[memory] low RAM",
    ):
        assert marker in src, marker
    # 0.52.0: never load two local models by default: the old unconditional extra wake model is gated by `plan["wake"]`
    assert "if wake_model and wake_model.lower() not in" not in src.split("def start_services")[0]
    snap = app_mod.Worker._memory_pressure_snapshot()
    assert snap and all(k in snap for k in ("available_mb", "total_mb", "deep_private_mb", "deep_rss_mb"))
    assert snap["total_mb"] > 0 and snap["deep_private_mb"] > 0 and snap["available_mb"] > 0


def test_ears_unload_and_paused_listener_ignores_asleep_speech(monkeypatch):
    e = voice.Ears("tiny", "cpu", "en")
    assert not e.is_loaded()
    e._model = object()  # pretend a loaded model (no real ctranslate2 allocation in this test)
    assert e.is_loaded()
    e.unload()
    assert not e.is_loaded() and e._model is None
    # paused listener (critical RAM, model unloaded): asleep speech is ignored — no wake transcription, no cloud session
    wake = Mock()
    woke, texts, created = [], [], []

    class FakeLive:
        def __init__(self, *a, **k):
            created.append(self)
            self.text, self.error, self.done = "", None, threading.Event()

        def send(self, pcm):
            pass

        def finish(self):
            pass

        def cancel(self):
            pass

    monkeypatch.setattr(listener, "_LiveSession", FakeLive)
    loud = np.full(listener.BLOCK, 0.05, dtype=np.float32)
    quiet = np.zeros(listener.BLOCK, dtype=np.float32)
    awake = {"on": False}
    l = listener.Listener(texts.append, "gemini", "key", "model", whisper=wake, wake_whisper=wake,
                          muted=lambda: False, sensitivity="high", awake_fn=lambda: awake["on"])
    l.wake_local = True
    l.paused = True
    l.on_wake = lambda text, audio: woke.append(text)
    th = threading.Thread(target=l._loop, daemon=True)
    th.start()
    for b in [quiet] * 10 + [loud] * 12 + [quiet] * 40:
        l._q.put(b)
    l._q.put(None)
    th.join(timeout=4)
    time.sleep(0.2)
    assert woke == [] and texts == [] and created == [] and wake.transcribe.call_count == 0
    # awake (follow-up window / hotkey): cloud transcription still works while the local wake word is paused
    awake["on"] = True
    l2 = listener.Listener(texts.append, "gemini", "key", "model", whisper=wake, wake_whisper=wake,
                           muted=lambda: False, sensitivity="high", awake_fn=lambda: awake["on"])
    l2.wake_local = True
    l2.paused = True
    l2.on_wake = lambda text, audio: woke.append(text)
    th2 = threading.Thread(target=l2._loop, daemon=True)
    th2.start()
    for b in [quiet] * 10 + [loud] * 12 + [quiet] * 40:
        l2._q.put(b)
    l2._q.put(None)
    th2.join(timeout=4)
    deadline = time.time() + 2
    while time.time() < deadline and not created:
        time.sleep(0.02)
    assert created and wake.transcribe.call_count == 0
    src = Path("vani/voice.py").read_text(encoding="utf-8")
    assert "def unload(self)" in src and "def is_loaded(self)" in src
    lsrc = Path("vani/listener.py").read_text(encoding="utf-8")
    assert "self.paused = False" in lsrc and 'mode = "paused"' in lsrc
    asrc = Path("vani/app.py").read_text(encoding="utf-8")
    for marker in ("unloaded the local speech model", "ears.unload()", "lis.paused = True", "avail_mb < 450",
                   "avail_mb > 1150", "local wake word back"):
        assert marker in asrc, marker


def test_version_051_docs_and_markers():
    import vani
    from vani import providers
    assert vani.__version__ == "0.55.0" and providers.VERSION == "0.55.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.55.0"
    assert '#define AppVersion "0.55.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    assert "portal-v36" in live_src and "deep-portal-v36" in live_src
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    for marker in ("VANI_DUAL_MODEL", "single", "OPENBLAS_NUM_THREADS"):
        assert marker in env_ex, marker
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.55.0", "Lean memory", "single Whisper model", "OPENBLAS_NUM_THREADS", "VANI_DUAL_MODEL"):
        assert marker.lower() in readme.lower(), marker
