"""Owner voice print (0.18.0): lightweight local speaker check with NumPy only.

Enroll once ("enroll my voice" from the portal or the voice command); after that, when the voiceprint feature is on,
the local wake listener only wakes Deep for a voice close to the enrolled print (cosine similarity of log-mel
spectral statistics above ``VANI_VOICEPRINT_THRESHOLD``, default 0.80). Audio is never saved — only the averaged
feature vector in %LOCALAPPDATA%\\Vani\\voiceprint.json, which stays on this PC.
"""
from __future__ import annotations

import json
import os
import threading
import time

import numpy as np

from .vault import data_dir

FILE = data_dir() / "voiceprint.json"
SR = 16000
_LOCK = threading.RLock()

# ---- small mel filterbank (24 bands, 80..7600 Hz) ----
_NFFT, _WIN, _HOP = 512, 400, 160
_MELS = 24


def _mel(f):
    return 2595.0 * np.log10(1.0 + np.asarray(f, dtype=np.float64) / 700.0)


def _hz(m):
    return 700.0 * (10.0 ** (np.asarray(m, dtype=np.float64) / 2595.0) - 1.0)


def _fbank() -> np.ndarray:
    freqs = np.linspace(80.0, 7600.0, _MELS + 2)
    bins = np.floor((_NFFT + 1) * _hz(_mel(freqs)) / SR).astype(int)
    fb = np.zeros((_MELS, _NFFT // 2 + 1), dtype=np.float32)
    for i in range(1, _MELS + 1):
        l, c, r = bins[i - 1], max(bins[i], bins[i - 1] + 1), max(bins[i + 1], bins[i] + 2)
        c, r = min(c, _NFFT // 2), min(r, _NFFT // 2 + 1)
        if c > l:
            fb[i - 1, l:c] = (np.arange(l, c) - l) / max(1, c - l)
        if r > c:
            fb[i - 1, c:r] = (r - np.arange(c, r)) / max(1, r - c)
    return fb


_FB = _fbank()
_HANN = np.hanning(_WIN).astype(np.float32)


def embed(audio, sr: int = SR) -> np.ndarray:
    """48-dim log-mel mean/std feature vector (L2-normalised) for the voiced part of a recording."""
    x = np.asarray(audio, dtype=np.float32).reshape(-1)
    if sr != SR and sr > 0:
        n = int(round(len(x) * SR / sr))
        x = np.interp(np.linspace(0, len(x) - 1, max(1, n)), np.arange(len(x)), x).astype(np.float32)
    if len(x) < _WIN:
        x = np.pad(x, (0, _WIN - len(x)))
    x = x - float(np.mean(x))
    scale = float(np.sqrt(np.mean(x * x))) or 1.0
    x = x / scale
    n_frames = 1 + (len(x) - _WIN) // _HOP
    if n_frames < 1:
        return np.zeros(2 * _MELS, dtype=np.float32)
    idx = np.arange(_WIN)[None, :] + _HOP * np.arange(n_frames)[:, None]
    frames = x[idx] * _HANN
    spec = np.abs(np.fft.rfft(frames, n=_NFFT, axis=1)).astype(np.float32) ** 2
    mel = np.log1p(np.maximum(0.0, spec @ _FB.T))
    energy = np.mean(frames ** 2, axis=1)
    cut = float(np.percentile(energy, 35))
    voiced = mel[energy >= cut] if np.any(energy >= cut) else mel
    feat = np.concatenate([np.mean(voiced, axis=0), np.std(voiced, axis=0)])
    n = float(np.linalg.norm(feat))
    return feat / n if n > 1e-9 else feat


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=np.float32).reshape(-1), np.asarray(b, dtype=np.float32).reshape(-1)
    if a.size == 0 or a.size != b.size:
        return 0.0
    na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
    return float(np.dot(a, b) / (na * nb)) if na > 1e-9 and nb > 1e-9 else 0.0


def threshold() -> float:
    try:
        return float(os.environ.get("VANI_VOICEPRINT_THRESHOLD", "0.80"))
    except ValueError:
        return 0.80


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and isinstance(d.get("vector"), list) else {}
    except Exception:
        return {}


def enrolled() -> bool:
    return bool(_load().get("vector"))


def status() -> dict:
    d = _load()
    return {"enrolled": bool(d.get("vector")), "samples": int(d.get("samples", 0)),
            "enrolled_at": d.get("enrolled_at", ""), "threshold": threshold(),
            "required": required()}


def enroll(samples) -> dict:
    """Enroll from one or more recordings (1-D float arrays, 16 kHz) — stores the averaged feature vector only."""
    vecs = [embed(s) for s in (samples if isinstance(samples, (list, tuple)) else [samples]) if len(s) >= 1200]
    if not vecs:
        raise ValueError("No voice samples were long enough to enroll.")
    mean = np.mean(np.stack(vecs), axis=0)
    n = float(np.linalg.norm(mean))
    if n < 1e-9:
        raise ValueError("Could not extract a voice print from those samples.")
    mean = (mean / n).astype(np.float32)
    d = {"vector": [round(float(x), 6) for x in mean], "samples": len(vecs),
         "enrolled_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    os.replace(tmp, FILE)
    return status()


def clear() -> bool:
    try:
        if FILE.exists():
            FILE.unlink()
            return True
    except OSError:
        pass
    return False


def similarity(audio) -> float:
    d = _load()
    if not d.get("vector"):
        return 0.0
    return round(cosine(embed(audio), d["vector"]), 4)


def verify(audio) -> tuple[bool, float]:
    d = _load()
    if not d.get("vector"):
        return True, 1.0
    sim = cosine(embed(audio), d["vector"])
    return sim >= threshold(), round(float(sim), 4)


def required(env=None) -> bool:
    """True when an enrolled voice print should gate wake-word wakes."""
    from . import features
    get = env if callable(env) else (env or os.environ).get
    try:
        if not features.on("voiceprint", env=get):
            return False
    except Exception:
        pass
    val = get("VANI_VOICEPRINT_REQUIRE") if callable(get) else (env or {}).get("VANI_VOICEPRINT_REQUIRE")
    if str(val or "").strip().lower() in ("0", "off", "false", "no"):
        return False
    return enrolled()


def capture(seconds: float = 4.0) -> np.ndarray:
    """Record from the default microphone at 16 kHz mono (local; used for portal enrollment)."""
    import sounddevice as sd
    n = int(max(1.0, float(seconds)) * SR)
    rec = sd.rec(n, samplerate=SR, channels=1, dtype="float32")
    sd.wait()
    return np.asarray(rec, dtype=np.float32).reshape(-1)


def enroll_from_mic(seconds: float = 4.0) -> dict:
    audio = capture(seconds)
    if float(np.sqrt(np.mean(audio ** 2))) < 0.002:
        raise ValueError("The microphone was silent — speak normally and try again.")
    return enroll([audio])


def handle_wake(audio) -> tuple[bool, float]:
    """Wake check used by the listener: always allowed when no print is enrolled or the feature is off."""
    if not required():
        return True, 1.0
    return verify(audio)
