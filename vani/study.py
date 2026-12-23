"""Study mode: notes, flashcards, quizzes, simple explanations and topic finding from the current page or a
YouTube lecture (captions when available, page text otherwise).

One structured model call produces each artifact; topic finding on a transcript is done locally (no tokens).
Generated notes and cards are saved in %LOCALAPPDATA%\\Vani\\notes.
"""
from __future__ import annotations

import csv
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import llm_util
from .vault import data_dir

NOTES_DIR = data_dir() / "notes"
MAX_CONTEXT = 12000
_LANG = ("Reply in the same language as the source. If the source mixes Hindi and English (Hinglish), use clear "
         "Hinglish with technical terms in English. Be accurate and do not invent facts that are not in the source.")

_YT_JS = r"""(() => (async () => {
  try {
    let pr = window.ytInitialPlayerResponse;
    if (!pr && window.ytplayer && window.ytplayer.config && window.ytplayer.config.args) {
      try { pr = JSON.parse(window.ytplayer.config.args.player_response); } catch (e) {}
    }
    const tracks = (pr && pr.captions && pr.captions.playerCaptionsTracklistRenderer &&
      pr.captions.playerCaptionsTracklistRenderer.captionTracks) || [];
    if (!tracks.length) return JSON.stringify({segments: []});
    const track = tracks.find(t => (t.languageCode || '').toLowerCase().startsWith('en')) || tracks[0];
    const sep = track.baseUrl.includes('?') ? '&' : '?';
    const res = await fetch(track.baseUrl + sep + 'fmt=json3');
    const data = await res.json();
    const segs = (data.events || []).map(e => ({
      t: Math.floor((e.tStartMs || 0) / 1000),
      text: (e.segs || []).map(s => s.utf8 || '').join('').replace(/\s+/g, ' ').trim()
    })).filter(x => x.text);
    return JSON.stringify({segments: segs});
  } catch (e) { return JSON.stringify({segments: [], error: String(e)}); }
})())"""


# ---------------- source extraction ----------------
def _is_youtube(url: str) -> bool:
    try:
        u = urlsplit(url or "")
        host = (u.hostname or "").lower()
        return (host.endswith("youtube.com") and u.path == "/watch") or host == "youtu.be"
    except Exception:
        return False


def _eval_async(browser, tab_id: int, expression: str):
    r = browser._call_raw("cdp", tabId=tab_id, method="Runtime.evaluate",
                          params={"expression": expression, "returnByValue": True, "awaitPromise": True})
    if "exceptionDetails" in r:
        raise RuntimeError("the page blocked the transcript script")
    return r.get("result", {}).get("value")


def _youtube_transcript(browser, tab_id: int) -> list[dict]:
    """Caption segments [{t, text}] from the YouTube page, or [] when there are no captions."""
    try:
        raw = _eval_async(browser, tab_id, _YT_JS)
        data = json.loads(raw or "{}")
    except Exception as e:
        print(f"[study] transcript unavailable: {type(e).__name__}: {str(e)[:100]}")
        return []
    segs = []
    for s in data.get("segments", [])[:4000]:
        try:
            text = re.sub(r"\s+", " ", str(s.get("text", ""))).strip()
            if text:
                segs.append({"t": max(0, int(s.get("t", 0))), "text": text})
        except Exception:
            continue
    return segs


