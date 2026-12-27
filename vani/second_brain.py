"""Deep Second Brain: local searchable index of notes, PDFs, documents, text files and Chrome history.

Stored only on this PC in %LOCALAPPDATA%\\Vani\\second_brain.db (SQLite FTS5). No content leaves the PC and
searching costs zero model tokens. PDF text comes from pypdf; pages without a text layer (scanned/image PDFs)
are rendered with pypdfium2 and recognized locally with Windows OCR (winocr, English). Uploaded PDFs are saved
encrypted with Windows DPAPI (same user only). .docx is read from its XML.
"""
from __future__ import annotations

import base64
import hashlib
import html as _html
import io
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

from .vault import data_dir

DB = data_dir() / "second_brain.db"
UPLOADS = data_dir() / "brain_uploads"
MAX_UPLOAD_BYTES = 30 * 1024 * 1024
MAX_BYTES = 5 * 1024 * 1024
MAX_FILES = 3000
MAX_PDF_PAGES = 80
MAX_OCR_PAGES = 20
TEXT_EXTS = {".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json", ".jsonl", ".log", ".py", ".js", ".ts",
             ".tsx", ".jsx", ".html", ".htm", ".xml", ".yaml", ".yml", ".tex", ".ini", ".cfg", ".toml", ".sql"}
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".pytest_cache", "AppData", "$Recycle.Bin",
             "Windows", "Program Files", "Program Files (x86)", "ProgramData", ".cache", "dist", "build"}
_STOP = {"the", "and", "for", "with", "from", "that", "this", "what", "where", "when", "which", "about", "did",
         "does", "do", "my", "me", "i", "a", "an", "of", "on", "in", "to", "is", "are", "was", "were", "read",
         "see", "say", "says", "write", "wrote", "save", "saved", "find", "search", "look", "up", "notes", "files",
         "documents", "second", "brain", "please", "tell", "know", "anything", "something"}


def default_roots() -> list[Path]:
    env = os.environ.get("VANI_BRAIN_DIRS")
    if env:
        return [Path(p) for p in env.split(os.pathsep) if p.strip()]
    home = Path.home()
    roots = [data_dir() / "notes", data_dir() / "plugins"]
    for name in ("Documents", "Downloads", "Desktop", "OneDrive/Desktop", "OneDrive/Documents"):
        p = home / name
        if p.is_dir() and p not in roots:
            roots.append(p)
    return roots


def _connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS docs (path TEXT PRIMARY KEY, title TEXT, kind TEXT, source TEXT, "
                "mtime REAL, size INTEGER, indexed_at REAL, sha TEXT, text TEXT)")
    con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(path UNINDEXED, title, text, tokenize='unicode61')")
    con.execute("CREATE TABLE IF NOT EXISTS sources (value TEXT PRIMARY KEY, kind TEXT, title TEXT, tag TEXT, "
                "added REAL, last_indexed REAL, status TEXT, detail TEXT)")
    return con


# ---------------- text extraction ----------------
def _clean(text: str) -> str:
    return re.sub(r"[ \t]+", " ", re.sub(r"\n{3,}", "\n\n", text or "")).strip()


GITHUB_TOKEN_FILE = data_dir() / "github_token.dat"
_TOKEN_MAGIC = b"DEEPTKN1\n"
OCR_MIN_TEXT = 20
_PDF_MAGIC = b"DEEPPDF1\n"


def _dpapi():
    try:
        import win32crypt
        return win32crypt
    except Exception:
        return None


def _protect_pdf_bytes(data: bytes) -> tuple[bytes, bool]:
    """Encrypt uploaded PDF bytes with Windows DPAPI (same Windows user only). Plain fallback if unavailable."""
    api = _dpapi()
    if api is not None:
        try:
            blob = api.CryptProtectData(data, "Deep Second Brain PDF", None, None, None, 0)
            return _PDF_MAGIC + bytes(blob), True
        except Exception as e:
            print(f"[brain] PDF encryption unavailable: {type(e).__name__}: {str(e)[:80]}")
    return data, False


def _unprotect_pdf_bytes(raw: bytes) -> bytes:
    if raw.startswith(_PDF_MAGIC):
        api = _dpapi()
        if api is None:
            raise RuntimeError("this PDF is protected with Windows DPAPI, which is not available here")
        return bytes(api.CryptUnprotectData(raw[len(_PDF_MAGIC):], None, None, None, 0)[1])
    return raw


def _is_pdf_file(path: Path) -> bool:
    n = path.name.lower()
    return n.endswith(".pdf") or n.endswith(".pdf.enc")


def _ocr_pdf_page(doc, index: int) -> str:
    """OCR one rendered PDF page locally with Windows' built-in OCR (winocr)."""
    import winocr
    page = doc[index]
    try:
        bitmap = page.render(scale=2.0)
        try:
            image = bitmap.to_pil()
        finally:
            try:
                bitmap.close()
            except Exception:
                pass
    finally:
        try:
            page.close()
        except Exception:
            pass
    res = winocr.recognize_pil_sync(image, "en")
    text = res.get("text") if isinstance(res, dict) else ""
    return _clean(text or "")


