"""Deep desktop upgrade (0.40.0): deterministic command router, editable plan preview, typed workflows,
per-upload approvals, zero-extra-cost model roles and the ESG reporting recipe.

This module is the single source of truth used by typed, voice and Live entry points for the new mode. It never
performs a side effect while a request is still a draft: a validated plan revision has to be approved first
(focused Run / deliberate Enter outside a text field), and every upload-like transfer needs its own fresh
``allow_once`` approval bound to the exact content fingerprint, destination and step.

All state is local (atomic JSON under ``%LOCALAPPDATA%\\Vani\\flows``); logs/timelines keep sanitized metadata
only and never raw document contents or keys.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid
from pathlib import Path

from .vault import data_dir

DIR: Path | None = None
SESSION = uuid.uuid4().hex
_IO_LOCK = threading.RLock()  # 0.44.0: serialize flow file reads/writes across worker + dashboard threads (Windows replace)

# ------------------------------------------------------------------ services & aliases
SERVICES: dict[str, dict] = {
    "arena": {"id": "arena", "name": "Arena (LM Arena)", "url": "https://lmarena.ai/",
              "agent_url": "https://lmarena.ai/agent", "policy": "manual_handoff",
              "note": "Website terms restrict automated access; Agent Mode is a visible user handoff."},
    "chatgpt": {"id": "chatgpt", "name": "ChatGPT", "url": "https://chatgpt.com/",
                "policy": "manual_handoff", "note": "Consumer chat stays a launch/manual handoff."},
    "qwen": {"id": "qwen", "name": "Qwen", "url": "https://chat.qwen.ai/",
             "policy": "manual_handoff", "note": "Local Qwen is a separate optional worker."},
    "deepseek": {"id": "deepseek", "name": "DeepSeek", "url": "https://chat.deepseek.com/",
                 "policy": "manual_handoff", "note": "OpenCode Go DeepSeek plans separately."},
    "claude": {"id": "claude", "name": "Claude", "url": "https://claude.ai/",
               "policy": "manual_handoff", "note": "Consumer chat is a manual handoff."},
    "stealthwriter": {"id": "stealthwriter", "name": "StealthWriter", "url": "https://stealthwriter.ai/",
                      "policy": "manual_handoff",
                      "note": "Optional owned-draft editing only where the site's terms permit it."},
}
ALIASES = {
    "arena": "arena", "lm arena": "arena", "lmarena": "arena", "lma arena": "arena", "l m arena": "arena",
    "l.m. arena": "arena", "elemarina": "arena", "elemarina ai": "arena", "एलेमरीना": "arena",
    "एल एम एरिना": "arena", "एरिना": "arena", "lm-arena": "arena", "lm_arena": "arena",
    "lmarena.ai": "arena", "lm arena.ai": "arena", "lm arena ai": "arena", "lmarena ai": "arena",
    "llm arena": "arena", "ll arena": "arena",
    "chatgpt": "chatgpt", "chat gpt": "chatgpt", "chat g p t": "chatgpt", "gpt chat": "chatgpt",
    "openai chatgpt": "chatgpt", "चैट जी पी टी": "chatgpt", "चैटजीपीटी": "chatgpt",
    "qwen": "qwen", "qwen chat": "qwen", "क्वेन": "qwen", "क्वेन चैट": "qwen",
    "deepseek": "deepseek", "deep seek": "deepseek", "डीपसीक": "deepseek", "डीप सीक": "deepseek",
    "claude": "claude", "claud": "claude", "क्लॉड": "claude", "क्लाउड": "claude",
    "stealthwriter": "stealthwriter", "stealth writer": "stealthwriter", "स्टेल्थ राइटर": "stealthwriter",
}
_WAKE = re.compile(r"^(?:(?:hey|ok|okay|hi)\s+)?(?:deep\s+ki\s+(?:vani|vaani)|deepu|deepoo|deep|vani|vaani)\b[\s,:-]*", re.I)
_GREETINGS = {"hi", "hii", "hiii", "hello", "helo", "hey", "hey there", "namaste", "namaskar", "namasthe",
              "good morning", "good afternoon", "good evening", "salam", "assalamualaikum", "sat sri akal",
              "हाय", "हैलो", "नमस्ते", "नमस्कार"}
_STATUS_RE = re.compile(r"^(?:what|which)\s+step(?:\s+are\s+you\s+on|\s+is\s+it)?$|^where\s+are\s+you$|"
                        r"^(?:task|plan|workflow)\s+status$|^status\s+(?:of\s+)?(?:the\s+)?(?:task|plan|workflow)$|"
                        r"^kaun\s*se?\s+step|^kis\s+step|^kaunsa\s+step|^abhi\s+kya\s+kar\s+rahe", re.I)
_PAUSE_RE = re.compile(r"^(?:pause|pause (?:task|plan|workflow|run|it)|task pause|ruko|thoda ruko|pause karo)$", re.I)
_RESUME_RE = re.compile(r"^(?:resume|resume (?:task|plan|workflow|run|it)|continue|continue (?:task|plan|workflow)|"
                        r"aage badho|resume karo|continue karo)$", re.I)
_CANCEL_RE = re.compile(r"^(?:stop|stop everything|stop task|stop plan|stop workflow|cancel(?: (?:task|plan|workflow|run))?|"
                        r"cancel karo|task cancel|plan cancel|radd karo|band karo)$", re.I)
_COMPOUND_RE = re.compile(r"\b(?:and then|then|after that|afterwards|uske baad|uske baad|phir|step by step|workflow|"
                          r"plan|prepare|draft|research|dissertation|report|review|merge|render|export|upload|download|"
                          r"attach|submit|save as|final (?:word|pdf|document|file))\b", re.I)
_ACTION_RE = re.compile(r"\b(?:open|kholo|khol do|go to|visit|launch|prepare|draft|research|review|merge|render|export|"
                        r"upload|download|attach|submit|write|create|edit|split|check|verify|save)\b", re.I)


def enabled() -> bool:
    try:
        from . import features
        return bool(features.on("desktop_upgrade"))
    except Exception:
        return True


def normalize(text: str) -> str:
    t = (text or "").replace("\u2019", "'").replace("\u2018", "'").strip()
    t = re.sub(r"\bdeep\s+seek\b", "deepseek", t, flags=re.I)  # keep service names intact before wake stripping
    t = _WAKE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip(" \t\n.,!?;:।")
    t = re.sub(r"\bplease\b", "", t, flags=re.I).strip()
    low = t.lower()
    low = re.sub(r"\bl\s*\.?\s*m\s*\.?\s*arena\b", "lm arena", low)
    low = re.sub(r"\bchat\s+g\s*\.?\s*p\s*\.?\s*t\b", "chatgpt", low)
    low = re.sub(r"\bdeep\s+seek\b", "deepseek", low)
    low = re.sub(r"\s+", " ", low).strip()
    return low


def is_greeting(text: str) -> bool:
    t = normalize(text)
    t = re.sub(r"\s+(?:deep|vani|vaani|deepu|deepoo)$", "", t).strip()
    return t in _GREETINGS


def _service_of(token: str) -> tuple[str, str] | None:
    """Return (service_id, url) for an exact alias; supports optional 'agent mode' suffix for Arena."""
    tok = re.sub(r"\s+", " ", (token or "").strip().lower()).strip(" .")
    if not tok:
        return None
    for suffix in (" agent mode", " agent", " in agent mode", " ka agent mode", " ka agent"):
        if tok.endswith(suffix):
            base = tok[: -len(suffix)].strip()
            sid = ALIASES.get(base)
            if sid:
                return sid, (SERVICES[sid].get("agent_url") or SERVICES[sid]["url"])
    sid = ALIASES.get(tok)
    if sid:
        return sid, SERVICES[sid]["url"]
    return None


def parse_launch(text: str) -> dict | None:
    """Full-utterance exact launch pattern only; returns {services, urls, quiet: True} or None."""
    m = re.fullmatch(r"(?:open|launch|visit|go to|start)\s+(.+)", normalize(text))
    if not m:
        m = re.fullmatch(r"(.+?)\s+(?:kholo|khol do|open karo|open kar do|chalu karo|खोलो|खोल दो|ओपन करो)", normalize(text))
    if not m:
        m = re.fullmatch(r"(.+?)\s+(?:open|launch|start)\s+(?:karo|kar do|kro)", normalize(text))
    if not m:
        return None
    body = m.group(1).strip()
    parts = [p.strip() for p in re.split(r"\s*(?:,|;|\band\b|\baur\b|&|तथा)\s*", body) if p.strip()]
    if not parts or len(parts) > 4:
        return None
    services, urls = [], []
    for p in parts:
        hit = _service_of(p)
        if not hit:
            return None
        sid, url = hit
        if sid not in services:
            services.append(sid)
            urls.append(url)
    return {"kind": "launch", "services": services, "urls": urls, "quiet": True, "planner_calls": 0}


def route(text: str) -> dict:
    """Shared local router for typed, voice and Live entry points."""
    if not enabled():
        return {"kind": "passthrough"}
    raw = (text or "").strip()
    if not raw:
        return {"kind": "passthrough"}
    norm = normalize(raw)
    if not norm:
        return {"kind": "passthrough"}
    if is_greeting(norm):
        return {"kind": "greeting", "reply": "Hi.", "quiet": True, "planner_calls": 0}
    active = latest_active()
    if active and _PAUSE_RE.fullmatch(norm):
        return {"kind": "flow_control", "action": "pause", "flow_id": active["id"]}
    if active and _RESUME_RE.fullmatch(norm):
        return {"kind": "flow_control", "action": "resume", "flow_id": active["id"]}
    if _CANCEL_RE.fullmatch(norm) and active:
        return {"kind": "flow_control", "action": "cancel", "flow_id": active["id"]}
    if _STATUS_RE.fullmatch(norm) or _STATUS_RE.search(norm):
        return {"kind": "status", "quiet": True, "planner_calls": 0}
    try:  # 0.44.0: Auto Research schedule commands (add/list/pause/resume/remove/run now) before compound draft
        from . import research_schedule as _rs
        sc = _rs.match_command(raw)
        if sc is not None:
            return {"kind": "research_schedule", "quiet": True, "planner_calls": 0, **sc}
    except Exception:
        pass
    launch = parse_launch(raw)
    if launch:
        return launch
    if looks_compound(raw, norm):
        return {"kind": "draft", "quiet": True, "planner_calls": 0}
    return {"kind": "passthrough"}


def looks_compound(raw: str, norm: str | None = None) -> bool:
    norm = normalize(raw) if norm is None else norm
    if not norm:
        return False
    if detect_recipe(raw):
        return True
    verbs = len(set(m.group(0).lower() for m in _ACTION_RE.finditer(norm)))
    if _COMPOUND_RE.search(norm) and verbs >= 1:
        if re.search(r"\b(?:prepare|draft|research|dissertation|report|review|merge|render|export|upload|download|"
                     r"attach|submit|workflow|plan|save as|final (?:word|pdf|document|file))\b", norm):
            return True
        if verbs >= 2 and re.search(r"\b(?:then|after that|uske baad|phir|and then|;)\b|,", norm):
            return True
    return False


# ------------------------------------------------------------------ feature flag / storage
def _dir() -> Path:
    d = DIR if DIR is not None else (data_dir() / "flows")
    d.mkdir(parents=True, exist_ok=True)
    return Path(d)


def _path(flow_id: str) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,80}", str(flow_id or "")):
        return None
    return _dir() / f"{flow_id}.json"


def _save(rec: dict) -> dict:
    rec["updated"] = time.time()
    path = _path(rec["id"])
    if path is None:
        raise DeskflowError("invalid workflow id")
    _atomic_write_text(path, json.dumps(_public_storage(rec), ensure_ascii=False))
    return rec


def _public_storage(rec: dict) -> dict:
    """Persisted state excludes live-only approval consumption/session secrets."""
    out = dict(rec)
    out["approvals"] = {k: v for k, v in (rec.get("approvals") or {}).items() if v.get("kind") == "upload"}
    return out


def load_flow(flow_id: str) -> dict | None:
    path = _path(flow_id)
    if not path or not path.is_file():
        return None
    for _ in range(20):
        try:
            with _IO_LOCK:
                rec = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(rec, dict) and rec.get("id"):
                return rec
            return None
        except PermissionError:
            time.sleep(0.01)
        except Exception:
            return None
    return None


def all_flows() -> list[dict]:
    out = []
    with _IO_LOCK:
        files = sorted(_dir().glob("*.json"))
    for p in files:
        try:
            with _IO_LOCK:
                r = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(r, dict) and r.get("id"):
                out.append(r)
        except Exception:
            continue
    out.sort(key=lambda r: float(r.get("updated") or r.get("created") or 0), reverse=True)
    return out


_ACTIVE_STATUSES = ("draft", "ready", "running", "paused", "awaiting_confirmation", "needs_verification")


def latest_active() -> dict | None:
    for r in all_flows():
        if r.get("status") in _ACTIVE_STATUSES:
            return r
    return None


def reset_for_tests() -> None:
    global SESSION
    try:
        for p in _dir().glob("*.json"):
            p.unlink()
    except Exception:
        pass
    SESSION = uuid.uuid4().hex


def _new_session() -> str:
    global SESSION
    SESSION = uuid.uuid4().hex
    return SESSION


class DeskflowError(Exception):
    pass


class StaleRevision(DeskflowError):
    pass


class PlanNotApproved(DeskflowError):
    pass


class UploadBlocked(DeskflowError):
    pass


class QuotaBlocked(DeskflowError):
    pass


# ------------------------------------------------------------------ step registry & validation
OPERATIONS: dict[str, dict] = {
    "site.open": {"title": "Open service page", "foreground": True, "transfer": False,
                  "required": ("url",)},
    "site.manual_handoff": {"title": "Manual handoff on site", "foreground": True, "transfer": False,
                            "required": ("service",)},
    "document.inventory": {"title": "Import draft and inventory sources", "foreground": False, "transfer": False,
                           "required": ("source_path",)},
    "document.extract_and_split": {"title": "Extract and split eligible prose", "foreground": False, "transfer": False,
                                   "required": ("max_words",)},
    "document.review_locally": {"title": "Edit and check chunks locally", "foreground": False, "transfer": False,
                                "required": ()},
    "document.verify_citations": {"title": "Verify citations and reconcile", "foreground": False, "transfer": False,
                                  "required": ()},
    "service.edit_chunks": {"title": "Optional external chunk editing", "foreground": False, "transfer": True,
                            "required": ("service", "domain"), "optional": True},
    "site.upload": {"title": "Upload artifact to service", "foreground": True, "transfer": True,
                    "required": ("service", "domain", "artifact")},
    "document.merge": {"title": "Merge reviewed chunks in order", "foreground": False, "transfer": False,
                       "required": ()},
    "document.render": {"title": "Render Word and PDF outputs", "foreground": False, "transfer": False,
                        "required": ("outputs",)},
    # 0.41.0: repeatable Arena Agent Mode search -> download -> deliver to phone (site steps stay manual handoff)
    "arena.prepare_prompt": {"title": "Prepare Arena prompt", "foreground": False, "transfer": False,
                             "required": ("query",)},
    "file.import_download": {"title": "Import downloaded file", "foreground": False, "transfer": False,
                             "required": ()},
    "file.deliver_phone": {"title": "Deliver file to phone / Files tab", "foreground": False, "transfer": False,
                           "required": ()},
    # 0.43.0: fully automatic research -> cited report -> DOCX/PDF/XLSX -> phone (no manual site step)
    "research.gather_report": {"title": "Auto research with cited sources", "foreground": False, "transfer": False,
                               "required": ("topic",)},
    "document.render_auto": {"title": "Render report DOCX/PDF/XLSX", "foreground": False, "transfer": False,
                             "required": ("formats",)},
    "manual.review": {"title": "Manual review", "foreground": False, "transfer": False, "required": ()},
}


def _step_id(raw_id, used: set[str]) -> str:
    sid = re.sub(r"[^a-zA-Z0-9_]+", "_", str(raw_id or "")).strip("_")[:48]
    if not sid:
        sid = f"step_{len(used) + 1}"
    base = sid
    n = 2
    while sid in used:
        sid = f"{base}_{n}"
        n += 1
    used.add(sid)
    return sid


def validate_steps(steps: list[dict]) -> list[dict]:
    """Validate planner/recipe steps; untrusted permission/approval fields are stripped."""
    if not isinstance(steps, list) or not steps:
        raise DeskflowError("plan has no steps")
    used: set[str] = set()
    clean: list[dict] = []
    for raw in steps:
        if not isinstance(raw, dict):
            raise DeskflowError("each step must be an object")
        op = str(raw.get("operation") or raw.get("op") or "").strip()
        if op not in OPERATIONS:
            raise DeskflowError(f"unknown operation: {op}")
        sid = _step_id(raw.get("id"), used)
        inputs = raw.get("inputs") if isinstance(raw.get("inputs"), dict) else {}
        spec = OPERATIONS[op]
        missing = [k for k in spec["required"] if k not in inputs or inputs.get(k) in (None, "")]
        if missing:
            raise DeskflowError(f"step {sid} missing input: {', '.join(missing)}")
        # planner-provided permissions/prices/approvals/executable commands are never trusted
        safe_inputs = {}
        for k, v in inputs.items():
            if str(k).lower() in ("permission", "permissions", "approval", "approved", "price", "cost", "command",
                                  "exec", "executable", "admin", "consent"):
                continue
            safe_inputs[str(k)] = v
        step = {
            "id": sid, "operation": op, "title": str(raw.get("title") or spec["title"])[:140],
            "inputs": safe_inputs,
            "depends_on": [str(x) for x in (raw.get("depends_on") or []) if str(x) in used],
            "outputs": [str(x) for x in (raw.get("outputs") or [])][:12],
            "destination": str(raw.get("destination") or ("local" if not spec["transfer"] else "external"))[:120],
            "data_class": str(raw.get("data_class") or ("public" if not spec["transfer"] else "document"))[:40],
            "timeout_s": max(1, min(600, int(raw.get("timeout_s") or 120))),
            "retry_policy": str(raw.get("retry_policy") or "none")[:40],
            "conditional": bool(raw.get("conditional") or spec.get("optional")),
            "success": str(raw.get("success") or "verified")[:140],
            "batch": raw.get("batch") if isinstance(raw.get("batch"), dict) else None,
            "status": "pending", "evidence": None, "result": None,
        }
        if op in ("site.open", "site.manual_handoff"):
            step["destination"] = str(safe_inputs.get("url") or SERVICES.get(str(safe_inputs.get("service")), {}).get("url") or "browser")[:200]
        clean.append(step)
    # dependency references only existing ids (planner can't reference future ids); cycles impossible forward-only
    for s in clean:
        s["depends_on"] = [d for d in s["depends_on"] if d in used]
    return clean


# ------------------------------------------------------------------ recipes / planning
_RESEARCH_TRIGGER = re.compile(
    r"\b(?:auto\s+research|deep\s+research|research\s+report|research\s+(?:karo|kar\s*do|kro|kar\s*ke|karke|karna)|"
    r"report\s+(?:banao|banake|bana\s*do|banade|make)|par\s+research\s+(?:kar\s*ke|karke|karo))\b", re.I)
_RESEARCH_OUTPUT = re.compile(
    r"\b(?:pdf|word|docx|doc|excel|xlsx|spreadsheet|ppt|pptx|presentation|file|document|report|phone|mobile|device|"
    r"send|deliver|bhej\w*|banao|bana\s*do|banake|banade)\b", re.I)
_ARENA_RE = re.compile(r"\b(?:arena|lmarena|lm arena|lmarena\.ai|llm arena)\b", re.I)
_RESEARCH_FORMAT = r"(?:pdf|word|docx|doc|excel|xlsx|spreadsheet|ppt|pptx|presentation|slide(?:s)?|file|document|report)"


def detect_recipe(text: str) -> str | None:
    norm = normalize(text)
    arena = bool(_ARENA_RE.search(norm))
    explicit_auto = bool(re.search(r"\b(?:auto\s+research|deep\s+research)\b", norm))
    trigger = explicit_auto or (bool(_RESEARCH_TRIGGER.search(norm)) and bool(_RESEARCH_OUTPUT.search(norm)))
    # 0.43.0 fully automatic local lane: research command (or explicit auto/deep research) → cited report →
    # DOCX/PDF/XLSX → phone. No site handoff needed. Arena search tasks stay on the Arena manual-handoff recipe
    # unless the user explicitly says auto/deep research.
    if trigger and not re.search(r"\bdissertation\b", norm) and (explicit_auto or not arena):
        return "auto_research_document"
    # Repeated LM Arena task: search + download/deliver. Check before the ESG recipe so "Arena se ESG ... search ... PDF"
    # becomes the Arena workflow, while "Open Arena ... prepare a dissertation on ESG" still selects the ESG recipe.
    if (arena and re.search(r"\b(?:search|dhoondo|dhoondh|khojo|query|research\s+karo)\b", norm)
            and _RESEARCH_OUTPUT.search(norm)):
        return "arena_search_download"
    if re.search(r"\besg\b", norm) and re.search(r"\b(?:reporting|report|dissertation|research|draft|2000|2026)\b", norm):
        return "esg_reporting_2000_2026"
    if re.search(r"\bdissertation\b", norm) and re.search(r"\b(?:research|draft|arena|word|pdf|report)\b", norm):
        return "esg_reporting_2000_2026"
    if trigger:
        return "auto_research_document"
    return None


def _research_query_from_text(raw: str, norm: str) -> str:
    """Extract the topic from natural Hinglish/English research commands (keeps the user's casing)."""
    deliver_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir|uske\s+baad|please|pls|also)\s+)*"
                    r"(?:(?:mujhe|mere\s+liye|is(?:e|ka|ki|ko|se)?|us(?:e|ka|ki|ko)?|ek|a|an|the)\s+)*")
    creation_tail = (deliver_tail +
                     rf"(?:(?:{_RESEARCH_FORMAT})(?:\s*(?:aur|and|or|/|,|\+|&)\s*(?:{_RESEARCH_FORMAT}))*"
                     r"(?:\s+(?:file|format|me|mein|par|pe|style))?\s+)?"
                     r"(?:bana\s*ke|bana\s*kar|bana\s*do|bana\s*de|bana\s*dena|banao|banake|banade|bana|banado|create|make|"
                     r"generate|export|download|save|likh\s*do|likho|chahiye)\b"
                     r"(?:\s+(?:karo|kar\s*do|kro|do|dijiye|de|dena))?[\s.!]*$")
    make_tail = (deliver_tail +
                 r"(?:make|create|generate|export|download|save|likho|likh\s*do|bana\s*ke|bana\s*do|banao|banake|banade)\b"
                 r"(?:\s+(?:karo|kar\s*do|do))?\s*(?:(?:ek|a|an|the)\s+)?"
                 rf"(?:(?:{_RESEARCH_FORMAT})(?:\s*(?:aur|and|or|/|,|\+|&)\s*(?:{_RESEARCH_FORMAT}))*)"
                 r"(?:\s+(?:file|format|me|mein|par|pe|style))?[\s.!]*$")
    phone_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir|uske\s+baad|please|pls|also)\s+)*"
                  r"(?:(?:mujhe|mere\s+liye|is(?:e|ka|ki|ko)?)\s+)?(?:phone|mobile|device|फोन)\s*"
                  r"(?:par|pe|me|mein|ko|tak|for)?\s*(?:bhej\w*|send\s*(?:karo|kar\s*do|kro)?|deliver\s*(?:karo|kar\s*do)?|"
                  r"de\s*do|de|do)?[\s.!]*$")
    send_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir|uske\s+baad|please|pls|also)\s+)*"
                 rf"(?:(?:{_RESEARCH_FORMAT}|phone|mobile|device)\s+)*(?:(?:par|pe|me|mein|ko)\s+)?"
                 r"(?:send|deliver|bhej\w*)\b(?:\s+(?:karo|kar\s*do|kro|do|dijiye|de|dena))?[\s.!]*$")
    send_format_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir|uske\s+baad|please|pls|also)\s+)*"
                        r"(?:send|deliver|bhej\w*)\b(?:\s+(?:karo|kar\s*do|kro|do))?\s*"
                        r"(?:(?:me|mein|par|pe|to|on|via|for)\s+)?"
                        rf"(?:(?:{_RESEARCH_FORMAT})(?:\s*(?:aur|and|or|/|,|\+|&)\s*(?:{_RESEARCH_FORMAT}))*)?"
                        r"(?:\s+(?:file|format))?(?:\s+(?:to|on|par|pe|via|for|ke\s+liye)?\s*(?:phone|mobile|device))?[\s.!]*$")
    bare_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir)\s+)?(?:phone|mobile|device)\s*(?:par|pe|me|mein|ko)?[\s.!]*$")
    fmt_tail = (r"[\s,;:.-]*(?:(?:aur|and|then|phir)\s+)?"
                rf"(?:{_RESEARCH_FORMAT})(?:\s*(?:aur|and|or|/|,|\+|&)\s*(?:{_RESEARCH_FORMAT}))*"
                r"(?:\s+(?:file|format|me|mein|par|pe))?\s*(?:chahiye|chaiye|de\s*do)?[\s.!]*$")
    lead_particles1 = (r"^(?:(?:on|about|regarding|for|into|par|pe|is|ispe|is\s+par|iske\s+bare\s+me(?:in)?|"
                       r"ke\s+bare\s+me(?:in)?|ke\s+liye)\s+)+")
    lead_particles2 = r"^(?:a|an|the|ek|mujhe|please|pls)\s+"

    def strip_tails(s: str) -> str:
        for _ in range(12):
            before = s
            s = re.sub(send_format_tail, "", s)
            s = re.sub(send_tail, "", s)
            s = re.sub(phone_tail, "", s)
            s = re.sub(creation_tail, "", s)
            s = re.sub(make_tail, "", s)
            s = re.sub(bare_tail, "", s)
            s = re.sub(fmt_tail, "", s)
            s = s.strip(" .,-:;")
            if s == before:
                break
        for _ in range(2):
            s = re.sub(lead_particles1, "", s)
            s = re.sub(lead_particles2, "", s)
            s = re.sub(r"\s+(?:aur|and|then|phir|ka|ki|ke|ko|se|me|mein|par|pe)$", "", s).strip(" .,-:;")
        return re.sub(r"\s+", " ", s).strip(" .,-:;")

    q = norm
    # "LM Arena par auto research karo climate finance 2026 aur PDF phone bhejo" → topic after the trigger verb
    mid = re.search(r"\b(?:auto\s+|deep\s+)?research\s+(?:karo|kar\s*do|kro|kar\s*ke|karke|kijiye)\b\s*(.+)", q)
    after = strip_tails(mid.group(1)) if mid else ""
    if len(after) >= 2 and not re.fullmatch(r"(?:report|file|pdf|word|excel|it|this|ye|yeh|please|pls)", after):
        q = after
    else:
        # leading command phrases
        for _ in range(3):
            q = re.sub(r"^(?:hey\s+deep\s+|hey\s+|please\s+|pls\s+|deep\s+ki\s+vani\s+)?"
                       r"(?:mujhe\s+|mere\s+liye\s+|ek\s+)?(?:auto\s+research|deep\s+research|research)\b"
                       r"(?:\s+(?:karo|kar\s*do|kro|kar\s*ke|karke|karna|kijiye))?"
                       r"(?:\s+(?:on|about|regarding|for|into|par|pe|ki|ka|ke\s+bare\s+me(?:in)?))?\s*,?\s*", "", q).strip()
            q = re.sub(r"^(?:karke|kar\s+ke|karo|kar\s*do)\s+", "", q).strip()
            q = re.sub(lead_particles2, "", q).strip()
        # "... topic par research karke ..." → topic (cut the trailing research clause)
        m = re.search(r"\s+(?:par|pe|on|about|regarding|for)\s+(?:ek\s+)?(?:auto\s+|deep\s+)?research\b.*$", q)
        if m and m.start() >= 2:
            q = q[:m.start()]
        q = strip_tails(q)
    if not q or len(q) < 2:
        q = re.sub(r"\b(?:auto|deep|research|report|pdf|word|docx|excel|xlsx|ppt|phone|mobile|device|bhejo|bhej|do|karo|"
                   r"kar|ke|karke|bana|banake|banao|send|deliver|aur|and|me|par|pe|se|ko)\b", " ", norm)
        q = re.sub(r"\s+", " ", q).strip(" .,-:;") or norm or "research topic"
    q = re.sub(r"\s+", " ", q)[:200].strip()
    try:  # recover the original casing if the phrase exists verbatim in the raw transcript
        m = re.search(r"\s+".join(re.escape(w) for w in q.split()), raw, re.I)
        if m:
            q = m.group(0)
    except Exception:
        pass
    return q


