"""Set-of-Mark screen targets + guarded click/scroll helpers (0.21.0).

Local Windows OCR finds visible controls, numbers them (like Skydive / Set-of-Mark prompting) and returns
text + screen-pixel coordinates. The live conversation can call `screen_targets` (read-only list) and then
`vision_click` with a target number or exact label.

Safety: before every pointer move the agent-cursor layer is told (`begin_internal` + `publish`) and if the user
moved the mouse (`agentcursor.is_paused()`) actions are refused until the next look. Click labels go through
`safety_review` in the caller (app.py) so send/delete/pay controls need explicit confirmation. Nothing is saved;
one in-memory list of the most recent targets is kept so a number can be reused on the next step.
"""
from __future__ import annotations

import ctypes
import re
import threading
import time

from . import agentcursor

_LOCK = threading.RLock()
_LAST: dict = {"ts": 0.0, "targets": [], "width": 0, "height": 0}


def targets_from_ocr(ocr: dict, sx: float = 1.0, sy: float = 1.0, max_targets: int = 40,
                     filter_text: str = "") -> list[dict]:
    """Pure: number the OCR lines (deduped, non-empty) with screen-pixel centre coordinates."""
    out: list[dict] = []
    seen: set[str] = set()
    flt = (filter_text or "").strip().lower()
    for ln in (ocr or {}).get("lines") or []:
        text = " ".join(str(ln.get("text") or "").split())
        if not text:
            continue
        if flt and flt not in text.lower():
            continue
        key = text.lower()
        if key in seen:
            continue
        seen.add(key)
        x0, y0 = float(ln.get("x", 0)) * sx, float(ln.get("y", 0)) * sy
        w, h = float(ln.get("w", 0)) * sx, float(ln.get("h", 0)) * sy
        if w <= 1 or h <= 1:
            continue
        out.append({"n": len(out) + 1, "text": text[:120], "x": int(round(x0 + w / 2)),
                    "y": int(round(y0 + h / 2)),
                    "bbox": (int(round(x0)), int(round(y0)), int(round(x0 + w)), int(round(y0 + h)))})
        if len(out) >= max(1, int(max_targets)):
            break
    return out


def format_targets(targets: list[dict], max_targets: int = 30) -> str:
    if not targets:
        return ("No readable targets on screen. Make sure the window is visible (not a private/incognito window) "
                "and try again.")
    lines = [f"{t['n']}. {t['text']}  [{t['x']},{t['y']}]" for t in targets[:max_targets]]
    more = "" if len(targets) <= max_targets else f"\n… and {len(targets) - max_targets} more."
    return "Numbered screen targets — call vision_click with target = number or exact text:\n" + "\n".join(lines) + more


def pick_target(targets: list[dict], spec) -> dict | None:
    """Resolve a number ("3" / "#3"), "x,y" coordinate pair, or text label to one target."""
    s = str(spec if spec is not None else "").strip()
    if not s:
        return None
    m = re.fullmatch(r"#?(\d{1,3})", s)
    if m:
        n = int(m.group(1))
        return next((t for t in targets if int(t.get("n", 0)) == n), None)
    m = re.fullmatch(r"(-?\d{1,5})\s*,\s*(-?\d{1,5})", s)
    if m:
        return {"n": 0, "text": f"({m.group(1)},{m.group(2)})", "x": int(m.group(1)), "y": int(m.group(2)),
                "bbox": None}
    low = " ".join(s.lower().split())
    for t in targets:
        if " ".join(str(t.get("text", "")).lower().split()) == low:
            return t
    for t in targets:
        if low in str(t.get("text", "")).lower():
            return t
    return None


def recent_targets() -> list[dict]:
    with _LOCK:
        return [dict(t) for t in _LAST["targets"]]


def last_ts() -> float:
    with _LOCK:
        return float(_LAST["ts"])


def read_targets(filter_text: str = "", image=None, resume: bool = True, max_targets: int = 40) -> dict:
    """Read the screen locally (OCR), number visible targets and remember them for vision_click."""
    if resume:
        agentcursor.resume()  # a fresh look is a fresh user request: clear any previous mouse-takeover pause
    try:
        from . import vision
        img = image if image is not None else vision.grab_screen()
        ocr = vision.ocr_image(img)
        sx, sy = vision._scale_to_screen(ocr.get("width", 0), ocr.get("height", 0))
        targets = targets_from_ocr(ocr, sx, sy, max_targets=max_targets, filter_text=filter_text)
        try:
            w, h = img.size
        except Exception:
            w, h = int((ocr or {}).get("width") or 0), int((ocr or {}).get("height") or 0)
        with _LOCK:
            _LAST.update(ts=time.time(), targets=targets, width=int(w), height=int(h))
        return {"ok": True, "targets": targets, "text": format_targets(targets), "width": int(w), "height": int(h)}
    except Exception as e:
        with _LOCK:
            _LAST.update(ts=time.time(), targets=[])
        return {"ok": False, "targets": [], "error": f"{type(e).__name__}: {str(e)[:140]}",
                "text": f"FAILED: could not read screen targets: {type(e).__name__}: {str(e)[:140]}"}


# ---------------- pointer actions ----------------
def _set_cursor(x: int, y: int) -> None:
    ctypes.windll.user32.SetCursorPos(int(x), int(y))


def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
    ctypes.windll.user32.mouse_event(int(flags), int(dx), int(dy), int(data), 0)


def _paused_result() -> dict:
    return {"ok": False, "paused": True,
            "message": "Paused — you moved the mouse, clicked or typed, so Deep stopped. Say 'continue' or ask again to resume."}


