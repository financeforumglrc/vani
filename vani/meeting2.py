"""Meeting & Lecture Companion 2.0: modes, system audio, speaker labels, summaries, action items and
mock interview practice — every part switchable in Settings → Features.

Modes (answer suggestions, shown on screen only, never spoken):
  meeting (default) | interview | lecture | sales | hinglish

System audio: when 'Hear computer audio too' is on, captures what your speakers play (WASAPI loopback via
soundcard) and feeds it to the companion alongside the microphone, so online classes/Zoom/Meet/Teams/YouTube
are heard even when nobody is in the room.

Speaker labels: a lightweight online voice tracker (pitch, brightness, level) labels turns as Speaker 1,
Speaker 2... so the transcript and notes say who said what. Off in Settings → Features → Speaker labels.

On stop: notes include transcript (with speaker labels), an automatic summary (AI when available, local
extractive fallback), action items and the suggested answers, saved to meetings/ and ingested into the
Second Brain. Mock interview: 'start mock interview for <role>' asks questions and scores answers.
"""
from __future__ import annotations

import json
import os
import queue
import re
import threading
import time
from pathlib import Path

import numpy as np

from . import features, meeting
from .vault import data_dir

INTERVIEW_FILE = data_dir() / "interview.json"

MODE_SYSTEM = {
    "meeting": meeting.SYSTEM,
    "interview": (
        "You are Deep, privately helping the user in a live job interview. From the transcript, write the answer the "
        "user could say right now in the first person, 2-4 short spoken sentences, specific and honest, using only "
        "what is in the transcript or general professional knowledge (never invent employers, degrees or numbers). "
        "No markdown, under 80 words. Do not mention being an AI."),
    "lecture": (
        "You are Deep, privately helping a student in a live lecture or class. From the transcript, answer the "
        "teacher's question clearly like a strong student: 2-4 short sentences with the key idea and one concrete "
        "example or formula if helpful. Under 90 words, same language as the class. No markdown."),
    "sales": (
        "You are Deep, privately helping the user in a live sales or client call. From the transcript, give the user "
        "their next talking point: a practical, specific 2-3 sentence response that moves the deal forward, handles "
        "the concern or asks the right qualifying question. Under 80 words, first person, no markdown."),
    "hinglish": (
        "You are Deep, privately helping the user in a live conversation (lecture, interview or meeting). From the "
        "transcript, give the best short answer the user could say right now in natural Hinglish (Hindi words in "
        "Latin script mixed with English) if the conversation is Hindi/Hinglish, otherwise in English. 2-4 sentences, "
        "under 80 words, first person, no markdown."),
}
_MODE_WORDS = {"interview": "interview", "lecture": "lecture", "class": "lecture", "teacher": "lecture",
               "sales": "sales", "client": "sales", "pitch": "sales", "hinglish": "hinglish", "hindi": "hinglish",
               "meeting": "meeting", "default": "meeting"}


def mode_from_text(text: str) -> str | None:
    for w, m in _MODE_WORDS.items():
        if re.search(rf"\b{w}\b", text or "", re.I):
            return m
    return None


# ---------------- system audio (WASAPI loopback) ----------------
def loopback_device():
    """The soundcard loopback microphone for the default speaker, or any loopback device."""
    try:
        import soundcard as sc
    except Exception:
        return None
    try:
        spk = sc.default_speaker()
        if spk is not None:
            m = sc.get_microphone(id=str(spk.name), include_loopback=True)
            if m is not None:
                return m
    except Exception:
        pass
    try:
        import soundcard as sc
        for m in sc.all_microphones(include_loopback=True):
            try:
                if getattr(m, "isloopback", False) or "loopback" in str(getattr(m, "name", "")).lower():
                    return m
            except Exception:
                continue
    except Exception:
        pass
    return None


def system_audio_available() -> bool:
    return loopback_device() is not None


