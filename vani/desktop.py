"""Windows apps for Deep: open/focus/maximize/minimize/close windows, read the UI Automation tree and act on it,
fast direct dictation (type exact text into the app in front), file dialogs and the visible terminal.

Reliability notes (0.12.1 deep checkup):
- Window enumeration/matching no longer touches UI Automation: it uses Win32 (titles, classes, process names,
  minimized state, DWM cloaked state). "Microsoft Word" resolves to Word, never to "Microsoft To Do".
- Every UI Automation call is executed on one long-lived COM thread (vani.uia). Controls are never created on one
  thread and used/released on another; transient COM errors are caught and reported instead of crashing a task.
- Typing pastes through the clipboard with the keyboard library (not UIA SendKeys) and waits long enough before
  restoring the old clipboard so slow apps (Electron/Office) paste the right text.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path

import uiautomation as auto

# what is worth showing the AI (the rest is layout noise)
_ACTIONABLE = {"ButtonControl", "MenuItemControl", "EditControl", "ComboBoxControl", "CheckBoxControl",
               "RadioButtonControl", "TabItemControl", "ListItemControl", "TreeItemControl", "HyperlinkControl",
               "SplitButtonControl", "SliderControl", "SpinnerControl", "DataItemControl", "MenuBarControl",
               "DocumentControl", "ToolBarControl"}
_TEXTY = {"TextControl", "HeaderItemControl", "TitleBarControl", "StatusBarControl"}
_MAX_ELEMENTS = 220

START_MENUS = [Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs",
               Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / r"Microsoft\Windows\Start Menu\Programs"]

ALIASES = {  # what people say -> a Start Menu name or a command
    "vs code": "Visual Studio Code", "vscode": "Visual Studio Code", "code": "Visual Studio Code",
    "visual studio code": "Visual Studio Code", "filmora": "Wondershare Filmora", "wondershare": "Wondershare Filmora",
    "notepad": "cmd:notepad.exe", "calculator": "cmd:calc.exe", "explorer": "cmd:explorer.exe",
    "file explorer": "cmd:explorer.exe", "files": "cmd:explorer.exe", "paint": "cmd:mspaint.exe",
    "terminal": "terminal", "powershell": "terminal", "command prompt": "cmd:cmd.exe", "cmd": "cmd:cmd.exe",
    "settings": "cmd:ms-settings:", "windows settings": "cmd:ms-settings:", "task manager": "cmd:taskmgr.exe",
    # speech-to-text hears "Claude" as "cloud"/"clod"; the desktop app is meant, never an AWS tab
    "cloud": "Claude", "clod": "Claude", "claude": "Claude", "claude desktop": "Claude", "claude code": "Claude",
    "cloud code": "Claude", "claude app": "Claude", "cloud app": "Claude",
    "chrome": "Google Chrome", "google chrome": "Google Chrome", "browser": "Google Chrome",
    "edge": "Microsoft Edge", "microsoft edge": "Microsoft Edge",
    "word": "Word", "microsoft word": "Word", "ms word": "Word", "winword": "Word",
    "excel": "Excel", "microsoft excel": "Excel", "ms excel": "Excel",
    "powerpoint": "PowerPoint", "microsoft powerpoint": "PowerPoint", "ms powerpoint": "PowerPoint",
    "outlook": "Outlook", "microsoft outlook": "Outlook",
    "to do": "Microsoft To Do", "microsoft to do": "Microsoft To Do", "ms to do": "Microsoft To Do", "todo": "Microsoft To Do",
    "opencode": "OpenCode", "open code": "OpenCode", "opencode cli": "OpenCode",
    "microsoft store": "Microsoft Store", "store": "Microsoft Store",
}
_BROWSERS = ("chrome", "msedge", "firefox", "brave", "opera")

# canonical app id -> tokens that appear in the process executable name
_EXE_HINTS = {
    "word": ("winword",), "excel": ("excel",), "powerpoint": ("powerpnt",), "outlook": ("outlook",),
    "chrome": ("chrome",), "edge": ("msedge",), "firefox": ("firefox",), "brave": ("brave",), "opera": ("opera",),
    "code": ("code",), "opencode": ("opencode",), "claude": ("claude",),
    "notepad": ("notepad",), "explorer": ("explorer",), "calculator": ("calculatorapp", "calculator", "calc"),
    "paint": ("mspaint",), "terminal": ("windowsterminal", "powershell", "pwsh"), "cmd": ("cmd",),
    "settings": ("systemsettings",), "task manager": ("taskmgr",), "microsoft store": ("winstore", "store"),
    "to do": ("todo", "microsoft.todos"), "camera": ("windowscamera",), "filmora": ("filmora",),
    "whatsapp": ("whatsapp",), "telegram": ("telegram",), "discord": ("discord",), "slack": ("slack",),
    "spotify": ("spotify",), "zoom": ("zoom",), "teams": ("teams", "ms-teams"),
}
_BROWSER_CANON = {"chrome", "edge", "firefox", "brave", "opera"}
_PASSWORD_EXES = ("keepass", "keepassxc", "bitwarden", "1password", "lastpass", "dashlane", "enpass", "protonpass", "keeper")
_SECRET_TITLE = re.compile(r"(?:^|[\s\\/●•])(?:\.env(?!\.example)(?:\.[\w-]+)?|credentials[\w.-]*|secrets?[\w.-]*|"
                           r"id_rsa\w*|[\w.-]+\.(?:pem|key|pfx|p12|kdbx))(?:\s|$| -)|"
                           r"\b(?:password manager|passwords?|stored passwords|saved passwords|api keys?|secret keys?)\b", re.I)
_SHELL_TITLES = {"Program Manager", "Windows Input Experience", "Microsoft Text Input Application", "Search",
                 "Start", "SearchHost", "Widgets", "Program Manager", "Default IME", "MSCTFIME UI",
                 "Windows Shell Experience Host", "Task Switching", "Action center", "Notification Center"}
_SHELL_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Windows.UI.Core.CoreWindow",
                  "MultitaskingViewFrame", "ForegroundStaging", "ApplicationManager_ImmersiveShellWindow"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

# apps that show no controls to Deep: what their keyboard can do
APP_SHORTCUTS = {
    "filmora": "Filmora shows no elements, but you may LOOK at it: app_look (a picture of the Filmora window, read by "
               "the decider) gives what is on screen and screen points; then app_drag / app_point_click at those points, "
               "and app_look again to check. To put a clip on the timeline: drag its media thumbnail to just right of "
               "the Video 1 track's start (the 'track drop area'); if Filmora asks to match the project to the media, "
               "click 'Match to media'. Prefer keys where a key exists. On its start screen first press ctrl+n (new project) to get to the editor. To bring a video in: find it "
               "with find_files, press ctrl+i (import: opens a normal Windows file dialog), then app_pick_file with its "
               "path. After each key, Filmora's own log says whether the command ran. ctrl+o open project, ctrl+s save, "
               "space play/pause, ctrl+b split at the playhead, delete removes the "
               "selected clip, ctrl+z undo, ctrl+y redo, ctrl+c / ctrl+v copy/paste a clip, ctrl+e export (the export "
               "window is not readable either: tell the user to check it)",
}

# terminal commands that need the user's yes
RISKY_COMMAND = re.compile(
    r"\b(rm|rmdir|del|erase|rd|remove-item|format|diskpart|shutdown|restart-computer|stop-computer|reg\s+delete|"
    r"remove-itemproperty|net\s+user|set-executionpolicy|takeown|icacls|cipher|bcdedit|clear-disk|"
    r"remove-partition|uninstall|winget\s+(un)?install|choco\s+install|pip\s+uninstall|npm\s+(un)?install\s+-g|"
    r"git\s+(commit|push|reset\s+--hard|clean)|kill|taskkill|stop-process|drop\s+(table|database)|"
    r"invoke-webrequest|iwr|curl|wget|invoke-expression|iex)\b", re.I)


# ---------------- window information (Win32 only; no COM) ----------------
class WinInfo:
    __slots__ = ("hwnd", "title", "cls", "pid", "exe", "iconic")

    def __init__(self, hwnd: int, title: str, cls: str, pid: int, exe: str, iconic: bool):
        self.hwnd, self.title, self.cls, self.pid, self.exe, self.iconic = hwnd, title, cls, pid, exe, iconic

    def __repr__(self):
        return f"WinInfo({self.title!r}, {self.exe!r})"


def _proc_stem(pid: int) -> str:
    try:
        import psutil
        return Path(psutil.Process(pid).name()).stem
    except Exception:
        pass
    try:
        import win32api, win32con, win32process
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            return Path(win32process.GetModuleFileNameEx(h, 0)).stem
        finally:
            try:
                win32api.CloseHandle(h)
            except Exception:
                pass
    except Exception:
        return ""


def _raw_foreground() -> WinInfo | None:
    """The raw foreground window info, including Deep's own windows (so callers can refuse safely)."""
    try:
        import win32gui
        return _info_for_hwnd(win32gui.GetForegroundWindow())
    except Exception:
        return None


