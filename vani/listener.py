"""Always-on listening with Gemini Live.

One microphone stream stays open. A light voice detector on this PC cuts what you say into
utterances. Each utterance is streamed to Gemini Live (a live transcription model) *while you
talk*, so the text is ready about half a second after you stop, in whatever language you
spoke. Silence and background noise never leave the PC. If Gemini can't be reached, Whisper
on this PC transcribes instead.
"""
from __future__ import annotations

import base64
from concurrent.futures import Future
import json
import queue
import threading
import time
from typing import Callable

import numpy as np
import sounddevice as sd

RATE = 16000
BLOCK = 480  # 30 ms
LIVE_URL = ("wss://generativelanguage.googleapis.com/ws/"
            "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent")

_LOCK = threading.RLock()
_MIC_STATUS: dict = {"state": "idle", "error": "", "since": 0.0, "retries": 0, "next_retry_at": 0.0, "device": ""}


class MicBackoff:
    """Exponential retry delay for microphone open failures: 1, 2, 4, 8 s (capped) — no error-log spam."""

    def __init__(self, base: float = 1.0, cap: float = 8.0):
        self.base, self.cap, self.attempts = float(base), float(cap), 0

    def next(self) -> float:
        self.attempts += 1
        return self.delay_for(self.attempts)

    def reset(self) -> None:
        self.attempts = 0

    def delay_for(self, attempt: int) -> float:
        return min(self.cap, self.base * (2 ** max(0, int(attempt) - 1)))


def mic_status() -> dict:
    """Current microphone state for the dashboard/phone ('open', 'retrying', 'idle', 'closed')."""
    with _LOCK:
        s = dict(_MIC_STATUS)
    s["next_retry_in_s"] = max(0.0, round(float(s.get("next_retry_at") or 0.0) - time.time(), 1))
    s["next_retry_at"] = round(float(s.get("next_retry_at") or 0.0), 3)
    s["since"] = round(float(s.get("since") or 0.0), 3)
    return s


def _set_mic(state: str, **kw) -> None:
    with _LOCK:
        if _MIC_STATUS.get("state") != state:
            _MIC_STATUS["since"] = time.time()
        _MIC_STATUS["state"] = state
        for k, v in kw.items():
            _MIC_STATUS[k] = v


def pick_live_model(api_key: str) -> str:
    """Newest Gemini live transcription model this key can use."""
    import requests
    try:
        models = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                              params={"key": api_key, "pageSize": 1000}, timeout=15).json().get("models", [])
        live = [m["name"].split("/", 1)[1] for m in models
                if "bidiGenerateContent" in m.get("supportedGenerationMethods", [])]
    except Exception:
        live = []
    for pref in ("gemini-transcribe-live-1",):
        if pref in live:
            return pref
    trans = sorted((n for n in live if "transcribe" in n), reverse=True)
    return trans[0] if trans else "gemini-transcribe-live-1"


class _LiveSession:
    """One utterance streamed to Gemini Live. Audio sent before the connection is ready is buffered."""

    def __init__(self, api_key: str, model: str):
        self.api_key, self.model = api_key, model
        self.audio: queue.Queue = queue.Queue()
        self.text = ""
        self.error: str | None = None
        self.done = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="vani-live").start()

    def send(self, pcm16: bytes) -> None:
        self.audio.put(pcm16)

    def finish(self) -> None:
        self.audio.put(None)

    def cancel(self) -> None:
        self.audio.put(False)

    def _run(self) -> None:
        from websockets.sync.client import connect
        try:
            with connect(LIVE_URL, additional_headers={"x-goog-api-key": self.api_key},
                         open_timeout=8, close_timeout=1) as ws:
                ws.send(json.dumps({"setup": {"model": f"models/{self.model}", "inputAudioTranscription": {}}}))
                ws.recv(timeout=8)  # setupComplete
                while True:
                    chunk = self.audio.get()
                    if chunk is False:
                        return
                    if chunk is None:
                        break
                    ws.send(json.dumps({"realtimeInput": {"audio": {
                        "data": base64.b64encode(chunk).decode(), "mimeType": f"audio/pcm;rate={RATE}"}}}))
                ws.send(json.dumps({"realtimeInput": {"audioStreamEnd": True}}))
                deadline = time.time() + 6
                while time.time() < deadline:
                    try:
                        msg = json.loads(ws.recv(timeout=1.2 if self.text else 1.5))
                    except TimeoutError:
                        break
                    sc = msg.get("serverContent") or {}
                    if "inputTranscription" in sc:
                        self.text += sc["inputTranscription"].get("text", "")
                    if self.text and (sc.get("turnComplete") or sc.get("generationComplete")):
                        break
        except Exception as e:
            self.error = f"{type(e).__name__}: {str(e)[:120]}"
        finally:
            self.text = self.text.strip()
            self.done.set()


