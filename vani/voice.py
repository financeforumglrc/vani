"""Whisper on this PC (fallback / offline listening), the "Hey Deep" words, and Deep's voice out."""
from __future__ import annotations

import os
import queue
import re
import sysconfig
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd

SAMPLE_RATE = 16000
BLOCK = 480  # 30 ms

_EMOJI_RE = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200D]")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((?:https?://)?[^)]+\)")
_URL = re.compile(r"https?://[^\s)]+")


def speech_text(text: str) -> str:
    """Plain text for TTS (Gemini voice / Windows SAPI): drop markdown, emojis and URLs that read awkwardly."""
    t = str(text or "")
    if not t.strip():
        return ""
    t = re.sub(r"```[A-Za-z0-9_+-]*", " ", t).replace("```", " ")
    t = _MD_LINK.sub(r"\1", t)
    t = _URL.sub("link", t)
    t = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s*|[-*+]\s+|\d+[.)]\s+|>\s*)", "", t)
    t = re.sub(r"(\*\*|__|~~|`)", "", t)
    t = re.sub(r"(?<!\w)[*_](\S[^*_]*?)[*_](?!\w)", r"\1", t)
    t = t.replace("→", " to ").replace("—", ", ").replace("–", ", ").replace("•", ", ")
    t = _EMOJI_RE.sub(" ", t)
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def _add_cuda_dll_dirs() -> None:
    """Let ctranslate2 find the cuBLAS/cuDNN DLLs installed by the nvidia-* pip packages."""
    base = Path(sysconfig.get_paths()["purelib"]) / "nvidia"
    if not base.exists():
        return
    for bin_dir in base.glob("*/bin"):
        os.add_dll_directory(str(bin_dir))
        os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")


class Ears:
    """Records one utterance and turns it into text."""

    def __init__(self, model_size: str = "small", device: str = "auto", language: str | None = "en",
                 mic_device: str | None = None):
        self.model_size = model_size
        self.device = device
        self.language = language
        self.mic_device = (mic_device or "").strip() or None
        self._model = None
        self.device_used = ""
        self._lock = threading.Lock()  # the wake-word listener and commands share one model
        self.cloud = None  # GeminiEars: used for commands (any language); Whisper stays for the wake word

    def load(self) -> None:
        if self._model is not None:
            return
        _add_cuda_dll_dirs()
        from faster_whisper import WhisperModel

        attempts = [("cuda", "float16"), ("cpu", "int8")] if self.device in ("auto", "cuda") else [("cpu", "int8")]
        last_err = None
        for dev, compute in attempts:
            try:
                model = WhisperModel(self.model_size, device=dev, compute_type=compute)
                # Warm up: CUDA problems often only show at the first transcription.
                list(model.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), beam_size=1)[0])
                self._model, self.device_used = model, dev
                return
            except Exception as e:  # fall back to CPU
                last_err = e
        raise RuntimeError(f"Could not load the speech model: {last_err}")

    def is_loaded(self) -> bool:
        return self._model is not None

    def unload(self) -> None:
        """0.51.0: free the local speech model (~0.7-1.1 GB private memory on CPU) when RAM is critically low.
        The next transcribe()/load() loads it again."""
        with self._lock:
            self._model = None
            self.device_used = ""
        try:
            import gc
            gc.collect()
        except Exception:
            pass

    def record(self, max_seconds: float = 15, silence_seconds: float = 1.2, start_timeout: float = 6) -> np.ndarray | None:
        """Record until the speaker pauses. Returns None if nobody spoke."""
        q: queue.Queue = queue.Queue()

        def cb(indata, frames, t, status):
            q.put(indata[:, 0].copy())

        chunks, started, silent_for, elapsed = [], False, 0.0, 0.0
        noise = []
        block_s = BLOCK / SAMPLE_RATE
        dev = self.mic_device
        try:
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=cb,
                                    device=dev)
        except Exception:
            if not dev:
                raise
            print(f"[listen] microphone '{dev}' unavailable; using the system default")
            stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK, callback=cb)
        with stream:
            while elapsed < max_seconds:
                block = q.get()
                elapsed += block_s
                rms = float(np.sqrt(np.mean(block**2)))
                if len(noise) < 10:  # first 0.3 s: measure background noise
                    noise.append(rms)
                    continue
                threshold = max(np.median(noise) * 3.0, 0.008)
                loud = rms > threshold
                if not started:
                    chunks = (chunks + [block])[-10:]  # keep a little audio before speech starts
                    if loud:
                        started = True
                    elif elapsed > start_timeout:
                        return None
                    continue
                chunks.append(block)
                silent_for = 0.0 if loud else silent_for + block_s
                if silent_for >= silence_seconds:
                    break
        return np.concatenate(chunks) if started else None

    def _hotwords(self) -> str:
        try:
            from . import vocab
            return vocab.hotwords() or "Deep, Deep ki Vani, Vani"
        except Exception:
            return "Deep, Deep ki Vani, Vani"

    @staticmethod
    def _beam_size() -> int:
        try:
            return max(1, min(5, int(os.environ.get("VANI_WHISPER_BEAM", "2"))))
        except ValueError:
            return 2

    def transcribe(self, audio: np.ndarray, *, site_probe: bool = False) -> str:
        if not site_probe:
            self.load()
        with self._lock:
            if site_probe:
                if self._model is None:
                    return ""  # never reload under memory pressure
                # Already voice-gated, short and speculative. A non-match goes
                # back to the ordinary multilingual transcription unchanged.
                options = dict(language=self.language or "en", beam_size=1, vad_filter=False,
                               temperature=0.0, without_timestamps=True)
            else:
                options = dict(language=self.language, beam_size=self._beam_size(), vad_filter=True)
            segments, _ = self._model.transcribe(audio, **options, hotwords=self._hotwords(),
                                                 condition_on_previous_text=False)
            return " ".join(s.text.strip() for s in segments).strip()

    def transcribe_command(self, audio: np.ndarray) -> str:
        """Gemini for the command when available (any language); local Whisper if it fails or is off."""
        if self.cloud is not None:
            try:
                text = self.cloud.transcribe(audio)
                print(f"[listen] gemini: {text!r}")
                return text
            except Exception as e:
                print(f"[listen] Gemini listening failed, using Whisper: {str(e)[:100]}")
        return self.transcribe(audio)

    def listen(self, **kw) -> str:
        audio = self.record(**kw)
        return self.transcribe_command(audio) if audio is not None else ""


