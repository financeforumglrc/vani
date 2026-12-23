"""Project Brain: a local index of your codebase (symbols, files, commits) for fast, cheap answers.

Stored only on this PC in %LOCALAPPDATA%\\Vani\\project_brain.db (SQLite). Indexing uses Python's ast for
.py files and lightweight pattern extraction for JS/TS and other languages; nothing is uploaded. Used by:
"index project", "where is X", "what changed in my project", "review my diff", "which files will this change
affect", "update PROJECT_STATE.md", and by the Coding Companion to send only relevant snippets to the AI.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from . import features
from .vault import data_dir

DB = data_dir() / "project_brain.db"
STATE_DIR = data_dir() / "projects"
SKIP_DIRS = {".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", "dist", "build", "out", ".next", ".idea", ".vscode", "site-packages",
             "target", "coverage", ".coverage", "egg-info"}
CODE_LANGS = {".py": "python", ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
              ".go": "go", ".rs": "rust", ".java": "java", ".cs": "csharp", ".rb": "ruby", ".php": "php",
              ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".swift": "swift", ".kt": "kotlin",
              ".md": "markdown", ".json": "json", ".yml": "yaml", ".yaml": "yaml", ".toml": "toml",
              ".html": "html", ".css": "css", ".sql": "sql", ".sh": "shell", ".ps1": "powershell"}
MAX_FILE_BYTES = 512 * 1024
_JS_FN = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(([^)]*)\)", re.M)
_JS_CLS = re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)", re.M)
_JS_ARROW = re.compile(r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(?[^=]*?\)?\s*=>", re.M)
_GO_FN = re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\(", re.M)
_RS_FN = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_]\w*)", re.M)
_JAVA_FN = re.compile(r"^\s*(?:public|private|protected|static|final|\s)+\s*[\w<>\[\],.]+\s+([A-Za-z_]\w*)\s*\([^;]*\)\s*\{", re.M)


def _connect() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB), timeout=15)
    con.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, sha TEXT, mtime REAL, size INTEGER, "
                "lang TEXT, lines INTEGER, summary TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS symbols (id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, "
                "name TEXT NOT NULL, kind TEXT, line INTEGER, end_line INTEGER, signature TEXT, doc TEXT)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_symbols_path ON symbols(path)")
    con.execute("CREATE TABLE IF NOT EXISTS imports (path TEXT, module TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS commits (hash TEXT PRIMARY KEY, ts REAL, subject TEXT)")
    return con


def _meta(con, key: str, value: str | None = None) -> str | None:
    if value is None:
        row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    return value


def _clean_root(root: str | Path | None = None) -> Path:
    p = Path(root).expanduser() if root else None
    if p is None:
        active = None
        try:
            con = _connect()
            active = _meta(con, "active_root")
            con.close()
        except Exception:
            pass
        p = Path(active) if active else Path.cwd()
    return p.resolve()


def set_active_root(root: str | Path) -> str:
    p = _clean_root(root)
    if not p.is_dir():
        raise ValueError(f"Folder not found: {p}")
    con = _connect()
    try:
        _meta(con, "active_root", str(p))
        con.commit()
    finally:
        con.close()
    return str(p)


def active_root() -> Path | None:
    try:
        con = _connect()
        v = _meta(con, "active_root")
        con.close()
        return Path(v) if v else None
    except Exception:
        return None


def _git(root: Path, *args: str, timeout: float = 10) -> str:
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.stdout.strip() if r.returncode == 0 else ""
    except Exception:
        return ""


def _rel(root: Path, path: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except Exception:
        return path.as_posix()


def _summary_of(text: str, lang: str) -> str:
    if lang == "python":
        try:
            doc = ast.get_docstring(ast.parse(text))
            if doc:
                return " ".join(doc.strip().split())[:240]
        except Exception:
            pass
    m = re.search(r'^\s*(?:"""|\'\'\')(.+?)("""|\'\'\')', text, re.S)
    if m:
        return " ".join(m.group(1).split())[:240]
    if lang == "markdown":
        for line in text.splitlines():
            if line.startswith("#"):
                return line.lstrip("# ").strip()[:240]
    n = 0
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        n += 1
        if n >= 3:
            return s[:240]
        if lang not in ("json", "yaml", "toml", "html", "css") and s.startswith(("#", "//", "/*", "*")):
            return s.strip("/#* ")[:240]
    return ""


