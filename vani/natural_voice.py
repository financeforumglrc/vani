"""Six local speech styles. No TTS API, credentials or per-utterance network calls."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import io
import os
from pathlib import Path
import time
from . import fast_voice
import re
import tempfile
import threading
import wave


@dataclass(frozen=True)
class Profile:
    label: str
    voice: str
    hindi: str
    blend: float
    speed: float
    pitch: float = 1.0


# The age labels describe delivery, not the actual ages of voice actors.
PROFILES = {
    "young_female": Profile("Young female · playful", "af_bella", "hf_alpha", .25, 1.03, 1.07),
    "young_male": Profile("Young male · lively", "am_puck", "hm_omega", .28, 1.03, 1.10),
    "adult_female": Profile("Middle-aged female · warm", "af_heart", "hf_alpha", .32, 1.0),
    "adult_male": Profile("Middle-aged male · relaxed", "am_michael", "hm_omega", .42, 1.0),
    "older_female": Profile("Older female · auntie", "bf_emma", "hf_beta", .35, .92, .95),
    "older_male": Profile("Older male · uncle", "bm_george", "hm_psi", .30, .94, .97),
}
DEFAULT = "adult_female"
ENGINES = {"natural": "Natural · on this PC", "gemini": "Gemini", "windows": "Windows", "piper": "Piper", "off": "Text only"}
RATE = 24000
ACKS = ("On it.", "Okay.", "Sure, doing that.")
PREVIEW = "Hey! कैसे हो? What shall we do today?"
_ROOT = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_FILES = {
    "kokoro-v1.0.int8.onnx": (92361271, "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
    "voices-v1.0.bin": (28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
}
_lock = threading.Lock()
_pending_lock = threading.Lock()
_pending: dict[tuple[str, str], Future] = {}


def greeting(first: str, language: str) -> str:
    if language == "hindi":
        return f"नमस्ते {first}! आज क्या करें?"
    if language == "hinglish":
        return f"Hey {first}! आज क्या करें?"
    return f"Hey {first}! What's on your mind?"


def requested_profile(text: str) -> str | None:
    """Recognize only a standalone voice selection, never an incidental mention."""
    key = re.sub(r"[\s_-]+", " ", text.lower().strip(" .?!।")).strip()
    match = re.fullmatch(r"(?:(?:switch to|change (?:your )?voice to|use|set) (?:a |the )?)?"
                         r"(young (?:male|female)|(?:middle aged|adult|old|older) (?:male|female)|"
                         r"(?:old )?(?:uncle|auntie|aunty)|boy|girl) (?:voice|आवाज़|आवाज)(?: please)?", key)
    if not match:
        return None
    name = match[1]
    if name.endswith(("aunty", "auntie", "uncle")):
        return "older_male" if name.endswith("uncle") else "older_female"
    if name in ("boy", "girl"):
        return "young_male" if name == "boy" else "young_female"
    age, gender = name.rsplit(" ", 1)
    return {"young": "young", "adult": "adult", "middle aged": "adult", "older": "older", "old": "older"}[age] + "_" + gender


def _asset(folder: Path, name: str, *, source=None, check=None) -> Path:
    """Only open pinned model bytes. A failed/cancelled download cannot poison the next launch."""
    path = folder / name
    size, digest = check or _FILES[name]
    if path.is_file() and path.stat().st_size == size:
        with path.open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                return path
    import requests
    folder.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=folder, delete=False)
    staging = Path(tmp.name)
    try:
        h = hashlib.sha256()
        with tmp, requests.get(source or _ROOT + name, stream=True, timeout=(6, 30)) as response:
            response.raise_for_status()
            for block in response.iter_content(256 * 1024):
                if tmp.tell() + len(block) > size:
                    raise ValueError("Unexpected voice pack size")
                h.update(block)
                tmp.write(block)
            if tmp.tell() != size or h.hexdigest() != digest:
                raise ValueError("Voice pack verification failed")
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)
    return path


@lru_cache(maxsize=1)
def _model():
    import onnxruntime as ort
    from kokoro_onnx import Kokoro
    folder = _folder()
    model, voices = (_asset(folder, name) for name in _FILES)
    options = ort.SessionOptions()
    options.intra_op_num_threads = min(4, os.cpu_count() or 2)
    options.inter_op_num_threads = 1
    options.log_severity_level = 3
    session = ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
    return Kokoro.from_session(session, str(voices))


_HINGLISH = dict(zip(
    "aaj abhi aap aapka aapki aapko aapke tum tumhara tumhe maine mujhe kaise kaisa kya kyun haan nahi "
    "nahiin hai hain ho gaya gayi gaye diya di kar karna karu karun kare karein raha rahi rahe "
    "chahiye theek thik bilkul chalo batao kholo khol ek aur kuch se mein liye karte hoon bhai".split(),
    "आज अभी आप आपका आपकी आपको आपके तुम तुम्हारा तुम्हें मैंने मुझे कैसे कैसा क्या क्यों हाँ नहीं "
    "नहीं है हैं हो गया गई गए दिया दी कर करना करूँ करूँ करें करें रहा रही रहे "
    "चाहिए ठीक ठीक बिल्कुल चलो बताओ खोलो खोल एक और कुछ से में लिए करते हूँ भाई".split(),
    strict=True,
))
_HINDI = re.compile(r"[\u0900-\u097f]")
_ROMAN = re.compile(r"\b[A-Za-z]+\b")
_NAME = re.compile(r"\bdeepanshu\b", re.I)


def _phonemes(tokenizer, text: str) -> str:
    # Translate common Roman Hindi spellings only in a Hindi context. Keep product
    # names in English and run the entire utterance through one speaker embedding.
    words = {w.lower() for w in _ROMAN.findall(text)}
    if _HINDI.search(text) or len(words.intersection(_HINGLISH)) >= 2:
        text = _ROMAN.sub(lambda m: _HINGLISH.get(m[0].lower(), m[0]), text)
    text = text.replace("।", ".").replace("’", "'")
    parts = []
    for part in re.split(r"(?i)(\bdeepanshu\b|[\u0900-\u097f]+(?:\s+[\u0900-\u097f]+)*)", text):
        part = part.strip()
        if not part:
            continue
        if _NAME.fullmatch(part):
            ph = "dˌiːpˈɑːnʃuː"
        elif not any(c.isalnum() for c in part):
            ph = part
        else:
            ph = tokenizer.phonemize(part, "hi" if _HINDI.search(part) else "en-us")
        parts.append(re.sub(r"\([a-z-]{2,6}\)", "", ph))
    return re.sub(r"\s+([,!.?:])", r"\1", " ".join(parts)).strip()


def chunks(text: str):
    """Prefer complete short sentences, then clauses. Never cut a decimal or drop the tail."""
    text = " ".join(text.split())
    limit = 28 if fast_voice.enabled() else 64
    while len(text) > limit:
        head = text[:limit + 1]
        breaks = [m.start() for m in re.finditer(r"(?<=[.!?।,;:])\s", head)]
        cut = next((n for n in breaks if n >= 12), head.rfind(" "))
        if cut <= 0:
            cut = limit
        yield text[:cut]
        text = text[cut:].lstrip()
        limit = 72 if fast_voice.enabled() else 128
    if text:
        yield text


def _folder() -> Path:
    return Path(os.getenv("LOCALAPPDATA") or Path.home()) / "Vani" / "voices" / "kokoro-v1"


def _static_path(profile: str, text: str) -> Path | None:
    # An explicit allowlist. No arbitrary conversation, user name or greeting goes on disk.
    if text not in (*ACKS, PREVIEW):
        return None
    version = "quick1" if fast_voice.enabled() else "v1"
    fingerprint = hashlib.sha256(f"{version}/{PROFILES[profile]}/{text}".encode()).hexdigest()[:24]
    return _folder() / "clips" / (fingerprint + ".pcm")


def _save_static(path: Path, audio) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (audio * 32767).astype("<i2").tobytes()
    f = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(hashlib.sha256(raw).digest())
            f.write(raw)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


@lru_cache(maxsize=24)
def _clip(profile: str, text: str):
    import numpy as np
    path = _static_path(profile, text)
    if path:
        try:
            if 32 < path.stat().st_size <= 32 + 2 * RATE * 10:
                raw = path.read_bytes()
                if len(raw) % 2 == 0 and hashlib.sha256(raw[32:]).digest() == raw[:32]:
                    audio = np.frombuffer(raw[32:], "<i2").astype(np.float32) / 32767.
                    audio.flags.writeable = False
                    return audio
        except OSError:
            pass
    with _lock:
        audio = _synthesize(profile, text)
    if path:
        try:
            _save_static(path, audio)
        except OSError:
            pass  # Read-only install or low disk space. Playback still works.
    return audio


def _synthesize(profile: str, text: str):
    import numpy as np
    if fast_voice.enabled():
        return fast_voice.synthesize(profile, text)
    p = PROFILES[profile]
    engine = _model()
    style = engine.get_voice_style(p.voice) * (1 - p.blend) + engine.get_voice_style(p.hindi) * p.blend
    ph = _phonemes(engine.tokenizer, text)
    if not ph:
        return np.zeros(0, np.float32)
    audio, rate = engine.create(ph, voice=style, speed=p.speed, is_phonemes=True)
    if rate != RATE:
        raise ValueError("Unexpected voice pack sample rate")
    if p.pitch != 1 and len(audio):
        audio = np.interp(np.arange(0, len(audio), p.pitch), np.arange(len(audio)), audio)
    audio = np.clip(audio, -1, 1).astype(np.float32)
    fade = min(100, len(audio) // 2)
    if fade:
        ramp = np.linspace(0., 1., fade, dtype=np.float32)
        audio[:fade] *= ramp
        audio[-fade:] *= ramp[::-1]
    audio.flags.writeable = False
    return audio


def render(profile: str, text: str):
    # A startup greeting can be requested before its background render finishes.
    # Share only that work. Cached acknowledgements must not wait for another clip.
    key = profile, text
    with _pending_lock:
        job = _pending.get(key)
        owner = job is None
        if owner:
            job = _pending[key] = Future()
    if not owner:
        return job.result()
    try:
        audio = _clip(profile, text)
        job.set_result(audio)
        return audio
    except BaseException as exc:
        job.set_exception(exc)
        raise
    finally:
        with _pending_lock:
            _pending.pop(key, None)


def warm_model(profile=DEFAULT):
    if fast_voice.enabled():
        # A disk cache hit must not leave first-time synthesis cold.
        for phrase in ("Hi!", "नमस्ते!"):
            render(profile, phrase)
        return
    with _lock:
        _model()


def preview(profile: str) -> bytes:
    if profile not in PROFILES:
        raise ValueError("Unknown voice profile")
    audio = render(profile, PREVIEW)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, RATE, 0, "NONE", ""))
        wav.writeframes((audio * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def play(profile: str, text: str, stop: threading.Event, speaking: threading.Event, ready=None, timing=None) -> None:
    """Generate just one chunk ahead while playing. No global sounddevice stop/play."""
    import numpy as np
    import sounddevice as sd
    parts = iter(chunks(text))
    first = next(parts, None)
    if not first or stop.is_set():
        return
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="deep-speech")
    def enqueue(part):
        if ready is not None and part in ready:
            return pool.submit(ready.get, part)
        return pool.submit(render, profile, part)
    pending = enqueue(first)
    stream = None
    try:
        while not stop.is_set():
            try:
                audio = pending.result(timeout=.05)
            except TimeoutError:
                if pending.done():
                    pending.result()  # propagate an actual synthesis timeout
                continue
            if stop.is_set():
                return
            following = next(parts, None)
            if following:
                pending = enqueue(following)
            if len(audio):
                if stream is None:
                    params = dict(samplerate=RATE, channels=1, dtype="float32", latency="low")
                    extra = fast_voice.output_settings(sd)
                    try:
                        stream = sd.OutputStream(**params, **extra)
                    except Exception:
                        if not extra:
                            raise
                        stream = sd.OutputStream(**params)
                    speaking.set()
                    stream.start()
                for pos in range(0, len(audio), 960):
                    if stop.is_set():
                        return
                    frame = audio[pos:pos + 960]
                    if timing:
                        voiced = np.flatnonzero(np.abs(frame) > .008)
                        if len(voiced):
                            fast_voice.mark(*timing, time.perf_counter() + voiced[0] / RATE,
                                            float(stream.latency))
                            timing = None
                    stream.write(frame)
                if following and not stop.is_set():
                    stream.write(np.zeros(2400, dtype=np.float32))
            if not following:
                if stream is not None and not stop.is_set():
                    stream.stop()
                return
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
        if stream is not None:
            stream.close()
