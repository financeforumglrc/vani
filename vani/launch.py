"""Local, explicit launches. Never capture camera frames or inspect Chrome tabs.

Everyday apps open on this PC with no AI call and no browser involved. Only the allow-listed
names below are recognized; anything with an extra target ("open my project in VS Code") or
a web address falls through to the browser agent instead.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time

# (pattern for the app name, kind) -- more specific names first, matched against the whole tail.
_APPS = [
    (r"file explorer|explorer|file manager", "explorer"),
    (r"downloads?(?: folder| files)?", "downloads"),
    (r"task manager", "taskmgr"),
    (r"command prompt|command line|powershell|terminal|cmd(?: exe)?|shell", "terminal"),
    (r"visual studio code|vs ?code", "vscode"),
    (r"notepad", "notepad"),
    (r"calculator|calc", "calculator"),
    (r"(?:ms )?paint", "paint"),
    (r"(?:windows |pc )?settings|control panel", "settings"),
    (r"microsoft word|word", "word"),
    (r"microsoft excel|excel", "excel"),
    (r"microsoft powerpoint|powerpoint", "powerpoint"),
    (r"microsoft edge|edge", "edge"),
]
_APP_TAIL = "|".join(f"(?:{p})" for p, _ in _APPS)


def request(text: str) -> str | None:
    text = re.sub(r"[^\w]+", " ", (text or "").lower()).strip()
    text = re.sub(r"^(?:(?:hey )?(?:deep ki vani|deepu|deepoo|deep|vani|vaani) )?(?:can you |could you |would you )?(?:please )?", "", text)
    text = re.sub(r" please$", "", text)
    m_hi = re.fullmatch(r"(.+?)\s+(?:kholo|khol do|khol de|open karo|chalu karo|start karo|chala do)", text)
    if m_hi:
        return request("open " + m_hi[1])  # Hinglish open suffix -> same allow-listed app regex below
    match = re.fullmatch(r"(?:open|start|launch|bring up|switch to|turn on) (?:up )?(?:(?:the|my|windows|microsoft|pc|laptop) )*"
                         r"(camera|webcam|(?:google )?chrome)(?: app| application)?"
                         r"(?: (?:of|on|in|for) (?:my |the )?(?:windows|pc|laptop)(?: 10| 11)?)?", text)
    if match:
        return "chrome" if "chrome" in match[1] else "camera"
    match = re.fullmatch(r"(?:open|start|launch|bring up|switch to|turn on) (?:up )?"
                         r"(?:(?:the|my|windows|microsoft|pc|laptop) )*(" + _APP_TAIL + r")"
                         r"(?: (?:app|application|window))?", text)
    if match:
        name = match[1]
        for pattern, kind in _APPS:
            if re.fullmatch(pattern, name):
                return kind
    return None


def _process_names() -> set[str]:
    import psutil
    names = set()
    for p in psutil.process_iter(["name"]):
        if p.info.get("name"):
            names.add(p.info["name"].lower())
    return names


def _which(*candidates: str) -> str | None:
    for c in candidates:
        if not c:
            continue
        expanded = os.path.expandvars(c)
        found = shutil.which(expanded)
        if found:
            return found
        if os.path.isfile(expanded):
            return expanded
    return None


def _wait_process(proc_names: list[str], timeout: float = 6.0) -> bool:
    wanted = {n.lower() for n in proc_names}
    end = time.time() + timeout
    while time.time() < end:
        if _process_names() & wanted:
            return True
        time.sleep(0.2)
    return False


def _start(cmd: list[str] | str, label: str, proc_names: list[str], *, uri: bool = False,
           flags: int = 0) -> str:
    try:
        if uri:
            os.startfile(cmd)  # type: ignore[arg-type]
        else:
            subprocess.Popen(cmd, creationflags=flags)  # type: ignore[arg-type]
    except Exception as e:
        return f"I couldn't open {label}: {str(e)[:120]}"
    if _wait_process(proc_names):
        return f"{label} is open."
    return f"I asked Windows to open {label}, but couldn't verify it started."


def _exe_app(kind: str) -> str:
    """Launch an allow-listed Windows app and verify its process appeared."""
    system = os.environ.get("SystemRoot", r"C:\Windows")
    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")
    if kind == "notepad":
        exe = _which("notepad.exe", rf"{system}\System32\notepad.exe", rf"{system}\notepad.exe")
        return _start([exe], "Notepad", ["notepad.exe"]) if exe else "I couldn't find Notepad on this PC."
    if kind == "calculator":
        exe = _which("calc.exe", rf"{system}\System32\calc.exe")
        return (_start([exe], "Calculator", ["CalculatorApp.exe", "Calculator.exe", "calc.exe"])
                if exe else "I couldn't find Calculator on this PC.")
    if kind == "paint":
        exe = _which("mspaint.exe", rf"{system}\System32\mspaint.exe")
        return _start([exe], "Paint", ["mspaint.exe"]) if exe else "I couldn't find Paint on this PC."
    if kind in ("explorer", "downloads"):
        exe = _which("explorer.exe", rf"{system}\explorer.exe")
        if not exe:
            return "I couldn't find File Explorer on this PC."
        label = "Downloads in File Explorer" if kind == "downloads" else "File Explorer"
        cmd = [exe, "shell:Downloads"] if kind == "downloads" else [exe]
        return _start(cmd, label, ["explorer.exe"])
    if kind == "taskmgr":
        exe = _which("taskmgr.exe", rf"{system}\System32\Taskmgr.exe")
        return _start([exe], "Task Manager", ["Taskmgr.exe"]) if exe else "I couldn't find Task Manager on this PC."
    if kind == "terminal":
        exe = _which("cmd.exe", rf"{system}\System32\cmd.exe")
        if not exe:
            return "I couldn't find Command Prompt on this PC."
        return _start([exe], "Command Prompt", ["cmd.exe"], flags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
    if kind == "settings":
        return _start("ms-settings:", "Windows Settings", ["SystemSettings.exe"], uri=True)
    if kind == "vscode":
        exe = _which("code.exe", rf"{local}\Programs\Microsoft VS Code\Code.exe",
                     rf"{pf}\Microsoft VS Code\Code.exe", rf"{pf86}\Microsoft VS Code\Code.exe")
        return _start([exe], "VS Code", ["Code.exe"]) if exe else "I couldn't find VS Code on this PC."
    if kind == "edge":
        exe = _which("msedge.exe", rf"{pf86}\Microsoft\Edge\Application\msedge.exe",
                     rf"{pf}\Microsoft\Edge\Application\msedge.exe")
        return _start([exe], "Microsoft Edge", ["msedge.exe"]) if exe else "I couldn't find Microsoft Edge on this PC."
    office = {
        "word": ("Microsoft Word", "WINWORD.EXE", ["winword.exe"]),
        "excel": ("Microsoft Excel", "EXCEL.EXE", ["excel.exe"]),
        "powerpoint": ("PowerPoint", "POWERPNT.EXE", ["powerpnt.exe"]),
    }
    if kind in office:
        label, name, procs = office[kind]
        exe = _which(name, rf"{pf}\Microsoft Office\root\Office16\{name}",
                     rf"{pf86}\Microsoft Office\root\Office16\{name}",
                     rf"{pf}\Microsoft Office\Office16\{name}", rf"{pf86}\Microsoft Office\Office16\{name}")
        return _start([exe], label, procs) if exe else f"I couldn't find {label} on this PC."
    raise ValueError("Unknown launch request")


def launch(kind: str) -> str:
    if kind == "camera":
        try:
            os.startfile("microsoft.windows.camera:")
        except Exception as e:
            return f"I couldn't open Windows Camera: {str(e)[:120]}"
        for _ in range(40):
            if "windowscamera.exe" in _process_names():
                return "Windows Camera is running."
            time.sleep(0.2)
        return "I asked Windows to open Camera but couldn't verify it started."
    if kind == "chrome":
        existing = _focus_existing_chrome()
        if existing:
            return existing
        from .browser import find_chrome
        subprocess.Popen([str(find_chrome())])
        return "Opened Google Chrome."
    return _exe_app(kind)


def _focus_existing_chrome() -> str | None:
    """If a Chrome window is already open, bring that exact window forward instead of launching a new one."""
    try:
        from . import desktop
        wins = desktop._scan_windows()
        cands = []
        for w in wins:
            exe = (w.exe or "").lower()
            cls = (w.cls or "")
            title = (w.title or "").lower()
            if exe in ("chrome", "chrome.exe") or cls.startswith("Chrome_WidgetWin") or \
                    title.endswith("google chrome") or " - google chrome" in title:
                cands.append(w)
        if not cands:
            return None
        # Prefer a normal (non-minimized) window; _scan_windows is already topmost-first.
        cands.sort(key=lambda w: 1 if w.iconic else 0)
        w = cands[0]
        if desktop._bring_front_hwnd(w.hwnd):
            return f"Switched to the Chrome window already open: {w.title[:90]}"
    except Exception as e:
        print(f"[launch] could not focus existing Chrome: {e}")
    return None