def _info_for_hwnd(hwnd: int) -> WinInfo | None:
    try:
        import win32gui, win32process
        if not hwnd or not win32gui.IsWindow(hwnd):
            return None
        title = win32gui.GetWindowText(hwnd) or ""
        cls = win32gui.GetClassName(hwnd) or ""
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return WinInfo(int(hwnd), title, cls, int(pid), _proc_stem(int(pid)), bool(win32gui.IsIconic(hwnd)))
    except Exception:
        return None


def _is_cloaked(hwnd: int) -> bool:
    """True for hidden UWP background windows (Calculator, Photos… preloaded but not on screen)."""
    try:
        import ctypes
        from ctypes import wintypes
        val = wintypes.DWORD(0)
        res = ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(val), ctypes.sizeof(val))
        return res == 0 and val.value != 0
    except Exception:
        return False


def _scan_windows(include_owned: bool = False) -> list[WinInfo]:
    """Visible top-level app windows in Z order (topmost first): Win32 only, includes minimized windows."""
    import win32gui, win32con
    own = os.getpid()
    out: list[WinInfo] = []

    def keep(h, _):
        try:
            if not win32gui.IsWindowVisible(h):
                return True
            ex = win32gui.GetWindowLong(h, win32con.GWL_EXSTYLE)
            if ex & win32con.WS_EX_TOOLWINDOW:
                return True
            title = (win32gui.GetWindowText(h) or "").strip()
            if not title or title in _SHELL_TITLES:
                return True
            cls = win32gui.GetClassName(h) or ""
            if cls in _SHELL_CLASSES or cls.startswith("Shell_"):
                return True
            owner = win32gui.GetWindow(h, win32con.GW_OWNER)
            if owner and not include_owned:
                return True
            iconic = bool(win32gui.IsIconic(h))
            if not iconic:
                l, t, r, b = win32gui.GetWindowRect(h)
                if r - l <= 120 or b - t <= 80:
                    return True
            if _is_cloaked(h):
                return True
            _, pid = win32process.GetWindowThreadProcessId(h)
            if not pid or pid == own:
                return True  # never Deep's own overlay/settings windows
            out.append(WinInfo(int(h), title, cls, int(pid), _proc_stem(int(pid)), iconic))
        except Exception:
            pass
        return True

    import win32process
    try:
        win32gui.EnumWindows(keep, None)
    except Exception:
        pass
    return out


# ---------------- app name matching ----------------
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9+#.]+", " ", (s or "").lower()).strip()


def _phrase_in(text: str, phrase: str) -> bool:
    p = _norm(phrase)
    if not p:
        return False
    pat = r"(?<![a-z0-9])" + r"\s+".join(re.escape(w) for w in p.split()) + r"(?![a-z0-9])"
    return bool(re.search(pat, (text or "").lower()))


_CMD_CANON = {
    "notepad.exe": "notepad", "calc.exe": "calculator", "calculator.exe": "calculator", "explorer.exe": "explorer",
    "explorer": "explorer", "mspaint.exe": "paint", "ms-settings:": "settings", "taskmgr.exe": "task manager",
    "cmd.exe": "cmd",
}


def _canonical(name: str) -> str | None:
    """Canonical app id for common apps/aliases ('Microsoft Word' -> 'word', 'Google Chrome' -> 'chrome')."""
    k = _norm(name)
    k = re.sub(r"^(?:this|that|the|my|your|our)\s+", "", k).strip()
    if k in ALIASES:
        a = ALIASES[k]
        if a.startswith("cmd:"):
            return _CMD_CANON.get(a[4:].lower())
        k2 = _norm(a)
        if k2 in ("visual studio code", "microsoft to do", "wondershare filmora", "microsoft edge",
                  "google chrome", "microsoft store", "microsoft word", "microsoft excel", "microsoft powerpoint",
                  "open code"):
            return {"visual studio code": "code", "microsoft to do": "to do", "wondershare filmora": "filmora",
                    "microsoft edge": "edge", "google chrome": "chrome", "microsoft store": "microsoft store",
                    "microsoft word": "word", "microsoft excel": "excel", "microsoft powerpoint": "powerpoint",
                    "open code": "opencode"}[k2]
        return k2 or None
    if k in _EXE_HINTS:
        return k
    for pre in ("microsoft ", "ms ", "google ", "windows "):
        if k.startswith(pre):
            rest = k[len(pre):].strip()
            if rest in _EXE_HINTS:
                return rest
    if k in ("todo", "to do list"):
        return "to do"
    if k in ("open code", "opencode cli"):
        return "opencode"
    return None


def _exe_matches(win: WinInfo, canon: str | None) -> bool:
    if not canon:
        return False
    hints = _EXE_HINTS.get(canon, ())
    exe = (win.exe or "").lower()
    if not exe or not hints:
        return False
    # exact process match ('code' must NOT match 'opencode'); allow delimiter variants like 'winstore.app'
    return any(exe == h or exe.startswith(h + ".") or exe.startswith(h + "-") or exe.startswith(h + "_")
               for h in hints)


def _window_score(win: WinInfo, query: str, app_only: bool = False) -> int:
    q = (query or "").strip().strip("\"'").lower()
    if not q:
        return 0
    title = (win.title or "").lower()
    exe = (win.exe or "").lower()
    canon = _canonical(q)
    raw_q = _norm(q)
    # app_only means "looking for an app, not a browser tab whose title happens to contain the word"
    if app_only and exe in _BROWSERS and canon not in _BROWSER_CANON and not any(
            b in raw_q.split() for b in ("chrome", "edge", "firefox", "brave", "opera", "browser")):
        return 0
    best = 0
    if title == q:
        best = max(best, 100)
    if canon:
        if _exe_matches(win, canon):
            best = max(best, 98)
        if _phrase_in(title, canon):
            best = max(best, 92)
        if canon == "to do" and "microsoft to do" in title:
            best = max(best, 96)
    if raw_q:
        if title == raw_q:
            best = max(best, 100)
        elif title.startswith(raw_q):
            best = max(best, 86)
        elif _phrase_in(title, raw_q):
            best = max(best, 82)
        elif raw_q in title:
            best = max(best, 72)
        exe_c = re.sub(r"[^a-z0-9]", "", exe)
        raw_c = re.sub(r"[^a-z0-9]", "", raw_q)
        if exe_c and raw_c and exe_c == raw_c:
            best = max(best, 66)
    if best and win.iconic:
        best -= 1  # prefer a non-minimized window when several match equally
    return max(0, best)