def to_mono16k(block: np.ndarray, rate: int) -> np.ndarray:
    """Convert a float recording block (frames, channels) at `rate` to mono float32 at 16 kHz."""
    a = np.asarray(block, dtype=np.float32)
    if a.ndim > 1:
        a = a.mean(axis=1)
    a = a.reshape(-1)
    if rate and rate != meeting.RATE and len(a) > 1:
        n_out = max(1, int(round(len(a) * meeting.RATE / rate)))
        x_old = np.linspace(0.0, 1.0, num=len(a), endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
        a = np.interp(x_new, x_old, a).astype(np.float32)
    return np.clip(a, -1.0, 1.0).astype(np.float32)


class SystemAudioSource:
    """Capture what the speakers play (WASAPI loopback) and emit 16 kHz mono blocks like the mic feed."""

    def __init__(self, on_block, device=None, blocksize: int = meeting.BLOCK):
        self.on_block = on_block
        self.device = device
        self.blocksize = blocksize
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.error = ""
        self.blocks = 0

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> bool:
        dev = self.device or loopback_device()
        if dev is None:
            self.error = "no speaker loopback device was found"
            return False
        self.device = dev
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="deep-sysaudio")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.5)

    def _run(self) -> None:
        try:
            with self.device.recorder(samplerate=meeting.RATE, channels=1, blocksize=self.blocksize) as rec:
                while not self._stop.is_set():
                    data = rec.record(numframes=self.blocksize)
                    if data is None:
                        continue
                    mono = to_mono16k(data, meeting.RATE)
                    if len(mono) >= meeting.BLOCK:
                        mono = mono[:meeting.BLOCK]
                    self.blocks += 1
                    try:
                        self.on_block(mono)
                    except Exception:
                        pass
        except Exception as e:
            self.error = f"{type(e).__name__}: {str(e)[:140]}"
            print(f"[meeting2] system audio stopped: {self.error}")


# ---------------- diarization (speaker labels) ----------------
class SpeakerTracker:
    """Online lightweight speaker clustering from simple voice features (pitch, pitch strength, brightness, level)."""

    def __init__(self, max_speakers: int = 6, threshold: float = 0.42):
        self.centroids: list[np.ndarray] = []
        self.max_speakers = max(1, int(max_speakers))
        self.threshold = float(threshold)

    @staticmethod
    def features(audio: np.ndarray, rate: int = meeting.RATE) -> np.ndarray | None:
        a = np.asarray(audio, dtype=np.float32).reshape(-1)
        if len(a) < 640:
            return None
        a = a - float(a.mean())
        rms = float(np.sqrt(np.mean(a ** 2)))
        if rms < 1e-4:
            return None
        a = a / (rms + 1e-6)
        w = np.hanning(len(a))
        spec = np.abs(np.fft.rfft(a * w)) + 1e-9
        freqs = np.fft.rfftfreq(len(a), 1.0 / rate)
        centroid = float(np.sum(freqs * spec) / np.sum(spec)) / (rate / 2)  # 0..1 brightness
        zcr = float(np.mean(np.abs(np.diff(np.sign(a))) > 0))
        # pitch via autocorrelation in the 70-350 Hz voice range
        max_lag, min_lag = min(len(a) - 1, int(rate / 70)), max(2, int(rate / 350))
        ac = np.correlate(a[:min(len(a), rate)], a[:min(len(a), rate)], mode="full")[len(a[:min(len(a), rate)]) - 1:]
        lag = int(min_lag + np.argmax(ac[min_lag:max_lag])) if max_lag > min_lag else min_lag
        pitch = rate / max(1, lag)
        strength = float(ac[lag] / (ac[0] + 1e-9)) if 0 < lag < len(ac) else 0.0
        return np.array([np.log(pitch / 120.0), strength, centroid, zcr], dtype=np.float32)

    def assign(self, audio: np.ndarray, rate: int = meeting.RATE, fallback: str = "Speaker ?") -> str:
        f = self.features(audio, rate)
        if f is None:
            return fallback
        # stronger weight on pitch (speaker identity), some on voice strength, brightness and zcr
        weights = np.array([1.7, 0.6, 0.8, 0.5], dtype=np.float32)
        for i, c in enumerate(self.centroids):
            d = float(np.sqrt(np.mean(((f - c) * weights) ** 2)))
            if d <= self.threshold:
                self.centroids[i] = 0.8 * c + 0.2 * f
                return f"Speaker {i + 1}"
        if len(self.centroids) < self.max_speakers:
            self.centroids.append(f)
            return f"Speaker {len(self.centroids)}"
        # nearest existing when full
        best, bd = 0, 1e9
        for i, c in enumerate(self.centroids):
            d = float(np.sqrt(np.mean(((f - c) * weights) ** 2)))
            if d < bd:
                best, bd = i, d
        return f"Speaker {best + 1}"


