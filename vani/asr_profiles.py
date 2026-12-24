"""0.40.0 local multilingual ASR profiles for the desktop-upgrade fast path.

Commands in the new mode use a warm local faster-whisper multilingual CPU INT8 profile by default (``base`` or
``small``, never the ``.en`` English-only weights), with a push-to-talk fallback independent of wake-word models.
An optional whisper.cpp Vulkan profile can be selected once a Vulkan-enabled binary and model are verified on the
actual PC; it falls back to the CPU profile on any failure. Gemini Live conversation remains selectable separately
and is not the command path.

Hardware latency numbers are measured on the user's PC via :func:`benchmark_profile`; nothing here claims a
Speed-match with another app without those measurements.
"""
from __future__ import annotations

import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

PROFILES: dict[str, dict] = {
    "fast_cpu": {
        "id": "fast_cpu", "label": "Local faster-whisper multilingual CPU INT8 (warm)",
        "engine": "faster_whisper", "model": "small", "model_alt": "base", "device": "cpu", "compute_type": "int8",
        "beam_size": 1, "language": "auto", "multilingual_only": True,
        "endpoint_ms_short": [300, 500], "endpoint_ms_long": [700, 1200], "push_to_talk": True,
    },
    "vulkan": {
        "id": "vulkan", "label": "whisper.cpp Vulkan multilingual (long-lived process; falls back to fast_cpu)",
        "engine": "whisper_cpp_vulkan", "model": "base", "binary_env": "VANI_WHISPER_CLI",
        "model_env": "VANI_WHISPER_GGML", "beam_size": 1, "language": "auto", "multilingual_only": True,
        "endpoint_ms_short": [300, 500], "endpoint_ms_long": [700, 1200], "push_to_talk": True,
        "requires_verified_device": True,
    },
    "conversation": {
        "id": "conversation", "label": "Gemini Live conversation (selectable; not the local command path)",
        "engine": "gemini_live", "local": False, "multilingual_only": False, "push_to_talk": True,
    },
}


def active(env=None) -> dict:
    get = env if callable(env) else (env or os.environ).get
    pid = str(get("VANI_ASR_PROFILE") or "fast_cpu").strip().lower()
    prof = dict(PROFILES.get(pid) or PROFILES["fast_cpu"])
    if pid not in PROFILES:
        prof["fallback_reason"] = f"unknown profile {pid!r}; using fast_cpu"
    return prof


def multilingual_model(name: str, profile: dict | None = None) -> str:
    """Never select an English-only ``.en`` whisper model in the upgrade fast path."""
    p = profile or active()
    model = str(name or "small").strip()
    model = model[:-3] if model.endswith(".en") else model
    if model not in ("base", "small", "medium", "large-v3", "large-v3-turbo"):
        model = str(p.get("model") or "small")
    return model


def faster_whisper_kwargs(profile: dict | None = None, env=None) -> dict:
    p = profile or active(env)
    return {"model_size": multilingual_model(str(p.get("model") or "small"), p),
            "device": str(p.get("device") or "cpu"), "compute_type": str(p.get("compute_type") or "int8"),
            "beam_size": int(p.get("beam_size") or 1), "language": "auto" if p.get("language") == "auto" else p.get("language"),
            "vad_filter": True}


def push_to_talk_available() -> bool:
    return True  # uses the local Ears recorder without wake-model dependency


def vulkan_ready(env=None) -> tuple[bool, str]:
    get = env if callable(env) else (env or os.environ).get
    binary = str(get("VANI_WHISPER_CLI") or "").strip()
    model = str(get("VANI_WHISPER_GGML") or "").strip()
    if not binary or not Path(binary).is_file():
        return False, "whisper.cpp Vulkan binary not configured (VANI_WHISPER_CLI)"
    if not model or not Path(model).is_file():
        return False, "whisper.cpp GGML model not configured (VANI_WHISPER_GGML)"
    try:
        out = subprocess.run([binary, "--help"], capture_output=True, text=True, timeout=5).stdout.lower()
        if "vulkan" not in out:
            return False, "whisper.cpp binary has no Vulkan support listed"
    except Exception as e:
        return False, f"whisper.cpp check failed: {type(e).__name__}"
    return True, "configured"


def transcribe_external(profile: dict, audio_path: str, env=None, timeout: float = 60.0) -> dict:
    """Run whisper.cpp CLI for the Vulkan profile; caller falls back to fast_cpu if ok is False."""
    ok, why = vulkan_ready(env)
    if profile.get("id") != "vulkan":
        return {"ok": False, "fallback": "fast_cpu", "error": "not vulkan profile"}
    if not ok:
        return {"ok": False, "fallback": "fast_cpu", "error": why}
    get = env if callable(env) else (env or os.environ).get
    binary, model = str(get("VANI_WHISPER_CLI")), str(get("VANI_WHISPER_GGML"))
    t0 = time.perf_counter()
    try:
        r = subprocess.run([binary, "-m", model, "-f", str(audio_path), "-l", "auto", "-nt", "--output-json-full"],
                           capture_output=True, text=True, timeout=timeout)
        txt = r.stdout.strip()
        return {"ok": r.returncode == 0, "text": txt, "seconds": round(time.perf_counter() - t0, 3),
                "backend": "whisper_cpp_vulkan", "fallback": "" if r.returncode == 0 else "fast_cpu"}
    except Exception as e:
        return {"ok": False, "fallback": "fast_cpu", "error": f"{type(e).__name__}: {str(e)[:120]}"}


def benchmark_profile(profile: dict, samples: list[str], transcribe, *, warmups: int = 1) -> dict:
    """Measure cold/warm latency with an injected transcribe(audio)->str/text function (mock or real)."""
    times: list[float] = []
    outputs: list[str] = []
    cold = None
    for i in range(max(0, int(warmups))):
        transcribe(samples[0] if samples else "")
    for s in samples:
        t0 = time.perf_counter()
        txt = transcribe(s)
        dt = (time.perf_counter() - t0) * 1000.0
        if cold is None:
            cold = dt
        times.append(dt)
        outputs.append(str(txt))
    times_sorted = sorted(times)
    p95 = times_sorted[min(len(times_sorted) - 1, int(round(0.95 * (len(times_sorted) - 1))))] if times_sorted else 0.0
    return {"profile": profile.get("id"), "samples": len(samples), "cold_ms": round(cold or 0.0, 2),
            "warm_p50_ms": round(statistics.median(times), 2) if times else 0.0,
            "warm_p95_ms": round(p95, 2), "outputs": outputs}


def save_benchmark(result: dict) -> Path:
    from .vault import data_dir
    folder = data_dir() / "asr"; folder.mkdir(parents=True, exist_ok=True)
    path = folder / "benchmark-latest.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