def _pick_window(wins: list[WinInfo], query: str, app_only: bool = False) -> WinInfo | None:
    best: tuple[int, int, WinInfo] | None = None
    for i, w in enumerate(wins):
        s = _window_score(w, query, app_only)
        if s <= 0:
            continue
        if best is None or s > best[0]:
            best = (s, i, w)
    return best[2] if best else None


def _foreground_info() -> WinInfo | None:
    """The app window in front, or None when Deep itself / the shell is in front."""
    try:
        import win32gui
        h = win32gui.GetForegroundWindow()
    except Exception:
        h = 0
    info = _info_for_hwnd(h)
    if info is None or info.pid == os.getpid():
        return None
    if info.title.strip() in _SHELL_TITLES or info.cls in _SHELL_CLASSES or info.cls.startswith("Shell_"):
        return None
    return info


def _hwnd_of(w) -> int:
    if isinstance(w, int):
        return w
    if isinstance(w, WinInfo):
        return w.hwnd
    try:
        return int(w.NativeWindowHandle or 0)
    except Exception:
        return 0


def _title_of(w) -> str:
    if isinstance(w, WinInfo):
        return w.title
    h = _hwnd_of(w)
    try:
        if h:
            import win32gui
            t = win32gui.GetWindowText(h)
            if t:
                return t
    except Exception:
        pass
    try:
        return str(w.Name or "")
    except Exception:
        return ""


def _secret_title(title: str) -> bool:
    return bool(_SECRET_TITLE.search(title or ""))


def _secret_window(w) -> bool:
    """A window showing a secrets file (VS Code tab '.env - project - Visual Studio Code', Notepad…)."""
    return _secret_title(_title_of(w))


def _app_of(w) -> str:
    try:
        h = _hwnd_of(w)
        info = _info_for_hwnd(h)
        if info and info.exe:
            return info.exe
        if info and info.cls:
            return info.cls
    except Exception:
        pass
    try:
        return str(w.ClassName or "app")
    except Exception:
        return "app"


def _bring_front_hwnd(hwnd: int) -> bool:
    """Bring a window to the foreground and verify that Windows actually made it the foreground window."""
    try:
        import win32gui, win32con, win32process
    except Exception:
        return False
    if not hwnd or not win32gui.IsWindow(hwnd):
        return False
    target = win32gui.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
    pid_target = win32process.GetWindowThreadProcessId(target)[1]

    def is_front() -> bool:
        try:
            fg = win32gui.GetForegroundWindow()
            if not fg:
                return False
            if fg == target or fg == hwnd:
                return True
            if win32gui.GetAncestor(fg, 2) in (target, hwnd):
                return True
            # the app's own dialog is in front: still that app
            return win32process.GetWindowThreadProcessId(fg)[1] == pid_target
        except Exception:
            return False

    if is_front():
        return True
    for _ in range(3):
        try:
            if win32gui.IsIconic(target):
                win32gui.ShowWindow(target, win32con.SW_RESTORE)
                time.sleep(0.2)
            try:
                win32gui.SetForegroundWindow(target)
            except Exception:
                pass
            time.sleep(0.12)
            if is_front():
                return True
            # AttachThreadInput lets a background thread set the foreground window reliably
            try:
                import ctypes
                u = ctypes.windll.user32
                fg = win32gui.GetForegroundWindow()
                fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
                tgt_tid = win32process.GetWindowThreadProcessId(target)[0]
                my_tid = ctypes.windll.kernel32.GetCurrentThreadId()
                attached = []
                for tid in {fg_tid, tgt_tid}:
                    if tid and tid != my_tid and u.AttachThreadInput(my_tid, tid, True):
                        attached.append(tid)
                try:
                    if win32gui.IsIconic(target):
                        win32gui.ShowWindow(target, win32con.SW_RESTORE)
                    win32gui.BringWindowToTop(target)
                    win32gui.SetForegroundWindow(target)
                    try:
                        win32gui.SetActiveWindow(target)
                    except Exception:
                        pass
                finally:
                    for tid in attached:
                        u.AttachThreadInput(my_tid, tid, False)
            except Exception:
                pass
            time.sleep(0.15)
            if is_front():
                return True
            # Alt-key trick: Windows allows SetForegroundWindow after a key press in this process
            try:
                import keyboard
                keyboard.send("alt")
                time.sleep(0.05)
                win32gui.SetForegroundWindow(target)
            except Exception:
                pass
            time.sleep(0.2)
            if is_front():
                return True
        except Exception:
            time.sleep(0.15)
    return False


def _bring_front(w) -> None:
    """Compatibility wrapper: bring a Control/hwnd to the front (verifies internally)."""
    _bring_front_hwnd(_hwnd_of(w))


def _resolve_target(title: str) -> tuple[WinInfo | None, str]:
    """Resolve 'this window'/an app name/window title to a WinInfo (or None + why)."""
    q = (title or "").strip().strip("\"'")
    if q.lower() in ("", "this window", "this app", "this application", "the active window", "the current window",
                     "the current app", "the app in front", "front window", "active window", "current window", "it",
                     "window", "app"):
        info = _foreground_info()
        if not info:
            return None, "Deep's own window (or the desktop) is in front; click the app first or name it."
        return info, ""
    wins = _scan_windows()
    info = _pick_window(wins, q, app_only=False)
    if info:
        return info, ""
    return None, f"no open window matches '{q}'."


def _collect_close_targets(q: str, this_info: WinInfo | None = None) -> list[WinInfo]:
    if this_info is not None:
        return [this_info]
    wins = _scan_windows()
    exact = [w for w in wins if (w.title or "").strip().lower() == (q or "").strip().lower()]
    if exact:
        return exact
    canon = _canonical(q)
    if canon:
        hits = [w for w in wins if _exe_matches(w, canon)]
        if not hits and canon not in _EXE_HINTS:
            hits = [w for w in wins if _phrase_in(w.title, canon)]
        if not hits and canon not in _BROWSER_CANON:
            # UWP apps (To Do, Calculator…) often run under ApplicationFrameHost: match by window title,
            # never a browser tab that merely mentions the words.
            hits = [w for w in wins if (w.exe or "").lower() not in _BROWSERS and _phrase_in(w.title, canon)]
        if hits:
            return hits
    scored = [(_window_score(w, q, False), w) for w in wins]
    scored = [(s, w) for s, w in scored if s > 0]
    if not scored:
        return []
    top = max(s for s, _ in scored)
    return [w for s, w in scored if s == top and s >= 55]


