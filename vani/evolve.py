"""0.52.0 Self-improving memory for Deep.

Problems fixed:
  * Old tasks bled into every new task: Agent.history was shared forever and the last two command/answer pairs were
    prepended to every request; Second Brain retrieved live-ingested task docs for any overlapping words; Pinecone
    job recall fired on loose similarity. Now history is injected only for follow-ups / recent pairs, task docs are
    hidden from automatic retrieval unless the user asks about the past ("last time", "pichhle"), and job recall
    needs a high similarity unless the past is asked for.
  * Self-improvement:
      - lessons from mistakes: failed jobs (failed steps, error text) are stored and recalled for similar commands
        only — "[lessons from earlier mistakes — do not repeat these]". Repeated failures bump `seen`; a later
        success after a lesson was recalled credits `helped`.
      - frequently asked things: every command is counted (normalized). After 3+ asks with 2+ wins a question keeps
        its last verified answer and an action keeps the tools that worked; both appear as a compact hint.
      - backfill from the existing task history once (deep.db tasks table) + prune/forget helpers.

Local-only store: %LOCALAPPDATA%/Vani/evolve.json (bounded, atomic). Nothing leaves the PC here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from .vault import data_dir

FILE = data_dir() / "evolve.json"
_LOCK = threading.RLock()
_MAX_LESSONS = 80
_MAX_FREQUENT = 80
_MAX_COMMANDS = 200
_LESSON_TTL_S = 90 * 86400
_QUESTION_START = re.compile(
    r"^(what|why|how|who|when|where|which|whose|is|are|was|were|do|does|did|can|could|should|would|will|"
    r"tell me|kya|kaise|kyun|kyon|kaun|kab|kahan|konsa|kitna|kitne|batao)\b", re.I)
_FAIL_RE = re.compile(r"\b(could ?n[o']t|couldn't|failed|unable|not able|did ?n[o']t work|error|not clicked|"
                      r"not done|nahi hua|fail ho gaya)\b", re.I)
_FOLLOWUP = re.compile(
    r"\b(it|its|that|this|those|these|them|same|again|also|too|more|another|second|third|first|last|previous|"
    r"earlier|continue|keep going|phir|fir|usi|usme|usmein|usko|use|woh|vahi|wahi|aur|bhi|pichhla|pichhle|pehle|"
    r"aage|wahi karo|repeat)\b", re.I)
_PAST_ASK = re.compile(
    r"\b(last time|earlier|before|previously|past|history|old tasks?|previous tasks?|pichhle|pichhla|pehle kya|"
    r"fir se|phir se|dobara|wapas|same as last|what did you do|what have you done|purane tasks?|purani task)\b", re.I)
_STOP = {"the", "and", "for", "you", "are", "was", "were", "with", "that", "this", "from", "have", "has", "had", "not",
         "but", "can", "could", "will", "would", "should", "please", "deep", "vani", "hey", "karo", "kar", "karoo",
         "kardo", "do", "kya", "hai", "ho", "ko", "se", "ka", "ki", "ke", "mera", "meri", "mujhe", "aur", "bhi",
         "ek", "na", "toh", "to", "phir", "fir", "mein", "me", "par", "tha", "thi", "hain", "kaise", "karo", "now",
         "just", "then", "also", "ok", "okay"}


# ---------------- store helpers ----------------
def _load() -> dict:
    try:
        raw = json.loads(FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return {}
        raw.setdefault("lessons", [])
        raw.setdefault("frequent", [])
        raw.setdefault("commands", [])
        return raw
    except (OSError, ValueError):
        return {"lessons": [], "frequent": [], "commands": []}


def _save(d: dict) -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError:
        pass


def _clean_command(command: str) -> str:
    c = str(command or "").split("\n(spoken:")[0].strip()
    return " ".join(c.split())[:500]


def _norm(text: str) -> str:
    s = re.sub(r"[^\w\s\u0900-\u097F]", " ", str(text or "").lower())
    return " ".join(s.split())[:240]


def _tokens(text: str) -> set:
    out = set()
    for w in re.findall(r"[\w\u0900-\u097F]{3,}", str(text or "").lower()):
        if w not in _STOP:
            out.add(w)
    return out


def _sim(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    return 0.6 * (inter / min(len(a), len(b))) + 0.4 * (inter / len(a | b))


def _is_question(cmd: str) -> bool:
    c = str(cmd or "").strip()
    return c.endswith("?") or bool(_QUESTION_START.match(c.lower()))


def is_followup(text: str) -> bool:
    return bool(_FOLLOWUP.search(str(text or "")))


def asks_past(query: str) -> bool:
    return bool(_PAST_ASK.search(str(query or "")))


# ---------------- recording ----------------
def _lesson_text(task: str, failed: list, site: str, answer: str) -> str:
    t = " ".join(str(task or "").split())[:90]
    where = f" on {site}" if site else ""
    if failed:
        return (f"Doing '{t}'{where}, this did not work: {str(failed[0])[:120]}. Don't repeat that step — "
                f"use a different route/selector and verify before claiming done.")
    why = " ".join(str(answer or "").split())[:130] or "it failed"
    return f"Doing '{t}'{where} ended badly: {why}. Check the preconditions and try a different way."


def _record_into(d: dict, cmd: str, answer: str, outcome: str, failed: list, tools: list, site: str,
                 ts: float, wins_if_good: bool = True) -> None:
    norm = _norm(cmd)
    if not norm or len(norm) < 4:
        return
    oc = str(outcome or "").lower()
    bad = oc in ("failed", "error") or bool(failed) or bool(_FAIL_RE.search(str(answer or "")))
    if oc == "blocked":
        return
    good = (not bad) and oc not in ("stopped", "blocked")
    failed = [str(f).strip()[:160] for f in (failed or []) if str(f).strip()][:5]
    tools = [str(t).strip()[:40] for t in (tools or []) if str(t).strip()][:12]
    # frequent commands
    items = d.setdefault("frequent", [])
    item = next((x for x in items if x.get("key") == norm), None)
    if item is None:
        item = {"key": norm, "display": cmd[:120], "count": 0, "wins": 0,
                "kind": "question" if _is_question(cmd) else "action", "answer": "", "tools": [],
                "first": ts, "last": ts}
        items.append(item)
    item["count"] = int(item.get("count", 0)) + 1
    item["last"] = ts
    if good and wins_if_good:
        item["wins"] = int(item.get("wins", 0)) + 1
        if item.get("kind") == "question" and answer and len(str(answer).strip()) >= 3:
            item["answer"] = str(answer).strip()[:500]
        if tools:
            item["tools"] = tools
    # lessons from mistakes
    if bad:
        sig = hashlib.sha1(f"{norm}|{_norm(' '.join(failed))[:90]}".encode("utf-8", "replace")).hexdigest()[:16]
        lessons = d.setdefault("lessons", [])
        ex = next((x for x in lessons if x.get("sig") == sig), None)
        if ex is None:
            lessons.append({"sig": sig, "task": cmd[:160], "site": str(site or "")[:80], "tools": tools,
                            "failed": failed, "text": _lesson_text(cmd, failed, site, answer)[:320],
                            "hits": 1, "seen": 1, "helped": 0, "created": ts, "last": ts})
        else:
            ex["seen"] = int(ex.get("seen", 0)) + 1
            ex["last"] = ts
            if failed:
                ex["failed"] = failed
                ex["text"] = _lesson_text(cmd, failed, site, answer)[:320]
            if tools:
                ex["tools"] = tools
    # bounded
    if len(items) > _MAX_FREQUENT:
        items.sort(key=lambda x: (x.get("count", 0), x.get("last", 0)), reverse=True)
        d["frequent"] = items[:_MAX_FREQUENT]
    lessons = d.get("lessons", [])
    if len(lessons) > _MAX_LESSONS:
        lessons.sort(key=lambda x: (int(x.get("hits", 0)) + int(x.get("helped", 0)), x.get("last", 0)), reverse=True)
        d["lessons"] = lessons[:_MAX_LESSONS]


def record_job(command: str, answer: str = "", outcome: str = "", failed: list | None = None,
               tools: list | None = None, site: str = "") -> None:
    """Learn from one finished job: count the command, keep verified answers of frequent questions, remember
    what failed for similar tasks (lessons), and credit a lesson that was recalled before this success."""
    cmd = _clean_command(command)
    if not cmd:
        return
    now = time.time()
    failed = list(failed or [])
    tools = list(tools or [])
    with _LOCK:
        d = _load()
        cmds = d.setdefault("commands", [])
        oc = str(outcome or "").lower()
        bad = oc in ("failed", "error") or bool(failed)
        cmds.append({"c": cmd[:160], "ts": now, "ok": not bad})
        if len(cmds) > _MAX_COMMANDS:
            del cmds[:-_MAX_COMMANDS]
        if not bad and oc not in ("stopped", "blocked"):
            toks = _tokens(cmd)
            for x in d.get("lessons", []):
                used = float(x.get("last_used") or 0.0)
                if used and now - used <= 3600 and not x.get("_credited"):
                    if _sim(toks, _tokens(str(x.get("task", "")) + " " + " ".join(x.get("failed", [])))) >= 0.4:
                        x["helped"] = int(x.get("helped", 0)) + 1
                        x["_credited"] = True
                if x.get("_credited") and used and now - used > 3600:
                    x.pop("_credited", None)
        _record_into(d, cmd, answer, outcome, failed, tools, site, now)
        _save(d)


# ---------------- recall ----------------
def recall_lessons(command: str, site: str = "", limit: int = 2) -> list[dict]:
    """Lessons relevant to this command (token similarity; same-site bonus). Marks them used for helped-credit."""
    cmd = _clean_command(command)
    toks = _tokens(cmd)
    if not toks:
        return []
    now = time.time()
    d = _load()
    site_l = str(site or "").lower()
    scored = []
    for x in d.get("lessons", []):
        if now - float(x.get("last") or x.get("created") or now) > _LESSON_TTL_S:
            continue
        lt = _tokens(str(x.get("task", "")) + " " + " ".join(x.get("failed", [])) + " " + " ".join(x.get("tools", [])))
        sim = _sim(toks, lt)
        bonus = 0.25 if (site_l and site_l in str(x.get("site", "")).lower()) else 0.0
        if sim >= 0.45 or (bonus and sim >= 0.3):
            scored.append((sim + bonus, x))
    scored.sort(key=lambda t: (-t[0], -int(t[1].get("hits", 0)), -float(t[1].get("last", 0))))
    out = [x for _, x in scored[:max(1, limit)]]
    if out:
        with _LOCK:
            d2 = _load()
            sigs = {x.get("sig") for x in out}
            for y in d2.get("lessons", []):
                if y.get("sig") in sigs:
                    y["hits"] = int(y.get("hits", 0)) + 1
                    y["last_used"] = now
            _save(d2)
    return out


def lessons_hint(command: str, site: str = "", limit: int = 2) -> str:
    lessons = recall_lessons(command, site=site, limit=limit)
    if not lessons:
        return ""
    lines = ["[lessons from earlier mistakes — do not repeat these]"]
    for x in lessons:
        lines.append("- " + str(x.get("text") or "")[:260])
    return "\n".join(lines)


def _frequent_item(d: dict, command: str):
    norm = _norm(_clean_command(command))
    if not norm:
        return None
    return next((x for x in d.get("frequent", []) if x.get("key") == norm), None)


def frequent_hint(command: str) -> str:
    """For a command asked 3+ times (2+ good runs): previous verified answer / tools that worked."""
    d = _load()
    item = _frequent_item(d, command)
    if not item or int(item.get("count", 0)) < 3 or int(item.get("wins", 0)) < 2:
        return ""
    when = time.strftime("%d %b", time.localtime(float(item.get("last") or time.time())))
    head = f"[frequent request — asked {int(item.get('count', 0))} times, last verified {when}]"
    if item.get("kind") == "question" and item.get("answer"):
        return (head + "\n- Earlier verified answer: " + str(item["answer"])[:400]
                + " — reuse it if it is still true, otherwise correct it.")
    if item.get("tools"):
        return (head + "\n- Steps that worked before: " + " → ".join(item["tools"])[:300]
                + " — reuse them if they fit this task.")
    return ""


def learned_hint(command: str, site: str = "") -> str:
    parts = [p for p in (lessons_hint(command, site=site), frequent_hint(command)) if p]
    return "\n".join(parts)


# ---------------- history window (old tasks must not bleed into fresh tasks) ----------------
HISTORY_TTL_S = 300        # recent pair (5 min): conversational continuation
HISTORY_FOLLOWUP_S = 1800  # follow-up / "it, that, again, phir se" (30 min)


def history_messages(history: list | None, command: str, max_pairs: int = 1) -> list[dict]:
    """Earlier task pairs that are safe to send with this command:
    - follow-up commands ('it', 'that', 'again', 'phir', 'pichhla'…) may see the last pair for up to 30 minutes;
    - other commands only see it when the pair is at most 5 minutes old;
    - old pairs (or entries without a timestamp) are never sent to the model.
    Returned entries are stripped to {role, content} for the chat API."""
    pairs: list[list[dict]] = []
    cur: list[dict] = []
    for m in (history or []):
        if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
            continue
        if not isinstance(m.get("content"), str):
            continue
        if m["role"] == "user":
            if cur:
                pairs.append(cur)
            cur = [m]
        else:
            if cur:
                cur.append(m)
                pairs.append(cur)
                cur = []
    if cur:
        pairs.append(cur)
    if not pairs:
        return []
    last = pairs[-1]
    stamps = [float(m.get("ts") or 0.0) for m in last if m.get("ts")]
    ts = max(stamps) if stamps else 0.0
    age = time.time() - ts if ts else float("inf")
    follow = is_followup(command) or asks_past(command)
    if follow and (not ts or age <= HISTORY_FOLLOWUP_S):
        chosen = pairs[-max(1, int(max_pairs)):]  # legacy entries (no timestamp) count as "earlier context" for follow-ups
    elif ts and age <= HISTORY_TTL_S:
        chosen = pairs[-max(1, int(max_pairs)):]
    else:
        return []
    out: list[dict] = []
    for pr in chosen:
        for m in pr:
            out.append({"role": m["role"], "content": m["content"]})
    return out


# ---------------- forgetting / hygiene ----------------
def forget_tasks() -> int:
    """Remove live-ingested 'task' documents from the Second Brain (+ caches). Other documents stay."""
    n = 0
    try:
        from . import second_brain
        n = second_brain.purge_kind("task")
    except Exception as e:
        print(f"[evolve] forget tasks: {e}")
    try:
        from . import vector_memory
        vector_memory._search_cache.clear()
    except Exception:
        pass
    with _LOCK:
        d = _load()
        d["commands"] = []
        _save(d)
    return n


def forget_lessons() -> int:
    with _LOCK:
        d = _load()
        n = len(d.get("lessons", []))
        d["lessons"] = []
        _save(d)
    return n


def forget_frequent() -> int:
    with _LOCK:
        d = _load()
        n = len(d.get("frequent", []))
        d["frequent"] = []
        d["commands"] = []
        _save(d)
    return n


def clean() -> dict:
    """Prune stale entries: lessons unused for 90 days with <=1 hit and no helped credit; frequent commands seen
    once and older than 30 days; trim lists to their caps."""
    now = time.time()
    with _LOCK:
        d = _load()
        ls = [x for x in d.get("lessons", [])
              if not (now - float(x.get("last") or x.get("created") or now) > _LESSON_TTL_S
                      and int(x.get("hits", 0)) <= 1 and int(x.get("helped", 0)) == 0)]
        ls.sort(key=lambda x: (int(x.get("hits", 0)) + int(x.get("helped", 0)), x.get("last", 0)), reverse=True)
        ls = ls[:_MAX_LESSONS]
        fq = [x for x in d.get("frequent", [])
              if not (int(x.get("count", 0)) < 2 and now - float(x.get("last") or now) > 30 * 86400)]
        fq.sort(key=lambda x: (int(x.get("count", 0)), x.get("last", 0)), reverse=True)
        fq = fq[:_MAX_FREQUENT]
        removed_l = len(d.get("lessons", [])) - len(ls)
        removed_f = len(d.get("frequent", [])) - len(fq)
        d["lessons"], d["frequent"] = ls, fq
        d["commands"] = (d.get("commands") or [])[-_MAX_COMMANDS:]
        _save(d)
    return {"lessons_removed": removed_l, "frequent_removed": removed_f}


def backfill_from_tasks(db_path=None, force: bool = False) -> int:
    """Seed frequent commands + failure lessons from the existing deep.db tasks table once."""
    d = _load()
    if d.get("backfilled") and not force:
        return 0
    try:
        if db_path is None:
            from . import dashboard
            db_path = dashboard.DB
        p = Path(db_path)
        if not p.exists():
            return 0
        import sqlite3
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True)
        try:
            cols = {r[1] for r in con.execute("pragma table_info(tasks)")}
            want = [c for c in ("ts_epoch", "command", "status", "answer", "error", "tools") if c in cols]
            if "command" not in want:
                return 0
            rows = con.execute(f"SELECT {', '.join(want)} FROM tasks ORDER BY ts_epoch").fetchall()
        finally:
            con.close()
    except Exception as e:
        print(f"[evolve] backfill: {e}")
        return 0
    n = 0
    with _LOCK:
        d = _load()
        for row in rows:
            rec = dict(zip(want, row))
            cmd = _clean_command(rec.get("command") or "")
            if not cmd:
                continue
            status = str(rec.get("status") or "").lower()
            answer = str(rec.get("answer") or "")
            err = str(rec.get("error") or "").strip()
            bad = status in ("failed", "error", "timeout") or bool(err) or bool(_FAIL_RE.search(answer))
            if status in ("stopped", "blocked"):
                continue
            failed = []
            if bad:
                why = err or answer[:140]
                if why:
                    failed = [why[:160]]
            tools = []
            try:
                arr = json.loads(rec.get("tools") or "[]")
                if isinstance(arr, list):
                    tools = [str(t.get("name") if isinstance(t, dict) else t)[:40] for t in arr][:8]
            except Exception:
                pass
            ts = float(rec.get("ts_epoch") or time.time())
            _record_into(d, cmd, answer, "failed" if bad else "done", failed, tools, "", ts,
                         wins_if_good=(status == "done" or not status))
            n += 1
        d["backfilled"] = time.strftime("%Y-%m-%d %H:%M:%S")
        _save(d)
    return n


def startup() -> int:
    """Called once at app start: prune + backfill from task history (cheap, local)."""
    clean()
    return backfill_from_tasks()


# ---------------- views / actions ----------------
def _freq_public(x: dict) -> dict:
    return {"command": x.get("display", ""), "count": int(x.get("count", 0)), "wins": int(x.get("wins", 0)),
            "kind": x.get("kind", ""), "last": float(x.get("last") or 0), "answer": str(x.get("answer", ""))[:240],
            "tools": list(x.get("tools", []) or [])[:8]}


def _lesson_public(x: dict) -> dict:
    return {"task": x.get("task", ""), "text": x.get("text", ""), "hits": int(x.get("hits", 0)),
            "seen": int(x.get("seen", 0)), "helped": int(x.get("helped", 0)), "last": float(x.get("last") or 0)}


def snapshot() -> dict:
    d = _load()
    task_docs = 0
    try:
        from . import second_brain
        task_docs = second_brain.count_kind("task")
    except Exception:
        pass
    fq = sorted(d.get("frequent", []), key=lambda x: (-int(x.get("count", 0)), -float(x.get("last", 0))))
    ls = sorted(d.get("lessons", []), key=lambda x: (-(int(x.get("hits", 0)) + int(x.get("helped", 0))), -float(x.get("last", 0))))
    return {"lessons": len(ls), "frequent": len(fq), "commands": len(d.get("commands", [])),
            "task_docs": task_docs, "backfilled": d.get("backfilled", ""),
            "top_frequent": [_freq_public(x) for x in fq[:8]],
            "top_lessons": [_lesson_public(x) for x in ls[:8]]}


def stats_line() -> str:
    d = _load()
    return f"lessons={len(d.get('lessons', []))} frequent={len(d.get('frequent', []))}"


def frequent_text(limit: int = 10) -> str:
    d = _load()
    fq = [x for x in d.get("frequent", []) if int(x.get("count", 0)) >= 2]
    fq.sort(key=lambda x: (-int(x.get("count", 0)), -float(x.get("last", 0))))
    if not fq:
        fq = sorted(d.get("frequent", []), key=lambda x: (-int(x.get("count", 0)), -float(x.get("last", 0))))[:5]
        if not fq:
            return "Abhi tak koi command record nahi hua. Kuch kaam karo — main count karke frequently asked cheezein yaad rakhta hoon."
        return "Sabse recent commands (abhi koi 2+ baar repeat nahi hua):\n" + "\n".join(
            f"- {x.get('display', '')[:90]} (1x)" for x in fq)
    lines = []
    for x in fq[:limit]:
        extra = ""
        if x.get("kind") == "question" and x.get("answer"):
            extra = f" → last answer: {str(x['answer'])[:90]}"
        elif x.get("tools"):
            extra = f" → steps: {' → '.join(x['tools'][:5])}"
        lines.append(f"- {x.get('display', '')[:90]} — {x.get('count', 0)}x ({x.get('wins', 0)} done){extra}")
    return f"Frequently asked / repeated ({len(fq)}):\n" + "\n".join(lines)


def lessons_text(limit: int = 10) -> str:
    d = _load()
    ls = sorted(d.get("lessons", []), key=lambda x: (-(int(x.get("hits", 0)) + int(x.get("helped", 0))), -float(x.get("last", 0))))
    if not ls:
        return "Abhi koi mistake record nahi hui — jab koi task fail hota hai to main uska lesson yaad rakhta hoon taaki dobara na dohrayun."
    lines = [f"- {str(x.get('text', ''))[:230]} (seen {x.get('seen', 1)}x, hits {x.get('hits', 0)}, helped {x.get('helped', 0)})"
             for x in ls[:limit]]
    return f"Lessons from mistakes ({len(ls)}) — inhe dobara nahi dohraunga:\n" + "\n".join(lines)


def report_text() -> str:
    s = snapshot()
    out = [f"Memory & learning: {s['frequent']} frequent commands · {s['lessons']} mistake lessons · "
           f"{s['task_docs']} purane task docs Second Brain me."]
    if s["top_frequent"]:
        out.append("Frequent: " + "; ".join(f"{x['command'][:40]} ({x['count']}x)" for x in s["top_frequent"][:5]))
    if s["top_lessons"]:
        out.append("Lessons: " + "; ".join(str(x["text"])[:90] for x in s["top_lessons"][:3]))
    out.append("Purane task docs fresh commands me inject nahi hote (sirf 'last time/pichhle' poochhne par). "
               "Boolo 'forget old task memory' to delete them.")
    return "\n".join(out)


def run_action(action: str, arg: str | None = None) -> dict:
    a = str(action or "report").strip().lower()
    try:
        if a in ("report", "status", "snapshot"):
            return {"ok": True, "action": a, "message": report_text(), "evolve": snapshot()}
        if a == "frequent":
            return {"ok": True, "action": a, "message": frequent_text(), "evolve": snapshot()}
        if a == "lessons":
            return {"ok": True, "action": a, "message": lessons_text(), "evolve": snapshot()}
        if a in ("forget_tasks", "forget_task_memory", "clear_tasks"):
            n = forget_tasks()
            return {"ok": True, "action": a, "removed": n,
                    "message": f"Purani task memory delete kar di ({n} task docs Second Brain se). Baki memories (vault, documents) safe hain — naye tasks ab fresh context se chalenge.",
                    "evolve": snapshot()}
        if a in ("forget_lessons", "clear_lessons"):
            n = forget_lessons()
            return {"ok": True, "action": a, "removed": n,
                    "message": f"Mistake lessons clear kar diye ({n}). Ab se naye lessons banna shuru honge.",
                    "evolve": snapshot()}
        if a in ("forget_frequent", "clear_frequent"):
            n = forget_frequent()
            return {"ok": True, "action": a, "removed": n,
                    "message": f"Frequent commands / learning clear kar di ({n}).", "evolve": snapshot()}
        if a in ("forget_all", "clear_all"):
            n1 = forget_tasks()
            n2 = forget_lessons()
            n3 = forget_frequent()
            return {"ok": True, "action": a, "removed": n1 + n2 + n3,
                    "message": f"Self-learning memory reset: {n1} task docs, {n2} lessons, {n3} frequent entries removed. Aapki saved memories (vault/Second Brain docs) safe hain.",
                    "evolve": snapshot()}
        if a == "clean":
            res = clean()
            return {"ok": True, "action": a, "removed": res,
                    "message": f"Clean done: {res.get('lessons_removed', 0)} purane lessons, {res.get('frequent_removed', 0)} purane frequent entries remove hue.",
                    "evolve": snapshot()}
        return {"ok": False, "action": a, "error": f"Unknown evolve action: {a}", "evolve": snapshot()}
    except Exception as e:
        return {"ok": False, "action": a, "error": f"{type(e).__name__}: {str(e)[:160]}", "evolve": snapshot()}