_YES = re.compile(r"\b(yes|yeah|yep|yup|sure|confirm|confirmed|go ahead|do it|ok|okay|haan|han|ha)\b", re.I)
_NO = re.compile(r"\b(no|nope|don't|do not|cancel|stop|wait|nahi|mat)\b", re.I)


# "Hey Deep" as Whisper may spell it (also in Hindi script), at the start of what was said
WAKE = re.compile(
    r"^\W*(?:(?:hey|hi|hay|he|a|ok|okay|hello|suno|arre|are|हे|हाय|अरे|सुनो|ओके|हेलो|हैलो)[\s,.!।]+)?"
    r"(?:deep\s+ki\s+vaani|deep\s+ki\s+vani|deep|दीप|vani|vaani|vanni|vaany|vanee|wani|waani|wanee|bani|baani|vani's|hevani|heyvani|havani|hivani"
    r"|वाणी|वानी|वाड़ी|वाणि|वानि|बानी)(?![\w\u0900-\u097F])[\s,.!?:।]*",
    re.I)
STOP = re.compile(r"\b(stop|cancel|ruko|ruk jao|bas|band karo)\b|रुको|रुक जाओ|बस करो|बंद करो", re.I)


# How "Deep" / "Hey Deep" actually comes out of speech-to-text
_WAKE_WORDS = {"barney", "barny", "varny", "varnie", "dewani", "diwani", "deewani", "vaani's", "wanee", "vahni", "vonnie", "bawni", "fani",
    "deepu", "deepoo", "dipu", "deebu", "dibu",
    "vani", "vaani", "vanni", "vaany", "vanee", "vany", "vanie", "vaanee", "wani", "waani", "wanee", "wanni",
    "bani", "baani", "varni", "varney", "varny", "vaney", "vanny", "vonny", "vonnie", "bonnie", "bonny", "fani",
    "evani", "ivani", "avani", "hevani", "heyvani", "havani", "hivani", "hayvani", "shivani", "devani",
    "वाणी", "वानी", "वाड़ी", "वाणि", "वानि", "बानी", "वाणीं", "वनी", "वाने", "वानें", "वाणे", "वनि",
    "vonne", "vonic", "vanny", "vaane",
}
_GREET = {"hey", "hi", "hay", "he", "a", "ok", "okay", "hello", "suno", "arre", "are", "so", "oh", "o", "yo",
          "acha", "achha", "हे", "हाय", "अरे", "सुनो", "ओके", "हेलो", "हैलो", "ए"}
