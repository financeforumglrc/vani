"""Image Studio — generate posters / edit images (0.22.0).

Two modes:
- **Provider** (optional): set ``VANI_IMAGE_API_URL`` + ``VANI_IMAGE_API_KEY`` (OpenAI-images-compatible JSON endpoint
  returning ``data[0].b64_json`` or ``data[0].url``), or pass ``provider_fn`` in code/tests.
- **Local fallback** (always works, offline, free): generates a designed poster PNG with a gradient, shapes and the
  prompt text (Devanagari via Nirmala), or appends a caption banner to an existing image.

Files are saved under ``%LOCALAPPDATA%\\Vani\\studio``; nothing is uploaded unless a provider URL is configured.
"""
from __future__ import annotations

import base64
import colorsys
import hashlib
import io
import json
import os
import random
import re
import time
from pathlib import Path

from .vault import data_dir

OUT_DIR = data_dir() / "studio"


def slug(text: str, limit: int = 34) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return (s[:limit].strip("-") or "image")


def _font(size: int, text: str = ""):
    try:
        from .storygen import _load_font
        return _load_font(int(size), text)
    except Exception:
        from PIL import ImageFont
        try:
            return ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", int(size))
        except Exception:
            return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int, max_lines: int = 5) -> list[str]:
    words = str(text or "").split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        try:
            width = draw.textlength(test, font=font)
        except Exception:
            width = len(test) * 8
        if width <= max_width or not cur:
            cur = test
        else:
            lines.append(cur)
            cur = w
            if len(lines) >= max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines or [""]


