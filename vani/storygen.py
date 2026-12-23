"""Local story / meme generator (0.18.0): everything stays on this PC, nothing is uploaded.

- ``make_scrapbook`` builds a local HTML storybook from photos in Pictures + Deep's owner facts and recent tasks.
- ``make_meme`` puts a caption on the newest photo (or a generated gradient card) and saves a PNG.
"""
from __future__ import annotations

import html
import os
import re
import time
from pathlib import Path

from .vault import data_dir

OUT_DIR = data_dir() / "scrapbook"
PICTURE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")

_CAPTIONS = [
    "Woh moment jab sab kuch plan ke hisaab se chala… ek baar hi sahi!",
    "Mehnat meri, credit bhi mera — bas screenshot lena reh gaya.",
    "Deep ka favourite frame: kaam ke beech chai ka pehla sip.",
    "Is photo me ek kahani hai — aur wo kahani sirf maine yaad rakhi.",
    "Life ka os update: thoda slow, par bilkul stable.",
    "Aaj ka mood: productivity 100%, excuses 0%.",
]


def picture_dirs() -> list[Path]:
    home = Path.home()
    dirs = [home / "Pictures", home / "OneDrive" / "Pictures", home / "Desktop", home / "OneDrive" / "Desktop"]
    out = []
    for d in dirs:
        try:
            if d.is_dir() and d not in out:
                out.append(d)
        except OSError:
            continue
    return out


def find_pictures(limit: int = 12) -> list[Path]:
    found: list[tuple[float, Path]] = []
    for d in picture_dirs():
        try:
            for p in d.rglob("*"):
                if p.is_file() and p.suffix.lower() in PICTURE_EXTS:
                    try:
                        found.append((p.stat().st_mtime, p))
                    except OSError:
                        pass
        except Exception:
            continue
    found.sort(key=lambda x: -x[0])
    seen, out = set(), []
    for _m, p in found:
        if p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= max(1, int(limit)):
            break
    return out


def make_scrapbook(title: str = "", limit: int = 8) -> dict:
    """Create a local HTML storybook from recent photos + owner memories. Returns {ok, path, photos, text}."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pics = find_pictures(limit)
    name = "Owner"
    facts: list[str] = []
    try:
        from . import owner
        name = owner.OWNER_NAME
        facts = [str(v) for v in list(owner.OWNER_FACTS.values())[:4]]
    except Exception:
        pass
    tasks: list[str] = []
    try:
        from . import dashboard
        tasks = [t.get("command", "") for t in dashboard.recent_tasks(limit=5) if t.get("command")]
    except Exception:
        pass
    title = (title or f"{name} ki Local Storybook").strip()[:80]
    pages = []
    for i, p in enumerate(pics):
        cap = _CAPTIONS[i % len(_CAPTIONS)]
        pages.append(
            f'<section class="page"><img src="{html.escape(p.as_uri(), quote=True)}" alt="photo">'
            f'<div class="cap"><span class="n">#{i + 1}</span> {html.escape(cap)}</div>'
            f'<div class="file">{html.escape(str(p.name))}</div></section>')
    if not pages:
        pages.append('<section class="page"><div class="empty">Pictures folder me koi photo nahi mili — '
                     'koi photo add karo aur phir se bolo "make a story from my photos".</div></section>')
    facts_html = "".join(f"<li>{html.escape(f[:180])}</li>" for f in facts) or "<li>Deep ka local memory</li>"
    tasks_html = "".join(f"<li>{html.escape(t[:120])}</li>" for t in tasks) or "<li>Abhi koi task record nahi</li>"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{margin:0;background:#070b14;color:#e5e7eb;font:15px/1.6 Segoe UI,system-ui,sans-serif}}
header{{padding:28px 24px;background:linear-gradient(120deg,#111c33,#1a2548);border-bottom:1px solid #22314f}}
h1{{margin:0;color:#e8c56b;font-size:26px}} .muted{{color:#8b9bb4;font-size:13px}} main{{max-width:980px;margin:auto;padding:22px}}
.page{{background:#0f1729;border:1px solid #22314f;border-radius:18px;padding:16px;margin:0 0 18px}}
.page img{{width:100%;max-height:560px;object-fit:contain;border-radius:12px;background:#081020}}
.cap{{margin-top:10px;font-size:16px}} .cap .n{{color:#e8c56b;font-weight:700}} .file{{color:#8b9bb4;font-size:12px;margin-top:2px}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:14px;margin:0 0 18px}} @media(max-width:700px){{.grid{{grid-template-columns:1fr}}}}
.card{{background:#0f1729;border:1px solid #22314f;border-radius:16px;padding:14px}} ul{{margin:6px 0;padding-left:18px}}
.empty{{padding:60px 20px;text-align:center;color:#8b9bb4}}</style></head><body>
<header><h1>{html.escape(title)}</h1><div class="muted">Local scrapbook · {len(pics)} photo(s) · {time.strftime('%d %b %Y, %H:%M')} · sab kuch is PC par, kuch upload nahi hua</div></header>
<main><div class="grid"><div class="card"><b>Owner memory</b><ul>{facts_html}</ul></div>
<div class="card"><b>Recent Deep tasks</b><ul>{tasks_html}</ul></div></div>{''.join(pages)}</main></body></html>"""
    path = OUT_DIR / f"story-{time.strftime('%Y%m%d-%H%M%S')}.html"
    path.write_text(page, encoding="utf-8")
    text = (f"Local storybook ban gayi: {len(pics)} photo(s) ke saath — {path}"
            if pics else f"Photo nahi mili, phir bhi storybook bana di: {path}")
    return {"ok": True, "path": str(path), "photos": len(pics), "text": text}