def _emit_symbols(text: str, lang: str) -> list[dict]:
    out: list[dict] = []
    if lang == "python":
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        if tree is not None:
            def walk(node, prefix: str = "", end: int = 0):
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        kind = "class" if isinstance(child, ast.ClassDef) else ("async function" if isinstance(child, ast.AsyncFunctionDef) else "function")
                        name = f"{prefix}{child.name}"
                        try:
                            sig = ast.unparse(child.args) if not isinstance(child, ast.ClassDef) else ""
                        except Exception:
                            sig = ""
                        doc = (ast.get_docstring(child) or "").strip().split("\n")[0][:200]
                        out.append({"name": name, "kind": "method" if prefix and kind != "class" else kind,
                                    "line": child.lineno, "end_line": getattr(child, "end_lineno", child.lineno) or child.lineno,
                                    "signature": f"{child.name}({sig})", "doc": doc})
                        if isinstance(child, ast.ClassDef):
                            walk(child, prefix + child.name + ".", child.lineno)
                    else:
                        walk(child, prefix, end)
            walk(tree)
            return out
    lines = text.splitlines()
    patterns = []
    if lang in ("javascript", "typescript"):
        patterns = [(_JS_CLS, "class"), (_JS_FN, "function"), (_JS_ARROW, "function")]
    elif lang == "go":
        patterns = [(_GO_FN, "function")]
    elif lang == "rust":
        patterns = [(_RS_FN, "function")]
    elif lang in ("java", "csharp", "kotlin"):
        patterns = [(_JAVA_FN, "method")]
    elif lang in ("c", "cpp"):
        patterns = [(_JAVA_FN, "function")]
    for rx, kind in patterns:
        for m in rx.finditer(text):
            ln = text.count("\n", 0, m.start()) + 1
            args = m.group(2).strip()[:120] if m.lastindex and m.lastindex >= 2 and m.group(2) is not None else ""
            out.append({"name": m.group(1), "kind": kind, "line": ln, "end_line": 0,
                        "signature": f"{m.group(1)}({args})" if args else m.group(1), "doc": ""})
    # de-dupe by (name, line)
    seen, uniq = set(), []
    for s in out:
        key = (s["name"], s["line"])
        if key not in seen:
            seen.add(key)
            uniq.append(s)
    return uniq


def _imports_of(text: str, lang: str) -> list[str]:
    if lang != "python":
        return []
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    mods: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            mods.append(("." * (node.level or 0)) + (node.module or ""))
    return list(dict.fromkeys(m for m in mods if m))


def _iter_files(root: Path, max_files: int):
    count = 0
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.endswith(".egg-info"))
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            try:
                st = p.stat()
            except OSError:
                continue
            if st.st_size > MAX_FILE_BYTES or st.st_size <= 0:
                continue
            count += 1
            if count > max_files:
                return
            yield p, st


