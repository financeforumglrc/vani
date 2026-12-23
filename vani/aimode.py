"""AI mode shortcut — two explicit presets in Settings (0.22.2).

Option 1 — Free fallback chain:
  SenseNova → NVIDIA Nemotron → DeepSeek V4.1 (OpenCode) → remaining configured keys (Groq, OpenRouter, Gemini…)
  Writes VANI_PROVIDER=sensenova, VANI_FALLBACK=true, VANI_FALLBACK_ORDER=nvidia,opencode,
  OPENCODE_MODEL=deepseek-v4.1-flash. Other providers that have keys follow in registry order.

Option 2 — Only DeepSeek V4.1:
  Paid quality mode — every task and router call uses only OpenCode deepseek-v4.1-flash, no fallback.
  Writes VANI_PROVIDER=opencode, VANI_FALLBACK=false, OPENCODE_MODEL=deepseek-v4.1-flash.

Both presets are deterministic (no backup file needed); the dashboard applies them live without restart.
"""
from __future__ import annotations

import os
import threading

from .config import save_setting
from .providers import (BY_ID, OPENCODE_MODELS, default_primary, fallback_enabled, fallback_order, provider_chain,
                        provider_model, resolve_pid)

DEEPSEEK_MODEL = "deepseek-v4.1-flash"
CHAIN_PROVIDER = "sensenova"
CHAIN_ORDER = ["nvidia", "opencode"]
CHAIN_ORDER_ENV = "nvidia,opencode"

PRESETS: dict[str, dict] = {
    "chain": {
        "key": "chain", "number": 1, "label": "Option 1 — Free chain",
        "title": "SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys",
        "desc": "SenseNova (main) → NVIDIA Nemotron → OpenCode DeepSeek V4.1 (fallback) → remaining configured "
                "keys (Groq, OpenRouter, Gemini…) in order.",
        "provider": CHAIN_PROVIDER, "fallback": True, "fallback_order": CHAIN_ORDER_ENV,
        "opencode_model": DEEPSEEK_MODEL,
    },
    "deepseek": {
        "key": "deepseek", "number": 2, "label": "Option 2 — Only DeepSeek V4.1",
        "title": "Only DeepSeek V4.1 via OpenCode (paid quality, no fallback)",
        "desc": "Every task and router call goes only to OpenCode deepseek-v4.1-flash — free providers are not tried.",
        "provider": "opencode", "fallback": False, "fallback_order": None,
        "opencode_model": DEEPSEEK_MODEL,
    },
}
_LOCK = threading.RLock()

_ALIASES = {
    "1": "chain", "option1": "chain", "option_1": "chain", "chain": "chain", "free": "chain",
    "free_chain": "chain", "fallback": "chain", "normal": "chain",
    "2": "deepseek", "option2": "deepseek", "option_2": "deepseek", "deepseek": "deepseek",
    "only_deepseek": "deepseek", "paid": "deepseek", "quality": "deepseek", "deepseek_v4.1": "deepseek",
}


def _get(env=None):
    if env is None:
        return os.environ.get
    if callable(env):
        return env
    return env.get


def _put(name: str, value: str, saved: list[str]) -> None:
    if (os.environ.get(name) or "") != value:
        save_setting(name, value)
        saved.append(name)


def effective_provider(env=None) -> str:
    get = _get(env)
    return resolve_pid(get("VANI_PROVIDER")) or default_primary(get) or "opencode"


def opencode_model(env=None) -> str:
    get = _get(env)
    m = provider_model(BY_ID["opencode"], get)
    return m if m in OPENCODE_MODELS else DEEPSEEK_MODEL


def raw_chain(env=None) -> dict:
    """The effective provider / fallback chain settings as they are in the environment right now."""
    get = _get(env)
    return {"provider": effective_provider(get), "fallback": bool(fallback_enabled(get)),
            "fallback_order": str(get("VANI_FALLBACK_ORDER") or "").strip(),
            "opencode_model": opencode_model(get)}


