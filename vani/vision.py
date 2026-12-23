"""Screen Vision + OCR: read the screen, screenshots, images and scanned PDFs (Windows built-in OCR).

Uses winocr (Windows.Media.Ocr, installed language packs — English is available on this PC) for fast local
OCR; nothing is uploaded. Optional AI explanation goes through the normal provider fallback chain.
Commands: 'look at my screen [and tell me what's wrong]', 'read this image <path>', 'ocr <pdf>',
'find "Save" on screen' / 'click "Save" on screen', 'index this screenshot'.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from . import features
from .vault import data_dir

VISION_DIR = data_dir() / "vision"


def grab_screen(region: tuple[int, int, int, int] | None = None):
    from PIL import ImageGrab
    try:
        return ImageGrab.grab(bbox=region) if region else ImageGrab.grab()
    except Exception as e:
        raise RuntimeError(f"cannot capture the screen ({type(e).__name__}: {str(e)[:120]})") from e


def _enum_monitors() -> list[dict]:
    """Enumerate display monitors (Win32 EnumDisplayMonitors): index, left/top/width/height, primary."""
    out: list[dict] = []
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        class _MI(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                        ("dwFlags", wintypes.DWORD)]

        proc_type = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                                       ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)

        def _cb(hmon, hdc, lprc, lparam):
            mi = _MI()
            mi.cbSize = ctypes.sizeof(_MI)
            handle = ctypes.c_void_p(hmon) if hmon else None
            if user32.GetMonitorInfoW(handle, ctypes.byref(mi)):
                r = mi.rcMonitor
                out.append({"index": len(out), "left": int(r.left), "top": int(r.top),
                            "width": int(r.right - r.left), "height": int(r.bottom - r.top),
                            "primary": bool(int(mi.dwFlags) & 1)})
            return 1

        user32.EnumDisplayMonitors(0, None, proc_type(_cb), 0)
    except Exception:
        out = []
    if not out:
        try:
            import ctypes
            u = ctypes.windll.user32
            out = [{"index": 0, "left": 0, "top": 0, "width": int(u.GetSystemMetrics(0)),
                    "height": int(u.GetSystemMetrics(1)), "primary": True}]
        except Exception:
            out = [{"index": 0, "left": 0, "top": 0, "width": 0, "height": 0, "primary": True}]
    return out


def monitors() -> list[dict]:
    """Connected monitors: [{index, left, top, width, height, primary}] (0.30.0 multi-monitor awareness)."""
    return _enum_monitors()


def monitor_count() -> int:
    return len(monitors())


def virtual_bounds() -> tuple[int, int, int, int]:
    """Union of all monitors as (left, top, right, bottom) in virtual-desktop coordinates."""
    ms = monitors()
    if not ms:
        return (0, 0, 0, 0)
    return (min(m["left"] for m in ms), min(m["top"] for m in ms),
            max(m["left"] + m["width"] for m in ms), max(m["top"] + m["height"] for m in ms))


def grab_monitor(index: int = 0):
    """Capture one specific monitor by index."""
    from PIL import ImageGrab
    ms = monitors()
    m = next((x for x in ms if int(x["index"]) == int(index)), None)
    if m is None:
        raise RuntimeError(f"monitor {index} not found ({len(ms)} monitor(s))")
    bbox = (m["left"], m["top"], m["left"] + m["width"], m["top"] + m["height"])
    try:
        return ImageGrab.grab(bbox=bbox, all_screens=True)
    except Exception as e:
        raise RuntimeError(f"cannot capture monitor {index} ({type(e).__name__}: {str(e)[:120]})") from e


def grab_live():
    """Live-vision capture: all monitors as one virtual-desktop image when >1, primary only on single-monitor PCs."""
    from PIL import ImageGrab
    try:
        if len(monitors()) <= 1:
            return ImageGrab.grab()
        return ImageGrab.grab(all_screens=True)
    except Exception as e:
        raise RuntimeError(f"cannot capture the screen ({type(e).__name__}: {str(e)[:120]})") from e


def _load_image(image_or_path):
    from PIL import Image
    if isinstance(image_or_path, Image.Image):
        return image_or_path
    p = Path(image_or_path)
    if not p.is_file():
        raise FileNotFoundError(f"image not found: {p}")
    return Image.open(p).convert("RGB")


def ocr_image(image_or_path, lang: str = "en") -> dict:
    """Local Windows OCR. Returns {text, lines:[{text, x, y, w, h, words:[...]}]}."""
    img = _load_image(image_or_path)
    try:
        import winocr
    except Exception as e:
        raise RuntimeError("Windows OCR (winocr) is not installed") from e
    res = None
    last = None
    for lg in (lang, "en-US", "en"):
        try:
            res = winocr.recognize_pil_sync(img, lg)
            break
        except Exception as e:
            last = e
    if not res:
        raise RuntimeError(f"Windows OCR failed: {last}")
    lines = []
    for ln in (res.get("lines") or []):
        words = []
        for w in (ln.get("words") or []):
            r = w.get("bounding_rect") or {}
            words.append({"text": w.get("text", ""), "x": float(r.get("x", 0)), "y": float(r.get("y", 0)),
                          "w": float(r.get("width", 0)), "h": float(r.get("height", 0))})
        if words:
            x0 = min(w["x"] for w in words)
            y0 = min(w["y"] for w in words)
            x1 = max(w["x"] + w["w"] for w in words)
            y1 = max(w["y"] + w["h"] for w in words)
        else:
            x0 = y0 = 0.0
            x1 = y1 = 0.0
        lines.append({"text": (ln.get("text") or "").strip(), "x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0,
                      "words": words, "cx": (x0 + x1) / 2, "cy": (y0 + y1) / 2})
    return {"text": (res.get("text") or "\n".join(l["text"] for l in lines)).strip(), "lines": lines,
            "width": img.width, "height": img.height}


def ocr_pdf(path: str | Path, max_pages: int = 10, lang: str = "en") -> list[dict]:
    """Text per PDF page; pages without a text layer are OCR'd from their embedded images."""
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    out = []
    for i, page in enumerate(reader.pages[:max_pages]):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        used_ocr = False
        if len(text) < 20:
            ocr_parts = []
            try:
                for img in page.images[:3]:
                    pil = img.image.convert("RGB")
                    ocr_parts.append(ocr_image(pil, lang).get("text", ""))
            except Exception as e:
                ocr_parts.append(f"(OCR failed on page {i + 1}: {str(e)[:80]})")
            if ocr_parts:
                used_ocr = True
                text = (text + "\n" + "\n".join(ocr_parts)).strip()
        out.append({"page": i + 1, "text": text[:20000], "ocr": used_ocr})
    return out