def _parse_research_params(text: str, overrides: dict | None = None) -> dict:
    raw = str(text or "").strip()
    norm = normalize(raw)
    q = _research_query_from_text(raw, norm)
    q = re.sub(r"\s+(?:in\s+|with\s+)?(?:apa\s*7?|mla)\s+(?:citation\s+)?style\b.*$", "", q, flags=re.I).strip(" .,-:;")
    q = re.sub(r"^(?:in\s+|with\s+)?(?:apa\s*7?|mla)\s+(?:citation\s+)?style\b(?:\s+(?:on|about|for))?\s*", "", q,
               flags=re.I).strip(" .,-:;")
    q = re.sub(r"\s+(?:in\s+|me\s+|mein\s+)?hinglish\b.*$", "", q, flags=re.I).strip(" .,-:;")
    q = re.sub(r"\s+(?:in\s+|me\s+|mein\s+)(?:hindi|english)\b.*$", "", q, flags=re.I).strip(" .,-:;")
    q = re.sub(r"^(?:in\s+|me\s+|mein\s+)?hinglish\b(?:\s+(?:on|about|for|par|pe))?\s*", "", q, flags=re.I)
    q = re.sub(r"^(?:(?:make|create|write|prepare)\s+)?(?:an?\s+)?(?:executive\s+brief|one[- ]pager|assignment|memo)\s+"
               r"(?:on|about|for|par|pe)\s+", "", q, flags=re.I)
    q = re.sub(r"\s+(?:as\s+)?(?:an?\s+)?(?:executive\s+brief|one[- ]pager|assignment|memo)\b.*$", "", q, flags=re.I).strip(" .,-:;")
    q = re.sub(r"^(?:and|aur|with|in|for|on|about)\s+", "", q, flags=re.I)
    q = re.sub(r"\s+(?:and|aur|with|in|for|and\s+hinglish|hinglish)$", "", q, flags=re.I).strip(" .,-:;")
    formats: set[str] = set()
    if re.search(r"\b(?:pdf)\b", norm):
        formats.add("pdf")
    if re.search(r"\b(?:word|docx|doc)\b", norm):
        formats.add("docx")
    if re.search(r"\b(?:excel|xlsx|spreadsheet|sheet)\b", norm):
        formats.add("xlsx")
    if not formats or formats == {"pdf"} or formats == {"docx"}:
        formats.update(("docx", "pdf"))
    fmt_list = [k for k in ("docx", "pdf", "xlsx") if k in formats]
    style = "MLA" if re.search(r"\bmla\b", norm) else "APA 7"
    language = "hinglish" if re.search(r"\bhinglish\b|\b(?:hindi\s+(?:me|mein))\b|हिंदी\s*में|हिंग्लिश", norm) else "english"
    if re.search(r"\bexecutive\s+brief\b|\bone[- ]pager\b", norm):
        template = "brief"
    elif re.search(r"\bassignment\b", norm):
        template = "assignment"
    elif re.search(r"\bmemo\b", norm):
        template = "memo"
    else:
        template = "report"
    title = f"Deep Research: {q[:80]}"
    use_ai = str(os.environ.get("VANI_RESEARCH_AI", "true")).strip().lower() not in ("0", "false", "off", "no")
    use_web = str(os.environ.get("VANI_RESEARCH_WEB", "true")).strip().lower() not in ("0", "false", "off", "no")
    params = {"topic": q[:300], "formats": fmt_list, "style": style, "title": title, "use_web": use_web,
              "use_ai": use_ai, "language": language, "template": template, "onepager": True,
              "detected_cutoff": time.strftime("%Y-%m-%d")}
    if overrides:
        for k, v in overrides.items():
            if k in params and v not in (None, ""):
                params[k] = v
    return params


def build_research_steps(params: dict) -> list[dict]:
    return [
        {"id": "gather_research", "operation": "research.gather_report", "title": "Auto research with cited sources",
         "inputs": {"topic": params.get("topic"), "use_web": bool(params.get("use_web", True)),
                    "use_ai": bool(params.get("use_ai", True)), "style": params.get("style") or "APA 7",
                    "language": params.get("language") or "english", "template": params.get("template") or "report"},
         "outputs": ["research.md", "sources.json"]},
        {"id": "render_files", "operation": "document.render_auto", "title": "Render report DOCX/PDF/XLSX",
         "depends_on": ["gather_research"],
         "inputs": {"formats": params.get("formats") or ["docx", "pdf"], "style": params.get("style") or "APA 7",
                    "title": params.get("title") or "Deep Research", "topic": params.get("topic") or "",
                    "language": params.get("language") or "english", "template": params.get("template") or "report",
                    "onepager": bool(params.get("onepager", True))},
         "outputs": ["report files"]},
        {"id": "deliver_phone", "operation": "file.deliver_phone", "title": "Deliver files to phone (Files tab + notification)",
         "depends_on": ["render_files"], "inputs": {"artifact": "rendered_files"},
         "outputs": ["phone_files"]},
    ]


