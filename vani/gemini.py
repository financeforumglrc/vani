"""Gemini helpers: pick the newest model the key can use, and speak with Gemini's voices."""
from __future__ import annotations

import base64
import re
import time

import numpy as np
import requests

API = "https://generativelanguage.googleapis.com/v1beta"
TTS_RATE = 24000  # Gemini TTS returns 16-bit mono PCM at 24 kHz

# 0.50.0: TTS prompt + quota memory.
# Gemini TTS reads a bare style descriptor aloud ("soft, warm, playful ..."), which made every reply start
# with the voice-style words. The style is now always one spoken instruction that ends with a colon and
# the exact line ("Speak in a soft, warm ... accent: <text>") — the model speaks only the text after it.
_TTS_VERB = re.compile(r"^(?:speak|say|read|talk|narrate|whisper|deliver|recite|sound|use|voice|act|respond)\b", re.I)
_TTS_RATE_LIMITED: dict[str, float] = {}  # model -> epoch until which we skip it after a 429
_TTS_COOLDOWN_S = 300.0


def tts_prompt(style: str, text: str) -> str:
    """One imperative instruction + ':' + text for Gemini TTS (never a bare descriptor list)."""
    s = " ".join(str(style or "").split()).strip(" :;,-.")
    s = re.sub(r"^(?:voice|tone|style|accent)\s*[:=-]\s*", "", s, flags=re.I)
    if not s or s.lower() in ("normal", "default", "none"):
        return text
    low = s.lower()
    if _TTS_VERB.match(s):
        head = s
    elif low.startswith(("in ", "with ", "using ", "as ")):
        head = "Speak " + s
    else:
        head = "Speak in a " + s
    return f"{head}: {text}"


def _tts_lite(model: str) -> str:
    return model.replace("-flash-tts", "-flash-lite-tts") if "flash-tts" in model else model

# Gemini's prebuilt voices: name -> (female/male, character)
VOICES = {
    "Kore": ("female", "firm"), "Zephyr": ("female", "bright"), "Leda": ("female", "youthful"),
    "Aoede": ("female", "breezy"), "Callirrhoe": ("female", "easy-going"), "Autonoe": ("female", "bright"),
    "Despina": ("female", "smooth"), "Erinome": ("female", "clear"), "Laomedeia": ("female", "upbeat"),
    "Achernar": ("female", "soft"), "Gacrux": ("female", "mature"), "Pulcherrima": ("female", "forward"),
    "Vindemiatrix": ("female", "gentle"), "Sulafat": ("female", "warm"),
    "Puck": ("male", "upbeat"), "Charon": ("male", "informative"), "Fenrir": ("male", "excitable"),
    "Orus": ("male", "firm"), "Enceladus": ("male", "breathy"), "Iapetus": ("male", "clear"),
    "Umbriel": ("male", "easy-going"), "Algieba": ("male", "smooth"), "Algenib": ("male", "gravelly"),
    "Rasalgethi": ("male", "informative"), "Alnilam": ("male", "firm"), "Schedar": ("male", "even"),
    "Achird": ("male", "friendly"), "Zubenelgenubi": ("male", "casual"), "Sadachbia": ("male", "lively"),
    "Sadaltager": ("male", "knowledgeable"),
}


def list_models(api_key: str) -> list[str]:
    names, token = [], None
    while True:
        r = requests.get(f"{API}/models", headers={"x-goog-api-key": api_key},
                         params={"pageSize": 1000, **({"pageToken": token} if token else {})}, timeout=15)
        r.raise_for_status()
        data = r.json()
        names += [m["name"].removeprefix("models/") for m in data.get("models", [])]
        token = data.get("nextPageToken")
        if not token:
            return names


def _version(name: str) -> tuple:
    m = re.match(r"gemini-(\d+)(?:\.(\d+))?", name)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)


def pick_latest(names: list[str], kind: str = "chat") -> str | None:
    """Newest Flash model for the agent (fast and cheap per step), or newest TTS model for the voice."""
    if kind == "lite":  # fast model for listening
        pool = [n for n in names if re.match(r"gemini-\d", n) and n.endswith("flash-lite")]
        pool.sort(key=_version, reverse=True)
        return pool[0] if pool else None
    if kind == "tts":
        pool = [n for n in names if n.startswith("gemini-") and "tts" in n]
        pool.sort(key=lambda n: (_version(n), "flash" in n, "preview" not in n), reverse=True)
    else:
        bad = ("lite", "tts", "image", "audio", "live", "embedding", "thinking", "exp", "native", "computer")
        pool = [n for n in names if re.match(r"gemini-\d", n) and "flash" in n and not any(b in n for b in bad)]
        # newest version first; for the same version prefer the stable name, then the plain alias
        pool.sort(key=lambda n: (_version(n), "preview" not in n, -len(n)), reverse=True)
    return pool[0] if pool else None


