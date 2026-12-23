"""What Vani's voice costs: every Gemini Live turn's tokens and price, to Langfuse and to a local daily file.

Gemini Live bills per token, by kind: audio heard, text (instructions, tool results, notes), audio spoken
and text written. Each turn's usageMetadata says how many of each; the price list below turns that into money.
Prices are per 1 million tokens in US dollars; set VANI_PRICE_* in .env when Google's price list changes.
The wake word (Whisper on this PC) costs nothing and is not listed.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

LOG = Path(os.environ.get("LOCALAPPDATA", ".")) / "Vani" / "cost.csv"
_lock = threading.Lock()


def _price(kind: str, default: float) -> float:
    try:
        return float(os.environ.get(f"VANI_PRICE_{kind}", default))
    except ValueError:
        return default


def prices() -> dict[str, float]:
    # Gemini Live list prices (native-audio models), USD per 1M tokens
    return {"audio_in": _price("AUDIO_IN", 3.00), "text_in": _price("TEXT_IN", 0.50),
            "audio_out": _price("AUDIO_OUT", 12.00), "text_out": _price("TEXT_OUT", 2.00)}


def _split(details: list | None, total: int) -> tuple[int, int]:
    """(audio + camera, text) tokens from a per-modality list. Camera pictures and video are billed like audio."""
    audio = sum(d.get("tokenCount", 0) for d in details or [] if d.get("modality") in ("AUDIO", "IMAGE", "VIDEO"))
    return audio, max(0, total - audio)


def live_turn(model: str, usage: dict, heard: str, said: str) -> float:
    """Record one Live turn. Returns its cost in USD."""
    p = prices()
    a_in, t_in = _split(usage.get("promptTokensDetails"), usage.get("promptTokenCount", 0))
    a_out, t_out = _split(usage.get("responseTokensDetails"), usage.get("responseTokenCount", 0))
    t_out += usage.get("thoughtsTokenCount", 0)
    cost = {"audio_in": a_in * p["audio_in"] / 1e6, "text_in": t_in * p["text_in"] / 1e6,
            "audio_out": a_out * p["audio_out"] / 1e6, "text_out": t_out * p["text_out"] / 1e6}
    total = sum(cost.values())
    with _lock:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            new = not LOG.exists()
            with LOG.open("a", encoding="utf-8") as f:
                if new:
                    f.write("time,model,audio_in,text_in,audio_out,text_out,usd\n")
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{model},{a_in},{t_in},{a_out},{t_out},{total:.6f}\n")
        except OSError:
            pass
    camera = sum(d.get("tokenCount", 0) for d in usage.get("promptTokensDetails") or []
                 if d.get("modality") in ("IMAGE", "VIDEO"))
    _to_langfuse(model, heard, said, {"audio_in": a_in - camera, "camera_in": camera, "text_in": t_in,
                                      "audio_out": a_out, "text_out": t_out,
                                      "input": a_in + t_in, "output": a_out + t_out}, cost | {"total": total})
    return total


def _to_langfuse(model, heard, said, usage, cost):
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return
    try:
        from langfuse import get_client
        lf = get_client()
        g = lf.start_observation(name="voice (Gemini Live)", as_type="generation", model=model,
                                 input=heard or "(no speech this turn)", output=said or "(no reply spoken)",
                                 usage_details=usage, cost_details=cost,
                                 metadata={"part": "voice conversation", "prices_per_1M_usd": prices()})
        g.end()
    except Exception as e:  # never let cost logging break the conversation
        print(f"[cost] langfuse: {type(e).__name__}: {str(e)[:120]}")


# Agent decision-call prices per 1M tokens: (input, output, cached-input share). Used unless
# VANI_PRICE_AGENT_* is set. OpenCode Go list prices are built in; SenseNova is free during its public beta and
# OpenRouter models ending in ":free" cost $0, so those calls are logged truthfully at $0.00 instead of being
# over-reported at the conservative generic rate.
_AGENT_PRICES = {
    "deepseek-v4.1-flash": (0.15, 0.60, 0.003 / 0.15),
    "deepseek-v4-pro": (0.66, 1.98, 0.022 / 0.66),
}


def agent_call(model: str, tokens_in: int, tokens_out: int, cached: int = 0) -> float:
    """One decision call by a job's agent (or a selection/study/watcher call): recorded in the same cost file,
    so the budget below covers it too. Prices per 1M tokens: VANI_PRICE_AGENT_IN / _OUT override all built-in
    prices; SenseNova public-beta models and OpenRouter ':free' models log $0; DeepSeek Go list prices are built
    in; other models default to the conservative generic rates."""
    cached = max(0, min(int(cached or 0), tokens_in))
    m = (model or "").lower()
    custom = "VANI_PRICE_AGENT_IN" in os.environ or "VANI_PRICE_AGENT_OUT" in os.environ
    if not custom and (m.startswith("sensenova-") or m.endswith(":free")):
        table = (0.0, 0.0, 1.0)  # free during SenseNova public beta / OpenRouter free tier
    else:
        table = next(((pin, pout, cshare) for key, (pin, pout, cshare) in _AGENT_PRICES.items() if key in m), None) \
            if not custom else None
    if table:
        pin, pout, share = table
    else:
        pin, pout, share = _price("AGENT_IN", 2.50), _price("AGENT_OUT", 10.00), _price("AGENT_CACHED_SHARE", 0.10)
    usd = ((tokens_in - cached + cached * share) * pin + tokens_out * pout) / 1e6
    usd = 0.0 if usd < 1e-12 else usd
    with _lock:
        try:
            LOG.parent.mkdir(parents=True, exist_ok=True)
            new = not LOG.exists()
            with LOG.open("a", encoding="utf-8") as f:
                if new:
                    f.write("time,model,audio_in,text_in,audio_out,text_out,usd\n")
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')},{model},0,{tokens_in},0,{tokens_out},{usd:.6f}\n")
        except OSError:
            pass
    return usd


# ---- the spending guard: hard limits, checked after every voice turn and before every wake ----
# 2026-12-19: camera pictures piled up in the remembered conversation and each turn re-billed all of them
# ($0.40 a turn, $15 in 30 minutes). These limits make that impossible to repeat silently.
def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _limit_env(name: str, default: float) -> float:
    """Spending limit from the environment: 0 / off / none / unlimited = no limit (0.0)."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return float(default)
    s = str(raw).strip().lower()
    if s in ("off", "none", "unlimited", "no", "false", "no limit", "disabled", "no-limit", "unlimited."):
        return 0.0
    try:
        return max(0.0, float(s))
    except ValueError:
        return float(default)


