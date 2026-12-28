"""Settings, read from .env (bring your own keys). Multiple AI providers with automatic fallback."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

from . import natural_voice
from .providers import (BY_ID, OPENCODE_BALANCE_URL, OPENCODE_GO_URL, OPENCODE_MODELS, USER_AGENT,
                        default_primary, fallback_enabled, opencode_base_url, provider_base, provider_chain,
                        provider_model, resolve_pid)

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Config:
    api_key: str
    base_url: str | None
    model: str
    backup: tuple | None  # first fallback (api_key, base_url, model) kept for existing callers
    smart: tuple | None  # optional stronger brain (api_key, base_url, model) when VANI_SMART_MODEL is explicit
    whisper_model: str
    whisper_device: str
    language: str | None
    hotkey: str
    wake_word: bool
    listen_engine: str
    listen_model: str
    followup: float
    awake_s: float  # after "Deep", commands need no wake word for this long (each command restarts it)
    translate_model: str
    stop_hotkey: str
    cdp_port: int
    max_steps: int
    voice_rate: int
    gemini_key: str
    gemini_tts_model: str
    gemini_voice: str
    voice_style: str
    voice_engine: str
    speak: bool
    confirm_risky: bool
    browser: str
    chrome_profile: str
    bridge_port: int
    talk: bool = True             # awake, Deep holds one live voice conversation (Gemini Live)
    talk_model: str = "gemini-4-live"
    talk_idle_s: float = 900      # the conversation ends after this long without talking to Deep
    wake_model: str = "tiny"      # Ambient Voice 2.0: faster dedicated local wake detector ("same" reuses speech model)
    wake_end_silence: float = 0.45  # shorter pause needed after a wake-word sentence
    provider: str = "opencode"    # id of the provider used first (see providers.PROVIDERS)
    fallbacks: list[tuple] = field(default_factory=list)  # remaining configured providers, in try order
    mic_device: str = ""          # input device name ("" = system default)
    mic_sensitivity: str = "high"  # high / normal / low (speech onset threshold for wake + conversation)
    # Skydive-style live partner settings
    live_screen: bool = True      # send small live screen frames to the Live voice conversation while awake
    live_screen_interval: float = 1.5  # seconds between frames
    custom_instructions: str = ""  # user's standing rules/preferences, given to the voice model and every agent
    reply_language: str = "auto"  # auto (match user) / hinglish / hindi / english
    action_speed: str = "balanced"  # deliberate / balanced / fast (mouse glide + paste settle timing)
    type_hotkey: str = "ctrl+alt+t"  # opens the floating typing bar (type to Deep, even mid-voice session)
    quit_hotkey: str = "ctrl+alt+9"  # global shortcut: fully quit Deep (stops the supervisor restarting it)
    orb_visible: bool = True      # show Deep's floating orb + on-screen answer card
    orb_hotkey: str = "ctrl+alt+h"  # global shortcut: show/hide the orb while Deep keeps running
    dashboard_hotkey: str = "ctrl+alt+d"  # global shortcut: open the local dashboard/portal in the browser
    appshot_hotkey: str = "ctrl+alt+s"  # 0.21.0 global shortcut: share the current window with Deep (Appshot)
    startup_greeting: bool = True  # show/speak Deepanshu's greeting when Deep finishes loading
    greeting_speak: bool = True    # speak the startup greeting even when VANI_SPEAK=false
    live_screen_idle_s: float = 45.0  # pause screen frames after this long without user/assistant activity
    live_screen_heartbeat_s: float = 12.0  # resend an unchanged screen at most this often while active
    double_esc: bool = True       # pressing Esc twice within 1 second stops the current work
    voice_profile: str = natural_voice.DEFAULT
    task_minutes: int = 0         # 0.37.1: 0 = run until task complete or Stop (no time limit); >0 = optional deadline minutes


def action_speed_factor(env=None) -> float:
    """Multiplier for action timing: deliberate is slower/easier to follow, fast is quicker."""
    source = env if env is not None else os.environ
    mode = str(source.get("VANI_ACTION_SPEED") or "balanced").strip().lower()
    return {"deliberate": 1.45, "slow": 1.45, "fast": 0.6, "quick": 0.6}.get(mode, 1.0)


def load_config() -> Config:
    if not os.environ.get("PYTHON_DOTENV_DISABLED"):
        load_dotenv(ROOT / ".env")
    env = os.environ.get
    requested = resolve_pid(env("VANI_PROVIDER"))
    chain = provider_chain(env, primary=requested, fallback=fallback_enabled(env))
    if chain:
        first, rest = chain[0], chain[1:]
        api_key, base_url, model, provider = first["key"], first["base_url"], first["model"], first["id"]
        fallbacks = [(e["key"], e["base_url"], e["model"]) for e in rest]
        backup = fallbacks[0] if fallbacks else None
    else:
        pid = requested or default_primary(env) or "opencode"
        p = BY_ID[pid]
        model = provider_model(p, env)
        if p.id == "opencode" and model not in OPENCODE_MODELS:
            raise ValueError("Select DeepSeek V4.1 Flash 1214 or V4 Pro in Settings.")
        api_key, base_url, provider, fallbacks, backup = "", provider_base(p, env), p.id, [], None
    explicit_smart = (env("VANI_SMART_MODEL") or "").strip()
    smart = None
    if explicit_smart and explicit_smart.lower() not in ("off", "none") and env("OPENAI_API_KEY") and provider != "opencode":
        smart = (env("OPENAI_API_KEY"), provider_base(BY_ID["openai"], env), explicit_smart)
    # 0.40.0 local multilingual ASR profile: never an English-only .en model / hard English default in the fast path
    whisper_model = env("VANI_WHISPER_MODEL", "small")
    _lang_explicit = env("VANI_LANGUAGE")
    language = (_lang_explicit if _lang_explicit is not None else "en") or None
    try:
        from . import asr_profiles as _asr
        _prof = _asr.active(env)
        if _prof.get("id") in ("fast_cpu", "vulkan"):
            whisper_model = _asr.multilingual_model(whisper_model, _prof)
            if _lang_explicit is None and _prof.get("language") == "auto":
                language = None  # automatic multilingual detection (Hindi/Hinglish/English)
    except Exception as e:
        print(f"[asr] profile config: {e}")
    profile = (env("VANI_NATURAL_VOICE") or "").strip().lower()
    return Config(
        api_key=api_key,
        base_url=base_url,
        model=model,
        backup=backup,
        smart=smart,
        whisper_model=whisper_model,
        whisper_device=env("VANI_WHISPER_DEVICE", "auto"),
        language=language,
        hotkey=env("VANI_HOTKEY", "ctrl+alt+space"),
        wake_word=(env("VANI_WAKE_WORD") or "true").lower() in ("1", "true", "yes", "on"),
        listen_engine="local" if (env("VANI_LISTEN") or "gemini").lower() in ("local", "whisper") else "gemini",
        listen_model=env("GEMINI_LIVE_MODEL") or "auto",
        followup=float(env("VANI_FOLLOWUP") or 10),
        awake_s=float(env("VANI_AWAKE_MINUTES") or 60) * 60,
        translate_model=env("GEMINI_TRANSLATE_MODEL") or "gemini-3.5-flash-lite",
        stop_hotkey=env("VANI_STOP_HOTKEY", "ctrl+alt+x"),
        cdp_port=int(env("VANI_CDP_PORT", "9222")),
        max_steps=int(env("VANI_MAX_STEPS", "80")),
        voice_profile=profile if profile in natural_voice.PROFILES else natural_voice.DEFAULT,
        voice_rate=int(env("VANI_VOICE_RATE", "1")),
        gemini_key=env("GEMINI_API_KEY") or "",
        gemini_tts_model=env("GEMINI_TTS_MODEL") or "auto",
        gemini_voice=env("GEMINI_VOICE") or "Kore",
        voice_style=env("VANI_VOICE_STYLE") or "",
        voice_engine=(env("VANI_VOICE") or "gemini").lower(),
        speak=(env("VANI_SPEAK") or "false").lower() in ("1", "true", "yes", "on"),
        confirm_risky=(env("VANI_CONFIRM") or "false").lower() in ("1", "true", "yes", "on"),
        browser=(env("VANI_BROWSER") or "everyday").lower(),
        chrome_profile=env("VANI_CHROME_PROFILE") or "",
        bridge_port=int(env("VANI_BRIDGE_PORT", "47821")),
        talk=(env("VANI_TALK") or "true").lower() in ("1", "true", "yes", "on") and bool(env("GEMINI_API_KEY")),
        talk_model=env("VANI_TALK_MODEL") or "gemini-4-live",
        talk_idle_s=float(env("VANI_TALK_IDLE_MINUTES") or 15) * 60,
        wake_model=(env("VANI_WAKE_MODEL") or "tiny").strip(),
        wake_end_silence=float(env("VANI_WAKE_END_SILENCE") or 0.45),
        provider=provider,
        fallbacks=fallbacks,
        mic_device=(env("VANI_MIC_DEVICE") or "").strip(),
        mic_sensitivity=(env("VANI_MIC_SENSITIVITY") or "high").strip().lower() or "high",
        live_screen=(env("VANI_LIVE_SCREEN") or "true").strip().lower() in ("1", "true", "yes", "on"),
        live_screen_interval=max(0.5, min(30.0, float(env("VANI_LIVE_SCREEN_INTERVAL") or 1.5))),
        custom_instructions=(env("VANI_CUSTOM_INSTRUCTIONS") or "").replace("\\n", "\n").strip(),
        reply_language=(env("VANI_REPLY_LANGUAGE") or "auto").strip().lower() or "auto",
        action_speed=(env("VANI_ACTION_SPEED") or "balanced").strip().lower(),
        type_hotkey=(env("VANI_TYPE_HOTKEY") or "ctrl+alt+t").strip() or "ctrl+alt+t",
        quit_hotkey=(env("VANI_QUIT_HOTKEY") or "ctrl+alt+9").strip() or "ctrl+alt+9",
        orb_visible=(env("VANI_ORB_VISIBLE") or "true").strip().lower() in ("1", "true", "yes", "on"),
        orb_hotkey=(env("VANI_ORB_HOTKEY") or "ctrl+alt+h").strip() or "ctrl+alt+h",
        dashboard_hotkey=(env("VANI_DASHBOARD_HOTKEY") or "ctrl+alt+d").strip() or "ctrl+alt+d",
        appshot_hotkey=(env("VANI_APPSHOT_HOTKEY") or "ctrl+alt+s").strip() or "ctrl+alt+s",
        startup_greeting=(env("VANI_STARTUP_GREETING") or "true").strip().lower() in ("1", "true", "yes", "on"),
        greeting_speak=(env("VANI_GREETING_SPEAK") or "true").strip().lower() in ("1", "true", "yes", "on"),
        live_screen_idle_s=max(0.0, min(600.0, float(env("VANI_LIVE_SCREEN_IDLE") or 45))),
        live_screen_heartbeat_s=max(1.0, min(120.0, float(env("VANI_LIVE_SCREEN_HEARTBEAT") or 12))),
        double_esc=(env("VANI_DOUBLE_ESC") or "true").strip().lower() in ("1", "true", "yes", "on"),
        task_minutes=max(0, int(env("VANI_TASK_MINUTES", "0") or "0")),
    )


def _resolve(api_key: str, base_url: str | None, model: str) -> str:
    if model != "auto":
        return model
    if base_url and "googleapis" in base_url:
        from .gemini import list_models, pick_latest
        try:
            return pick_latest(list_models(api_key), "chat") or "gemini-flash-latest"
        except Exception as e:
            print(f"[config] could not list Gemini models: {e}")
            return "gemini-flash-latest"
    if not base_url or "api.openai.com" in base_url:  # OpenAI: newest gpt-N.N-mini
        import re
        from openai import OpenAI
        try:
            ids = [m.id for m in OpenAI(api_key=api_key, base_url=base_url, timeout=15).models.list().data]
            minis = [i for i in ids if re.fullmatch(r"gpt-\d+(\.\d+)?-mini", i)]
            ver = lambda i: tuple(int(x) for x in re.findall(r"\d+", i))
            return max(minis, key=ver) if minis else "gpt-4o-mini"
        except Exception as e:
            print(f"[config] could not list OpenAI models: {e}")
            return "gpt-4o-mini"
    return "gpt-4o-mini"


def resolve_models(cfg: Config) -> Config:
    """Replace "auto" with models these keys can use; leaves explicit provider models untouched."""
    cfg.model = _resolve(cfg.api_key, cfg.base_url, cfg.model)
    fallbacks = []
    for k, u, m in (cfg.fallbacks or []):
        fallbacks.append((k, u, _resolve(k, u, m)))
    cfg.fallbacks = fallbacks
    cfg.backup = fallbacks[0] if fallbacks else None
    if cfg.gemini_key and cfg.listen_model == "auto":
        from .listener import pick_live_model
        cfg.listen_model = pick_live_model(cfg.gemini_key)
    if cfg.gemini_key and cfg.gemini_tts_model == "auto" and getattr(cfg, "voice_engine", "gemini") == "gemini":
        from .gemini import list_models, pick_latest
        try:
            cfg.gemini_tts_model = pick_latest(list_models(cfg.gemini_key), "tts") or "gemini-2.5-flash-preview-tts"
        except Exception:
            cfg.gemini_tts_model = "gemini-2.5-flash-preview-tts"
    chain = ", ".join(m for _, _, m in fallbacks)
    print(f"[config] AI: {cfg.model} ({cfg.provider})" + (f" | fallbacks: {chain}" if chain else "")
          + (f" | voice: {cfg.gemini_tts_model} | listening: {cfg.listen_model + ' (live)' if cfg.listen_engine == 'gemini' else 'whisper (this PC)'}" if cfg.gemini_key else ""))
    return cfg


def make_browser(cfg: Config):
    """everyday = the user's own Chrome through the Deep Bridge extension; separate = Deep's own Chrome window."""
    if cfg.browser == "separate":
        from .browser import Browser
        return Browser(cfg.cdp_port)
    from .everyday_chrome import EverydayChrome
    return EverydayChrome(cfg.bridge_port, cfg.chrome_profile)


def save_setting(name: str, value: str) -> None:
    """Write one NAME=value line into .env (used by the tray menu)."""
    import re
    path = ROOT / ".env"
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    line = f"{name}={value}"
    if re.search(rf"^{re.escape(name)}=.*$", text, re.M):
        text = re.sub(rf"^{re.escape(name)}=.*$", lambda _: line, text, flags=re.M)
    else:
        text = text.rstrip("\n") + f"\n{line}\n"
    path.write_text(text, encoding="utf-8")
    os.environ[name] = value