def index(root: str | Path | None = None, max_files: int = 3000) -> dict:
    """Index (or refresh) a project folder. Only changed files are re-parsed."""
    if not features.on("project_brain"):
        return {"error": "Project Brain is off. Turn it on in Settings → Features."}
    p = _clean_root(root)
    if not p.is_dir():
        return {"error": f"Folder not found: {p}"}
    t0 = time.time()
    con = _connect()
    changed = skipped = n_symbols = n_files = 0
    seen: set[str] = set()
    try:
        _meta(con, "active_root", str(p))  # the project just worked on becomes "my project" for other commands
        old = {r[0]: r[1] for r in con.execute("SELECT path, sha FROM files").fetchall()}
        for path, st in _iter_files(p, max_files):
            rel = _rel(p, path)
            seen.add(rel)
            try:
                raw = path.read_bytes()
            except OSError:
                skipped += 1
                continue
            if b"\x00" in raw[:2048]:
                skipped += 1
                continue
            text = raw.decode("utf-8", errors="replace")
            sha = hashlib.sha1(raw).hexdigest()
            if old.get(rel) == sha:
                n_files += 1
                continue
            lang = CODE_LANGS.get(path.suffix.lower(), "text")
            syms = _emit_symbols(text, lang) if lang not in ("text", "markdown", "json", "yaml", "toml", "html", "css", "sql", "shell", "powershell") else []
            con.execute("INSERT INTO files(path,sha,mtime,size,lang,lines,summary) VALUES(?,?,?,?,?,?,?) "
                        "ON CONFLICT(path) DO UPDATE SET sha=excluded.sha, mtime=excluded.mtime, size=excluded.size, "
                        "lang=excluded.lang, lines=excluded.lines, summary=excluded.summary",
                        (rel, sha, st.st_mtime, st.st_size, lang, text.count("\n") + 1, _summary_of(text, lang)))
            con.execute("DELETE FROM symbols WHERE path=?", (rel,))
            con.execute("DELETE FROM imports WHERE path=?", (rel,))
            for s in syms:
                con.execute("INSERT INTO symbols(path,name,kind,line,end_line,signature,doc) VALUES(?,?,?,?,?,?,?)",
                            (rel, s["name"][:200], s["kind"], s["line"], s["end_line"], s["signature"][:240], s["doc"]))
            for mod in _imports_of(text, lang):
                con.execute("INSERT INTO imports(path,module) VALUES(?,?)", (rel, mod[:200]))
            changed += 1
            n_files += 1
            n_symbols += len(syms)
        if (p / ".git").exists():  # repo-relative paths: forget files deleted from the repo
            for rel in old:
                if rel not in seen and not (p / rel).exists():
                    for tbl in ("files", "symbols", "imports"):
                        con.execute(f"DELETE FROM {tbl} WHERE path=?", (rel,))
        # git commits
        n_commits = 0
        if (p / ".git").exists():
            log = _git(p, "log", "-n", "40", "--pretty=format:%h|%ct|%s")
            for line in log.splitlines():
                parts = line.split("|", 2)
                if len(parts) == 3:
                    try:
                        con.execute("INSERT INTO commits(hash,ts,subject) VALUES(?,?,?) ON CONFLICT(hash) DO NOTHING",
                                    (parts[0], float(parts[1]), parts[2][:300]))
                        n_commits += 1
                    except ValueError:
                        pass
        _meta(con, "last_index", json.dumps({"root": str(p), "ts": time.time()}))
        con.commit()
        totals = con.execute("SELECT COUNT(*), COALESCE(SUM(lines),0) FROM files").fetchone()
        sym_total = con.execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
    finally:
        con.close()
    return {"root": str(p), "files": n_files, "changed": changed, "skipped": skipped, "new_symbols": n_symbols,
            "symbols": sym_total, "total_files": totals[0], "lines": totals[1], "commits": n_commits,
            "ms": round((time.time() - t0) * 1000)}


def _tokens(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{1,}|[0-9]+", (text or "").lower()) if t not in
            ("the", "and", "for", "with", "this", "that", "from", "what", "where", "which", "how", "does", "did", "my", "in", "of", "to", "is", "are")]


def search(query: str, root: str | Path | None = None, limit: int = 10) -> list[dict]:
    """Find files and symbols for a natural query. Pure local SQLite; no AI call."""
    toks = _tokens(query)
    if not toks:
        return []
    con = _connect()
    try:
        rows = con.execute("SELECT path, name, kind, line, signature, doc FROM symbols").fetchall()
        files = con.execute("SELECT path, lang, summary, lines FROM files").fetchall()
        prefix = ""
        if root:
            rp = _clean_root(root)
            if (rp / ".git").exists():
                prefix = ""
        scored: list[dict] = []
        for path, name, kind, line, sig, doc in rows:
            low = f"{name} {path} {sig} {doc}".lower()
            name_l = (name or "").lower()
            score = sum((4 if t in name_l else 2 if t in low else 0) for t in toks)
            if score and (len(toks) == 1 and toks[0] == name_l.split(".")[-1]):
                score += 2
            if score:
                scored.append({"kind": "symbol", "name": name, "path": path, "line": line or 1, "meta": kind,
                               "score": score, "detail": (sig or "") + ((" — " + doc) if doc else "")})
        for path, lang, summary, lines in files:
            low = f"{path} {summary}".lower()
            score = sum((3 if t in path.lower() else 1 if t in low else 0) for t in toks)
            if score:
                scored.append({"kind": "file", "name": Path(path).name, "path": path, "line": 1, "meta": lang,
                               "score": score, "detail": f"{lines} lines — {summary[:160]}"})
        scored.sort(key=lambda r: (-r["score"], r["kind"] != "symbol", r["path"], r["line"]))
        return scored[:limit]
    finally:
        con.close()


