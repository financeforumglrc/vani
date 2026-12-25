"""Meeting & Lecture Companion: listens to people around you (microphone/speakerphone) and shows on screen
what you could say next — a short suggested answer for each question/prompt, plus saved transcript notes.

Transcription runs locally with Whisper; only detected question/prompt lines trigger a small AI call
(cooldown between suggestions). Answers are shown as text on the overlay and never spoken, so other people
in the room do not hear them.
"""
from __future__ import annotations

import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np

from .vault import data_dir

RATE = 16000
BLOCK = 480
MEETING_DIR = data_dir() / "meetings"

SYSTEM = (
    "You are Deep, privately assisting the user in a live meeting, interview or lecture. You see a transcript of "
    "what other people said. Suggest what the user should say or the answer they need right now. Write 2-4 short "
    "sentences in the first person as the user's ready-to-speak answer, in the same language as the conversation "
    "(English, Hindi or Hinglish). For a lecture question, answer clearly like a good student; for a meeting, be "
    "practical and specific; if the latest line is not directly a question to the user, give the most useful point "
    "or a smart question they could ask. No markdown headings or bullet symbols, under 80 words. Do not mention "
    "being an AI or that you are reading a transcript.")

_QSTART = re.compile(
    r"^\W*(?:what|why|how|when|where|who|whom|which|whose|can you|could you|would you|will you|do you|did you|"
    r"are you|is it|is there|are there|tell (?:me|us)|explain|describe|define|compare|what's|whats|how's|"
    r"can someone|could someone|any (?:idea|thoughts)|kya|kaise|kyun|kyu|kaun|kab|kahan|kaha)\b", re.I)
_HINDI_ANY = re.compile(r"\b(?:kya|kaise|kyun|kyu|kaun|kab|kahan|batao|samjhao|bataiye)\b", re.I)


def is_question(text: str) -> bool:
    t = (text or "").strip()
    if not t:
        return False
    if "?" in t or "？" in t:
        return True
    if _QSTART.search(t):
        return True
    return bool(_HINDI_ANY.search(t))