def preset(env=None) -> str:
    """'chain' (Option 1), 'deepseek' (Option 2) or 'custom' for any other provider/fallback setup."""
    get = _get(env)
    prov = effective_provider(get)
    fb = bool(fallback_enabled(get))
    mdl = opencode_model(get)
    if prov == "opencode" and not fb and mdl == DEEPSEEK_MODEL:
        return "deepseek"
    if (prov == CHAIN_PROVIDER and fb and mdl == DEEPSEEK_MODEL
            and fallback_order(get)[:2] == CHAIN_ORDER):
        return "chain"
    return "custom"


def quality_on(env=None) -> bool:
    """True when Option 2 (only OpenCode DeepSeek V4.1) is active."""
    return preset(env) == "deepseek"


def state(env=None) -> dict:
    get = _get(env)
    cur = preset(get)
    prov = effective_provider(get)
    model = opencode_model(get)
    p = BY_ID.get(prov)
    try:
        entries = provider_chain(get)
        chain = [e["id"] for e in entries]
        chain_models = [e["model"] for e in entries]
    except Exception:
        chain, chain_models = [prov], []
    options = []
    for key in ("chain", "deepseek"):
        pr = PRESETS[key]
        options.append({"key": key, "number": pr["number"], "label": pr["label"], "title": pr["title"],
                        "desc": pr["desc"], "active": cur == key})
    label = PRESETS[cur]["label"] if cur in PRESETS else f"Custom chain — {p.name if p else prov}"
    return {"preset": cur, "option": cur, "quality": cur == "deepseek",
            "mode": "paid" if cur == "deepseek" else "free", "label": label,
            "provider": prov, "provider_name": p.name if p else prov,
            "model": model if cur == "deepseek" else (provider_model(p, get) if p else ""),
            "opencode_model": model, "fallback": bool(fallback_enabled(get)),
            "fallback_order": str(get("VANI_FALLBACK_ORDER") or "").strip(),
            "chain": chain, "chain_models": chain_models, "options": options,
            "models": list(OPENCODE_MODELS)}


def normalize_option(option) -> str:
    """Map '1'/'chain'/'Option 1'/'free' → chain and '2'/'deepseek'/'paid' → deepseek."""
    s = str(option or "").strip().lower().replace("-", "_").replace(" ", "_")
    key = _ALIASES.get(s)
    if not key:
        raise ValueError("Unknown AI mode option — use 'chain' (Option 1) or 'deepseek' (Option 2).")
    return key


def select(option: str) -> dict:
    """Apply one of the two presets to .env + environment; returns the saved keys and fresh state."""
    key = normalize_option(option)
    pr = PRESETS[key]
    with _LOCK:
        saved: list[str] = []
        _put("VANI_PROVIDER", pr["provider"], saved)
        _put("VANI_FALLBACK", "true" if pr["fallback"] else "false", saved)
        if pr["fallback_order"] is not None:
            _put("VANI_FALLBACK_ORDER", pr["fallback_order"], saved)
        _put("OPENCODE_MODEL", pr["opencode_model"], saved)
        saved = sorted(set(saved))
        st = state()
        if not saved:
            msg = f"{pr['label']} already active — {pr['title']}."
        elif key == "deepseek":
            msg = f"{pr['label']} ON — only DeepSeek V4.1 (OpenCode deepseek-v4.1-flash); no free fallback chain."
        else:
            rem = [c for c in st["chain"] if c not in ("sensenova", "nvidia", "opencode")]
            rem_txt = f" → remaining keys: {', '.join(rem)}" if rem else ""
            msg = f"{pr['label']} ON — SenseNova → NVIDIA Nemotron → DeepSeek V4.1 (OpenCode){rem_txt}."
        return {"ok": True, "option": key, "preset": st["preset"], "quality": st["quality"], "active": key,
                "saved": saved, "changed": bool(saved), "message": msg, "mode": st}


def set_quality(on: bool, model: str | None = None) -> dict:
    """Compatibility wrapper: True → Option 2 (only DeepSeek V4.1), False → Option 1 (free chain)."""
    if model and str(model).strip() not in ("", DEEPSEEK_MODEL):
        raise ValueError("This shortcut uses DeepSeek V4.1 (deepseek-v4.1-flash); pick Option 1 or Option 2.")
    return select("deepseek" if on else "chain")


def reset_for_tests() -> None:
    """Env-only module: nothing persistent to reset (kept for the conftest isolation hook)."""
    return None
