"""Remote desktop for the phone app (0.23.0) — live screen frames + touch/mouse/keyboard control (AnyDesk-style).

Frames are grabbed in memory, downscaled and JPEG-encoded for the phone and are never written to disk. While a
private/incognito/password-manager window is in the foreground (``screen_stream.is_private_foreground``) a
placeholder image is sent instead. Input uses normalized 0..1 touch coordinates mapped onto the primary monitor;
text is pasted through the clipboard helper (never logged or stored). Everything is gated by the ``remote_desktop``
feature switch (``VANI_REMOTE_DESKTOP``).
"""
from __future__ import annotations

import ctypes
import io
import os
import threading
import time

from . import features, screen_stream

_LOCK = threading.RLock()
_S = {"frames": 0, "private_frames": 0, "events": 0, "clicks": 0, "keys": 0, "texts": 0,
      "last_frame": 0.0, "last_input": 0.0, "last_event": "", "last_error": ""}
_MOUSE = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
_KEYS = {
    "enter": (0x0D, False), "return": (0x0D, False), "backspace": (0x08, False), "tab": (0x09, False),
    "escape": (0x1B, False), "esc": (0x1B, False), "space": (0x20, False), "delete": (0x2E, True),
    "del": (0x2E, True), "insert": (0x2D, True), "home": (0x24, True), "end": (0x23, True),
    "pageup": (0x21, True), "pagedown": (0x22, True), "up": (0x26, True), "down": (0x28, True),
    "left": (0x25, True), "right": (0x27, True), "win": (0x5B, True), "meta": (0x5B, True),
    "cmd": (0x5B, True), "alt": (0x12, False), "ctrl": (0x11, False), "shift": (0x10, False),
}
for _i in range(1, 13):
    _KEYS[f"f{_i}"] = (0x6F + _i, False)
_MODS = {"ctrl": 0x11, "control": 0x11, "alt": 0x12, "shift": 0x10, "win": 0x5B, "meta": 0x5B, "cmd": 0x5B}
_PLACEHOLDER: dict = {"bytes": b"", "size": (640, 360)}


def enabled(env=None) -> bool:
    return features.on("remote_desktop", env=env)