def _stamp(sec: float = 0.0) -> str:
    ss = max(0, int(sec))
    h, rem = divmod(ss, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class MeetingCompanion:
    def __init__(self, transcriber, chat, on_transcript=None, on_answer=None, on_status=None,
                 min_answer_gap: float = 6.0, notes_dir: str | Path | None = None):
        self.transcriber, self.chat = transcriber, chat
        self.on_transcript = on_transcript or (lambda text: None)
        self.on_answer = on_answer or (lambda answer, question: None)
        self.on_status = on_status or (lambda text: None)
        self.min_gap = float(min_answer_gap)
        self.notes_dir = Path(notes_dir) if notes_dir else MEETING_DIR
        self.transcript: list[tuple[float, str]] = []
        self.answers: list[tuple[float, str, str]] = []  # (time, question, answer)
        self.notes_path: Path | None = None
        self._q: queue.Queue = queue.Queue()
        self._alive = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._answering = False
        self._last_answer_at = 0.0
        self.started_at = time.time()
        self.system = SYSTEM  # Meeting Companion 2.0 answer modes replace this prompt

    @property
    def alive(self) -> bool:
        return self._alive

    def feed(self, block) -> None:
        if self._alive:
            self._q.put(np.asarray(block, dtype=np.float32).copy())

    def start(self) -> None:
        if self._alive:
            return
        self._alive = True
        self._stop.clear()
        self._q = queue.Queue()
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._run, daemon=True, name="deep-meeting")
        self._thread.start()

    def stop(self) -> dict:
        self._alive = False
        self._stop.set()
        try:
            self._q.put_nowait(None)
        except Exception:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        # let a quick answer call finish if it is nearly done
        deadline = time.time() + 3
        while self._answering and time.time() < deadline:
            time.sleep(0.05)
        if self.transcript or self.answers:
            self.notes_path = self._save_notes()
        return self.summary()

    def status_text(self) -> str:
        if not self._alive:
            return "Meeting mode is off."
        return (f"Meeting mode is on: {len(self.transcript)} line(s) heard, "
                f"{len(self.answers)} suggested answer(s).")

    def summary(self, path: Path | None = None) -> dict:
        path = path or self.notes_path
        msg = f"Heard {len(self.transcript)} line(s) and suggested {len(self.answers)} answer(s)."
        if path:
            msg += f" Notes saved to {path}."
        return {"message": msg, "path": str(path) if path else "", "transcript": len(self.transcript),
                "answers": len(self.answers)}

    # ---------- audio loop ----------
    def _run(self) -> None:
        floor = 0.004
        pre: list[np.ndarray] = []
        loud_run, talking, silent_for = 0, False, 0.0
        utter: list[np.ndarray] = []
        block_s = BLOCK / RATE
        while not self._stop.is_set():
            try:
                block = self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if block is None:
                break
            rms = float(np.sqrt(np.mean(block ** 2)))
            threshold = max(floor * 3.2, 0.007)
            loud = rms > threshold
            if not talking:
                floor = floor * 0.97 + min(rms, 0.05) * 0.03 if not loud else floor
                pre = (pre + [block])[-12:]
                loud_run = loud_run + 1 if loud else 0
                if loud_run >= 2:
                    talking, silent_for, utter = True, 0.0, list(pre)
                continue
            utter.append(block)
            silent_for = 0.0 if loud else silent_for + block_s
            if silent_for >= 0.65 or len(utter) * block_s > 15:
                talking = False
                audio = np.concatenate(utter)
                utter, pre, loud_run = [], [], 0
                if len(audio) / RATE >= 0.3:
                    self._transcribe(audio)

    def _transcribe(self, audio: np.ndarray) -> None:
        try:
            text = self.transcriber(audio)
        except Exception as e:
            self._status(f"Meeting transcription failed: {str(e)[:100]}")
            return
        text = re.sub(r"\s+", " ", (text or "").strip())
        if text:
            self.handle_text(text)

    def handle_text(self, text: str) -> None:
        self.transcript.append((time.time(), text))
        try:
            self.on_transcript(text)
        except Exception:
            pass
        if is_question(text):
            self._maybe_answer(text)

    def _maybe_answer(self, text: str) -> None:
        now = time.time()
        with self._lock:
            if self._answering or (now - self._last_answer_at < self.min_gap):
                return
            self._answering = True
            self._last_answer_at = now  # cooldown between attempts, even if the AI call fails
        threading.Thread(target=self._answer, args=(text,), daemon=True, name="deep-meeting-answer").start()

    def _context_line(self, ts: float, text: str) -> str:
        """One transcript line for the AI prompt (Meeting Companion 2.0 overrides this to add speaker labels)."""
        return f"[{_stamp(ts - self.started_at)}] {text}"

    def _answer(self, question: str) -> None:
        try:
            recent = self.transcript[-18:]
            context = "\n".join(self._context_line(ts, t) for ts, t in recent)
            messages = [{"role": "system", "content": self.system},
                        {"role": "user", "content": f"Conversation transcript:\n{context}\n\nLatest question/prompt: {question}"}]
            ans = (self.chat(messages, max_tokens=340) or "").strip()
            if ans:
                self.answers.append((time.time(), question, ans))
                self._last_answer_at = time.time()
                try:
                    self.on_answer(ans, question)
                except Exception as e:
                    self._status(f"Meeting display error: {str(e)[:80]}")
        except Exception as e:
            self._status(f"Could not prepare an answer: {str(e)[:120]}")
        finally:
            with self._lock:
                self._answering = False

    def _status(self, text: str) -> None:
        try:
            self.on_status(text)
        except Exception:
            pass

    def _save_notes(self) -> Path:
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        path = self.notes_dir / f"meeting-{time.strftime('%Y%m%d-%H%M%S')}.md"
        stamp = time.strftime("%A %d %B %Y, %I:%M %p")
        lines = [f"# Meeting / lecture notes — {stamp}", "", "## Transcript"]
        for ts, text in self.transcript:
            lines.append(f"- **{_stamp(ts - self.started_at)}** {text}")
        if self.answers:
            lines += ["", "## Suggested answers"]
            for _, q, a in self.answers:
                lines += [f"**Question:** {q}", "", a, ""]
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        return path