def click_point(x: int, y: int, *, button: str = "left", double: bool = False, dry_run: bool = False,
                label: str = "", settle: float = 0.06) -> dict:
    """Move to (x, y) and click once (or double / right). Refuses while the user has paused the agent."""
    if agentcursor.is_paused():
        return _paused_result()
    if dry_run:
        return {"ok": True, "dry_run": True, "message": f"Would click {label or ''} at ({int(x)}, {int(y)})."}
    agentcursor.begin_internal(0.45)
    agentcursor.publish(x, y, label=label or "Deep")
    try:
        _set_cursor(x, y)
        time.sleep(max(0.0, float(settle)))
        down, up = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}.get(
            (button or "left").lower(), (0x0002, 0x0004))
        for _ in range(2 if double else 1):
            _mouse_event(down)
            _mouse_event(up)
            time.sleep(0.05)
    except Exception as e:
        return {"ok": False, "message": f"FAILED: could not click: {type(e).__name__}: {str(e)[:100]}"}
    verb = "Double-clicked" if double else ("Right-clicked" if (button or "").lower() == "right" else "Clicked")
    return {"ok": True, "message": f"{verb} {label or f'({int(x)}, {int(y)})'} on screen."}


def scroll(amount: int = 3, x: int | None = None, y: int | None = None, dry_run: bool = False) -> dict:
    """Scroll the mouse wheel (+up / -down notches) at an optional point."""
    if agentcursor.is_paused():
        return _paused_result()
    try:
        notches = max(-30, min(30, int(amount)))
    except (TypeError, ValueError):
        return {"ok": False, "message": "amount must be a number of wheel notches."}
    if dry_run:
        return {"ok": True, "dry_run": True, "message": f"Would scroll {notches} notch(es)."}
    try:
        if x is not None and y is not None:
            agentcursor.begin_internal(0.3)
            _set_cursor(int(x), int(y))
            time.sleep(0.04)
        _mouse_event(0x0800, 0, 0, notches * 120)
    except Exception as e:
        return {"ok": False, "message": f"FAILED: could not scroll: {type(e).__name__}: {str(e)[:100]}"}
    return {"ok": True, "message": f"Scrolled {'up' if notches > 0 else 'down'} {abs(notches)} notch(es)."}


def screen_signature(image=None, region=None) -> bytes | None:
    """Cheap perceptual signature of the screen (or a region) for change detection."""
    try:
        from PIL import Image
        from . import screen_stream, vision
        img = image if image is not None else vision.grab_screen(region)
        if img is None:
            return None
        return screen_stream.screen_signature(img)
    except Exception:
        return None


def wait_for_change(region=None, before: bytes | None = None, timeout: float = 1.5, interval: float = 0.15,
                    grab=None, sleep=None, now=None) -> dict:
    """Poll until the screen signature differs from `before` (or timeout). Injectable grab/sleep/now for tests."""
    now_fn = now or time.time
    sleep_fn = sleep or time.sleep
    grab_fn = grab or (lambda: screen_signature(region=region))
    if before is None:
        before = grab_fn()
    t0 = float(now_fn())
    deadline = t0 + max(0.05, float(timeout))
    cur = before
    while now_fn() < deadline:
        sleep_fn(max(0.01, float(interval)))
        cur = grab_fn()
        if cur and cur != before:
            return {"changed": True, "waited_s": round(float(now_fn()) - t0, 2), "signature": cur}
    return {"changed": False, "waited_s": round(float(now_fn()) - t0, 2), "signature": cur}


def click_verified(spec, *, button: str = "left", double: bool = False, dry_run: bool = False,
                   verify_timeout: float = 1.8, retries: int = 1, expect_change: bool = True) -> dict:
    """0.30.0: click a numbered/label target from read_targets and VERIFY the screen changed.

    If the screen does not change, re-reads the targets (fresh OCR) and retries up to ``retries`` times.
    Returns ``{ok, verified, attempts, message/error}`` — ``verified`` is only True when a change was observed.
    """
    attempts: list[dict] = []
    target = pick_target(recent_targets(), spec)
    total = 1 + max(0, int(retries))
    for attempt in range(total):
        if not target:
            rt = read_targets(resume=False)
            target = pick_target(rt.get("targets") or [], spec)
        if not target:
            return {"ok": False, "verified": False, "attempts": attempts,
                    "error": f"target {spec!r} screen par nahi mila."}
        label = str(target.get("label") or target.get("text") or "")
        before = None if dry_run else screen_signature()
        res = click_point(int(target.get("x") or 0), int(target.get("y") or 0), button=button, double=double,
                          dry_run=dry_run, label=label)
        rec = {"attempt": attempt + 1, "target": {"label": label, "x": target.get("x"), "y": target.get("y")},
               "click": res}
        attempts.append(rec)
        if not res.get("ok"):
            return {"ok": False, "verified": False, "attempts": attempts,
                    "error": str(res.get("message") or "click failed")}
        if dry_run:
            return {"ok": True, "verified": False, "dry_run": True, "attempts": attempts,
                    "message": str(res.get("message") or "")}
        if not expect_change:
            return {"ok": True, "verified": False, "attempts": attempts,
                    "message": str(res.get("message") or "")}
        changed = bool(wait_for_change(before=before, timeout=verify_timeout))
        rec["changed"] = changed
        if changed:
            return {"ok": True, "verified": True, "attempts": attempts, "label": label,
                    "message": str(res.get("message") or "")}
        target = None  # force fresh OCR targets before the next attempt
    return {"ok": True, "verified": False, "attempts": attempts,
            "message": f"Click kiya par screen {len(attempts)} attempt(s) me bhi nahi badli — manually check karo."}