_SENSITIVITY = {
    # (noise-floor multiplier, absolute minimum RMS to count as speech starting)
    "high": (2.0, 0.0025),    # picks up soft speech / quiet microphones (default)
    "normal": (3.2, 0.0070),  # previous default
    "low": (4.5, 0.0120),     # noisy rooms: only clear speech triggers
}


class Listener(threading.Thread):
    """Hears every utterance and passes its text to on_text(text)."""

    def __init__(self, on_text: Callable[[str], None], engine: str, api_key: str, model: str,
                 whisper=None, muted: Callable[[], bool] = lambda: False,
                 on_speech: Callable[[bool], None] = lambda talking: None, end_silence: float = 0.7,
                 wake_whisper=None, device: str | None = None, sensitivity: str = "normal",
                 awake_fn: Callable[[], bool] | None = None):
        super().__init__(daemon=True, name="vani-listener")
        self.on_text, self.engine, self.api_key, self.model = on_text, engine, api_key, model
        self.awake_fn = awake_fn  # 0.50.0 hybrid listening: awake -> cloud streaming text, asleep -> local wake word only
        self.paused = False  # 0.51.0 critical-RAM guard: local wake check paused (model unloaded); cloud + hotkey still work
        self.whisper, self.muted, self.on_speech, self.end_silence = whisper, muted, on_speech, end_silence
        self.wake_whisper = wake_whisper  # Ambient Voice 2.0: dedicated faster local wake detector
        self.wake_end_silence = 0.45      # shorter pause after a wake-word sentence
        self.device = (device or "").strip() or None  # microphone name; None = system default
        self.sensitivity = sensitivity if sensitivity in _SENSITIVITY else "normal"
        self.sens_mult, self.sens_min = _SENSITIVITY[self.sensitivity]
        self.block_sink: Callable[[np.ndarray], None] | None = None  # Meeting Companion takes the mic audio
        self._q: queue.Queue = queue.Queue()
        self._logged_mic = False
        self.cloud = None  # CloudEars: Gemini transcribes a recording Live returned nothing for
        self.on_level: Callable[[float], None] = lambda v: None  # voice level while talking, for the orb
        # Conversation mode: asleep, only Whisper on this PC listens (for "Deep"; nothing leaves the PC);
        # awake, speech is streamed straight into the live conversation (self.stream).
        self.draft_token = lambda: None
        self.on_draft = None
        self.predictor = None
        self.on_question = None
        self.allow_question = lambda: True
        self.last_voiced = 0.
        self.fast_sites = False  # opt in from the hybrid worker, only with a warm local model
        self._probe_lock = threading.Lock()
        self.last_silence = 0.
        self.transcribing = set()
        self.wake_local = False
        self.stream = None
        self.on_wake: Callable[[str, np.ndarray], None] = lambda text, audio: None
        self.barge_fn: Callable[[], bool] | None = None  # 0.18.0: True while the Live voice is speaking (barge-in)
        self.barge_gain = 2.2  # louder speech needed to interrupt Deep's own playback (ignores speaker echo)
        self._closed = False

    def _cb(self, indata, frames, t, status) -> None:
        # PortAudio's ADC clock includes time spent waiting in the Windows input buffer.
        age = max(0., min(.5, t.currentTime - t.inputBufferAdcTime - frames / RATE))
        self._q.put((indata[:, 0].copy(), time.perf_counter() - age))

    def stop(self) -> None:
        """Ask the listener thread to finish cleanly (closes the microphone stream before interpreter exit)."""
        self._closed = True
        if self.predictor is not None:
            self.predictor.closed = True
        try:
            self._q.put_nowait(None)
        except Exception:
            pass

    def run(self) -> None:
        device = self.device
        backoff = MicBackoff(base=1.0, cap=8.0)
        fail_streak = 0
        while not self._closed:
            opened_at = 0.0
            try:
                with sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=self._cb,
                                    device=device):
                    opened_at = time.time()
                    self._watchdog = True  # a real microphone: it must keep sending audio
                    previous = mic_status()
                    if previous.get("state") == "retrying":
                        print(f"[listen] microphone recovered after {int(previous.get('retries') or 0)} retry(ies)")
                        try:
                            from . import metrics
                            metrics.event("mic_recovered", retries=int(previous.get("retries") or 0),
                                          waited_s=round(time.time() - float(previous.get("since") or time.time()), 1))
                        except Exception:
                            pass
                    if not self._logged_mic:
                        self._logged_mic = True
                        try:
                            info = sd.query_devices(device, "input") if device else sd.query_devices(kind="input")
                            name = (info or {}).get("name", device or "system default")
                        except Exception:
                            name = device or "system default"
                        print(f"[listen] microphone: {name} · sensitivity {self.sensitivity}")
                    _set_mic("open", error="", retries=0, next_retry_at=0.0, device=str(device or "system default"))
                    self._loop()
            except Exception as e:
                if self._closed:
                    break
                msg = str(e)
                # A missing/invalid selected device falls back to the system default; transient stream stalls
                # (headset unplugged, driver hiccup) retry the same device.
                if device and any(x in msg.lower() for x in ("invalid device", "error querying device", "not found",
                                                              "-9996", "no default input")):
                    print(f"[listen] microphone '{device}' unavailable; using the system default")
                    device = None
                    self.device = None
                if type(e).__name__ == "PortAudioError" and "invalid" in msg.lower():
                    device = None
                # A stable stream that broke (after 5 s) gets a fresh backoff; a stream that opens and dies at once
                # keeps backing off (1, 2, 4, 8 s) so a busy microphone never floods the log or burns CPU.
                if opened_at and time.time() - opened_at >= 5.0:
                    backoff.reset()
                    fail_streak = 0
                delay = backoff.next()
                fail_streak += 1
                attempts = fail_streak
                _set_mic("retrying", error=f"{type(e).__name__}: {msg[:140]}", retries=attempts,
                         next_retry_at=time.time() + delay, device=str(device or "system default"))
                now = time.time()
                if (attempts <= 1 or msg != getattr(self, "_last_mic_err", "")
                        or now - getattr(self, "_last_mic_log", 0.0) >= 30.0):
                    self._last_mic_err, self._last_mic_log = msg, now
                    print(f"[listen] microphone error: {type(e).__name__}: {msg[:140]}; retry #{attempts} in {delay:g}s")
                    try:
                        from . import metrics
                        metrics.event("mic_error", attempt=attempts, error_type=type(e).__name__, retry_s=delay)
                    except Exception:
                        pass
                end = time.time() + delay
                while not self._closed and time.time() < end:
                    time.sleep(0.15)
        _set_mic("closed", next_retry_at=0.0)

    def _awake(self) -> bool:
        """0.50.0 hybrid listening: are we in the awake window (commands go straight to cloud streaming text)?"""
        if self.awake_fn is None:
            return False  # classic mode: wake_local means "use the local wake word until a conversation stream is open"
        try:
            return bool(self.awake_fn())
        except Exception:
            return True

    def _loop(self) -> None:
        block_s = BLOCK / RATE
        floor = max(0.0012, min(0.004, self.sens_min * 0.4))  # background noise level, learnt as we go
        pre: list[np.ndarray] = []  # audio just before speech starts
        talking, loud_run, silent_for = False, 0, 0.0
        utter: list[np.ndarray] = []
        session: _LiveSession | None = None
        stream = None  # the conversation this sentence is streamed into
        mode = None  # "stream" (conversation) | "wake" (local wake word only) | "live" (cloud streaming text) | "local"
        last_alive = time.time()
        fast = None
        sealed = False
        while True:
            try:
                block = self._q.get(timeout=3 if getattr(self, "_watchdog", False) else None)
            except queue.Empty:
                # Windows stopped sending microphone audio (headset plugged in or out, device asleep,
                # another app took it) without any error: reopen the microphone instead of going deaf
                raise RuntimeError("the microphone stopped sending audio")
            if block is None:  # asked to stop (tests)
                return
            if isinstance(block, tuple):
                block, block_end = block
            else:
                block_end = time.perf_counter()
            if time.time() - last_alive > 600:
                last_alive = time.time()
                print(f"[listen] alive {time.strftime('%H:%M:%S')}")
            sink = self.block_sink
            if sink is not None:  # Meeting Companion: every mic block goes to its own transcriber
                try:
                    sink(block)
                except Exception as e:
                    print(f"[listen] meeting sink: {e}")
                continue
            if self.muted():  # Deep is speaking: don't transcribe her own voice
                if fast is not None:
                    fast.reset()
                    fast = None
                if talking:
                    self.last_silence = 0.
                    self.on_speech(False)
                if talking and session:
                    session.cancel()
                if talking and stream is not None:
                    stream.speech_end()
                talking, session, stream, utter, pre, loud_run, mode = False, None, None, [], [], 0, None
                continue
            rms = float(np.sqrt(np.mean(block ** 2)))
            threshold = max(floor * self.sens_mult, self.sens_min)
            if not talking and self.barge_fn is not None:
                try:
                    if self.barge_fn():  # Deep is speaking: only a louder, closer voice interrupts (true barge-in)
                        threshold *= self.barge_gain
                except Exception:
                    pass
            loud = rms > threshold
            if loud:
                self.last_voiced = block_end
            if not talking:
                floor = floor * 0.97 + min(rms, 0.05) * 0.03 if not loud else floor
                floor = min(0.03, floor)
                pre = (pre + [block])[-17:]  # ~0.5 s
                loud_run = loud_run + 1 if loud else 0
                need_run = 1 if self.sensitivity == "high" else 2  # high catches soft onsets that dip after one block
                if loud_run >= need_run:  # someone started talking
                    talking, silent_for, utter = True, 0.0, list(pre)
                    self.on_speech(True)
                    draft = self.draft_token()
                    probe = None
                    stream = self.stream if draft is None else None
                    if stream is not None:  # awake: straight into the conversation
                        mode = "stream"
                        stream.speech_start()
                        stream.send_audio(_pcm16(np.concatenate(utter)))
                    elif draft is None and self.paused and self.wake_local and not self._awake():
                        mode = "paused"  # 0.51.0 critical RAM: speech model unloaded -> no local wake check until reload
                    elif draft is None and self.wake_local and not self._awake():
                        mode = "wake"  # asleep: Whisper on this PC checks for "Deep" when the sentence ends
                    elif self.engine == "gemini" and self.api_key:
                        mode = "live"  # 0.50.0 awake hybrid: stream the sentence to Gemini Live transcription now
                        session = _LiveSession(self.api_key, self.model)
                        session.send(_pcm16(np.concatenate(utter)))
                    else:
                        mode = "local"
                    fast = None
                    if (self.predictor is not None and self.predictor.ready and not self.paused
                            and draft is None and mode in ("wake", "live", "local") and self.allow_question()):
                        fast = self.predictor
                        fast.begin(np.concatenate(utter), mode == "wake")
                        sealed = False
                continue
            utter.append(block)
            self.on_level(min(1.0, rms / (threshold * 4)))
            if session:
                session.send(_pcm16(block))
            if stream is not None:
                stream.send_audio(_pcm16(block))
            silent_for = 0.0 if loud else silent_for + block_s
            if fast is not None:
                if len(utter) * block_s > 6:
                    fast.reset()
                    fast = None
                elif sealed and loud:
                    # Throw away the prediction. The continuation must be heard too.
                    fast.begin(np.concatenate(utter), mode == "wake")
                    sealed = False
                elif not sealed:
                    sealed = silent_for >= .12
                    fast.feed(block, sealed)
            # Overlap the short local recognition pass with the normal silence
            # window. Any resumed speech invalidates it. No partial action is sent.
            if loud:
                probe = None
            elif (mode == "live" and draft is None and self.fast_sites and .24 <= silent_for < .24 + block_s
                  and (fast is None or not fast.match)
                  and len(utter) * block_s <= 4.0 and len(utter) * block_s - silent_for - len(pre) * block_s >= .25):
                probe = self._start_probe(np.concatenate(utter))
            too_long = len(utter) * block_s > 30
            # Asleep waiting for the wake name: act sooner after the sentence (Ambient Voice 2.0).
            end_needed = min(self.end_silence, self.wake_end_silence) if mode == "wake" else self.end_silence
            match = fast.match if fast is not None else None
            if match and fast.turn == match[0] and self.allow_question():
                end_needed = min(end_needed, .36)
            else:
                match = None
            if silent_for >= end_needed or too_long:
                if fast is not None:
                    fast.reset()
                    fast = None
                talking = False
                self.last_silence = min(silent_for, end_needed)
                self.on_speech(False)
                audio = np.concatenate(utter)
                speech_s = len(utter) * block_s - silent_for - len(pre) * block_s
                if match and self.on_question and speech_s >= .35:
                    if session:
                        session.cancel()
                    threading.Thread(target=self.on_question,
                                     args=(match[1], mode == "wake", audio, self.last_voiced),
                                     name="deep-answer", daemon=True).start()
                elif mode == "stream" and stream is not None:
                    stream.speech_end()
                    stream = None
                elif mode == "wake":
                    if speech_s >= 0.25:
                        threading.Thread(target=self._wake_check, args=(audio,), daemon=True).start()
                elif mode == "paused":
                    pass  # local speech model unloaded under memory pressure: ignore while asleep (cloud/hotkey still work)
                elif speech_s < 0.25:  # a click or a bump, not speech
                    if session:
                        session.cancel()
                else:
                    if session:
                        session.finish()
                    job = threading.Thread(target=self._deliver, args=(session, audio, draft, probe), daemon=True)
                    self.transcribing.add(job)
                    job.start()
                session, utter, pre, loud_run, mode = None, [], [], 0, None

    def _deliver(self, *args):
        try:
            self._finish(*args)
        finally:
            self.transcribing.discard(threading.current_thread())

    def _wake_check(self, audio: np.ndarray) -> None:
        """Asleep: Whisper on this PC listens for "Deep". Nothing is sent anywhere, nothing is logged
        unless she was called (what people say in the room stays private)."""
        ears = self.wake_whisper or self.whisper
        if ears is None or len(audio) / RATE > 20:
            return
        try:
            text = ears.transcribe(audio)
        except Exception as e:
            print(f"[listen] wake check failed: {e}")
            return
        from .voice import split_wake
        if text and split_wake(text)[0]:
            try:  # 0.18.0 owner voice print: when enrolled, wake only for the owner's voice
                from . import voiceprint
                ok, score = voiceprint.handle_wake(audio)
                if not ok:
                    print(f"[voiceprint] ignored wake: match {score:.2f} < {voiceprint.threshold():.2f}")
                    return
            except Exception as e:
                print(f"[voiceprint] check failed: {type(e).__name__}: {str(e)[:100]}")
            print(f"[listen] local: {text!r}")
            try:
                from . import metrics
                metrics.event("wake")
            except Exception:
                pass
            self.on_wake(text, audio)

    def _start_probe(self, audio):
        if self.paused or self.whisper is None or not self.whisper.is_loaded() or not self._probe_lock.acquire(False):
            return None
        result = Future()

        def recognize():
            site = ""
            try:
                from .quick import instant_site
                heard = self.whisper.transcribe(audio, site_probe=True)
                if isinstance(heard, str) and instant_site(heard):
                    site = heard
            except Exception:
                pass  # optional shortcut, the regular transcription still owns the turn
            finally:
                result.set_result(site)
                self._probe_lock.release()

        threading.Thread(target=recognize, daemon=True, name="deep-site-probe").start()
        return result

    def _finish(self, session: _LiveSession | None, audio: np.ndarray, draft=None, probe=None) -> None:
        t0 = time.time()
        text = ""
        if session:
            # A single delivery point even when both recognizers finish together.
            # Prefer a completed live transcript. Avoid a slow fallback on empty Live.
            if (probe is None and draft is None and self.fast_sites and 1.0 <= len(audio) / RATE <= 4.5
                    and not (session.done.is_set() and session.text.strip())):
                probe = self._start_probe(audio)
            deadline = time.monotonic() + 9
            while not session.done.is_set() and time.monotonic() < deadline:
                if probe and probe.done() and probe.result():
                    break
                session.done.wait(.025 if probe else max(0, deadline - time.monotonic()))
            text = session.text.strip() if session.done.is_set() else ""
            if not text and probe:
                try:
                    text = probe.result(timeout=.6)
                except TimeoutError:
                    pass
                if text:
                    print(f"[listen] local site {time.time() - t0:.2f}s")
            if session.error:
                print(f"[listen] Gemini Live: {session.error}")
            elif not probe or session.done.is_set():
                print(f"[listen] live {time.time() - t0:.2f}s: {text!r}")
        # Live came back empty for real speech (not a bump): Gemini transcribes the whole recording.
        # Whisper on this PC is only used when Gemini can't be reached, because on quiet or short
        # speech it makes up words ("Thank you.") that Deep would then act on.
        real_speech = len(audio) / RATE > 1.3 and _stands_out(audio)  # some talk, louder than the room
        if not text and (session is None or session.error or real_speech):
            cloud_failed = self.cloud is None
            if self.cloud is not None:
                t1 = time.time()
                try:
                    text = self.cloud.transcribe(audio)
                    print(f"[listen] gemini {time.time() - t1:.2f}s: {text!r}")
                except Exception as e:
                    cloud_failed = True
                    print(f"[listen] gemini failed: {type(e).__name__}: {str(e)[:120]}")
            if cloud_failed and self.whisper is not None:
                try:
                    text = self.whisper.transcribe(audio)
                    print(f"[listen] whisper: {text!r}")
                    if _HALLUCINATION.fullmatch(text.strip().lower()):
                        text = ""
                except Exception as e:
                    print(f"[listen] whisper failed: {e}")
        if isinstance(text, str) and text.strip():
            from .vocab import fix_names
            heard = fix_names(text.strip())
            if draft is not None:
                # A late transcript from a closed window can never become a PC command.
                if self.on_draft is not None:
                    self.on_draft(heard, draft, audio)
            else:
                self.on_text(heard)