_ACTION_RE = re.compile(
    r"(?:^-\s*\[\s*\]|^\s*(?:action(?:\s+item)?|to-?do|task|follow[- ]?up|next\s+step)\s*[:\-]|"
    r"\b(?:action\s+item|follow[- ]?up|next\s+step|karna\s+hai|karunga|karenge|karna\s+ho(?:ga)?|bhejna\s+hai|"
    r"submit\s+by|deadline|remind\s+me|call\s+karna|email\s+karna|schedule\s+karna|assign(?:ed)?\s+to)\b)", re.I)


def extract_actions(text: str) -> list[str]:
    """Heuristic action-item extraction from meeting/lecture notes (checkbox, Action/TODO/follow-up, Hindi 'karna hai')."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not _ACTION_RE.search(line):
            continue
        if re.search(r"^\s*[-*]\s*\*\*\d\d:\d\d\*\*", line) and not re.search(r"\b(?:karna|todo|action|follow|submit|deadline|bhej|call|email)\b", line, re.I):
            continue
        clean = re.sub(r"^[-*•]\s*", "", line)
        clean = re.sub(r"^\[\s*\]\s*", "", clean)
        clean = re.sub(r"^(?:action(?:\s+item)?|to-?do|task|follow[- ]?up|next\s+step)\s*[:\-]\s*", "", clean, flags=re.I)
        clean = re.sub(r"\*\*", "", clean).strip()
        if len(clean) >= 4 and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean[:300])
    return out


def write_actions(text: str | None = None, notes_dir=None) -> dict:
    """Extract action items from given text or the latest meeting notes; write a markdown checklist file."""
    d = Path(notes_dir) if notes_dir else MEETING_DIR
    src = None
    if text is None:
        files = sorted((p for p in d.glob("meeting-*.md") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            return {"ok": False, "error": "Koi meeting notes nahi mile — pehle meeting mode chalao.", "actions": []}
        src = files[0]
        text = src.read_text(encoding="utf-8", errors="replace")
    actions = extract_actions(text)
    if not actions:
        return {"ok": False, "error": "Notes me koi action item nahi mila.", "actions": [], "source": str(src) if src else ""}
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"meeting-actions-{time.strftime('%Y%m%d-%H%M%S')}.md"
    lines = [f"# Meeting action items — {time.strftime('%Y-%m-%d %H:%M')}", ""]
    if src:
        lines.append(f"Source: {src.name}")
        lines.append("")
    lines += [f"- [ ] {a}" for a in actions]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"ok": True, "path": str(out), "actions": actions, "source": str(src) if src else ""}


_DAY_WORDS = {"somvar": 0, "somvaar": 0, "monday": 0, "mon": 0, "mangalvar": 1, "mangalvaar": 1, "tuesday": 1, "tue": 1,
              "budhvar": 2, "budhvaar": 2, "wednesday": 2, "wed": 2, "guruvar": 3, "guruvaar": 3, "brihaspativar": 3,
              "thursday": 3, "thu": 3, "shukravar": 4, "shukravaar": 4, "friday": 4, "fri": 4, "shanivar": 5, "shanivaar": 5,
              "saturday": 5, "sat": 5, "ravivar": 6, "ravivaar": 6, "sunday": 6, "sun": 6}


def parse_due(text: str, now=None) -> float:
    """0.46.0: heuristic due time from an action item ('kal subah 9 baje', 'by friday', 'shaam 6 baje') → epoch.
    Default: next day 09:00 local; always returns a future epoch."""
    from datetime import datetime, timedelta, time as dtime
    now = now or datetime.now()
    low = str(text or "").lower()
    days_ahead = 1  # default: tomorrow
    if re.search(r"\b(aaj|today|abhi|tonight)\b", low):
        days_ahead = 0
    elif re.search(r"\b(parso|parson|day after)\b", low):
        days_ahead = 2
    elif re.search(r"\b(kal|tomorrow|tmrw)\b", low):
        days_ahead = 1
    wd = next((v for k, v in _DAY_WORDS.items() if re.search(r"\b" + re.escape(k) + r"\b", low)), None)
    hour, minute = 9, 0
    tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|baje|bje)\b", low)
    if not tm:
        tm = re.search(r"\b(?:at|by|se\s+pehle)\s+(\d{1,2})(?::(\d{2}))?\b", low)
    if tm:
        hour = int(tm.group(1))
        minute = int(tm.group(2) or 0)
        ap = (tm.group(3) or "").lower()
        if ap == "pm" and hour < 12:
            hour += 12
        elif ap == "am" and hour == 12:
            hour = 0
        elif re.search(r"\b(shaam|sham|evening|raat|night)\b", low) and hour < 12:
            hour += 12
    hour = max(0, min(23, hour))
    minute = max(0, min(59, minute))
    base_date = now.date()
    if wd is not None:
        ahead = (wd - base_date.weekday()) % 7
        if ahead == 0 and now.time() >= dtime(hour, minute):
            ahead = 7
        target = base_date + timedelta(days=ahead)
    else:
        target = base_date + timedelta(days=days_ahead)
    dt = datetime.combine(target, dtime(hour, minute))
    if dt <= now:
        dt += timedelta(days=1)
    return dt.timestamp()


def actions_to_reminders(text: str | None = None, notes_dir=None, add_fn=None, now=None) -> dict:
    """0.46.0: turn extracted action items into real Deep reminders (watchers store). add_fn(text, due_epoch) injectable."""
    if add_fn is None:
        def add_fn(rem_text, due_epoch):
            from . import watchers
            return watchers.add_reminder(rem_text, due_epoch)
    res = write_actions(text, notes_dir=notes_dir)
    if not res.get("ok"):
        return {"ok": False, "error": res.get("error") or "actions nahi mile", "reminders": []}
    created = []
    # 0.49.0: when a caller supplies `now` (tests / replay), the "future due" floor must use that clock too —
    # otherwise actions due earlier today than the wall clock get bumped to wall-clock + 60s (time-of-day flaky test).
    base_ts = now.timestamp() if hasattr(now, "timestamp") else time.time()
    for i, action in enumerate(res["actions"]):
        due = parse_due(action, now=now)
        if due < base_ts:
            due = base_ts + 60
        rem = f"Meeting action: {action[:300]}"
        try:
            item = add_fn(rem, due)
            created.append({"action": action, "due": due, "reminder": item})
        except Exception as e:
            return {"ok": False, "error": f"reminder set fail: {type(e).__name__}: {str(e)[:100]}",
                    "actions": res["actions"], "reminders": created, "path": res["path"]}
    return {"ok": True, "actions": res["actions"], "reminders": created, "path": res["path"]}


def open_latest() -> str:
    if not MEETING_DIR.exists():
        return "There are no meeting notes yet. Say 'start meeting mode' during a meeting or lecture."
    files = sorted((p for p in MEETING_DIR.glob("meeting-*.md") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "There are no meeting notes yet. Say 'start meeting mode' during a meeting or lecture."
    try:
        os.startfile(str(files[0]))  # type: ignore[attr-defined]
        return f"Opened {files[0].name}."
    except Exception as e:
        return f"The latest meeting notes are at {files[0]}, but I couldn't open them: {str(e)[:100]}"