class GeminiVoice:
    """Turns text into natural speech with a Gemini TTS model."""

    def __init__(self, api_key: str, model: str, voice: str = "Kore", style: str = ""):
        self.api_key, self.model, self.voice, self.style = api_key, model, voice, style

    def synth(self, text: str) -> np.ndarray:
        # 0.50.0: style is always an imperative instruction ending with ':' (bare descriptors were read aloud),
        # and a model that just returned 429 is skipped for a few minutes instead of paying a failed round-trip
        # on every reply (the primary TTS model is rate-limited on free keys; Lite answers immediately).
        body = {
            "contents": [{"parts": [{"text": tts_prompt(self.style, text)}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self.voice}}},
            },
        }
        lite = _tts_lite(self.model)
        now = time.time()
        order = [self.model]
        if lite != self.model:
            if _TTS_RATE_LIMITED.get(self.model, 0.0) > now:
                order = [lite]  # known rate-limited right now: go straight to Lite (no wasted call)
            else:
                order = [self.model, lite]
        last = None
        for i, model in enumerate(order):
            r = requests.post(f"{API}/models/{model}:generateContent", json=body,
                              headers={"x-goog-api-key": self.api_key}, timeout=30)
            if r.status_code == 429 and i + 1 < len(order):
                if _TTS_RATE_LIMITED.get(model, 0.0) <= now:
                    print(f"[voice] {model} is rate-limited; using {order[i + 1]}")
                _TTS_RATE_LIMITED[model] = now + _TTS_COOLDOWN_S
                last = r
                continue
            if r.status_code != 429:
                _TTS_RATE_LIMITED.pop(model, None)  # it works again: try it first next time
            r.raise_for_status()
            part = r.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
            return pcm_from(base64.b64decode(part["data"]))
        if last is not None:
            last.raise_for_status()
        raise RuntimeError("Gemini voice: no TTS model available")


def pcm_from(raw: bytes) -> np.ndarray:
    """The speech samples, whether Gemini sent bare 16-bit PCM or a whole WAV file.

    A WAV file has a header in front and may have extra chunks (file info) after the sound; played as
    audio those are a click at the start and a loud buzz after Deep stops talking. Only the 'data' chunk
    is sound, resampled to TTS_RATE if the file says another rate.
    """
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        return np.frombuffer(raw[: len(raw) // 2 * 2], dtype=np.int16)
    import struct
    pos, rate, data = 12, TTS_RATE, b""
    while pos + 8 <= len(raw):
        cid, size = raw[pos:pos + 4], struct.unpack("<I", raw[pos + 4:pos + 8])[0]
        body = raw[pos + 8: pos + 8 + size] if size != 0xFFFFFFFF else raw[pos + 8:]
        if cid == b"fmt " and len(body) >= 8:
            rate = struct.unpack("<I", body[4:8])[0]
        elif cid == b"data":
            data = body
        pos += 8 + size + (size & 1)
    audio = np.frombuffer(data[: len(data) // 2 * 2], dtype=np.int16)
    if rate != TTS_RATE and len(audio):
        n = int(len(audio) * TTS_RATE / rate)
        audio = np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.int16)
    return audio


class GeminiEars:
    """Speech-to-text with Gemini: any language (Hindi, English, Bhojpuri, Hinglish...), in its own script."""

    PROMPT = ("Transcribe this voice command exactly as spoken, in the language and script it was spoken in "
              "(Hindi and Bhojpuri in Devanagari, English in Latin letters, mixed Hinglish as spoken without "
              "translating it). Keep names, apps, sites and numbers correctly spelled: Deep, Deepanshu, SenseNova, "
              "OpenCode, OpenRouter, WhatsApp, Telegram, Gmail, YouTube, UPI, GST, antakshari, shayari. If it "
              "starts with the wake phrase 'Hey Deep' or 'Deep', leave that "
              "out. Output only the words of the command, nothing else. If there is no speech, output nothing.")

    def __init__(self, api_key: str, model: str, timeout: float = 10):
        self.api_key, self.model, self.timeout = api_key, model, timeout

    def transcribe(self, audio: np.ndarray, rate: int = 16000) -> str:
        import io
        import wave
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        body = {"contents": [{"parts": [
            {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(buf.getvalue()).decode()}},
            {"text": self.PROMPT}]}],
            "generationConfig": {"temperature": 0}}
        r = requests.post(f"{API}/models/{self.model}:generateContent", json=body,
                          headers={"x-goog-api-key": self.api_key}, timeout=self.timeout)
        r.raise_for_status()
        parts = r.json()["candidates"][0]["content"].get("parts", [])
        return " ".join(p.get("text", "") for p in parts).strip()


_NON_LATIN = re.compile(r"[\u0900-\u0DFF\u0600-\u06FF]")  # Indian scripts, Urdu


def needs_english(text: str) -> bool:
    return bool(_NON_LATIN.search(text or ""))


def to_english(api_key: str, model: str, text: str, timeout: float = 6) -> str:
    """Hindi / Bhojpuri / mixed speech -> natural English, keeping names, sites and numbers."""
    body = {"contents": [{"parts": [{"text": text}]}],
            "systemInstruction": {"parts": [{"text":
                "Translate the user's spoken command into natural, correctly spelled English suitable for an "
                "assistant to execute. Keep names (Deepanshu, Deep), website and app names (WhatsApp, "
                "Telegram, OpenCode, YouTube), email addresses and numbers exactly. For Hindi/Hinglish commands keep "
                "the exact intent and actions; don't add or drop anything; if already English, just fix spelling and "
                "punctuation. Output only the English sentence."}]},
            "generationConfig": {"temperature": 0}}
    r = requests.post(f"{API}/models/{model}:generateContent", json=body,
                      headers={"x-goog-api-key": api_key}, timeout=timeout)
    r.raise_for_status()
    parts = r.json()["candidates"][0]["content"].get("parts", [])
    return " ".join(p.get("text", "") for p in parts).strip() or text