def _clamp01(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0.0
    if x != x:
        return 0.0
    return 0.0 if x < 0.0 else (1.0 if x > 1.0 else x)


def screen_size() -> tuple[int, int]:
    try:
        u = ctypes.windll.user32
        w, h = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
        if w > 0 and h > 0:
            return w, h
    except Exception:
        pass
    return 1920, 1080


def _cursor_pos() -> tuple[int, int]:
    try:
        from ctypes import wintypes
        pt = wintypes.POINT()
        ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        return 0, 0


def _set_cursor(x: int, y: int) -> None:
    ctypes.windll.user32.SetCursorPos(int(x), int(y))


def _mouse_event(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> None:
    ctypes.windll.user32.mouse_event(int(flags), int(dx), int(dy), int(data), 0)


def _key_event(vk: int, flags: int) -> None:
    ctypes.windll.user32.keybd_event(int(vk), 0, int(flags), 0)


def _paste(text: str) -> None:
    from . import desktop
    desktop._paste_text(str(text), restore_clipboard=True)


def _grab():
    from PIL import ImageGrab
    return ImageGrab.grab(all_screens=False).convert("RGB")


def clipboard_get() -> str:
    """Read the Windows clipboard as Unicode text (retries while another app holds it)."""
    try:
        import win32clipboard as cb
    except Exception:
        return ""
    for _ in range(8):
        try:
            cb.OpenClipboard()
            try:
                try:
                    return str(cb.GetClipboardData(cb.CF_UNICODETEXT) or "")
                except Exception:
                    return ""
            finally:
                cb.CloseClipboard()
        except Exception:
            time.sleep(0.04)
    return ""


def clipboard_set(text: str) -> bool:
    """Put Unicode text on the Windows clipboard. Returns True on success."""
    try:
        import win32clipboard as cb
    except Exception:
        return False
    data = str(text if text is not None else "")
    for _ in range(8):
        try:
            cb.OpenClipboard()
            try:
                cb.EmptyClipboard()
                cb.SetClipboardData(cb.CF_UNICODETEXT, data)
            finally:
                cb.CloseClipboard()
            return True
        except Exception:
            time.sleep(0.04)
    return False


def lock_screen() -> bool:
    """Lock the Windows workstation (Win+L equivalent)."""
    try:
        return bool(ctypes.windll.user32.LockWorkStation())
    except Exception as e:
        with _LOCK:
            _S["last_error"] = f"lock failed: {type(e).__name__}: {str(e)[:100]}"
        return False


def _placeholder_jpeg() -> bytes:
    if _PLACEHOLDER.get("bytes"):
        return _PLACEHOLDER["bytes"]
    from PIL import Image, ImageDraw
    w, h = 640, 360
    img = Image.new("RGB", (w, h), (11, 18, 32))
    dr = ImageDraw.Draw(img)
    dr.rectangle((0, 0, w - 1, h - 1), outline=(38, 54, 79), width=2)
    dr.rounded_rectangle((w // 2 - 170, h // 2 - 58, w // 2 + 170, h // 2 + 58), radius=16, fill=(17, 26, 46),
                         outline=(43, 58, 85), width=2)
    dr.text((w // 2 - 118, h // 2 - 28), "Private window - screen hidden", fill=(226, 232, 240))
    dr.text((w // 2 - 108, h // 2 + 4), "Deep Remote Desktop", fill=(139, 155, 180))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=70)
    _PLACEHOLDER.update(bytes=buf.getvalue(), size=(w, h))
    return _PLACEHOLDER["bytes"]


def frame_jpeg(max_width=1024, quality=55, grab_fn=None, private_fn=None) -> tuple[bytes, dict]:
    """Capture the primary screen as a small in-memory JPEG. Raises PermissionError when the feature is off.

    Returns ``(jpeg_bytes, meta)`` with meta ``{ok, private, width, height, full_width, full_height, ts}``.
    """
    if not enabled():
        raise PermissionError("Remote desktop is off (Settings → Features → Remote desktop).")
    try:
        mw = int(float(max_width))
    except (TypeError, ValueError):
        mw = 1024
    try:
        q = int(float(quality))
    except (TypeError, ValueError):
        q = 55
    mw = max(240, min(1920, mw))
    q = max(30, min(85, q))
    now = time.time()
    priv = False
    try:
        priv = bool((private_fn or screen_stream.is_private_foreground)())
    except Exception:
        priv = False
    fw, fh = screen_size()
    if priv:
        data = _placeholder_jpeg()
        pw, ph = _PLACEHOLDER["size"]
        meta = {"ok": True, "private": True, "width": pw, "height": ph, "full_width": fw, "full_height": fh,
                "ts": round(now, 3)}
        with _LOCK:
            _S["private_frames"] += 1
            _S["last_frame"] = now
            _S["last_error"] = ""
        return data, meta
    try:
        img = (grab_fn or _grab)()
        from PIL import Image
        if img.mode != "RGB":
            img = img.convert("RGB")
        full_w, full_h = img.size
        if img.width > mw:
            nh = max(1, int(round(img.height * mw / float(img.width))))
            img = img.resize((mw, nh), Image.BILINEAR)
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=q)
        data = buf.getvalue()
    except Exception as e:
        with _LOCK:
            _S["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        raise
    meta = {"ok": True, "private": False, "width": int(img.width), "height": int(img.height),
            "full_width": int(full_w), "full_height": int(full_h), "ts": round(now, 3)}
    with _LOCK:
        _S["frames"] += 1
        _S["last_frame"] = now
        _S["last_error"] = ""
    return data, meta


def _xy(nx, ny, screen=None) -> tuple[int, int]:
    w, h = screen or screen_size()
    return int(round(_clamp01(nx) * max(0, w - 1))), int(round(_clamp01(ny) * max(0, h - 1)))


def _vk_for(part: str) -> tuple[int, bool]:
    p = str(part or "").strip().lower()
    if p in _KEYS:
        return _KEYS[p]
    if len(p) == 1:
        ch = p.upper()
        return (ord(ch) if ("A" <= ch <= "Z" or "0" <= ch <= "9") else ord(p)), False
    raise ValueError(f"Unknown key: {part!r}")


def _send_combo(key: str) -> int:
    parts = [x.strip().lower() for x in str(key or "").replace(" ", "").split("+") if x.strip()]
    if not parts:
        parts = ["enter"]
    mods: list[int] = []
    for part in parts[:-1]:
        if part not in _MODS:
            raise ValueError(f"Unknown modifier: {part!r}")
        mods.append(_MODS[part])
    vk, ext = _vk_for(parts[-1])
    for m in mods:
        _key_event(m, 0)
    flags = 0x0001 if ext else 0
    _key_event(vk, flags)
    _key_event(vk, flags | 0x0002)
    for m in reversed(mods):
        _key_event(m, 0x0002)
    return vk


def _ok(out: dict, kind: str, now: float) -> dict:
    with _LOCK:
        _S["events"] += 1
        _S["last_input"] = now
        _S["last_event"] = kind
        if kind in ("click", "down", "up", "scroll"):
            _S["clicks"] += 1
        elif kind == "key":
            _S["keys"] += 1
        elif kind == "text":
            _S["texts"] += 1
    return out


def input_event(kind: str, data: dict | None = None, *, env=None) -> dict:
    """Apply one remote input event. Coordinates are normalized 0..1 over the primary screen."""
    if not enabled(env):
        return {"ok": False, "error": "Remote desktop is off (Settings → Features → Remote desktop)."}
    d = data if isinstance(data, dict) else {}
    k = str(kind or "").strip().lower()
    now = time.time()
    try:
        if k == "move":
            x, y = _xy(d.get("nx"), d.get("ny"))
            _set_cursor(x, y)
            return _ok({"ok": True, "action": "move", "x": x, "y": y}, k, now)
        if k == "move_rel":
            try:
                dx, dy = float(d.get("dx") or 0), float(d.get("dy") or 0)
            except (TypeError, ValueError):
                raise ValueError("dx/dy must be numbers") from None
            dx = max(-1.0, min(1.0, dx)) if dx == dx else 0.0
            dy = max(-1.0, min(1.0, dy)) if dy == dy else 0.0
            w, h = screen_size()
            cx, cy = _cursor_pos()
            x = max(0, min(w - 1, int(round(cx + dx * w))))
            y = max(0, min(h - 1, int(round(cy + dy * h))))
            _set_cursor(x, y)
            return _ok({"ok": True, "action": "move_rel", "x": x, "y": y, "from": [int(cx), int(cy)]}, k, now)
        if k == "click":
            btn = str(d.get("button") or "left").lower()
            if btn not in _MOUSE:
                raise ValueError("button must be left, right or middle")
            if d.get("nx") is None or d.get("ny") is None:
                x, y = _cursor_pos()
            else:
                x, y = _xy(d.get("nx"), d.get("ny"))
                _set_cursor(x, y)
            down, up = _MOUSE[btn]
            for _ in range(2 if d.get("double") else 1):
                _mouse_event(down)
                _mouse_event(up)
            return _ok({"ok": True, "action": "click", "button": btn, "x": x, "y": y,
                        "double": bool(d.get("double"))}, k, now)
        if k in ("down", "up"):
            btn = str(d.get("button") or "left").lower()
            if btn not in _MOUSE:
                raise ValueError("button must be left, right or middle")
            if k == "down" and d.get("nx") is not None and d.get("ny") is not None:
                x, y = _xy(d.get("nx"), d.get("ny"))
                _set_cursor(x, y)
            else:
                x, y = _cursor_pos()
            _mouse_event(_MOUSE[btn][0 if k == "down" else 1])
            return _ok({"ok": True, "action": k, "button": btn, "x": int(x), "y": int(y)}, k, now)
        if k == "scroll":
            try:
                delta = int(d.get("delta", 0))
            except (TypeError, ValueError):
                raise ValueError("delta must be an integer -10..10") from None
            delta = max(-10, min(10, delta))
            if d.get("nx") is not None and d.get("ny") is not None:
                x, y = _xy(d.get("nx"), d.get("ny"))
                _set_cursor(x, y)
            _mouse_event(0x0800, 0, 0, delta * 120)
            return _ok({"ok": True, "action": "scroll", "delta": delta}, k, now)
        if k == "key":
            key = str(d.get("key") or "enter")[:24]
            vk = _send_combo(key)
            return _ok({"ok": True, "action": "key", "key": key[:24], "vk": int(vk)}, k, now)
        if k == "text":
            text = str(d.get("text") or "")[:2000]
            press_enter = bool(d.get("press_enter"))
            if not text.strip() and not press_enter:
                raise ValueError("empty text")
            if text:
                _paste(text)
            if press_enter:
                _send_combo("enter")
            return _ok({"ok": True, "action": "text", "chars": len(text), "press_enter": press_enter}, k, now)
        raise ValueError("Unknown remote input kind — move/move_rel/click/down/up/scroll/key/text.")
    except ValueError as e:
        return {"ok": False, "error": str(e)[:200]}
    except Exception as e:
        with _LOCK:
            _S["last_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        return {"ok": False, "error": f"Input failed: {type(e).__name__}: {str(e)[:120]}"}


def status(env=None) -> dict:
    with _LOCK:
        s = dict(_S)
    w, h = screen_size()
    return {"enabled": enabled(env), "screen": [int(w), int(h)], "frames": s["frames"],
            "private_frames": s["private_frames"], "events": s["events"], "clicks": s["clicks"],
            "keys": s["keys"], "texts": s["texts"], "last_frame": round(s["last_frame"], 1),
            "last_input": round(s["last_input"], 1), "last_event": s["last_event"], "last_error": s["last_error"]}


def reset_for_tests() -> None:
    with _LOCK:
        for k in list(_S):
            _S[k] = "" if isinstance(_S[k], str) else (0.0 if isinstance(_S[k], float) else 0)
    _PLACEHOLDER.update(bytes=b"", size=(640, 360))