def limits() -> dict:
    return {"day_usd": _limit_env("VANI_DAILY_BUDGET", 3.0),        # 0 = no daily limit
            "hour_usd": _limit_env("VANI_HOURLY_BUDGET", 1.0),      # 0 = no hourly limit
            "turn_usd": _env_float("VANI_TURN_WARN", 0.03),         # one turn above this is logged as a warning
            "turn_tokens": int(_env_float("VANI_LIVE_HARD_TOKENS", 18000))}  # remembered context above this: reset


def spent(seconds: float | None = None) -> float:
    """Voice money spent today (or in the last `seconds`)."""
    day, since = time.strftime("%Y-%m-%d"), time.time() - seconds if seconds else None
    usd = 0.0
    try:
        for line in LOG.read_text(encoding="utf-8").splitlines()[1:]:
            if not line.startswith(day):
                continue
            if since is not None and time.mktime(time.strptime(line[:19], "%Y-%m-%d %H:%M:%S")) < since:
                continue
            usd += float(line.rsplit(",", 1)[1])
    except (OSError, ValueError):
        pass
    return usd


def blocked() -> str:
    """Why Vani must not open a paid conversation now ('' = fine). A limit of 0 means no limit."""
    lim = limits()
    day, hour = spent(), spent(3600)
    if lim["day_usd"] > 0 and day >= lim["day_usd"]:
        return f"today's budget is used up (${day:.2f} of ${lim['day_usd']:.2f}; VANI_DAILY_BUDGET)"
    if lim["hour_usd"] > 0 and hour >= lim["hour_usd"]:
        return f"the hourly budget is used up (${hour:.2f} of ${lim['hour_usd']:.2f}; VANI_HOURLY_BUDGET)"
    return ""


def check_turn(usage: dict, cost: float) -> tuple[str, str]:
    """After a turn: ('ok'|'reset'|'stop', why). reset = forget the remembered conversation (start fresh);
    stop = close the paid conversation now."""
    lim = limits()
    why = blocked()
    if why:
        return "stop", why
    tokens = usage.get("promptTokenCount", 0)
    if tokens > lim["turn_tokens"]:
        return "reset", (f"one turn re-sent {tokens:,} remembered tokens (limit {lim['turn_tokens']:,}); "
                         "the conversation memory was cleared to keep turns cheap")
    if cost > lim["turn_usd"]:
        return "ok", f"expensive turn ${cost:.3f} ({tokens:,} tokens in)"
    return "ok", ""


def today() -> str:
    """Today's voice cost, in words."""
    day = time.strftime("%Y-%m-%d")
    usd, turns = 0.0, 0
    try:
        for line in LOG.read_text(encoding="utf-8").splitlines()[1:]:
            if line.startswith(day):
                usd += float(line.rsplit(",", 1)[1])
                turns += 1
    except (OSError, ValueError):
        pass
    return f"Voice today: {turns} turns, about ${usd:.3f} (Gemini Live; the wake word is free)."


