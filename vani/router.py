"""Provider health (circuit breaker) and smart model selection.

Every AI call reports success/failure/latency here (when enabled). A provider model that keeps failing
(auth/quota/rate limit/model missing/timeouts) gets a temporary cooldown so later calls skip it instead of
waiting on the same error again; it returns automatically after the cooldown. Health is stored locally in
%LOCALAPPDATA%\\Vani\\provider_health.json and shown on the live dashboard.

Smart routing: when enabled and VANI_STRONG_MODEL is explicitly set (e.g. gpt-5.4 or another model the user
actually has access to), complex tasks try that model first and fall back to the configured model and the rest
of the provider chain if it fails. By default nothing is upgraded implicitly: an OpenCode Go key does not cover
DeepSeek V4 Pro (it is billed from a separate balance), so auto-upgrading Flash to Pro only caused a 402 error.
Simple tasks and all fallback behaviour stay exactly as configured.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

HEALTH = data_dir() / "provider_health.json"
_LOCK = threading.RLock()
_BAD = re.compile(r"(?i)(401|402|403|429|500|502|503|504|timed?\s?out|timeout|connection|rate.?limit|quota|"
                  r"insufficient|balance|credit|overloaded|unavailable|model.{0,24}(not found|does not exist|"
                  r"invalid|unknown|unavailable|decommission|deprecat))")
_COMPLEX = re.compile(r"(?i)\b(refactor|architect\w*|design|debug|diagnose|analy[sz]e|investigate|implement|migrat\w*|"
                      r"optimi[sz]\w*|review|code review|race condition|deadlock|algorithm|strategy|plan out|"
                      r"root cause|benchmark|security audit|write (?:a |the )?(?:script|program|module|class|app|api)|"
                      r"build (?:a |the )?(?:app|system|pipeline|service)|fix (?:the )?bug|why (?:does|is|did)|"
                      r"compare .{0,40} and|trade-?offs?|step by step)\b")


def _load() -> dict:
    try:
        data = json.loads(HEALTH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(data: dict) -> None:
    try:
        HEALTH.parent.mkdir(parents=True, exist_ok=True)
        tmp = HEALTH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, HEALTH)
    except OSError as e:
        print(f"[health] could not save: {e}")


def _is_provider_failure(err: str) -> bool:
    return not err or bool(_BAD.search(err or ""))


def record(model: str, ok: bool, latency_ms: float = 0.0, error: str = "") -> None:
    """Record the result of one AI call for `model` (never stores prompts or keys)."""
    model = (model or "unknown").strip()[:120]
    now = time.time()
    with _LOCK:
        data = _load()
        e = data.setdefault(model, {"ok": 0, "fail": 0, "consec_fail": 0, "cooldown_until": 0.0,
                                    "last_error": "", "last_ts": 0.0, "latency_ms": []})
        e["ok" if ok else "fail"] = int(e.get("ok" if ok else "fail", 0)) + 1
        e["last_ts"] = now
        if ok:
            e["consec_fail"] = 0
            e["cooldown_until"] = 0.0
            if latency_ms > 0:
                lats = (e.get("latency_ms") or [])[-19:] + [round(float(latency_ms), 1)]
                e["latency_ms"] = lats
        else:
            e["last_error"] = (error or "")[:240]
            if _is_provider_failure(error):
                e["consec_fail"] = int(e.get("consec_fail", 0)) + 1
                # Enter a cooldown after 2 failures in a row (first failure is often a one-off glitch):
                # 1 min, 2, 4, 8 ... max 30 min. A missing model is stale config: wait 10 min minimum.
                if e["consec_fail"] >= 2:
                    base = 600 if re.search(r"(?i)(not found|does not exist|invalid|unknown|decommission|deprecat)", error or "") else 60
                    e["cooldown_until"] = now + min(1800, base * (2 ** min(5, e["consec_fail"] - 2)))
        _save(data)


def cooldown_left(model: str, now: float | None = None) -> float:
    with _LOCK:
        e = _load().get((model or "").strip()[:120]) or {}
        return max(0.0, float(e.get("cooldown_until", 0.0)) - (now if now is not None else time.time()))


def should_skip(model: str, env=None) -> bool:
    """True when the circuit breaker is on and this model is in its failure cooldown."""
    get = env if callable(env) else (env or os.environ).get
    if not features.on("circuit_breaker", env=get):
        return False
    return cooldown_left(model) > 0


def reset(model: str | None = None) -> None:
    with _LOCK:
        if model is None:
            _save({})
        else:
            data = _load()
            data.pop(model, None)
            _save(data)


def snapshot() -> list[dict]:
    now = time.time()
    with _LOCK:
        data = _load()
    out = []
    for model, e in data.items():
        lats = e.get("latency_ms") or []
        cd = max(0.0, float(e.get("cooldown_until", 0.0)) - now)
        out.append({"model": model, "ok": int(e.get("ok", 0)), "fail": int(e.get("fail", 0)),
                    "consec_fail": int(e.get("consec_fail", 0)), "avg_latency_ms": round(sum(lats) / len(lats), 1) if lats else 0.0,
                    "cooldown_s": round(cd, 1), "cooling": cd > 0, "last_error": e.get("last_error", ""),
                    "last_ts": e.get("last_ts", 0.0)})
    out.sort(key=lambda r: -r["last_ts"])
    return out


# ---------------- smart model selection ----------------
def is_complex(task: str) -> bool:
    t = (task or "").strip()
    if not t:
        return False
    words = len(t.split())
    score = 0
    if _COMPLEX.search(t):
        score += 2
    if words >= 45:
        score += 1
    if "```" in t or re.search(r"\.(py|ts|tsx|js|java|go|rs|cpp|c|cs|rb|php|sql)\b", t):
        score += 1
    if re.search(r"(?i)\b(then|after that|first.{0,60}then|and also|multi[- ]step)\b", t) and words >= 18:
        score += 1
    return score >= 2


def ultra_mode(env=None) -> str:
    """Deep Ultra mode (VANI_ULTRA): 'auto' (default: complex tasks try VANI_STRONG_MODEL when set),
    'on' (also hand complex tasks to the OpenAI smart brain from the first step) or 'off' (never auto-escalate)."""
    get = env if callable(env) else (env or os.environ).get
    v = (get("VANI_ULTRA") or "auto").strip().lower()
    return v if v in ("auto", "on", "off") else "auto"


def strong_model_for(model: str, env=None) -> str | None:
    """The explicit stronger model (VANI_STRONG_MODEL) to try first for hard tasks, or None.

    We deliberately do not guess (an OpenCode Go subscription does not include DeepSeek V4 Pro; auto-upgrading to
    it fails with HTTP 402 "balance empty" and wastes a call before falling back)."""
    get = env if callable(env) else (env or os.environ).get
    explicit = (get("VANI_STRONG_MODEL") or "").strip()
    if not explicit or explicit.lower() in ("off", "none", "0", "false", "no"):
        return None
    return explicit


def choose_model(task: str, model: str, env=None) -> str | None:
    """For a complex task, the stronger model to use first; None to keep the configured model."""
    get = env if callable(env) else (env or os.environ).get
    if not features.on("smart_router", env=get):
        return None
    if ultra_mode(get) == "off":
        return None
    if not is_complex(task):
        return None
    strong = strong_model_for(model, get)
    return strong if strong and strong != model else None


def estimate_complexity(task: str) -> str:
    return "complex" if is_complex(task) else "simple"


# ---------------- quota / usage monitor ----------------
def is_free_model(model: str) -> bool:
    """Free during public beta / free tier (logged at $0 by usage.py)."""
    m = (model or "").lower()
    return m.startswith("sensenova-") or m.endswith(":free")


def _usage_rows(days: int = 7) -> list[dict]:
    """Rows from the local cost log (cost.csv) within the last ``days`` days."""
    try:
        import csv
        from . import usage
        p = usage.LOG
        if not p.exists():
            return []
        since = time.time() - max(1, int(days)) * 86400
        out = []
        with p.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                try:
                    ts = time.mktime(time.strptime((row.get("time") or "")[:19], "%Y-%m-%d %H:%M:%S"))
                except Exception:
                    continue
                if ts < since:
                    continue
                try:
                    out.append({"ts": ts, "day": (row.get("time") or "")[:10],
                                "model": (row.get("model") or "unknown").strip()[:120],
                                "usd": float(row.get("usd") or 0),
                                "text_in": int(float(row.get("text_in") or 0)),
                                "text_out": int(float(row.get("text_out") or 0)),
                                "audio_in": int(float(row.get("audio_in") or 0)),
                                "audio_out": int(float(row.get("audio_out") or 0))})
                except Exception:
                    continue
        return out
    except Exception:
        return []


def quota_report(days: int = 7, chain: list[dict] | None = None, env=None) -> dict:
    """Per-provider quota/health picture for the portal: health + local cost-log usage per model.

    Only local data (provider_health.json + cost.csv); never includes API keys."""
    get = env if callable(env) else (env or os.environ).get
    days = max(1, min(int(days or 7), 90))
    today = time.strftime("%Y-%m-%d")
    rows = _usage_rows(days)
    agg: dict[str, dict] = {}
    for r in rows:
        a = agg.setdefault(r["model"], {"calls": 0, "cost_usd": 0.0, "today_cost_usd": 0.0, "tokens_in": 0,
                                        "tokens_out": 0, "last_used": 0.0})
        a["calls"] += 1
        a["cost_usd"] += r["usd"]
        if r["day"] == today:
            a["today_cost_usd"] += r["usd"]
        a["tokens_in"] += r["text_in"]
        a["tokens_out"] += r["text_out"]
        a["last_used"] = max(a["last_used"], r["ts"])
    health = {h["model"]: h for h in snapshot()}

    def _row(model: str, provider_id: str = "", provider_name: str = "", primary: bool = False) -> dict:
        a = agg.get(model, {"calls": 0, "cost_usd": 0.0, "today_cost_usd": 0.0, "tokens_in": 0, "tokens_out": 0,
                            "last_used": 0.0})
        h = health.get(model, {})
        return {"model": model, "provider_id": provider_id, "provider_name": provider_name, "primary": primary,
                "free": is_free_model(model), "calls": int(a["calls"]), "cost_usd": round(a["cost_usd"], 6),
                "today_cost_usd": round(a["today_cost_usd"], 6), "tokens_in": int(a["tokens_in"]),
                "tokens_out": int(a["tokens_out"]), "last_used": a["last_used"],
                "ok": int(h.get("ok", 0)), "fail": int(h.get("fail", 0)), "consec_fail": int(h.get("consec_fail", 0)),
                "avg_latency_ms": float(h.get("avg_latency_ms", 0.0)), "cooling": bool(h.get("cooling", False)),
                "cooldown_s": float(h.get("cooldown_s", 0.0)), "last_error": h.get("last_error", ""),
                "last_ts": float(h.get("last_ts", 0.0))}

    out_rows: list[dict] = []
    seen: set[str] = set()
    chain_list = list(chain or [])
    for i, c in enumerate(chain_list):
        m = str(c.get("model") or "").strip()
        if not m or m in seen:
            continue
        seen.add(m)
        out_rows.append(_row(m, str(c.get("id") or ""), str(c.get("name") or ""), primary=(i == 0)))
    for m in sorted(agg, key=lambda x: -agg[x]["cost_usd"]):
        if m not in seen:
            out_rows.append(_row(m))
    for m, h in health.items():
        if m not in seen and m not in agg:
            out_rows.append(_row(m))
    primary_model = str(chain_list[0].get("model") or "") if chain_list else ""
    strong = strong_model_for(primary_model, get) if primary_model else None
    smart_on = bool(features.on("smart_router", env=get))
    return {"days": days, "providers": out_rows,
            "totals": {"calls": sum(int(r["calls"]) for r in out_rows),
                       "cost_usd": round(sum(float(r["cost_usd"]) for r in out_rows), 6),
                       "today_cost_usd": round(sum(float(r["today_cost_usd"]) for r in out_rows), 6)},
            "smart": {"enabled": smart_on, "strong_model": strong or "",
                      "complex_routing": bool(smart_on and strong),
                      "ultra": ultra_mode(get),
                      "description": ("Complex tasks try VANI_STRONG_MODEL first, then the active model and chain."
                                      if smart_on and strong and ultra_mode(get) != "off" else
                                      "Uses the active model and fallback chain in order (set VANI_STRONG_MODEL to"
                                      " route complex tasks to a stronger model).")}}


def route_plan(chain: list[dict] | None = None, task: str = "", env=None) -> dict:
    """Which model would handle ``task`` right now (preview for the portal)."""
    get = env if callable(env) else (env or os.environ).get
    chain_list = list(chain or [])
    primary = str(chain_list[0].get("model") or "") if chain_list else ""
    strong = strong_model_for(primary, get) if primary else None
    smart_on = bool(features.on("smart_router", env=get))
    chosen = choose_model(task, primary, get) if task else None
    return {"task": (task or "")[:200], "primary_model": primary, "complexity": estimate_complexity(task) if task else "",
            "smart_enabled": smart_on, "strong_model": strong or "", "ultra": ultra_mode(get),
            "chosen_model": chosen or primary,
            "fallback_chain": [str(c.get("model") or "") for c in chain_list[1:] if c.get("model")]}