import re  # noqa: E402

# what Whisper commonly invents from silence or noise
_HALLUCINATION = re.compile(r"(thank you|thanks|thanks for watching|you|bye|okay|yeah|hello)[.!?]*")


def _stands_out(audio: np.ndarray) -> bool:
    """Voice rises well above the room's own level for at least ~0.2 s (not a hum or steady noise)."""
    n = len(audio) // BLOCK
    if n < 8:
        return False
    rms = np.sqrt(np.mean(audio[:n * BLOCK].reshape(n, BLOCK) ** 2, axis=1))
    room = max(float(np.percentile(rms, 20)), 1e-4)
    return int(np.sum(rms > room * 4)) >= 7


class CloudEars:
    """Whole-recording transcription with a normal Gemini call, for when Live returns nothing."""

    PROMPT = ("Transcribe exactly the words spoken in this short microphone recording, in the language "
              "and script they were spoken in (Hindi in Devanagari, English in Latin letters, mixed Hinglish "
              "as spoken without translating). Keep names, apps and numbers spelled correctly when clear: Deep, "
              "Deepanshu, SenseNova, OpenCode, OpenRouter, WhatsApp, Telegram, Gmail, YouTube, UPI, GST. Do not "
              "add or guess words. Laughter, coughs, music or noise are not speech. If there are no clearly spoken "
              "words, output nothing.")

    def __init__(self, api_key: str, model: str):
        from .gemini import GeminiEars
        self._ears = GeminiEars(api_key, model, timeout=8)
        self._ears.PROMPT = self.PROMPT

    def transcribe(self, audio: np.ndarray) -> str:
        text = self._ears.transcribe(audio).strip()
        t = text.strip(" .\"'").lower()
        if t in ("", "nothing", "no speech", "(no speech)") or _JUNK.fullmatch(t):
            return ""
        return text


# what a transcriber writes for noise: timestamps, bare numbers, <noise>, [music]
_JUNK = re.compile(r"[\d\s:.,\-–to]*|<[^>]*>|\[[^\]]*\]|\([^)]*\)|(?:hmm+|hnn+|mm+|uh+|um+|ah+|la)[\s.!]*(?:hmm+|hnn+|mm+|uh+|um+|ah+|la)*[\s.!]*")


def _pcm16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()