_TOKEN = re.compile(r"[\w\u0900-\u097F']+")


def _is_wake(word: str) -> bool:
    w = word.lower().strip("'")
    if w in _WAKE_WORDS or w.endswith("'s") and w[:-2] in _WAKE_WORDS:
        return True
    if not w.isascii():  # Hindi script: "हेवाने" is "Hey Deep" written as one word
        for hey in ("हे", "है", "हाय", "ए"):
            if w.startswith(hey) and len(w) > len(hey) and w[len(hey):] in _WAKE_WORDS:
                return True
        return False
    if len(w) < 3:
        return False
    import difflib
    return max(difflib.SequenceMatcher(None, w, t).ratio() for t in ("vani", "vaani", "heyvani")) >= 0.8


def _near_wake(word: str) -> bool:
    """Right after "hey"/"hi", a near miss of "Deep" ("Vonne", "Vane", "Waney") counts too."""
    w = word.lower()
    if not w.isascii() or len(w) < 3 or w[0] not in "vwb":
        return False
    import difflib
    return difflib.SequenceMatcher(None, w, "vani").ratio() >= 0.6


def split_wake(text: str) -> tuple[bool, str]:
    """Deep may be called at the start of any sentence: "Okay, here goes. Hey Deep, open YouTube."
    A mention in the middle of a sentence ("…I told Deep…") does not count."""
    # Require the full greeting. Ordinary uses of "agent" must not wake Deep.
    agent = re.match(r"^\s*(?:hey\s+agent|हे एजेंट|हे एजेन्ट)(?=$|[\s,.!?:।])", text, re.I)
    if agent:
        return True, text[agent.end():].strip(" ,.!?:;-।")
    called, command = _split_wake_start(text)
    if called:
        return called, command
    parts = re.split(r"(?<=[.!?।])\s+", text.strip())
    for i in range(1, len(parts)):
        called, command = _split_wake_start(" ".join(parts[i:]))
        if called:
            return called, command
    return False, text


def _split_wake_start(text: str) -> tuple[bool, str]:
    """(was Deep called, the command after the wake word).

    The wake word may follow a greeting ("hey", "ok", "हे"…) and must be among the first words.
    """
    text = text or ""
    # Match longest first. Avoid treating "deep learning" or "deep sleep" as commands.
    match = re.match(r"^[\s,.!?।]*(?:(hey|hi|hello|ok|okay|suno|हे|हाय|सुनो)[\s,.!।]+)?"
                     r"(deepu|deepoo|deep|दीपू|दीप|dip)((?:[\s,]+(?:ki|kee|की)[\s,]+(?:vani|vaani|wani|वाणी|वानी))?)"
                     r"(?![\w\u0900-\u097F])[\s,.!?:;।-]*", text, re.I)
    if match:
        greeting, name, ki_vani = (match.group(1) or ""), match.group(2).lower(), (match.group(3) or "")
        rest = text[match.end():]
        # "Hey Deep, sleep" / "Deep, go to sleep" are commands; "deep sleep is good" is not.
        sleep_cmd = re.match(r"^(?:sleep(?: now)?|go to sleep|stop listening|that'?s all|so jao|so jana)\s*[.!।]*$",
                             rest, re.I)
        if name in ("deep", "दीप") and not sleep_cmd and \
                re.match(r"^(?:learning|sleep|sea|breath|dive|thought|work|fake|seek)\b", rest, re.I):
            return False, ""
        if name == "dip" and not ki_vani:
            return False, ""
        return True, rest
    tokens = list(_TOKEN.finditer(text))[:4]
    for i, m in enumerate(tokens):
        word = m.group(0)
        nxt = tokens[i + 1].group(0) if i + 1 < len(tokens) else ""
        # Live often writes a lone "Deep" as "Vanne" / "Vane": a near miss said on its own, or
        # followed by a comma, at the very start counts too
        alone = i == 0 and _near_wake(word) and (len(tokens) == 1 or text[m.end():].lstrip().startswith(","))
        if _is_wake(word) or alone or (nxt and word.lower() in _GREET and (_is_wake(word + nxt) or _near_wake(nxt))):
            end = m.end() if (_is_wake(word) or alone) else tokens[i + 1].end()
            return True, text[end:].strip(" ,.!?:;-।")
        if word.lower() not in _GREET:
            return False, ""
    return False, ""