def _scale_to_screen(img_w: int, img_h: int) -> tuple[float, float]:
    try:
        import ctypes
        u = ctypes.windll.user32
        sw, sh = int(u.GetSystemMetrics(0)), int(u.GetSystemMetrics(1))
        if img_w and img_h and sw and sh:
            return sw / img_w, sh / img_h
    except Exception:
        pass
    return 1.0, 1.0


def find_text(text: str, *, lang: str = "en", image=None) -> dict | None:
    """Find on-screen text via OCR. Returns {x, y, line, text} in screen coordinates (primary monitor)."""
    img = image if image is not None else grab_screen()
    ocr = ocr_image(img, lang)
    want = " ".join((text or "").lower().split())
    if not want:
        return None
    sx, sy = _scale_to_screen(ocr["width"], ocr["height"])
    # prefer a whole line containing the phrase, then a word group
    for ln in ocr["lines"]:
        if want in " ".join(ln["text"].lower().split()):
            return {"x": int(ln["cx"] * sx), "y": int(ln["cy"] * sy), "line": ln["text"], "text": ln["text"],
                    "bbox": (int(ln["x"] * sx), int(ln["y"] * sy),
                             int((ln["x"] + ln["w"]) * sx), int((ln["y"] + ln["h"]) * sy))}
    tokens = want.split()
    for ln in ocr["lines"]:
        words = ln.get("words") or []
        for i in range(max(0, len(words) - len(tokens) + 1)):
            chunk = words[i:i + len(tokens)]
            joined = " ".join(w["text"].lower() for w in chunk)
            if all(t.strip(".,!?:;\"'") in joined for t in tokens):
                x = sum(w["x"] + w["w"] / 2 for w in chunk) / len(chunk)
                y = sum(w["y"] + w["h"] / 2 for w in chunk) / len(chunk)
                x0 = min(w["x"] for w in chunk)
                y0 = min(w["y"] for w in chunk)
                x1 = max(w["x"] + w["w"] for w in chunk)
                y1 = max(w["y"] + w["h"] for w in chunk)
                return {"x": int(x * sx), "y": int(y * sy), "line": ln["text"], "text": joined,
                        "bbox": (int(x0 * sx), int(y0 * sy), int(x1 * sx), int(y1 * sy))}
    return None


def click_text(text: str, *, button: str = "left", agent=None) -> str:
    if not features.on("screen_vision"):
        return "Screen Vision is off. Turn it on in Settings → Features."
    try:
        hit = find_text(text)
    except Exception as e:
        return f"I couldn't read the screen: {str(e)[:120]}"
    if not hit:
        return f"I couldn't find '{text}' on the screen."
    try:
        import ctypes
        u = ctypes.windll.user32
        u.SetCursorPos(int(hit["x"]), int(hit["y"]))
        time.sleep(0.05)
        down, up = (0x0002, 0x0004) if button != "right" else (0x0008, 0x0010)
        u.mouse_event(down, 0, 0, 0, 0)
        u.mouse_event(up, 0, 0, 0, 0)
    except Exception as e:
        return f"I found '{hit['text']}' on the screen but could not click it: {str(e)[:100]}"
    try:
        from . import trust
        trust.audit("click_text", hit["text"][:80], f"screen at {hit['x']},{hit['y']}", True, True)
    except Exception:
        pass
    return f"Clicked '{hit['text']}' on the screen."


