"""Arena guided copilot — MANUAL handoff only (0.46.0 — Tier 5).

LMArena's terms forbid automated queries/uploads/downloads, so this module never opens a browser, never submits
or uploads anything. It prepares the prompt text, copies it to the clipboard, lists the files you may attach
manually, and writes a step-by-step checklist. After you manually download the result into Downloads\\DeepPhone,
Deep's existing Auto-Deliver watcher picks it up for the phone.
"""
from __future__ import annotations

import time
from pathlib import Path

from .vault import data_dir

MAX_TOPIC = 600


def copilot_dir() -> Path:
    d = data_dir() / "arena_copilot"
    d.mkdir(parents=True, exist_ok=True)
    return d


def build_query(topic: str, files=None, want: str = "cited report with sources") -> str:
    t = " ".join(str(topic or "").split())[:MAX_TOPIC]
    if not t:
        return ""
    names = []
    for f in (files or []):
        p = Path(str(f))
        names.append(p.name if p.name else str(f))
    lines = [f"Research and answer: {t}. Provide a {want}."]
    if names:
        lines.append("Use the attached file(s): " + ", ".join(names) + ".")
    lines.append("Return a downloadable document and cite sources where applicable.")
    return "\n".join(lines)


def copy_to_clipboard(text: str) -> bool:
    """Best-effort Windows clipboard copy (never raises)."""
    try:
        import win32clipboard
        win32clipboard.OpenClipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardText(str(text), win32clipboard.CF_UNICODETEXT)
        finally:
            win32clipboard.CloseClipboard()
        return True
    except Exception:
        return False


def prepare(topic: str, files=None, copy: bool = True, copy_fn=None, write: bool = True) -> dict:
    t = " ".join(str(topic or "").split())[:MAX_TOPIC]
    if not t:
        return {"ok": False, "error": "Arena copilot ke liye topic do: 'arena copilot climate finance 2026'.", "text": ""}
    if isinstance(files, str):
        files = [x.strip() for x in files.replace(";", ",").split(",") if x.strip()]
    files = [str(x) for x in (files or []) if str(x).strip()]
    query = build_query(t, files)
    copied = False
    if copy:
        copied = bool((copy_fn or copy_to_clipboard)(query))
    steps = [
        "1. Chrome me lmarena.ai aap khud kholo (Deep koi page open/submit nahi karega).",
        "2. Arena Agent / battle mode manually select karo (jo available ho).",
        "3. Neeche wala query paste karo (clipboard me copy ho chuka hai)." if copied else "3. Neeche wala query copy karke paste karo.",
    ]
    if files:
        steps.append("4. Ye file(s) manually attach karo: " + ", ".join(files))
    else:
        steps.append("4. (Optional) koi file attach karni ho to manually choose karo.")
    steps += [
        "5. Submit manually dabao aur jawab aane par result file manually download karo.",
        "6. Downloaded file ko Downloads\\DeepPhone me rakho — Deep Auto-Deliver watcher use phone par bhej dega.",
        "7. File phone par aane par notification/Preview/Share use kar sakte ho.",
    ]
    guide_path = ""
    if write:
        try:
            guide_path = str(copilot_dir() / f"arena-guide-{time.strftime('%Y%m%d-%H%M%S')}.md")
            body = [f"# Arena guided copilot (manual) — {t}", "", "## Query (paste in Arena)", "", query, "",
                    "## Steps (manual only — no automation)", ""] + steps + ["",
                    "Arena terms: automated queries/uploads are not allowed; every click is yours."]
            Path(guide_path).write_text("\n".join(body) + "\n", encoding="utf-8")
        except Exception:
            guide_path = ""
    text = "Arena guided copilot (MANUAL only — koi auto upload/submit nahi):\n" + "\n".join(steps)
    lines = ["", "Query:", query, "", f"Checklist file: {guide_path}" if guide_path else "",
             "Clipboard: " + ("copied ✓" if copied else "copy nahi hua (query manually copy karo)")]
    return {"ok": True, "topic": t, "query": query, "copied": copied, "files": files,
            "guide_path": guide_path, "text": text + "\n".join(lines)}