def _local_poster(prompt: str, width: int, height: int, out_path: Path) -> Path:
    from PIL import Image, ImageDraw, ImageFilter
    seed = int(hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8], 16)
    rng = random.Random(seed)
    hue = (seed % 360) / 360.0
    c1 = tuple(int(v * 255) for v in colorsys.hsv_to_rgb(hue, 0.62, 0.30))
    c2 = tuple(int(v * 255) for v in colorsys.hsv_to_rgb((hue + 0.12) % 1.0, 0.72, 0.62))
    acc = tuple(int(v * 255) for v in colorsys.hsv_to_rgb((hue + 0.52) % 1.0, 0.55, 0.96))

    img = Image.new("RGB", (width, height), c1)
    px = img.load()
    for y in range(height):  # vertical gradient
        t = y / max(1, height - 1)
        row = tuple(int(c1[k] + (c2[k] - c1[k]) * t) for k in range(3))
        for x in range(width):
            px[x, y] = row
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for _ in range(9):
        r = rng.randint(int(width * 0.08), int(width * 0.34))
        cx, cy = rng.randint(0, width), rng.randint(0, height)
        a = rng.randint(28, 80)
        gd.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*acc, a))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(6, width // 80)))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    d = ImageDraw.Draw(img)
    # subtle frame + brand
    pad = max(18, width // 34)
    d.rounded_rectangle((pad, pad, width - pad, height - pad), radius=28, outline=(*acc, 255), width=3)
    brand_font = _font(max(14, width // 48), "DEEP STUDIO")
    d.text((pad + 24, pad + 20), "DEEP STUDIO", font=brand_font, fill=(*acc, 255))
    # title card at bottom
    card_top = int(height * 0.52)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle((pad + 10, card_top, width - pad - 10, height - pad - 10), radius=26, fill=(8, 12, 24, 190))
    img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
    d = ImageDraw.Draw(img)
    title = re.sub(r"^\s*(?:generate|create|make|draw)?\s*(?:an?|the)?\s*(?:image|poster|picture|art)?\s*"
                   r"(?:of|about|on|for)?\s*", "", prompt, flags=re.I).strip() or prompt
    title = title[:140]
    tfont = _font(max(26, width // 13), title)
    lines = _wrap(d, title, tfont, width - 2 * pad - 70, max_lines=4)
    y = card_top + 42
    for ln in lines:
        d.text((pad + 38, y), ln, font=tfont, fill=(245, 247, 252))
        y += int(max(26, width // 13) * 1.28)
    sub_font = _font(max(13, width // 52), "Made locally with Deep")
    d.text((pad + 40, height - pad - 44), "Made locally with Deep · 0.22", font=sub_font, fill=(190, 200, 220))
    d.rectangle((pad + 40, height - pad - 62, pad + 110, height - pad - 58), fill=(*acc, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, "PNG")
    return out_path


def _remote_provider(prompt: str, width: int, height: int) -> bytes:
    import requests
    url = (os.environ.get("VANI_IMAGE_API_URL") or "").strip()
    key = (os.environ.get("VANI_IMAGE_API_KEY") or "").strip()
    if not (url and key):
        raise RuntimeError("no image provider configured")
    r = requests.post(url, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json={"prompt": prompt, "size": f"{width}x{height}", "n": 1, "response_format": "b64_json"},
                      timeout=30)
    if getattr(r, "status_code", 0) >= 400:
        raise RuntimeError(f"image provider HTTP {r.status_code}")
    item = ((r.json() or {}).get("data") or [{}])[0]
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    if item.get("url"):
        g = requests.get(item["url"], timeout=30)
        g.raise_for_status()
        return g.content
    raise RuntimeError("image provider returned no image")


def generate(prompt: str, out_dir=None, width: int = 1024, height: int = 1024, provider_fn=None,
             filename: str | None = None, now: float | None = None) -> dict:
    """Generate a poster/image: provider when configured, otherwise the local designed poster."""
    p = " ".join(str(prompt or "").split())[:500]
    if not p:
        return {"ok": False, "error": "Tell me what the image should show, e.g. 'make a poster of Exam Week'."}
    try:
        w = max(256, min(2048, int(width or 1024)))
        h = max(256, min(2048, int(height or 1024)))
    except (TypeError, ValueError):
        w = h = 1024
    d = Path(out_dir) if out_dir else OUT_DIR
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now if now is not None else time.time()))
    path = d / (filename or f"poster-{slug(p)}-{stamp}.png")
    mode, error = "local", ""
    has_provider = callable(provider_fn) or bool(os.environ.get("VANI_IMAGE_API_URL")
                                                 and os.environ.get("VANI_IMAGE_API_KEY"))
    if has_provider:
        try:
            raw = provider_fn(p, w, h) if callable(provider_fn) else _remote_provider(p, w, h)
            from PIL import Image
            img = Image.open(io.BytesIO(raw)).convert("RGB")
            img.save(path, "PNG")
            mode = "provider"
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:120]}"
            print(f"[imagegen] provider failed, using local poster: {error}")
    if mode == "local":
        _local_poster(p, w, h, path)
    text = f"Image ready ({mode} mode): {path}" + (f" (provider unavailable: {error[:90]})" if error else "")
    return {"ok": path.is_file(), "path": str(path), "mode": mode, "prompt": p, "width": w, "height": h,
            "error": error, "text": text}


def edit(image_path: str, instruction: str, out_dir=None, provider_fn=None) -> dict:
    """Edit an image: provider when configured, otherwise add a caption banner with the instruction (local PNG)."""
    from PIL import Image, ImageDraw
    src = Path(str(image_path or "").strip().strip('"'))
    instr = " ".join(str(instruction or "").split())[:300]
    if not src.is_file():
        return {"ok": False, "error": f"Image not found: {image_path}"}
    if not instr:
        return {"ok": False, "error": "Tell me how to edit the image."}
    d = Path(out_dir) if out_dir else OUT_DIR
    d.mkdir(parents=True, exist_ok=True)
    mode, error = "local-caption", ""
    out = d / f"{src.stem}-edited.png"
    if callable(provider_fn):
        try:
            raw = provider_fn(str(src), instr)
            Image.open(io.BytesIO(raw)).convert("RGB").save(out, "PNG")
            mode = "provider"
        except Exception as e:
            error = f"{type(e).__name__}: {str(e)[:120]}"
    if mode == "local-caption":
        img = Image.open(src).convert("RGB")
        w, h = img.size
        banner = max(70, int(h * 0.16))
        canvas = Image.new("RGB", (w, h + banner), (10, 14, 26))
        canvas.paste(img, (0, 0))
        dr = ImageDraw.Draw(canvas)
        f = _font(max(16, min(34, w // 28)), instr)
        lines = _wrap(dr, instr, f, w - 40, max_lines=2)
        y = h + max(10, (banner - len(lines) * (max(16, min(34, w // 28)) + 6)) // 2)
        for ln in lines:
            dr.text((20, y), ln, font=f, fill=(240, 243, 250))
            y += max(16, min(34, w // 28)) + 6
        dr.rectangle((0, h, w, h + 5), fill=(232, 197, 107))
        canvas.save(out, "PNG")
    return {"ok": out.is_file(), "path": str(out), "mode": mode, "prompt": instr, "error": error,
            "text": f"Edited image ready ({mode}): {out}" + (f" (provider unavailable: {error[:80]})" if error else "")}


def reset_for_tests() -> None:
    try:
        if OUT_DIR.exists():
            for f in OUT_DIR.iterdir():
                if f.is_file():
                    f.unlink()
    except OSError:
        pass