def _load_font(size: int, text: str = ""):
    """Pick a font that can render the caption: Nirmala UI for Devanagari (Hindi), Arial Bold otherwise."""
    from PIL import ImageFont
    cands = []
    if re.search(r"[\u0900-\u097F]", text or ""):
        cands += [r"C:\Windows\Fonts\NirmalaB.ttf", r"C:\Windows\Fonts\Nirmala.ttf", r"C:\Windows\Fonts\Mangalb.ttf"]
    cands += [r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\arial.ttf"]
    for path in cands:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words, lines, cur = str(text or "").split(), [], ""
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
    if cur:
        lines.append(cur)
    return lines[:5] or [""]


def make_meme(caption: str, image: str | Path | None = None, top_text: str = "") -> dict:
    """Create a local meme PNG (newest photo or gradient background) with caption text. Returns {ok, path, text}."""
    from PIL import Image, ImageDraw
    cap = re.sub(r"\s+", " ", str(caption or "").strip())[:120]
    if not cap:
        raise ValueError("Caption bolo, e.g. 'make a meme: monday mornings'.")
    src = None
    if image:
        p = Path(image).expanduser()
        if not p.is_file():
            raise ValueError(f"Image not found: {p}")
        src = p
    else:
        pics = [p for p in find_pictures(3) if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")]
        if pics:
            src = pics[0]
    if src is not None:
        try:
            img = Image.open(src).convert("RGB")
        except Exception:
            img = None
    else:
        img = None
    W, H = 800, 600
    if img is None:
        img = Image.new("RGB", (W, H))
        px = img.load()
        for y in range(H):
            for x in range(0, W, 4):
                c = (int(15 + 40 * x / W + y * 0.02), int(23 + 30 * y / H), int(51 + 50 * y / H))
                for k in range(4):
                    if x + k < W:
                        px[x + k, y] = c
    else:
        # cover-crop to 800x600
        w, h = img.size
        scale = max(W / w, H / h)
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        left, top = (img.width - W) // 2, (img.height - H) // 2
        img = img.crop((left, top, left + W, top + H))
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img, "RGBA")
    all_text = f"{top_text or ''} {cap}"
    font = _load_font(36, all_text)
    sfont = _load_font(30, all_text)
    if top_text.strip():
        lines = _wrap(draw, top_text.strip()[:80], sfont, W - 60)
        bh = 16 + len(lines) * 38
        draw.rectangle([0, 0, W, bh], fill=(0, 0, 0, 165))
        y = 8
        for ln in lines:
            draw.text((28, y), ln, font=sfont, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
            y += 38
    lines = _wrap(draw, cap, font, W - 60)
    bh = 26 + len(lines) * 44
    draw.rectangle([0, H - bh, W, H], fill=(0, 0, 0, 180))
    y = H - bh + 12
    for ln in lines:
        draw.text((28, y), ln, font=font, fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0))
        y += 44
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"meme-{time.strftime('%Y%m%d-%H%M%S')}.png"
    img.save(path, "PNG")
    src_txt = f"photo {src.name}" if src is not None else "generated card"
    return {"ok": True, "path": str(path), "text": f"Local meme ban gaya ({src_txt}): {path}"}
