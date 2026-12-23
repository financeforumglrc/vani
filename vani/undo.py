"""Undoable local file operations: move, rename, copy, delete (backed up) and organize Downloads.

Every operation backs up the affected paths under %LOCALAPPDATA%\\Vani\\undo before changing anything, so
"undo" (or "undo last file operation") restores the previous files. Only the last 25 transactions are kept.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from .vault import data_dir

UNDO_DIR = data_dir() / "undo"
MANIFEST = UNDO_DIR / "transactions.json"
MAX_TX = 25

_CATEGORIES = [
    ("PDFs", {".pdf"}),
    ("Documents", {".doc", ".docx", ".txt", ".md", ".rtf", ".odt", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"}),
    ("Images", {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic"}),
    ("Archives", {".zip", ".rar", ".7z", ".tar", ".gz"}),
    ("Audio", {".mp3", ".wav", ".m4a", ".flac", ".ogg"}),
    ("Video", {".mp4", ".mkv", ".avi", ".mov", ".webm"}),
    ("Installers", {".exe", ".msi"}),
    ("Code", {".py", ".js", ".ts", ".tsx", ".json", ".html", ".css", ".ipynb"}),
]


def downloads_dir() -> Path:
    env = os.environ.get("VANI_DOWNLOADS_DIR")
    return Path(env) if env else Path.home() / "Downloads"


def _load() -> dict:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("transactions"), list):
            return data
    except Exception:
        pass
    return {"transactions": []}


def _save(data: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    tmp = MANIFEST.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, MANIFEST)


def _tx_dir(tx_id: str) -> Path:
    return UNDO_DIR / tx_id


# ---------------- snapshot engine ----------------
def begin(label: str, paths: list[Path]) -> dict:
    tx_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    items_dir = _tx_dir(tx_id) / "items"
    items, seen = [], set()
    for n, p in enumerate(paths):
        p = Path(p)
        key = str(p).lower()
        if key in seen:
            continue
        seen.add(key)
        existed = p.exists()
        backup = ""
        if existed:
            target = items_dir / str(n)
            target.mkdir(parents=True, exist_ok=True)
            backup_path = target / p.name
            if p.is_dir():
                shutil.copytree(p, backup_path, symlinks=True)
            else:
                shutil.copy2(p, backup_path)
            backup = str(backup_path)
        items.append({"path": str(p), "existed": existed, "backup": backup, "is_dir": bool(existed and p.is_dir())})
    return {"id": tx_id, "label": label, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "items": items}


def commit(tx: dict) -> None:
    data = _load()
    data["transactions"].append(tx)
    while len(data["transactions"]) > MAX_TX:
        old = data["transactions"].pop(0)
        shutil.rmtree(_tx_dir(old.get("id", "")), ignore_errors=True)
    _save(data)


def _restore(tx: dict) -> None:
    for it in reversed(tx.get("items", [])):
        p = Path(it["path"])
        if it.get("existed"):
            if p.exists():
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
            p.parent.mkdir(parents=True, exist_ok=True)
            src = Path(it["backup"])
            if src.is_dir() or it.get("is_dir"):
                shutil.copytree(src, p, symlinks=True)
            else:
                shutil.copy2(src, p)
        elif p.exists():
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()


def undo_last() -> dict | None:
    data = _load()
    txs = data.get("transactions", [])
    if not txs:
        return None
    tx = txs.pop()
    try:
        _restore(tx)
    except Exception:
        txs.append(tx)  # keep it so the user can retry
        raise
    data["transactions"] = txs
    _save(data)
    shutil.rmtree(_tx_dir(tx.get("id", "")), ignore_errors=True)
    return tx


def list_transactions(limit: int = 10) -> list[dict]:
    return [{"id": t.get("id"), "label": t.get("label"), "time": t.get("time"), "items": len(t.get("items", []))}
            for t in reversed(_load().get("transactions", [])[-limit:])]


# ---------------- path helpers ----------------
def _expand(text: str) -> Path:
    return Path(os.path.expandvars(os.path.expanduser((text or "").strip().strip("\"'"))))  # type: ignore[arg-type]


def resolve_src(text: str) -> Path:
    p = _expand(text)
    if p.exists() or p.is_absolute():
        return p
    for cand in (downloads_dir() / p, Path.home() / p):
        if cand.exists():
            return cand
    return downloads_dir() / p


def _dest_for(dst_text: str, src: Path | None = None) -> Path:
    d = _expand(dst_text)
    if d.is_absolute():
        return d
    for base in (Path.home(), downloads_dir()):
        if (base / d).is_dir():
            return base / d
    return downloads_dir() / d


def _unique(base: Path) -> Path:
    if not base.exists():
        return base
    for n in range(2, 500):
        cand = base.with_name(f"{base.stem} ({n}){base.suffix}")
        if not cand.exists():
            return cand
    raise FileExistsError(f"{base} already exists")


# ---------------- operations ----------------
def move(src: str, dst: str) -> str:
    sp = resolve_src(src)
    if not sp.exists():
        return f"FAILED: file not found: {sp}"
    dest = _dest_for(dst, sp)
    # "move file a.pdf to Archive" (no extension, not existing) means a folder; a folder source keeps its name
    as_dir = dest.is_dir() or (not dest.exists() and not sp.is_dir() and not dest.suffix)
    final = dest / sp.name if as_dir else dest
    if final.exists():
        return f"FAILED: {final} already exists, so nothing was overwritten."
    if final == sp:
        return "That is already the same place."
    tx = begin(f"Move {sp.name}", [sp, final])
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sp), str(final))
    except Exception as e:
        _restore(tx)
        shutil.rmtree(_tx_dir(tx["id"]), ignore_errors=True)
        return f"FAILED: could not move {sp.name}: {str(e)[:120]}"
    commit(tx)
    return f"Moved {sp.name} to {final}. Say 'undo' to revert."


def rename(src: str, new_name: str) -> str:
    sp = resolve_src(src)
    if not sp.exists():
        return f"FAILED: file not found: {sp}"
    raw = (new_name or "").strip().strip("\"'")
    p = _expand(raw)
    final = p if (p.is_absolute() or "/" in raw or "\\" in raw) else sp.with_name(raw)
    if final.exists():
        return f"FAILED: {final} already exists, so nothing was overwritten."
    if final == sp:
        return "That is already its name."
    tx = begin(f"Rename {sp.name}", [sp, final])
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sp), str(final))
    except Exception as e:
        _restore(tx)
        shutil.rmtree(_tx_dir(tx["id"]), ignore_errors=True)
        return f"FAILED: could not rename {sp.name}: {str(e)[:120]}"
    commit(tx)
    return f"Renamed {sp.name} to {final.name}. Say 'undo' to revert."


def copy(src: str, dst: str) -> str:
    sp = resolve_src(src)
    if not sp.exists():
        return f"FAILED: file not found: {sp}"
    dest = _dest_for(dst, sp)
    as_dir = dest.is_dir() or (not dest.exists() and not sp.is_dir() and not dest.suffix)
    final = dest / sp.name if as_dir else dest
    if final.exists():
        return f"FAILED: {final} already exists, so nothing was overwritten."
    tx = begin(f"Copy {sp.name}", [final])
    try:
        final.parent.mkdir(parents=True, exist_ok=True)
        if sp.is_dir():
            shutil.copytree(sp, final)
        else:
            shutil.copy2(sp, final)
    except Exception as e:
        _restore(tx)
        shutil.rmtree(_tx_dir(tx["id"]), ignore_errors=True)
        return f"FAILED: could not copy {sp.name}: {str(e)[:120]}"
    commit(tx)
    return f"Copied {sp.name} to {final}. Say 'undo' to revert."


def delete(path: str) -> str:
    sp = resolve_src(path)
    if not sp.exists():
        return f"FAILED: file not found: {sp}"
    if sp == Path(sp.anchor) or sp == Path.home():
        return "FAILED: refusing to delete a drive root or your home folder."
    tx = begin(f"Delete {sp.name}", [sp])
    try:
        if sp.is_dir():
            shutil.rmtree(sp)
        else:
            sp.unlink()
    except Exception as e:
        _restore(tx)
        shutil.rmtree(_tx_dir(tx["id"]), ignore_errors=True)
        return f"FAILED: could not delete {sp.name}: {str(e)[:120]}"
    commit(tx)
    return f"Deleted {sp.name} (backup kept). Say 'undo' to restore it."


def organize_downloads(folder: str | Path | None = None) -> str:
    dl = Path(folder) if folder else downloads_dir()
    if not dl.is_dir():
        return f"FAILED: Downloads folder not found: {dl}"
    plan: list[tuple[Path, Path, str]] = []
    counts: dict[str, int] = {}
    for f in sorted(dl.iterdir()):
        if not f.is_file() or f.name.startswith((".", "~$")):
            continue
        ext = f.suffix.lower()
        cat = next((name for name, exts in _CATEGORIES if ext in exts), "Other")
        folder_path = dl / cat
        target = _unique(folder_path / f.name)
        plan.append((f, target, cat))
        counts[cat] = counts.get(cat, 0) + 1
    if not plan:
        return "Downloads is already tidy — there are no loose files to organize."
    paths = []
    for src, dst, _ in plan:
        paths.extend([src, dst])
    tx = begin("Organize Downloads", paths)
    moved = 0
    try:
        for src, dst, _ in plan:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            moved += 1
    except Exception as e:
        _restore(tx)
        shutil.rmtree(_tx_dir(tx["id"]), ignore_errors=True)
        return f"FAILED after {moved} moves; all files restored: {str(e)[:120]}"
    commit(tx)
    summary = ", ".join(f"{k} ({v})" for k, v in sorted(counts.items()))
    return f"Organized {moved} file(s) in {dl.name}: {summary}. Say 'undo' to revert."