def extract_source(browser) -> dict:
    """Current tab as {title, url, text, segments, transcript(bool)}. Raises RuntimeError when nothing is readable."""
    info = None
    tab_id = None
    if hasattr(browser, "_call_raw") and hasattr(browser, "link"):
        # Use the thread-aware tab lookup when available: it follows the tab this task is working in, even if
        # the user clicks another tab while Deep reads.
        info = browser._call("tabs") if hasattr(browser, "_call") else browser._call_raw("tabs")
        tab = next((t for t in info.get("tabs", []) if t.get("id") == info.get("active")), None)
        if tab is None:
            raise RuntimeError("no active Chrome tab")
        tab_id, url, title = tab.get("id"), tab.get("url", "") or "", tab.get("title", "") or ""
    else:
        page = browser._active()
        url, title = page.url or "", page.title() or ""
    if not url.startswith(("http://", "https://")):
        raise RuntimeError("open a webpage or YouTube lecture first")
    segments: list[dict] = []
    if tab_id is not None and _is_youtube(url):
        segments = _youtube_transcript(browser, tab_id)
    try:
        text = browser.read_page() or ""
    except Exception:
        text = ""
    if segments:
        text = " ".join(s["text"] for s in segments)
    if not text.strip():
        raise RuntimeError("this page has no readable text")
    if not title:
        title = "Study notes"
    return {"title": title[:160], "url": url, "text": text, "segments": segments, "transcript": bool(segments)}


def _clip(text: str) -> str:
    text = text or ""
    if len(text) <= MAX_CONTEXT:
        return text
    head, tail = MAX_CONTEXT * 2 // 3, MAX_CONTEXT // 3 - 80
    return text[:head] + "\n...(middle truncated)...\n" + text[-tail:]


def _context(src: dict) -> str:
    kind = "YouTube lecture transcript" if src.get("transcript") else "web page text"
    return f"Title: {src['title']}\nURL: {src['url']}\nSource type: {kind}\n\n{_clip(src['text'])}"


