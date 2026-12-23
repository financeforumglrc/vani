"""Skydive-style on-screen guidance: find a control/label on the user's screen (local Windows OCR) and draw an
arrow / circle / underline / highlight plus a text bubble right over it. Nothing is clicked here: this is for
"show me where...", "point to...", "circle the Save button" — then "do it for me" goes to the normal acting agent.

All searches run on one screenshot + one OCR pass (fast, offline, no screenshot leaves the PC for locating).
"""
from __future__ import annotations

import re
import threading

from . import screenart

_FILLER = {"the", "a", "an", "this", "that", "these", "those", "on", "in", "at", "of", "to", "for", "my", "our",
           "screen", "please", "button", "buttons", "icon", "icons", "link", "tab", "tabs", "field", "box", "menu",
           "menu", "item", "option", "control", "area", "section", "text", "label", "which", "where", "is", "it",
           "here", "there", "click", "clickable"}
_STYLE_ALIASES = {"arrow": "arrow", "point": "pointer", "pointer": "pointer", "circle": "circle", "oval": "circle",
                  "ellipse": "circle", "box": "box", "rectangle": "box", "rect": "box", "highlight": "highlight",
                  "mark": "highlight", "underline": "underline"}


def screen_size_px() -> tuple[int, int]:
    try:
        import ctypes
        u = ctypes.windll.user32
        w, h = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    return 1920, 1080


def _candidates(target: str) -> list[str]:
    raw = (target or "").strip().strip("\"'“”‘’").strip(" .?!")
    low = " ".join(raw.lower().split())
    if not low:
        return []
    out: list[str] = []

    def add(s: str) -> None:
        s = " ".join((s or "").lower().split()).strip(" .,!?:;\"'“”‘’")
        if s and len(s) >= 1 and s not in out:
            out.append(s)

    add(low)
    words = re.findall(r"[a-z0-9\u0900-\u097f+#&.-]+", low)
    keep = [w for w in words if w not in _FILLER and len(w) >= 2]
    add(" ".join(keep))
    # drop location suffixes like "on my screen", "in the top bar"
    trimmed = re.sub(r"\b(?:on|at|in)\s+(?:the\s+|my\s+)?(?:screen|top|bottom|left|right|side|page|window)\b.*$", "", low).strip()
    add(trimmed)
    add(" ".join(w for w in re.findall(r"[a-z0-9\u0900-\u097f+#&.-]+", trimmed) if w not in _FILLER and len(w) >= 2))
    # individual meaningful words, longest first (e.g. "the Save button" -> "save")
    for w in sorted(keep, key=len, reverse=True):
        add(w)
    add(raw)
    return out


def locate_in_ocr(ocr: dict, target: str, sx: float = 1.0, sy: float = 1.0) -> dict | None:
    """Pure search in a vision.ocr_image() result. Returns screen-pixel coordinates + bbox + matched phrase."""
    lines = (ocr or {}).get("lines") or []
    for cand in _candidates(target):
        want_tokens = cand.split()
        # whole-line substring first
        for ln in lines:
            text = " ".join(str(ln.get("text", "")).lower().split())
            if cand in text:
                words = ln.get("words") or []
                bbox = None
                if words:
                    for i in range(0, len(words) - len(want_tokens) + 1):
                        chunk = words[i:i + len(want_tokens)]
                        joined = " ".join(str(w.get("text", "")).lower() for w in chunk)
                        if all(t.strip(".,!?:;\"'") in joined for t in want_tokens):
                            x0 = min(float(w.get("x", 0)) for w in chunk)
                            y0 = min(float(w.get("y", 0)) for w in chunk)
                            x1 = max(float(w.get("x", 0)) + float(w.get("w", 0)) for w in chunk)
                            y1 = max(float(w.get("y", 0)) + float(w.get("h", 0)) for w in chunk)
                            # make sure the words are in reading order (not far-apart matches)
                            if x1 - x0 < max(60.0, float(ln.get("w", 0)) + 30):
                                bbox = (x0, y0, x1, y1)
                                break
                if bbox is None:
                    x0, y0 = float(ln.get("x", 0)), float(ln.get("y", 0))
                    bbox = (x0, y0, x0 + float(ln.get("w", 0)), y0 + float(ln.get("h", 0)))
                px0, py0, px1, py1 = bbox[0] * sx, bbox[1] * sy, bbox[2] * sx, bbox[3] * sy
                return {"x": int((px0 + px1) / 2), "y": int((py0 + py1) / 2), "bbox": (int(px0), int(py0), int(px1), int(py1)),
                        "line": str(ln.get("text", ""))[:160], "found": cand}
    return None


def capture_ocr():
    """One screenshot + OCR pass of the primary screen (local only)."""
    from . import vision
    img = vision.grab_screen()
    ocr = vision.ocr_image(img)
    sx, sy = vision._scale_to_screen(ocr.get("width", 0), ocr.get("height", 0))
    return ocr, sx, sy


def normalize_style(style: str | None) -> str:
    s = (style or "arrow").strip().lower()
    return _STYLE_ALIASES.get(s, "circle" if "circle" in s else "arrow")