# ---------------- summary + action items ----------------
_ACT_RX = re.compile(
    r"(?i)(?:^|\b)(?:action item|to-?do|i(?:'ll| will)|we(?:'ll| will)|you (?:should|need to|must|have to)|"
    r"please|need to|needs to|must|remind (?:me|us|him|her|them) to|follow up|don't forget to|remember to|"
    r"make sure (?:to|that)|deadline|due (?:by|on|date)|submit (?:the |by |before )?|send (?:me|us|the )|"
    r"schedule|book (?:a |the )?|prepare|share (?:the )?|complete (?:the )?|finish (?:the )?|"
    r"करना है|करना होगा|याद रखना|भेजना)\b")


def extract_actions(turns: list) -> list[str]:
    out: list[str] = []
    for item in turns or []:
        text = item[-1] if isinstance(item, (tuple, list)) else str(item)
        for sentence in re.split(r"(?<=[.!?।])\s+|\n+", text or ""):
            s = sentence.strip(" -•")
            if len(s) < 8 or len(s) > 220:
                continue
            if _ACT_RX.search(s) and s not in out:
                out.append(s)
            if len(out) >= 12:
                return out
    return out


def local_summary(turns: list, max_sentences: int = 6) -> str:
    """Deterministic fallback summary: the most informative lines grouped under speakers."""
    by_sp: dict[str, list[str]] = {}
    for item in turns or []:
        if isinstance(item, (tuple, list)) and len(item) >= 3:
            _, sp, text = item[0], item[1], item[2]
        elif isinstance(item, (tuple, list)):
            sp, text = "Speaker", item[-1]
        else:
            sp, text = "Speaker", str(item)
        for sentence in re.split(r"(?<=[.!?।])\s+|\n+", text or ""):
            s = sentence.strip()
            if len(s) >= 20:
                by_sp.setdefault(str(sp or "Speaker"), []).append(s)
    out = []
    for sp, sents in by_sp.items():
        # prefer sentences with names/numbers/keywords, keep order
        ranked = sorted(enumerate(sents), key=lambda iv: (-(len(iv[1]) > 40) - bool(re.search(r"\d", iv[1])), iv[0]))[:2]
        chosen = [s for _, s in sorted(ranked)]
        out.append(f"- **{sp}:** " + " ".join(chosen)[:260])
        if len(out) >= max_sentences:
            break
    return "\n".join(out) or "- (no clear content to summarize)"