def _parse_arena_params(text: str, overrides: dict | None = None) -> dict:
    raw = str(text or "")
    norm = normalize(raw)
    q = norm
    # remove wake/launch words around the query
    q = re.sub(r"^(?:please\s+)?(?:open\s+)?(?:lmarena|lm arena|lmarena\.ai|arena|llm arena)(?:\.ai)?(?:\s+(?:agent(?:\s+mode)?|me|mein|par|pe|se|from|on))?\s*", "", q).strip()
    q = re.sub(r"\b(?:search|research|query|dhoondo|dhoondh|khojo|find)\b(?:\s+(?:for|karo|kar\s+do|kro))?", " ", q)
    q = re.sub(r"\b(?:and|aur|then|phir)?\s*(?:download|file|pdf|word|excel|xlsx|docx|ppt|phone|mobile|device|bhej\w*|bhejo|bhej\s*do|la\s*do|kar\s*do|karo|kro)\b.*$", " ", q)
    q = re.sub(r"\s+", " ", q).strip(" .,-:;")
    if not q or len(q) < 2:
        q = re.sub(r"\s+", " ", re.sub(r"\b(?:arena|lmarena|search|download|phone|bhejo|karo)\b", " ", norm)).strip(" .,-") or norm
    try:  # keep the user's original casing in the prepared query when possible
        _m = re.search(r"\s+".join(re.escape(w) for w in q.split()), raw, re.I)
        if _m:
            q = _m.group(0)
    except Exception:
        pass
    fmt = "PDF/Word/Excel (jo mile)"
    if re.search(r"\bpdf\b", norm):
        fmt = "PDF"
    elif re.search(r"\b(?:excel|xlsx|spreadsheet|sheet)\b", norm):
        fmt = "Excel (XLSX)"
    elif re.search(r"\b(?:word|docx|doc)\b", norm):
        fmt = "Word (DOCX)"
    elif re.search(r"\b(?:ppt|powerpoint|pptx|presentation)\b", norm):
        fmt = "PowerPoint (PPTX)"
    prompt = (f"Research and answer this request: {q}. Provide a thorough, well-structured answer with sources, "
              f"and create a downloadable {fmt} file with the result.")
    params = {"query": q[:400], "output_format": fmt, "prompt": prompt,
              "downloads_dir": str(Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Downloads"),
              "since": time.time(), "title": f"Arena search: {q[:60]}"}
    if overrides:
        for k, v in overrides.items():
            if k in params and v not in (None, ""):
                params[k] = v
        if overrides.get("query"):
            params["prompt"] = (f"Research and answer this request: {params['query']}. Provide a thorough, well-structured "
                                f"answer with sources, and create a downloadable {params['output_format']} file with the result.")
    return params


def build_arena_steps(params: dict) -> list[dict]:
    return [
        {"id": "prepare_prompt", "operation": "arena.prepare_prompt", "title": "Prepare Arena prompt (clipboard-ready)",
         "inputs": {"query": params.get("query"), "format": params.get("output_format", "PDF/Word/Excel"),
                    "prompt": params.get("prompt")},
         "outputs": ["arena_prompt.txt"]},
        {"id": "open_arena", "operation": "site.open", "title": "Open LM Arena Agent Mode",
         "depends_on": ["prepare_prompt"],
         "inputs": {"url": SERVICES["arena"].get("agent_url") or "https://lmarena.ai/agent", "service": "arena"},
         "outputs": ["arena_tab"]},
        {"id": "arena_handoff", "operation": "site.manual_handoff", "title": "Submit prompt on Arena & download the file",
         "depends_on": ["open_arena"],
         "inputs": {"service": "arena", "url": "https://lmarena.ai/agent", "brief": "arena_prompt.txt",
                    "message": "Arena Agent Mode me prompt paste/submit karo. Answer ready hone par PDF/Word/Excel download karo, "
                               "phir Confirm dabao (ya downloaded file select karo)."},
         "outputs": ["downloaded_file"], "success": "user_selected_and_verified_download"},
        {"id": "import_download", "operation": "file.import_download", "title": "Import newest downloaded file",
         "depends_on": ["arena_handoff"],
         "inputs": {"downloads_dir": params.get("downloads_dir"), "since": params.get("since")},
         "outputs": ["imported_file"]},
        {"id": "deliver_phone", "operation": "file.deliver_phone", "title": "Deliver file to phone (Files tab + notification)",
         "depends_on": ["import_download"], "inputs": {"artifact": "imported_file"},
         "outputs": ["phone_file"]},
    ]


def _parse_esg_params(text: str, overrides: dict | None = None) -> dict:
    norm = normalize(text)
    raw = text or ""
    years = re.search(r"\b(19\d{2}|20\d{2})\s*(?:to|-|–|se)\s*(19\d{2}|20\d{2})\b", raw, re.I)
    start, end = (int(years.group(1)), int(years.group(2))) if years else (2000, 2026)
    style = "MLA" if re.search(r"\bmla\b", norm) else "APA 7"
    template = overrides.get("template") if overrides else None
    words = re.search(r"\b(\d{3,6})\s*[- ]?\s*words?\b", norm)
    target = int(words.group(1)) if words else 9000
    title = f"ESG Reporting {start}-{end}"
    # Explicit title parameter only (e.g. "title: ESG disclosure in India"); unknown transcript text never invents one.
    tm = re.search(r"\btitle\s*[:=]\s*([^.;\n]{3,120})", raw, re.I)
    if tm:
        title = tm.group(1).strip()
    params = {"topic": "Evolution of ESG reporting", "years": [start, end], "scope": "global",
              "title": title, "style": "university_template" if template else style, "citation_style": style,
              "template": template, "target_words": max(1200, min(30000, target)), "batch_max_words": 1000,
              "region": "global", "editing_service": "stealthwriter" if "stealthwriter" in norm or "humanize" in norm else None,
              "detected_cutoff": time.strftime("%Y-%m-%d")}
    if overrides:
        for k, v in overrides.items():
            if k in params and v not in (None, ""):
                params[k] = v
    return params


def build_esg_steps(params: dict, *, source_path: str | None = None) -> list[dict]:
    steps: list[dict] = [
        {"id": "prepare_brief", "operation": "manual.review", "title": "Prepare the research brief",
         "inputs": {"brief": f"Research brief: {params.get('topic')} {params.get('years')} (cutoff {params.get('detected_cutoff')})"},
         "outputs": ["research_brief"], "success": "brief previewed"},
        {"id": "open_arena", "operation": "site.open", "title": "Open Arena Agent Mode",
         "inputs": {"url": SERVICES["arena"].get("agent_url") or SERVICES["arena"]["url"], "service": "arena"},
         "outputs": ["arena_tab"]},
        {"id": "arena_handoff", "operation": "site.manual_handoff", "title": "Hand off brief / select Arena draft",
         "depends_on": ["open_arena"], "conditional": True,
         "inputs": {"service": "arena", "url": SERVICES["arena"].get("agent_url") or SERVICES["arena"]["url"],
                    "brief": "research_brief", "success": "user_selected_and_verified_download"}},
        {"id": "import_inventory", "operation": "document.inventory", "title": "Import draft and inventory sources",
         "depends_on": ["arena_handoff"],
         "inputs": {"source_path": source_path or "{{source_file}}", "outputs": ["draft_copy", "source_inventory"]},
         "outputs": ["source_inventory"]},
        {"id": "extract_split", "operation": "document.extract_and_split", "title": "Extract and split eligible prose",
         "depends_on": ["import_inventory"],
         "inputs": {"max_words": int(params.get("batch_max_words") or 1000), "batch": True},
         "outputs": ["chunk_manifest", "chunks"], "batch": {"max_words": int(params.get("batch_max_words") or 1000),
                                                             "unit": "words"}},
        {"id": "review_chunks", "operation": "document.review_locally", "title": "Edit and check each chunk",
         "depends_on": ["extract_split"], "inputs": {"protected": ["citations", "quotes", "numbers", "headings", "tables"]},
         "outputs": ["reviewed_chunks"], "batch": {"unit": "chunks"}},
    ]
    if params.get("editing_service") == "stealthwriter":
        steps.append({"id": "external_edit", "operation": "service.edit_chunks", "title": "Optional external chunk editing (per-chunk approval)",
                      "depends_on": ["review_chunks"], "conditional": True,
                      "inputs": {"service": "stealthwriter", "domain": "stealthwriter.ai", "max_words": 1000,
                                 "required": False}, "outputs": ["edited_chunks"],
                      "batch": {"max_words": 1000, "unit": "chunks"}})
    steps += [
        {"id": "verify_citations", "operation": "document.verify_citations", "title": "Verify citations and reconcile",
         "depends_on": ["review_chunks"] + (["external_edit"] if params.get("editing_service") == "stealthwriter" else []),
         "inputs": {"checker": "local"}, "outputs": ["verification_report"]},
        {"id": "merge_chunks", "operation": "document.merge", "title": "Merge reviewed chunks in order",
         "depends_on": ["verify_citations"], "inputs": {"ordered_by": "chunk_index"},
         "outputs": ["merged.md"]},
        {"id": "arena_format", "operation": "site.manual_handoff", "title": "Optional Arena format review",
         "depends_on": ["merge_chunks"], "conditional": True,
         "inputs": {"service": "arena", "optional": True, "url": SERVICES["arena"].get("agent_url") or SERVICES["arena"]["url"],
                    "format_brief": "formatting only; preserve claims, quotes, figures, links and citations"},
         "outputs": ["format_notes"]},
        {"id": "render_final", "operation": "document.render", "title": "Deliver editable Word and matching PDF",
         "depends_on": ["merge_chunks"],
         "inputs": {"outputs": ["docx", "pdf"], "style": params.get("style") or "APA 7",
                    "citation_style": params.get("citation_style") or "APA 7", "template": params.get("template"),
                    "title": params.get("title") or "ESG Reporting 2000-2026", "review_summary": True},
         "outputs": ["docx", "pdf", "review-summary.md"]},
    ]
    return steps


def default_planner(transcript: str) -> list[dict]:
    """Fallback deterministic plan for unfamiliar compound requests (no network call, safe local steps)."""
    launch = parse_launch(transcript)
    steps: list[dict] = []
    if launch:
        for sid, url in zip(launch["services"], launch["urls"]):
            steps.append({"id": f"open_{sid}", "operation": "site.open", "title": f"Open {SERVICES[sid]['name']}",
                          "inputs": {"url": url, "service": sid}, "outputs": [f"{sid}_tab"]})
    steps.append({"id": "plan_review", "operation": "manual.review", "title": "Review request and confirm details",
                  "depends_on": [s["id"] for s in steps[-1:]],
                  "inputs": {"transcript": transcript[:500]}, "outputs": ["reviewed_request"]})
    return steps


def _build_steps(transcript: str, *, recipe_id: str | None = None, planner=None, settings: dict | None = None,
                 source_path: str | None = None) -> tuple[str | None, list[dict], dict, str]:
    recipe = recipe_id if recipe_id is not None else detect_recipe(transcript)
    if recipe == "esg_reporting_2000_2026":
        params = _parse_esg_params(transcript, settings)
        params["source_path"] = source_path or params.get("source_path")
        steps = build_esg_steps(params, source_path=source_path or params.get("source_path"))
        return recipe, validate_steps(steps), params, "recipe"
    if recipe == "arena_search_download":
        params = _parse_arena_params(transcript, settings)
        params["source_path"] = source_path or params.get("source_path")
        steps = build_arena_steps(params)
        return recipe, validate_steps(steps), params, "recipe"
    if recipe == "auto_research_document":
        params = _parse_research_params(transcript, settings)
        steps = build_research_steps(params)
        return recipe, validate_steps(steps), params, "recipe"
    if planner is not None:
        raw_steps = planner(transcript)
        return None, validate_steps(raw_steps), dict(settings or {}), "planner"
    steps = default_planner(transcript)
    return None, validate_steps(steps), dict(settings or {}), "deterministic"


def create_draft(transcript: str, *, source: str = "typed", recipe_id: str | None = None, planner=None,
                 out_root: str | None = None, settings: dict | None = None, source_path: str | None = None) -> dict:
    text = str(transcript or "").strip()
    if not text:
        raise DeskflowError("transcript is empty")
    recipe, steps, params, plan_source = _build_steps(text, recipe_id=recipe_id, planner=planner,
                                                      settings=settings, source_path=source_path)
    now = time.time()
    flow_id = "flow-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    out = Path(out_root) if out_root else (data_dir() / "flows" / flow_id / "out")
    rec = {"id": flow_id, "workflow_id": flow_id, "revision": 1, "source": str(source or "typed")[:20],
           "edited_transcript": text, "recipe_id": recipe, "plan_source": plan_source,
           "output_root": str(out), "params": params, "settings": dict(settings or {}),
           "steps": steps, "status": "draft", "approved_revision": None, "approval_method": "",
           "created": now, "updated": now, "approvals": {}, "pending": None, "timeline": [],
           "outputs": {}, "notes": []}
    _event(rec, None, "created", f"Draft created ({len(steps)} steps, {plan_source})")
    _save(rec)
    return rec


def edit_transcript(flow_id: str, new_transcript: str, *, planner=None, settings: dict | None = None,
                    source_path: str | None = None) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    if rec.get("status") == "running":
        raise DeskflowError("Pause the run before editing the transcript.")
    text = str(new_transcript or "").strip()
    if not text:
        raise DeskflowError("transcript is empty")
    merged_settings = dict(rec.get("settings") or {})
    merged_settings.update(settings or {})
    recipe, steps, params, plan_source = _build_steps(text, recipe_id=None, planner=planner, settings=merged_settings,
                                                      source_path=source_path)
    rec["revision"] = int(rec.get("revision") or 1) + 1
    rec["edited_transcript"] = text
    rec["recipe_id"] = recipe
    rec["plan_source"] = plan_source
    rec["params"] = params
    rec["steps"] = steps
    rec["approved_revision"] = None
    rec["approval_method"] = ""
    rec["status"] = "draft"
    rec["pending"] = None
    rec["approvals"] = {}
    rec["outputs"] = {}
    _event(rec, None, "edited", f"Transcript edited; revision {rec['revision']} (approval invalidated)")
    _save(rec)
    return rec


def approve_run(flow_id: str, revision: int | None = None, *,
                method: str = "run_button") -> dict:
    """Approve the exact validated revision. Enter inside a transcript editor never approves."""
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    meth = str(method or "").strip().lower()
    if meth in ("enter_in_text", "text", "text_field", "typing", "type", "transcript"):
        raise PlanNotApproved("Enter inside the transcript edits it; it cannot start the run.")
    if meth not in ("run_button", "focused_run", "enter_outside_text", "focused_enter", "api_run_button", "button",
                    "auto_recipe"):
        raise PlanNotApproved("Use the focused Run control or a deliberate Enter outside a text field.")
    if revision is None or int(revision) != int(rec.get("revision") or 0):
        raise StaleRevision("This approval is for an older plan revision. Review the updated plan and approve again.")
    if rec.get("status") not in ("draft", "ready"):
        raise PlanNotApproved(f"Plan cannot start from status {rec.get('status')}.")
    rec["approved_revision"] = rec["revision"]
    rec["approval_method"] = meth
    rec["status"] = "ready"
    _event(rec, None, "approved", f"Revision {rec['revision']} approved via {meth}")
    _save(rec)
    return rec


def preview(rec_or_id: dict | str) -> dict:
    rec = load_flow(rec_or_id) if isinstance(rec_or_id, str) else rec_or_id
    if not rec:
        raise DeskflowError("plan not found")
    steps_out = []
    for i, s in enumerate(rec.get("steps") or [], 1):
        batch = s.get("batch")
        if isinstance(batch, dict):
            b = dict(batch)
            done = s.get("result") or {}
            b["completed"] = int(done.get("completed") or 0)
            b["total"] = int(done.get("total") or rec.get("params", {}).get("estimated_chunks") or 0)
            batch = b
        steps_out.append({
            "number": i, "id": s["id"], "title": s.get("title") or s["operation"], "operation": s["operation"],
            "inputs": s.get("inputs") or {}, "outputs": s.get("outputs") or [], "depends_on": s.get("depends_on") or [],
            "destination": s.get("destination"), "data_class": s.get("data_class"),
            "conditional": bool(s.get("conditional")), "status": s.get("status") or "pending",
            "batch": batch, "success": s.get("success"), "evidence": s.get("evidence"),
            "error": ((s.get("result") or {}) if isinstance(s.get("result"), dict) else {}).get("error", ""),
        })
    cond = sum(1 for s in steps_out if s["conditional"])
    batch_max = next((int(s["batch"].get("max_words")) for s in steps_out
                      if isinstance(s.get("batch"), dict) and s["batch"].get("max_words")), 0)
    total_words = int((rec.get("params") or {}).get("word_count") or (rec.get("params") or {}).get("target_words") or 0)
    repeat = ((total_words + batch_max - 1) // batch_max) if batch_max and total_words else 0
    if rec.get("recipe_id") == "esg_reporting_2000_2026":
        base = len(steps_out)
        repeat_estimate = f"{repeat or '~' + str(max(1, total_words // max(1, batch_max) if batch_max else 9))} × 1,000-word batches ({base} configured steps)"
    elif repeat:
        repeat_estimate = f"{repeat} × {batch_max}-word batches"
    else:
        repeat_estimate = ""
    return {
        "id": rec["id"], "workflow_id": rec["id"], "revision": rec.get("revision"),
        "status": rec.get("status"), "source": rec.get("source"), "edited_transcript": rec.get("edited_transcript"),
        "recipe_id": rec.get("recipe_id"), "plan_source": rec.get("plan_source"),
        "approved": rec.get("approved_revision") == rec.get("revision"),
        "approved_revision": rec.get("approved_revision"), "approval_method": rec.get("approval_method"),
        "output_root": rec.get("output_root"), "params": rec.get("params") or {},
        "steps": steps_out, "step_count": len(steps_out), "conditional_count": cond,
        "repeat_estimate": repeat_estimate, "pending": rec.get("pending"),
        "timeline": list(rec.get("timeline") or [])[-80:], "outputs": rec.get("outputs") or {},
        "can_run": rec.get("status") in ("draft", "ready"), "no_change": bool(rec.get("no_change")),
    }


def plan_text(rec_or_id: dict | str) -> str:
    p = preview(rec_or_id)
    lines = [f"Plan v{p['revision']} · {p['step_count']} steps ({p['conditional_count']} conditional) · status {p['status']}",
             f"Transcript: {p['edited_transcript']}"]
    if p.get("repeat_estimate"):
        lines.append("Batches: " + p["repeat_estimate"])
    for s in p["steps"]:
        cond = " (conditional)" if s["conditional"] else ""
        lines.append(f"{s['number']}. {s['title']} [{s['operation']}]{cond} — {s['status']}")
    if not p["approved"]:
        lines.append("Run button (focused) ya text field ke bahar deliberate Enter se hi execute hoga.")
    return "\n".join(lines)


def status_text(flow_id: str | None = None) -> str:
    rec = load_flow(flow_id) if flow_id else latest_active()
    if not rec:
        return "Koi active plan nahi hai."
    p = preview(rec)
    current = next((s for s in p["steps"] if s["status"] in ("in_progress", "pending", "awaiting_confirmation")),
                   p["steps"][-1] if p["steps"] else None)
    if not current:
        return f"{rec['id']} status: {rec.get('status')}."
    return (f"Plan {rec['id']} status: {rec.get('status')} · revision {p['revision']} · "
            f"step {current['number']} of {p['step_count']}: {current['title']} ({current['status']}).")


# ------------------------------------------------------------------ approvals / upload gate
def _fingerprint(*parts) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(str(p).encode("utf-8", "replace"))
        h.update(b"\x00")
    return h.hexdigest()


def _event(rec: dict, step_id: str | None, kind: str, message: str, **extra) -> None:
    ev = {"ts": round(time.time(), 3), "step_id": step_id, "kind": kind, "message": str(message)[:240]}
    ev.update({k: v for k, v in extra.items() if v is not None})
    rec.setdefault("timeline", []).append(ev)
    rec["timeline"] = rec["timeline"][-200:]


def request_approval(rec: dict, step: dict, *, kind: str = "upload", service: str = "", domain: str = "",
                     filename: str = "", size: int = 0, summary: str = "", fingerprint: str = "",
                     choices: tuple[str, ...] = ("allow_once", "skip", "cancel"), extra: dict | None = None) -> dict:
    """Create a fresh one-use approval request bound to the current revision + exact payload + destination."""
    aid = "appr-" + uuid.uuid4().hex[:12]
    pending = {
        "id": aid, "kind": kind, "workflow_id": rec["id"], "revision": int(rec.get("revision") or 0),
        "step_id": step["id"], "operation": step["operation"], "service": str(service)[:80],
        "domain": str(domain)[:160], "filename": str(filename)[:200], "size": int(size or 0),
        "summary": str(summary)[:300], "fingerprint": str(fingerprint or "")[:64],
        "choices": list(choices), "created": time.time(),
    }
    if extra:
        pending.update({k: v for k, v in extra.items() if v is not None})
    rec["pending"] = pending
    rec["status"] = "awaiting_confirmation"
    _event(rec, step["id"], f"{kind}_requested",
           f"Approval needed: {pending['service'] or pending['operation']} {pending['filename']} ({pending['size']} bytes)")
    _save(rec)
    return pending


def resolve_upload(flow_id: str, approval_id: str, decision: str) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    pending = rec.get("pending") or {}
    if not pending or pending.get("id") != approval_id or pending.get("kind") != "upload":
        raise UploadBlocked("No matching upload approval request.")
    if int(pending.get("revision") or -1) != int(rec.get("revision") or 0):
        rec["pending"] = None
        _save(rec)
        raise UploadBlocked("Approval request is for an older plan revision.")
    dec = str(decision or "").strip().lower()
    if dec not in ("allow_once", "skip", "cancel", "deny", "reject"):
        raise UploadBlocked("Unknown approval decision.")
    rec.setdefault("approvals", {})[approval_id] = {
        "kind": "upload", "decision": "allow_once" if dec == "allow_once" else ("skip" if dec == "skip" else "deny"),
        "session": SESSION, "workflow_id": rec["id"], "revision": rec["revision"],
        "step_id": pending["step_id"], "fingerprint": pending["fingerprint"], "service": pending["service"],
        "domain": pending["domain"], "consumed": False, "created": time.time(),
    }
    rec["pending"] = None
    if dec in ("cancel", "deny", "reject"):
        rec["status"] = "paused" if dec != "cancel" else "cancelled"
        _event(rec, pending["step_id"], f"upload_{dec}", "Upload not allowed — no bytes transferred.")
    else:
        rec["status"] = "ready"
        _event(rec, pending["step_id"], f"upload_{dec}", f"Upload decision: {dec} (one use, bound to fingerprint {pending['fingerprint'][:12]})")
    _save(rec)
    return rec


def authorize_transfer(rec: dict, step: dict, approval_id: str | None, *, fingerprint: str, service: str,
                       domain: str, size: int = 0, retry: bool = False) -> dict:
    """Consume a one-use approval bound to revision+step+fingerprint+destination; never reusable on retry/restart."""
    ap = (rec.get("approvals") or {}).get(str(approval_id or ""))
    if not ap or ap.get("kind") != "upload":
        raise UploadBlocked("Upload needs a fresh local Allow once approval.")
    if ap.get("session") != SESSION:
        raise UploadBlocked("Approval was from an earlier session; ask again.")
    if ap.get("consumed") and not retry:
        raise UploadBlocked("This approval was already used; a new Allow once is required.")
    if retry:
        raise UploadBlocked("Retry needs a new Allow once approval.")
    if int(ap.get("revision") or -1) != int(rec.get("revision") or 0):
        raise UploadBlocked("Plan changed after approval; ask again.")
    if ap.get("step_id") != step["id"] or ap.get("fingerprint") != str(fingerprint):
        raise UploadBlocked("Approval does not match this step's exact content.")
    if ap.get("service") != str(service) or ap.get("domain") != str(domain):
        raise UploadBlocked("Approval does not match this destination.")
    if ap.get("decision") != "allow_once":
        raise UploadBlocked("Upload was skipped/denied.")
    ap["consumed"] = True
    ap["consumed_at"] = time.time()
    _save(rec)
    return ap


def stale_approvals_on_resume(rec: dict) -> int:
    """After a crash/restart old upload approvals are never valid; clear them and flag ambiguous in-flight transfers."""
    n = 0
    for aid, ap in (rec.get("approvals") or {}).items():
        if ap.get("kind") == "upload" and ap.get("session") != SESSION:
            ap["consumed"] = True
            ap["invalidated"] = True
            n += 1
    if rec.get("pending") and rec["pending"].get("kind") in ("upload", "handoff"):
        rec["pending"] = None
    return n


# ------------------------------------------------------------------ foreground lock
_FOREGROUND_LOCK = threading.Lock()


class ForegroundBusy(DeskflowError):
    pass


def foreground_busy() -> bool:
    return _FOREGROUND_LOCK.locked()


# ------------------------------------------------------------------ zero-cost model roles
ROLE_ORDER = {"planner": "opencode_go", "helper": "free", "worker": "free", "vision": "free", "citation": "local"}


def _allowed_free_providers(env=None) -> set[str]:
    get = env if callable(env) else (env or os.environ).get
    return {x.strip().lower() for x in str(get("VANI_ZERO_COST_OK") or "").split(",") if x.strip()}


def validate_route(provider: str, endpoint: str, model: str, tariff: str, env=None) -> dict:
    """Fail closed for paid/unknown routes. Only local, OpenCode Go (exact Go endpoint) and explicitly verified free routes pass."""
    prov = str(provider or "").strip().lower()
    ep = str(endpoint or "").rstrip("/")
    mod = str(model or "").strip()
    tar = str(tariff or "").strip().lower()
    if not ep or not mod:
        raise QuotaBlocked("Route needs a concrete endpoint and model id.")
    if "opencode.ai/inference/openai" in ep or "balance" in ep.lower():
        raise QuotaBlocked("OpenCode balance/credit endpoint is blocked for $0 incremental spend.")
    if tar == "local" or prov == "local":
        return {"provider": "local", "endpoint": ep, "model": mod, "tariff": "local", "incremental_usd": 0.0}
    if prov == "opencode" and ep == "https://opencode.ai/inference/go/openai/v1" and mod in ("deepseek-v4.1-flash", "deepseek-v4-pro"):
        return {"provider": "opencode", "endpoint": ep, "model": mod, "tariff": "go", "incremental_usd": 0.0}
    if tar == "free" and prov in _allowed_free_providers(env) and prov not in ("opencode", "openai") and "paid" not in mod.lower():
        return {"provider": prov, "endpoint": ep, "model": mod, "tariff": "free", "incremental_usd": 0.0}
    raise QuotaBlocked(f"Route not allowed under $0 incremental policy: {prov} / {mod} ({tar or 'unknown tariff'})")


def choose_route(role: str, env=None) -> dict:
    """Role-based route: planner=DeepSeek Go, helper=verified free/provider, local deterministic tools always first."""
    get = env if callable(env) else (env or os.environ).get
    role = str(role or "").strip().lower()
    if role in ("local", "routine", "open_site", "greeting"):
        return {"provider": "local", "endpoint": "local://deep", "model": "rules", "tariff": "local", "incremental_usd": 0.0}
    if role == "planner":
        if get("OPENCODE_API_KEY"):
            model = str(get("VANI_PLANNER_MODEL") or "deepseek-v4.1-flash").strip()
            return validate_route("opencode", "https://opencode.ai/inference/go/openai/v1", model, "go", env)
        raise QuotaBlocked("Planner needs the existing OpenCode Go key/endpoint (no paid fallback).")
    if role in ("helper", "worker", "vision"):
        allowed = _allowed_free_providers(env)
        for pid, ep, model in (("sensenova", get("SENSENOVA_BASE_URL") or "https://token.sensenova.ai/v1",
                                get("SENSENOVA_MODEL") or "sensenova-6.9-flash"),
                               ("groq", "https://api.groq.com/openai/v1", get("GROQ_MODEL") or "openai/gpt-oss-20b"),
                               ("cerebras", "https://api.cerebras.ai/v1", "gpt-oss-120b")):
            if pid in allowed:
                return validate_route(pid, ep, model, "free", env)
        raise QuotaBlocked("No verified zero-cost provider for helper role; use local tools or mark a free provider in VANI_ZERO_COST_OK.")
    if role == "citation":
        return {"provider": "local", "endpoint": "local://crossref-rules", "model": "rules", "tariff": "local", "incremental_usd": 0.0}
    raise QuotaBlocked(f"Unknown role: {role}")


def plan_with_planner(transcript: str, complete=None, env=None) -> list[dict]:
    """One structured planning request through the allowed route. ``complete(messages)->str`` is injected/optional."""
    route_info = choose_route("planner", env)
    if complete is None:
        raise QuotaBlocked("No planner transport configured (use local recipe/deterministic plan).")
    prompt = ("Return ONLY JSON: {\"steps\":[{\"id\":str,\"operation\":str,\"title\":str,\"inputs\":{...},"
              "\"depends_on\":[str],\"conditional\":bool}]}. Allowed operations: " + ", ".join(OPERATIONS) +
              ". Do not include permissions, prices, approvals or executable commands.\nRequest: " + transcript[:4000])
    raw = complete(route_info, [{"role": "user", "content": prompt}])
    m = re.search(r"\{.*\}", str(raw or ""), re.S)
    if not m:
        raise DeskflowError("planner returned no JSON")
    data = json.loads(m.group(0))
    return data.get("steps") if isinstance(data, dict) else data


def run_parallel_workers(tasks: list[callable], max_workers: int = 2) -> list[dict]:
    """Bounded background workers (no foreground control); results are structured dicts."""
    from concurrent.futures import ThreadPoolExecutor

    def wrap(i, fn):
        try:
            res = fn()
            return {"ok": True, "index": i, "result": res}
        except Exception as e:
            return {"ok": False, "index": i, "error": f"{type(e).__name__}: {str(e)[:160]}"}

    out: list[dict] = []
    with ThreadPoolExecutor(max_workers=max(1, min(2, int(max_workers or 2)))) as ex:
        futs = [ex.submit(wrap, i, fn) for i, fn in enumerate(tasks)]
        for f in futs:
            out.append(f.result())
    return out


# ------------------------------------------------------------------ document helpers / ESG fixture
_PROTECTED_RE = re.compile(r"(\([^()]*\b(?:19|20)\d{2}[a-z]?\)|\[[0-9]{1,3}\]|https?://\S+|"
                           r"\b(?:19|20)\d{2}\b|\b\d+(?:\.\d+)?%?)")
_CIT_RE = re.compile(r"\([^()]*\b(?:19|20)\d{2}[a-z]?\)|\[[0-9]{1,3}\]")


def word_count(text: str) -> int:
    return len(re.findall(r"\S+", text or ""))


def protected_tokens(text: str) -> list[str]:
    return sorted(set(_PROTECTED_RE.findall(text or "")))


def split_chunks(text: str, max_words: int = 1000) -> list[dict]:
    """Paragraph/sentence-boundary chunks <= max_words; headings/tables kept as section metadata; protected tokens kept."""
    max_words = max(50, int(max_words or 1000))
    blocks: list[tuple[str, str]] = []  # (heading, body)
    heading = ""
    buf: list[str] = []
    for line in (text or "").splitlines():
        if re.match(r"^#{1,6}\s+", line):
            if buf:
                blocks.append((heading, "\n".join(buf)))
                buf = []
            heading = line.strip()
        else:
            buf.append(line)
    if buf:
        blocks.append((heading, "\n".join(buf)))
    chunks: list[dict] = []
    idx = 0
    for head, body in blocks:
        paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
        cur: list[str] = []
        cur_words = 0
        for para in paras:
            pw = word_count(para)
            if cur and cur_words + pw > max_words:
                idx += 1
                chunks.append({"index": idx, "heading": head, "text": "\n\n".join(cur), "words": cur_words,
                               "protected": protected_tokens("\n\n".join(cur))})
                cur, cur_words = [], 0
            if pw <= max_words:
                cur.append(para)
                cur_words += pw
            else:
                # split long paragraph at sentence boundaries
                sents = re.split(r"(?<=[.!?])\s+", para)
                for sent in sents:
                    sw = word_count(sent)
                    if cur and cur_words + sw > max_words:
                        idx += 1
                        chunks.append({"index": idx, "heading": head, "text": "\n\n".join(cur), "words": cur_words,
                                       "protected": protected_tokens("\n\n".join(cur))})
                        cur, cur_words = [], 0
                    if sw > max_words:  # hard split only for extreme sentence
                        toks = sent.split()
                        for j in range(0, len(toks), max_words):
                            part = " ".join(toks[j:j + max_words])
                            idx += 1
                            chunks.append({"index": idx, "heading": head, "text": part, "words": word_count(part),
                                           "protected": protected_tokens(part)})
                    else:
                        cur.append(sent)
                        cur_words += sw
        if cur:
            idx += 1
            chunks.append({"index": idx, "heading": head, "text": "\n\n".join(cur), "words": cur_words,
                           "protected": protected_tokens("\n\n".join(cur))})
    return chunks


def review_chunk_locally(chunk: dict) -> dict:
    """Conservative local check: trim double spaces, verify protected content untouched; never rewrites substance."""
    text = re.sub(r"[ \t]{2,}", " ", str(chunk.get("text") or ""))
    before, after = chunk.get("protected") or [], protected_tokens(text)
    missing = [t for t in before if t not in after]
    if missing:
        return {"index": chunk.get("index"), "text": chunk.get("text"), "accepted": False,
                "reason": "protected content would change", "missing": missing[:8]}
    return {"index": chunk.get("index"), "text": text, "accepted": True, "reason": "local check passed"}


def merge_chunks(chunks: list[dict]) -> dict:
    ordered = sorted(chunks, key=lambda c: int(c.get("index") or 0))
    out: list[str] = []
    last_head = None
    protected: list[str] = []
    for c in ordered:
        head = str(c.get("heading") or "")
        if head and head != last_head:
            out.append(head)
            last_head = head
        out.append(str(c.get("text") or ""))
        protected.extend(c.get("protected") or [])
    return {"text": "\n\n".join(out) + "\n", "chunks": len(ordered), "protected": sorted(set(protected))}


def _atomic_write_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex[:8] + ".tmp")
    with _IO_LOCK:
        tmp.write_text(text, encoding="utf-8")
        # Windows: a concurrent reader (dashboard poll) can briefly hold the target open and make replace fail with
        # PermissionError/Access denied; retry instead of losing the write (0.43.0 background Auto Research fix).
        last: Exception | None = None
        for _ in range(80):
            try:
                os.replace(str(tmp), str(path))
                return path
            except PermissionError as e:
                last = e
                time.sleep(0.025)
        try:
            tmp.unlink()
        except OSError:
            pass
        raise last or PermissionError(f"could not replace {path}")


def _md_plain(text: str) -> str:
    """Flatten light inline Markdown (links/bold/italic/code) for DOCX/PDF text runs."""
    t = str(text or "")
    t = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r"\1 (\2)", t)
    t = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"__([^_]+)__", r"\1", t)
    t = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)
    t = re.sub(r"^_([^_]+)_$", r"\1", t.strip())
    return re.sub(r"[ \t]+", " ", t).strip()