# ---------------- local search (no model call) ----------------
_STOP = {"the", "a", "an", "is", "are", "was", "were", "in", "on", "of", "to", "and", "or", "for", "about", "what",
         "where", "when", "how", "why", "which", "does", "do", "did", "this", "that", "it", "me", "tell", "find",
         "part", "video", "lecture", "page", "notes", "with", "from", "at", "by", "as", "be", "has", "have"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{2,}", (text or "").lower()) if w not in _STOP}


def format_stamp(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def find_moments(segments: list[dict], query: str, limit: int = 3) -> list[dict]:
    """Best matching transcript segments by local keyword overlap (zero tokens)."""
    words = _tokens(query)
    if not words or not segments:
        return []
    q = re.sub(r"\s+", " ", query.lower()).strip()
    scored = []
    for i, seg in enumerate(segments):
        text = str(seg.get("text", ""))
        st = _tokens(text)
        overlap = len(words & st)
        if not overlap:
            continue
        score = 2.0 * overlap / len(words) + 0.2 * overlap
        if q and q in text.lower():
            score += 1.5
        scored.append((score, i, seg))
    scored.sort(key=lambda x: (-x[0], x[1]))
    out, last_i = [], -10
    for score, i, seg in scored:
        if i - last_i <= 1 and out:  # merge neighbours to avoid three near-identical moments
            out[-1]["text"] = (out[-1]["text"] + " " + seg["text"])[:420]
            last_i = i
            continue
        out.append({"t": int(seg.get("t", 0)), "stamp": format_stamp(int(seg.get("t", 0))),
                    "text": re.sub(r"\s+", " ", str(seg.get("text", ""))).strip()[:420]})
        last_i = i
        if len(out) >= limit:
            break
    return out


def find_in_text(text: str, query: str, limit: int = 3) -> list[str]:
    words = _tokens(query)
    if not words:
        return []
    parts = [p.strip() for p in re.split(r"(?<=[.!?।])\s+|\n+", text or "") if len(p.strip()) > 20]
    scored = []
    for p in parts:
        overlap = len(words & _tokens(p))
        if overlap:
            scored.append((overlap / len(words), p))
    scored.sort(reverse=True)
    return [p[:320] for _, p in scored[:limit]]


# ---------------- saving ----------------
def _slug(title: str, fallback: str = "study") -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (title or "").lower()).strip("-")[:42]
    return s or fallback


def _unique_path(title: str, suffix: str, ext: str) -> Path:
    NOTES_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = f"{_slug(title)}-{suffix}-{stamp}"
    p, n = NOTES_DIR / f"{base}.{ext}", 2
    while p.exists():
        p = NOTES_DIR / f"{base}-{n}.{ext}"
        n += 1
    return p


def save_markdown(title: str, body: str, suffix: str = "notes") -> Path:
    p = _unique_path(title, suffix, "md")
    p.write_text(body.rstrip() + "\n", encoding="utf-8")
    return p


def save_flashcards_csv(title: str, cards: list[tuple[str, str]]) -> Path:
    p = _unique_path(title, "flashcards", "csv")
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Front", "Back"])
        for front, back in cards:
            w.writerow([front, back])
    return p


def open_latest() -> str:
    if not NOTES_DIR.exists():
        return "There are no study notes yet. Open a page or lecture and say: make notes from this page."
    files = sorted((p for p in NOTES_DIR.iterdir() if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        return "There are no study notes yet. Open a page or lecture and say: make notes from this page."
    path = files[0]
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
        return f"Opened {path.name}."
    except Exception as e:
        return f"The latest study file is {path}, but I couldn't open it: {str(e)[:100]}"


# ---------------- prompts / generation ----------------
def _notes_prompt(src: dict) -> list[dict]:
    sys = ("You are Deep's study assistant. Create clear, well-structured study notes in Markdown from the source. "
           "Use this shape: # title, short Overview, Key Concepts (bullets), Important Facts / Formulas, Examples, "
           "Exam-style Questions (with brief answers), and a 5-point Recap. Use headings and bullets, no fluff. "
           + _LANG)
    return [{"role": "system", "content": sys}, {"role": "user", "content": _context(src)}]


def _quiz_prompt(src: dict) -> list[dict]:
    sys = ("You write a short multiple-choice quiz from the source. Return ONLY a JSON array of 5 objects: "
           '{"question": "...", "options": ["...", "...", "...", "..."], "answer": 0, "explanation": "..."} '
           "where answer is the 0-based index of the correct option. Questions must be answerable from the source. "
           + _LANG)
    return [{"role": "system", "content": sys}, {"role": "user", "content": _context(src)}]


def _flash_prompt(src: dict) -> list[dict]:
    sys = ("You write concise flashcards from the source. Return ONLY a JSON array of 8-12 objects: "
           '{"front": "question or term", "back": "short answer or definition"}. One idea per card. ' + _LANG)
    return [{"role": "system", "content": sys}, {"role": "user", "content": _context(src)}]


def _explain_prompt(src: dict) -> list[dict]:
    sys = ("Explain the main ideas of the source simply, as if teaching a curious 12-year-old, with one everyday "
           "analogy and a short example. Keep it under 220 words. " + _LANG)
    return [{"role": "system", "content": sys}, {"role": "user", "content": _context(src)}]


def _parse_quiz(text: str) -> list[dict]:
    data = llm_util.json_from(text)
    if isinstance(data, dict):
        data = data.get("questions") or data.get("quiz") or []
    if not isinstance(data, list):
        raise ValueError("the quiz was not a list")
    out = []
    for q in data:
        if not isinstance(q, dict):
            continue
        ques = str(q.get("question", "")).strip()
        opts = q.get("options")
        if not ques or not isinstance(opts, list) or len(opts) < 2:
            continue
        opts = [str(o).strip() for o in opts][:6]
        try:
            ans = int(q.get("answer", 0))
        except Exception:
            ans = 0
        if not (0 <= ans < len(opts)):
            continue
        out.append({"question": ques, "options": opts, "answer": ans, "explanation": str(q.get("explanation", "")).strip()})
    if not out:
        raise ValueError("no valid questions were produced")
    return out


def _parse_cards(text: str) -> list[tuple[str, str]]:
    data = llm_util.json_from(text)
    if isinstance(data, dict):
        data = data.get("cards") or data.get("flashcards") or []
    if not isinstance(data, list):
        raise ValueError("flashcards were not a list")
    cards = []
    for c in data:
        if isinstance(c, dict):
            front, back = str(c.get("front", "")).strip(), str(c.get("back", "")).strip()
            if front and back:
                cards.append((front[:300], back[:600]))
        elif isinstance(c, (list, tuple)) and len(c) >= 2 and str(c[0]).strip() and str(c[1]).strip():
            cards.append((str(c[0]).strip()[:300], str(c[1]).strip()[:600]))
    if not cards:
        raise ValueError("no valid flashcards were produced")
    return cards[:20]


def render_quiz_md(title: str, url: str, quiz: list[dict]) -> str:
    lines = [f"# Quiz: {title}", f"Source: {url}", ""]
    for i, q in enumerate(quiz, 1):
        lines.append(f"**{i}. {q['question']}**")
        for j, o in enumerate(q["options"]):
            lines.append(f"- {'ABCDEF'[j]}. {o}")
        lines.append("")
    lines += ["---", "## Answer key", ""]
    for i, q in enumerate(quiz, 1):
        letter = "ABCDEF"[q["answer"]]
        exp = f" — {q['explanation']}" if q["explanation"] else ""
        lines.append(f"{i}. **{letter}** {q['options'][q['answer']]}{exp}")
    return "\n".join(lines)


# ---------------- main entry ----------------
def run(action: str, data, agent) -> str:
    if action == "open_latest":
        return open_latest()
    why = llm_util.blocked()
    if why:
        return f"I didn't run this because {why}."
    try:
        src = extract_source(agent.browser)
    except Exception as e:
        return f"I couldn't read this page or lecture: {str(e)[:160]}"
    title, url = src["title"], src["url"]
    try:
        if action == "find":
            query = str(data or "").strip()
            if not query:
                return "Tell me what topic to find, for example: find the part about normalization."
            if src["segments"]:
                hits = find_moments(src["segments"], query)
                if not hits:
                    return f"I couldn't find anything about '{query}' in this lecture's transcript."
                base = url.split("&t=")[0].split("?t=")[0]
                lines = []
                for h in hits:
                    link = base + ("&" if "?" in base else "?") + f"t={h['t']}s"
                    lines.append(f"At {h['stamp']} ({link}): {h['text']}")
                return f"Found {len(hits)} moment(s) about '{query}':\n" + "\n".join(lines)
            hits = find_in_text(src["text"], query)
            if not hits:
                return f"I couldn't find anything about '{query}' on this page."
            return (f"Closest parts on this page (no video transcript available):\n- " + "\n- ".join(hits))
        if action == "notes":
            out = llm_util.chat(agent, _notes_prompt(src), max_tokens=1800, temperature=0.3)
            body = f"# {title}\n\nSource: {url}\n\n{out}"
            path = save_markdown(title, body, "notes")
            preview = out[:900] + ("…" if len(out) > 900 else "")
            return f"Study notes ready. Saved to {path}\n\n{preview}"
        if action == "quiz":
            raw = llm_util.chat(agent, _quiz_prompt(src), max_tokens=1500, temperature=0.3)
            quiz = _parse_quiz(raw)
            path = save_markdown(title, render_quiz_md(title, url, quiz), "quiz")
            questions = "\n".join(f"{i}. {q['question']}" for i, q in enumerate(quiz, 1))
            return f"Quiz ready ({len(quiz)} questions). Answers are at the end of the saved file.\n{questions}\nSaved to {path}"
        if action == "flashcards":
            raw = llm_util.chat(agent, _flash_prompt(src), max_tokens=1500, temperature=0.3)
            cards = _parse_cards(raw)
            path = save_flashcards_csv(title, cards)
            preview = "\n".join(f"- {f} → {b}" for f, b in cards[:5])
            return f"Made {len(cards)} flashcards. Saved to {path}\n{preview}"
        if action == "explain":
            out = llm_util.chat(agent, _explain_prompt(src), max_tokens=900, temperature=0.3)
            path = save_markdown(title, f"# Simple explanation: {title}\n\nSource: {url}\n\n{out}", "explain")
            return f"Simple explanation:\n{out}\n\nSaved to {path}"
        return f"I don't know the study action '{action}'."
    except Exception as e:
        return f"I couldn't finish the study request: {str(e)[:200]}"