def format_search(query: str, results: list[dict]) -> str:
    if not results:
        return (f"I found nothing in the project index for '{query}'. Run 'index project' first, or try "
                "another name.")
    lines = [f"Project results for '{query}':"]
    for r in results:
        loc = f"{r['path']}:{r['line']}"
        if r["kind"] == "symbol":
            lines.append(f"- {r['name']} ({r['meta']}) — {loc} {('· ' + r['detail'][:120]) if r.get('detail') else ''}".rstrip())
        else:
            lines.append(f"- {r['path']} ({r['meta']}, {r.get('detail', '')[:100]})")
    return "\n".join(lines)


def relevant_context(root: str | Path | None, task: str, max_chars: int = 6000) -> str:
    """A small prompt block with the files/snippets most related to a task (for the Coding Companion / AI)."""
    p = _clean_root(root)
    hits = search(task, p, limit=8)
    parts: list[str] = []
    seen: set[str] = set()
    for h in hits:
        path = p / h["path"]
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        if h["kind"] == "symbol" and h["path"] not in seen:
            a = max(0, (h["line"] or 1) - 2)
            snip = "\n".join(f"{i + 1}: {lines[i]}" for i in range(a, min(len(lines), a + 28)))
            parts.append(f"### {h['path']} (around {h['name']}, line {h['line']})\n{snip}")
            seen.add(h["path"])
        elif h["path"] not in seen:
            snip = "\n".join(lines[:20])
            parts.append(f"### {h['path']}\n{snip}")
            seen.add(h["path"])
        if sum(len(x) for x in parts) >= max_chars:
            break
    return "\n\n".join(parts)[:max_chars]


def what_changed(root: str | Path | None = None, since: str = "") -> str:
    p = _clean_root(root)
    if not (p / ".git").exists():
        return f"{p} is not a git repository, so there is no change history. I can still index its files."
    lines = [f"Changes in {p.name}:"]
    status = _git(p, "status", "--short")
    lines.append("Uncommitted: " + (status.replace("\n", "; ")[:500] if status else "none"))
    stat = _git(p, "diff", "--stat")
    staged = _git(p, "diff", "--cached", "--stat")
    if stat:
        lines.append("Working tree changes:\n" + stat[:700])
    if staged:
        lines.append("Staged changes:\n" + staged[:500])
    args = ["log", "-n", "8", "--pretty=format:%h %ad %s", "--date=short"]
    if since and since not in ("today", "yesterday", "recent", "latest"):
        args += ["--since", since]
    log = _git(p, *args)
    lines.append("Recent commits:\n" + (log[:1200] if log else "none"))
    return "\n".join(lines)


def _heuristic_review(diff: str) -> str:
    findings: list[str] = []
    cur = ""
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            cur = line[6:]
        elif line.startswith("+") and not line.startswith("+++"):
            s = line[1:]
            if re.search(r"\b(eval|exec)\s*\(", s):
                findings.append(f"{cur}: dynamic code execution (eval/exec) — risky with untrusted input")
            if re.search(r"(?i)(api[_-]?key|secret|password|token)\s*=\s*['\"][^'\"]{8,}", s):
                findings.append(f"{cur}: possible hard-coded secret in added line")
            if re.search(r"except\s*:", s):
                findings.append(f"{cur}: bare except hides real errors")
            if re.search(r"(?i)\b(TODO|FIXME|XXX|HACK)\b", s):
                findings.append(f"{cur}: leftover {re.search(r'(?i)TODO|FIXME|XXX|HACK', s).group(0)}")
            if re.search(r"(?i)subprocess\.(run|Popen|call)\(.*shell\s*=\s*True", s):
                findings.append(f"{cur}: shell=True with subprocess — injection risk")
            if re.search(r"(?i)console\.log\(|debugger;|\bprint\(", s) and cur.endswith((".py", ".js", ".ts")):
                findings.append(f"{cur}: debug output left in added code")
    if not findings:
        return ("Local check found no obvious red flags in the added lines (secrets, eval/exec, bare except, "
                "debug prints, TODO/FIXME). For a line-by-line AI review ask again with the AI brain available.")
    seen, uniq = set(), []
    for f in findings:
        if f not in seen:
            seen.add(f)
            uniq.append(f)
    return "Quick local review of the diff:\n- " + "\n- ".join(uniq[:20])