# ---- budget controls: read / raise the limits by voice or the typing bar (works even while paused) ----
def set_limits(day: float | None = None, hour: float | None = None) -> dict:
    """Save new daily/hourly limits to .env and apply them immediately in this running app.

    A value of 0 removes that limit (no daily/hourly cap); values above 0 are clamped to sane ranges."""
    from . import config as _config
    changed: dict = {}
    if day is not None:
        raw = float(day)
        day_v = 0.0 if raw <= 0 else round(min(500.0, max(0.5, raw)), 2)
        _config.save_setting("VANI_DAILY_BUDGET", f"{day_v:g}")
        changed["day_usd"] = day_v
    if hour is not None:
        raw = float(hour)
        hour_v = 0.0 if raw <= 0 else round(min(200.0, max(0.1, raw)), 2)
        _config.save_setting("VANI_HOURLY_BUDGET", f"{hour_v:g}")
        changed["hour_usd"] = hour_v
    return changed


def _limit_words(day: float, hour: float) -> str:
    d = "no daily limit" if day <= 0 else f"${day:.2f} daily limit"
    h = "no hourly limit" if hour <= 0 else f"${hour:.2f} hourly limit"
    return f"{d}, {h}"


def budget_status_text() -> str:
    lim = limits()
    day, hour = spent(), spent(3600)
    if lim["day_usd"] > 0:
        d_txt = f"today ${day:.2f} of ${lim['day_usd']:.2f} daily (${max(0.0, lim['day_usd'] - day):.2f} left)"
    else:
        d_txt = f"today ${day:.2f} spent (no daily limit)"
    if lim["hour_usd"] > 0:
        h_txt = f"last hour ${hour:.2f} of ${lim['hour_usd']:.2f} hourly (${max(0.0, lim['hour_usd'] - hour):.2f} left)"
    else:
        h_txt = f"last hour ${hour:.2f} spent (no hourly limit)"
    why = blocked()
    if why:
        out = f"Budget: {d_txt}; {h_txt}. Voice is paused: {why}. Raise it by typing "
        if "hourly" in why.lower():
            out += "'increase hourly budget by 1'"
        else:
            out += "'increase daily budget by 2'"
        out += ", or remove all limits by typing 'remove all budget' (or Settings -> Live partner -> Budget)."
        return out
    return f"Budget: {d_txt}; {h_txt}. Voice is available ({_limit_words(lim['day_usd'], lim['hour_usd'])})."


def run(action: str, value=None) -> str:
    a = (action or "").strip().lower()
    if a == "status":
        return budget_status_text()
    if a in ("off", "remove", "unlimited", "clear"):
        changed = set_limits(day=0, hour=0)
        return ("All budget limits removed: no daily limit, no hourly limit. Voice and tasks are never paused "
                f"for budget again (today spent ${spent():.2f}; usage is still logged).")
    if a in ("off_day", "remove_day"):
        set_limits(day=0)
        why = blocked()
        return "Daily budget limit removed (no daily limit)." + (f" Still paused: {why}." if why else " Voice is available.")
    if a in ("off_hour", "remove_hour"):
        set_limits(hour=0)
        why = blocked()
        return "Hourly budget limit removed (no hourly limit)." + (f" Still paused: {why}." if why else " Voice is available.")
    try:
        v = float(value) if value is not None else None
    except (TypeError, ValueError):
        return "Say a dollar amount, for example: increase daily budget by 2 (or say 'remove all budget')."
    lim = limits()
    if a == "add_day" and v and v > 0:
        base = lim["day_usd"] or 0.0
        new = base + v if base > 0 else v
        changed = set_limits(day=new)
        msg = f"Daily budget raised by ${v:g} to ${changed['day_usd']:.2f}."
        why = blocked()
        return msg + (" Voice is available again." if not why else f" Still paused: {why}.")
    if a == "set_day" and v is not None:
        changed = set_limits(day=v)
        if changed["day_usd"] <= 0:
            why = blocked()
            return "Daily budget limit removed (no daily limit)." + (f" Still paused: {why}." if why else " Voice is available.")
        msg = f"Daily budget set to ${changed['day_usd']:.2f}."
        why = blocked()
        if why:
            msg += f" Still paused: {why}. Today's spending is already ${spent():.2f}."
        else:
            msg += " Voice is available."
        return msg
    if a == "add_hour" and v and v > 0:
        base = lim["hour_usd"] or 0.0
        new = base + v if base > 0 else v
        changed = set_limits(hour=new)
        msg = f"Hourly budget raised by ${v:g} to ${changed['hour_usd']:.2f}."
        why = blocked()
        return msg + (" Voice is available again." if not why else f" Still paused: {why}.")
    if a == "set_hour" and v is not None:
        changed = set_limits(hour=v)
        if changed["hour_usd"] <= 0:
            why = blocked()
            return "Hourly budget limit removed (no hourly limit)." + (f" Still paused: {why}." if why else " Voice is available.")
        msg = f"Hourly budget set to ${changed['hour_usd']:.2f}."
        why = blocked()
        return msg + (" Voice is available." if not why else f" Still paused: {why}.")
    return "Say a budget change like 'increase daily budget by 2', 'set daily budget to 6' or 'remove all budget'."
