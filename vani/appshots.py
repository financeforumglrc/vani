"""Appshots — share the current window with Deep (0.21.0, hotkey Ctrl+Alt+S).

One press captures the foreground window (title + app + screenshot crop, full screen fallback) and reads its
visible text with local Windows OCR. The JPEG stays in memory and is attached to the live conversation (or shown
as a short notice when no live session is open). Private/incognito/password-manager windows are refused — nothing
is captured at all. Nothing is saved to disk or uploaded unless the user's live conversation is already cloud-backed.
"""
from __future__ import annotations

import io
import os

from .screen_stream import DEFAULT_PRIVATE_APPS


def _private(fg: dict | None) -> bool:
    fg = fg or {}
    extra = [k.strip().lower() for k in str(os.environ.get("VANI_VISION_PRIVATE_APPS") or "").split(",") if k.strip()]
    hay = f"{fg.get('title') or ''} {fg.get('exe') or ''} {fg.get('cls') or ''}".lower()
    return any(w in hay for w in list(DEFAULT_PRIVATE_APPS) + extra)


def _foreground_rect() -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the foreground window, clamped to the primary screen; None when unusable."""
    try:
        import ctypes
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or win32gui.IsIconic(hwnd):
            return None
        l, t, r, b = win32gui.GetWindowRect(hwnd)
        sw, sh = int(ctypes.windll.user32.GetSystemMetrics(0)), int(ctypes.windll.user32.GetSystemMetrics(1))
        l, t, r, b = max(0, l), max(0, t), min(sw, r), min(sh, b)
        if r - l < 160 or b - t < 120:
            return None
        return int(l), int(t), int(r), int(b)
    except Exception:
        return None


def _encode_jpeg(image, max_width: int = 1280, quality: int = 60) -> bytes:
    from PIL import Image
    img = image.convert("RGB") if getattr(image, "mode", "") != "RGB" else image
    w, h = img.size
    if max_width and w > max_width:
        img = img.resize((max_width, max(1, int(round(h * max_width / float(w))))), Image.BILINEAR)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=quality)
    return buf.getvalue()


def capture(*, image=None, fg: dict | None = None, rect=None, ocr_fn=None, max_lines: int = 14) -> dict:
    """Capture an Appshot. All inputs are injectable for tests; real capture uses context + vision + win32."""
    if fg is None:
        try:
            from . import context
            fg = context.foreground() or {}
        except Exception:
            fg = {}
    title = str((fg or {}).get("title") or "current window")[:120]
    exe = str((fg or {}).get("exe") or "").strip()[:60]
    if _private(fg):
        return {"ok": False, "error": "Private window — Appshot skipped for privacy.", "title": title, "exe": exe,
                "summary": "", "context_note": "", "lines": [], "text": "", "jpeg": b"", "size": (0, 0)}
    try:
        from PIL import Image
        from . import vision
        if image is None:
            if rect is None:
                rect = _foreground_rect()
            try:
                image = vision.grab_screen(rect) if rect else vision.grab_screen()
            except Exception:
                if rect:
                    image = vision.grab_screen()
                else:
                    raise
        if image.mode != "RGB":
            image = image.convert("RGB")
        lines: list[str] = []
        try:
            ocr = (ocr_fn or vision.ocr_image)(image) or {}
            for ln in ocr.get("lines") or []:
                t = " ".join(str(ln.get("text") or "").split())
                if t and (not lines or lines[-1] != t):
                    lines.append(t[:160])
        except Exception as e:
            ocr = {"text": "", "error": f"{type(e).__name__}: {str(e)[:100]}"}
        shown = lines[:max(1, int(max_lines))]
        text = "\n".join(shown)
        jpeg = _encode_jpeg(image)
        app = {"ok": True, "title": title, "exe": exe, "lines": shown, "text": text, "jpeg": jpeg,
               "size": tuple(image.size), "error": "", "summary": "", "context_note": ""}
        sysname = os.environ.get("SystemRoot", r"C:\Windows")
        try:
            sysname = os.path.basename(sysname.rstrip("\\/")) or "Windows"
        except Exception:
            sysname = "Windows"
        app["summary"] = (f'Appshot: "{title}" ({exe or "window"}) — ' +
                          (f"read {len(shown)} line(s): " + (" | ".join(shown[:3]))[:140] if shown else
                           "no readable text (image attached)"))
        app["context_note"] = (f'[Appshot shared by the user] Window: "{title}"' + (f" ({exe})" if exe else "") +
                               f", {app['size'][0]}x{app['size'][1]} screenshot attached. Visible text:\n" +
                               (text[:900] if text else "(no readable text; use the image)"))
        return app
    except Exception as e:
        return {"ok": False, "error": f"Appshot failed: {type(e).__name__}: {str(e)[:140]}", "title": title,
                "exe": exe, "summary": "", "context_note": "", "lines": [], "text": "", "jpeg": b"", "size": (0, 0)}


def context_note(app: dict, short: bool = False) -> str:
    if not app or not app.get("ok"):
        return str((app or {}).get("error") or "Appshot failed.")
    return str(app.get("summary") if short else app.get("context_note") or app.get("summary") or "")
