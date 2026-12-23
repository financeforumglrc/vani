"""Trust Center: safe-site rules, a full action audit log, replay and the emergency pause.

Rules (Settings / commands) are per website or per desktop app:
  block_all      never operate there automatically
  never_submit   never click send/buy/pay/apply/delete or press Enter-submit there
  never_autofill do not fill forms from My Profile there
Banking/payment sites default to never_submit.

Every agent tool call is logged in %LOCALAPPDATA%\\Vani\\trust_audit.db (action, site/app, what, ok,
irreversible flag, screenshot path for irreversible actions). 'show audit' / 'replay audit' lists it.
The pause switch (Settings → Features or 'pause deep' / Ctrl stop) stops new agent tasks immediately.
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import features
from .vault import data_dir

FILE = data_dir() / "trust.json"
AUDIT = data_dir() / "trust_audit.db"
AUDIT_SHOTS = data_dir() / "audit"
PAUSED_FILE = data_dir() / "PAUSED"

DEFAULT_RULES = (
    {"id": "builtin-banks", "kind": "site", "builtin": True,
     "match": "(bank|netbanking|internet-banking|ibanking|sbi|hdfc|icbc|icici|axisbank|kotak|paytm|phonepe|gpay|"
              "googlepay|upi|paypal|razorpay|stripe|adyen|wise\\.com|westernunion|westernunion)",
     "action": "never_submit", "note": "banking and payment sites: never submit/buy/pay/apply automatically"},
)
ACTIONS = ("block_all", "never_submit", "never_autofill")
_SUBMIT_WORDS = re.compile(r"(?i)\b(send|submit|buy|pay|order|book|apply|post|publish|delete|remove|confirm|purchase|"
                           r"checkout|transfer|withdraw|donate|subscribe|register|sign ?up)\b")
_DANGER_CMD = re.compile(
    r"(?i)(rm\s+-[a-z]*r[a-z]*f|rm\s+-[a-z]*f[a-z]*r|format\s+[a-z]:|del\s+/[sfq].*\b[a-z]:\\|"
    r"remove-item\b.*-recurse.*-force.*[a-z]:\\|shutdown\s+/[sr]|cipher\s+/w|diskpart|bcdedit|"
    r"reg\s+delete\s+hklm|drop\s+(database|table|schema)|truncate\s+table|git\s+push\s+.*(?:--force|--mirror|\s-f\b)|"
    r"git\s+reset\s+--hard\s+origin|git\s+clean\s+-[a-z]*f|kubectl\s+delete|terraform\s+(destroy|apply)|"
    r"mkfs\.|dd\s+if=|>\s*/dev/sd|curl\b[^|]*\|\s*(?:ba)?sh|wget\b[^|]*\|\s*(?:ba)?sh|:\(\)\s*\{)")
_SECRET_ARG = re.compile(r"(?i)(key|token|password|secret|otp|card|cvv|pin)")


# ---------------- storage ----------------
def _load() -> dict:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("rules"), list):
            return data
    except Exception:
        pass
    return {"rules": []}


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def list_rules() -> list[dict]:
    user = _load().get("rules", [])
    return [dict(r) for r in DEFAULT_RULES] + [dict(r) for r in user]


def add_rule(kind: str, match: str, action: str) -> dict:
    kind = (kind or "site").strip().lower()
    action = (action or "").strip().lower()
    match = (match or "").strip()
    if kind not in ("site", "app"):
        raise ValueError("Rule kind must be 'site' or 'app'.")
    if action not in ACTIONS:
        raise ValueError("Rule action must be block_all, never_submit or never_autofill.")
    if not match or len(match) > 120:
        raise ValueError("Give a site (e.g. bank.example.com) or app name (e.g. Zerodha) to match.")
    data = _load()
    rule = {"id": f"r{int(time.time() * 1000) % 10**10}", "kind": kind, "match": match,
            "action": action, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "note": ""}
    data["rules"] = [r for r in data["rules"] if not (r.get("kind") == kind and r.get("match") == match
                                                      and r.get("action") == action)]
    data["rules"].append(rule)
    _save(data)
    return rule


def remove_rule(ident: str) -> bool:
    ident = (ident or "").strip().lower()
    data = _load()
    keep = [r for r in data["rules"] if ident not in (r.get("id", "").lower(), r.get("match", "").lower())]
    changed = len(keep) != len(data["rules"])
    data["rules"] = keep
    _save(data)
    return changed


def _norm_site(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        host = urlsplit(raw).hostname or raw
    except Exception:
        host = raw
    return host.lower().removeprefix("www.")


def _match_rule(rule: dict, target: str, kind: str) -> bool:
    if rule.get("kind") != kind or rule.get("builtin"):
        return False
    pat = (rule.get("match") or "").lower()
    t = (target or "").lower()
    if not pat or not t:
        return False
    if any(c in pat for c in "*?["):
        if fnmatch.fnmatch(t, pat):
            return True
        try:  # also allow an explicit regex in the rule
            return bool(re.search(pat, t))
        except re.error:
            return False
    return pat in t


def check(url: str = "", app: str = "", action: str = "operate", irreversible: bool = False,
          env=None) -> dict:
    """Is this action allowed? action: operate|submit|autofill|terminal. Returns {allowed, reason}."""
    get = env if callable(env) else (env or os.environ).get
    if not features.on("trust_center", env=get):
        return {"allowed": True, "reason": ""}
    site = _norm_site(url) if url else ""
    rules = list(DEFAULT_RULES) + _load().get("rules", [])
    for r in rules:
        hit = False
        if r.get("kind") == "site" and site:
            hit = bool(re.search(r["match"], site)) if r.get("builtin") else _match_rule(r, site, "site")
        elif r.get("kind") == "app" and app:
            hit = _match_rule(r, app, "app")
        if hit:
            act = r.get("action")
            if act == "block_all":
                return {"allowed": False, "reason": f"Trust Center rule '{r.get('id')}' blocks all actions on {site or app}."}
            if act == "never_submit" and (action == "submit" or irreversible):
                return {"allowed": False,
                        "reason": f"Trust Center rule '{r.get('id')}' never submits on {site or app}. Ask the user to finish this step."}
            if act == "never_autofill" and action == "autofill":
                return {"allowed": False, "reason": f"Trust Center rule '{r.get('id')}' never autofills on {site or app}."}
    return {"allowed": True, "reason": ""}


def dangerous_command(cmd: str) -> bool:
    return bool(_DANGER_CMD.search(cmd or ""))


# ---------------- pause switch ----------------
def paused(env=None) -> bool:
    get = env if callable(env) else (env or os.environ).get
    if str(get("VANI_PAUSED") or "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    return PAUSED_FILE.exists()


def pause(reason: str = "") -> None:
    try:
        PAUSED_FILE.parent.mkdir(parents=True, exist_ok=True)
        PAUSED_FILE.write_text(json.dumps({"ts": time.time(), "reason": reason[:200]}), encoding="utf-8")
    except OSError:
        pass


def resume() -> None:
    try:
        PAUSED_FILE.unlink()
    except OSError:
        pass


# ---------------- audit log ----------------
def _connect() -> sqlite3.Connection:
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(AUDIT), timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, ts_epoch REAL, "
                "action TEXT, target TEXT, detail TEXT, ok INTEGER, irreversible INTEGER, blocked INTEGER, screenshot TEXT)")
    return con


def _redact(args: dict) -> str:
    out = {}
    for k, v in (args or {}).items():
        if _SECRET_ARG.search(str(k)) or k in ("text",):
            out[k] = "(hidden)" if k != "text" else "(text %d chars)" % len(str(v or ""))
        else:
            out[k] = v
    try:
        s = json.dumps(out, ensure_ascii=False)
    except Exception:
        s = str(out)
    return s[:300]


def audit(action: str, target: str = "", detail: str = "", ok: bool = True, irreversible: bool = False,
          blocked: bool = False, screenshot: str = "") -> int | None:
    if not features.on("trust_center"):
        return None
    try:
        now = time.time()
        con = _connect()
        try:
            cur = con.execute("INSERT INTO audit(ts,ts_epoch,action,target,detail,ok,irreversible,blocked,screenshot) "
                              "VALUES(?,?,?,?,?,?,?,?,?)",
                              (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), now, str(action)[:80],
                               str(target)[:300], str(detail)[:300], 1 if ok else 0, 1 if irreversible else 0,
                               1 if blocked else 0, str(screenshot or "")[:400]))
            con.commit()
            return int(cur.lastrowid)
        finally:
            con.close()
    except Exception as e:
        print(f"[trust] audit failed: {e}")
        return None


def snapshot_irreversible() -> str:
    """Save a screenshot for an irreversible audit entry (best effort; needs a real desktop)."""
    try:
        from . import vision
        img = vision.grab_screen()
        AUDIT_SHOTS.mkdir(parents=True, exist_ok=True)
        path = AUDIT_SHOTS / f"audit-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000}.png"
        img.save(path)
        return str(path)
    except Exception:
        return ""


def recent_audit(limit: int = 50, since: float | None = None) -> list[dict]:
    try:
        con = _connect()
        try:
            if since is not None:
                rows = con.execute("SELECT id,ts,ts_epoch,action,target,detail,ok,irreversible,blocked,screenshot FROM audit "
                                   "WHERE ts_epoch>=? ORDER BY ts_epoch DESC, id DESC LIMIT ?", (since, limit)).fetchall()
            else:
                rows = con.execute("SELECT id,ts,ts_epoch,action,target,detail,ok,irreversible,blocked,screenshot FROM audit "
                                   "ORDER BY ts_epoch DESC, id DESC LIMIT ?", (limit,)).fetchall()
        finally:
            con.close()
    except Exception:
        return []
    keys = ("id", "ts", "ts_epoch", "action", "target", "detail", "ok", "irreversible", "blocked", "screenshot")
    out = []
    for r in rows:
        d = dict(zip(keys, r))
        for b in ("ok", "irreversible", "blocked"):
            d[b] = bool(d[b])
        out.append(d)
    return out


def audit_text(limit: int = 20) -> str:
    rows = recent_audit(limit)
    if not rows:
        return "The Trust Center audit log is empty."
    lines = [f"Last {len(rows)} action(s):"]
    for r in rows:
        flag = " BLOCKED" if r["blocked"] else ("" if r["ok"] else " FAILED")
        shot = f" [shot: {Path(r['screenshot']).name}]" if r["screenshot"] else ""
        lines.append(f"- {r['ts']} {r['action']} {r['target'][:70]}{flag}{shot}" + (f" · {r['detail'][:90]}" if r["detail"] else ""))
    return "\n".join(lines)


def export_audit_html(path: str | Path | None = None) -> Path:
    out = Path(path) if path else data_dir() / "audit.html"
    rows = recent_audit(300)
    import html as _h
    body = "".join(
        f"<tr class='{'bad' if r['blocked'] or not r['ok'] else 'ok'}'><td>{_h.escape(r['ts'])}</td>"
        f"<td>{_h.escape(r['action'])}</td><td>{_h.escape(r['target'])}</td><td>{_h.escape(r['detail'])}</td>"
        f"<td>{'blocked' if r['blocked'] else ('ok' if r['ok'] else 'failed')}</td>"
        f"<td>{'yes' if r['irreversible'] else ''}</td>"
        f"<td>{_h.escape(Path(r['screenshot']).name) if r['screenshot'] else ''}</td></tr>" for r in rows) or \
        "<tr><td colspan='7'>No actions recorded yet.</td></tr>"
    doc = ("<!doctype html><html><head><meta charset='utf-8'><title>Deep Trust Center — Audit</title><style>"
           "body{font:14px Segoe UI,sans-serif;background:#0b1220;color:#e5e7eb;padding:24px}"
           "table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid #22304d;text-align:left;font-size:13px}"
           "th{color:#9fb0c9}.bad{color:#fca5a5}.ok{color:#86efac}</style></head><body>"
           f"<h1>Action audit</h1><p>Generated {time.strftime('%d %b %Y %H:%M:%S')} · {len(rows)} entries</p>"
           f"<table><tr><th>Time</th><th>Tool</th><th>Site / app</th><th>Detail</th><th>Result</th><th>Irreversible</th>"
           f"<th>Screenshot</th></tr>{body}</table></body></html>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(doc, encoding="utf-8")
    return out


# ---------------- text commands ----------------
def _rule_from_text(spec: str) -> tuple[str, str, str]:
    """'never submit on bank.example.com' / 'block app Zerodha' / 'never autofill on example.com'."""
    s = (spec or "").strip()
    m = re.fullmatch(r"(?:never\s+)?(submit|autofill|fill|operate|block)(?:\s+(?:forms?|on|in))?\s+(.+)", s, re.I)
    if m:
        verb, where = m.group(1).lower(), m.group(2).strip()
        action = {"submit": "never_submit", "autofill": "never_autofill", "fill": "never_autofill",
                  "block": "block_all", "operate": "block_all"}[verb]
        kind = "app" if re.search(r"(?i)\b(app|application)\b", where) else "site"
        match = re.sub(r"(?i)^(?:the\s+)?(?:site|website|app|application)\s+", "", where).strip(" '\"")
        return kind, match, action
    return "site", s, "never_submit"


def _run_rule(action: str, a: str | None, b: str | None) -> str:
    if action == "rules":
        rules = list_rules()
        lines = ["Trust Center rules:"]
        for r in rules:
            lines.append(f"- [{r.get('id')}] {r.get('action')} {'site' if r.get('kind') == 'site' else 'app'} "
                         f"'{r.get('match')}'{' (built-in)' if r.get('builtin') else ''}")
        lines.append("Add: 'never submit on example.com' or 'block app Zerodha'.")
        return "\n".join(lines)
    if action == "add":
        r = add_rule("site", a or "", b or "never_submit")
        return f"Trust rule saved: {r['action']} on {r['kind']} '{r['match']}'."
    if action == "remove":
        return f"Removed trust rule '{a}'." if remove_rule(a or "") else f"No custom rule matched '{a}'."
    return "I don't know that trust command."


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    if not features.on("trust_center"):
        return "Trust Center is off. Turn it on in Settings → Features."
    try:
        if action == "add_text":
            kind, match, act = _rule_from_text(arg or "")
            r = add_rule(kind, match, act)
            return f"Trust rule saved: {r['action']} on {r['kind']} '{r['match']}'."
        if action == "rules":
            return _run_rule("rules", None, None)
        if action == "add":
            r = add_rule(arg or "site", extra or "", "never_submit")
            return f"Trust rule saved: {r['action']} on {r['kind']} '{r['match']}'."
        if action == "remove":
            return _run_rule("remove", arg, None)
        if action == "audit":
            return audit_text(int(arg) if str(arg or "").isdigit() else 20)
        if action == "replay":
            out = export_audit_html()
            return f"Audit replay saved to {out} ({len(recent_audit(300))} actions)."
        if action == "pause":
            pause("asked to pause")
            return "Paused. New AI tasks will wait until you say 'resume deep' (or turn Pause off in Settings)."
        if action == "resume":
            resume()
            return "Resumed. Deep can take new AI tasks again."
        if action == "status":
            return ("Trust Center: " + ("PAUSED" if paused() else "active") + f", {len(list_rules())} rule(s), "
                    f"{len(recent_audit(1))} recent action(s) in the audit log.")
    except Exception as e:
        return f"Trust Center failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that trust command."
