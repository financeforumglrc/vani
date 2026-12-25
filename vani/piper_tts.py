"""Optional local neural TTS with Piper (0.46.0 — Tier 2 voice).

Nothing is bundled or downloaded automatically. Put `piper.exe` + a voice model (e.g. hi_IN-pratham-medium.onnx
and its .onnx.json) in %LOCALAPPDATA%\\Vani\\tts\\piper\\, or point env vars:
  VANI_PIPER_BIN    full path to piper.exe (or leave empty if on PATH)
  VANI_PIPER_VOICE  voice model name/path (e.g. hi_IN-pratham-medium.onnx)
Then set VANI_TTS=piper (or engine "piper") — voice.Mouth plays the synthesized WAV locally; if Piper is missing
the speaker reports a clear setup hint and falls back to the Windows SAPI voice (or stays silent when engine=piper).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import wave
from pathlib import Path

from .vault import data_dir

_LOCK = threading.Lock()


def piper_dir() -> Path:
    d = data_dir() / "tts" / "piper"
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return d


def find_bin() -> str:
    env = (os.environ.get("VANI_PIPER_BIN") or "").strip().strip('"')
    if env and Path(env).is_file():
        return str(Path(env))
    cand = piper_dir() / ("piper.exe" if os.name == "nt" else "piper")
    if cand.is_file():
        return str(cand)
    return shutil.which("piper") or shutil.which("piper.exe") or ""


def find_voice() -> str:
    env = (os.environ.get("VANI_PIPER_VOICE") or "").strip().strip('"')
    if env:
        p = Path(env)
        if p.is_file():
            return str(p)
        q = piper_dir() / (env if env.lower().endswith(".onnx") else env + ".onnx")
        if q.is_file():
            return str(q)
        return ""
    d = piper_dir()
    try:
        models = sorted(d.glob("*.onnx"))
    except OSError:
        models = []
    if not models:
        return ""
    for pref in ("hi_in", "hi-", "hindi", "hinglish", "en_in", "en-in", "en_us", "en-us"):
        for m in models:
            if pref in m.name.lower():
                return str(m)
    return str(models[0])


def available() -> dict:
    b, v = find_bin(), find_voice()
    return {"ok": bool(b and v), "bin": b, "voice": v, "dir": str(piper_dir())}


def setup_hint() -> str:
    return (f"Piper local TTS setup: piper.exe + voice model (.onnx + .onnx.json) rakho {piper_dir()} me, "
            "ya VANI_PIPER_BIN / VANI_PIPER_VOICE env set karo, phir VANI_TTS=piper. "
            "Hindi/Hinglish voice ke liye hi_IN model chuno (e.g. hi_IN-pratham-medium.onnx).")


def summary() -> str:
    a = available()
    if a["ok"]:
        return f"Local neural TTS (Piper) ready: {Path(a['bin']).name} + {Path(a['voice']).name}. VANI_TTS=piper se on."
    miss = []
    if not a["bin"]:
        miss.append("piper binary")
    if not a["voice"]:
        miss.append("voice model (.onnx)")
    return "Local neural TTS (Piper) not set up — missing: " + ", ".join(miss) + ". " + setup_hint()


def synthesize(text: str, out_wav: str | Path | None = None, timeout: float = 45.0) -> Path:
    """Run Piper locally: text (stdin) → 16-bit mono WAV. Raises RuntimeError with a setup hint on failure."""
    clean = " ".join(str(text or "").split())
    if not clean:
        raise ValueError("text khali hai")
    a = available()
    if not a["ok"]:
        raise RuntimeError(summary())
    d = piper_dir()
    with _LOCK:
        idx = getattr(synthesize, "_n", 0) + 1
        synthesize._n = idx
    out = Path(out_wav) if out_wav else d / f"say-{os.getpid()}-{idx}-{threading.get_ident()}.wav"
    args = [a["bin"], "--model", a["voice"], "--output_file", str(out)]
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        cp = subprocess.run(args, input=clean.encode("utf-8"), capture_output=True, timeout=timeout, **kwargs)
    except FileNotFoundError as e:
        raise RuntimeError(f"Piper binary nahi chala: {e}. {setup_hint()}")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Piper {timeout:.0f}s me finish nahi hua.")
    if cp.returncode != 0 or not out.is_file() or out.stat().st_size < 100:
        err = (cp.stderr or cp.stdout or b"").decode("utf-8", "replace").strip()[:200]
        raise RuntimeError(f"Piper failed (code {cp.returncode}): {err or 'no output'}. {setup_hint()}")
    return out


def read_wav(path: str | Path):
    """Read a 16-bit PCM WAV → (float32 mono numpy array in -1..1, sample_rate)."""
    import numpy as np
    with wave.open(str(path), "rb") as w:
        ch = w.getnchannels()
        sw = w.getsampwidth()
        sr = w.getframerate()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise RuntimeError(f"Unsupported WAV sample width {sw} (need 16-bit PCM)")
    a = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, int(sr)


def reset_for_tests() -> None:
    synthesize._n = 0
