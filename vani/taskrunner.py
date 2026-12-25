"""Windows Task Scheduler bridge for Auto Research (0.46.0 — Tier 3 schedules without the tray app).

Registers a per-user scheduled task (every 15 min) that runs `pythonw -m vani --schedule-once`.
That CLI claims due schedules through the same atomic claim_due() store the tray daemon uses, so a schedule is
never run twice and still catches up (120 min window) when the tray app is closed. Nothing runs elevated;
`schtasks` is only invoked on explicit install/remove/status requests.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TASK_NAME = "DeepAutoResearchSchedules"
MINUTES = 15


def _root(root=None) -> Path:
    if root:
        return Path(root)
    return Path(__file__).resolve().parent.parent


def _pythonw(python_exe=None) -> str:
    exe = Path(python_exe or sys.executable)
    if os.name == "nt" and exe.name.lower() == "python.exe":
        cand = exe.with_name("pythonw.exe")
        if cand.is_file():
            return str(cand)
    return str(exe)


def build_command(python_exe=None, root=None) -> str:
    """Command the scheduled task runs (quoted paths)."""
    exe = _pythonw(python_exe)
    return f'"{exe}" -m vani --schedule-once'


def _run_schtasks(args: list[str], timeout: float = 25.0) -> tuple[int, str, str]:
    if os.name != "nt":
        return 1, "", "Windows only"
    try:
        cp = subprocess.run(["schtasks", *args], capture_output=True, text=True, timeout=timeout,
                            encoding="utf-8", errors="replace",
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return int(cp.returncode), (cp.stdout or "").strip(), (cp.stderr or "").strip()
    except Exception as e:
        return 1, "", f"{type(e).__name__}: {str(e)[:120]}"


def install(python_exe=None, root=None, minutes: int = MINUTES, runner=None) -> dict:
    runner = runner or _run_schtasks
    cmd = build_command(python_exe, root)
    rootp = str(_root(root))
    # /TR max length ~261 chars; wrap a cmd /c cd to repo root so relative imports/files resolve
    tr = f'cmd /c cd /d "{rootp}" && {cmd}'
    rc, out, err = runner(["/Create", "/F", "/SC", "MINUTE", "/MO", str(max(1, int(minutes))), "/TN", TASK_NAME, "/TR", tr])
    return {"ok": rc == 0, "task": TASK_NAME, "command": tr, "minutes": int(minutes), "rc": rc,
            "output": (out or err)[:500], "error": "" if rc == 0 else (err or out or "schtasks failed")[:300]}


def remove(runner=None) -> dict:
    runner = runner or _run_schtasks
    rc, out, err = runner(["/Delete", "/F", "/TN", TASK_NAME])
    # deleting a missing task returns non-zero on some builds; treat "not found" as already removed
    msg = (out + " " + err).lower()
    ok = rc == 0 or "cannot find" in msg or "nahi mil" in msg or "not found" in msg
    return {"ok": ok, "task": TASK_NAME, "rc": rc, "output": (out or err)[:400],
            "error": "" if ok else (err or out or "schtasks delete failed")[:300]}


def status(runner=None) -> dict:
    runner = runner or _run_schtasks
    rc, out, err = runner(["/Query", "/TN", TASK_NAME, "/FO", "LIST"])
    return {"ok": True, "task": TASK_NAME, "installed": rc == 0, "command": build_command(),
            "minutes": MINUTES, "query": (out or err)[:600]}


def summary(runner=None) -> str:
    st = status(runner)
    if st.get("installed"):
        return (f"Task Scheduler: '{TASK_NAME}' installed (every {MINUTES} min) — tray app band ho to bhi due schedules chalenge. "
                f"Command: {st.get('command')}")
    return (f"Task Scheduler: '{TASK_NAME}' installed nahi hai. Bolo 'schedule task install karo' (ya portal Today tab) — "
            f"har {MINUTES} min `python -m vani --schedule-once` chalega, tray app band ho to bhi.")


def run_due_now(now=None, worker=None, max_runs: int = 3) -> list[dict]:
    """Claim due schedules via the shared store and run them sequentially (used by --schedule-once)."""
    from . import research_schedule as rs
    from datetime import datetime
    due = rs.claim_due(now or datetime.now())
    results = []
    for sched in due[:max(1, int(max_runs))]:
        try:
            res = rs.run_schedule_job(rs.get_schedule(sched["id"]) or sched, worker=worker)
            results.append({"id": sched.get("id"), "ok": bool(res.get("ok")), "status": res.get("status"),
                            "message": str(res.get("message") or "")[:200]})
        except Exception as e:
            results.append({"id": sched.get("id"), "ok": False, "status": "failed",
                            "message": f"{type(e).__name__}: {str(e)[:160]}"})
    return results