def is_no(text: str) -> bool:
    return bool(_NO.search(text))


def is_yes(text: str) -> bool:
    return bool(_YES.search(text)) and not _NO.search(text)




class Mouth:
    """Speaks replies on its own thread.

    Natural runs locally. Gemini, optional Piper, Windows and silent replies
    remain selectable. The local neural engine never falls back to SAPI.
    """

    def __init__(self, rate: int = 1, engine: str = "off", gemini_voice=None, on_error=None):
        self.rate = rate
        self.engine = engine
        self.greeting_engine = engine
        self.profile = "adult_female"
        self._cache = {}
        # 0.46.0: engine "piper" or env VANI_TTS=piper → optional local neural TTS (Piper binary + voice model)
        self.piper = (str(engine).strip().lower() == "piper"
                      or (os.environ.get("VANI_TTS") or "").strip().lower() == "piper")
        self.gemini = gemini_voice
        self.on_error = on_error or (lambda msg: None)
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self.speaking = threading.Event()  # the listener ignores the mic while Deep talks
        self.quiet_since = 0.0
        threading.Thread(target=self._run, daemon=True, name="vani-tts").start()

    def is_talking(self) -> bool:
        return self.speaking.is_set() or time.time() - self.quiet_since < (0.18 if self.engine == "natural" else 0.4)

    def prepare(self, phrases: list[str]) -> None:
        """Make short replies ahead of time so they play instantly ("On it")."""
        cache = self._cache
        if getattr(self, "greeting_engine", "") == "natural":
            from .natural_voice import render, warm_model
            profile = self.profile
            for raw in phrases:
                if self.profile != profile or self.greeting_engine != "natural":
                    return
                try:
                    t = speech_text(raw)
                    if t:
                        cache[t] = render(profile, t)
                except Exception as exc:
                    self.on_error(f"Natural voice unavailable ({type(exc).__name__}). Check the voice pack in Settings.")
                    return
            if self.engine == "natural" and self.profile == profile:
                try:
                    warm_model(profile)
                except Exception as exc:
                    self.on_error(f"Voice pack unavailable ({type(exc).__name__}). Check the first download.")
            return
        for raw in phrases:
            t = speech_text(raw)
            if not t:
                continue
            try:
                if self.gemini and t not in cache:
                    cache[t] = self.gemini.synth(t)
            except Exception as e:
                print(f"[voice] could not prepare {t!r}: {str(e)[:80]}")

    def _speak_gemini(self, text: str) -> bool:
        from .gemini import TTS_RATE
        try:
            audio = self._cache.get(text)
            if audio is None:
                audio = self.gemini.synth(text)
        except Exception as e:
            print(f"[voice] Gemini voice failed: {str(e)[:160]}")
            self.on_error(f"Gemini voice failed: {str(e)[:100]}")
            return False
        if self._stop.is_set():
            return True
        import numpy as np
        audio = np.array(audio, dtype=np.float32)  # a copy: never change the cached clip
        if audio.dtype != np.float32 or (audio.size and np.abs(audio).max() > 1.5):
            audio = audio / 32768.0
        fade = min(len(audio) // 4, int(TTS_RATE * 0.03))
        if fade > 0:  # fade in/out: no click or crackle when speech starts and stops
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            audio[:fade] *= ramp
            audio[-fade:] *= ramp[::-1]
        audio = np.concatenate([audio, np.zeros(int(TTS_RATE * 0.15), dtype=np.float32)])
        try:
            self.speaking.set()
            sd.play(audio, TTS_RATE)
        except Exception as e:
            print(f"[voice] could not play: {e}")
            return False
        end = time.time() + len(audio) / TTS_RATE + 0.3
        while time.time() < end:
            if self._stop.is_set():
                sd.stop()
                break
            time.sleep(0.05)
        return True

    def _speak_piper(self, text: str) -> bool:
        """0.46.0: optional local neural voice — Piper synthesizes a WAV offline, played with barge-in stop support."""
        wav = None
        try:
            from . import piper_tts
            wav = piper_tts.synthesize(text)
            audio, sr = piper_tts.read_wav(wav)
        except Exception as e:
            print(f"[voice] Piper TTS failed: {str(e)[:160]}")
            self.on_error(f"Piper TTS: {str(e)[:120]}")
            try:
                if wav is not None:
                    wav.unlink()
            except Exception:
                pass
            return False
        try:
            import numpy as np
            audio = np.asarray(audio, dtype=np.float32).copy()
            fade = min(len(audio) // 4, int(sr * 0.03))
            if fade > 0:
                ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
                audio[:fade] *= ramp
                audio[-fade:] *= ramp[::-1]
            if self._stop.is_set():
                return True
            self.speaking.set()
            sd.play(audio, sr)
            end = time.time() + len(audio) / float(sr) + 0.25
            while time.time() < end:
                if self._stop.is_set():
                    sd.stop()
                    break
                time.sleep(0.05)
            return True
        except Exception as e:
            print(f"[voice] Piper playback failed: {e}")
            return False
        finally:
            try:
                if wav is not None:
                    wav.unlink()
            except Exception:
                pass

    def _run(self) -> None:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        voice = None

        def windows_voice():
            nonlocal voice
            if voice is None:
                voice = win32com.client.Dispatch("SAPI.SpVoice")
                voice.Rate = self.rate
            self.speaking.set()
            voice.Speak(text, 1)
            while not voice.WaitUntilDone(60):
                if self._stop.is_set():
                    voice.Speak("", 3)
                    break

        while True:
            item = self._q.get()
            text, done = item[0], item[1]
            force = bool(item[2]) if len(item) > 2 else False
            self._stop.clear()
            try:
                if self.engine == "off" and not force:
                    continue
                if self.engine == "natural" or (force and self.engine == "off" and self.greeting_engine == "natural"):
                    from .natural_voice import play
                    try:
                        play(self.profile, text, self._stop, self.speaking, self._cache, getattr(done, "timing", None))
                    except Exception as exc:
                        self.on_error(f"Natural voice unavailable ({type(exc).__name__}). Check the voice pack or output device.")
                    continue
                if self.piper and (self.engine == "piper" or self.engine == "windows" or (self.engine == "off" and force)):
                    if self._speak_piper(text):
                        continue
                    if self.engine == "piper":
                        continue  # explicit Piper engine: report the setup error instead of silently switching voice
                if (self.engine == "gemini" or (force and self.engine == "off" and self.gemini)) and self.gemini:
                    if self._speak_gemini(text):
                        continue
                    # 0.50.0: Gemini TTS failed (quota 429 / network): don't leave the reply silent —
                    # speak it with the built-in Windows voice instead (disable with VANI_TTS_FALLBACK=off).
                    if self.engine == "gemini" and str(os.environ.get("VANI_TTS_FALLBACK", "sapi")).strip().lower() not in ("0", "off", "none", "false", "no"):
                        try:
                            print("[voice] Gemini voice unavailable — using the Windows local voice for this reply")
                            if not self._stop.is_set():
                                windows_voice()
                        except Exception as e:
                            print(f"[voice] Windows voice fallback failed: {str(e)[:120]}")
                    continue
                if self.engine == "gemini" and not self.gemini:
                    continue
                # Windows SAPI voice: normal "windows" engine, or a forced startup greeting without Gemini voice
                if not self._stop.is_set():
                    windows_voice()
            except Exception:
                pass
            finally:
                if self.speaking.is_set():
                    self.speaking.clear()
                    self.quiet_since = time.time()
                done.set()

    def say(self, text: str, block: bool = False, force: bool = False, *, timing=None) -> None:
        """Queue text. force=True speaks even when the normal reply voice is off (startup greeting)."""
        t = speech_text(text)
        if not t:
            return
        done = threading.Event()
        done.timing = timing
        self._q.put((t, done, bool(force)))
        if block:
            done.wait()

    def stop(self) -> None:
        while not self._q.empty():
            try:
                item = self._q.get_nowait()
                item[1].set()
            except queue.Empty:
                break
        self._stop.set()