def review_diff(root: str | Path | None = None, agent=None) -> str:
    p = _clean_root(root)
    if not (p / ".git").exists():
        return f"{p} is not a git repository, so there is no diff to review."
    diff = _git(p, "diff", timeout=15)
    if not diff:
        diff = _git(p, "diff", "--cached", timeout=15)
    if not diff:
        diff = _git(p, "show", "--format=", "HEAD", timeout=15)
        target = "the latest commit"
    else:
        target = "your uncommitted changes"
    if not diff.strip():
        return "There are no changes to review yet."
    diff = diff[:14000]
    if agent is not None:
        try:
            from . import llm_util
            if features.on("project_brain") and not llm_util.blocked():
                review = llm_util.chat(agent, [
                    {"role": "system", "content": "You are a careful senior code reviewer. Review this git diff for real bugs, "
                     "security problems and regressions. Give the top findings as short bullets with file:line and a "
                     "concrete fix. Say plainly if nothing serious is wrong; no praise, under 180 words."},
                    {"role": "user", "content": f"Repository: {p.name}\nDiff ({target}):\n{diff}"}], max_tokens=700, temperature=0.1)
                if review.strip():
                    return f"AI review of {target} in {p.name}:\n{review.strip()}"
        except Exception as e:
            print(f"[project] AI review failed: {str(e)[:120]}")
    return _heuristic_review(diff)


def _ext_counts(con) -> list[tuple[str, int]]:
    cnt: dict[str, int] = {}
    for (lang,) in con.execute("SELECT lang FROM files").fetchall():
        cnt[lang] = cnt.get(lang, 0) + 1
    return sorted(cnt.items(), key=lambda x: -x[1])