def window_command(action: str, target: str = "") -> str:
    """Maximize / minimize / close an open app window (Win32 only; used by local commands and agent tools)."""
    import win32gui, win32con
    a = (action or "").strip().lower()
    a = {"maximise": "maximize", "max": "maximize", "minimise": "minimize", "min": "minimize", "quit": "close",
         "exit": "close", "close app": "close", "close window": "close"}.get(a, a)
    if a not in ("maximize", "minimize", "close"):
        return f"FAILED: unknown window action '{action}'. Use maximize, minimize or close."
    q = (target or "").strip().strip("\"'")
    this_window = q.lower() in ("", "this window", "this app", "this application", "the active window",
                                "the current window", "the current app", "the app in front", "front window",
                                "active window", "current window", "it", "window", "app")
    info, why = _resolve_target(q if not this_window else "this window")
    if not info:
        return f"FAILED: {why}"
    title = info.title[:70] or q
    if a == "maximize":
        _bring_front_hwnd(info.hwnd)
        try:
            if win32gui.IsIconic(info.hwnd):
                win32gui.ShowWindow(info.hwnd, win32con.SW_RESTORE)
            win32gui.ShowWindow(info.hwnd, win32con.SW_MAXIMIZE)
        except Exception as e:
            return f"FAILED: could not maximize {title}: {str(e)[:80]}"
        time.sleep(0.35)
        if win32gui.IsWindow(info.hwnd) and win32gui.IsZoomed(info.hwnd):
            return f"Maximized {title}."
        return f"FAILED: asked Windows to maximize {title}, but it is not maximized."
    if a == "minimize":
        try:
            win32gui.ShowWindow(info.hwnd, win32con.SW_MINIMIZE)
        except Exception as e:
            return f"FAILED: could not minimize {title}: {str(e)[:80]}"
        time.sleep(0.35)
        if win32gui.IsWindow(info.hwnd) and win32gui.IsIconic(info.hwnd):
            return f"Minimized {title}."
        return f"FAILED: asked Windows to minimize {title}, but it is not minimized."
    if a == "close":
        targets = _collect_close_targets(q, info if this_window else None)
        if not targets:
            return f"FAILED: no open window matches '{q}'."
        names = [t.title[:50] for t in targets]
        for t in targets:
            try:
                win32gui.PostMessage(t.hwnd, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        deadline = time.time() + 3.5
        remaining = list(targets)
        while time.time() < deadline:
            remaining = [t for t in remaining if win32gui.IsWindow(t.hwnd)]
            if not remaining:
                break
            time.sleep(0.15)
        closed = len(targets) - len(remaining)
        if closed == 0 and remaining:
            return (f"FAILED: asked {remaining[0].title[:50]} to close, but it is still open "
                    "(it may be asking to save changes).")
        if remaining:
            return (f"Closed {closed} of {len(targets)} window(s); still open: "
                    + ", ".join(t.title[:40] for t in remaining[:3]) + " (may be waiting for a save confirmation).")
        if len(targets) == 1:
            return f"Closed {names[0]}."
        return f"Closed {closed} windows: " + "; ".join(names[:4]) + ("…" if len(names) > 4 else "")
    return f"FAILED: unknown window action '{action}'. Use maximize, minimize or close."


# ---------------- fast direct dictation (no UI Automation calls) ----------------
_PASTE_LOCK = threading.Lock()


def _paste_text(text: str, *, restore_clipboard: bool = True) -> None:
    """Paste text through the clipboard (fast, Unicode/Hindi safe), then put the old clipboard back.

    Waits long enough after Ctrl+V for slow apps (Electron, Office, browsers) to read the clipboard; restoring
    it after 0.15 s used to paste the old clipboard into them or nothing at all.
    """
    import win32clipboard as cb
    import keyboard
    old, had_old = None, False
    with _PASTE_LOCK:
        for attempt in range(10):
            try:
                cb.OpenClipboard()
                try:
                    try:
                        old = cb.GetClipboardData(cb.CF_UNICODETEXT)
                        had_old = old is not None
                    except Exception:
                        old, had_old = None, False
                    cb.EmptyClipboard()
                    cb.SetClipboardData(cb.CF_UNICODETEXT, str(text))
                finally:
                    cb.CloseClipboard()
                break
            except Exception:
                time.sleep(0.05)
        else:
            raise RuntimeError("the clipboard is busy; try again")
        keyboard.send("ctrl+v")
        try:
            from .config import action_speed_factor as _speed_factor
            factor = _speed_factor()
        except Exception:
            factor = 1.0
        floor = 0.25 if factor < 1.0 else 0.4
        delay = min(1.4 * max(1.0, factor), max(floor, (0.28 + len(str(text)) * 0.0015) * factor))
        time.sleep(delay)
        if restore_clipboard and had_old:
            for _ in range(6):
                try:
                    cb.OpenClipboard()
                    try:
                        cb.EmptyClipboard()
                        cb.SetClipboardData(cb.CF_UNICODETEXT, old)
                    finally:
                        cb.CloseClipboard()
                    break
                except Exception:
                    time.sleep(0.06)


_SECTION_TARGET = re.compile(
    r"^(?:this|that|the|an?|my|current|active)?\s*(?:ask anything|chat|message|text|input|prompt|search|reply|comment|"
    r"email|document|doc|note|box|field|section|area|window|here|app|application|page|form|editor|terminal)\b"
    r"(?:\s+(?:box|field|section|area|window|app|here))?$", re.I)


def type_text_now(text: str, app: str | None = None, press_enter: bool = False) -> str:
    """Type exact text into the app in front (or the named app) by pasting it, in one fast step."""
    text = str(text or "")
    if not text and not press_enter:
        return "Nothing to type."
    if len(text) > 20000:
        return "FAILED: the text is too long to type at once (limit 20000 characters)."
    try:
        from . import trust
        if trust.paused():
            return "Deep is paused (Trust Center). Say 'resume deep' first."
    except Exception:
        trust = None
    target: WinInfo | None = None
    q = str(app).strip().strip("\"'") if app and str(app).strip() else ""
    if q and _SECTION_TARGET.match(q):  # "the Ask anything box" / "this section": the app in front
        q = ""
    if q:
        target = _pick_window(_scan_windows(), q, app_only=False)
        if not target:
            return f"FAILED: no open window matches '{q}'."
        if not _bring_front_hwnd(target.hwnd):
            return f"FAILED: found {target.title[:60]} but could not bring it to the front."
        time.sleep(0.15)
    else:
        raw = _raw_foreground()
        if raw is None:
            return "FAILED: no app window is in front."
        if raw.pid == os.getpid():
            return ("FAILED: Deep's own window is in front. Click the app you want me to type into, or name it "
                    "(for example 'in Notepad').")
        if raw.title.strip() in _SHELL_TITLES or raw.cls in _SHELL_CLASSES or raw.cls.startswith("Shell_") \
                or "program manager" in raw.title.lower():
            return "FAILED: no app window is in front (only the desktop is showing). Open the app first."
        target = raw
    if _secret_title(target.title) or any((target.exe or "").lower().startswith(p) for p in _PASSWORD_EXES):
        return "Refused: that looks like a secrets or password window; Deep never types there."
    if trust is not None:
        try:
            chk = trust.check(app=target.title or target.exe, action="submit" if press_enter else "operate",
                              irreversible=bool(press_enter))
            if not chk.get("allowed", True):
                return f"{chk.get('reason', 'Blocked by the Trust Center.')} Nothing was typed."
        except Exception:
            pass
    try:
        _paste_text(text)
        if press_enter:
            time.sleep(0.15)
            import keyboard
            keyboard.send("enter")
    except Exception as e:
        return f"FAILED: could not type into {target.title[:50]}: {type(e).__name__}: {str(e)[:100]}"
    try:
        if trust is not None:
            trust.audit("type_text", target.title[:200], f"typed {len(text)} chars" + (" + Enter" if press_enter else ""),
                        ok=True, irreversible=bool(press_enter))
    except Exception:
        pass
    return f"Typed {len(text)} character(s) into {target.title[:70]}."


class Desktop:
    """The app windows on this PC, as elements Deep can read and act on. Methods run on the UIA thread."""

    def __init__(self):
        self._els: dict[int, auto.Control] = {}
        self._window: auto.Control | None = None
        self._window_hwnd: int = 0
        self._terminal_hwnd = 0
        self._lock = threading.Lock()

    # ---- windows ----
    def windows(self) -> str:
        lines = []
        for w in _scan_windows():
            t = (w.title or "").strip()
            if not t:
                continue
            lines.append(f"- {t[:90]}  ({w.exe or w.cls or 'app'})" + ("  [minimized]" if w.iconic else ""))
        return "Open windows:\n" + ("\n".join(lines[:30]) if lines else "(none)")

    def _find_window_info(self, title: str, app_only: bool = True) -> WinInfo | None:
        return _pick_window(_scan_windows(), title, app_only=app_only)

    def focus(self, title: str) -> str:
        info = self._find_window_info(title, app_only=True) or self._find_window_info(title, app_only=False)
        if not info:
            return f"FAILED: no open window matches '{title}'. {self.windows()}"
        if not _bring_front_hwnd(info.hwnd):
            return f"FAILED: found {info.title[:60]} but could not bring it to the front."
        self._window_hwnd = info.hwnd
        try:
            self._window = auto.ControlFromHandle(info.hwnd)
        except Exception:
            self._window = None
        return f"In front: {info.title}"

    def _find_window(self, title: str, app_only: bool = False) -> auto.Control | None:
        info = self._find_window_info(title, app_only=app_only)
        if not info:
            return None
        try:
            return auto.ControlFromHandle(info.hwnd)
        except Exception:
            return None

    def open_app(self, name: str, target: str = "") -> str:
        """Start an app (or bring it to the front if it is already open). target: a file or folder to open in it."""
        key = (name or "").lower().strip()
        if not target and key in ("camera", "windows camera", "camera app", "windows camera app", "webcam",
                                  "microsoft camera"):
            from .launch import launch
            return launch("camera")
        alias = ALIASES.get(key, name)
        canon = _canonical(alias) or _canonical(name)
        if alias == "terminal" or canon == "terminal" and not (alias or "").startswith("cmd:"):
            return self._open_terminal(target)
        if alias == "Visual Studio Code" and target:
            path = _resolve_path(target)
            if not path:  # never let VS Code make a new file out of a folder name it can't find
                note = self.open_app(name)
                return (f"{note} No file or folder called '{target}' was found on this PC, so nothing was opened in it: "
                        "look for it in VS Code's Explorer tree, or ask for the full path.")
            before = {w.hwnd for w in _scan_windows()}
            subprocess.Popen(["cmd", "/c", "code", str(path)], creationflags=_NO_WINDOW)
            return self._wait_window("Visual Studio Code", 25, before_hwnds=before, fallback_title=path.name)
        if not target:  # already open: bring it forward (check exact app first; never fuzzy-match a wrong app)
            info = self._find_window_info(canon or alias, app_only=True)
            if info:
                ok = _bring_front_hwnd(info.hwnd)
                if ok:
                    self._window_hwnd = info.hwnd
                    try:
                        self._window = auto.ControlFromHandle(info.hwnd)
                    except Exception:
                        self._window = None
                    return f"{info.title[:70]} was already open; it is in front now."
                return f"FAILED: {info.title[:60]} is open but Windows would not bring it to the front."
        if alias.startswith("cmd:"):
            before = {w.hwnd for w in _scan_windows()}
            try:
                if not target:
                    os.startfile(alias[4:])
                else:
                    subprocess.Popen([alias[4:], target])
            except Exception as e:
                return f"FAILED: could not start {name}: {str(e)[:100]}"
            return self._wait_window(canon or key, 15, before_hwnds=before, fallback_title=name)
        before = {w.hwnd for w in _scan_windows()}
        lnk = _find_shortcut(alias) or (_find_shortcut(canon) if canon and canon != alias else None)
        if lnk:
            try:
                os.startfile(str(lnk))
            except Exception as e:
                return f"FAILED: could not start {lnk.stem}: {str(e)[:100]}"
            return self._wait_window(canon or lnk.stem, 60, before_hwnds=before, fallback_title=lnk.stem)
        app = _find_start_app(alias) or (_find_start_app(canon) if canon and canon != alias else None)
        if not app:
            return f"FAILED: no app called '{name}' is installed. Installed apps include: {', '.join(list_apps()[:60])}"
        title, app_id = app
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
        except Exception as e:
            return f"FAILED: could not start {title}: {str(e)[:100]}"
        return self._wait_window(canon or title, 60, before_hwnds=before, fallback_title=title)

    def _wait_window(self, title: str, seconds: float, before_hwnds: set[int] | None = None,
                     fallback_title: str = "") -> str:
        """Wait for the new window of a launched app; only claims 'Opened' when a matching window really exists."""
        end = time.time() + seconds
        while time.time() < end:
            wins = _scan_windows()
            cand = [w for w in wins if before_hwnds is None or w.hwnd not in before_hwnds]
            best = None
            for w in cand:
                s = max(_window_score(w, title, False), _window_score(w, fallback_title, False) if fallback_title else 0)
                if s <= 0:
                    continue
                if re.search(r"(?i)\b(loading|starting|please wait|splash)\b", w.title or ""):
                    continue
                if best is None or s > best[0]:
                    best = (s, w)
            if best is not None:
                win = best[1]
                time.sleep(0.8)  # let it finish drawing its controls
                info = _info_for_hwnd(win.hwnd) or win
                _bring_front_hwnd(info.hwnd)
                self._window_hwnd = info.hwnd
                try:
                    self._window = auto.ControlFromHandle(info.hwnd)
                except Exception:
                    self._window = None
                return f"Opened: {info.title}"
            time.sleep(0.35)
        return f"Started {fallback_title or title}, but its window has not appeared yet (it may still be loading)."

    def maximize(self, title: str) -> str:
        return window_command("maximize", title)

    def minimize(self, title: str) -> str:
        return window_command("minimize", title)

    def close_app(self, title: str) -> str:
        return window_command("close", title)

    # ---- reading ----
    def _current(self) -> auto.Control | None:
        info = _foreground_info()
        if info is None:
            return None
        try:
            w = auto.ControlFromHandle(info.hwnd)
        except Exception:
            w = None
        if w is None:
            return None
        try:
            # a popup owned by the app in front: work from the app's main window unless it is a real dialog
            if info.cls != "#32770":
                import win32gui
                main = win32gui.GetAncestor(info.hwnd, 3)
                if main and main != info.hwnd:
                    mi = _info_for_hwnd(main)
                    if mi and mi.title:
                        mw = auto.ControlFromHandle(mi.hwnd)
                        if mw is not None:
                            w, info = mw, mi
        except Exception:
            pass
        self._window, self._window_hwnd = w, info.hwnd
        return w

    def state(self) -> str:
        """The app in front: its window title and its elements, numbered, like a web page's elements."""
        w = self._current()
        if not w:
            return "No app window is in front (Deep's own windows are not app targets). " + self.windows()
        s = self._state(w)
        try:
            if s.count("\n") < 12 and _hwnd_of(w) and _info_for_hwnd(_hwnd_of(w)).cls.startswith("Chrome_WidgetWin"):
                time.sleep(1.5)
                s = self._state(w)
        except Exception:
            pass
        return s

    def _state(self, w: auto.Control) -> str:
        hwnd = _hwnd_of(w)
        info = _info_for_hwnd(hwnd)
        title = (info.title if info and info.title else _safe_name(w))
        exe = (info.exe if info else "") or _app_of(w)
        secret = _secret_title(title)
        with self._lock:
            self._els = {}
            lines = [f"App in front: {title}  ({exe})"]
            if secret:
                lines.append("(a secrets file is open here: its contents are hidden from Deep)")
            n, prev = 0, ""
            deadline = time.time() + 2.5
            try:
                walker = iter(auto.WalkControl(w, maxDepth=30))
            except Exception:
                walker = iter(())
            while n < _MAX_ELEMENTS and time.time() < deadline:
                try:
                    c, depth = next(walker)
                except StopIteration:
                    break
                except Exception:
                    break
                try:
                    kind = c.ControlTypeName
                    if kind not in _ACTIONABLE and kind not in _TEXTY:
                        continue
                    if c.IsOffscreen:
                        continue
                    name = (c.Name or "").strip().replace("\n", " ")
                    extra = ""
                    if kind in _TEXTY and name == prev:  # the label of the item just listed
                        continue
                    prev = name
                    if kind in ("EditControl", "ComboBoxControl", "DocumentControl") and not (secret and kind != "ComboBoxControl"):
                        v = _value(c)
                        if v:
                            extra = f" value={v[:80]!r}"
                    if kind in ("CheckBoxControl",):
                        extra += " checked" if _toggled(c) else " unchecked"
                    if kind in ("TabItemControl", "ListItemControl", "TreeItemControl") and _selected(c):
                        extra += " selected"
                    if not name and not extra and kind not in ("EditControl", "DocumentControl"):
                        continue
                    if kind in _TEXTY and len(name) < 2:
                        continue
                    n += 1
                    self._els[n] = c
                    lines.append(f"[{n}] {kind.replace('Control', '')} {name[:70]!r}{extra}")
                except Exception:
                    continue
            self._blind = n == 0
            if n == 0:
                hint = APP_SHORTCUTS.get(next((k for k in APP_SHORTCUTS if k in title.lower()), ""), "")
                lines.append("(this app draws its own controls and shows none to Deep: work it with app_keys"
                             + (f". Its shortcuts: {hint}" if hint else " and its usual keyboard shortcuts") + ")")
        pops = _popups(w)
        if pops:
            sizes = ", ".join(f"'{t or 'untitled'}' {wd}x{ht}" for _, t, wd, ht in pops)
            lines.append(f"(a popup window is open on top of this app: {sizes}. Keys go to it, not the app. "
                         "If it is an ad, update offer, tip or sign-in prompt, close it with app_close_popup first.)")
        return "\n".join(lines)

    def pick_file(self, path: str) -> str:
        """In an Open/Save/Import file dialog (any app): choose this file by its full path and press Enter."""
        since = time.time()
        p = _resolve_path(path)
        if not p:
            return f"FAILED: no file '{path}' was found. Use find_files to look for it."
        w, box = _file_dialog()
        if not box:
            return "FAILED: no file dialog is open (open one first, e.g. ctrl+o or ctrl+i in the app)."
        _bring_front(w)
        try:
            box.GetPattern(auto.PatternId.ValuePattern).SetValue(str(p))
        except Exception:
            try:
                box.Click(simulateMove=False)
            except Exception:
                pass
            _paste_text(str(p))
        time.sleep(0.25)
        import keyboard
        try:
            box.SetFocus()
        except Exception:
            pass
        keyboard.send("enter")
        time.sleep(1.5)
        still = _file_dialog()[1] is not None
        if not still:
            self._window = None  # back to the app the dialog belonged to
        note = ""
        if "filmora" in _title_of(w).lower():
            for _ in range(10):
                if "media imported" in filmora_events(since):
                    note = " Filmora confirms the media was imported (it is in the project's media)."
                    break
                time.sleep(0.5)
            else:
                note = " Filmora's log does not show the import finishing yet."
        return f"Chose {p}" + (" but the dialog is still open: read the state" if still else "; the dialog closed.") + note

    def find_files(self, query: str, kind: str = "") -> str:
        """Files on this PC whose name contains query (newest first), from the usual folders."""
        exts = {"video": (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v"), "audio": (".mp3", ".wav", ".m4a", ".aac"),
                "image": (".png", ".jpg", ".jpeg", ".webp", ".gif"), "document": (".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".md")}
        want = exts.get((kind or "").lower(), ())
        home = Path.home()
        roots = [home / d for d in ("Desktop", "Downloads", "Videos", "Documents", "Pictures", "Music", "OneDrive")]
        q = [w for w in (query or "").lower().split() if w not in ("the", "a", "my", "video", "file")]
        hits = []
        for root in roots:
            if not root.exists():
                continue
            for dirpath, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith((".", "node_modules", "AppData"))]
                if dirpath.count(os.sep) - str(root).count(os.sep) > 3:
                    dirs[:] = []
                for f in files:
                    fl = f.lower()
                    if (not want or fl.endswith(want)) and all(w in fl for w in q):
                        fp = os.path.join(dirpath, f)
                        try:
                            hits.append((os.path.getmtime(fp), fp))
                        except OSError:
                            pass
        if not hits:
            return f"No {kind or ''} files matching '{query}' in Desktop, Downloads, Videos, Documents, Pictures, Music."
        hits.sort(reverse=True)
        return "Files (newest first):\n" + "\n".join(
            f"- {fp}  ({time.strftime('%d %b %Y', time.localtime(t))})" for t, fp in hits[:15])

    def close_popups(self) -> str:
        """Close the small windows an app put on top of itself (update offers, tips, ads): like pressing their X."""
        import win32gui, win32con
        w = self._current()
        pops = _popups(w) if w else []
        if not pops:
            return "No popup is open on top of the app in front."
        for h, t, wd, ht in pops:
            try:
                win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        time.sleep(0.8)
        left = _popups(w)
        if left:
            import keyboard
            keyboard.send("esc")
            time.sleep(0.5)
            left = _popups(w)
        _bring_front(w)
        return f"Closed {len(pops) - len(left)} popup(s)" + (f"; {len(left)} would not close" if left else "") + "."

    def read(self) -> str:
        """All the text in the app in front (documents, terminal output, editor text)."""
        w = self._current()
        if not w:
            return "No app window is in front."
        if _secret_window(w):
            return "Refused: a secrets file (.env, keys, credentials) is open in this window; Deep never reads those."
        texts = []
        try:
            walker = iter(auto.WalkControl(w, maxDepth=30))
        except Exception:
            walker = iter(())
        while True:
            try:
                c, _ = next(walker)
            except StopIteration:
                break
            except Exception:
                break
            try:
                kind = c.ControlTypeName
                tp = c.GetPattern(auto.PatternId.TextPattern) if kind in (
                    "DocumentControl", "EditControl", "PaneControl", "TextControl") else None
                if tp:
                    t = tp.DocumentRange.GetText(-1)
                    if t and t.strip():
                        texts.append(t.strip())
                elif kind in ("EditControl", "DocumentControl") and _value(c):
                    texts.append(_value(c))
                elif kind == "TextControl" and c.Name:
                    texts.append(c.Name)
            except Exception:
                continue
        text = "\n".join(dict.fromkeys(texts))
        return text[-6000:] if text else "(no readable text in this window)"

    # ---- acting ----
    def _el(self, i: int) -> auto.Control:
        c = self._els.get(int(i))
        if c is None:
            raise KeyError(f"no element [{i}] in the latest app state")
        return c

    def click_name(self, name: str, double: bool = False) -> str:
        """Click an element by its name (as remembered from an earlier task), without listing the app first."""
        w = self._current()
        if not w:
            return "FAILED: no app window is in front."
        want = name.lower().strip().strip("'\"")
        kind_want = ""
        m = re.match(r"(\w+) '(.+)'$", name.strip())
        if m:
            kind_want, want = m.group(1).lower(), m.group(2).lower()
        best = None
        try:
            walker = iter(auto.WalkControl(w, maxDepth=30))
        except Exception:
            walker = iter(())
        while True:
            try:
                c, _ = next(walker)
            except StopIteration:
                break
            except Exception:
                break
            try:
                n = (c.Name or "").strip().lower()
                if n and (n == want or (best is None and want in n)) and not c.IsOffscreen:
                    if kind_want and not (c.ControlTypeName or "").lower().startswith(kind_want):
                        continue
                    best = c
                    if n == want:
                        break
            except Exception:
                continue
        if not best:
            return f"FAILED: no element named '{name}' here; read the state and click by id."
        self._els[0] = best
        return self.click(0, double)

    # ---- eyes, Filmora only (the user allowed pictures of Filmora's window and nothing else) ----
    def _filmora(self):
        w = self._current()
        if not w:
            return None
        t = _title_of(w).lower()
        if "filmora" not in _app_of(w).lower() and "filmora" not in t:
            return None
        return w

    def look(self, question: str) -> str:
        w = self._filmora()
        if not w:
            return "Refused: app_look works only on the Filmora window (other apps are read without pictures)."
        from . import filmora_eyes
        return filmora_eyes.look(w, question)

    def point_drag(self, x1, y1, x2, y2) -> str:
        if not self._filmora():
            return "Refused: app_drag works only in Filmora."
        from . import filmora_eyes
        return filmora_eyes.drag(x1, y1, x2, y2)

    def point_click(self, x, y, double=False) -> str:
        if not self._filmora():
            return "Refused: app_point_click works only in Filmora."
        from . import filmora_eyes
        return filmora_eyes.click(x, y, double)

    def app_name(self) -> str:
        w = self._window
        if w is not None:
            info = _info_for_hwnd(_hwnd_of(w))
            if info and info.exe:
                return info.exe
        info = _foreground_info()
        return info.exe if info else ""

    def label_of(self, i: int) -> str:
        c = self._els.get(int(i))
        if not c:
            return ""
        try:
            return f'{c.ControlTypeName.replace("Control", "")} "{c.Name[:60]}"'
        except Exception:
            return ""

    def click(self, i: int, double: bool = False) -> str:
        try:
            c = self._el(i)
        except KeyError as e:
            return f"FAILED: {e}"
        try:
            label = f"{c.ControlTypeName.replace('Control', '')} {str(c.Name)[:50]!r}"
        except Exception:
            return "FAILED: that element is no longer available; read the app state again."
        if not double:
            for pid, act in ((auto.PatternId.InvokePattern, lambda p: p.Invoke()),
                             (auto.PatternId.TogglePattern, lambda p: p.Toggle()),
                             (auto.PatternId.SelectionItemPattern, lambda p: p.Select()),
                             (auto.PatternId.ExpandCollapsePattern, lambda p: p.Expand())):
                try:
                    p = c.GetPattern(pid)
                    if p:
                        act(p)
                        time.sleep(0.4)
                        return f"Clicked {label}"
                except Exception:
                    continue
        try:  # the app only reacts to a real click
            c.DoubleClick(simulateMove=False) if double else c.Click(simulateMove=False)
            time.sleep(0.4)
            return f"{'Double-clicked' if double else 'Clicked'} {label}"
        except Exception as e:
            return f"FAILED: could not click {label}: {type(e).__name__}: {str(e)[:80]}"

    def type_into(self, i: int | None, text: str, enter: bool = False) -> str:
        import keyboard
        if i:
            try:
                c = self._el(i)
            except KeyError as e:
                return f"FAILED: {e}"
            try:
                c.SetFocus()
            except Exception:
                try:
                    c.Click(simulateMove=False)
                except Exception:
                    pass
            vp = None
            try:
                vp = c.GetPattern(auto.PatternId.ValuePattern)
            except Exception:
                pass
            try:
                if vp and not getattr(vp, "IsReadOnly", True) and c.ControlTypeName == "EditControl" and "\n" not in text:
                    try:
                        vp.SetValue(text)
                        if enter:
                            keyboard.send("enter")
                        return f"Typed into {str(c.Name)[:40]!r}"
                    except Exception:
                        pass
            except Exception:
                pass
        try:
            _paste_text(str(text))
        except Exception as e:
            return f"FAILED: could not type: {type(e).__name__}: {str(e)[:100]}"
        if enter:
            time.sleep(0.18)
            keyboard.send("enter")
        return "Typed" + (" and pressed Enter" if enter else "")

    def keys(self, keys: str) -> str:
        """Keyboard shortcuts like 'ctrl+shift+p', 'alt+f4', 'enter', 'ctrl+s' (several separated by spaces)."""
        since = time.time()
        import keyboard
        for combo in (keys or "").split():
            try:
                keyboard.send(combo.replace("control", "ctrl"))
            except Exception as e:
                return f"FAILED: could not press {combo}: {str(e)[:80]}"
            time.sleep(0.15)
        w = self._window
        title = _title_of(w) if w is not None else ""
        if "filmora" in title.lower():
            ran = []
            for _ in range(6):  # Filmora writes its log a moment after acting
                time.sleep(0.4)
                ran = filmora_events(since)
                if ran or _file_dialog()[1] is not None:
                    break
            if _file_dialog()[1] is not None:
                ran = ["a file dialog opened (use app_pick_file)"]
            done = [r for r in ran if not r.startswith("(")]
            refused = [r.strip("()") for r in ran if r.startswith("(")]
            if done or refused:
                return (f"Pressed {keys}." + (f" Filmora confirms it ran: {', '.join(done)}." if done else "")
                        + (f" Not done: {'; '.join(refused)}." if refused else ""))
            return (f"Pressed {keys}, but Filmora's log shows no command ran (wrong panel in focus, a popup on top, or "
                    "nothing selected). Try another way, or tell the user it did not work.")
        if getattr(self, "_blind", False):
            return (f"Pressed {keys}. This app can't be read back, so it is not known whether it worked: tell the user "
                    "which shortcut you pressed, not that it is done.")
        return f"Pressed {keys}"

    # ---- terminal ----
    def _open_terminal(self, folder: str = "") -> str:
        cwd = folder or str(Path.home())
        subprocess.Popen(["powershell.exe", "-NoExit", "-NoLogo", "-Command",
                          "$Host.UI.RawUI.WindowTitle = 'Deep terminal'"],
                         cwd=cwd if Path(cwd).is_dir() else None, creationflags=subprocess.CREATE_NEW_CONSOLE)
        return self._wait_window("Deep terminal", 15)

    def run_command(self, command: str) -> str:
        """Type a command into the Deep terminal (opened if needed), press Enter, and read the output back."""
        w = self._find_window("Deep terminal")
        if not w:
            self._open_terminal()
            w = self._find_window("Deep terminal")
            if not w:
                return "FAILED: could not open a terminal."
        _bring_front(w)
        self._window = w
        ready = time.time() + 12
        while time.time() < ready and not re.search(r"PS [^\n>]*>\s*$", self._console_text(w)):
            time.sleep(0.3)  # a new PowerShell takes a moment to show its prompt
        before = self._console_text(w)
        try:
            _paste_text(command)
        except Exception as e:
            return f"FAILED: could not type the command: {type(e).__name__}: {str(e)[:100]}"
        import keyboard
        time.sleep(0.1)
        keyboard.send("enter")
        last, stable_since, end = "", time.time(), time.time() + 60
        while time.time() < end:  # wait until the output stops changing (or the prompt is back)
            time.sleep(0.5)
            now = self._console_text(w)
            if now != last:
                last, stable_since = now, time.time()
            elif time.time() - stable_since > 1.5 and re.search(r"PS [^\n>]*>\s*$", now):
                break
        new = last[len(before):] if last.startswith(before[:200]) and len(last) >= len(before) else last[-3000:]
        return "Output:\n" + (new.strip()[-3000:] or "(no output)")

    @staticmethod
    def _console_text(w: auto.Control) -> str:
        try:
            walker = iter(auto.WalkControl(w, maxDepth=6))
        except Exception:
            return ""
        while True:
            try:
                c, _ = next(walker)
            except StopIteration:
                break
            except Exception:
                break
            try:
                tp = c.GetPattern(auto.PatternId.TextPattern)
                if tp:
                    return "\n".join(l.rstrip() for l in tp.DocumentRange.GetText(-1).splitlines()).rstrip()
            except Exception:
                continue
        return ""


# ---- helpers ----
def _safe_name(c) -> str:
    try:
        return str(c.Name or "")
    except Exception:
        return ""


def _file_dialog():
    """The open Open/Save/Import dialog (a standard Windows dialog, in any app) and its File name box."""
    import win32gui
    found = []

    def keep(h, _):
        try:
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "#32770":
                found.append(h)
        except Exception:
            pass
    try:
        win32gui.EnumWindows(keep, None)
    except Exception:
        pass
    for h in found:
        try:
            d = auto.ControlFromHandle(h)
            if d is None:
                continue
            for c, _ in auto.WalkControl(d, maxDepth=12):
                try:
                    if c.ControlTypeName == "EditControl" and (c.Name or "").lower().startswith("file name"):
                        return d, c
                except Exception:
                    continue
        except Exception:
            continue
    return None, None


def _popups(w) -> list[tuple[int, str, int, int]]:
    """Visible windows owned by app window w (popups, update offers, dialogs): (hwnd, title, width, height).
    Readable dialogs (file pickers, message boxes) are left out: those show up as elements."""
    import win32gui, win32con
    try:
        hwnd = _hwnd_of(w)
        if not hwnd:
            return []
        owner = win32gui.GetAncestor(hwnd, 3)  # GA_ROOTOWNER: the main window, even if w is the popup
    except Exception:
        return []
    out = []

    def keep(h, _):
        try:
            if win32gui.IsWindowVisible(h) and win32gui.GetWindow(h, win32con.GW_OWNER) == owner:
                cls = win32gui.GetClassName(h)
                if cls == "#32770" or cls.endswith(("ToolSaveBits", "PopupSaveBits")):  # readable dialog / tooltip, menu
                    return True
                l, t, r, b = win32gui.GetWindowRect(h)
                if r - l > 150 and b - t > 100:
                    out.append((h, win32gui.GetWindowText(h), r - l, b - t))
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(keep, None)
    except Exception:
        pass
    return out


def _resolve_path(target: str) -> Path | None:
    """A full path as given, or a file/folder with that name in the usual places (home, project drives)."""
    p = Path(os.path.expandvars(os.path.expanduser((target or "").strip().strip('"'))))
    if p.is_absolute():
        return p if p.exists() else None
    roots = [Path.home(), Path.home() / "Documents", Path.home() / "Desktop", Path.cwd(), Path.cwd().parent]
    roots += [Path(f"{d}:\\") for d in "DEFG" if Path(f"{d}:\\").exists()]
    for root in roots:
        if (root / p).exists():
            return root / p
    want = p.name.lower()
    if not want:
        return None
    for root in roots:  # two levels down: E:\projects\<name>
        try:
            for a in root.iterdir():
                if a.name.lower() == want:
                    return a
                if a.is_dir() and not a.name.startswith((".", "$")):
                    for b in a.iterdir():
                        if b.name.lower() == want:
                            return b
        except OSError:
            continue
    return None


_START_APPS: list[tuple[str, str]] = []


def _start_apps() -> list[tuple[str, str]]:
    """(name, AppID) of every app in the Start menu, as Windows lists them (Get-StartApps)."""
    if not _START_APPS:
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                                  "Get-StartApps | ForEach-Object { $_.Name + '|' + $_.AppID }"],
                                 capture_output=True, text=True, timeout=20,
                                 creationflags=_NO_WINDOW).stdout
            _START_APPS.extend(tuple(l.split("|", 1)) for l in out.splitlines() if "|" in l)
        except Exception:
            pass
    return _START_APPS


def list_apps() -> list[str]:
    skip = re.compile(r"uninstall|readme|help|documentation|release notes|web ?site|manual|license|faq", re.I)
    return sorted({n for n, _ in _start_apps() if not skip.search(n)}, key=str.lower)


def _find_start_app(name: str) -> tuple[str, str] | None:
    """Match an installed Start-menu app strictly: exact / canonical app match, then whole-word containment.
    Deliberately no fuzzy spelling guess: 'Microsoft Word' must never open 'Microsoft To Do'."""
    want = _norm(name)
    if not want:
        return None
    want_c = _canonical(name)
    apps = [(n, i) for n, i in _start_apps() if "uninstall" not in n.lower() and not _secret_title(n)]
    for n, i in apps:
        if _norm(n) == want:
            return n, i
    if want_c:
        for n, i in apps:
            if _canonical(n) == want_c:
                return n, i
    hits = [(n, i) for n, i in apps if _phrase_in(n, want) or (want_c and _phrase_in(n, want_c))]
    if hits:
        hits.sort(key=lambda a: (0 if _norm(a[0]).startswith(want) else 1, len(a[0])))
        return hits[0]
    return None


def _find_shortcut(name: str) -> Path | None:
    want = _norm(name)
    if not want:
        return None
    best = None
    for root in START_MENUS:
        try:
            files = list(root.rglob("*.lnk"))
        except Exception:
            continue
        for p in files:
            stem = _norm(p.stem)
            if not stem or "uninstall" in stem:
                continue
            if stem == want:
                return p
            if _phrase_in(stem, want) and (best is None or len(p.stem) < len(best.stem)):
                best = p
    return best


def _value(c: auto.Control) -> str:
    try:
        p = c.GetPattern(auto.PatternId.ValuePattern)
        return (p.Value or "").replace("\n", " ") if p else ""
    except Exception:
        return ""


def _toggled(c: auto.Control) -> bool:
    try:
        return c.GetPattern(auto.PatternId.TogglePattern).ToggleState == 1
    except Exception:
        return False


def _selected(c: auto.Control) -> bool:
    try:
        return bool(c.GetPattern(auto.PatternId.SelectionItemPattern).IsSelected)
    except Exception:
        return False


# ---- Filmora log (kept module-level for compatibility) ----
_FILMORA_LOGS = Path(os.environ.get("LOCALAPPDATA", "")) / "Wondershare" / "Wondershare Filmora"
_FILMORA_STAMP = re.compile(r"\]\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\.\d+T")


def filmora_events(since: float) -> list[str]:
    """What Filmora itself logged since `since` (its main log): commands it ran and media it imported.
    Filmora shows Deep no controls, so its log is how Deep checks that a shortcut actually did something."""
    try:
        logs = sorted(_FILMORA_LOGS.glob("*/log/APP@MAIN_*.log"), key=lambda p: p.stat().st_mtime)
        if not logs:
            return []
        with open(logs[-1], "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 200_000))
            tail = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out, pending = [], None
    for line in tail:
        m = _FILMORA_STAMP.search(line)
        if not m or time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")) < since - 1:
            continue
        k = re.search(r'SHORTCUT:ACTIVATED\] shortcutKey: "([^"]+)"', line)
        if k:
            if pending:
                out.append(f"({pending} is a Filmora shortcut but could not run here: select a clip or click the right panel first)")
            pending = k.group(1)
        c = re.search(r'SHORTCUT:TRIGGER\] commandId: "sccd(\w+)"', line)
        if c:
            out.append(re.sub(r"(?<!^)(?=[A-Z])", " ", c.group(1)).lower())
            pending = None
        elif "importFinished" in line:
            out.append("media imported")
    if pending:
        out.append(f"({pending} is a Filmora shortcut but could not run here: select a clip or click the right panel first)")
    return list(dict.fromkeys(out))