def _template_sections(text: str) -> tuple[str, list[dict]]:
    """Split markdown into sections for office.create_docx (headings/bullets/tables preserved; inline md cleaned)."""
    title = ""
    sections: list[dict] = []
    cur = None
    for line in (text or "").splitlines():
        m = re.match(r"^(#{1,3})\s+(.+?)\s*$", line)
        if m:
            lvl, h = len(m.group(1)), _md_plain(m.group(2).strip())
            if lvl == 1 and not title:
                title = h
                continue
            cur = {"heading": h, "body": [], "bullets": [], "table": []}
            sections.append(cur)
            continue
        if not line.strip():
            continue
        if cur is None:
            cur = {"heading": "", "body": [], "bullets": [], "table": []}
            sections.append(cur)
        if re.match(r"^\s*[-*•]\s+", line):
            cur["bullets"].append(_md_plain(re.sub(r"^\s*[-*•]\s+", "", line).strip()))
        elif line.count("|") >= 2 and line.strip().startswith("|"):
            cells = [_md_plain(c.strip()) for c in line.strip().strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                cur["table"].append(cells)
        else:
            cleaned = _md_plain(line.strip())
            if cleaned:
                cur["body"].append(cleaned)
    for s in sections:
        s["body"] = "\n".join(x for x in s["body"] if x)
    return title or "Research Report", sections


def _pdf_wrap(text: str, font: str, size: float, max_w: float) -> list[str]:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    words = str(text or "").split()
    lines: list[str] = []
    cur = ""
    for w in words:
        test = (cur + " " + w).strip()
        if stringWidth(test, font, size) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def _render_onepager(md: str, out_path: Path, title: str, style: str, topic: str, engine: str,
                     sources: list[dict], *, language: str = "english", template: str = "report") -> str:
    """One-page executive PDF: key bullets + credibility chart + at-a-glance stats (local ReportLab canvas)."""
    from collections import Counter
    from reportlab.pdfgen import canvas as _canvas
    from reportlab.lib.pagesizes import A4
    from reportlab.lib import colors
    from . import office as _office
    font = _office._pdf_font()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    W, H = A4
    c = _canvas.Canvas(str(out_path), pagesize=A4)
    c.setTitle(f"{title} — one-pager")
    navy = colors.HexColor("#0f172a"); slate = colors.HexColor("#475569"); light = colors.HexColor("#e2e8f0")
    indigo = colors.HexColor("#4f46e5"); teal = colors.HexColor("#0d9488"); amber = colors.HexColor("#d97706")
    # header band
    c.setFillColor(navy); c.rect(0, H - 92, W, 92, fill=1, stroke=0)
    c.setFillColor(colors.white); c.setFont(font, 8.5)
    c.drawString(36, H - 26, "DEEP RESEARCH  ·  EXECUTIVE ONE-PAGER")
    c.setFont(font, 17)
    for i, line in enumerate(_pdf_wrap(title, font, 17, W - 72)[:2]):
        c.drawString(36, H - 46 - i * 20, line[:110])
    c.setFont(font, 8.2); c.setFillColor(colors.HexColor("#c7d2fe"))
    meta = f"{topic[:70]}  ·  {style}  ·  {engine}  ·  {template}/{language}  ·  {len(sources)} sources"
    c.drawString(36, 16, meta[:150])
    y = H - 116
    # executive summary bullets
    _, secs = _template_sections(md)
    summary = next((s for s in secs if any(k in str(s.get("heading") or "").lower()
                                           for k in ("executive summary", "summary", "introduction"))), None)
    bullets: list[str] = []
    if summary:
        bullets = list(summary.get("bullets") or [])
        if not bullets and summary.get("body"):
            bullets = [x.strip() for x in str(summary["body"]).split("\n") if x.strip()]
    if not bullets:
        for s in secs[:2]:
            bullets += list(s.get("bullets") or [])
            if s.get("body"):
                bullets += [x.strip() for x in str(s["body"]).split("\n") if x.strip()][:2]
    bullets = [re.sub(r"\s+", " ", b).strip() for b in bullets if str(b).strip()][:5]
    c.setFillColor(indigo); c.setFont(font, 11.5); c.drawString(36, y, "Executive Summary")
    y -= 8; c.setStrokeColor(indigo); c.setLineWidth(1.6); c.line(36, y, W - 36, y); y -= 18
    c.setFillColor(colors.HexColor("#1e293b"))
    for b in bullets:
        b_clean = re.sub(r"^[-*•]\s*", "", b)
        lines = _pdf_wrap(b_clean, font, 9.2, W - 92)[:4]
        c.setFillColor(indigo); c.circle(42, y + 3, 1.7, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#1e293b")); c.setFont(font, 9.2)
        for ln in lines:
            c.drawString(52, y, ln); y -= 12.5
        y -= 4
        if y < 360:
            break
    # bottom two panels: source credibility bars + at-a-glance
    panel_top = 330
    c.setStrokeColor(light); c.setLineWidth(0.8); c.line(36, panel_top + 14, W - 36, panel_top + 14)
    # left panel
    c.setFillColor(navy); c.setFont(font, 11); c.drawString(36, panel_top, "Source credibility mix")
    tiers = Counter()
    for s in sources:
        if not isinstance(s, dict):
            continue
        t = str(s.get("credibility") or "medium").lower()
        tiers[t if t in ("high", "medium-high", "medium", "local") else "medium"] += 1
    order = [("high", colors.HexColor("#0d9488")), ("medium-high", colors.HexColor("#2563eb")),
             ("medium", colors.HexColor("#d97706")), ("local", colors.HexColor("#64748b"))]
    total = max(1, sum(tiers.values()))
    max_w = 190.0
    by = panel_top - 24
    for label, col in order:
        n = tiers.get(label, 0)
        c.setFillColor(slate); c.setFont(font, 8.4); c.drawString(36, by, label.title())
        c.setFillColor(light); c.roundRect(112, by - 2, max_w, 9, 3, fill=1, stroke=0)
        if n:
            c.setFillColor(col); c.roundRect(112, by - 2, max(8, max_w * n / total), 9, 3, fill=1, stroke=0)
        c.setFillColor(slate); c.setFont(font, 8.2); c.drawString(112 + max_w + 8, by, str(n))
        by -= 24
    c.setFillColor(slate); c.setFont(font, 8); c.drawString(36, by - 2, f"Total {total} sources — higher tiers carry more weight.")
    # right panel stats
    rx = W / 2 + 26
    c.setFillColor(navy); c.setFont(font, 11); c.drawString(rx, panel_top, "At a glance")
    high_n = tiers.get("high", 0) + tiers.get("medium-high", 0)
    stats = [("Words in report", str(word_count(md))), ("Total sources", str(len(sources))),
             ("High / med-high", f"{high_n} of {len(sources)}"), ("Engine", engine[:28]),
             ("Style / template", f"{style} · {template}")]
    sy = panel_top - 24
    for k, v in stats:
        c.setFillColor(slate); c.setFont(font, 8.4); c.drawString(rx, sy, k)
        c.setFillColor(navy); c.setFont(font, 9.2); c.drawString(rx + 104, sy, str(v)[:44])
        sy -= 20
    # footer + open links note
    c.setStrokeColor(light); c.setLineWidth(0.8); c.line(36, 104, W - 36, 104)
    c.setFillColor(slate); c.setFont(font, 8.2)
    caveat = ("Hinglish report — citations [n] full report me." if language == "hinglish" else
              "Extractive/AI-synthesized summary from listed public + local sources; verify time-sensitive claims before acting.")
    for i, ln in enumerate(_pdf_wrap(caveat, font, 8.2, W - 72)[:2]):
        c.drawString(36, 88 - i * 11, ln)
    c.setFillColor(indigo); c.setFont(font, 8)
    c.drawString(36, 48, "Deep · One-pager generated locally with the report · source links + full references in the main document")
    c.setFillColor(slate); c.setFont(font, 7.5)
    c.drawRightString(W - 36, 48, time.strftime("%Y-%m-%d %H:%M"))
    c.showPage(); c.save()
    return str(out_path)


def _render_docx_pdf(md: str, out_dir: Path, title: str, style: str, template: str | None = None) -> dict:
    from . import office
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-")[:80] or "document"
    docx_path = out_dir / f"{safe}.docx"
    pdf_path = out_dir / f"{safe}.pdf"
    doc_title, sections = _template_sections(md)
    title_use = title or doc_title
    # style metadata: title page + style line; university template path recorded if supplied.
    if style and style.lower() not in ("apa 7", "apa"):
        sections = [{"heading": "", "body": f"Citation style: {style}" + (f" · Template: {Path(template).name}" if template else ""),
                     "bullets": [], "table": []}] + sections
    tmp_docx = out_dir / (docx_path.name + "." + uuid.uuid4().hex[:6] + ".tmp.docx")
    office.create_docx(tmp_docx, title_use, sections)
    tmp_docx.replace(docx_path)
    # Matching PDF from the same parsed blocks (headings, paragraphs, bullets, tables) via local reportlab.
    paras: list[dict] = []
    for s in sections:
        block: dict = {}
        if s.get("heading"):
            block["heading"] = s["heading"]
        if s.get("body"):
            block["body"] = s["body"]
        if s.get("bullets"):
            block["bullets"] = s["bullets"]
        if s.get("table"):
            block["table"] = s["table"]
        if block:
            paras.append(block)
    tmp_pdf = out_dir / (pdf_path.name + "." + uuid.uuid4().hex[:6] + ".tmp.pdf")
    office.create_pdf(tmp_pdf, title_use, paras)
    tmp_pdf.replace(pdf_path)
    return {"docx": str(docx_path), "pdf": str(pdf_path), "pdf_engine": "reportlab-structured"}


# ------------------------------------------------------------------ adapters & executor
_BROWSER_PROVIDER = None


def set_browser_provider(fn=None) -> None:
    """Optional callback returning the app's browser object for live launches (None = record launch only)."""
    global _BROWSER_PROVIDER
    _BROWSER_PROVIDER = fn if callable(fn) else None


class DefaultAdapters:
    """Local/desktop adapters; set ``fixture=True`` for deterministic tests (no live website automation)."""

    def __init__(self, *, fixture: bool = False, recorder: list | None = None, browser=None):
        self.fixture = fixture
        self.browser = browser
        self.calls: list[dict] = recorder if recorder is not None else []

    def open_url(self, url: str, service: str = "") -> dict:
        self.calls.append({"op": "open_url", "url": url, "service": service})
        if self.fixture:
            return {"ok": True, "opened": url, "fixture": True}
        browser = self.browser
        if browser is None and _BROWSER_PROVIDER is not None:
            try:
                browser = _BROWSER_PROVIDER()
            except Exception:
                browser = None
        if browser is not None:
            try:
                opener = getattr(browser, "open_site", None) or getattr(browser, "new_tab", None)
                if callable(opener):
                    res = opener(url)
                    return {"ok": not str(res).startswith(("FAILED", "Error")), "opened": url, "result": str(res)[:160]}
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}
        return {"ok": True, "opened": url, "note": "visible launch request (browser adapter not attached)"}

    def manual_handoff(self, step: dict, rec: dict, *, fixture_result: dict | None = None) -> dict:
        self.calls.append({"op": "manual_handoff", "step_id": step["id"], "fixture": self.fixture})
        if self.fixture:
            return {"confirmed": True, "selected_file": (fixture_result or {}).get("selected_file", ""),
                    "note": "fixture handoff"}
        return {"confirmed": False}

    def transfer_chunk(self, service: str, domain: str, chunk: dict, text: str) -> dict:
        self.calls.append({"op": "transfer_chunk", "service": service, "domain": domain, "index": chunk.get("index"),
                           "words": word_count(text)})
        # No live site adapter is enabled by default: a visible manual handoff is the only permitted path.
        return {"ok": False, "manual_handoff": True, "error": "No permitted unattended adapter; use manual handoff."}


def _step_state(rec: dict, sid: str) -> dict:
    for s in rec.get("steps") or []:
        if s["id"] == sid:
            return s
    raise DeskflowError("step not found")


def _artifact_dir(rec: dict) -> Path:
    return Path(rec.get("output_root") or (data_dir() / "flows" / rec["id"] / "out"))


def _step_exec(rec: dict, step: dict, adapters: DefaultAdapters, *, fixture: bool = False,
               stop_event=None, pause_event=None, fixture_source: str | None = None) -> dict:
    """Execute one step's local side effects (after any required approval). Returns {status, ...}."""
    op = step["operation"]
    inputs = step.get("inputs") or {}
    work = _artifact_dir(rec) / "work"
    work.mkdir(parents=True, exist_ok=True)
    if op == "manual.review":
        _atomic_write_text(work / "research-brief.md", str(inputs.get("brief") or inputs.get("transcript") or rec.get("edited_transcript") or ""))
        return {"status": "done", "evidence": {"artifact": str(work / "research-brief.md")}}
    if op == "site.open":
        res = adapters.open_url(str(inputs.get("url") or ""), str(inputs.get("service") or ""))
        return {"status": "done" if res.get("ok") else "failed", "evidence": res}
    if op == "site.manual_handoff":
        if fixture:
            res = adapters.manual_handoff(step, rec, fixture_result={"selected_file": fixture_source or inputs.get("source_path") or ""})
            if res.get("confirmed"):
                return {"status": "done", "evidence": {"handoff": "fixture", "selected_file": res.get("selected_file") or fixture_source or ""}}
        return {"status": "awaiting_confirmation", "handoff": {
            "service": inputs.get("service"), "url": inputs.get("url") or SERVICES.get(str(inputs.get("service")), {}).get("url"),
            "message": "Please perform this step on the site, then confirm here or select the downloaded file.",
            "optional": bool(step.get("conditional")) or bool(inputs.get("optional"))}}
    if op == "document.inventory":
        src = inputs.get("source_path")
        if src in (None, "", "{{source_file}}"):
            src = fixture_source or rec.get("params", {}).get("source_path")
        p = Path(str(src or ""))
        if not p.is_file():
            raise DeskflowError(f"source file not found: {src}")
        text = p.read_text(encoding="utf-8", errors="replace") if p.suffix.lower() in (".md", ".txt", ".csv", ".json") else \
            __import__("vani.office", fromlist=["read_document"]).read_document(p)["text"]
        copy = work / ("draft-original" + (p.suffix or ".txt"))
        _atomic_write_text(copy, text)
        inv = {"source": str(p), "chars": len(text), "words": word_count(text), "citations": sorted(set(_CIT_RE.findall(text)))[:200]}
        _atomic_write_text(work / "source-inventory.json", json.dumps(inv, ensure_ascii=False, indent=1))
        return {"status": "done", "evidence": {"copy": str(copy), "inventory": inv, "chars": len(text),
                                               "words": word_count(text), "source": str(p)}}
    if op == "document.extract_and_split":
        inv = _find_evidence(rec, "document.inventory")
        copy = inv.get("copy") or fixture_source
        if not copy or not Path(copy).is_file():
            raise DeskflowError("no imported draft to split (run document.inventory first)")
        text = Path(copy).read_text(encoding="utf-8", errors="replace")
        chunks = split_chunks(text, int(inputs.get("max_words") or 1000))
        manifest = {"source": copy, "max_words": int(inputs.get("max_words") or 1000), "chunk_count": len(chunks),
                    "word_count": word_count(text), "chunks": [{k: c[k] for k in ("index", "heading", "words", "protected")} for c in chunks]}
        _atomic_write_text(work / "chunk-manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        _atomic_write_text(work / "chunks-original.json", json.dumps(chunks, ensure_ascii=False, indent=1))
        rec.setdefault("params", {})["word_count"] = manifest["word_count"]
        rec["params"]["estimated_chunks"] = len(chunks)
        return {"status": "done", "evidence": {"chunks_file": str(work / "chunks-original.json"), "manifest": str(work / "chunk-manifest.json"),
                                               "chunk_count": len(chunks), "total_words": manifest["word_count"]},
                "completed": 0, "total": len(chunks)}
    if op == "document.review_locally":
        cf = work / "chunks-original.json"
        if not cf.is_file():
            raise DeskflowError("no chunks to review")
        chunks = json.loads(cf.read_text(encoding="utf-8"))
        reviewed = []
        for c in chunks:
            r = review_chunk_locally(c)
            reviewed.append({**c, "text": r["text"] if r["accepted"] else c["text"], "accepted": r["accepted"],
                             "review_reason": r["reason"]})
        _atomic_write_text(work / "chunks-reviewed.json", json.dumps(reviewed, ensure_ascii=False, indent=1))
        return {"status": "done", "evidence": {"reviewed_file": str(work / "chunks-reviewed.json"),
                                               "accepted": sum(1 for c in reviewed if c["accepted"]),
                                               "total": len(reviewed)}, "completed": len(reviewed), "total": len(reviewed)}
    if op == "document.verify_citations":
        src = work / "chunks-reviewed.json"
        if not src.is_file():
            src = work / "chunks-original.json"
        chunks = json.loads(src.read_text(encoding="utf-8")) if src.is_file() else []
        merged = merge_chunks(chunks)
        cites = sorted(set(_CIT_RE.findall(merged["text"])))
        report = {"citations": len(cites), "sources_verified": 0, "unresolved_citations": [],
                  "protected_preserved": all(t in merged["text"] for t in merged["protected"]),
                  "note": "Local checks only; bibliography metadata verification (Crossref) is optional/offline."}
        _atomic_write_text(work / "verification-report.json", json.dumps(report, ensure_ascii=False, indent=1))
        return {"status": "done", "evidence": report}
    if op == "service.edit_chunks":
        return {"status": "awaiting_confirmation", "transfer": {"step_id": step["id"], "service": inputs.get("service") or "external",
                                                               "domain": inputs.get("domain") or "unknown"}}
    if op == "document.merge":
        rv = work / "chunks-reviewed.json"
        ed = work / "chunks-edited.json"
        chunks = json.loads((ed if ed.is_file() else rv).read_text(encoding="utf-8")) if (ed.is_file() or rv.is_file()) else []
        merged = merge_chunks(chunks)
        # validate protected content preserved relative to original
        orig = json.loads((work / "chunks-original.json").read_text(encoding="utf-8")) if (work / "chunks-original.json").is_file() else chunks
        orig_merged = merge_chunks(orig)
        missing = [t for t in orig_merged["protected"] if t not in merged["text"]]
        if missing:
            raise DeskflowError(f"protected content missing after merge: {missing[:5]}")
        _atomic_write_text(work / "merged.md", merged["text"])
        return {"status": "done", "evidence": {"merged_file": str(work / "merged.md"), "chunks": merged["chunks"],
                                               "words": word_count(merged["text"]), "protected_ok": True}}
    if op == "document.render":
        merged = work / "merged.md"
        if not merged.is_file():
            raise DeskflowError("no merged document to render")
        md = merged.read_text(encoding="utf-8", errors="replace")
        title = str(inputs.get("title") or rec.get("params", {}).get("title") or "ESG Reporting 2000-2026")
        style = str(inputs.get("style") or "APA 7")
        out = _render_docx_pdf(md, _artifact_dir(rec), title, style, inputs.get("template"))
        report = _find_evidence(rec, "document.verify_citations") or {}
        summary = [f"# Review summary — {title}", "", f"- Citation style: {style}",
                   f"- Words: {word_count(md)}", f"- Chunks merged: {len(json.loads((work / 'chunks-reviewed.json').read_text(encoding='utf-8'))) if (work / 'chunks-reviewed.json').is_file() else 0}",
                   f"- Citations detected: {report.get('citations', 0)}",
                   f"- Protected content preserved: {report.get('protected_preserved', True)}",
                   f"- DOCX: {out['docx']}", f"- PDF: {out['pdf']} ({out['pdf_engine']})", "",
                   "Similarity / AI-detector scores are signals for human review only; no detector was run locally."]
        rs = _atomic_write_text(_artifact_dir(rec) / "review-summary.md", "\n".join(summary) + "\n")
        rec.setdefault("outputs", {}).update({"docx": out["docx"], "pdf": out["pdf"], "review_summary": str(rs)})
        return {"status": "done", "evidence": {**out, "review_summary": str(rs), "words": word_count(md)}}
    if op == "research.gather_report":
        topic = str(inputs.get("topic") or "").strip()
        if not topic:
            raise DeskflowError("research topic missing")
        style = str(inputs.get("style") or "APA 7")
        language = str(inputs.get("language") or "english")
        template = str(inputs.get("template") or "report")
        use_web = bool(inputs.get("use_web", True))
        use_ai = bool(inputs.get("use_ai", True)) and str(os.environ.get("VANI_RESEARCH_AI", "true")).strip().lower() not in ("0", "false", "off", "no")
        try:
            from . import research as _rs
            web_fn = getattr(_rs, "gather_web", None) or _rs.search_web
            res = _rs.research(topic, use_web=use_web, web_search_fn=web_fn if use_web else None,
                               out_dir=str(work / "research"), ingest=not fixture)
        except Exception as e:
            raise DeskflowError(f"research failed: {type(e).__name__}: {str(e)[:160]}")
        if not isinstance(res, dict) or not res.get("ok"):
            raise DeskflowError(str((res or {}).get("error") if isinstance(res, dict) else "research failed")[:240])
        srcs = res.get("sources") or []
        if not isinstance(srcs, list):
            srcs = []
        keys = [f"{str(s.get('url') or s.get('source') or '').strip().lower()}|{str(s.get('title') or '').strip().lower()}"
                for s in srcs if isinstance(s, dict)]
        prev_sources = {str(x) for x in (inputs.get("previous_sources") or [])}
        new_keys = [k for k in keys if k not in prev_sources]
        only_new = bool(inputs.get("only_new"))
        rec["source_keys"] = keys
        _atomic_write_text(work / "source-keys.json", json.dumps({"keys": keys, "new": new_keys}, ensure_ascii=False, indent=1))
        if only_new and prev_sources and not new_keys:
            return {"status": "skipped", "evidence": {"no_change": True, "sources_count": len(srcs),
                                                      "new_sources": 0, "message": "No new sources since last run"}}
        md = str(res.get("markdown") or "")
        if not md and res.get("path") and Path(str(res["path"])).is_file():
            md = Path(str(res["path"])).read_text(encoding="utf-8", errors="replace")
        if len(md.strip()) < 20:
            raise DeskflowError("research returned no usable report")
        _atomic_write_text(work / "research-extractive.md", md)
        engine = "extractive"
        ai_md = ""
        if use_ai and srcs:
            try:
                synth = getattr(_rs, "synthesize_report", None)
                if callable(synth):
                    ai_md = str(synth(topic, srcs, style=style, language=language, template=template) or "")
            except Exception as e:
                print(f"[research] synthesis skipped: {type(e).__name__}: {str(e)[:120]}")
        if ai_md and len(ai_md.strip()) >= 200:
            md = ai_md.strip() + "\n"
            engine = "ai+extractive"
        # 0.46.0 fact-check lane: numbers in each claim must appear in the cited source snippets
        fact = {"checked": 0, "supported": 0, "unsupported": [], "claims": []}
        try:
            fcf = getattr(_rs, "fact_check", None)
            if callable(fcf):
                fact = fcf(md, srcs) or fact
                if int(fact.get("checked") or 0) > 0:
                    fcmd = getattr(_rs, "fact_check_markdown", None)
                    block = "\n## Fact-Check (automatic)\n" + (fcmd(fact) if callable(fcmd) else "") + "\n"
                    if "\n## References" in md:
                        md = md.replace("\n## References", block + "\n## References", 1)
                    else:
                        md = md.rstrip() + "\n" + block
        except Exception as e:
            print(f"[research] fact-check skipped: {type(e).__name__}: {str(e)[:120]}")
        _atomic_write_text(work / "research.md", md)
        _atomic_write_text(work / "sources.json", json.dumps(srcs, ensure_ascii=False, indent=1))
        title = str(res.get("title") or f"Deep Research: {topic}")
        new_titles = [str(s.get("title") or "")[:160] for s, k in zip(srcs, keys) if k in set(new_keys)]
        return {"status": "done", "evidence": {"markdown_file": str(work / "research.md"),
                                               "extractive_file": str(work / "research-extractive.md"),
                                               "sources_count": int(res.get("count") or len(srcs)),
                                               "local": int(res.get("local") or 0), "web": int(res.get("web") or 0),
                                               "title": title, "topic": topic[:200], "style": style,
                                               "language": language, "template": template,
                                               "new_sources": len(new_keys) if prev_sources else len(keys),
                                               "new_titles": new_titles[:8],
                                               "fact_check": fact,
                                               "source_keys": keys[-40:],
                                               "engine": engine, "words": word_count(md)}}
    if op == "document.render_auto":
        md_path = work / "research.md"
        if not md_path.is_file():
            raise DeskflowError("no research report to render")
        md = md_path.read_text(encoding="utf-8", errors="replace")
        title = str(inputs.get("title") or rec.get("params", {}).get("title") or "Deep Research")
        style = str(inputs.get("style") or rec.get("params", {}).get("style") or "APA 7")
        topic = str(inputs.get("topic") or rec.get("params", {}).get("topic") or "")
        language = str(inputs.get("language") or rec.get("params", {}).get("language") or "english")
        template = str(inputs.get("template") or rec.get("params", {}).get("template") or "report")
        want_onepager = bool(inputs.get("onepager", rec.get("params", {}).get("onepager", True)))
        formats = [str(x).lower() for x in (inputs.get("formats") or ["docx", "pdf"]) if str(x).lower() in ("docx", "pdf", "xlsx")]
        if not formats:
            formats = ["docx", "pdf"]
        gather_ev = _find_evidence(rec, "research.gather_report")
        engine = str(gather_ev.get("engine") or "extractive")
        srcs = json.loads((work / "sources.json").read_text(encoding="utf-8")) if (work / "sources.json").is_file() else []
        if not isinstance(srcs, list):
            srcs = []
        out_dir = _artifact_dir(rec); out_dir.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-")[:80] or "Deep-Research"
        ev: dict = {"title": title, "style": style, "words": word_count(md), "formats": formats, "engine": engine,
                    "language": language, "template": template}
        fact = gather_ev.get("fact_check") if isinstance(gather_ev.get("fact_check"), dict) else None
        if fact:
            ev["fact_check"] = {"checked": int(fact.get("checked") or 0), "supported": int(fact.get("supported") or 0)}
        if "docx" in formats or "pdf" in formats:
            rendered = _render_docx_pdf(md, out_dir, title, style)
            ev.update(rendered)
        if "xlsx" in formats:
            try:
                from . import office as _office
                _, secs = _template_sections(md)
                rows = [["#", "Title", "URL / Source", "Credibility", "Snippet"]]
                tier_counts: dict[str, int] = {}
                for i, s in enumerate(srcs, 1):
                    if isinstance(s, dict):
                        tier = str(s.get("credibility") or "medium")
                        tier_counts[tier] = tier_counts.get(tier, 0) + 1
                        rows.append([i, str(s.get("title") or "")[:200], str(s.get("url") or s.get("source") or "")[:300],
                                     tier, str(s.get("snippet") or "")[:500]])
                find_rows = [["Section", "Details"]]
                bullets_only = [b for s in secs for b in (s.get("bullets") or [])]
                for b in bullets_only[:40]:
                    find_rows.append(["Key point", b[:600]])
                for s in secs:
                    head = str(s.get("heading") or "").strip()
                    body = str(s.get("body") or "").strip()
                    if head or body:
                        find_rows.append([head or "Overview", (body or ", ".join(s.get("bullets") or []))[:1500]])
                sheets = [{"name": "Summary", "rows": [
                    ["Title", title], ["Topic", topic], ["Style", style], ["Language", language], ["Template", template],
                    ["Format", "Research report (auto)"], ["Engine", engine], ["Words", word_count(md)],
                    ["Sources", max(0, len(rows) - 1)],
                    ["Fact-Check", (f"{int(fact.get('supported') or 0)}/{int(fact.get('checked') or 0)} numeric claims matched cited snippets" if fact else "not run")],
                    ["Generated", time.strftime("%Y-%m-%d %H:%M:%S")]]},
                    {"name": "Key Points", "rows": find_rows},
                    {"name": "Sources", "rows": rows}]
                xp = out_dir / f"{safe}.xlsx"
                _office.create_xlsx(xp, sheets)
                # add a native Excel chart sheet (credibility mix bar + pie)
                try:
                    from openpyxl import load_workbook
                    from openpyxl.chart import BarChart, PieChart, Reference
                    wb = load_workbook(xp)
                    ws = wb.create_sheet("Charts")
                    ws.append(["Credibility tier", "Sources"])
                    for tier in ("high", "medium-high", "medium", "local"):
                        ws.append([tier, int(tier_counts.get(tier, 0))])
                    if ws.max_row > 1:
                        data = Reference(ws, min_col=2, min_row=1, max_row=ws.max_row)
                        cats = Reference(ws, min_col=1, min_row=2, max_row=ws.max_row)
                        bar = BarChart(); bar.title = "Sources by credibility tier"; bar.height = 7.5; bar.width = 12
                        bar.add_data(data, titles_from_data=True); bar.set_categories(cats)
                        pie = PieChart(); pie.title = "Source mix"; pie.height = 7.5; pie.width = 10
                        pie.add_data(data, titles_from_data=True); pie.set_categories(cats)
                        ws.add_chart(bar, "D2"); ws.add_chart(pie, "D20")
                    wb.save(xp)
                except Exception as e:
                    print(f"[research] xlsx chart skipped: {type(e).__name__}: {str(e)[:100]}")
                ev["xlsx"] = str(xp)
            except Exception as e:
                raise DeskflowError(f"xlsx render failed: {type(e).__name__}: {str(e)[:160]}")
        if want_onepager:
            try:
                op_path = out_dir / f"{safe}-onepager.pdf"
                ev["onepager"] = _render_onepager(md, op_path, title, style, topic, engine, srcs,
                                                  language=language, template=template)
            except Exception as e:
                print(f"[research] onepager skipped: {type(e).__name__}: {str(e)[:120]}")
        summary_lines = [f"# Research summary — {title}", "", f"- Topic: {topic}", f"- Style: {style}",
                         f"- Language: {language}", f"- Template: {template}", f"- Engine: {engine}",
                         f"- Words: {word_count(md)}",
                         f"- Files: {', '.join(k for k in ('docx', 'pdf', 'xlsx', 'onepager') if ev.get(k))}",
                         f"- Sources: {gather_ev.get('sources_count', 0)} ({gather_ev.get('local', 0)} local, {gather_ev.get('web', 0)} web)",
                         (f"- Fact-check: {int(fact.get('supported') or 0)}/{int(fact.get('checked') or 0)} numeric claims matched cited source snippets" if fact else "- Fact-check: not run"),
                         (f"- New sources this run: {'; '.join(str(x) for x in (gather_ev.get('new_titles') or [])[:5])}" if gather_ev.get("new_titles") else None),
                         "", "Sources are cited in the report; verify critical claims before submission."]
        summary_lines = [x for x in summary_lines if x is not None]
        sp = _atomic_write_text(out_dir / "research-summary.md", "\n".join(summary_lines) + "\n")
        ev["summary"] = str(sp)
        rec.setdefault("outputs", {}).update({k: v for k, v in ev.items() if k in ("docx", "pdf", "xlsx", "onepager", "summary")})
        rec["outputs"]["engine"] = engine
        rec["outputs"]["language"] = language
        rec["outputs"]["template"] = template
        if fact:
            rec["outputs"]["fact_check"] = f"{int(fact.get('supported') or 0)}/{int(fact.get('checked') or 0)}"
        return {"status": "done", "evidence": ev}
    if op == "arena.prepare_prompt":
        prompt = str(inputs.get("prompt") or f"Research and answer: {inputs.get('query')}. Provide a downloadable file.")[:4000]
        pf = _atomic_write_text(work / "arena-prompt.txt", prompt)
        copied = False
        try:  # clipboard is a convenience only; failure never blocks the plan
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardText(prompt, win32clipboard.CF_UNICODETEXT)
                copied = True
            finally:
                win32clipboard.CloseClipboard()
        except Exception:
            copied = False
        return {"status": "done", "evidence": {"prompt_file": str(pf), "clipboard": copied,
                                               "query": str(inputs.get("query") or "")[:200],
                                               "format": str(inputs.get("format") or "")}}
    if op == "file.import_download":
        params = rec.get("params") or {}
        src = inputs.get("source_path") or params.get("source_path")
        if not src:
            for s in reversed(rec.get("steps") or []):
                if s.get("operation") == "site.manual_handoff" and s.get("status") == "done":
                    sf = (s.get("evidence") or {}).get("selected_file")
                    if sf:
                        src = sf
                        break
        allowed = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".ppt", ".txt", ".md", ".zip", ".rtf", ".odt"}
        if not src:
            dl = Path(str(inputs.get("downloads_dir") or params.get("downloads_dir") or
                          (Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Downloads")))
            since = float(inputs.get("since") or rec.get("created") or 0.0) - 5.0
            cands = []
            if dl.is_dir():
                for p in dl.iterdir():
                    try:
                        if (p.is_file() and p.suffix.lower() in allowed and p.stat().st_size > 0
                                and p.stat().st_mtime >= since):
                            cands.append(p)
                    except OSError:
                        continue
            if not cands:
                raise DeskflowError("Downloads me nayi PDF/Word/Excel file nahi mili — Arena me file download karke Confirm dabao.")
            src = str(max(cands, key=lambda p: p.stat().st_mtime))
        p = Path(str(src))
        if not p.is_file():
            raise DeskflowError(f"downloaded file nahi mili: {p}")
        if p.suffix.lower() not in allowed:
            raise DeskflowError(f"file type supported nahi: {p.suffix}")
        imp_dir = work / "downloads"; imp_dir.mkdir(parents=True, exist_ok=True)
        dest = imp_dir / p.name
        shutil.copy2(p, dest)
        blob = dest.read_bytes()
        ev = {"source_file": str(p), "imported_file": str(dest), "filename": p.name, "size": len(blob),
              "fingerprint": hashlib.sha256(blob).hexdigest()}
        _atomic_write_text(work / "download-manifest.json", json.dumps(ev, ensure_ascii=False, indent=1))
        return {"status": "done", "evidence": ev}
    if op == "file.deliver_phone":
        imp = _find_evidence(rec, "file.import_download")
        single_mode = bool(imp.get("imported_file") or imp.get("source_file"))
        files: list[Path] = []
        if single_mode:
            src = imp.get("imported_file") or imp.get("source_file")
            if src and Path(src).is_file():
                files.append(Path(src))
        else:
            evr = _find_evidence(rec, "document.render_auto") or _find_evidence(rec, "document.render")
            for key in ("docx", "pdf", "xlsx", "onepager"):
                v = evr.get(key)
                if v and Path(str(v)).is_file():
                    files.append(Path(str(v)))
            if not files and evr.get("review_summary") and Path(str(evr["review_summary"])).is_file():
                files.append(Path(str(evr["review_summary"])))
        if not files:
            raise DeskflowError("deliver karne ke liye koi file nahi mili")
        try:
            from . import phone as _phone
            dest_dir = Path(_phone.FILES_DIR)
        except Exception:
            _phone = None
            dest_dir = Path(os.environ.get("USERPROFILE") or str(Path.home())) / "Downloads" / "DeepPhone"
        dest_dir.mkdir(parents=True, exist_ok=True)
        delivered: list[dict] = []
        for src_p in files:
            dest = dest_dir / src_p.name
            tmp = dest_dir / (src_p.name + ".tmp")
            shutil.copy2(src_p, tmp)
            tmp.replace(dest)
            delivered.append({"name": src_p.name, "source_file": str(src_p), "phone_file": str(dest),
                              "size": dest.stat().st_size})
        names = [d["name"] for d in delivered]
        ev = {"files": delivered, "filename": names[0], "phone_file": delivered[0]["phone_file"],
              "downloaded_file": str(imp.get("source_file") or files[0]) if single_mode else str(files[0]),
              "source_files": [str(x) for x in files], "phone_files": [d["phone_file"] for d in delivered],
              "phone_size": sum(d["size"] for d in delivered)}
        upd = {"filename": names[0], "phone_file": delivered[0]["phone_file"],
               "phone_files": [d["phone_file"] for d in delivered], "downloaded_file": ev["downloaded_file"]}
        if single_mode:
            upd.update({"imported_file": ev["downloaded_file"] if not imp.get("imported_file") else str(imp.get("imported_file"))})
        rec.setdefault("outputs", {}).update(upd)
        try:
            if _phone is not None:
                if len(names) == 1:
                    _phone.notify("File ready", f"{names[0]} — Phone app → Files tab me download karo.",
                                  kind="files", files=names)
                else:
                    _phone.notify("Files ready", f"{', '.join(names)} — Phone app → Files tab me download karo.",
                                  kind="files", files=names)
        except Exception:
            pass
        try:
            from . import dashboard as _dash
            _dash.record_event("deskflow", "file delivered", f"{', '.join(names)} ({ev['phone_size']} bytes) → phone Files tab",
                               status="ok")
        except Exception:
            pass
        return {"status": "done", "evidence": ev}
    if op == "site.upload":
        return {"status": "awaiting_confirmation", "transfer": {"step_id": step["id"], "service": inputs.get("service"),
                                                               "domain": inputs.get("domain")}}
    return {"status": "done", "evidence": {"note": "no-op"}}


def _find_evidence(rec: dict, op: str) -> dict:
    for s in rec.get("steps") or []:
        if s.get("operation") == op and s.get("status") == "done":
            return (s.get("evidence") or {}) if isinstance(s.get("evidence"), dict) else {}
    return {}


def _maybe_transfer(rec: dict, step: dict, adapters: DefaultAdapters, *, fixture: bool = False,
                    chunk: dict | None = None, text: str = "") -> dict:
    """Gate an external transfer at the side-effect boundary; requires fresh Allow once bound to this exact content."""
    inputs = step.get("inputs") or {}
    service = str(inputs.get("service") or step.get("destination") or "external")
    domain = str(inputs.get("domain") or service)
    fp = _fingerprint(rec["id"], rec.get("revision"), step["id"], chunk.get("index") if chunk else 0, text)
    ap = None
    for aid, a in (rec.get("approvals") or {}).items():
        if a.get("kind") != "upload" or a.get("consumed"):
            continue
        if a.get("step_id") == step["id"] and a.get("fingerprint") == fp and a.get("session") == SESSION:
            ap = (aid, a)
            break
    if not ap:
        pending = request_approval(rec, step, kind="upload", service=service, domain=domain,
                                   filename=f"{step['id']}" + (f"-chunk-{chunk.get('index')}" if chunk else "") + ".txt",
                                   size=len(text.encode("utf-8")), summary=f"{word_count(text)} words" if text else str(inputs.get("artifact") or ""),
                                   fingerprint=fp, choices=("allow_once", "skip", "cancel"))
        return {"status": "awaiting_confirmation", "pending": pending}
    aid, a = ap
    try:
        if a.get("decision") == "skip":
            a["consumed"] = True
            _save(rec)
            return {"status": "skipped", "evidence": {"skipped": True}}
        authorize_transfer(rec, step, aid, fingerprint=fp, service=service, domain=domain, size=len(text.encode("utf-8")))
    except UploadBlocked as e:
        raise UploadBlocked(str(e))
    if fixture:
        adapters.calls.append({"op": "transfer_allowed", "service": service, "domain": domain, "fingerprint": fp[:12]})
        return {"status": "done", "evidence": {"allowed_once": True, "bytes": len(text.encode("utf-8"))}}
    res = adapters.transfer_chunk(service, domain, chunk or {"index": 0}, text)
    if res.get("ok"):
        return {"status": "done", "evidence": {"ok": True}}
    return {"status": "needs_verification", "error": res.get("error") or "transfer outcome unknown"}


def run_flow(flow_id: str, *, adapters: DefaultAdapters | None = None, fixture: bool = False,
             fixture_source: str | None = None, approve_upload=None, auto_confirm_handoff: bool = False,
             stop_event=None, pause_event=None) -> dict:
    """Durable resumable executor. Returns preview + pending/status. Never runs an unapproved revision."""
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    if int(rec.get("approved_revision") or -1) != int(rec.get("revision") or 0):
        raise PlanNotApproved("Plan revision is not approved. Review the current plan and press Run.")
    if rec.get("status") in ("completed", "cancelled"):
        return preview(rec)
    stale_approvals_on_resume(rec)
    adapters = adapters or DefaultAdapters(fixture=fixture)
    if not _FOREGROUND_LOCK.acquire(blocking=False):
        raise ForegroundBusy("Another foreground workflow is already running.")
    try:
        rec["status"] = "running"
        _event(rec, None, "started", f"Run started (revision {rec['revision']})")
        _save(rec)
        for step in rec.get("steps") or []:
            if stop_event is not None and stop_event.is_set():
                rec["status"] = "cancelled"
                _event(rec, step["id"], "cancelled", "Stopped; queued actions dropped, saved work kept.")
                _save(rec)
                return preview(rec)
            if pause_event is not None and pause_event.is_set():
                rec["status"] = "paused"
                _event(rec, None, "paused", "Paused; resume rechecks page and expired approvals.")
                _save(rec)
                return preview(rec)
            if step.get("status") == "done":
                continue
            if step.get("status") == "skipped":
                continue
            op = step["operation"]
            inputs = step.get("inputs") or {}
            if rec.get("no_change") and op in ("document.render_auto", "file.deliver_phone"):
                step["status"] = "skipped"
                step["evidence"] = {"no_change": True}
                _event(rec, step["id"], "skipped", "No new sources — report skipped")
                _save(rec)
                continue
            # side-effect boundary for optional/required external chunk editing: per-chunk approvals
            if op == "service.edit_chunks":
                cf = _artifact_dir(rec) / "work" / "chunks-reviewed.json"
                chunks = json.loads(cf.read_text(encoding="utf-8")) if cf.is_file() else []
                if not chunks:
                    step["status"] = "skipped"; step["result"] = {"skipped": True, "reason": "no chunks"}; _save(rec); continue
                edited_path = _artifact_dir(rec) / "work" / "chunks-edited.json"
                results = json.loads(edited_path.read_text(encoding="utf-8")) if edited_path.is_file() else []
                done_idx = {int(c.get("index") or 0) for c in results}
                for ch in chunks:
                    if int(ch["index"]) in done_idx:
                        continue
                    if stop_event is not None and stop_event.is_set():
                        rec["status"] = "cancelled"; _save(rec); return preview(rec)
                    # approval decision: fixture auto allow or caller decision callback gets approval request before side effect
                    fp = _fingerprint(rec["id"], rec.get("revision"), step["id"], ch["index"], ch.get("text") or "")
                    have = next((aid for aid, a in (rec.get("approvals") or {}).items()
                                 if a.get("kind") == "upload" and not a.get("consumed") and a.get("step_id") == step["id"]
                                 and a.get("fingerprint") == fp and a.get("session") == SESSION), None)
                    if not have:
                        pending = request_approval(rec, step, kind="upload", service=inputs.get("service") or "stealthwriter",
                                                   domain=inputs.get("domain") or "stealthwriter.ai",
                                                   filename=f"chunk-{ch['index']:03d}.txt", size=len((ch.get("text") or "").encode()),
                                                   summary=f"{ch.get('words', 0)} words · batch {ch['index']}/{len(chunks)}",
                                                   fingerprint=fp, choices=("allow_once", "skip", "cancel"))
                        rec["pending"] = pending
                        _save(rec)
                        return preview(rec)
                    ap = rec["approvals"][have]
                    if ap.get("decision") in ("skip", "deny"):
                        ap["consumed"] = True
                        results.append({**ch, "skipped": True}); _atomic_write_text(edited_path, json.dumps(results, ensure_ascii=False, indent=1))
                        _save(rec); continue
                    authorize_transfer(rec, step, have, fingerprint=fp, service=str(inputs.get("service") or "stealthwriter"),
                                       domain=str(inputs.get("domain") or "stealthwriter.ai"), size=len((ch.get("text") or "").encode()))
                    if fixture:
                        adapters.calls.append({"op": "transfer_allowed", "service": inputs.get("service"), "domain": inputs.get("domain"),
                                               "fingerprint": fp[:12], "chunk": ch["index"]})
                        new_text = ch.get("text") or ""
                    else:
                        res = adapters.transfer_chunk(str(inputs.get("service") or "stealthwriter"), str(inputs.get("domain") or "stealthwriter.ai"), ch, ch.get("text") or "")
                        if not res.get("ok"):
                            step["status"] = "needs_verification"; step["result"] = {"error": res.get("error") or "unknown transfer"};
                            rec["status"] = "needs_verification"; _event(rec, step["id"], "needs_verification", "Transfer outcome inconclusive — reconcile before retry."); _save(rec); return preview(rec)
                        new_text = str(res.get("text") or ch.get("text") or "")
                    # validate protected content; if changed keep previous accepted text and surface diff note
                    if any(t not in new_text for t in (ch.get("protected") or [])):
                        new_text = ch.get("text") or ""
                        _event(rec, step["id"], "rejected_edit", f"Chunk {ch['index']}: protected content changed; previous text kept.")
                    results.append({**ch, "text": new_text, "accepted": True})
                    _atomic_write_text(edited_path, json.dumps(results, ensure_ascii=False, indent=1))
                    _event(rec, step["id"], "chunk_done", f"Chunk {ch['index']}/{len(chunks)} done")
                    _save(rec)
                step["status"] = "done"; step["result"] = {"completed": len(results), "total": len(chunks)}; step["evidence"] = {"edited_file": str(edited_path)}; _save(rec)
                continue
            # generic transfer steps (e.g. site.upload/upload)
            if step.get("operation") == "site.upload":
                pres = _maybe_transfer(rec, step, adapters, fixture=fixture, text=str(inputs.get("artifact") or ""))
                if pres["status"] == "awaiting_confirmation":
                    return preview(rec)
                if pres["status"] == "skipped":
                    step["status"] = "skipped"; continue
                step["status"] = pres["status"]; step["evidence"] = pres.get("evidence"); _save(rec)
                if pres["status"] == "needs_verification":
                    rec["status"] = "needs_verification"; return preview(rec)
                continue
            step["status"] = "in_progress"
            _event(rec, step["id"], "intent", f"Starting {step['title']}")
            _save(rec)  # intent written before side effect
            try:
                res = _step_exec(rec, step, adapters, fixture=fixture, stop_event=stop_event, pause_event=pause_event,
                                 fixture_source=fixture_source)
            except Exception as e:
                step["status"] = "failed"; step["result"] = {"error": f"{type(e).__name__}: {str(e)[:200]}"}
                rec["status"] = "failed"
                _event(rec, step["id"], "failed", step["result"]["error"])
                _save(rec)
                return preview(rec)
            if res.get("status") == "skipped":  # 0.45.0: delta research found no new sources → skip render/deliver
                step["status"] = "skipped"
                step["evidence"] = res.get("evidence")
                if (res.get("evidence") or {}).get("no_change"):
                    rec["no_change"] = True
                _event(rec, step["id"], "skipped", str((res.get("evidence") or {}).get("message") or "Skipped"))
                _save(rec)
                continue
            if res.get("status") == "awaiting_confirmation":
                if res.get("handoff") and fixture and auto_confirm_handoff:
                    res = {"status": "done", "evidence": {"handoff": "auto", "selected_file": fixture_source or ""}}
                else:
                    step["status"] = "awaiting_confirmation"
                    rec["status"] = "awaiting_confirmation"
                    rec["pending"] = {"id": "handoff-" + uuid.uuid4().hex[:10], "kind": "handoff", "step_id": step["id"],
                                      "workflow_id": rec["id"], "revision": rec.get("revision"), **(res.get("handoff") or {}),
                                      "created": time.time()}
                    _event(rec, step["id"], "handoff", str(rec["pending"].get("message") or "Manual step needed"))
                    _save(rec)
                    return preview(rec)
                if res.get("transfer") and not fixture:
                    tr = res["transfer"]
                    pending = request_approval(rec, step, kind="upload", service=tr.get("service"), domain=tr.get("domain"),
                                               filename=str(inputs.get("artifact") or step["id"]), fingerprint=_fingerprint(rec["id"], rec["revision"], step["id"]))
                    return preview(rec)
                if res.get("transfer") and fixture:
                    res = {"status": "done", "evidence": {"fixture_no_external_adapter": True}}
                if res.get("status") == "awaiting_confirmation":
                    continue
            step["status"] = res.get("status", "failed")
            step["evidence"] = res.get("evidence")
            if res.get("status") == "done":
                step["result"] = {k: res.get(k) for k in ("completed", "total") if k in res} or None
                _event(rec, step["id"], "done", f"{step['title']} complete", evidence=res.get("evidence"))
            elif res.get("status") == "needs_verification":
                rec["status"] = "needs_verification"; _event(rec, step["id"], "needs_verification", "Needs verification before continuing"); _save(rec); return preview(rec)
            else:
                rec["status"] = "failed"; _event(rec, step["id"], "failed", step.get("title") or "step failed"); _save(rec); return preview(rec)
            _save(rec)
        rec["status"] = "completed"
        _event(rec, None, "completed", "Workflow completed")
        _save(rec)
        return preview(rec)
    finally:
        try:
            _FOREGROUND_LOCK.release()
        except RuntimeError:
            pass


def resolve_handoff(flow_id: str, *, confirmed: bool = True, selected_file: str | None = None) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    pending = rec.get("pending") or {}
    if not pending or pending.get("kind") != "handoff":
        raise DeskflowError("no pending manual handoff")
    step = _step_state(rec, pending["step_id"])
    if not confirmed:
        if pending.get("optional"):
            step["status"] = "skipped"; step["evidence"] = {"skipped": True}
            rec["pending"] = None; rec["status"] = "ready"
            _event(rec, step["id"], "handoff_skipped", "Optional manual handoff skipped")
        else:
            rec["status"] = "paused"
            _event(rec, step["id"], "handoff_waiting", "Waiting for manual step confirmation")
    else:
        step["status"] = "done"
        step["evidence"] = {"handoff": "confirmed", "selected_file": selected_file or ""}
        rec["pending"] = None; rec["status"] = "ready"
        _event(rec, step["id"], "handoff_done", "Manual step confirmed" + (f" · {Path(selected_file).name}" if selected_file else ""))
    _save(rec)
    return rec


def pause_flow(flow_id: str) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    rec["_pause_requested"] = True
    rec["status"] = "paused" if rec.get("status") not in ("completed", "cancelled") else rec.get("status")
    _event(rec, None, "paused", "Pause requested")
    _save(rec)
    return preview(rec)


def resume_flow(flow_id: str) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    if rec.get("status") == "paused":
        rec["status"] = "ready"
        # expired/old approvals are invalidated after pause/resume
        stale_approvals_on_resume(rec)
        _event(rec, None, "resumed", "Resumed; approvals rechecked")
        _save(rec)
    return preview(rec)


def cancel_flow(flow_id: str) -> dict:
    rec = load_flow(flow_id)
    if not rec:
        raise DeskflowError("plan not found")
    if rec.get("status") in ("completed",):
        return preview(rec)
    rec["status"] = "cancelled"
    rec["pending"] = None
    _event(rec, None, "cancelled", "Cancelled; queued actions dropped, completed outputs kept")
    _save(rec)
    return preview(rec)


# ------------------------------------------------------------------ high-level fixture / live handling
def run_esg_fixture(source_path: str, out_dir: str | Path, *, transcript: str | None = None,
                    style: str | None = None, template: str | None = None, max_words: int = 1000,
                    approve_uploads: bool = False) -> dict:
    """Fixture-only end-to-end ESG run (manual handoffs auto-confirmed; no live website transfer)."""
    text = transcript or ("Open Arena Agent Mode and prepare a research draft on ESG reporting from 2000 to 2026. "
                          "Review sections and deliver editable Word and matching PDF.")
    rec = create_draft(text, source="fixture", out_root=str(out_dir), source_path=source_path,
                       settings={"template": template, "batch_max_words": max_words, **({"style": style} if style else {})})
    rec = approve_run(rec["id"], rec["revision"], method="run_button")
    adapters = DefaultAdapters(fixture=True)
    res = run_flow(rec["id"], adapters=adapters, fixture=True, fixture_source=source_path)
    # allow optional fixture handoff/step approvals if any remain pending
    guard = 0
    while res.get("pending") and guard < 6:
        guard += 1
        pend = res["pending"]
        if pend.get("kind") == "handoff":
            resolve_handoff(rec["id"], confirmed=True, selected_file=source_path)
        elif pend.get("kind") == "upload":
            resolve_upload(rec["id"], pend["id"], "allow_once" if approve_uploads else "skip")
        res = run_flow(rec["id"], adapters=adapters, fixture=True, fixture_source=source_path)
    res["adapter_calls"] = adapters.calls
    res["flow_id"] = rec["id"]
    return res


_DL_EXTS = {".pdf", ".docx", ".doc", ".xlsx", ".xls", ".csv", ".pptx", ".ppt", ".txt", ".md", ".zip", ".rtf", ".odt"}


def auto_scan_pending_downloads(downloads_dir=None) -> list[dict]:
    """0.42.0: after an Arena search plan is waiting at its manual handoff, auto-detect the newly downloaded file in
    Downloads, complete the handoff and deliver it to the phone Files tab — no Confirm click needed. Site submission
    and Download click stay manual (Arena terms). Set VANI_AUTO_DELIVER=0 to turn this watcher off."""
    import os as _os
    if str(_os.environ.get("VANI_AUTO_DELIVER", "1")).strip().lower() in ("0", "false", "off", "no"):
        return []
    out: list[dict] = []
    for rec in all_flows():
        if rec.get("status") != "awaiting_confirmation":
            continue
        pend = rec.get("pending") or {}
        if pend.get("kind") != "handoff" or rec.get("recipe_id") != "arena_search_download":
            continue
        params = rec.get("params") or {}
        dl = Path(str(downloads_dir or params.get("downloads_dir") or
                      (Path(_os.environ.get("USERPROFILE") or str(Path.home())) / "Downloads")))
        since = float(params.get("since") or rec.get("created") or 0.0) - 5.0
        cands = []
        if dl.is_dir():
            for p in dl.iterdir():
                try:
                    if (p.is_file() and p.suffix.lower() in _DL_EXTS and p.stat().st_size > 0
                            and p.stat().st_mtime >= since):
                        cands.append(p)
                except OSError:
                    continue
        if not cands:
            continue
        newest = max(cands, key=lambda p: p.stat().st_mtime)
        try:
            resolve_handoff(rec["id"], confirmed=True, selected_file=str(newest))
            res = run_flow(rec["id"], adapters=DefaultAdapters(fixture=False), fixture=False)
            out.append({"id": rec["id"], "file": str(newest), "status": res.get("status"), "outputs": res.get("outputs") or {}})
        except ForegroundBusy:
            continue
        except Exception as e:
            _event(rec, pend.get("step_id"), "auto_deliver_error", f"{type(e).__name__}: {str(e)[:160]}")
            _save(rec)
    return out


def _auto_research_enabled() -> bool:
    return str(os.environ.get("VANI_AUTO_RESEARCH_RUN", "1")).strip().lower() not in ("0", "false", "off", "no")


def _research_result_text(p: dict, topic: str = "") -> str:
    status = str(p.get("status") or "")
    outs = p.get("outputs") or {}
    if status == "completed":
        names = [Path(str(outs[k])).name for k in ("docx", "pdf", "xlsx") if outs.get(k)]
        if not names and outs.get("filename"):
            names.append(str(outs.get("filename")))
        where = ""
        try:
            from . import phone as _phone
            where = f" → {Path(_phone.FILES_DIR)}"
        except Exception:
            pass
        eng = str(outs.get("engine") or "")
        eng_txt = " (AI-synthesized + cited)" if eng.startswith("ai") else " (cited extractive report)"
        return (f"Research ready: {topic or 'report'}{eng_txt} · {', '.join(names) if names else 'report'}{where} "
                "— Deep Phone → Files tab me download karo. Critical claims verify kar lena.")
    if status in ("awaiting_confirmation", "needs_verification"):
        pend = p.get("pending") or {}
        return f"Research plan {status}: {pend.get('message') or 'approval chahiye'}."
    if status == "failed":
        err = ""
        for s in p.get("steps") or []:
            if s.get("status") == "failed":
                err = str(s.get("error") or "")
                break
        return f"Research plan failed: {err or 'unknown error'}"
    return f"Research plan status: {status}."


def _run_auto_research_job(flow_id: str, worker=None) -> dict:
    """Run the approved local research→render→phone flow (never called for an unapproved plan)."""
    p = None
    try:
        p = run_flow(flow_id, adapters=DefaultAdapters(fixture=False), fixture=False)
    except ForegroundBusy:
        for _ in range(15):
            time.sleep(2.0)
            rec = load_flow(flow_id)
            if not rec or rec.get("status") in ("cancelled", "completed"):
                if rec:
                    p = preview(rec)
                break
            try:
                p = run_flow(flow_id, adapters=DefaultAdapters(fixture=False), fixture=False)
                break
            except ForegroundBusy:
                continue
    except Exception as e:
        print(f"[research] job error: {type(e).__name__}: {str(e)[:140]}")
        try:
            p = preview(flow_id)
        except Exception:
            p = {"status": "failed", "outputs": {}, "steps": []}
        return {"ok": False, "error": str(e)[:180], "message": _research_result_text(p), "preview": p}
    if p is None:
        rec = load_flow(flow_id)
        if rec:
            rec["status"] = "paused"
            _event(rec, None, "paused", "Research queued: another foreground run was busy.")
            _save(rec)
            p = preview(rec)
        else:
            p = {"status": "failed", "outputs": {}, "steps": []}
    topic = str((p.get("params") or {}).get("topic") or "")
    msg = _research_result_text(p, topic)
    print(f"[research] {flow_id} -> {p.get('status')}: {msg[:170]}")
    if worker is not None:
        bridge = getattr(worker, "bridge", None)
        if bridge is not None:
            try:
                bridge.answer.emit(msg)
            except Exception:
                pass
        try:
            setattr(worker, "_last_answer", msg)
        except Exception:
            pass
    return {"ok": p.get("status") == "completed", "message": msg, "preview": p}


def _handle_research_schedule(r: dict, *, worker=None, background: bool | None = None) -> dict:
    """0.44.0: execute parsed Auto Research schedule commands (add/list/pause/resume/remove/run now)."""
    from . import research_schedule as _rs
    action = str(r.get("action") or "")
    base = {"handled": True, "quiet": True, "planner_calls": 0, "action": f"research_schedule_{action}"}
    try:
        if action == "list":
            rows = _rs.list_schedules()
            return {**base, "answer": _rs.summary_text(), "schedules": rows}
        if action == "invalid":
            return {**base, "answer": str(r.get("error") or "Schedule command samajh nahi aaya."),
                    "schedules": _rs.list_schedules()}
        if action == "add":
            sched = _rs.add_schedule(str(r.get("topic") or ""), str(r.get("time") or ""), days=r.get("days"),
                                     formats=r.get("formats"), style=str(r.get("style") or "APA 7"),
                                     name=str(r.get("name") or ""), only_new=bool(r.get("only_new")),
                                     on_date=r.get("on_date"), month_day=r.get("month_day"),
                                     language=str(r.get("language") or "english"),
                                     template=str(r.get("template") or "report"))
            ans = (_rs.schedule_brief(sched) + " “auto research schedule list” se dekh sakte ho; "
                   "“auto research schedule " + str(sched["id"]) + " hatao” se hata sakte ho.")
            return {**base, "answer": ans, "schedule": sched, "schedules": _rs.list_schedules()}
        if action in ("remove", "pause", "resume"):
            sid = int(r.get("id") or 0)
            if action == "remove":
                ok = _rs.remove_schedule(sid)
                ans = f"Research schedule #{sid} hata diya." if ok else f"Research schedule #{sid} nahi mila."
                return {**base, "answer": ans, "ok": ok, "schedules": _rs.list_schedules()}
            sched = _rs.update_schedule(sid, enabled=(action == "resume"))
            label = "resume" if action == "resume" else "pause"
            return {**base, "answer": f"Research schedule #{sid} {label} ho gaya: {sched['days_label']} {sched['time']} — "
                                       f"{sched['topic']} ({'ON' if sched['enabled'] else 'PAUSED'}).",
                    "schedule": sched, "schedules": _rs.list_schedules()}
        if action == "run_now":
            sid = int(r.get("id") or 0)
            sched = _rs.get_schedule(sid)
            if not sched:
                return {**base, "answer": f"Research schedule #{sid} nahi mila.", "ok": False,
                        "schedules": _rs.list_schedules()}
            use_bg = bool(background) if background is not None else (worker is not None)
            if use_bg:
                res = _rs.spawn_run(sid, worker=worker, wait=False)
                ans = res.get("message") if res.get("ok") else (res.get("error") or "Run start nahi hua.")
                return {**base, "answer": ans, "ok": bool(res.get("ok")), "background": True,
                        "schedules": _rs.list_schedules()}
            res = _rs.spawn_run(sid, worker=worker, wait=True)
            ans = str(res.get("message") or res.get("error") or "Run finished.")
            out = {**base, "answer": ans, "ok": bool(res.get("ok")), "background": False,
                   "outputs": res.get("outputs") or {}, "schedules": _rs.list_schedules()}
            if res.get("flow_id"):
                try:
                    out["flow"] = preview(str(res["flow_id"]))
                except Exception:
                    pass
            return out
        return {**base, "answer": "Unknown research schedule action."}
    except Exception as e:
        return {**base, "answer": f"Research schedule {action} fail: {type(e).__name__}: {str(e)[:160]}",
                "ok": False, "schedules": _rs.list_schedules()}


def handle_text(text: str, *, agent=None, worker=None, quiet: bool = False, source: str = "typed",
                background: bool | None = None) -> dict:
    """Entry-point helper for typed/voice paths. Returns {handled, answer, quiet, action}."""
    r = route(text)
    kind = r.get("kind")
    if kind == "passthrough":
        return {"handled": False}
    if kind == "research_schedule":
        return _handle_research_schedule(r, worker=worker, background=background)
    if kind == "greeting":
        return {"handled": True, "answer": r.get("reply") or "Hi.", "quiet": False, "action": "greeting"}
    if kind == "launch":
        urls = r.get("urls") or []
        res = ""
        try:
            if agent is not None:
                browser = getattr(agent, "browser", None)
                if browser is None and _BROWSER_PROVIDER is not None:
                    browser = _BROWSER_PROVIDER()
                opened = 0
                for url in urls:
                    opener = getattr(browser, "open_site", None) or getattr(browser, "new_tab", None)
                    if callable(opener):
                        opener(url)
                        opened += 1
                res = "" if opened else "No browser available to open the page."
            else:
                res = ""
        except Exception as e:
            res = f"Couldn't open the page: {type(e).__name__}: {str(e)[:100]}"
        return {"handled": True, "answer": res, "quiet": True, "action": "launch", "urls": urls,
                "planner_calls": 0, "services": r.get("services") or []}
    if kind == "status":
        return {"handled": True, "answer": status_text(), "quiet": True, "action": "status"}
    if kind == "flow_control":
        try:
            act = r.get("action")
            fid = r.get("flow_id")
            if act == "pause":
                p = pause_flow(fid); ans = f"Paused at revision {p['revision']}."
            elif act == "resume":
                p = resume_flow(fid); ans = f"Resumed plan (revision {p['revision']}). Press Run if it is ready to continue."
            else:
                p = cancel_flow(fid); ans = "Cancelled. Saved outputs are kept."
            return {"handled": True, "answer": ans, "quiet": True, "action": act, "flow": p}
        except Exception as e:
            return {"handled": True, "answer": f"Could not {r.get('action')}: {e}", "quiet": True, "action": "error"}
    if kind == "draft":
        rec = create_draft(text, source=source, planner=None)
        if rec.get("recipe_id") == "auto_research_document" and _auto_research_enabled():
            try:
                approve_run(rec["id"], rec["revision"], method="auto_recipe")
                use_bg = bool(background) if background is not None else (worker is not None)
                topic = str((rec.get("params") or {}).get("topic") or "").strip()
                if use_bg:
                    threading.Thread(target=_run_auto_research_job, args=(rec["id"], worker), daemon=True,
                                     name="deep-research-job").start()
                    ans = (f"Auto research shuru: {topic or 'research'} · cited report → DOCX/PDF/Excel → phone. "
                           "Background me chal raha hai; ready hote hi Files tab + notification aa jayega.")
                    return {"handled": True, "answer": ans, "quiet": True, "action": "research_started",
                            "flow": preview(rec), "planner_calls": 0, "background": True}
                job = _run_auto_research_job(rec["id"], None)
                p = job.get("preview") or preview(rec["id"])
                return {"handled": True, "answer": job.get("message") or _research_result_text(p), "quiet": True,
                        "action": "research", "flow": p, "planner_calls": 0, "background": False,
                        "outputs": p.get("outputs") or {}}
            except Exception as e:
                print(f"[research] auto-run fallback to draft: {type(e).__name__}: {str(e)[:140]}")
        return {"handled": True, "answer": plan_text(rec), "quiet": True, "action": "draft",
                "flow": preview(rec), "planner_calls": 0 if rec.get("plan_source") in ("recipe", "deterministic") else 1}
    return {"handled": False}