def state_markdown(root: str | Path | None = None, write_in_repo: bool = False) -> tuple[str, Path]:
    """Build PROJECT_STATE.md: architecture map, key files, symbols, commands, decisions & TODOs."""
    p = _clean_root(root)
    con = _connect()
    try:
        files = con.execute("SELECT path,lang,lines,summary FROM files ORDER BY path").fetchall()
        syms = con.execute("SELECT path,name,kind,line,signature FROM symbols ORDER BY path,line").fetchall()
        commits = con.execute("SELECT hash,ts,subject FROM commits ORDER BY ts DESC LIMIT 12").fetchall()
        imports = con.execute("SELECT module, COUNT(*) c FROM imports GROUP BY module ORDER BY c DESC LIMIT 20").fetchall()
        langs = _ext_counts(con)
    finally:
        con.close()
    stamp = time.strftime("%A %d %B %Y, %I:%M %p")
    branch = _git(p, "rev-parse", "--abbrev-ref", "HEAD") or "(not git)"
    head = _git(p, "log", "-1", "--pretty=format:%h %s") or "(no commits)"
    lines = [f"# PROJECT_STATE — {p.name}", "", f"_Updated {stamp} by Deep Project Brain._", "",
             f"- **Path:** `{p}`", f"- **Git branch:** {branch}", f"- **Latest commit:** {head}", ""]
    if not files:
        lines += ["No files indexed yet. Run 'index project' first."]
    else:
        by_dir: dict[str, int] = {}
        for path, *_ in files:
            top = path.split("/")[0] if "/" in path else "."
            by_dir[top] = by_dir.get(top, 0) + 1
        lines += ["## Architecture", "", f"{len(files)} file(s), {len(syms)} symbol(s).", "", "| Folder | Files |", "|---|---|"]
        lines += [f"| `{k}` | {v} |" for k, v in sorted(by_dir.items(), key=lambda x: -x[1])[:20]]
        lines += ["", "Languages: " + ", ".join(f"{k} ({v})" for k, v in langs[:10]), ""]
        lines += ["## Key files", ""]
        keyfiles = sorted(files, key=lambda r: -(r[2] or 0))[:14]
        for path, lang, n, summary in keyfiles:
            lines.append(f"- `{path}` ({lang}, {n} lines)" + (f" — {summary[:140]}" if summary else ""))
        lines += ["", "## Symbols by file", ""]
        cur = None
        shown = 0
        for path, name, kind, line, sig in syms:
            if shown >= 120:
                lines.append(f"- … and {len(syms) - shown} more symbols (search the project to find them).")
                break
            if path != cur:
                cur = path
                lines.append(f"### `{path}`")
            lines.append(f"- `{name}` ({kind}) line {line}" + (f" — `{sig[:100]}`" if sig else ""))
            shown += 1
        lines += ["", "## Most-used imports (architecture hints)", ""]
        lines += [f"- `{m}` ×{c}" for m, c in imports] or ["- (none)"]
        if commits:
            lines += ["", "## Recent decisions / commits", ""]
            lines += [f"- `{h}` {time.strftime('%Y-%m-%d', time.localtime(ts))} — {s}" for h, ts, s in commits]
        todos: list[str] = []
        for path, lang, n, summary in files[:400]:
            try:
                txt = (p / path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, ln in enumerate(txt.splitlines()[:1500], 1):
                if re.search(r"\b(TODO|FIXME|XXX)\b", ln) and len(todos) < 15:
                    todos.append(f"- `{path}:{i}` — {ln.strip()[:140]}")
        if todos:
            lines += ["", "## Open TODOs / FIXMEs", ""] + todos
        # test / run commands hints
        hints = []
        if (p / "pytest.ini").exists() or (p / "pyproject.toml").exists() or (p / "tests").is_dir():
            hints.append("`python -m pytest -q`")
        if (p / "package.json").exists():
            hints.append("`npm test`")
        if (p / "requirements.txt").exists():
            hints.append("`pip install -r requirements.txt`")
        if hints:
            lines += ["", "## How to run", ""] + [f"- {h}" for h in hints]
    text = "\n".join(lines).rstrip() + "\n"
    key = hashlib.sha1(str(p).encode("utf-8")).hexdigest()[:10]
    out_dir = STATE_DIR / key
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / "PROJECT_STATE.md"
    out.write_text(text, encoding="utf-8")
    if write_in_repo:
        repo_file = p / "PROJECT_STATE.md"
        repo_file.write_text(text, encoding="utf-8")
        out = repo_file
    return text, out


def state_text(root: str | Path | None = None) -> str:
    try:
        text, path = state_markdown(root)
    except Exception as e:
        return f"I couldn't build the project state: {str(e)[:150]}"
    return f"Project state saved to {path}.\n\n{text[:3500]}"


def affected_files(change_text: str, root: str | Path | None = None, limit: int = 12) -> str:
    """Which indexed files/symbols are related to a described change (identifiers or file names)."""
    p = _clean_root(root)
    ids = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", change_text or ""))
    ids = {i for i in ids if i.lower() not in ("the", "and", "for", "change", "changes", "will", "this", "that", "file", "files", "function", "class", "add", "update", "fix", "affect")}
    hits = search(" ".join(ids), p, limit=limit)
    if not hits:
        return ("I couldn't match that change to indexed files. Run 'index project' first or name the function, "
                "class or file.")
    lines = ["Files likely affected:"]
    for h in hits:
        lines.append(f"- {h['path']}:{h['line']} — {h['name']} ({h['meta']})")
    return "\n".join(lines)


# ---------------- command helpers ----------------
def run(action: str, arg: str | None = None, agent=None) -> str:
    if not features.on("project_brain"):
        return "Project Brain is off. Turn it on in Settings → Features."
    try:
        if action == "index":
            res = index(arg or None)
            if res.get("error"):
                return res["error"]
            return (f"Project indexed: {res['files']} file(s), {res['changed']} changed, {res['symbols']} symbol(s) "
                    f"({res['new_symbols']} new), {res['commits']} commit(s) seen in {res['ms']} ms. Folder: {res['root']}")
        if action == "state":
            root = arg or None
            text, path = state_markdown(root, write_in_repo=True)
            return f"PROJECT_STATE.md updated in the project ({path}, {len(text.splitlines())} lines)."
        if action == "show_state":
            root = arg or None
            text, path = state_markdown(root)
            return f"{text[:3500]}\n(saved to {path})"
        if action == "search":
            return format_search(arg or "", search(arg or "", None))
        if action == "changed":
            return what_changed(None, arg or "")
        if action == "review":
            return review_diff(None, agent if getattr(agent, "backends", None) else None)
        if action == "affected":
            return affected_files(arg or "")
        if action == "context":
            ctx = relevant_context(None, arg or "")
            return ctx or "No related project files were found. Run 'index project' first."
    except Exception as e:
        return f"Project Brain failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that project command."
