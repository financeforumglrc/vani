"""Optional low-latency CPU speech. Vosk predictions only cover read-only questions."""
from __future__ import annotations

import json
import os
import queue
import re
import tempfile
import threading
import time
import unicodedata
import zipfile
from functools import lru_cache
from pathlib import Path

# Piper-format ONNX models, loaded directly through the same CPU runtime as Kokoro.
_VOICES = {
    "en_US-lessac-medium": (63201294, "5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
                            4885, "efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0"),
    "en_US-ryan-medium": (63221984, "33b53106e049f68a51f014e4fa10bf5a04e0f7d6668692dc05228cc4554c1d71",
                          6382, "d29061675e660113d51f81650e922134d94cab750271f9ce2bcb05121f925a60"),
    "hi_IN-priyamvada-medium": (63516050, "aa63bcf2cd493b55a450f280e23cf77f03afc9af7015e6e5acd43b652f166c88",
                                4973, "5efc0ccf7529f3528996d46e0fac1f969f681d44a8e55bfa6236ff8841b5d52d"),
    "hi_IN-rohan-medium": (63221984, "e82106e40596a508ee0fabea75cdcd0386cb2a7df87a26e81aef9b08d79eb592",
                           6357, "1432f8a0649ffdd1ef43a78f2289028a5e2a9eecb9e4d3cb0071da26badc90ec"),
}
_ASR = "vosk-model-small-en-us-0.15"
_ASR_SHA = "30f26242c4eb449f948e42cb302dd7a686cb29a3423a8367f99ff41780942498"
_LAST = {}


def enabled():
    return os.environ.get("VANI_FAST_VOICE", "").lower() in ("true", "1", "on", "yes")


def folder():
    return Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Vani" / "voices" / "quick-v1"


def _asset(name, url, size, sha):
    from .natural_voice import _asset as verified
    return verified(folder(), name, source=url, check=(size, sha))


def _speaker(profile, hindi):
    female = profile.endswith("_female")
    if hindi:
        return "hi_IN-priyamvada-medium" if female else "hi_IN-rohan-medium"
    return "en_US-lessac-medium" if female else "en_US-ryan-medium"


@lru_cache(maxsize=2)
def _session(name):
    import onnxruntime as ort
    from kokoro_onnx.tokenizer import Tokenizer
    language, speaker, quality = name.split("-")
    base = f"https://huggingface.co/rhasspy/piper-voices/resolve/main/{language[:2]}/{language}/{speaker}/{quality}/"
    size, sha, n, digest = _VOICES[name]
    path = _asset(name + ".onnx", base + name + ".onnx", size, sha)
    cfg = _asset(name + ".onnx.json", base + name + ".onnx.json", n, digest)
    data = json.loads(cfg.read_text("utf-8"))
    so = ort.SessionOptions()
    so.intra_op_num_threads = min(4, os.cpu_count() or 2)
    so.inter_op_num_threads = 1
    so.log_severity_level = 3
    sess = ort.InferenceSession(str(path), so, providers=["CPUExecutionProvider"])
    return sess, Tokenizer(), data["phoneme_id_map"], data["audio"]["sample_rate"]


def synthesize(profile, text):
    import numpy as np
    from .natural_voice import PROFILES, RATE, _HINGLISH, _HINDI, _ROMAN, _phonemes
    style = PROFILES[profile]
    hindi = bool(_HINDI.search(text)) or len(set(_ROMAN.findall(text.lower())).intersection(_HINGLISH)) >= 2
    session, tokenizer, ids, rate = _session(_speaker(profile, hindi))
    ph = _phonemes(tokenizer, text)
    if not ph:
        return np.zeros(0, np.float32)
    tokens = ids["^"] + ids["_"]
    for symbol in unicodedata.normalize("NFD", ph):
        if symbol in ids:
            tokens.extend(ids[symbol])
            tokens.extend(ids["_"])
    tokens.extend(ids["$"])
    pitch = style.pitch
    speed = style.speed
    if profile.startswith("older"):
        pitch *= .96
    inputs = {"input": np.asarray([tokens], np.int64),
              "input_lengths": np.asarray([len(tokens)], np.int64),
              "scales": np.asarray([.58, .97 / speed, .62], np.float32)}
    x = session.run(None, inputs)[0].reshape(-1)
    peak = float(np.max(np.abs(x), initial=.01))
    voiced = np.flatnonzero(np.abs(x) > .008 * peak)
    if len(voiced):
        x = x[max(0, voiced[0] - 300):voiced[-1] + 650]
    if not x.size:
        return np.zeros(0, np.float32)
    audio = np.interp(np.arange(0, len(x), rate * pitch / RATE), np.arange(len(x)), x)
    audio = (audio * (.82 / peak)).astype(np.float32)
    audio.flags.writeable = False
    return audio


_SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def _number(s):
    if re.fullmatch(r"[0-9]{1,3}", s):
        return int(s)
    if s in _SMALL:
        return _SMALL.index(s)
    first, _, last = s.partition(" ")
    if first in _TENS and (not last or last in _SMALL[1:10]):
        return (_TENS.index(first) + 2) * 10 + (_SMALL.index(last) if last else 0)
    return None


