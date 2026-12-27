"""Multi-agent Brain Router (0.47.0) — DeepSeek V4.1 for complex tasks, free provider keys for the rest, local/offline
Ollama model as last resort, with user settings + multi-agent team (supervisor → workers → writer → critic).

Settings live in %LOCALAPPDATA%\\Vani\\brain_settings.json (dashboard Today → AI Brain & Agents card; env defaults below).
No API key is ever logged or returned in snapshots (only *_available booleans). All network calls go through
`complete()`, which is injectable as `complete_fn` for tests.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from . import providers
from .vault import data_dir

FILE = data_dir() / "brain_settings.json"
_LOCK = threading.RLock()
_MODES = ("auto", "strong", "free", "offline")
_LAST = {"at": 0.0, "goal": "", "result": None}
_TRACE: list[dict] = []


def _env(k, default=""):
    return (os.environ.get(k) or "").strip() or default


def defaults(env=None) -> dict:
    get = env if callable(env) else (env or os.environ).get
    def g(k, d):
        return (get(k) or "").strip() or d
    try:
        cap = int(g("VANI_STRONG_MAX_CALLS", "3"))
    except Exception:
        cap = 3
    try:
        subs = int(g("VANI_MAX_SUBAGENTS", "2"))
    except Exception:
        subs = 2
    return {
        "mode": (g("VANI_AI_ROUTER", "auto").lower() if g("VANI_AI_ROUTER", "auto").lower() in _MODES else "auto"),
        "complex_model": g("VANI_COMPLEX_MODEL", "deepseek-v4.1-flash"),
        "strong_max_calls": max(0, min(12, cap)),
        "multi_agent": g("VANI_MULTI_AGENT", "on").lower() not in ("0", "off", "false", "no"),
        "max_subagents": max(1, min(4, subs)),
        "verifier": g("VANI_BRAIN_VERIFIER", "on").lower() not in ("0", "off", "false", "no"),
        "offline_url": g("VANI_OLLAMA_URL", "http://127.0.0.1:11434/v1").rstrip("/"),
        "offline_model": g("VANI_OLLAMA_MODEL", "qwen3:4b"),
        "role_models": {},
    }


def load(env=None) -> dict:
    cfg = defaults(env)
    try:
        saved = json.loads(Path(FILE).read_text(encoding="utf-8")) if Path(FILE).is_file() else {}
        if isinstance(saved, dict):
            for k in cfg:
                if k in saved:
                    cfg[k] = saved[k]
    except Exception:
        pass
    return cfg


def save(fields: dict, env=None) -> dict:
    """Validate + persist settings (only known keys). Returns the full config."""
    cfg = load(env)
    if not isinstance(fields, dict):
        raise ValueError("Settings dict chahiye.")
    if "mode" in fields:
        m = str(fields.get("mode") or "").strip().lower()
        if m not in _MODES:
            raise ValueError("mode auto / strong / free / offline me se ek ho.")
        cfg["mode"] = m
    if "complex_model" in fields:
        cm = str(fields.get("complex_model") or "").strip()
        if cm and cm not in providers.OPENCODE_MODELS:
            raise ValueError("complex_model DeepSeek V4.1 Flash (deepseek-v4.1-flash) ya V4 Pro (deepseek-v4-pro) ho.")
        if cm:
            cfg["complex_model"] = cm
    for k, lo, hi in (("strong_max_calls", 0, 12), ("max_subagents", 1, 4)):
        if k in fields:
            try:
                cfg[k] = max(lo, min(hi, int(fields[k])))
            except Exception:
                raise ValueError(f"{k} number hona chahiye ({lo}–{hi}).")
    for k in ("multi_agent", "verifier"):
        if k in fields:
            cfg[k] = bool(fields[k])
    if "offline_url" in fields:
        u = str(fields.get("offline_url") or "").strip().rstrip("/")
        if u and not re.match(r"^https?://", u):
            raise ValueError("offline_url http:// se shuru hona chahiye (e.g. http://127.0.0.1:11434/v1).")
        cfg["offline_url"] = u or defaults(env)["offline_url"]
    if "offline_model" in fields:
        om = str(fields.get("offline_model") or "").strip()
        if not om:
            raise ValueError("offline_model khali nahi ho sakta (e.g. qwen3:4b).")
        cfg["offline_model"] = om[:80]
    if "role_models" in fields and isinstance(fields["role_models"], dict):
        clean = {}
        for role, val in fields["role_models"].items():
            if str(role) in ("supervisor", "worker", "writer", "critic") and str(val) in ("auto", "strong", "free", "offline"):
                clean[str(role)] = str(val)
        cfg["role_models"] = clean
    with _LOCK:
        Path(FILE).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(FILE).with_name(f"brain_settings.{os.getpid()}.{time.time_ns()}.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            os.replace(tmp, Path(FILE))
        except Exception:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
    return cfg


def _strong_route(cfg):
    """OpenCode Go DeepSeek V4.1 route when OPENCODE_API_KEY is configured (Go endpoint + chosen OpenCode model)."""
    env = os.environ
    try:
        chain = providers.provider_chain(env, primary="opencode", fallback=False)
    except Exception:
        chain = []
    oc = next((r for r in chain if r.get("id") == "opencode"), None)
    if not oc:
        return None
    model = str(cfg.get("complex_model") or "deepseek-v4.1-flash")
    if model not in providers.OPENCODE_MODELS:
        model = "deepseek-v4.1-flash"
    return {"tier": "strong", "id": "opencode", "name": "DeepSeek V4.1 (OpenCode Go)", "key": oc["key"],
            "base_url": oc["base_url"], "model": model}


def _free_routes(cfg):
    """Configured free-key brain providers in user/fallback order (everything except OpenCode strong tier)."""
    env = os.environ
    try:
        chain = providers.provider_chain(env, primary=None, fallback=True)
    except Exception:
        chain = []
    out = []
    for r in chain:
        if r.get("id") == "opencode":
            continue
        out.append({"tier": "free", "id": r["id"], "name": r.get("name") or r["id"], "key": r["key"],
                    "base_url": r["base_url"], "model": r["model"]})
    if not out:  # only OpenCode key configured → it acts as the $0 brain for normal tasks too
        try:
            chain = providers.provider_chain(env, primary="opencode", fallback=False)
        except Exception:
            chain = []
        for r in chain:
            out.append({"tier": "free", "id": r["id"], "name": r.get("name") or r["id"], "key": r["key"],
                        "base_url": r["base_url"], "model": r["model"]})
    return out


def _offline_route(cfg):
    url = str(cfg.get("offline_url") or "").rstrip("/")
    model = str(cfg.get("offline_model") or "")
    if not url or not model:
        return None
    return {"tier": "offline", "id": "offline", "name": "Offline model (Ollama)", "key": "", "base_url": url, "model": model}


def snapshot(cfg=None) -> dict:
    cfg = cfg or load()
    strong = _strong_route(cfg)
    free = _free_routes(cfg)
    off = _offline_route(cfg)
    return {
        "settings": cfg,
        "strong_available": bool(strong),
        "strong_name": (strong or {}).get("name", ""),
        "strong_model": (strong or {}).get("model", cfg.get("complex_model", "")),
        "free_available": [r["id"] for r in free],
        "free_models": [{"id": r["id"], "model": r["model"]} for r in free],
        "offline_configured": bool(off),
        "offline_url": (off or {}).get("base_url", cfg.get("offline_url", "")),
        "offline_model": (off or {}).get("model", cfg.get("offline_model", "")),
        "modes": list(_MODES),
        "complex_models": list(providers.OPENCODE_MODELS),
        "last_run": _LAST.get("result") if _LAST.get("result") else None,
        "last_at": _LAST.get("at", 0.0),
    }


def _is_complex(task: str, role: str) -> bool:
    from . import router
    try:
        if router.is_complex(task) or router.is_complex(task + " " + (role or "")):
            return True
    except Exception:
        pass
    t = (task or "").strip()
    return len(t.split()) >= 55 and bool(re.search(r"(?i)\b(plan|design|research|debug|architecture|analyse|analyze|prove|compare|multi)\b", t))


def routes_for(task: str, role: str = "worker", cfg=None, used_strong: int = 0) -> list[dict]:
    """Ordered route chain for this task/role honoring settings (strong → free keys → offline)."""
    cfg = cfg or load()
    strong = _strong_route(cfg)
    free = _free_routes(cfg)
    offline = _offline_route(cfg)
    mode = cfg.get("mode", "auto")
    role_over = (cfg.get("role_models") or {}).get(role)
    if role_over and role_over != "auto":
        mode = role_over
    complex_task = _is_complex(task, role)
    if mode == "offline":
        return [offline] if offline else []
    if mode == "free":
        return free + ([offline] if offline else [])
    if mode == "strong":
        allow = strong is not None and (used_strong < int(cfg.get("strong_max_calls", 3)) or used_strong == 0)
        return ([strong] if allow else []) + free + ([offline] if offline else [])
    # auto: complex tasks → DeepSeek V4.1 first (budgeted), everything else → free keys, offline last
    out = []
    if complex_task and strong is not None and used_strong < int(cfg.get("strong_max_calls", 3)):
        out.append(strong)
    out += free
    if offline:
        out.append(offline)
    return out


def _post_chat(route: dict, messages: list, max_tokens: int, timeout: float) -> str:
    import requests
    headers = {"Content-Type": "application/json", "User-Agent": "Deep-Assistant/0.47.0"}
    if route.get("id") == "opencode":
        from .agent import opencode_headers
        headers.update(opencode_headers(route["base_url"]) or {})
    key = str(route.get("key") or "")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    payload = {"model": route["model"], "messages": messages, "max_tokens": int(max_tokens), "temperature": 0.2}
    r = requests.post(str(route["base_url"]).rstrip("/") + "/chat/completions", headers=headers, json=payload, timeout=float(timeout))
    if getattr(r, "status_code", 0) != 200:
        raise RuntimeError(f"HTTP {getattr(r, 'status_code', '?')}: {str(getattr(r, 'text', ''))[:120]}")
    data = r.json() if hasattr(r, "json") else json.loads(r.text)
    txt = (((data or {}).get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    if not str(txt).strip():
        raise RuntimeError("empty model response")
    return str(txt)


def complete(messages: list, task: str = "", role: str = "worker", cfg=None, max_tokens: int = 900,
             timeout: float = 70.0, complete_fn=None, budget: dict | None = None, trace: list | None = None) -> dict:
    """Try routes in order; returns {ok, text, route, attempts}. `complete_fn(route, messages, max_tokens, timeout)` injectable."""
    cfg = cfg or load()
    budget = budget if budget is not None else {"strong": 0}
    trace = trace if trace is not None else _TRACE
    routes = routes_for(task, role, cfg, used_strong=int(budget.get("strong", 0)))
    attempts = []
    for route in routes:
        if route["tier"] == "strong" and int(budget.get("strong", 0)) >= int(cfg.get("strong_max_calls", 3)) and attempts:
            continue
        t0 = time.time()
        try:
            if complete_fn is not None:
                text = complete_fn(route, messages, max_tokens, timeout)
            else:
                text = _post_chat(route, messages, max_tokens, timeout)
            if not str(text or "").strip():
                raise RuntimeError("empty response")
            if route["tier"] == "strong":
                budget["strong"] = int(budget.get("strong", 0)) + 1
            ms = round((time.time() - t0) * 1000, 1)
            try:
                from . import router as _r
                _r.record(str(route.get("model") or ""), True, ms)
            except Exception:
                pass
            rec = {"role": role, "tier": route["tier"], "id": route.get("id"), "model": route.get("model"), "ms": ms}
            trace.append(rec)
            return {"ok": True, "text": str(text).strip(), "route": {k: route.get(k) for k in ("tier", "id", "model", "name")},
                    "attempts": attempts + [{"tier": route["tier"], "model": route.get("model"), "ok": True}]}
        except Exception as e:
            ms = round((time.time() - t0) * 1000, 1)
            attempts.append({"tier": route["tier"], "id": route.get("id"), "model": route.get("model"), "ok": False,
                             "error": f"{type(e).__name__}: {str(e)[:120]}"})
            trace.append({"role": role, "tier": route["tier"], "id": route.get("id"), "model": route.get("model"),
                          "ok": False, "ms": ms, "error": str(e)[:120]})
            if route["tier"] != "offline":
                try:
                    from . import router as _r
                    _r.record(str(route.get("model") or ""), False, ms, str(e)[:120])
                except Exception:
                    pass
    return {"ok": False, "text": "", "route": None, "attempts": attempts, "error": "Koi brain route kaam nahi kiya."}


def ping_offline(cfg=None, timeout: float = 2.5) -> dict:
    """Check whether the configured Ollama-compatible local server answers /models."""
    cfg = cfg or load()
    url = str(cfg.get("offline_url") or "").rstrip("/")
    if not url:
        return {"ok": False, "error": "offline_url khali hai"}
    try:
        import requests
        r = requests.get(url + "/models", timeout=float(timeout))
        if getattr(r, "status_code", 0) == 200:
            data = r.json() if hasattr(r, "json") else {}
            ids = [str(m.get("id") or m.get("name") or "") for m in (data.get("data") or []) if isinstance(m, dict)]
            want = str(cfg.get("offline_model") or "")
            return {"ok": True, "models": ids[:20], "model_present": (want in ids) if ids else None,
                    "message": (f"Offline model server reachable — {len(ids)} model(s) mile"
                                + (f"; {want} {'ready' if want in ids else 'list me nahi hai (ollama pull karo)'}." if want else "."))}
        return {"ok": False, "error": f"HTTP {getattr(r, 'status_code', '?')}"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:100]}"}


def _parse_json_obj(text: str) -> dict | None:
    s = str(text or "")
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    cand = m.group(1) if m else None
    if cand is None:
        a = s.find("{")
        b = s.rfind("}")
        if a >= 0 and b > a:
            cand = s[a:b + 1]
    if not cand:
        return None
    try:
        j = json.loads(cand)
        return j if isinstance(j, dict) else None
    except Exception:
        return None


def run_team(goal: str, context: str = "", cfg=None, complete_fn=None, max_agents: int | None = None) -> dict:
    """Multi-agent run: Supervisor plan → parallel workers → writer synthesis → critic verification.
    Returns plan, subtask results, verification, final answer and route trace. Always returns a dict (no crash)."""
    cfg = cfg or load()
    goal = " ".join(str(goal or "").split())
    if not goal:
        return {"ok": False, "error": "Goal khali hai.", "final": "", "subtasks": [], "trace": []}
    budget = {"strong": 0}
    trace: list[dict] = []
    agents = 1 if not cfg.get("multi_agent", True) else max(1, min(int(max_agents or cfg.get("max_subagents") or 2), 4))
    complex_goal = _is_complex(goal, "supervisor")
    out = {"ok": False, "goal": goal, "mode": cfg.get("mode"), "multi_agent": bool(cfg.get("multi_agent", True)),
           "complex": complex_goal, "plan": "", "subtasks": [], "verification": {}, "final": "", "trace": trace,
           "strong_calls": 0, "routes": []}
    # 1) supervisor plan (DeepSeek V4.1 first for complex goals)
    plan_prompt = [
        {"role": "system", "content": "You are the Supervisor agent of Deep. Break the user's goal into at most N small, "
         "independent, verifiable subtasks. Reply ONLY JSON: {\"summary\":\"...\",\"subtasks\":[{\"title\":\"...\","
         "\"instruction\":\"...\"}],\"verification\":[\"checks...\"]}. N=" + str(agents if cfg.get("multi_agent", True) else 1)},
        {"role": "user", "content": f"Goal: {goal}\nContext: {context[:1500] if context else '(none)'}"},
    ]
    if cfg.get("multi_agent", True):
        r = complete(plan_prompt, task=goal, role="supervisor", cfg=cfg, max_tokens=700, complete_fn=complete_fn, budget=budget, trace=trace)
        plan_obj = _parse_json_obj(r.get("text", "")) if r.get("ok") else None
        subs = []
        if plan_obj and isinstance(plan_obj.get("subtasks"), list):
            for it in plan_obj["subtasks"][:agents]:
                if isinstance(it, dict) and str(it.get("instruction") or it.get("title") or "").strip():
                    subs.append({"title": str(it.get("title") or "")[:90], "instruction": str(it.get("instruction") or it.get("title"))[:900]})
        if not subs:
            subs = [{"title": "Main task", "instruction": goal}]
        out["plan"] = str((plan_obj or {}).get("summary") or (r.get("text") if r.get("ok") else ""))[:600]
        out["routes"].append({"role": "supervisor", "route": r.get("route"), "ok": r.get("ok")})
    else:
        subs = [{"title": "Main task", "instruction": goal}]

    # 2) workers (normal subtasks go to free keys / offline unless budget allows strong on complex subtask)
    def run_one(item):
        msgs = [{"role": "system", "content": "You are a focused Deep worker agent. Answer the subtask directly, with "
                 "concrete steps/facts. If unsure say so; never invent citations."},
                {"role": "user", "content": f"Overall goal: {goal}\nSubtask: {item['instruction']}\nContext: {context[:1200] if context else '(none)'}"}]
        rr = complete(msgs, task=item["instruction"], role="worker", cfg=cfg, max_tokens=650, complete_fn=complete_fn,
                      budget=budget, trace=trace)
        return {"title": item["title"], "instruction": item["instruction"], "ok": bool(rr.get("ok")),
                "result": str(rr.get("text") or "")[:1600], "route": rr.get("route"), "attempts": rr.get("attempts", [])}

    with ThreadPoolExecutor(max_workers=max(1, min(agents, len(subs)))) as ex:
        results = list(ex.map(run_one, subs))
    out["subtasks"] = results
    out["routes"] += [{"role": "worker", "route": x.get("route"), "ok": x.get("ok")} for x in results]
    good = [x for x in results if x.get("ok") and str(x.get("result") or "").strip()]
    if not good:
        out["error"] = "Sab workers fail hue — network/API keys/offline model check karo."
        out["final"] = ""
        out["strong_calls"] = int(budget["strong"])
        _LAST.update(at=time.time(), goal=goal, result={"ok": False, "final": "", "goal": goal})
        return out
    evidence = "\n\n".join(f"[{i + 1}] {x['title']}: {x['result']}" for i, x in enumerate(good))
    # 3) writer synthesis (free/offline unless complex and strong budget left — auto router decides)
    wmsg = [{"role": "system", "content": "You are Deep's writer. Synthesize a clear, direct answer in the user's language "
             "(Hinglish if goal is Hinglish). Only use the provided worker evidence; do not invent facts or citations."},
            {"role": "user", "content": f"Goal: {goal}\n\nWorker evidence:\n{evidence[:4500]}"}]
    wr = complete(wmsg, task=goal, role="writer", cfg=cfg, max_tokens=900, complete_fn=complete_fn, budget=budget, trace=trace)
    final = str(wr.get("text") or evidence)[:4500]
    out["routes"].append({"role": "writer", "route": wr.get("route"), "ok": wr.get("ok")})

    # 4) critic / verifier — free/offline check against evidence; if rejected, one rewrite attempt
    ver = {"checked": False, "verified": False, "issues": []}
    if cfg.get("verifier", True):
        vmsg = [{"role": "system", "content": "You are Deep's strict Critic/Verifier. Compare the FINAL answer with the EVIDENCE. "
                 "Reject unsupported/contradicted claims. Reply ONLY JSON: {\"verified\":true|false,\"issues\":[\"...\"]}."},
                {"role": "user", "content": f"Goal: {goal}\n\nEVIDENCE:\n{evidence[:3500]}\n\nFINAL:\n{final[:3000]}"}]
        vr = complete(vmsg, task="Verify the final answer against the evidence: " + goal, role="critic", cfg=cfg,
                      max_tokens=350, complete_fn=complete_fn, budget=budget, trace=trace)
        vo = _parse_json_obj(vr.get("text", "")) if vr.get("ok") else None
        issues = []
        if isinstance(vo, dict) and isinstance(vo.get("issues"), list):
            issues = [str(x)[:200] for x in vo["issues"][:6]]
        verified = bool(vo.get("verified")) if isinstance(vo, dict) else False
        if not vr.get("ok"):
            verified = False
            issues = issues or ["Critic brain reachable nahi tha — verification adhoora."]
        ver = {"checked": True, "verified": verified, "issues": issues}
        out["routes"].append({"role": "critic", "route": vr.get("route"), "ok": vr.get("ok"), "verified": verified})
        if not verified and issues:
            fmsg = [{"role": "system", "content": "Rewrite the FINAL answer to fix the critic's issues using ONLY the evidence. "
                     "If evidence is missing for a claim, say it is unverified."},
                    {"role": "user", "content": f"Goal: {goal}\n\nEVIDENCE:\n{evidence[:3500]}\n\nOLD FINAL:\n{final[:2500]}\n\nISSUES: " + "; ".join(issues)}]
            fr = complete(fmsg, task=goal, role="writer", cfg=cfg, max_tokens=900, complete_fn=complete_fn, budget=budget, trace=trace)
            if fr.get("ok"):
                final = str(fr.get("text") or final)[:4500]
                out["routes"].append({"role": "writer_fix", "route": fr.get("route"), "ok": True})
                ver["revised"] = True
    out["verification"] = ver
    out["final"] = final
    out["ok"] = True
    out["strong_calls"] = int(budget["strong"])
    _LAST.update(at=time.time(), goal=goal, result={"ok": True, "final": final, "verification": ver, "goal": goal})
    try:
        from . import dashboard as _dash
        _dash.record_event("brain", "team task", f"{goal[:80]} · strong_calls={out['strong_calls']} · verified={ver.get('verified')}",
                           status="ok", duration_ms=round(sum(float(x.get("ms") or 0) for x in trace), 1))
    except Exception:
        pass
    return out


def offline_command(text: str, cfg=None, env=None) -> dict:
    """Quick-set offline mode helper used by quick commands: persists mode offline/auto/free/strong."""
    return save({"mode": text}, env=env)


def summary(cfg=None) -> str:
    c = cfg or load()
    snap = snapshot(c)
    rs = routes_for("simple task", "worker", c)
    return (f"AI Brain mode={c['mode']} · complex={c['complex_model']} (strong available: {snap['strong_available']}) · "
            f"free keys: {', '.join(snap['free_available']) or 'none'} · offline={c['offline_url']} / {c['offline_model']} · "
            f"multi-agent={'ON' if c['multi_agent'] else 'OFF'} (max {c['max_subagents']} workers) · verifier={'ON' if c['verifier'] else 'OFF'} · "
            f"strong budget: {c['strong_max_calls']} calls/task · simple route: {[r['tier'] + ':' + r['model'] for r in rs] or 'no route configured'}")
