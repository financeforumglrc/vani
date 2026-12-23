"""Workspaces: save and reopen a set of Chrome tabs and desktop apps ("my study session", "yesterday's tabs").

Saved in %LOCALAPPDATA%\\Vani\\workspaces.json. 'save workspace <name>' captures the open http/https tabs of
the connected Chrome plus the visible desktop apps (with their executable paths); 'restore workspace <name>'
or 'reopen yesterday's tabs and apps' opens them again. A "__last__" snapshot is saved when Deep quits.
Switch: Settings → Features → Workspaces.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import features
from .vault import data_dir

FILE = data_dir() / "workspaces.json"
_SKIP_APPS = {"python.exe", "pythonw.exe", "explorer.exe", "applicationframehost.exe", "textinputhost.exe",
              "searchhost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe", "systemsettings.exe",
              "widgets.exe", "lockapp.exe", "dwm.exe", "taskmgr.exe", "sihost.exe", "ctfmon.exe", "searchapp.exe"}


def _load() -> dict:
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("workspaces"), dict):
            return d
    except Exception:
        pass
    return {"workspaces": {}}


def _save(data: dict) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, FILE)


def list_workspaces() -> list[dict]:
    ws = _load()["workspaces"]
    out = []
    for name, w in ws.items():
        out.append({"name": name, "created": w.get("created", ""), "tabs": len(w.get("tabs") or []),
                    "apps": len(w.get("apps") or [])})
    out.sort(key=lambda r: r["created"], reverse=True)
    return out


def get_workspace(name: str) -> dict | None:
    data = _load()["workspaces"]
    q = (name or "").strip().lower()
    if q in data:
        return data[q]
    for k, v in data.items():
        if q and (q in k.lower() or k.lower() in q):
            return v
    return None


def delete_workspace(name: str) -> bool:
    d = _load()
    q = (name or "").strip().lower()
    keys = [k for k in d["workspaces"] if k.lower() == q or (q and q in k.lower())]
    if not keys:
        return False
    for k in keys:
        d["workspaces"].pop(k, None)
    _save(d)
    return True


def _tabs_from_browser(browser) -> tuple[list[dict], int]:
    if browser is None or not hasattr(browser, "_call_raw"):
        return [], 0
    try:
        info = browser._call_raw("tabs")
    except Exception as e:
        print(f"[workspace] tabs: {e}")
        return [], 0
    active = info.get("active")
    tabs, active_out = [], 0
    for t in info.get("tabs") or []:
        url = str(t.get("url") or "")
        if urlsplit(url).scheme not in ("http", "https"):
            continue
        if t.get("id") == active:
            active_out = len(tabs)
        tabs.append({"url": url[:2000], "title": str(t.get("title") or "")[:200]})
    return tabs, active_out


def _visible_apps() -> list[dict]:
    """Visible top-level desktop programs as [{name, exe}] (best effort, Windows)."""
    out: dict[str, dict] = {}
    try:
        import win32gui
        import win32process
        import psutil

        def each(hwnd, _):
            try:
                if not win32gui.IsWindowVisible(hwnd) or not win32gui.GetWindowText(hwnd):
                    return True
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                p = psutil.Process(pid)
                nm = (p.name() or "").lower()
                if nm in _SKIP_APPS or nm in out:
                    return True
                exe = p.exe()
                out[nm] = {"name": p.name(), "exe": exe}
            except Exception:
                pass
            return True

        win32gui.EnumWindows(each, None)
    except Exception as e:
        print(f"[workspace] apps: {e}")
    return list(out.values())


def save_workspace(name: str, browser=None, apps: list[dict] | None = None, tabs: list[dict] | None = None) -> dict:
    if not features.on("workspaces"):
        raise RuntimeError("Workspaces are off. Turn them on in Settings → Features.")
    nm = re.sub(r"\s+", " ", (name or "").strip())[:60]
    if not nm:
        raise ValueError("Give the workspace a name, e.g. 'save workspace study'.")
    b_tabs, active = _tabs_from_browser(browser)
    if tabs is not None:
        b_tabs, active = tabs, 0
    ws = {"name": nm, "created": time.strftime("%Y-%m-%d %H:%M:%S"), "tabs": b_tabs, "active": active,
          "apps": list(apps) if apps is not None else _visible_apps()}
    d = _load()
    # replace case-insensitively
    for k in [k for k in d["workspaces"] if k.lower() == nm.lower()]:
        d["workspaces"].pop(k, None)
    d["workspaces"][nm] = ws
    _save(d)
    return ws


def auto_save(browser=None) -> dict | None:
    """Snapshot the session as __last__ when Deep quits (no-op when Workspaces are off)."""
    if not features.on("workspaces"):
        return None
    try:
        return save_workspace("__last__", browser)
    except Exception as e:
        print(f"[workspace] auto save: {e}")
        return None


def restore_workspace(name: str, browser=None, opener=None, launcher=None, stop_event=None) -> str:
    if not features.on("workspaces"):
        return "Workspaces are off. Turn them on in Settings → Features."
    ws = get_workspace(name)
    if not ws:
        return (f"No workspace called '{name}'. Say 'list workspaces' or 'save workspace {name}'."
                if name else "Say the workspace name, e.g. 'restore workspace study'.")
    tabs, apps = ws.get("tabs") or [], ws.get("apps") or []
    opened = failed = 0
    for t in tabs:
        if stop_event is not None and stop_event.is_set():
            break
        url = t.get("url")
        if not url:
            continue
        try:
            if browser is not None and hasattr(browser, "new_tab"):
                r = browser.new_tab(url)
                ok = not str(r).startswith("FAILED")
            elif opener is not None:
                opener(url)
                ok = True
            else:
                ok = False
            opened += 1 if ok else 0
            failed += 0 if ok else 1
        except Exception:
            failed += 1
    launched = 0
    for app in apps:
        exe = app.get("exe") if isinstance(app, dict) else None
        try:
            if launcher is not None:
                launcher(app)
                launched += 1
            elif exe and Path(exe).is_file():
                subprocess.Popen([exe], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
                launched += 1
        except Exception as e:
            print(f"[workspace] launch {app}: {e}")
    return (f"Restored workspace '{ws['name']}': opened {opened} tab(s)"
            + (f" ({failed} failed)" if failed else "") + f", launched {launched} app(s).")


def restore_text(name: str) -> str:
    ws = get_workspace(name)
    if not ws:
        return f"No workspace called '{name}'."
    lines = [f"Workspace '{ws['name']}' ({ws['created']}) — {len(ws.get('tabs') or [])} tab(s), {len(ws.get('apps') or [])} app(s):"]
    for t in (ws.get("tabs") or [])[:20]:
        lines.append(f"- {t.get('title', '')[:60]} — {t.get('url', '')[:100]}")
    for a in (ws.get("apps") or [])[:15]:
        lines.append(f"- app: {a.get('name') if isinstance(a, dict) else a}")
    return "\n".join(lines)


def workspaces_text() -> str:
    ws = [w for w in list_workspaces() if w["name"] != "__last__"]
    if not ws:
        return "No workspaces saved yet. Say 'save workspace study' to capture open tabs and apps."
    return "Workspaces:\n" + "\n".join(f"- {w['name']} — {w['tabs']} tab(s), {w['apps']} app(s) ({w['created']})"
                                       for w in ws)


def run(action: str, arg: str | None = None, extra: str | None = None, agent=None, browser=None) -> str:
    if not features.on("workspaces"):
        return "Workspaces are off. Turn them on in Settings → Features."
    try:
        if action == "save":
            b = browser if browser is not None else getattr(agent, "browser", None)
            ws = save_workspace(arg or "", b)
            return f"Saved workspace '{ws['name']}': {len(ws['tabs'])} tab(s), {len(ws['apps'])} app(s)."
        if action in ("restore", "reopen_last"):
            b = browser if browser is not None else getattr(agent, "browser", None)
            stop = getattr(agent, "stop_event", None)
            if action == "reopen_last":
                ws = get_workspace("__last__") or (list_workspaces() or [None])[0]
                if not ws:
                    return "No saved session yet. Say 'save workspace <name>' before quitting Deep next time."
                return restore_workspace(ws["name"], b, stop_event=stop)
            return restore_workspace(arg or "", b, stop_event=stop)
        if action == "list":
            return workspaces_text()
        if action == "show":
            return restore_text(arg or "")
        if action == "delete":
            return f"Deleted workspace '{arg}'." if delete_workspace(arg or "") else f"No workspace called '{arg}'."
    except Exception as e:
        return f"Workspaces failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that workspace command."