def answer(text):
    """Closed set of harmless local answers. No evaluation, tools or external actions."""
    from .quick import _local_answer
    s = " ".join(text.lower().strip(" .,?!।").replace("’", "'").split())
    simple = _local_answer(s)
    if simple:
        return simple[1]
    if s in ("अभी कितने बजे हैं", "अभी टाइम क्या है", "टाइम क्या है", "कितने बजे हैं"):
        from datetime import datetime
        now = datetime.now()
        return f"अभी {now.hour % 12 or 12} बजकर {now.minute} मिनट हुए हैं।"
    m = re.fullmatch(r"(?:what is |what's |calculate |how much is )?([a-z0-9 ]{1,18}) (plus|minus|times|\+|-|×|\*) ([a-z0-9 ]{1,18})", s)
    if not m:
        return None
    a, b = _number(m[1]), _number(m[3])
    if a is None or b is None:
        return None
    value = a + b if m[2] in ("plus", "+") else (a - b if m[2] in ("minus", "-") else a * b)
    return f"That's {value:,}."


def output_settings(sd):
    """Prefer the current Windows speaker's shared-mode device, never switch endpoints."""
    if os.name != "nt" or not enabled():
        return {}
    try:
        name = sd.query_devices(kind="output")["name"]
        for i, device in enumerate(sd.query_devices()):
            if (device["max_output_channels"] and device["name"].startswith(name)
                    and sd.query_hostapis(device["hostapi"])["name"] == "Windows WASAPI"):
                return dict(device=i, extra_settings=sd.WasapiSettings(auto_convert=True))
    except Exception:
        pass
    return {}


def timing():
    return dict(_LAST)


def mark(last_word, recognized, first_sample, device_delay):
    global _LAST
    _LAST = {"recognition_ms": round(1000 * (recognized - last_word)),
             "first_audio_ms": round(1000 * (first_sample + device_delay - last_word)),
             "device_ms": round(1000 * device_delay),
             "at": int(time.time())}


def _vosk_path():
    dest = folder() / _ASR
    if (dest / ".verified").is_file() and (dest / ".verified").read_text("ascii") == _ASR_SHA:
        return dest
    archive = _asset(_ASR + ".zip", "https://alphacephei.com/vosk/models/" + _ASR + ".zip",
                     41205931, _ASR_SHA)
    with tempfile.TemporaryDirectory(dir=folder()) as d, zipfile.ZipFile(archive) as z:
        root = Path(d) / _ASR
        for name in z.namelist():
            if not (Path(d) / name).resolve().is_relative_to(root.resolve()):
                raise ValueError("Unexpected recognizer archive entry")
        z.extractall(d)
        (root / ".verified").write_text(_ASR_SHA, encoding="ascii")
        if not dest.exists():
            root.rename(dest)
    return dest


_GRAMMAR = json.dumps(["[unk]", "hey deep what time is it now what day is it today what is the date today",
                       "tell me the time what is the current time how much is calculate plus minus times",
                       " ".join(_SMALL + _TENS)])


class Predictor:
    """Continuously decode a small grammar on a separate thread. Results never become arbitrary commands."""

    def __init__(self, prepare):
        self.prepare = prepare
        self.ready = False
        self._q = queue.Queue(280)
        self.turn = 0
        self.match = None
        self.closed = False
        threading.Thread(target=self._run, name="deep-local-questions", daemon=True).start()

    def begin(self, pre, wake):
        self.reset()
        if self.ready:
            self._put("start", (pre, wake))

    def reset(self):
        self.turn += 1
        self.match = None

    def _put(self, action, arg):
        if self.ready:
            try:
                self._q.put_nowait((self.turn, action, arg))
            except queue.Full:
                self.reset()

    def feed(self, block, final):
        self._put("end" if final else "audio", block)

    def _run(self):
        try:
            import vosk
            from .listener import _pcm16, RATE
            from .voice import split_wake
            vosk.SetLogLevel(-1)
            model = vosk.Model(str(_vosk_path()))
            self.ready = True
            rec = None
            while not self.closed:
                try:
                    turn, action, arg = self._q.get(timeout=1)
                except queue.Empty:
                    continue
                if turn != self.turn:
                    continue
                if action == "start":
                    pre, wake = arg
                    rec = vosk.KaldiRecognizer(model, RATE, _GRAMMAR)
                    rec.SetWords(True)
                    rec.AcceptWaveform(_pcm16(pre))
                elif rec is not None:
                    rec.AcceptWaveform(_pcm16(arg))
                    if action != "end":
                        continue
                    result = json.loads(rec.FinalResult())
                    rec = None
                    raw = result.get("text", "")
                    words = result.get("result", [])
                    if not words or "[unk]" in raw or any(w.get("conf", 0) < .8 for w in words):
                        continue
                    called, query = split_wake(raw)
                    if wake and not (called and raw.startswith("hey deep ")):
                        continue
                    response = answer(query if called else raw)
                    if response and turn == self.turn:
                        self.match = (turn, raw)
                        # Keep decoding when a user appends another clause during synthesis.
                        threading.Thread(target=self.prepare, args=(response,), daemon=True).start()
        except Exception as exc:
            self.ready = False
            print(f"[voice] Local questions unavailable ({type(exc).__name__}). Normal recognition continues.")