# ---------------- companion 2.0 ----------------
class MeetingCompanionV2(meeting.MeetingCompanion):
    def __init__(self, *a, mode: str = "meeting", diarize: bool | None = None, summarizer=None, **kw):
        super().__init__(*a, **kw)
        self.mode = mode if mode in MODE_SYSTEM else "meeting"
        self.system = MODE_SYSTEM[self.mode]
        self.diarize = features.on("diarization") if diarize is None else bool(diarize)
        self.tracker = SpeakerTracker() if self.diarize else None
        self.summarizer = summarizer  # callable(messages, max_tokens=...) for the summary (AI); optional
        self.turns: list[tuple[float, str, str]] = []
        self._last_speaker = ""
        self.summary_text = ""
        self.actions: list[str] = []

    def _transcribe(self, audio: np.ndarray) -> None:
        try:
            text = self.transcriber(audio)
        except Exception as e:
            self._status(f"Meeting transcription failed: {str(e)[:100]}")
            return
        text = re.sub(r"\s+", " ", (text or "").strip())
        if not text:
            return
        speaker = self.tracker.assign(audio, fallback=self._last_speaker or "Speaker 1") if self.tracker else ""
        if speaker:
            self._last_speaker = speaker
        self.handle_text(text, speaker=speaker)

    def handle_text(self, text: str, speaker: str | None = None) -> None:
        sp = speaker if speaker is not None else (self._last_speaker if self.diarize and self._last_speaker else "")
        if self.diarize and not sp:
            sp = self._last_speaker or "Speaker 1"
        if sp:
            self._last_speaker = sp
        ts = time.time()
        self.turns.append((ts, sp, text))
        self.transcript.append((ts, text))
        try:
            self.on_transcript(text)
        except Exception:
            pass
        if meeting.is_question(text):
            self._maybe_answer(text)

    def _context_line(self, ts: float, text: str) -> str:
        base = f"[{meeting._stamp(ts - self.started_at)}]"
        if self.diarize:
            for tts, sp, t in reversed(self.turns):
                if t == text and abs(tts - ts) < 2.0:
                    return f"{base} {sp or 'Speaker ?'}: {text}"
        return f"{base} {text}"

    def transcript_lines(self) -> list[str]:
        if self.diarize:
            return [f"[{meeting._stamp(ts - self.started_at)}] {sp or 'Speaker ?'}: {text}" for ts, sp, text in self.turns]
        return [f"[{meeting._stamp(ts - self.started_at)}] {text}" for ts, text in self.transcript]

    def build_summary(self) -> str:
        if self.summary_text:
            return self.summary_text
        transcript = "\n".join(self.transcript_lines())
        ai = ""
        if self.summarizer is not None and len(self.transcript) >= 1:
            try:
                ai = (self.summarizer([
                    {"role": "system", "content": "Summarize this meeting/lecture transcript for the user's notes: "
                     "5-8 short bullets with the key points and decisions, then keep it factual. No mention of being "
                     "an AI."},
                    {"role": "user", "content": transcript[:8000]}], max_tokens=500) or "").strip()
            except Exception as e:
                print(f"[meeting2] summary AI failed: {str(e)[:100]}")
        if not ai:
            ai = local_summary(self.turns)
        self.summary_text = ai
        return ai

    def action_items(self) -> list[str]:
        acts = extract_actions(self.turns)
        self.actions = acts
        return acts

    def _save_notes(self) -> Path:
        self.notes_dir.mkdir(parents=True, exist_ok=True)
        path = self.notes_dir / f"meeting-{time.strftime('%Y%m%d-%H%M%S')}.md"
        stamp = time.strftime("%A %d %B %Y, %I:%M %p")
        mode = f" — {self.mode} mode" if self.mode != "meeting" else ""
        lines = [f"# Meeting / lecture notes{mode} — {stamp}", "", "## Summary", "", self.build_summary(), ""]
        acts = self.action_items()
        lines += ["## Action items", ""] + ([f"- [ ] {a}" for a in acts] or ["- (none detected)"])
        lines += ["", "## Transcript"]
        if self.diarize:
            lines += [f"- **{meeting._stamp(ts - self.started_at)}** **{sp or 'Speaker ?'}:** {text}"
                      for ts, sp, text in self.turns]
        else:
            lines += [f"- **{meeting._stamp(ts - self.started_at)}** {text}" for ts, text in self.transcript]
        if self.answers:
            lines += ["", "## Suggested answers"]
            for _, q, a in self.answers:
                lines += [f"**Question:** {q}", "", a, ""]
        path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        try:
            from . import second_brain
            second_brain.ingest_text(f"Meeting notes {path.stem}", path.read_text(encoding="utf-8"), kind="meeting",
                                     source=str(path), key=str(path))
        except Exception as e:
            print(f"[meeting2] second brain: {e}")
        return path

    def summary(self, path: Path | None = None) -> dict:
        res = super().summary(path)
        try:
            res["mode"] = self.mode
            res["actions"] = len(self.actions)
        except Exception:
            pass
        return res


