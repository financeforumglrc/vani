"""Push-to-talk held hotkey (0.46.0 — Tier 2 voice).

Hold the configured key combo → records mic while held → transcribes (Gemini Live via Ears when available,
else local Whisper) → hands the text to the worker as a typed command. Independent of the always-listening
wake loop and of the click-to-listen hotkey; barge-in (speaking over Deep) already lives in listener.py.

Uses the existing `keyboard` dependency. Disabled unless VANI_PTT_HOTKEY is set (e.g. ctrl+shift+space).
"""
from __future__ import annotations

import queue
import threading
import time

from .hotkeys import parse_hotkey

DEFAULT_MODIFIERS = ("ctrl", "alt", "shift", "win")


def parse_ptt(spec: str):
    """'ctrl+shift+space' → (['ctrl','shift'], 'space') or None when invalid (mirrors global hotkey parser)."""
    if not spec or parse_hotkey(spec) is None:
        return None
    parts = [p.strip().lower() for p in str(spec).split("+") if p.strip()]
    if len(parts) < 2:
        return None
    key = parts[-1]
    mods = []
    for m in parts[:-1]:
        mm = {"control": "ctrl", "windows": "win", "super": "win", "meta": "win", "cmd": "win", "strg": "ctrl"}.get(m, m)
        if mm not in DEFAULT_MODIFIERS:
            return None
        if mm not in mods:
            mods.append(mm)
    return mods, key


class PttRecorder:
    """Records mono 16 kHz float32 blocks while `is_down()` stays true (min/max duration)."""

    def __init__(self, samplerate: int = 16000, blocksize: int = 800):
        self.sr = int(samplerate)
        self.blocksize = int(blocksize)

    def record(self, is_down, max_seconds: float = 20.0, min_seconds: float = 0.2):
        import numpy as np
        import sounddevice as sd

        q: queue.Queue = queue.Queue()

        def cb(indata, frames, t, status):
            q.put(indata[:, 0].copy())

        blocks = []
        stream = sd.InputStream(samplerate=self.sr, channels=1, dtype="float32", blocksize=self.blocksize, callback=cb)
        t0 = time.time()
        started = False
        with stream:
            while time.time() - t0 < max_seconds:
                try:
                    block = q.get(timeout=0.25)
                except queue.Empty:
                    if started and not is_down():
                        break
                    continue
                down = bool(is_down())
                if down and not started:
                    started = True
                if started:
                    blocks.append(block)
                    if not down and (time.time() - t0) >= min_seconds:
                        break
        if not blocks:
            return None
        audio = np.concatenate(blocks)
        if len(audio) < int(self.sr * min_seconds):
            return None
        return audio


class PttController:
    """Hooks press/release of the configured combo through `keyboard` (injectable for tests)."""

    def __init__(self, on_text, transcribe, hotkey: str = "ctrl+shift+space", recorder=None,
                 max_seconds: float = 20.0, kb=None, announce=None):
        parsed = parse_ptt(hotkey)
        if not parsed:
            raise ValueError(f"Invalid PTT hotkey: {hotkey!r} (example: ctrl+shift+space)")
        self.mods, self.key = parsed
        self.on_text = on_text
        self.transcribe = transcribe
        self.recorder = recorder or PttRecorder()
        self.max_seconds = float(max_seconds)
        self.kb = kb
        self.announce = announce or (lambda msg: None)
        self._held = False
        self._busy = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hooks = []
        self.started = False

    def _down(self) -> bool:
        try:
            return all(self.kb.is_pressed(m) for m in self.mods)
        except Exception:
            return False

    def on_press(self, _event=None) -> None:
        if self._stop.is_set() or self._busy or not self._down():
            return
        self._held = True
        self._busy = True
        self.announce("listening")
        self._thread = threading.Thread(target=self._run, daemon=True, name="deep-ptt")
        self._thread.start()

    def on_release(self, _event=None) -> None:
        self._held = False

    def _run(self) -> None:
        try:
            audio = self.recorder.record(lambda: self._held and not self._stop.is_set(), max_seconds=self.max_seconds)
            if audio is None:
                self.announce("empty")
                return
            self.announce("thinking")
            try:
                text = (self.transcribe(audio) or "").strip()
            except Exception as e:
                self.announce(f"error: {type(e).__name__}: {str(e)[:80]}")
                return
            if text and not self._stop.is_set():
                try:
                    self.on_text(text)
                except Exception as e:
                    self.announce(f"error: submit failed: {str(e)[:80]}")
        finally:
            self._held = False
            self._busy = False

    def start(self) -> None:
        if self.started:
            return
        kb = self.kb
        if kb is None:
            import keyboard as kb  # type: ignore
            self.kb = kb
        self._stop.clear()
        h1 = self.kb.on_press_key(self.key, self.on_press, suppress=False)
        h2 = self.kb.on_release_key(self.key, self.on_release, suppress=False)
        self._hooks = [h1, h2]
        self.started = True

    def stop(self) -> None:
        self._stop.set()
        self._held = False
        kb = self.kb
        for h in self._hooks:
            try:
                if kb is not None and hasattr(kb, "unhook"):
                    kb.unhook(h)
            except Exception:
                pass
        self._hooks = []
        self.started = False

    def wait_idle(self, timeout: float = 5.0) -> None:
        t = self._thread
        if t is not None:
            t.join(timeout)


def status_text(active: bool = False, spec: str = "") -> str:
    if active:
        return f"Push-to-talk ON: {spec} hold karo → bolo → chhodo (transcript command ban jata hai)."
    return ("Push-to-talk OFF — .env me VANI_PTT_HOTKEY=ctrl+shift+space set karke Deep restart karo. "
            "Barge-in (Deep bolte waqt beech me bolna) pehle se Features → Barge-in me hai.")
