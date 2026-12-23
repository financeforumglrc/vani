"""AI provider registry and automatic fallback chain.

Every provider here speaks the OpenAI-compatible Chat Completions API (Gemini through its
/v1beta/openai/ endpoint; OpenAI itself with the SDK default URL). Add a key for any of them in
Settings -> AI providers; Deep starts with the chosen Main AI and, if that call fails (HTTP error,
rate limit, bad model, timeout...), automatically tries the next configured provider in order.

Environment variables per provider:
  <ID>_API_KEY (see key_envs below; NVIDIA also accepts NEMOTRON_API_KEY, OpenAI also VANI_API_KEY)
  <ID>_MODEL   (e.g. GROQ_MODEL; stored names: OPENCODE_MODEL, GEMINI_MODEL, VANI_MODEL)
  <ID>_BASE_URL optional override of the endpoint (OpenAI uses VANI_BASE_URL, OpenCode OPENCODE_BASE_URL)
  VANI_PROVIDER        main provider id (tried first)
  VANI_FALLBACK=true   automatic fallback to every other configured provider (default on)
  VANI_FALLBACK_ORDER  optional comma list, e.g. "cerebras,groq,nvidia", tried before the default order
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

OPENCODE_GO_URL = "https://opencode.ai/inference/go/openai/v1"
OPENCODE_BALANCE_URL = "https://opencode.ai/inference/openai/v1"
OPENCODE_MODELS = ("deepseek-v4.1-flash", "deepseek-v4-pro")
USER_AGENT = "Deep-Assistant/0.35.0"
VERSION = "0.35.0"


def opencode_base_url() -> str:
    return (os.environ.get("OPENCODE_BASE_URL") or OPENCODE_GO_URL).rstrip("/")


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    default_base: str | None
    base_env: str | None
    key_envs: tuple[str, ...]
    model_env: str
    default_model: str
    model_options: tuple[str, ...] = ()
    note: str = ""


# Order = default fallback priority after the chosen Main AI (popular free/cheap chat providers first).
PROVIDERS: tuple[Provider, ...] = (
    Provider("opencode", "OpenCode Go — DeepSeek", OPENCODE_GO_URL, "OPENCODE_BASE_URL", ("OPENCODE_API_KEY",),
             "OPENCODE_MODEL", "deepseek-v4.1-flash", ("deepseek-v4.1-flash", "deepseek-v4-pro"),
             "V4.1 Flash 1214 everyday; V4 Pro for complex work."),
    Provider("sensenova", "SenseNova (SenseTime)", "https://token.sensenova.ai/v1", "SENSENOVA_BASE_URL",
             ("SENSENOVA_API_KEY",), "SENSENOVA_MODEL", "sensenova-6.9-flash",
             ("sensenova-6.9-flash", "sensenova-6.8-flash-lite"),
             "Free during public beta (high rolling quota). Key: https://platform.sensenova.ai/console/keys. "
             "6.9 Flash for stronger tool use; 6.8 Flash Lite uses a separate Flash-Lite free pool. "
             "Mainland-China keys: SENSENOVA_BASE_URL=https://token.sensenova.cn/v1."),
    Provider("cerebras", "Cerebras AI", "https://api.cerebras.ai/v1", "CEREBRAS_BASE_URL", ("CEREBRAS_API_KEY",),
             "CEREBRAS_MODEL", "llama-3.3-70b", ("llama-3.3-70b", "llama3.1-8b", "qwen-3-32b", "gpt-oss-120b")),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1", "GROQ_BASE_URL", ("GROQ_API_KEY",),
             "GROQ_MODEL", "openai/gpt-oss-120b",
             ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"),
             "Live-verified 20 Dec 2026 (chat + tools). Old llama-3.3-70b-versatile is no longer served."),
    Provider("nvidia", "NVIDIA NIM — Nemotron", "https://integrate.api.nvidia.com/v1", "NVIDIA_BASE_URL",
             ("NVIDIA_API_KEY", "NEMOTRON_API_KEY"), "NVIDIA_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b",
             ("nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
              "nvidia/nemotron-3.5-lightning-30b-a3b"),
             "Live-verified 20 Dec 2026 (chat + tools). build.nvidia.com API key; old Llama-3.3 Nemotron models returned HTTP 410."),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "OPENROUTER_BASE_URL", ("OPENROUTER_API_KEY",),
             "OPENROUTER_MODEL", "nvidia/nemotron-3.5-super-vl:free",
             ("nvidia/nemotron-3.5-super-vl:free", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
              "nvidia/nemotron-3.5-lightning:free"),
             "Live-verified 20 Dec 2026 (free Nemotron chat + tools)."),
    Provider("together", "Together AI", "https://api.together.xyz/v1", "TOGETHER_BASE_URL", ("TOGETHER_API_KEY",),
             "TOGETHER_MODEL", "meta-llama/Llama-3.3-70B-Instruct-Turbo",
             ("meta-llama/Llama-3.3-70B-Instruct-Turbo", "deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct-Turbo")),
    Provider("fireworks", "Fireworks AI", "https://api.fireworks.ai/inference/v1", "FIREWORKS_BASE_URL",
             ("FIREWORKS_API_KEY",), "FIREWORKS_MODEL", "accounts/fireworks/models/llama-v3p3-70b-instruct",
             ("accounts/fireworks/models/llama-v3p3-70b-instruct", "accounts/fireworks/models/deepseek-v3",
              "accounts/fireworks/models/qwen2p5-72b-instruct")),
    Provider("deepinfra", "DeepInfra", "https://api.deepinfra.com/v1/openai", "DEEPINFRA_BASE_URL",
             ("DEEPINFRA_API_KEY",), "DEEPINFRA_MODEL", "meta-llama/Meta-Llama-3.1-70B-Instruct",
             ("meta-llama/Meta-Llama-3.1-70B-Instruct", "deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct")),
    Provider("sambanova", "SambaNova", "https://api.sambanova.ai/v1", "SAMBANOVA_BASE_URL", ("SAMBANOVA_API_KEY",),
             "SAMBANOVA_MODEL", "gpt-oss-120b",
             ("gpt-oss-120b", "MiniMax-M3.1-Flash", "gemma-4-31B-it"),
             "20 Dec 2026: /models reachable; chat returned 402 payment method required."),
    Provider("mistral", "Mistral AI", "https://api.mistral.ai/v1", "MISTRAL_BASE_URL", ("MISTRAL_API_KEY",),
             "MISTRAL_MODEL", "mistral-small-latest",
             ("mistral-small-latest", "open-mistral-nemo", "mistral-large-latest")),
    Provider("xai", "xAI — Grok", "https://api.x.ai/v1", "XAI_BASE_URL", ("XAI_API_KEY",), "XAI_MODEL",
             "grok-3-mini", ("grok-3-mini", "grok-4", "grok-2-latest")),
    Provider("hyperbolic", "Hyperbolic", "https://api.hyperbolic.xyz/v1", "HYPERBOLIC_BASE_URL",
             ("HYPERBOLIC_API_KEY",), "HYPERBOLIC_MODEL", "meta-llama/Llama-3.3-70B-Instruct",
             ("meta-llama/Llama-3.3-70B-Instruct", "deepseek-ai/DeepSeek-V3", "Qwen/Qwen2.5-72B-Instruct")),
    Provider("github", "GitHub Models", "https://models.inference.ai.azure.com", "GITHUB_MODELS_BASE_URL",
             ("GITHUB_MODELS_API_KEY",), "GITHUB_MODELS_MODEL", "gpt-4o-mini",
             ("gpt-4o-mini", "gpt-4o", "Phi-3.5-mini-instruct")),
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_BASE_URL",
             ("GEMINI_API_KEY",), "GEMINI_MODEL", "gemini-3.5-flash-lite",
             ("gemini-3.5-flash-lite", "gemini-3.8-flash", "auto")),
    Provider("openai", "OpenAI / custom endpoint", None, "VANI_BASE_URL", ("OPENAI_API_KEY", "VANI_API_KEY"),
             "VANI_MODEL", "auto", ("auto", "gpt-5.4-mini", "gpt-5.4"),
             "Set Custom base URL below for OpenRouter/other compatible endpoints; blank = OpenAI."),
)
BY_ID: dict[str, Provider] = {p.id: p for p in PROVIDERS}
_ALIASES = {"nemotron": "nvidia", "nemetron": "nvidia", "nvidia-nim": "nvidia", "nvidia_nim": "nvidia",
            "cerebris": "cerebras", "cerebris-ai": "cerebras", "cerebrus": "cerebras", "grok": "xai", "google": "gemini",
            "github-models": "github", "together-ai": "together", "fireworks-ai": "fireworks",
            "samba": "sambanova", "deep-infra": "deepinfra", "hyperbolic-ai": "hyperbolic",
            "sensetime": "sensenova", "sense-nova": "sensenova", "sense-time": "sensenova", "sensenova-ai": "sensenova",
            "sensenova-token-plan": "sensenova", "sn": "sensenova"}


def resolve_pid(name: str | None) -> str | None:
    """Provider id for an id/alias/name (case-insensitive); None if unknown."""
    n = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    if not n:
        return None
    for cand in (n, n.replace("-", ""), n.replace("-", "_")):
        if cand in BY_ID:
            return cand
        if cand in _ALIASES:
            return _ALIASES[cand]
    for p in PROVIDERS:
        if n == re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-"):
            return p.id
    return None


def reasoning_effort_for(model: str, *, fast: bool = False) -> str | None:
    """Latency-friendly reasoning level for providers whose thinking mode is on by default."""
    m = (model or "").strip().lower()
    if m.startswith("sensenova-"):
        # SenseNova 6.9 Flash / 6.8 Flash Lite default to reasoning_effort=high.
        return "none" if fast else "low"
    return None


def _getter(env):
    """Accept os.environ.get (callable) or a plain dict as the env source."""
    if callable(env):
        return env
    data = env or {}
    return lambda k, d=None: data.get(k, d)


def provider_key(p: Provider, env=os.environ.get) -> str:
    get = _getter(env)
    for name in p.key_envs:
        v = (get(name) or "").strip()
        if v:
            return v
    return ""


def provider_base(p: Provider, env=os.environ.get) -> str | None:
    get = _getter(env)
    if p.id == "opencode":
        return (get("OPENCODE_BASE_URL") or p.default_base or "").rstrip("/") or None
    v = (get(p.base_env) or "").strip() if p.base_env else ""
    return (v or p.default_base) or None


def provider_model(p: Provider, env=os.environ.get) -> str:
    get = _getter(env)
    v = (get(p.model_env) or "").strip()
    return v or p.default_model


def fallback_enabled(env=os.environ.get) -> bool:
    get = _getter(env)
    return (get("VANI_FALLBACK") or "true").strip().lower() not in ("0", "false", "no", "off")


def fallback_order(env=os.environ.get) -> list[str]:
    get = _getter(env)
    out = []
    for tok in re.split(r"[,\s]+", get("VANI_FALLBACK_ORDER") or ""):
        pid = resolve_pid(tok)
        if pid and pid not in out:
            out.append(pid)
    return out


def default_primary(env=os.environ.get) -> str:
    for pid in ("opencode", "gemini", "openai"):
        p = BY_ID[pid]
        if provider_key(p, env):
            return pid
    return "opencode"


def provider_chain(env=os.environ.get, primary: str | None = None, fallback: bool | None = None) -> list[dict]:
    """Ordered configured providers: [(id, key, base_url, model)] starting with the primary.

    Only providers with a non-empty API key are returned. With fallback on, every other configured provider
    follows (VANI_FALLBACK_ORDER first, then registry order)."""
    get = _getter(env)
    pid = resolve_pid(primary) or resolve_pid(get("VANI_PROVIDER")) or default_primary(env)
    use_fallback = fallback_enabled(env) if fallback is None else fallback
    order: list[str] = [pid] if pid else []
    if use_fallback:
        for x in fallback_order(env):
            if x not in order:
                order.append(x)
        for p in PROVIDERS:
            if p.id not in order:
                order.append(p.id)
    out = []
    for x in order:
        p = BY_ID[x]
        key = provider_key(p, env)
        if not key:
            continue
        model = provider_model(p, env)
        if not model:
            continue
        if p.id == "opencode" and model not in OPENCODE_MODELS:
            raise ValueError("Select DeepSeek V4.1 Flash 1214 or V4 Pro in Settings.")
        out.append({"id": p.id, "key": key, "base_url": provider_base(p, env), "model": model, "name": p.name})
    return out
