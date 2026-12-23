"""Deep Doctor (self health check) + Self-Benchmark (offline task suite with saved history).

Doctor checks keys/configuration, installed modules, Chrome bridge port, microphone, whisper wake model cache,
camera (only with live=True), disk space, data folder, vault, OCR engine, system-audio loopback, plugins,
feature switches and local servers. Never prints API keys. CLI: python -m vani --doctor [--live].

Benchmark runs a fast deterministic local suite (routing, provider chain, vault, symbol extraction, table
parsing, trust rules, encryption round-trip, action extraction...) with no network or paid AI calls, and
stores score history in %LOCALAPPDATA%\\Vani\\benchmark.json.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import tempfile
import time
from pathlib import Path

from . import features
from .vault import data_dir

BENCH_FILE = data_dir() / "benchmark.json"
ICONS = {"ok": "OK  ", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}


def _check(name: str, status: str, detail: str = "", fix: str = "") -> dict:
    return {"name": name, "status": status, "detail": detail[:300], "fix": fix[:300]}


def _has(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:
        return False


def _bridge_open(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=0.35):
            return True
    except Exception:
        return False


def _whisper_cache() -> str:
    roots = [Path.home() / ".cache" / "huggingface" / "hub", Path(os.environ.get("HF_HOME", "")) / "hub"
             if os.environ.get("HF_HOME") else None]
    for r in roots:
        if r and r.is_dir():
            for p in r.iterdir():
                if "faster-whisper" in p.name.lower() and p.is_dir():
                    return p.name
    return ""


def run_checks(live: bool = False) -> list[dict]:
    checks: list[dict] = []
    import sys
    checks.append(_check("Python", "ok" if sys.version_info >= (3, 10) else "fail",
                         f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"))
    # packages
    need = ["openai", "PySide6", "requests", "dotenv", "numpy", "pypdf", "PIL", "docx", "openpyxl", "pptx",
            "reportlab", "soundcard", "cryptography", "winocr", "keyboard", "psutil", "win32api", "win32gui",
            "sounddevice", "faster_whisper"]
    missing = [m for m in need if not _has(m)]
    checks.append(_check("Required modules", "ok" if not missing else "fail",
                         "all installed" if not missing else "missing: " + ", ".join(missing),
                         "uv pip install --python .venv\\Scripts\\python.exe " + " ".join(
                             {"PIL": "Pillow", "dotenv": "python-dotenv", "win32api": "pywin32", "win32gui": "pywin32",
                              "faster_whisper": "faster-whisper", "winocr": "winocr"}.get(m, m) for m in missing)))
    # config / AI
    cfg = None
    try:
        from .config import load_config
        cfg = load_config()
        chain_n = (1 if cfg.api_key else 0) + len(cfg.fallbacks or [])
        if chain_n == 0:
            checks.append(_check("AI keys", "fail", "no AI provider key is configured",
                                 "Open Settings → AI providers and paste a key (SenseNova, OpenCode, Gemini, Groq, Cerebras...)."))
        else:
            models = ", ".join([cfg.model] + [f[2] for f in (cfg.fallbacks or [])])[:220]
            from .providers import fallback_enabled as _fb
            checks.append(_check("AI keys", "ok", f"main: {cfg.provider}/{cfg.model}; {chain_n} provider(s) in chain "
                                 + ("(fallback ON)" if _fb() else "(fallback off)") + f"; models: {models}"))
            if not cfg.api_key:
                checks.append(_check("Main AI key", "warn", f"{cfg.provider} has no key; {cfg.provider} is not the first "
                                                          "provider — the first configured provider runs instead."))
            if not _fb() and chain_n > 1:
                checks.append(_check("Fallback", "warn", "VANI_FALLBACK is off: only the main provider is used."))
    except Exception as e:
        checks.append(_check("AI config", "fail", f"{type(e).__name__}: {str(e)[:160]}", "Fix .env (Settings → AI providers)."))
    # optional live provider check: models list only, no tokens spent
    if live and cfg is not None and cfg.api_key:
        from .agent import make_client
        entries = [(cfg.provider, cfg.api_key, cfg.base_url, cfg.model)] + [
            (f"fallback-{i + 1}", k, u, m) for i, (k, u, m) in enumerate(cfg.fallbacks or [])]
        for label, key, base, model in entries:
            if "opencode.ai" in (base or "") and "/inference/go/" in (base or ""):
                checks.append(_check(f"Provider {label} (live)", "skip", "OpenCode Go has no /models list check; live chat is skipped"))
                continue
            try:
                c = make_client(key, base, timeout=8, max_retries=0, session="deep-doctor")
                ids = [str(getattr(m, "id", "") or m) for m in c.models.list().data]
                n = len(ids)
                configured = str(model or "").strip()
                bare = {i[7:] if i.startswith("models/") else i for i in ids}
                if configured and configured.lower() != "auto" and configured not in ids and configured not in bare:
                    checks.append(_check(f"Provider {label} (live)", "warn",
                                         f"{n} model(s) reachable, but configured model '{configured}' is not listed",
                                         "Pick a current model for this provider in Settings → AI providers."))
                else:
                    good = f"; configured model '{configured}' available" if configured and configured.lower() != "auto" else ""
                    checks.append(_check(f"Provider {label} (live)", "ok", f"{n} model(s) reachable{good}"))
            except Exception as e:
                checks.append(_check(f"Provider {label} (live)", "fail", f"{type(e).__name__}: {str(e)[:140]}",
                                     "Check the key, quota or model endpoint in Settings."))
    # env file
    try:
        from .config import ROOT
        envp = ROOT / ".env"
        checks.append(_check(".env file", "ok" if envp.is_file() else "warn", str(envp) if envp.is_file() else "not found",
                             "Save keys from Settings → AI providers."))
    except Exception:
        pass
    # Chrome bridge port
    port = 47821
    try:
        port = int(os.environ.get("VANI_BRIDGE_PORT", "47821"))
    except ValueError:
        pass
    open_ = _bridge_open(port)
    checks.append(_check("Chrome Bridge", "ok" if open_ else "warn",
                         f"port {port} is listening" if open_ else f"port {port} is not open (start the Deep tray app; "
                         "keep the Deep Bridge extension enabled in Chrome)",
                         "Start Deep (tray app), open Chrome; reinstall the extension from the repo if the toolbar icon is missing."))
    # microphone (selected device + sensitivity)
    try:
        import sounddevice as sd
        devs = [d for d in sd.query_devices() if d.get("max_input_channels", 0) > 0]
        want = (os.environ.get("VANI_MIC_DEVICE") or "").strip()
        sens = (os.environ.get("VANI_MIC_SENSITIVITY") or "high").strip().lower()
        sel = ""
        if want:
            hit = [d for d in devs if want.lower() in (d.get("name") or "").lower()]
            if hit:
                sel = hit[0]["name"]
            else:
                checks.append(_check("Microphone", "warn", f"selected microphone '{want[:60]}' was not found "
                                     f"({len(devs)} input device(s) available)",
                                     "Pick a connected microphone in Settings → Listening, or clear VANI_MIC_DEVICE."))
        if not want or sel:
            if not sel:
                try:
                    sel = sd.query_devices(kind="input").get("name", "")
                except Exception:
                    sel = devs[0]["name"] if devs else ""
            checks.append(_check("Microphone", "ok" if devs else "warn",
                                 f"{len(devs)} input device(s); selected: {sel[:60]} (sensitivity {sens})" if devs
                                 else "no input device found",
                                 "Plug in / enable a microphone in Windows Sound settings."))
        if live and devs:
            try:
                import numpy as np
                rec = sd.rec(int(1.2 * 16000), samplerate=16000, channels=1, dtype="float32",
                             device=want or None)
                sd.wait()
                peak = float(np.max(np.abs(rec))) if rec is not None and getattr(rec, "size", 0) else 0.0
                checks.append(_check("Microphone level (live)", "ok" if peak >= 0.002 else "warn",
                                     f"heard sound (peak {peak:.3f})" if peak >= 0.002
                                     else "recording is silent (peak near zero)",
                                     "Check the mute button, Windows microphone privacy, and the selected microphone in Settings."))
            except Exception as e:
                checks.append(_check("Microphone level (live)", "warn", f"could not record: {str(e)[:100]}"))
    except Exception as e:
        checks.append(_check("Microphone", "warn", f"could not query audio: {str(e)[:120]}"))
    # shared UI Automation thread (also proves COM/UIA works without spawning crashes)
    try:
        from . import uia
        n = uia.uia_call(lambda: len(__import__("uiautomation").GetRootControl().GetChildren()), timeout=8)
        checks.append(_check("UI Automation", "ok", f"shared thread ready ({n} top-level windows)"))
    except Exception as e:
        checks.append(_check("UI Automation", "warn", f"not available: {str(e)[:120]}",
                             "Run 'uv pip install -r requirements.txt' or restart Deep."))
    # wake model cache
    cache = _whisper_cache()
    checks.append(_check("Whisper wake model", "ok" if cache else "warn",
                         f"cached: {cache[:80]}" if cache else "not downloaded yet (first start downloads tiny ~75 MB)",
                         "Starts automatically on first run with internet; VANI_WAKE_MODEL=same avoids the extra model."))
    # camera
    if live:
        try:
            import cv2
            cap = cv2.VideoCapture(0)
            ok = cap.isOpened()
            cap.release()
            checks.append(_check("Camera (live)", "ok" if ok else "warn", "opened camera 0" if ok else "camera 0 not available",
                                 "Connect/enable the webcam or allow camera access in Windows privacy settings."))
        except Exception as e:
            checks.append(_check("Camera (live)", "warn", f"camera check failed: {str(e)[:100]}"))
    else:
        checks.append(_check("Camera", "skip", "not opened (use --doctor --live to test the webcam)"))
    # disk
    try:
        free_gb = shutil.disk_usage(str(data_dir())).free / 1024 ** 3
        checks.append(_check("Disk space", "ok" if free_gb >= 2 else "warn", f"{free_gb:.1f} GB free on the data drive",
                             "Free up disk space for models and recordings."))
    except Exception as e:
        checks.append(_check("Disk space", "warn", str(e)[:120]))
    # data folder writable
    try:
        d = data_dir()
        d.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=d, delete=True) as f:
            f.write(b"ok")
        checks.append(_check("Data folder", "ok", f"writable: {d}"))
    except Exception as e:
        checks.append(_check("Data folder", "fail", f"not writable: {e}", "Check permissions / VANI_DATA_DIR."))
    # vault
    try:
        from . import vault
        facts = len(vault.default_vault().list_all(limit=1000))
        checks.append(_check("Vault", "ok", f"{facts} saved fact(s)" + ("" if vault._dpapi() else " (DPAPI unavailable: plain JSON)")))
    except Exception as e:
        checks.append(_check("Vault", "fail", f"{type(e).__name__}: {str(e)[:140]}"))
    # OCR
    try:
        from PIL import Image
        from . import vision
        img = Image.new("RGB", (240, 70), "white")
        r = vision.ocr_image(img)
        checks.append(_check("Windows OCR", "ok", "OCR engine ready (English)" if isinstance(r, dict) else "no result"))
    except Exception as e:
        checks.append(_check("Windows OCR", "warn", f"not available: {str(e)[:120]}",
                             "Install the English OCR language pack in Windows Settings (optional: Screen Vision)."))
    # system audio loopback
    try:
        from . import meeting2
        dev = meeting2.loopback_device()
        checks.append(_check("Speaker loopback", "ok" if dev else "warn",
                             f"available: {getattr(dev, 'name', dev)}" if dev else "no loopback device (system audio capture unavailable)",
                             "Optional: enable a playback device; used for online classes/meetings."))
    except Exception as e:
        checks.append(_check("Speaker loopback", "warn", str(e)[:120]))
    # plugins
    try:
        from . import plugins
        inst = plugins.installed()
        checks.append(_check("Plugins", "ok", f"{len(inst)} installed: " + ", ".join(p["name"] for p in inst[:6])
                             if inst else "none installed (store available)"))
    except Exception as e:
        checks.append(_check("Plugins", "warn", str(e)[:120]))
    # paused / features
    try:
        from . import trust
        if trust.paused():
            checks.append(_check("Pause switch", "warn", "Deep is PAUSED — new AI tasks wait",
                                 "Say 'resume deep' or turn off Pause."))
    except Exception:
        pass
    on_n = sum(1 for f in features.FEATURES if features.on(f.id))
    checks.append(_check("Features", "ok", f"{on_n}/{len(features.FEATURES)} enabled"))
    # local servers
    try:
        from . import phone
        checks.append(_check("Phone Companion", "ok" if phone.running() else "skip",
                             phone.url(lan=True) if phone.running() else "server not running in this process"))
    except Exception:
        pass
    try:
        from . import live
        checks.append(_check("Live Dashboard", "ok" if live.running() else "skip",
                             live.url() if live.running() else "server not running in this process"))
    except Exception:
        pass
    return checks


def doctor_text(live: bool = False) -> str:
    checks = run_checks(live=live)
    lines = ["Deep Doctor"]
    for c in checks:
        lines.append(f"[{ICONS.get(c['status'], c['status']):4}] {c['name']}: {c['detail']}")
        if c.get("fix") and c["status"] in ("warn", "fail"):
            lines.append(f"       fix: {c['fix']}")
    fails = sum(1 for c in checks if c["status"] == "fail")
    warns = sum(1 for c in checks if c["status"] == "warn")
    lines.append(f"Summary: {len(checks)} checks, {fails} failed, {warns} warning(s).")
    return "\n".join(lines)


# ---------------- self-benchmark ----------------
def _bench_checks() -> list[tuple[str, callable]]:
    def routing():
        from . import quick
        cases = {"open youtube": "sites", "new tab": "tab", "scroll down": "tab", "reload page": "tab",
                 "start meeting mode": "meeting", "search my second brain for photosynthesis": "brain"}
        bad = [t for t, k in cases.items() if (quick.parse(t) or [None])[0] != k]
        assert not bad, f"bad routing: {bad}"

    def providers_chain():
        from . import providers
        env = {"VANI_PROVIDER": "cerebras", "CEREBRAS_API_KEY": "a", "GROQ_API_KEY": "b", "NVIDIA_API_KEY": "c"}
        ids = [e["id"] for e in providers.provider_chain(env)]
        assert ids == ["cerebras", "groq", "nvidia"], ids

    def vault_roundtrip():
        from . import vault
        with tempfile.TemporaryDirectory() as d:
            v = vault.Vault(Path(d) / "v.json", encrypt=False)
            v.remember("bench favourite colour", "indigo")
            got = vault.Vault(Path(d) / "v.json", encrypt=False).get("bench favourite colour")
            assert got and got[1] == "indigo", got

    def symbols():
        from . import project_brain
        src = "class Foo:\n    def bar(self, x):\n        return x\n\ndef top():\n    pass\n"
        names = {s["name"] for s in project_brain._emit_symbols(src, "python")}
        assert {"Foo", "Foo.bar", "top"} <= names, names

    def tables():
        from . import office
        rows = office.parse_table_text("name,score\nAsha,91\nRavi,84")
        assert rows == [["name", "score"], ["Asha", "91"], ["Ravi", "84"]], rows

    def trust_rules():
        from . import trust
        assert trust.check(url="https://www.hdfcbank.com/login", action="submit", irreversible=True)["allowed"] is False
        assert trust.check(url="https://example.com", action="submit", irreversible=True)["allowed"] is True
        assert trust.dangerous_command("git push origin main --force") is True

    def sync_crypto():
        from . import sync
        payload = {"format": 1, "env": {"VANI_PROVIDER": "groq"}, "vault": {"a": "b"}, "aliases": []}
        blob = sync.encrypt(payload, "bench-pass")
        assert sync.decrypt(blob, "bench-pass") == payload

    def actions():
        from . import meeting2
        acts = meeting2.extract_actions([(1.0, "Speaker 1", "I'll send the report by Friday. Thanks everyone.")])
        assert any("send the report" in a for a in acts), acts

    def complexity():
        from . import router
        assert router.is_complex("Refactor the authentication module and fix the race condition")
        assert not router.is_complex("open youtube")
        assert router.strong_model_for("deepseek-v4.1-flash", env={}) is None
        assert router.strong_model_for("deepseek-v4.1-flash", env={"VANI_STRONG_MODEL": "strong-x"}) == "strong-x"

    def features_env():
        from . import features
        assert features.on("circuit_breaker", env={}) is True
        assert features.on("auto_continue", env={}) is False
        assert features.on("coding_companion", env={"VANI_CODING_COMPANION": "false"}) is False

    return [("command routing", routing), ("provider chain", providers_chain), ("vault round-trip", vault_roundtrip),
            ("symbol extraction", symbols), ("table parsing", tables), ("trust rules", trust_rules),
            ("encrypted sync", sync_crypto), ("action items", actions), ("smart routing", complexity),
            ("feature switches", features_env)]


def _bench_load() -> dict:
    try:
        d = json.loads(BENCH_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("history"), list):
            return d
    except Exception:
        pass
    return {"history": []}


def run_benchmark() -> dict:
    if not features.on("benchmark"):
        return {"error": "Self-benchmark is off. Turn it on in Settings → Features."}
    from . import __version__
    t0 = time.time()
    results = []
    for name, fn in _bench_checks():
        s = time.time()
        try:
            fn()
            ok, detail = True, ""
        except Exception as e:
            ok, detail = False, f"{type(e).__name__}: {str(e)[:120]}"
        results.append({"name": name, "ok": ok, "ms": round((time.time() - s) * 1000, 2), "detail": detail})
    passed = sum(1 for r in results if r["ok"])
    entry = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "epoch": time.time(), "version": __version__,
             "passed": passed, "total": len(results), "ms": round((time.time() - t0) * 1000, 1), "checks": results}
    data = _bench_load()
    data["history"] = (data["history"] + [entry])[-30:]
    try:
        BENCH_FILE.parent.mkdir(parents=True, exist_ok=True)
        BENCH_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as e:
        print(f"[benchmark] save failed: {e}")
    return entry


def benchmark_text() -> str:
    h = _bench_load().get("history") or []
    if not h:
        return "No benchmark run yet. Say 'run benchmark' (offline, no paid calls)."
    last = h[-1]
    lines = [f"Benchmark {last['ts']} (Deep {last['version']}): {last['passed']}/{last['total']} passed in {last['ms']} ms."]
    prev = h[-2] if len(h) > 1 else None
    if prev:
        lines.append(f"Previous: {prev['passed']}/{prev['total']} in {prev['ms']} ms ({last['epoch'] - prev['epoch']:.0f}s ago).")
    for c in last["checks"]:
        lines.append(f"- {'PASS' if c['ok'] else 'FAIL'} {c['name']} ({c['ms']} ms)" + (f" — {c['detail']}" if c["detail"] else ""))
    return "\n".join(lines)


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    try:
        if action == "doctor":
            return doctor_text(live=False)
        if action == "doctor_live":
            return doctor_text(live=True)
        if action == "benchmark":
            if not features.on("benchmark"):
                return "Self-benchmark is off. Turn it on in Settings → Features."
            res = run_benchmark()
            if res.get("error"):
                return res["error"]
            return benchmark_text()
        if action == "benchmark_history":
            return benchmark_text()
    except Exception as e:
        return f"Health check failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that health command."