def _pdf_units_meta(path: Path) -> tuple[list[tuple[str, str, str, str]], int]:
    """([(doc_path, title, kind, text)] one unit per page with text, OCR'd page count).

    Text comes from pypdf. Pages without a text layer (scanned/image PDFs) are rendered with pypdfium2 and
    recognized with Windows OCR (winocr), up to MAX_OCR_PAGES pages — all local, no web or AI service."""
    from pypdf import PdfReader
    raw = Path(path).read_bytes()
    data = _unprotect_pdf_bytes(raw)
    reader = PdfReader(io.BytesIO(data))
    texts: list[str] = []
    for page in reader.pages[:MAX_PDF_PAGES]:
        try:
            text = _clean(page.extract_text() or "")
        except Exception:
            text = ""
        texts.append(text)
    ocr_used = 0
    need_ocr = [i for i, t in enumerate(texts) if len(t) < OCR_MIN_TEXT]
    if need_ocr:
        try:
            import pypdfium2 as pdfium
            doc = pdfium.PdfDocument(data)
            try:
                for i in need_ocr[:MAX_OCR_PAGES]:
                    try:
                        text = _ocr_pdf_page(doc, i)
                    except Exception as e:
                        print(f"[brain] OCR page {i + 1} failed: {type(e).__name__}: {str(e)[:80]}")
                        continue
                    if len(text) >= OCR_MIN_TEXT:
                        texts[i] = text
                        ocr_used += 1
            finally:
                try:
                    doc.close()
                except Exception:
                    pass
        except Exception as e:
            print(f"[brain] OCR unavailable: {type(e).__name__}: {str(e)[:100]}")
    units = []
    for i, text in enumerate(texts):
        if len(text) >= OCR_MIN_TEXT:
            units.append((f"{path}#page={i + 1}", f"{path.name} (page {i + 1})", "pdf", text[:60000]))
    return units, ocr_used


def _pdf_units(path: Path) -> list[tuple[str, str, str, str]]:
    """[(doc_path, title, kind, text)] one unit per page with text (text layer or local OCR)."""
    return _pdf_units_meta(path)[0]


def _docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    return _clean(_html.unescape(text))


def _html_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", raw)
    return _clean(_html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw)))


