"""Coding companion helper (0.18.0): voice pair-programming commands on the local project.

Local git/test operations only — no AI call is needed: ``run tests``, ``git status``, ``review my diff``,
``explain this error`` and ``apply_patch_and_test`` (applies a unified diff only if ``git apply --check`` passes and
keeps it only when tests pass; otherwise reverts it)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_LAST: dict = {"output": "", "ok": None, "cmd": "", "root": "", "at": 0.0}


def find_root(root: str | Path | None = None) -> Path:
    if root:
        return Path(root).expanduser().resolve()
    env = (os.environ.get("VANI_PROJECT_ROOT") or "").strip()
    if env and Path(env).is_dir():
        return Path(env).resolve()
    try:
        from . import project_brain
        p = project_brain.active_root()
        if p and Path(p).is_dir():
            return Path(p).resolve()
    except Exception:
        pass
    cwd = Path.cwd()
    for cand in (cwd, *cwd.parents):
        if (cand / ".git").exists() or (cand / "pyproject.toml").is_file() or (cand / "package.json").is_file():
            return cand
    return cwd


def _run(cmd: list[str], root: Path, timeout: float = 30.0) -> tuple[int, str]:
    try:
        cp = subprocess.run(cmd, cwd=str(root), capture_output=True, text=True, timeout=timeout,
                            encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return cp.returncode, ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
    except FileNotFoundError as e:
        return 127, f"{cmd[0]} not found: {e}"
    except subprocess.TimeoutExpired:
        return 124, f"command timed out after {timeout:.0f}s"


def _git(root: Path, args: list[str], timeout: float = 20.0) -> tuple[int, str]:
    return _run(["git", "-C", str(root), *args], root, timeout)


def git_status(root: str | Path | None = None) -> str:
    r = find_root(root)
    code, out = _git(r, ["status", "--short", "--branch"])
    if code != 0:
        return f"Git status nahi mila ({r}): {out[:200]}"
    lines = [ln for ln in out.splitlines() if ln.strip()]
    changed = [ln for ln in lines if not ln.startswith("##")]
    branch = lines[0][3:] if lines and lines[0].startswith("## ") else "?"
    if not changed:
        return f"Git status ({r.name}, branch {branch}): working tree bilkul clean hai."
    return f"Git status ({r.name}, branch {branch}) — {len(changed)} changed file(s):\n" + "\n".join(changed[:40])


def review_diff(root: str | Path | None = None, max_chars: int = 2600) -> str:
    r = find_root(root)
    code, stat = _git(r, ["diff", "--stat", "HEAD"])
    if code != 0:
        code, stat = _git(r, ["diff", "--stat"])
    if code != 0:
        return f"Diff nahi mila ({r}): {stat[:160]}"
    untracked: list[str] = []
    code_u, uout = _git(r, ["ls-files", "--others", "--exclude-standard"])
    if code_u == 0:
        untracked = [x.strip() for x in uout.splitlines() if x.strip()][:30]
    if not stat.strip() and not untracked:
        return f"Koi uncommitted changes nahi hain ({r.name}) — diff empty hai."
    code2, diff = _git(r, ["diff", "--unified=1", "HEAD"])
    if code2 != 0 or not diff.strip():
        code2, diff = _git(r, ["diff", "--unified=1"])
    head = f"Diff review ({r.name}):\n"
    if stat.strip():
        head += stat.strip() + "\n\n"
    body = diff.strip()
    if len(body) > max_chars:
        body = body[:max_chars] + "\n… (diff truncated — portal/Audit me poora run karo)"
    out = head + (body if body else "(no tracked diff)")
    if untracked:
        out += "\n\nUntracked (new) files:\n" + "\n".join(f"- {u}" for u in untracked)
    return out.strip()


def detect_test_command(root: str | Path, test_cmd: str | None = None) -> str:
    cmd = (test_cmd or os.environ.get("VANI_TEST_CMD") or "").strip()
    if cmd:
        return cmd
    r = Path(root)
    if (r / "package.json").is_file() and not (r / "pytest.ini").is_file() and not (r / "tests").is_dir():
        return "npm test --silent"
    if (r / "tests").is_dir() or (r / "pytest.ini").is_file() or (r / "pyproject.toml").is_file() or (r / "setup.cfg").is_file():
        return f'"{sys.executable}" -m pytest -q'
    return f'"{sys.executable}" -m unittest discover -q'


def run_tests(root: str | Path | None = None, timeout: float = 120.0, test_cmd: str | None = None) -> dict:
    r = find_root(root)
    cmd = detect_test_command(r, test_cmd)
    t0 = time.time()
    pycache = tempfile.mkdtemp(prefix="deep-pycache-")
    env = {**os.environ, "PYTHONPYCACHEPREFIX": pycache}
    try:
        cp = subprocess.run(cmd, cwd=str(r), shell=True, capture_output=True, text=True, timeout=timeout,
                            encoding="utf-8", errors="replace", env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
        code = int(cp.returncode)
    except subprocess.TimeoutExpired:
        code, out = 124, f"tests timed out after {timeout:.0f}s"
    finally:
        import shutil
        shutil.rmtree(pycache, ignore_errors=True)
    res = {"ok": code == 0, "cmd": cmd, "root": str(r), "returncode": code, "seconds": round(time.time() - t0, 2),
           "output": out[-4000:]}
    _LAST.update(output=res["output"], ok=res["ok"], cmd=cmd, root=str(r), at=time.time())
    return res


def summarize_tests(res: dict) -> str:
    out = (res.get("output") or "").strip()
    tail = "\n".join(out.splitlines()[-8:]) if out else "(no output)"
    status = "PASS ✅" if res.get("ok") else "FAIL ❌"
    return f"Tests {status} ({res.get('seconds', 0)}s) — {res.get('cmd', '')}\n{tail[:1200]}"


def explain_error(text: str | None = None) -> str:
    """Local rule-based diagnosis of a traceback/error message (no AI call)."""
    src = (text or "").strip()
    source = "text"
    if not src:
        try:
            import win32clipboard
            win32clipboard.OpenClipboard()
            try:
                src = str(win32clipboard.GetClipboardData(win32clipboard.CF_UNICODETEXT) or "")
            finally:
                win32clipboard.CloseClipboard()
            source = "clipboard"
        except Exception:
            src = ""
    if not src:
        src = _LAST.get("output") or ""
        source = "last test output"
    if not src.strip():
        return "Explain karne ke liye error text do ya pehle 'run tests' karo (ya error clipboard me copy karo)."
    lines = [ln for ln in src.splitlines() if ln.strip()]
    last = lines[-1].strip() if lines else ""
    m = re.match(r"([A-Za-z_][\w.]*(?:Error|Exception|Exit|Warning|Timeout))(?::\s*(.*))?", last)
    etype, msg = (m.group(1).split(".")[-1], (m.group(2) or "").strip()) if m else (last[:60], "")
    rules = [
        (r"ModuleNotFoundError|No module named", "Package install nahi hai", "pip/uv se install karo (e.g. `uv pip install <package>`), ya import ka naam/venv check karo."),
        (r"ImportError|cannot import name", "Import/galat naam ya circular import", "Export ka naam aur `__init__.py` check karo; circular import ho to local import karo."),
        (r"SyntaxError|IndentationError|TabError", "Python syntax/indent galat", "Line number par colon, brackets aur mix tabs/spaces check karo."),
        (r"FileNotFoundError|No such file", "File/path exist nahi karti", "Path relative vs absolute check karo; file shift hui ho to update karo."),
        (r"PermissionError|WinError 5\b|Access is denied", "Permission denied", "File kisi aur process me open hai, ya admin/read-only path hai — band karke ya writable path use karo."),
        (r"KeyError", "Dict/JSON me key missing", "Key spelling aur `.get()` default check karo; input data ka schema dekho."),
        (r"TypeError", "Type mismatch (None / wrong argument)", "Function ko diye gaye argument aur None values traceback ke frame par check karo."),
        (r"ConnectionError|ConnectionRefused|NewConnectionError|Timeout|timed out", "Network/service reachable nahi ya slow", "Server chal raha hai? URL/port/firewall/proxy check karo aur retry/timeout badhao."),
        (r"Address already in use|EADDRINUSE|10048", "Port already busy", "Purana process band karo ya doosra port use karo."),
        (r"AssertionError", "Test assertion fail hua", "Expected vs actual values dekho; code ya test expectation jo galat ho use fix karo."),
        (r"not recognized as an internal or external command|command not found|No module named pytest", "Command/package PATH me nahi", "Sahi venv activate karo ya package install karo."),
        (r"WinError 10053|ConnectionAborted", "Connection client ne beech me band kiya", "Server timeout/close se pehle response bhej raha hai ya client retry karo."),
        (r"MemoryError", "Memory khatam", "Bade data ko chunks me process karo ya memory free karo."),
    ]
    hints = [(cause, fix) for pat, cause, fix in rules if re.search(pat, src, re.I)]
    where = ""
    for ln in reversed(lines[:-1]):
        fm = re.search(r'File "([^"]+)", line (\d+)', ln)
        if fm:
            where = f" at {fm.group(1)}:{fm.group(2)}"
            break
    out = [f"Error: {etype}{' — ' + msg[:200] if msg else ''} ({source}{where})"]
    if hints:
        for cause, fix in hints[:2]:
            out.append(f"Kya hua: {cause}\nFix: {fix}")
    else:
        out.append("Ye ek generic error hai — traceback ki last 2 lines aur us line ka code dekho.")
    fails = re.findall(r"(?:FAILED|ERROR)\s+([^\s]+)", src)
    if fails:
        out.append("Failing: " + ", ".join(dict.fromkeys(fails))[:300])
    return "\n".join(out)


def apply_patch_and_test(patch_text: str, root: str | Path | None = None, timeout: float = 120.0,
                         test_cmd: str | None = None) -> dict:
    """Safely apply a unified diff to a git repo and run tests; revert automatically if tests fail."""
    r = find_root(root)
    patch = str(patch_text or "")
    if "@@" not in patch:
        return {"ok": False, "applied": False, "reverted": False, "message": "Ye valid unified diff nahi lag raha (@@ hunk missing)."}
    if not (r / ".git").exists():
        return {"ok": False, "applied": False, "reverted": False, "message": f"{r} git repository nahi hai — safe patch ke liye git chahiye."}
    tmp = Path(tempfile.mkstemp(suffix=".patch")[1])
    try:
        tmp.write_text(patch, encoding="utf-8")
        chk_code, chk = _run(["git", "-C", str(r), "apply", "--check", str(tmp)], r)
        if chk_code != 0:
            return {"ok": False, "applied": False, "reverted": False, "message": f"Patch apply nahi hua (check fail): {chk[:240]}"}
        code, out = _run(["git", "-C", str(r), "apply", str(tmp)], r)
        if code != 0:
            return {"ok": False, "applied": False, "reverted": False, "message": f"git apply fail: {out[:240]}"}
        res = run_tests(r, timeout=timeout, test_cmd=test_cmd)
        if res["ok"]:
            return {"ok": True, "applied": True, "reverted": False,
                    "message": "Patch apply hua aur tests pass ✅ — changes rakhe gaye hain.",
                    "test": res}
        rev_code, rev = _run(["git", "-C", str(r), "apply", "-R", str(tmp)], r)
        return {"ok": False, "applied": True, "reverted": rev_code == 0,
                "message": ("Tests fail hue, isliye patch revert kar diya gaya." if rev_code == 0
                            else f"Tests fail hue aur revert bhi fail hua: {rev[:160]}"),
                "test": res, "revert_error": rev if rev_code else ""}
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def loop_patch_and_test(patches, root: str | Path | None = None, timeout: float = 120.0,
                        test_cmd: str | None = None, on_attempt=None) -> dict:
    """0.46.0: try candidate unified diffs one by one (safe apply → test → auto-revert failures); stop at first pass.
    A safe retry loop for the coding companion — callers can feed LLM/hand-written candidates; nothing is committed."""
    cands = [patches] if isinstance(patches, str) else list(patches or [])
    tried = []
    last = None
    for i, patch in enumerate(cands):
        res = apply_patch_and_test(patch, root=root, timeout=timeout, test_cmd=test_cmd)
        last = res
        tried.append({"attempt": i + 1, "ok": bool(res.get("ok")), "applied": bool(res.get("applied")),
                      "reverted": bool(res.get("reverted")), "message": str(res.get("message") or "")[:180]})
        if on_attempt is not None:
            try:
                on_attempt(i + 1, res)
            except Exception:
                pass
        if res.get("ok"):
            return {"ok": True, "attempts": i + 1, "result": res, "tried": tried}
    return {"ok": False, "attempts": len(tried), "result": last, "tried": tried,
            "error": "Koi patch tests pass nahi kiya." if cands else "Koi patch candidate nahi diya."}
