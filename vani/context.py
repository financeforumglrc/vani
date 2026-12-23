"""Live awareness of what window/app/Chrome tab the user is actually looking at.

Cheap local perception (Win32 Z-order + Deep Bridge tab list) used by:
- Agent tasks: injected as [current screen/window context] before the first model step;
- Live voice: get_current_context tool (instant, no AI call) and the prompt;
- local command "where am I / which window is open / what's open right now";
- the portal's Agent tab.
"""
from __future__ import annotations

import time


def _chrome_win(win) -> bool:
    if win is None:
        return False
    if isinstance(win, dict):
        exe, cls, title = (win.get("exe") or ""), (win.get("cls") or ""), (win.get("title") or "")
    else:
        exe, cls, title = (getattr(win, "exe", "") or ""), (getattr(win, "cls", "") or ""), \
            (getattr(win, "title", "") or "")
    exe, title = exe.lower(), title.lower()
    # Electron/Chromium apps (OpenCode, VS Code...) also use Chrome_WidgetWin_1; classify by executable/title.
    return exe in ("chrome", "chrome.exe") or title.endswith("google chrome") or " - google chrome" in title


def foreground() -> dict | None:
    """The real external window in front (title/exe/pid), or None if Deep itself/shell owns the foreground."""
    try:
        from . import desktop
        info = desktop._foreground_info() or desktop._raw_foreground()
        if info is None:
            return None
        if info.pid == __import__("os").getpid():
            return {"title": info.title or "Deep", "exe": "deep", "cls": info.cls, "pid": info.pid,
                    "iconic": False, "own": True}
        return {"title": info.title, "exe": info.exe, "cls": info.cls, "pid": info.pid,
                "iconic": bool(info.iconic), "own": False}
    except Exception:
        return None


def open_windows(limit: int = 12) -> list[dict]:
    """Visible top-level external windows, topmost first."""
    try:
        from . import desktop
        out = []
        for w in desktop._scan_windows()[:max(1, limit)]:
            out.append({"title": w.title, "exe": w.exe or w.cls or "app", "iconic": bool(w.iconic)})
        return out
    except Exception:
        return []


def chrome_snapshot(browser=None) -> dict:
    """Active Chrome tab + nearby tabs through the existing Deep Bridge connection (never launches Chrome)."""
    if browser is None:
        return {"connected": False, "error": "no browser bridge attached"}
    link = getattr(browser, "link", None)
    conns = getattr(link, "conns", None)
    if not conns:
        return {"connected": False, "error": "Deep Bridge is not connected in Chrome"}
    try:
        info = browser._call_raw("tabs")
    except Exception as e:
        return {"connected": False, "error": f"{type(e).__name__}: {str(e)[:120]}"}
    tabs = info.get("tabs") or []
    active = next((t for t in tabs if t.get("id") == info.get("active")), None)
    if active is None and tabs:
        active = tabs[0]
    try:
        conn = browser._conn()
        profile = getattr(conn, "email", "") or getattr(conn, "profile_id", "") or "Chrome profile"
    except Exception:
        profile = "Chrome profile"
    return {
        "connected": True, "profile": profile,
        "active": {"id": active.get("id"), "index": active.get("index"), "title": active.get("title", ""),
                   "url": active.get("url", "")} if active else None,
        "tabs": [{"index": t.get("index"), "title": t.get("title", ""), "url": t.get("url", ""),
                  "active": bool(active and t.get("id") == active.get("id"))} for t in tabs[:12]],
        "tab_count": len(tabs), "at": time.time(),
    }


def current_context(browser=None, include_tabs: bool = True) -> str:
    """Human/LLM-readable snapshot of the current window + active Chrome tab, with no new windows/tabs opened."""
    lines: list[str] = []
    fg = foreground()
    chrome_in_front = False
    if fg and not fg.get("own"):
        chrome_in_front = _chrome_win(fg)
        if chrome_in_front:
            lines.append(f'Current window: Google Chrome — "{fg["title"]}" (in front).')
        else:
            lines.append(f'Current window: "{fg["title"]}" (app: {fg["exe"] or "unknown"}).')
    elif fg and fg.get("own"):
        lines.append("Current window: Deep's own window/overlay (no external app detected in front).")
    else:
        lines.append("Current window: desktop / shell (no app window in front).")

    snap = chrome_snapshot(browser) if browser is not None else None
    if include_tabs and snap is not None:
        if snap.get("connected"):
            a = snap.get("active") or {}
            prof = snap.get("profile") or "Chrome"
            lines.append(f'Chrome ({prof}) current tab: "{a.get("title") or "(untitled)"}" — {a.get("url") or ""}')
            others = [t for t in snap.get("tabs") or [] if not t.get("active")]
            if others:
                lines.append("Open Chrome tabs: " + " | ".join(
                    f'[{t.get("index")}] {(t.get("title") or "untitled")[:55]}' for t in others[:10]))
            if not chrome_in_front:
                lines.append("Chrome is open in the background with Deep Bridge connected.")
        else:
            lines.append(f"Chrome tab info unavailable: {snap.get('error', 'bridge not connected')}")
    elif chrome_in_front and include_tabs:
        lines.append("Chrome tab info unavailable: Deep Bridge is not connected (reload the Deep Bridge extension "
                     "in Chrome).")

    if include_tabs:
        wins = open_windows(10)
        titles = [f'{w["title"][:70]}{" [minimized]" if w.get("iconic") else ""}' for w in wins]
        if titles:
            lines.append("Open windows: " + " | ".join(titles))
    return "\n".join(lines)


def one_line(browser=None) -> str:
    """Short status string for prompts/hints (still includes exact window title and Chrome tab)."""
    txt = current_context(browser, include_tabs=True)
    return " ".join(txt.split("\n"))[:700]
