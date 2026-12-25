"""Local PDF toolkit (0.45.0): merge, split, password-protect — powered by pypdf (no AI, no uploads)."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from .vault import data_dir


def _dir() -> Path:
    d = data_dir() / "docops"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _reader(path):
    from pypdf import PdfReader
    p = Path(str(path)).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"PDF nahi mili: {p}")
    return PdfReader(str(p))


def parse_ranges(spec: str | None, total: int) -> list[tuple[int, int]]:
    """'1-2, 4, 6-' (1-based, inclusive) → [(1,2),(4,4),(6,total)]; empty = all pages."""
    total = int(total)
    if not str(spec or "").strip():
        return [(1, total)]
    out: list[tuple[int, int]] = []
    for part in re.split(r"[,\s]+", str(spec).strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d*))?", part)
        if not m:
            raise ValueError(f"Page range samajh nahi aaya: {part} (e.g. 1-2,4)")
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else (total if "-" in part or "–" in part else a)
        if not (1 <= a <= total and 1 <= b <= total and a <= b):
            raise ValueError(f"Range {part} pages 1..{total} ke andar hona chahiye.")
        out.append((a, b))
    if not out:
        raise ValueError("Koi page range nahi diya.")
    return out


def merge_pdfs(paths: list, out_path=None) -> dict:
    from pypdf import PdfWriter
    clean = [str(p).strip().strip('"') for p in (paths or []) if str(p).strip().strip('"')]
    if len(clean) < 2:
        raise ValueError("Merge ke liye kam se kam 2 PDF paths do.")
    w = PdfWriter()
    pages = 0
    for src in clean:
        r = _reader(src)
        for pg in r.pages:
            w.add_page(pg)
            pages += 1
    out = Path(out_path) if out_path else _dir() / f"merged-{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        w.write(f)
    return {"ok": True, "path": str(out), "pages": pages, "inputs": len(clean), "size": out.stat().st_size}


def split_pdf(path: str, ranges: str | None = None, out_dir=None) -> dict:
    from pypdf import PdfWriter
    r = _reader(path)
    total = len(r.pages)
    if total == 0:
        raise ValueError("PDF me koi page nahi hai.")
    spans = parse_ranges(ranges, total)
    src = Path(str(path)).expanduser()
    d = Path(out_dir) if out_dir else _dir()
    d.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    files: list[str] = []
    for a, b in spans:
        w = PdfWriter()
        for i in range(a - 1, b):
            w.add_page(r.pages[i])
        label = f"p{a}" if a == b else f"p{a}-{b}"
        out = d / f"{src.stem}-{label}-{stamp}.pdf"
        with out.open("wb") as f:
            w.write(f)
        files.append(str(out))
    return {"ok": True, "files": files, "pages_in": total, "ranges": [list(x) for x in spans]}


def protect_pdf(path: str, password: str, out_path=None) -> dict:
    from pypdf import PdfWriter
    pw = str(password or "").strip()
    if len(pw) < 3:
        raise ValueError("Password kam se kam 3 characters ka do.")
    r = _reader(path)
    w = PdfWriter()
    for pg in r.pages:
        w.add_page(pg)
    try:
        w.encrypt(pw, algorithm="AES-128")
    except Exception:
        w.encrypt(pw)
    src = Path(str(path)).expanduser()
    out = Path(out_path) if out_path else _dir() / f"{src.stem}-locked-{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        w.write(f)
    return {"ok": True, "path": str(out), "pages": len(r.pages), "encrypted": True, "size": out.stat().st_size}


def compress_pdf(path: str, out_path=None) -> dict:
    """0.46.0: lossless-ish content-stream compression (pypdf) → smaller PDF; keeps pages/text."""
    from pypdf import PdfWriter
    r = _reader(path)
    src = Path(str(path)).expanduser()
    w = PdfWriter()
    for pg in r.pages:
        try:
            pg.compress_content_streams()
        except Exception:
            pass
        w.add_page(pg)
    try:
        w.compress_identical_objects(remove_identicals=True, remove_orphans=True)
    except Exception:
        pass
    out = Path(out_path) if out_path else _dir() / f"{src.stem}-compressed-{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("wb") as f:
        w.write(f)
    before, after = src.stat().st_size, out.stat().st_size
    return {"ok": True, "path": str(out), "pages": len(r.pages), "before": before, "after": after,
            "saved_pct": round(max(0.0, (1 - after / max(1, before)) * 100.0), 1)}


def images_to_pdf(paths: list, out_path=None) -> dict:
    """0.46.0: combine JPG/PNG images into one A4 PDF (ReportLab, local)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    clean = [str(p).strip().strip('"') for p in (paths or []) if str(p).strip().strip('"')]
    if not clean:
        raise ValueError("Kam se kam ek image path do.")
    pw, ph = A4
    out = Path(out_path) if out_path else _dir() / f"images-{time.strftime('%Y%m%d-%H%M%S')}.pdf"
    out.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(out), pagesize=A4)
    n = 0
    for p in clean:
        ip = Path(p).expanduser()
        if not ip.is_file():
            raise FileNotFoundError(f"Image nahi mili: {ip}")
        img = ImageReader(str(ip))
        iw, ih = img.getSize()
        margin = 30
        scale = min((pw - 2 * margin) / float(iw), (ph - 2 * margin) / float(ih))
        w, h = iw * scale, ih * scale
        c.drawImage(img, (pw - w) / 2.0, (ph - h) / 2.0, width=w, height=h, preserveAspectRatio=True, mask="auto")
        c.showPage()
        n += 1
    c.save()
    return {"ok": True, "path": str(out), "images": n, "size": out.stat().st_size}


