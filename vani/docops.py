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


def run(action: str, arg=None, extra=None) -> str:
    try:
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