# ---------------- mock interview ----------------
_DEFAULT_QS = [
    "Tell me about yourself and why you are interested in the {role} role.",
    "Walk me through a project you are proud of on {role} work: what was your part and what was the result?",
    "Describe a difficult bug or problem you faced and how you solved it step by step.",
    "How do you handle feedback, deadlines or a task you have never done before?",
    "Where do you want to grow in the next year, and what are you doing for it?",
    "Tell me about a time you disagreed with a teammate. How did you handle it?",
]


def _iv_load() -> dict:
    try:
        d = json.loads(INTERVIEW_FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict):
            return d
    except Exception:
        pass
    return {"active": False, "role": "", "questions": [], "index": 0, "answers": [], "started": 0.0}


def _iv_save(d: dict) -> None:
    INTERVIEW_FILE.parent.mkdir(parents=True, exist_ok=True)
    INTERVIEW_FILE.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


def _ai(agent, system: str, user: str, max_tokens: int = 300) -> str:
    if agent is None or getattr(agent, "backends", None) is None:
        return ""
    try:
        from . import llm_util
        if llm_util.blocked():
            return ""
        return llm_util.chat(agent, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                             max_tokens=max_tokens, temperature=0.4).strip()
    except Exception as e:
        print(f"[interview] AI failed: {str(e)[:100]}")
        return ""


def mock_start(role: str, agent=None, n: int = 5) -> str:
    if not features.on("mock_interview"):
        return "Mock interviews are off. Turn them on in Settings → Features."
    role = (role or "software engineer").strip()[:80]
    qs = []
    raw = _ai(agent, "Create concise mock interview questions. One per line, numbered, no answers, no extra text.",
              f"Role: {role}. Give exactly {n} realistic interview questions.")
    for line in raw.splitlines():
        q = re.sub(r"^\s*(?:\d+[\).:\-]|[-*•])\s*", "", line).strip()
        if len(q) > 12:
            qs.append(q)
    if not qs:
        qs = [q.format(role=role) for q in _DEFAULT_QS]
    d = {"active": True, "role": role, "questions": qs[:max(1, n)], "index": 0, "answers": [],
         "started": time.time()}
    _iv_save(d)
    return (f"Mock interview started for {role} ({len(d['questions'])} questions).\n"
            f"Question 1: {d['questions'][0]}\nAnswer with: 'my answer: <what you would say>'.")


def mock_status() -> str:
    d = _iv_load()
    if not d.get("active"):
        return "No mock interview running. Say 'start mock interview for <role>'."
    qs = d.get("questions") or []
    i = int(d.get("index", 0))
    if i >= len(qs):
        return mock_finish()[0]
    out = f"Mock interview — {d.get('role')} ({i + 1}/{len(qs)}): {qs[i]}"
    if d.get("answers"):
        a = d["answers"][-1]
        out += f"\nLast feedback ({a['score']}/10): {a['feedback']}"
    return out


