"""Always-on background agent (0.28.0): keep Deep connected to the phone without OpenCode or any terminal open.

Deep's PC brain (phone server + tunnel + AI providers + Android-agent planner) runs inside the supervised
``pythonw -m vani --supervise`` process — a plain background process that does **not** need OpenCode, this repo's
editor, or any console window. Two pieces make that reliable:

* :func:`install_autostart` — creates/repairs the Windows Startup shortcut ``Deep.lnk`` so Deep starts by itself at
  every Windows login from this code root (no OpenCode needed).
* :func:`launch_detached` — starts the supervisor through WMI (``Win32_Process.Create`` → parent is the Windows
  WMI provider host, not OpenCode/this shell), so closing OpenCode / the terminal cannot take Deep down with it.

The supervisor keeps its single-instance mutex and restarts the app if it ever exits (see ``supervisor.py``), and
tray "Quit Deep completely" is the only thing that stops remote mode for good.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHORTCUT_NAME = "Deep.lnk"
ARGS = "-m vani --supervise"


def startup_dir() -> Path:
    """Current user's Windows Startup folder (no admin needed)."""
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"


def shortcut_path() -> Path:
    return startup_dir() / SHORTCUT_NAME


def _pythonw(root: Path | None = None) -> Path:
    root = Path(root or ROOT)
    cand = root / ".venv" / "Scripts" / "pythonw.exe"
    if cand.is_file():
        return cand
    exe = Path(sys.executable)
    pw = exe.with_name("pythonw.exe")
    return pw if pw.is_file() else exe


def _norm(p: str | Path | None) -> str:
    s = str(p or "").strip().strip('"')
    return os.path.normcase(os.path.normpath(s)) if s else ""


def _com_init() -> None:
    """Make sure COM is initialized on this thread before using WScript.Shell (tests/worker threads)."""
    try:
        import pythoncom
        pythoncom.CoInitialize()
    except Exception:
        pass


def _read_lnk(path: Path) -> dict:
    """Read target / args / working dir of a .lnk shortcut (Windows Script Host)."""
    try:
        _com_init()
        import win32com.client
        sh = win32com.client.Dispatch("WScript.Shell")
        sc = sh.CreateShortcut(str(path))
        return {"target": str(sc.TargetPath or ""), "args": str(sc.Arguments or ""), "workdir": str(sc.WorkingDirectory or "")}
    except Exception as e:  # pragma: no cover - only on broken COM
        return {"error": f"{type(e).__name__}: {str(e)[:110]}", "target": "", "args": "", "workdir": ""}


def status(root: Path | None = None, startup: Path | None = None) -> dict:
    """Always-on / auto-start status for the dashboard (never raises)."""
    root = Path(root or ROOT)
    sp = (Path(startup) / SHORTCUT_NAME) if startup is not None else shortcut_path()
    want_py = _pythonw(root)
    out = {
        "platform": sys.platform, "root": str(root), "shortcut": str(sp), "autostart": False,
        "matches_current": False, "target": "", "args": "", "workdir": "", "expected_target": str(want_py),
        "expected_args": ARGS, "supervised": bool(os.environ.get("VANI_SUPERVISED")),
        "detached_launch": sys.platform == "win32", "method": "Windows Startup shortcut (login par khud start)",
        "note": "", "error": "", "background_agent": True,
        "phone_brain": "PC par background process me chalta hai — OpenCode/terminal/editor ki zaroorat nahi",
    }
    if sys.platform != "win32":
        out["note"] = "Auto-start shortcut Windows-only hai."
        return out
    try:
        if not sp.is_file():
            out["note"] = "Auto-start shortcut missing — 'Auto-start set karo' dabao (Windows login par Deep khud start hoga)."
            return out
        info = _read_lnk(sp)
        out.update(target=info.get("target", ""), args=info.get("args", ""), workdir=info.get("workdir", ""),
                   error=info.get("error", ""))
        out["autostart"] = bool(out["target"])
        out["matches_current"] = bool(out["target"] and _norm(out["target"]) == _norm(want_py)
                                      and out["args"].strip() == ARGS and _norm(out["workdir"]) == _norm(root))
        if out["matches_current"]:
            out["note"] = "ON — Windows login par Deep khud start hota hai; OpenCode/terminal band ho to bhi phone agent chalta rahega (jab tak PC on hai)."
        elif out["autostart"]:
            out["note"] = "Shortcut purani jagah/args par point kar raha hai — 'Auto-start repair karo' se current Deep se jod do."
    except Exception as e:  # pragma: no cover
        out["error"] = f"{type(e).__name__}: {str(e)[:110]}"
    return out


def install_autostart(root: Path | None = None, startup: Path | None = None) -> dict:
    """Create / repair the Startup shortcut pointing at this code root + venv pythonw (no admin, no OpenCode)."""
    if sys.platform != "win32":
        raise RuntimeError("Auto-start shortcut sirf Windows par available hai.")
    root = Path(root or ROOT)
    sd = Path(startup) if startup is not None else startup_dir()
    sd.mkdir(parents=True, exist_ok=True)
    sp = sd / SHORTCUT_NAME
    py = _pythonw(root)
    icon = root / "assets" / "vani.ico"
    _com_init()
    import win32com.client
    sh = win32com.client.Dispatch("WScript.Shell")
    sc = sh.CreateShortcut(str(sp))
    sc.TargetPath = str(py)
    sc.Arguments = ARGS
    sc.WorkingDirectory = str(root)
    if icon.is_file():
        sc.IconLocation = str(icon)
    sc.Description = "Deep — always-on background agent (phone + voice); OpenCode ki zaroorat nahi"
    sc.Save()
    return status(root=root, startup=sd)


def launch_detached(root: Path | None = None, pythonw: Path | None = None) -> dict:
    """Start ``pythonw -m vani --supervise`` via WMI so it is not a child of OpenCode / the current terminal.

    The supervisor's single-instance mutex makes this a harmless no-op if Deep is already running."""
    root = Path(root or ROOT)
    py = Path(pythonw) if pythonw else _pythonw(root)
    cmd = f'"{py}" {ARGS}'
    if sys.platform != "win32":
        return {"ok": False, "pid": 0, "cmd": cmd, "error": "Windows only"}

    def q(s: str) -> str:
        return str(s).replace("'", "''")

    ps = ("$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{ CommandLine = '"
          + q(cmd) + "'; CurrentDirectory = '" + q(str(root)) + "' }; Write-Output (\"$($r.ReturnValue) $($r.ProcessId)\")")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=40,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        parts = (r.stdout or "").strip().split()
        rv = int(parts[0]) if parts else -1
        pid = int(parts[1]) if len(parts) > 1 else 0
        err = "" if rv == 0 else ((r.stderr or "").strip()[:160] or f"WMI Win32_Process.Create returned {rv}")
        return {"ok": rv == 0, "pid": pid, "cmd": cmd, "error": err}
    except Exception as e:
        return {"ok": False, "pid": 0, "cmd": cmd, "error": f"{type(e).__name__}: {str(e)[:120]}"}