def ocr_pdf(path: str, ocr_fn=None, out_path=None, max_pages: int = 8) -> dict:
    """0.46.0: OCR a scanned PDF page by page (pypdfium2 render → existing vision.ocr_image) → text file."""
    import os
    import tempfile
    import pypdfium2 as pdfium
    src = Path(str(path)).expanduser()
    if not src.is_file():
        raise FileNotFoundError(f"PDF nahi mili: {src}")
    if ocr_fn is None:
        from . import vision
        ocr_fn = vision.ocr_image
    pdf = pdfium.PdfDocument(str(src))
    total = len(pdf)
    pages = []
    tmpd = Path(tempfile.mkdtemp(prefix="deep-ocrpdf-"))
    try:
        for i in range(min(int(max_pages), total)):
            img = pdf[i].render(scale=2.0).to_pil()
            ip = tmpd / f"page-{i + 1}.png"
            img.save(ip)
            res = ocr_fn(str(ip)) or {}
            text = res.get("text") if isinstance(res, dict) else str(res)
            pages.append(f"## Page {i + 1}\n" + str(text or "").strip())
        try:
            pdf.close()
        except Exception:
            pass
    finally:
        for f in tmpd.glob("*"):
            try:
                f.unlink()
            except OSError:
                pass
        try:
            tmpd.rmdir()
        except OSError:
            pass
    out = Path(out_path) if out_path else _dir() / f"{src.stem}-ocr-{time.strftime('%Y%m%d-%H%M%S')}.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    body = "\n\n".join(pages).strip() + "\n"
    out.write_text(body, encoding="utf-8")
    return {"ok": True, "path": str(out), "pages": total, "ocr_pages": len(pages), "chars": len(body)}


def run(action: str, arg=None, extra=None) -> str:
    try:
        if action == "compress":
            res = compress_pdf(str(arg), extra)
            return (f"PDF compressed: {res['pages']} pages · {res['before']:,} → {res['after']:,} bytes "
                    f"({res['saved_pct']}% saved) → {res['path']}")
        if action == "images2pdf":
            res = images_to_pdf(arg if isinstance(arg, list) else [arg], extra)
            return f"Images → PDF: {res['images']} image(s) · {res['size']:,} bytes → {res['path']}"
        if action == "ocrpdf":
            res = ocr_pdf(str(arg))
            return f"OCR PDF: {res['ocr_pages']}/{res['pages']} page(s) → {res['chars']} chars → {res['path']}"
        if action == "merge":
            res = merge_pdfs(arg if isinstance(arg, list) else [arg, extra])
            return f"Merged {res['inputs']} PDFs → {res['pages']} pages · {res['path']}"
        if action == "split":
            res = split_pdf(str(arg), str(extra) if extra else None)
            return f"Split {res['pages_in']}-page PDF → {len(res['files'])} file(s): " + ", ".join(Path(x).name for x in res["files"]) + f" · folder {Path(res['files'][0]).parent}"
        if action == "protect":
            res = protect_pdf(str(arg), str(extra))
            return f"Password-protected PDF ({res['pages']} pages) → {res['path']}"
    except Exception as e:
        return f"PDF {action} failed: {type(e).__name__}: {str(e)[:160]}"
    return "Unknown PDF action (merge | split | protect)."