def _local_score(answer: str) -> tuple[int, str]:
    words = len(answer.split())
    score = 4 + min(3, words // 25)
    tips = []
    if re.search(r"\d", answer):
        score += 1
    else:
        tips.append("add a concrete number/result")
    if re.search(r"(?i)\b(i|my|we|our)\b", answer):
        score += 1
    if re.search(r"(?i)\b(situation|problem|task|result|first|then|finally|because|so that|learned)\b", answer):
        score += 1
    else:
        tips.append("use a clear Situation → Action → Result structure")
    if words < 20:
        tips.append("say a little more (30-80 words)")
    score = max(1, min(10, score))
    fb = "Solid answer." if score >= 7 else "Good start." if score >= 5 else "Needs more detail."
    return score, fb + (" Improve: " + "; ".join(tips) + "." if tips else " Keep it this specific.")


def mock_answer(text: str, agent=None) -> str:
    if not features.on("mock_interview"):
        return "Mock interviews are off. Turn them on in Settings → Features."
    d = _iv_load()
    if not d.get("active"):
        return "No mock interview running. Say 'start mock interview for <role>'."
    qs = d.get("questions") or []
    i = int(d.get("index", 0))
    if i >= len(qs):
        return mock_finish(d)[0]
    ans = (text or "").strip()
    if len(ans) < 3:
        return "Tell me your answer after 'my answer: …'."
    feedback, score = "", 0
    if i < len(qs):
        ai = _ai(agent, "You are a friendly interview coach. Score the candidate's answer to the question from 1-10 "
                        "then give 2 short sentences of specific feedback (what worked, what to add). Format: "
                        "'SCORE: n' on the first line, then feedback.", f"Role: {d.get('role')}\nQuestion: {qs[i]}\n"
                        f"Candidate answer: {ans}", max_tokens=220)
        m = re.search(r"SCORE\s*:\s*(\d{1,2})", ai or "", re.I)
        if m:
            score = max(1, min(10, int(m.group(1))))
            feedback = re.sub(r"(?im)^\s*SCORE\s*:\s*\d{1,2}\s*", "", ai).strip()
    if not feedback:
        score, feedback = _local_score(ans)
    d.setdefault("answers", []).append({"q": qs[i] if i < len(qs) else "", "a": ans[:2000], "score": score,
                                        "feedback": feedback})
    d["index"] = i + 1
    _iv_save(d)
    if d["index"] >= len(qs):
        msg, _ = mock_finish(d)
        return f"Feedback ({score}/10): {feedback}\n\n{msg}"
    return f"Feedback ({score}/10): {feedback}\n\nQuestion {d['index'] + 1}: {qs[d['index']]}"


def mock_finish(d: dict | None = None) -> tuple[str, Path | None]:
    d = d or _iv_load()
    if not d.get("questions"):
        return "No mock interview to finish.", None
    answers = d.get("answers") or []
    d["active"] = False
    _iv_save(d)
    avg = round(sum(a["score"] for a in answers) / len(answers), 1) if answers else 0
    meeting.MEETING_DIR.mkdir(parents=True, exist_ok=True)
    path = meeting.MEETING_DIR / f"interview-{time.strftime('%Y%m%d-%H%M%S')}.md"
    lines = [f"# Mock interview — {d.get('role')}", "", f"Average score: {avg}/10 ({len(answers)}/{len(d['questions'])} answered)",
             "", "## Questions and feedback", ""]
    by_index = {i: a for i, a in enumerate(answers)}
    for i, q in enumerate(d["questions"]):
        a = by_index.get(i)
        lines += [f"**Q{i + 1}: {q}**", ""]
        if a:
            lines += [f"_Answer:_ {a['a']}", "", f"_Score:_ {a['score']}/10 — {a['feedback']}", ""]
        else:
            lines += ["_(not answered)_", ""]
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    try:
        from . import second_brain
        second_brain.ingest_text(f"Mock interview {d.get('role')}", path.read_text(encoding="utf-8"), kind="interview",
                                 source=str(path), key=str(path))
    except Exception:
        pass
    return (f"Mock interview finished: average {avg}/10 over {len(answers)} answer(s). Saved to {path}.", path)


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None) -> str:
    try:
        if action == "mock_start":
            return mock_start(arg or "software engineer", agent)
        if action == "mock_answer":
            return mock_answer(arg or "", agent)
        if action == "mock_status":
            return mock_status()
        if action == "mock_finish":
            return mock_finish()[0]
        if action == "mode":
            m = mode_from_text(arg or "")
            return f"Meeting mode '{m}' is set. Start with 'start {m} mode'." if m else \
                "Use: interview, lecture, sales, hinglish or meeting."
    except Exception as e:
        return f"Meeting 2.0 failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that meeting command."
