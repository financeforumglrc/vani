"""Action safety review + local action journal (0.21.0, Skydive-style guardian).

Before a risky step, rules classify the proposed tool call:

- low    — reading, opening, navigating, ordinary clicks/typing
- medium — keyboard input / terminal commands / Save / Close
- high   — send, submit, post, publish, pay, buy, order, delete, overwrite, apply, book, transfer, withdraw,
           irreversible tool flags, and risky terminal commands

`VANI_SAFETY_REVIEW` controls confirmations:
- `smart` (default): high-risk actions need the user's explicit confirmation
- `strict`: medium-risk actions need confirmation too
- `off`: no confirmations (journal still records high-risk decisions)

Every medium/high check and every denial is appended to a small local JSONL journal
(%LOCALAPPDATA%\\Vani\\safety_journal.jsonl) with metadata only — never typed text, page content or keys.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from .vault import data_dir

JOURNAL = data_dir() / "safety_journal.jsonl"
_LOCK = threading.RLock()
MAX_ROWS = 2000

_HIGH = re.compile(r"(?i)\b(send|submit|post|publish|pay|payment|buy|purchase|checkout|order|book|delete|remove|"
                   r"erase|wipe|overwrite|transfer|withdraw|bid|place order|confirm|deactivate|unsubscribe|format|"
                   r"reset|grant|install|uninstall|share|apply now|apply)\b")
_RISKY_TERMINAL = re.compile(r"(?i)(\brm\s+-|\brmdir\b|\bdel\s+|remove-item|format\s+[a-z]:|diskpart|shutdown|"
                             r"restart-computer|stop-computer|reg\s+delete|git\s+(?:push|reset\s+--hard|clean\s+-)|"
                             r"taskkill|stop-process|drop\s+(?:table|database)|>\s*/dev/sd|"
                             r"curl\b.*\|\s*(?:sh|bash)|invoke-expression|\biex\b)")
_RISKY_TOOLS = {"pay", "purchase", "send_message", "send_email", "delete_file", "submit_form", "transfer_money",
                "checkout", "place_order"}
_KEY_TOOLS = {"press_key", "app_key", "hotkey", "key_press", "app_press_key", "press_hotkey"}
_TYPE_TOOLS = {"type_text", "app_type", "type", "app_type_text"}
_TERMINAL_TOOLS = {"terminal_run", "terminal", "run_command", "run_program"}


def mode(value: str | None = None) -> str:
    """Effective safety review mode: smart (default), strict or off."""
    v = str(value if value is not None else (os.environ.get("VANI_SAFETY_REVIEW") or "smart")).strip().lower()
    return v if v in ("smart", "strict", "off") else "smart"


def _safe_label(tool: str, args: dict) -> str:
    if tool in _TYPE_TOOLS:
        return f"typing {len(str(args.get('text') or ''))} chars"
    if tool in _TERMINAL_TOOLS:
        cmd = str(args.get("command") or args.get("cmd") or "")
        m = _RISKY_TERMINAL.search(cmd)
        return ("terminal command (" + m.group(0)[:28].strip() + "…)") if m else "terminal command"
    for key in ("label", "text", "target", "name", "title", "description", "action", "url"):
        v = str(args.get(key) or "").strip()
        if v:
            return " ".join(v.split())[:120]
    return ""


def classify(tool: str, args: dict | None = None) -> dict:
    """Classify one proposed tool call. Never stores/echoes full typed text or commands."""
    a = args if isinstance(args, dict) else {}
    tool = str(tool or "").strip().lower()
    raw = " ".join(str(a.get(k) or "") for k in ("label", "target", "name", "title", "description", "action", "url"))
    risk, reason, category = "low", "read or reversible step", "general"
    if tool in _RISKY_TOOLS or bool(a.get("irreversible")):
        risk, reason, category = "high", "irreversible action", "irreversible"
    elif _HIGH.search(raw):
        risk, reason, category = "high", "send / submit / pay / delete / overwrite wording", "irreversible"
    elif tool in _TERMINAL_TOOLS:
        cmd = str(a.get("command") or a.get("cmd") or "")
        if _RISKY_TERMINAL.search(cmd) or _HIGH.search(cmd):
            risk, reason, category = "high", "risky terminal command", "terminal"
        else:
            risk, reason, category = "medium", "runs a terminal command", "terminal"
    elif tool in _KEY_TOOLS:
        risk, reason, category = "medium", "keyboard input", "input"
    elif tool in _TYPE_TOOLS:
        risk, reason, category = "medium", "typing text", "input"
    return {"risk": risk, "irreversible": risk == "high", "reason": reason, "label": _safe_label(tool, a),
            "category": category, "tool": tool[:40]}


def journal(entry: dict) -> None:
    """Append one metadata-only row to the local action journal (best effort)."""
    try:
        rec = {"ts": round(float(entry.get("ts") or time.time()), 3), "tool": str(entry.get("tool") or "")[:40],
               "risk": str(entry.get("risk") or "low")[:8], "decision": str(entry.get("decision") or "allow")[:8],
               "asked": bool(entry.get("asked")), "mode": str(entry.get("mode") or mode())[:8],
               "reason": str(entry.get("reason") or "")[:120], "category": str(entry.get("category") or "")[:24],
               "label": str(entry.get("label") or "")[:120]}
        line = json.dumps(rec, ensure_ascii=False)
        with _LOCK:
            JOURNAL.parent.mkdir(parents=True, exist_ok=True)
            with JOURNAL.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            if JOURNAL.stat().st_size > 512 * 1024:  # trim to the newest ~MAX_ROWS/2 rows
                rows = JOURNAL.read_text(encoding="utf-8", errors="replace").splitlines()[-MAX_ROWS // 2:]
                JOURNAL.write_text("\n".join(rows) + "\n", encoding="utf-8")
    except OSError:
        pass


def recent(limit: int = 20) -> list[dict]:
    """Newest-first journal rows (metadata only)."""
    try:
        if not JOURNAL.exists():
            return []
        lines = JOURNAL.read_text(encoding="utf-8", errors="replace").splitlines()
        out: list[dict] = []
        for ln in reversed(lines[-max(1, min(200, int(limit))):]):
            try:
                row = json.loads(ln)
                if isinstance(row, dict):
                    out.append(row)
            except Exception:
                continue
        return out
    except OSError:
        return []


def summary(limit: int = 8) -> dict:
    rows = recent(100)
    denied = sum(1 for r in rows if r.get("decision") == "deny")
    return {"mode": mode(), "recent": rows[:max(1, min(50, int(limit)))], "denied_recent": denied,
            "total_recent": len(rows)}


def review(tool: str, args: dict | None = None, confirm=None, mode_override: str | None = None) -> dict:
    """Review a proposed action and ask the user when required.

    Returns {decision: 'allow'|'deny', risk, reason, label, asked, mode, tool, irreversible, category}.
    With no confirm callable a high-risk action is denied (fail closed)."""
    m = mode(mode_override)
    info = classify(tool, args)
    decision, asked = "allow", False
    if m != "off":
        need = info["risk"] == "high" or (m == "strict" and info["risk"] == "medium")
        if need:
            asked = True
            if callable(confirm):
                question = f"Deep wants to do a {info['risk']}-risk action: {info['reason']} — {info['label'] or info['tool']}. Allow?"
                try:
                    ok = bool(confirm(question))
                except Exception:
                    ok = False
                decision = "allow" if ok else "deny"
            else:
                decision = "deny"
    out = {**info, "decision": decision, "asked": asked, "mode": m}
    if info["risk"] != "low" or decision == "deny":
        journal(out)
    return out


def reset_for_tests() -> None:
    try:
        if JOURNAL.exists():
            JOURNAL.unlink()
    except OSError:
        pass