def save_note(title: str, text: str, screenshot: str = "") -> str:
    """Save OCR text as a searchable note and index it into the Second Brain."""
    VISION_DIR.mkdir(parents=True, exist_ok=True)
    path = VISION_DIR / f"ocr-{time.strftime('%Y%m%d-%H%M%S')}-{int(time.time() * 1000) % 1000}.md"
    path.write_text(f"# {title}\n\n{text}\n" + (f"\nScreenshot: {screenshot}\n" if screenshot else ""), encoding="utf-8")
    try:
        from . import second_brain
        second_brain.ingest_text(title, text[:60000], kind="ocr", source=str(screenshot or path), key=str(path))
    except Exception as e:
        print(f"[vision] second brain ingest: {e}")
    return str(path)


def index_screenshot(path: str | Path | None = None) -> str:
    if not features.on("screen_vision"):
        return "Screen Vision is off. Turn it on in Settings → Features."
    try:
        target = Path(path) if path else VISION_DIR / f"screen-{time.strftime('%Y%m%d-%H%M%S')}.png"
        if path is None:
            VISION_DIR.mkdir(parents=True, exist_ok=True)
            grab_screen().save(target)
        ocr = ocr_image(target)
        if not ocr["text"].strip():
            return f"No readable text found in {target}."
        note = save_note(f"Screenshot {target.name}", ocr["text"], str(target))
        return f"Indexed screenshot ({len(ocr['text'])} characters of OCR text) into Second Brain; saved {note}."
    except Exception as e:
        return f"Couldn't index the screenshot: {str(e)[:150]}"


def look(agent=None, question: str = "", image=None) -> str:
    if not features.on("screen_vision"):
        return "Screen Vision is off. Turn it on in Settings → Features."
    try:
        img = image if image is not None else grab_screen()
        ocr = ocr_image(img)
    except Exception as e:
        return f"I couldn't read the screen: {str(e)[:150]}"
    text = ocr["text"].strip()
    if not text:
        return "I looked at the screen but couldn't read any text on it."
    if agent is not None and question:
        try:
            from . import llm_util
            if not llm_util.blocked():
                ans = llm_util.chat(agent, [
                    {"role": "system", "content": "You are Deep looking at the user's screen. You only have the OCR text "
                     "from the screenshot. Answer the user's question from it; say plainly if the text does not show "
                     "the answer. Under 90 words, plain spoken sentences."},
                    {"role": "user", "content": f"Question: {question}\n\nScreen text:\n{text[:5000]}"}],
                    max_tokens=320, temperature=0.2)
                if ans.strip():
                    return ans.strip()
        except Exception as e:
            print(f"[vision] AI look failed: {str(e)[:120]}")
    return "Here is what I can read on the screen:\n" + text[:1800]


def run(action: str, arg: str | None = None, agent=None) -> str:
    if not features.on("screen_vision"):
        return "Screen Vision is off. Turn it on in Settings → Features."
    try:
        if action == "look":
            return look(agent, arg or "")
        if action == "read":
            p = Path(arg or "")
            if p.suffix.lower() == ".pdf":
                pages = ocr_pdf(p)
                text = "\n\n".join(f"--- page {x['page']}{' (OCR)' if x['ocr'] else ''} ---\n{x['text']}" for x in pages)
                if not text.strip():
                    return f"No readable text found in {p.name}."
                note = save_note(f"PDF {p.name}", text, str(p))
                return f"Read {p.name} ({len(pages)} page(s)):\n{text[:1800]}\n\n(saved to {note})"
            ocr = ocr_image(p)
            note = save_note(f"Image {p.name}", ocr["text"], str(p)) if ocr["text"].strip() else ""
            return (ocr["text"][:1800] or f"No readable text found in {p.name}.") + (f"\n(saved to {note})" if note else "")
        if action == "click":
            return click_text(arg or "", agent=agent)
        if action == "find":
            try:
                hit = find_text(arg or "")
            except Exception as e:
                return f"I couldn't read the screen: {str(e)[:120]}"
            return (f"Found '{hit['text']}' at {hit['x']},{hit['y']} (line: {hit['line'][:80]})." if hit
                    else f"I couldn't find '{arg}' on the screen.")
        if action == "index":
            return index_screenshot(arg or None)
    except Exception as e:
        return f"Screen Vision failed: {type(e).__name__}: {str(e)[:150]}"
    return "I don't know that vision command."
