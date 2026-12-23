"""Shared helpers for local AI-powered features (selection actions, watcher writer, study mode).

Uses the same agent backend/OpenCode Go client (with its session headers) and the same spending guard
as the main agent loop. Keeps prompts small and returns plain text; callers save/act on the result.
"""
from __future__ import annotations

import json
import re
import time

from .providers import reasoning_effort_for


def blocked() -> str:
    """Why a paid model call should not run now ('' = fine)."""
    try:
        from . import usage
        return usage.blocked() or ""
    except Exception:
        return ""


def chat(agent, messages: list[dict], *, max_tokens: int = 800, temperature: float = 0.2) -> str:
    """One chat completion on the agent's AI chain: if a provider fails, the next configured one is tried."""
    backends = getattr(agent, "backends", None)
    if not backends:
        raise RuntimeError("No AI client is available for this task.")
    start = getattr(agent, "_backend", 0)
    if not isinstance(start, int) or not (0 <= start < len(backends)):
        start = 0
    try:
        from . import router
        cand = list(enumerate(backends))[start:]
        healthy = [(i, c, m) for i, (c, m) in cand if not router.should_skip(m)] or [(i, c, m) for i, (c, m) in cand]
    except Exception:
        router = None
        healthy = [(i, c, m) for i, (c, m) in enumerate(backends) if i >= start]
    last: Exception | None = None
    for pos, (i, client, model) in enumerate(healthy):
        kw = dict(model=model, messages=messages, temperature=temperature)
        if (model or "").startswith("deepseek-v4"):
            # reasoning models spend hidden tokens before the visible answer
            kw.update(max_tokens=max(int(max_tokens), 512), reasoning_effort="low")
        elif (effort := reasoning_effort_for(model)):
            # SenseNova thinks by default (high); keep it brief and leave room for visible text
            kw.update(max_tokens=max(int(max_tokens), 512), reasoning_effort=effort)
        else:
            kw.update(max_tokens=int(max_tokens))
        t0 = time.time()
        try:
            try:
                resp = client.chat.completions.create(**kw)
            except TypeError:  # older compatible client without reasoning_effort
                kw.pop("reasoning_effort", None)
                resp = client.chat.completions.create(**kw)
            msg = resp.choices[0].message
            content = (getattr(msg, "content", None) or "").strip()
            if not content:
                raise RuntimeError("The AI returned an empty answer.")
        except Exception as e:
            last = e
            if router is not None:
                try:
                    router.record(model, False, (time.time() - t0) * 1000, f"{type(e).__name__}: {str(e)[:160]}")
                except Exception:
                    pass
            nxt = healthy[pos + 1][2] if pos + 1 < len(healthy) else ""
            print(f"[llm] {model} failed ({type(e).__name__}); trying next AI ({nxt})" if nxt
                  else f"[llm] {model} failed ({type(e).__name__})")
            continue
        if router is not None:
            try:
                router.record(model, True, (time.time() - t0) * 1000)
            except Exception:
                pass
        try:
            agent._backend = i  # stay on the provider that works for the rest of the task
        except Exception:
            pass
        try:  # count against the same daily/hourly spending guard as agent calls
            u = getattr(resp, "usage", None)
            if u is not None:
                from . import usage as cost
                tin = getattr(u, "prompt_tokens", None) or getattr(u, "input_tokens", 0) or 0
                tout = getattr(u, "completion_tokens", None) or getattr(u, "output_tokens", 0) or 0
                det = getattr(u, "input_tokens_details", None) or getattr(u, "prompt_tokens_details", None)
                cached = int(getattr(det, "cached_tokens", 0) or 0) if det is not None else 0
                cost.agent_call(str(model), int(tin), int(tout), cached)
        except Exception:
            pass
        return content
    if isinstance(last, RuntimeError):
        raise last
    raise RuntimeError(str(last)[:200] if last else "The AI returned an empty answer.")


def json_from(text: str):
    """Parse the first JSON value in a model reply (tolerates ``` fences and short prose around it)."""
    s = (text or "").strip()
    if not s:
        raise ValueError("empty reply")
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S | re.I)
    if m:
        s = m.group(1).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch in "[{":
            try:
                val, _ = dec.raw_decode(s[i:])
                return val
            except Exception:
                continue
    raise ValueError("no JSON found in the reply")
