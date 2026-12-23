"""Recorded browser workflows (macros).

Say "learn this as results check", perform the browser steps in Chrome (with Deep or by hand through the
local quick commands), then "save learning". Later "run workflow results check" replays those steps without
any AI call. Typed text is never saved: each typing step becomes a slot (input1, input2...) whose value is
supplied at replay time, which also keeps passwords, OTPs and personal text out of the workflow file.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from .vault import data_dir

STORE = data_dir() / "workflows.json"
MAX_STEPS = 80
MAX_WORKFLOWS = 60
_ACTIVE: dict | None = None
_REPLAYING = False
_LOCK = threading.RLock()

_RISKY = re.compile(
    r"\b(submit|send|post|publish|pay|buy|purchase|order|checkout|check out|delete|remove|apply|confirm|"
    r"transfer|withdraw|book|place order|sign|unsubscribe)\b", re.I)


# ---------------- store ----------------
def _load() -> dict:
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(data: dict) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    if len(data) > MAX_WORKFLOWS:
        keep = sorted(data.values(), key=lambda x: x.get("updated", ""), reverse=True)[:MAX_WORKFLOWS]
        data = {x["name"]: x for x in keep}
    tmp = STORE.with_suffix(STORE.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, STORE)


def _clean_name(name: str) -> str:
    n = re.sub(r"\s+", " ", (name or "").strip().strip(" .!?")).lower()
    n = re.sub(r"^(?:workflow|macro)\s+", "", n)
    n = re.sub(r"^(?:a|the|my)\s+", "", n)
    if not n or len(n) > 60:
        raise ValueError("Give the workflow a short name (1-60 characters), like: learn this as results check.")
    return n


def _find_key(data: dict, name: str) -> str | None:
    want = re.sub(r"\s+", " ", (name or "").strip().lower())
    if want in data:
        return want
    hits = [k for k in data if k == want or k.startswith(want + " ") or want in k]
    return hits[0] if hits else None


# ---------------- recording ----------------
def is_recording() -> str | None:
    with _LOCK:
        return _ACTIVE["name"] if _ACTIVE else None


def start(name: str) -> str:
    global _ACTIVE
    clean = _clean_name(name)
    with _LOCK:
        if _ACTIVE is not None:
            raise ValueError(f"Already learning '{_ACTIVE['name']}'. Say 'save learning' or 'cancel learning' first.")
        _ACTIVE = {"name": clean, "steps": [], "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    return clean


def cancel() -> int:
    global _ACTIVE
    with _LOCK:
        n = len(_ACTIVE["steps"]) if _ACTIVE else 0
        _ACTIVE = None
        return n


def stop(rename: str | None = None) -> dict:
    global _ACTIVE
    with _LOCK:
        if _ACTIVE is None:
            raise ValueError("I'm not learning a workflow right now. Say: learn this as <name>.")
        active = _ACTIVE
        _ACTIVE = None
        name = _clean_name(rename) if rename else active["name"]
        if not active["steps"]:
            raise ValueError("No browser steps were recorded, so nothing was saved. Do the steps in Chrome while learning, then say 'save learning'.")
        data = _load()
        entry = {"name": name, "steps": active["steps"], "created": active["started"],
                 "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
        data[name] = entry
        _save(data)
        return entry


def _needed_slots(steps: list[dict]) -> list[str]:
    seen = []
    for st in steps:
        for m in re.finditer(r"\{\{(\w+)\}\}", str(st.get("text", "")) + " " + str(st.get("url", "")) + " " + str(st.get("option", ""))):
            if m.group(1) not in seen:
                seen.append(m.group(1))
    return seen


def capture(step: dict) -> None:
    """Called by browser/desktop methods after a successful action. Ignored when not learning or during replay."""
    with _LOCK:
        if _ACTIVE is None or _REPLAYING:
            return
        st = dict(step)
        if st.get("op") in ("type_text", "desk_type"):
            # Typed text is never stored: it becomes a slot supplied when the workflow runs.
            slot = f"input{sum(1 for x in _ACTIVE['steps'] if x.get('slot')) + 1}"
            st["slot"] = slot
            st["text"] = "{{" + slot + "}}"
        if len(_ACTIVE["steps"]) >= MAX_STEPS:
            return
        _ACTIVE["steps"].append(st)


_DESK_OPS = {"desk_open", "desk_focus", "desk_click", "desk_type", "desk_keys", "desk_pick_file"}


def needs_browser(entry: dict) -> bool:
    """False for a pure Windows-app (desktop) workflow that can replay without Chrome."""
    return any(st.get("op") not in _DESK_OPS for st in entry.get("steps", []))


def _desk_name(target: str) -> str:
    """Turn a state label like Button "Save" into the form Desktop.click_name expects (Button 'Save')."""
    t = (target or "").strip()
    m = re.match(r'^(\w+)\s+"(.*)"$', t)
    return f"{m.group(1)} '{m.group(2)}'" if m else t


def _desk_session():
    """A Desktop proxy for workflow replay: every call runs on the shared UIA thread."""
    from .desktop import Desktop
    from .uia import uia_call

    class _Proxy:
        def __init__(self):
            self._d = Desktop()

        def __getattr__(self, name):
            attr = getattr(self._d, name)
            if not callable(attr):
                return attr
            timeout = 150.0 if name == "run_command" else 60.0
            return lambda *a, **k: uia_call(attr, *a, timeout=timeout, **k)

    class _Session:
        def __enter__(self):
            return _Proxy()

        def __exit__(self, *exc):
            return False

    return _Session()


# ---------------- query / delete ----------------
def list_workflows() -> list[dict]:
    data = _load()
    rows = sorted(data.values(), key=lambda x: x.get("updated", ""), reverse=True)
    return [{"name": x["name"], "steps": len(x.get("steps", [])), "updated": x.get("updated", ""),
             "slots": _needed_slots(x.get("steps", []))} for x in rows]


def get(name: str) -> dict | None:
    data = _load()
    key = _find_key(data, name)
    return data.get(key) if key else None


def delete(name: str) -> bool:
    data = _load()
    key = _find_key(data, name)
    if not key:
        return False
    del data[key]
    _save(data)
    return True


def export_all() -> list[dict]:
    """Full workflow entries (steps included) newest first — used by the portal Workflow board."""
    data = _load()
    rows = sorted(data.values(), key=lambda x: x.get("updated", ""), reverse=True)
    return [{"name": x.get("name", ""), "steps": list(x.get("steps", [])), "slots": _needed_slots(x.get("steps", [])),
             "created": x.get("created", ""), "updated": x.get("updated", "")} for x in rows]


def upsert(name: str, steps) -> dict:
    """Create/update a workflow from the portal step editor (validated, max 80 steps)."""
    if not features_on_workflow_board():
        raise ValueError("Workflow board is off (Settings → Features).")
    clean = _clean_name(name)
    if not isinstance(steps, list):
        raise ValueError("steps must be a list.")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"A workflow can have at most {MAX_STEPS} steps.")
    out: list[dict] = []
    for i, st in enumerate(steps, 1):
        if not isinstance(st, dict):
            raise ValueError(f"Step {i} must be an object.")
        op = str(st.get("op") or "").strip()
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", op):
            raise ValueError(f"Step {i} needs a valid op name (like click, type_text, navigate, wait, desk_open).")
        clean_st = {}
        for k, v in st.items():
            if not isinstance(k, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,39}", k):
                continue
            if v is None or isinstance(v, (str, int, float, bool)):
                clean_st[k] = v[:2000] if isinstance(v, str) else v
            elif isinstance(v, (list, tuple)) and all(isinstance(x, (str, int, float, bool)) for x in v[:40]):
                clean_st[k] = list(v[:40])
            elif isinstance(v, dict):
                clean_st[k] = {str(a)[:40]: (b[:500] if isinstance(b, str) else b) for a, b in list(v.items())[:20]
                               if isinstance(a, (str, int, float)) and isinstance(b, (str, int, float, bool))}
        clean_st["op"] = op
        out.append(clean_st)
    data = _load()
    key = _find_key(data, clean) or clean
    old = data.get(key, {})
    entry = {"name": clean, "steps": out, "created": old.get("created") or time.strftime("%Y-%m-%d %H:%M:%S"),
             "updated": time.strftime("%Y-%m-%d %H:%M:%S")}
    data[clean] = entry
    _save(data)
    return {**entry, "slots": _needed_slots(out)}


def features_on_workflow_board() -> bool:
    try:
        from . import features
        return features.on("workflow_board")
    except Exception:
        return True


def substitute(text: str, params: dict) -> str:
    def rep(m):
        k = m.group(1)
        if k not in params:
            raise KeyError(k)
        return str(params[k])
    return re.sub(r"\{\{(\w+)\}\}", rep, str(text or ""))


# ---------------- replay ----------------
def _lines(state: str) -> list[tuple[int, str]]:
    return [(int(i), rest.strip()) for i, rest in re.findall(r"^\[(\d+)\]\s+(.+)$", state or "", re.M)]


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())


def find_element_id(state: str, target: str, occurrence: int = 0) -> int:
    lines = _lines(state)
    t = _norm(target)
    exact = [i for i, rest in lines if _norm(rest) == t]
    if not exact:
        quoted = re.search(r'"(.+?)"', target or "")
        needle = _norm(quoted.group(1) if quoted else target)
        if needle:
            exact = [i for i, rest in lines if needle in _norm(rest)]
    if not exact:
        raise LookupError(f"could not find {target!r} on the page")
    return exact[min(max(0, occurrence), len(exact) - 1)]


def replay(browser, name: str, params: dict | None = None, confirm=None, stop_event=None) -> str:
    global _REPLAYING
    entry = get(name)
    if not entry:
        names = ", ".join(x["name"] for x in list_workflows()[:8])
        return f"I don't know a workflow called '{name}'." + (f" Saved workflows: {names}." if names else " No workflows are saved yet.")
    steps = entry.get("steps", [])
    params = dict(params or {})
    slots = _needed_slots(steps)
    if len(slots) == 1 and slots[0] not in params and "value" in params:
        params[slots[0]] = params["value"]
    missing = [s for s in slots if s not in params]
    if missing:
        return (f"Workflow '{entry['name']}' needs a value. Say: run workflow {entry['name']} with <value>.")
    with _LOCK:
        if _REPLAYING:
            return "Another workflow is already running."
        _REPLAYING = True
    done = 0
    from contextlib import nullcontext
    has_desk = any(st.get("op") in _DESK_OPS for st in steps)
    try:
        desk_cm = _desk_session() if has_desk else nullcontext(None)
        try:
            desk_ctx = desk_cm.__enter__()
        except Exception as e:
            return f"Workflow '{entry['name']}' could not start Windows UI Automation: {str(e)[:140]}"
        try:
            for idx, st in enumerate(steps, start=1):
                if stop_event is not None and stop_event.is_set():
                    return f"Stopped after {done} step(s). Nothing after that was run."
                op = st.get("op")
                try:
                    if op == "desk_open":
                        r = desk_ctx.open_app(st.get("name", ""), substitute(st.get("target", ""), params))
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:160])
                    elif op == "desk_focus":
                        r = desk_ctx.focus(st.get("title", ""))
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:160])
                    elif op == "desk_click":
                        target = st.get("target", "")
                        if _RISKY.search(target):
                            allowed = confirm(f"Workflow '{entry['name']}' wants to click {target}. Continue?") if confirm else False
                            if not allowed:
                                return f"Cancelled before step {idx} ({target}). Nothing was clicked."
                        r = desk_ctx.click_name(_desk_name(target), bool(st.get("double")))
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:160])
                    elif op == "desk_type":
                        target = st.get("target", "")
                        text = substitute(st.get("text", ""), params)
                        if target:
                            r = desk_ctx.click_name(_desk_name(target))
                            if str(r).startswith("FAILED"):
                                raise RuntimeError(str(r)[:160])
                        r = desk_ctx.type_into(None, text, bool(st.get("press_enter")))
                        if str(r).startswith(("FAILED", "Refused")):
                            raise RuntimeError(str(r)[:160])
                    elif op == "desk_keys":
                        r = desk_ctx.keys(st.get("keys", ""))
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:160])
                    elif op == "desk_pick_file":
                        r = desk_ctx.pick_file(substitute(st.get("path", ""), params))
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:160])
                    elif op == "navigate":
                        url = substitute(st.get("url", ""), params)
                        r = browser.navigate(url)
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:120])
                    elif op == "new_tab":
                        url = substitute(st.get("url", ""), params)
                        r = browser.new_tab(url)
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:120])
                    elif op == "click":
                        target = st.get("target", "")
                        if _RISKY.search(target):
                            allowed = confirm(f"Workflow '{entry['name']}' wants to click {target}. Continue?") if confirm else False
                            if not allowed:
                                return f"Cancelled before step {idx} ({target}). Nothing was clicked."
                        state = browser.state()
                        eid = find_element_id(state, target, int(st.get("occurrence", 0)))
                        r = browser.click(eid)
                        if str(r).startswith("FAILED"):
                            raise RuntimeError(str(r)[:120])
                    elif op == "type_text":
                        target = st.get("target", "")
                        state = browser.state()
                        eid = find_element_id(state, target, int(st.get("occurrence", 0)))
                        text = substitute(st.get("text", ""), params)
                        r = browser.type_text(eid, text, bool(st.get("press_enter")))
                        if str(r).startswith(("FAILED", "Refused")):
                            raise RuntimeError(str(r)[:120])
                    elif op == "select_option":
                        state = browser.state()
                        eid = find_element_id(state, st.get("target", ""), int(st.get("occurrence", 0)))
                        r = browser.select_option(eid, substitute(st.get("option", ""), params))
                    elif op == "press_key":
                        r = browser.press_key(st.get("key", ""))
                    elif op == "scroll":
                        r = browser.scroll(st.get("direction", "down"))
                    elif op == "go_back":
                        r = browser.go_back()
                    elif op == "wait":
                        time.sleep(max(0.0, min(float(st.get("seconds", 0.5)), 10.0)))
                    else:
                        raise RuntimeError(f"unknown step type {op!r}")
                    if op != "wait" and st.get("pause"):
                        time.sleep(max(0.0, min(float(st["pause"]), 3.0)))
                except KeyError as e:
                    return f"Workflow '{entry['name']}' needs a value for slot {e}."
                except Exception as e:
                    return f"Workflow '{entry['name']}' stopped at step {idx} ({op}): {str(e)[:160]}"
                done += 1
        finally:
            try:
                desk_cm.__exit__(None, None, None)
            except Exception:
                pass
    finally:
        with _LOCK:
            _REPLAYING = False
    return f"Ran workflow '{entry['name']}': {done} step(s) done."


def active_steps() -> list[dict]:
    with _LOCK:
        return [dict(x) for x in (_ACTIVE["steps"] if _ACTIVE else [])]