def extract_units(path: Path) -> list[tuple[str, str, str, str]]:
    """Text units for one file: [(doc_path, title, kind, text)]."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".pdf":
        return _pdf_units(p)
    if ext == ".docx":
        text = _docx_text(p)
        return [(str(p), p.name, "docx", text[:200000])] if text else []
    if ext in (".html", ".htm"):
        text = _html_text(p)
    elif ext in TEXT_EXTS:
        text = _clean(p.read_text(encoding="utf-8", errors="replace"))
    else:
        return []
    return [(str(p), p.name, ext.lstrip(".") or "text", text[:200000])] if text else []


def _sha(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()


# ---------------- indexing ----------------
def _put(con: sqlite3.Connection, path: str, title: str, kind: str, source: str, mtime: float, size: int,
         text: str) -> bool:
    h = _sha(text)
    old = con.execute("SELECT sha FROM docs WHERE path=?", (path,)).fetchone()
    if old and old[0] == h:
        return False
    con.execute("DELETE FROM docs WHERE path=?", (path,))
    con.execute("DELETE FROM docs_fts WHERE path=?", (path,))
    con.execute("INSERT OR REPLACE INTO docs(path,title,kind,source,mtime,size,indexed_at,sha,text) VALUES(?,?,?,?,?,?,?,?,?)",
                (path, title[:300], kind, source, mtime, size, time.time(), h, text[:200000]))
    con.execute("INSERT INTO docs_fts(path,title,text) VALUES(?,?,?)", (path, title[:300], text[:200000]))
    return True


def _index_file(con: sqlite3.Connection, path: Path, source: str) -> tuple[int, int]:
    """Returns (units_added_or_updated, units_skipped_scanned_or_empty)."""
    try:
        st = path.stat()
        if st.st_size <= 0 or st.st_size > MAX_BYTES:
            return 0, 1
        units = extract_units(path)
    except Exception as e:
        print(f"[brain] skip {path}: {type(e).__name__}: {str(e)[:80]}")
        return 0, 1
    if not units:
        con.execute("DELETE FROM docs WHERE path=? OR path LIKE ?", (str(path), str(path) + "#page=%"))
        con.execute("DELETE FROM docs_fts WHERE path=? OR path LIKE ?", (str(path), str(path) + "#page=%"))
        return 0, 1
    # remove stale page units (PDF page count may have changed)
    keep = {u[0] for u in units}
    for (old,) in con.execute("SELECT path FROM docs WHERE path=? OR path LIKE ?", (str(path), str(path) + "#page=%")).fetchall():
        if old not in keep:
            con.execute("DELETE FROM docs WHERE path=?", (old,))
            con.execute("DELETE FROM docs_fts WHERE path=?", (old,))
    changed = 0
    for doc_path, title, kind, text in units:
        if _put(con, doc_path, title, kind, source, st.st_mtime, st.st_size, text):
            changed += 1
    return changed, 0


def _iter_files(roots: list[Path], max_files: int = MAX_FILES):
    seen = 0
    exts = TEXT_EXTS | {".pdf", ".docx"}
    for root in roots:
        root = Path(root)
        if not root.exists():
            continue
        if root.is_file():
            if root.suffix.lower() in exts:
                seen += 1
                yield root, root.parent
            continue
        for cur, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for name in files:
                p = Path(cur) / name
                if p.suffix.lower() not in exts or name.startswith("~$"):
                    continue
                seen += 1
                if seen > max_files:
                    return
                yield p, root


def index_paths(paths: list[str | Path] | None = None, max_files: int = MAX_FILES) -> dict:
    """Index/update documents under paths (default: notes, documents, downloads, desktop)."""
    roots = [Path(p) for p in paths] if paths else default_roots()
    con = _connect()
    stats = {"roots": [str(r) for r in roots], "files": 0, "units": 0, "skipped": 0, "removed": 0}
    seen_paths: set[str] = set()
    try:
        for p, root in _iter_files(roots, max_files):
            seen_paths.add(str(p))
            stats["files"] += 1
            changed, skipped = _index_file(con, p, f"file:{root}")
            stats["units"] += changed
            stats["skipped"] += skipped
        # remove documents whose files disappeared from the scanned roots
        if paths is None:
            for (doc_path, source) in con.execute("SELECT path, source FROM docs").fetchall():
                if not source.startswith("file:"):
                    continue
                base = doc_path.split("#page=")[0]
                if base not in seen_paths and not Path(base).exists():
                    con.execute("DELETE FROM docs WHERE path=?", (doc_path,))
                    con.execute("DELETE FROM docs_fts WHERE path=?", (doc_path,))
                    stats["removed"] += 1
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return stats


def index_history(limit: int = 8000) -> int:
    """Add recent Chrome history entries from every Chrome profile (title + URL only)."""
    from .chrome_profiles import list_profiles
    from .history import History
    h = History()
    con = _connect()
    added = 0
    try:
        con.execute("DELETE FROM docs WHERE source LIKE 'history:%'")
        con.execute("DELETE FROM docs_fts WHERE path LIKE 'history:%'")
        for prof in list_profiles():
            rows = h._load(prof.dir)[:limit]
            for url, title, visits in rows:
                path = f"history:{prof.dir}:{url}"
                text = f"{title or ''}\n{url}\nVisited {visits} time(s) in Chrome profile {prof.name}."
                if _put(con, path, title or url, "history", f"history:{prof.dir}", time.time(), 0, text):
                    added += 1
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
    return added


def index_vault() -> int:
    from . import vault
    try:
        v = vault.default_vault()
    except Exception:
        return 0
    con = _connect()
    n = 0
    try:
        con.execute("DELETE FROM docs WHERE source = 'vault'")
        con.execute("DELETE FROM docs_fts WHERE path LIKE 'vault:%'")
        for key, value in v.list_all(limit=500):
            if _put(con, f"vault:{key}", f"Memory: {key}", "memory", "vault", time.time(), 0, f"{key}: {value}"):
                n += 1
        con.commit()
    finally:
        con.close()
    return n


def ingest_text(title: str, text: str, kind: str = "note", source: str = "", key: str | None = None) -> bool:
    """Add or refresh one text note (task answer, meeting summary, OCR, study notes) in the search index."""
    body = _clean(text or "")[:200000]
    if len(body) < 3:
        return False
    path = f"deep-note://{key or (hashlib.sha1((title + body).encode('utf-8', 'replace')).hexdigest()[:16])}"
    con = _connect()
    try:
        changed = _put(con, path, (title or "Note")[:300], kind or "note", source or "deep", time.time(),
                       len(body.encode("utf-8", "replace")), body)
        con.commit()
        return changed
    finally:
        con.close()


def index_all(include_history: bool | None = None, paths: list[str | Path] | None = None) -> dict:
    if include_history is None:
        include_history = os.environ.get("VANI_BRAIN_HISTORY", "on").lower() not in ("off", "0", "false", "no")
    stats = index_paths(paths)
    stats["history"] = index_history() if include_history else 0
    stats["vault"] = index_vault()
    return stats


# ---------------- managed brain sources: PDF uploads, websites, GitHub repos, folders ----------------
def _source_tag(kind: str, value: str) -> str:
    return f"src:{kind}:{value}"


def register_source(kind: str, value: str, title: str = "", tag: str | None = None, status: str = "ok",
                    detail: str = "") -> dict:
    """Insert/update a managed source row (used by the portal and owner bootstrap)."""
    value = str(value or "").strip()
    if not value:
        raise ValueError("Source value is required.")
    tag = tag or _source_tag(kind, value)
    now = time.time()
    con = _connect()
    try:
        old = con.execute("SELECT added FROM sources WHERE value=?", (value,)).fetchone()
        con.execute("INSERT INTO sources(value,kind,title,tag,added,last_indexed,status,detail) VALUES(?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(value) DO UPDATE SET kind=excluded.kind, title=excluded.title, tag=excluded.tag, "
                    "last_indexed=excluded.last_indexed, status=excluded.status, detail=excluded.detail",
                    (value, kind, (title or value)[:200], tag, (old[0] if old else now), now, status, (detail or "")[:400]))
        con.commit()
    finally:
        con.close()
    return {"kind": kind, "value": value, "title": title or value, "tag": tag, "status": status, "detail": detail}


def list_sources() -> list[dict]:
    """Managed sources with how many indexed units each currently owns."""
    con = _connect()
    try:
        rows = con.execute("SELECT value,kind,title,tag,added,last_indexed,status,detail FROM sources "
                           "ORDER BY last_indexed DESC, added DESC").fetchall()
        out = []
        for value, kind, title, tag, added, last_indexed, status, detail in rows:
            alias = {"owner:cv": "owner-cv", "owner:website": "owner-website"}.get(tag)
            if alias:
                n = con.execute("SELECT COUNT(*) FROM docs WHERE source=? OR source=?", (tag, alias)).fetchone()[0]
            else:
                n = con.execute("SELECT COUNT(*) FROM docs WHERE source=?", (tag,)).fetchone()[0]
            out.append({"value": value, "kind": kind, "title": title, "tag": tag, "added": added,
                        "last_indexed": last_indexed, "status": status, "detail": detail or "", "docs": int(n)})
        return out
    finally:
        con.close()


def remove_source(value: str) -> dict:
    """Remove a managed source and every indexed document it owns."""
    value = str(value or "").strip()
    con = _connect()
    try:
        row = con.execute("SELECT tag,kind,title FROM sources WHERE value=?", (value,)).fetchone()
        if not row:
            return {"ok": False, "removed": 0, "error": "source not found"}
        tag, kind, title = row
        paths = [r[0] for r in con.execute("SELECT path FROM docs WHERE source=?", (tag,)).fetchall()]
        for p in paths:
            con.execute("DELETE FROM docs WHERE path=?", (p,))
            con.execute("DELETE FROM docs_fts WHERE path=?", (p,))
        # legacy/owner tag variants
        if tag == "owner:cv":
            for p in ("deep-note://owner-cv",):
                con.execute("DELETE FROM docs WHERE path=?", (p,))
                con.execute("DELETE FROM docs_fts WHERE path=?", (p,))
        if tag == "owner:website":
            for p in ("deep-note://owner-website",):
                con.execute("DELETE FROM docs WHERE path=?", (p,))
                con.execute("DELETE FROM docs_fts WHERE path=?", (p,))
        con.execute("DELETE FROM sources WHERE value=?", (value,))
        con.commit()
        return {"ok": True, "removed": len(paths), "value": value, "kind": kind, "title": title}
    finally:
        con.close()


def _http_get(url: str, headers: dict | None = None, timeout: float = 20.0) -> tuple[int, bytes, dict]:
    """Small HTTP helper (monkeypatchable in tests). Returns (status, body, headers)."""
    req = urllib.request.Request(url, headers={"User-Agent": "Deep-Assistant/0.18 (personal agent)",
                                               **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return int(r.status), r.read(3 * 1024 * 1024), dict(r.headers)
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read(600)
        except Exception:
            pass
        raise RuntimeError(f"HTTP {e.code}: {body.decode('utf-8', 'replace')[:240]}") from e


def _clean_web_text(raw: str, content_type: str = "") -> tuple[str, str]:
    """(title, readable text) from HTML or plain text."""
    title = ""
    m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
    if m:
        title = _clean(_html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))))[:200]
    body = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    text = _clean(_html.unescape(re.sub(r"(?s)<[^>]+>", " ", body)))
    if len(text) < 40:
        desc = ""
        dm = re.search(r'(?is)<meta[^>]+(?:name|property)=["\'](?:description|og:description)["\'][^>]+content=["\']([^"\']+)', raw)
        if dm:
            desc = _clean(_html.unescape(dm.group(1)))
        text = _clean((title + ". " + desc).strip()) if (title or desc) else text
    return title, text


def add_url_source(url: str, title: str = "", timeout: float = 20.0) -> dict:
    """Fetch a web page, index its readable text and remember it as a managed source."""
    url = str(url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        raise ValueError("Use a full http(s) website URL.")
    status, raw, headers = _http_get(url, timeout=timeout)
    ctype = str(headers.get("Content-Type") or headers.get("content-type") or "")
    html = raw.decode("utf-8", "replace")
    page_title, text = _clean_web_text(html, ctype)
    if len(text) < 10:
        raise ValueError("The page had no readable text (it may need a login or JavaScript).")
    tag = _source_tag("url", url)
    con = _connect()
    try:
        _put(con, f"web:{url}", (title or page_title or url)[:300], "web", tag, time.time(),
             len(text.encode("utf-8", "replace")), text[:200000])
        con.commit()
    finally:
        con.close()
    title = title or page_title or url
    register_source("url", url, title, tag=tag, status="ok", detail=f"{len(text)} chars indexed")
    return {"ok": True, "kind": "url", "value": url, "title": title, "docs": 1, "chars": len(text)}


def _github_slug(spec: str) -> str:
    s = (spec or "").strip().strip("/")
    m = re.match(r"^(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:\.git)?(?:[/?#].*)?$", s, re.I)
    if not m:
        m = re.match(r"^(?:git@github\.com:)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", s)
    if not m:
        raise ValueError("Use a GitHub repo like 'owner/repo' or https://github.com/owner/repo")
    return f"{m.group(1)}/{m.group(2)}"


def _vault_github_token() -> str:
    """GitHub token from the DPAPI-encrypted local token file (never stored in vault/search indexes)."""
    try:
        raw = GITHUB_TOKEN_FILE.read_bytes()
        if not raw.startswith(_TOKEN_MAGIC):
            return ""
        api = _dpapi()
        if api is None:
            return ""
        return bytes(api.CryptUnprotectData(raw[len(_TOKEN_MAGIC):], None, None, None, 0)[1]).decode(
            "utf-8", "replace").strip()
    except Exception:
        return ""


def github_token(explicit: str | None = None) -> str:
    """Token for GitHub API calls: explicit argument, VANI_GITHUB_TOKEN env, or the encrypted local token file."""
    if explicit:
        return explicit
    env = (os.environ.get("VANI_GITHUB_TOKEN") or "").strip()
    return env or _vault_github_token()


def set_github_token(token: str) -> bool:
    """Save a GitHub token encrypted with Windows DPAPI (same user only); empty text clears it."""
    tok = str(token or "").strip()
    if not tok:
        return clear_github_token()
    if len(tok) > 400 or re.search(r"\s", tok):
        raise ValueError("That does not look like a GitHub token (no spaces, max 400 characters).")
    api = _dpapi()
    if api is None:
        raise ValueError("Windows DPAPI is not available to store a GitHub token securely on this PC.")
    blob = _TOKEN_MAGIC + bytes(api.CryptProtectData(tok.encode("utf-8"), "Deep GitHub token", None, None, None, 0))
    GITHUB_TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    GITHUB_TOKEN_FILE.write_bytes(blob)
    return True


def clear_github_token() -> bool:
    try:
        if GITHUB_TOKEN_FILE.exists():
            GITHUB_TOKEN_FILE.unlink()
            return True
    except OSError:
        pass
    return False


def github_token_status() -> dict:
    """Whether a GitHub token is configured and where it comes from (never returns the token)."""
    env = bool((os.environ.get("VANI_GITHUB_TOKEN") or "").strip())
    local = bool(_vault_github_token())
    return {"configured": bool(env or local), "source": "env" if env else ("encrypted file" if local else "")}


def add_github_repo(spec: str, token: str | None = None, timeout: float = 20.0, max_files: int = 16) -> dict:
    """Index a public (or token-accessible) GitHub repo into the local Second Brain.

    Uses GitHub's REST API for repo metadata, README and the file tree, then fetches up to ``max_files``
    small text/code/doc files from raw.githubusercontent.com. No AI model is called."""
    slug = _github_slug(spec)
    token = github_token(token)
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    def api(path: str) -> tuple[int, bytes, dict]:
        return _http_get("https://api.github.com" + path, headers=headers, timeout=timeout)

    _st, raw_meta, _h = api(f"/repos/{slug}")
    try:
        meta = json.loads(raw_meta.decode("utf-8", "replace"))
    except Exception as e:
        raise ValueError(f"GitHub returned an invalid repo response for {slug}: {str(e)[:80]}") from e
    if not isinstance(meta, dict) or not meta.get("full_name"):
        raise ValueError(f"GitHub repo not found: {slug}")
    title = meta.get("full_name") or slug
    branch = meta.get("default_branch") or "main"
    desc = meta.get("description") or ""
    meta_text = (f"Repository: {title}\nURL: {meta.get('html_url') or 'https://github.com/' + slug}\n"
                 f"Description: {desc}\nLanguage: {meta.get('language') or ''}\n"
                 f"Stars: {meta.get('stargazers_count', 0)} | Forks: {meta.get('forks_count', 0)} | "
                 f"Branch: {branch}\nTopics: {', '.join(meta.get('topics') or [])}\n"
                 f"Homepage: {meta.get('homepage') or ''}")
    tag = _source_tag("github", f"https://github.com/{title}")
    docs: list[tuple[str, str, str, str]] = [(f"github:{title}:meta", f"{title} — repository info", "github-meta", meta_text)]
    # README (API gives decoded content; fallback to raw)
    readme = ""
    try:
        _s, rb, _h2 = api(f"/repos/{slug}/readme")
        info = json.loads(rb.decode("utf-8", "replace"))
        if isinstance(info, dict) and info.get("content"):
            readme = base64.b64decode(info["content"]).decode("utf-8", "replace")
            readme_name = info.get("name") or "README.md"
    except Exception:
        pass
    if not readme:
        for name in ("README.md", "README.rst", "readme.md"):
            try:
                _s, rb, _h2 = _http_get(f"https://raw.githubusercontent.com/{slug}/{branch}/{name}", timeout=timeout)
                readme = rb.decode("utf-8", "replace")
                readme_name = name
                break
            except Exception:
                continue
    if readme:
        docs.append((f"github:{title}:{readme_name}", f"{title} — {readme_name}", "github-readme",
                     _clean(readme)[:60000]))
    # File tree
    tree: list[dict] = []
    try:
        _s, tb, _h3 = api(f"/repos/{slug}/git/trees/{urllib.parse.quote(branch)}?recursive=1")
        info = json.loads(tb.decode("utf-8", "replace"))
        tree = [x for x in (info.get("tree") or []) if x.get("type") == "blob"]
    except Exception:
        tree = []
    if tree:
        listed = [str(x.get("path") or "") for x in tree if x.get("path")]
        docs.append((f"github:{title}:FILES", f"{title} — file list", "github-files",
                     "Repository files:\n" + "\n".join(listed[:1200])))
    # Pick small text/code/docs files (skip lockfiles, bundles, node_modules, build output)
    exts = {".md", ".txt", ".rst", ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".yml", ".yaml", ".toml", ".ini",
            ".cfg", ".html", ".css", ".sql", ".c", ".cpp", ".h", ".java", ".go", ".rs", ".sh", ".ps1", ".bat"}
    skip_parts = {"node_modules", "dist", "build", ".git", "venv", ".venv", "__pycache__", "package-lock.json",
                  "yarn.lock", "pnpm-lock.yaml", "vendor", "coverage", ".next", "out"}
    picked = []
    for x in tree:
        path = str(x.get("path") or "")
        low = path.lower()
        base = low.rsplit("/", 1)[-1]
        if not path or base in skip_parts or any(part.lower() in skip_parts for part in path.split("/")[:-1]):
            continue
        if Path(low).suffix not in exts or int(x.get("size") or 0) > 60000:
            continue
        if low.endswith((".min.js", ".min.css", ".map", "package-lock.json")):
            continue
        picked.append(path)
    # Prefer docs/config/entry files over deep tests/examples, preserve repo order otherwise
    def rank(p: str) -> tuple:
        lp = p.lower()
        primary = lp in ("package.json", "pyproject.toml", "requirements.txt", "setup.py", "cargo.toml",
                         "go.mod", "dockerfile") or lp.startswith(("docs/", "src/", "app/", "lib/")) \
            or lp.endswith((".md", ".toml", ".yml", ".yaml"))
        return (0 if primary else 1, p.count("/"), len(p))
    picked = sorted(picked, key=rank)[:max(0, int(max_files))]
    fetched = 0
    for path in picked:
        try:
            _s, fb, _h4 = _http_get(f"https://raw.githubusercontent.com/{slug}/{branch}/"
                                    + urllib.parse.quote(path, safe="/"), timeout=timeout)
            text = _clean(fb.decode("utf-8", "replace"))
            if len(text) < 5:
                continue
            docs.append((f"github:{title}:{path}", f"{title} — {path}", "github-file", text[:60000]))
            fetched += 1
        except Exception:
            continue
    con = _connect()
    try:
        n = 0
        for doc_path, doc_title, kind, text in docs:
            if _put(con, doc_path, doc_title[:300], kind, tag, time.time(), len(text.encode("utf-8", "replace")), text):
                n += 1
        con.commit()
    finally:
        con.close()
    value = f"https://github.com/{title}"
    detail = f"{len(docs)} document(s) indexed" + (f", {fetched} source file(s)" if fetched else "")
    register_source("github", value, title, tag=tag, status="ok", detail=detail)
    return {"ok": True, "kind": "github", "value": value, "title": title, "docs": len(docs), "files": fetched,
            "description": desc[:200]}


def add_pdf_path(path: str | Path, title: str = "") -> dict:
    """Index a local PDF file as a managed source (searchable by page; OCR fallback for scanned pages)."""
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"PDF file not found: {p}")
    if not _is_pdf_file(p):
        raise ValueError("Only .pdf files can be attached as a PDF source.")
    encrypted = p.name.lower().endswith(".enc")
    if p.stat().st_size > MAX_UPLOAD_BYTES + 128 * 1024:
        raise ValueError("That PDF is larger than the 30 MB limit.")
    tag = _source_tag("pdf", str(p.resolve()))
    con = _connect()
    try:
        units, ocr_pages = _pdf_units_meta(p)
        if not units:
            raise ValueError("This PDF has no readable text, even with OCR (it may be image-only, "
                             "password-protected or empty).")
        changed = 0
        display = (title or "").strip()
        for i, (doc_path, doc_title, kind, text) in enumerate(units, 1):
            show_title = f"{display} — page {i}" if display else doc_title
            if _put(con, doc_path, show_title[:300], kind, tag, p.stat().st_mtime, p.stat().st_size, text):
                changed += 1
        con.commit()
    finally:
        con.close()
    value = str(p.resolve())
    detail = f"{len(units)} page(s) indexed, {changed} changed"
    if ocr_pages:
        detail += f", OCR on {ocr_pages} page(s)"
    if encrypted:
        detail += ", encrypted (DPAPI)"
    register_source("pdf", value, title or p.name, tag=tag, status="ok", detail=detail)
    return {"ok": True, "kind": "pdf", "value": value, "title": title or p.name, "pages": len(units),
            "docs": len(units), "changed": changed, "ocr_pages": ocr_pages, "encrypted": encrypted}


def add_pdf_bytes(filename: str, data: bytes, title: str = "") -> dict:
    """Save an uploaded PDF (encrypted with Windows DPAPI) in Deep's local uploads folder and index its pages,
    using local OCR for scanned/image-only pages."""
    if not data:
        raise ValueError("The uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("That PDF is larger than the 30 MB limit.")
    if not bytes(data[:5]).startswith(b"%PDF-"):
        raise ValueError("That file does not look like a PDF.")
    raw_name = Path(str(filename or "upload.pdf")).name
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name.rsplit(".", 1)[0]).strip("._") or "upload"
    stem = stem[:80]
    UPLOADS.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(data).hexdigest()[:8]
    blob, is_enc = _protect_pdf_bytes(data)
    dest = UPLOADS / (f"{stem}-{digest}.pdf.enc" if is_enc else f"{stem}-{digest}.pdf")
    dest.write_bytes(blob)
    res = add_pdf_path(dest, title or raw_name[:160])
    res["encrypted"] = bool(res.get("encrypted") or is_enc)
    return res


def add_path_source(path: str | Path, title: str = "") -> dict:
    """Add a local folder/file path as a managed Second Brain source and index it now."""
    p = Path(path).expanduser()
    if not p.exists():
        raise ValueError(f"Path not found: {p}")
    if p.exists() and p.is_file() and _is_pdf_file(p):
        return add_pdf_path(p, title or p.name)
    value = str(p.resolve())
    tag = _source_tag("path", value)
    con = _connect()
    try:
        if p.is_file():
            changed, skipped = _index_file(con, p, tag)
            files = 1
        else:
            changed = files = skipped = 0
            for fp, _root in _iter_files([p], max_files=1200):
                files += 1
                ch, sk = _index_file(con, fp, tag)
                changed += ch
                skipped += sk
        con.commit()
    finally:
        con.close()
    if files and changed == 0 and skipped >= files:
        raise ValueError("Nothing indexable was found at that path (supported: PDF, DOCX, text/code files).")
    register_source("path", value, title or p.name, tag=tag, status="ok",
                    detail=f"{files} file(s), {changed} document(s) indexed")
    return {"ok": True, "kind": "path", "value": value, "title": title or p.name, "files": files,
            "docs": changed, "skipped": skipped}


def add_source(kind: str, value: str, title: str = "") -> dict:
    """Portal entry point: add a managed source by kind (github, url, pdf, path/folder)."""
    k = (kind or "").strip().lower()
    if k in ("github", "git", "repo", "github-repo"):
        return add_github_repo(value)
    if k in ("url", "website", "web", "site", "page"):
        return add_url_source(value, title=title)
    if k in ("pdf", "file-pdf"):
        return add_pdf_path(value, title=title)
    if k in ("path", "folder", "dir", "directory", "file"):
        return add_path_source(value, title=title)
    raise ValueError("Unknown source kind. Use github, url, pdf or path.")


def reindex_source(value: str) -> dict:
    """Refresh one managed source (GitHub/URL are re-fetched; local path/PDF re-indexed)."""
    value = str(value or "").strip()
    con = _connect()
    try:
        row = con.execute("SELECT kind, title, tag FROM sources WHERE value=?", (value,)).fetchone()
    finally:
        con.close()
    if not row:
        raise ValueError("Source not found.")
    kind, title, tag = row
    try:
        if tag == "owner:cv":
            from . import owner
            ingest_text(f"{owner.OWNER_NAME} — CV", owner.CV_TEXT, kind="pdf", source="owner-cv", key="owner-cv")
            register_source("pdf", value, title or f"{owner.OWNER_NAME} CV", tag=tag, status="ok",
                            detail="CV text in owner memory")
            return {"ok": True, "kind": "pdf", "value": value, "docs": 1}
        if tag == "owner:website":
            from . import owner
            ingest_text(f"{owner.OWNER_NAME} — Website", owner.WEBSITE_TEXT, kind="web", source="owner-website",
                        key="owner-website")
            register_source("url", value, title or f"{owner.OWNER_NAME} — Website", tag=tag, status="ok",
                            detail="Profile and portfolio facts")
            return {"ok": True, "kind": "url", "value": value, "docs": 1}
        if kind == "github":
            return add_github_repo(value, timeout=20)
        if kind == "url":
            return add_url_source(value, title="")
        if kind == "pdf":
            return add_pdf_path(value, title=title)
        return add_path_source(value, title=title)
    except Exception as e:
        register_source(kind, value, title, tag=tag, status="error", detail=str(e)[:300])
        raise


def refresh_due(max_age_hours: float = 24.0, only_due: bool = True) -> dict:
    """Refresh managed web sources (GitHub repos, website URLs) older than ``max_age_hours``.

    Owner website/CV tags and non-web sources are skipped. Errors are recorded per source, never raised."""
    now = time.time()
    out: dict = {"refreshed": 0, "failed": 0, "skipped": 0, "results": []}
    try:
        srcs = list_sources()
    except Exception as e:
        out["error"] = str(e)[:160]
        return out
    for s in srcs:
        kind, tag, value = s.get("kind"), str(s.get("tag") or ""), s.get("value")
        if kind not in ("github", "url") or tag.startswith("owner:") or not value:
            continue
        age_h = (now - float(s.get("last_indexed") or 0)) / 3600.0
        if only_due and s.get("status") != "error" and age_h < float(max_age_hours):
            out["skipped"] += 1
            continue
        try:
            res = reindex_source(value)
            out["refreshed"] += 1
            out["results"].append({"value": value, "ok": True, "title": res.get("title") or s.get("title", ""),
                                   "docs": res.get("docs", 0)})
        except Exception as e:
            out["failed"] += 1
            out["results"].append({"value": value, "ok": False, "title": s.get("title", ""),
                                   "error": f"{type(e).__name__}: {str(e)[:160]}"})
    return out


def refresh_all_web() -> dict:
    """Re-fetch every managed GitHub repo / website source regardless of age (portal button)."""
    return refresh_due(max_age_hours=0.0, only_due=False)


# ---------------- search ----------------
def _tokens(query: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9\u0900-\u097f]{2,}", (query or "").lower()) if w not in _STOP][:12]


def search(query: str, limit: int = 6, exclude_kinds: tuple = ()) -> list[dict]:
    """0.52.0: `exclude_kinds` keeps live-ingested 'task' docs out of automatic retrieval (old-task bleed);
    explicit brain searches (search_brain tool / dashboard) still see everything."""
    toks = _tokens(query)
    if not toks:
        return []
    match = " OR ".join('"' + t.replace('"', '""') + '"' for t in toks)
    con = _connect()
    try:
        sql = ("SELECT d.path, d.title, d.kind, d.source, d.mtime, d.text, "
               "snippet(docs_fts, 2, '[', ']', '...', 18) AS snip, bm25(docs_fts, 0.0, 5.0, 1.0) AS score "
               "FROM docs_fts JOIN docs d ON d.path = docs_fts.path "
               "WHERE docs_fts MATCH ?")
        params: list = [match]
        excl = [str(k) for k in (exclude_kinds or ()) if str(k)]
        if excl:
            sql += " AND d.kind NOT IN (" + ",".join("?" * len(excl)) + ")"
            params += excl
        sql += " ORDER BY score LIMIT ?"
        params.append(max(1, min(limit * 3, 30)))
        rows = con.execute(sql, tuple(params)).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        con.close()
    out, seen = [], set()
    for path, title, kind, source, mtime, text, snip, score in rows:
        key = path.split("#page=")[0]
        if kind != "pdf" and key in seen:
            continue
        seen.add(key)
        # count how many query tokens actually appear (a cheap relevance boost over raw bm25)
        low = (title + " " + (text or "")).lower()
        hits = sum(1 for t in toks if t in low)
        pm = re.search(r"#page=(\d+)", path or "")
        out.append({"path": path, "title": title or Path(path).name, "kind": kind, "source": source, "mtime": mtime,
                    "page": int(pm.group(1)) if pm else None,
                    "snippet": re.sub(r"\s+", " ", snip or "").strip(), "score": -(score or 0) + hits * 0.5,
                    "hits": hits})
    out.sort(key=lambda r: (-r["hits"], -r["score"], -(r["mtime"] or 0)))
    return out[:limit]


def count_kind(kind: str) -> int:
    """How many indexed docs have this kind (e.g. 'task' = live-ingested finished tasks)."""
    con = _connect()
    try:
        return int(con.execute("SELECT COUNT(*) FROM docs WHERE kind=?", (str(kind or ""),)).fetchone()[0] or 0)
    except sqlite3.Error:
        return 0
    finally:
        con.close()


def purge_kind(kind: str, keep_newest: int | None = None) -> int:
    """Delete docs of one kind (and their FTS rows). keep_newest=N keeps the N newest (by mtime) and drops older."""
    con = _connect()
    try:
        rows = con.execute("SELECT path FROM docs WHERE kind=? ORDER BY COALESCE(mtime, 0) DESC, indexed_at DESC",
                           (str(kind or ""),)).fetchall()
        paths = [r[0] for r in rows]
        if keep_newest is not None:
            paths = paths[max(0, int(keep_newest)):]
        if not paths:
            return 0
        for i in range(0, len(paths), 50):
            chunk = paths[i:i + 50]
            q = ",".join("?" * len(chunk))
            con.execute(f"DELETE FROM docs_fts WHERE path IN ({q})", chunk)
            con.execute(f"DELETE FROM docs WHERE path IN ({q})", chunk)
        con.commit()
        return len(paths)
    except sqlite3.Error as e:
        print(f"[brain] purge_kind: {e}")
        return 0
    finally:
        con.close()


def format_results(query: str, results: list[dict]) -> str:
    if not results:
        return (f"I couldn't find anything about '{query}' in your second brain. "
                "If you added new files, say: index my files.")
    lines = [f"Found {len(results)} source(s) for '{query}':"]
    for r in results:
        loc = r["path"]
        if not loc.startswith(("history:", "vault:")):
            loc = loc.replace("#page=", " — page ")
        snip = r["snippet"] or ""
        if len(snip) > 260:
            snip = snip[:260] + "…"
        lines.append(f"- {r['title']} ({r['kind']}) — {loc}\n  {snip}")
    return "\n".join(lines)


def search_context(query: str, limit: int = 3, max_chars: int = 900) -> str:
    """Compact local retrieval block for agents: indexed PDFs/sources/memories first, no web or model search.
    0.52.0: live-ingested 'task' docs are hidden from automatic hints unless the query asks about the past
    ('last time', 'pichhle'…) — old tasks stay searchable but no longer bleed into fresh commands."""
    try:
        exclude: tuple = ("task",)
        try:
            from . import evolve as _evolve
            if _evolve.asks_past(query):
                exclude = ()
        except Exception:
            pass
        results = search(query, limit=limit, exclude_kinds=exclude)
    except Exception:
        return ""
    if not results:
        return ""
    lines: list[str] = []
    total = 0
    for r in results[:limit]:
        title = r.get("title") or ""
        loc = (r.get("path") or "").replace("#page=", " — page ")
        snip = re.sub(r"\s+", " ", r.get("snippet") or "").strip()[:360]
        line = f"- {title} ({r.get('kind', 'doc')}): {snip}" + (f" [source: {loc}]" if loc else "")
        if total + len(line) > max_chars:
            break
        lines.append(line)
        total += len(line) + 1
    return "\n".join(lines)


def doc_preview(path: str, max_chars: int = 5000) -> dict:
    """Extracted text preview for one indexed local document (PDF page, note, repo file, memory…)."""
    path = str(path or "").strip()
    if not path:
        raise ValueError("path is required.")
    con = _connect()
    try:
        row = con.execute("SELECT path,title,kind,source,mtime,size,text FROM docs WHERE path=?", (path,)).fetchone()
    finally:
        con.close()
    if not row:
        raise ValueError("That document is not in the local Second Brain index.")
    d_path, title, kind, source, mtime, size, text = row
    text = text or ""
    pm = re.search(r"#page=(\d+)", d_path or "")
    limit = max(200, min(int(max_chars or 5000), 40000))
    return {"ok": True, "path": d_path, "title": title or "", "kind": kind or "", "source": source or "",
            "page": int(pm.group(1)) if pm else None, "chars": len(text), "truncated": len(text) > limit,
            "text": text[:limit]}


def capabilities() -> dict:
    """Which local PDF features are available on this PC (OCR engine, upload encryption)."""
    ocr = False
    try:
        import pypdfium2  # noqa: F401
        import winocr  # noqa: F401
        ocr = True
    except Exception:
        pass
    return {"ocr": ocr, "ocr_engine": "Windows OCR (winocr) + pypdfium2" if ocr else "unavailable",
            "pdf_encryption": "Windows DPAPI" if _dpapi() is not None else "plain (DPAPI unavailable)"}


def stats() -> dict:
    con = _connect()
    try:
        total = con.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        by_kind = con.execute("SELECT kind, COUNT(*) FROM docs GROUP BY kind ORDER BY COUNT(*) DESC").fetchall()
        by_source = con.execute("SELECT source, COUNT(*) FROM docs GROUP BY source").fetchall()
        managed = con.execute("SELECT COUNT(*) FROM sources").fetchone()[0]
        return {"documents": total, "kinds": dict(by_kind),
                "sources": {"vault" if s == "vault" else "Chrome history" if s.startswith("history:") else "files": n
                            for s, n in by_source},
                "managed_sources": int(managed), "capabilities": capabilities()}
    finally:
        con.close()


def stats_text() -> str:
    s = stats()
    if not s["documents"]:
        return "The second brain is empty. Say: index my files."
    kinds = ", ".join(f"{k}: {n}" for k, n in list(s["kinds"].items())[:8])
    return f"Second brain has {s['documents']} indexed document(s) ({kinds})."