def annotate(target: str, style: str = "arrow", label: str = "", color=None, background=None,
             stay: bool = True) -> dict:
    """Locate `target` on screen and draw the annotation. Returns {ok, message, hit?, scene?}."""
    target = (target or "").strip().strip("\"'“”‘’").strip()
    if not target:
        return {"ok": False, "message": "What should I point to on the screen?"}
    try:
        ocr, sx, sy = capture_ocr()
    except Exception as e:
        return {"ok": False, "message": f"I couldn't read the screen to find '{target[:50]}': {type(e).__name__}: {str(e)[:100]}"}
    hit = locate_in_ocr(ocr, target, sx, sy)
    if not hit:
        return {"ok": False, "message": f"I couldn't find '{target[:60]}' on the screen right now. "
                                        f"Make sure it is visible (not hidden behind another window) and try again."}
    sw, sh = screen_size_px()
    x0, y0, x1, y1 = hit["bbox"]
    box = (max(0.0, x0 / sw), max(0.0, y0 / sh), max(0.004, (x1 - x0) / sw), max(0.004, (y1 - y0) / sh))
    sty = normalize_style(style)
    lab = (label or "").strip() or hit["found"]
    if len(lab) > 90:
        lab = lab[:87].rstrip() + "…"
    scene = screenart.plan_annotation(box, label=lab, style=sty, color=color, background=background, stay=stay)
    if not screenart.request_scene(scene):
        return {"ok": False, "message": "I found it, but the screen overlay is not available right now.",
                "hit": hit}
    shape = {"arrow": "an arrow", "pointer": "a pointer", "circle": "a circle", "box": "a box",
             "highlight": "a highlight", "underline": "an underline"}.get(sty, "a marker")
    return {"ok": True, "hit": hit, "scene": scene,
            "message": f"Found '{hit['line'][:70]}' at {hit['x']},{hit['y']} and drew {shape} on it."}


# ---------------- 0.21.0: multi-step walkthroughs ----------------
_WALK_LOCK = threading.RLock()
_WALK: dict = {"steps": [], "index": -1, "style": "arrow"}


def split_steps(targets) -> list[str]:
    """'File, Save As, Save' -> ['File', 'Save As', 'Save'] (accepts a list/tuple or a string)."""
    if isinstance(targets, (list, tuple)):
        raw = [str(x) for x in targets]
    else:
        raw = re.split(r"\s*(?:,|->|=>|→|\bthen\b|\bphir\b|\bke\s+baad\b)\s*", str(targets or ""), flags=re.I)
    out: list[str] = []
    for s in raw:
        s = re.sub(r"^\s*(?:step\s*\d+\s*[:.-]?|\d+[.)])\s*", "", str(s or ""), flags=re.I).strip(" .")
        if s and len(s) <= 80 and s.lower() not in {x.lower() for x in out}:
            out.append(s)
    return out[:8]


def _draw_step(i: int, announce: bool = False) -> dict:
    with _WALK_LOCK:
        steps = list(_WALK["steps"])
        style = str(_WALK.get("style") or "arrow")
    if i >= len(steps):
        with _WALK_LOCK:
            _WALK.update(steps=[], index=-1)
        return {"ok": True, "done": True, "message": "Walkthrough complete — all steps marked."}
    target = steps[i]
    lab = f"{i + 1}/{len(steps)} {target}"[:28]
    res = annotate(target, style=style, label=lab, stay=True)
    if not res.get("ok"):
        # do not advance (index stays on the last completed step): bring it into view and say 'next step'
        return {**res, "step": i + 1, "total": len(steps), "done": False,
                "message": f"Step {i + 1}/{len(steps)} ('{target[:50]}'): {res.get('message', 'not found')}"}
    with _WALK_LOCK:
        _WALK["index"] = i
    prefix = f"Step {i + 1}/{len(steps)} — " if announce else ""
    more = " Say 'next step' for the next one." if i + 1 < len(steps) else " That was the last step."
    return {**res, "step": i + 1, "total": len(steps), "done": False,
            "message": prefix + str(res.get("message") or f"Marked '{target[:50]}'.") + more}


def walkthrough(targets, style: str = "arrow") -> dict:
    """Start a numbered multi-step walkthrough: marks step 1 and remembers the rest for 'next step'."""
    steps = split_steps(targets)
    if not steps:
        return {"ok": False, "message": "Give me the steps to point at, e.g. 'walk me through File, Save As, Save'.",
                "done": False}
    with _WALK_LOCK:
        _WALK.update(steps=steps, index=-1, style=normalize_style(style))
    return _draw_step(0, announce=True)


def next_step() -> dict:
    """Show the next step of the active walkthrough (re-tries the same step if it was not found)."""
    with _WALK_LOCK:
        if not _WALK["steps"]:
            return {"ok": False, "done": True, "message": "No walkthrough is active. Say 'walk me through File, Save As, Save' to start one."}
        nxt = int(_WALK["index"]) + 1
    return _draw_step(nxt)


def stop_walkthrough() -> dict:
    with _WALK_LOCK:
        _WALK.update(steps=[], index=-1)
    return {"ok": True, "done": True, "message": "Walkthrough stopped."}


def walkthrough_status() -> dict:
    with _WALK_LOCK:
        steps, idx = list(_WALK["steps"]), int(_WALK["index"])
    return {"active": bool(steps), "step": (idx + 1) if steps else 0, "total": len(steps), "steps": steps}
