"""Auto-update check + download helper (never runs an installer silently).

Set VANI_UPDATE_URL to a JSON endpoint: {"version": "0.13.0", "url": "https://.../DeepSetup.exe", "notes": "..."}
(GitHub releases API URLs are also understood: tag_name, html_url, body). With 'Automatic update check' on in
Settings → Features, Deep checks once at startup in the background and notifies when a newer version exists.
'check for updates' asks on demand; 'download update' saves the installer to Downloads (you run it yourself).
"""
from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path

from . import features


def current_version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:
        return "0.0.0"


def parse_version(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))[:4]]
    return tuple(nums) if nums else (0,)


def is_newer(remote: str, current: str | None = None) -> bool:
    a, b = list(parse_version(remote)), list(parse_version(current or current_version()))
    n = max(len(a), len(b))
    a += [0] * (n - len(a))
    b += [0] * (n - len(b))
    return tuple(a) > tuple(b)


def _parse_release(data: dict) -> dict:
    if "tag_name" in data or "html_url" in data:  # GitHub release object
        return {"version": str(data.get("tag_name") or "").lstrip("vV"), "url": data.get("html_url") or "",
                "notes": (data.get("body") or "")[:1500], "assets": [a.get("browser_download_url") for a in
                                                                      (data.get("assets") or []) if isinstance(a, dict)]}
    return {"version": str(data.get("version") or "").lstrip("vV"), "url": str(data.get("url") or data.get("download_url") or ""),
            "notes": str(data.get("notes") or data.get("body") or "")[:1500]}


def check(url: str | None = None, timeout: float = 8.0) -> dict:
    url = (url or os.environ.get("VANI_UPDATE_URL") or "").strip()
    cur = current_version()
    if not url:
        return {"ok": False, "error": "VANI_UPDATE_URL is not set", "current": cur, "newer": False}
    try:
        import requests
        r = requests.get(url, timeout=timeout, headers={"Accept": "application/json",
                                                        "User-Agent": f"Deep-Assistant/{cur}"})
        if r.status_code >= 400:
            return {"ok": False, "error": f"HTTP {r.status_code}", "current": cur, "newer": False}
        rel = _parse_release(r.json())
        if not rel["version"]:
            return {"ok": False, "error": "update feed has no version", "current": cur, "newer": False}
        rel.update({"ok": True, "current": cur, "newer": is_newer(rel["version"], cur)})
        return rel
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {str(e)[:140]}", "current": cur, "newer": False}


def check_text(res: dict) -> str:
    if not res.get("ok"):
        return f"Update check failed: {res.get('error')} (current {res.get('current')})."
    if res.get("newer"):
        return (f"Update available: Deep {res['version']} (you have {res['current']})."
                + (f"\n{res.get('url')}" if res.get("url") else "") + (f"\nNotes: {res['notes'][:400]}" if res.get("notes") else ""))
    return f"Deep is up to date ({res['current']}); latest is {res.get('version')}."


def start_auto_check(notify=None) -> threading.Thread | None:
    """One background check at startup (no-op unless enabled and VANI_UPDATE_URL is set)."""
    if not features.on("auto_update") or not (os.environ.get("VANI_UPDATE_URL") or "").strip():
        return None

    def run():
        res = check()
        if res.get("newer"):
            msg = f"Deep {res['version']} is available (you have {res['current']}). {res.get('url', '')}".strip()
            print(f"[update] {msg}")
            try:
                if notify:
                    notify(msg)
            except Exception:
                pass

    t = threading.Thread(target=run, daemon=True, name="deep-update-check")
    t.start()
    return t


def download(url: str, dest: str | Path | None = None, timeout: float = 60.0) -> Path:
    if not url:
        raise ValueError("No download URL from the update feed (set 'url' in VANI_UPDATE_URL JSON or 'assets').")
    import requests
    name = Path(url.split("?")[0]).name or "DeepSetup.exe"
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:80]
    out_dir = Path(dest).parent if dest else Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Downloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = Path(dest) if dest else out_dir / name
    with requests.get(url, stream=True, timeout=timeout) as r:
        r.raise_for_status()
        with open(path, "wb") as f:
            for chunk in r.iter_content(64 * 1024):
                if chunk:
                    f.write(chunk)
    return path


def run(action: str, arg: str | None = None, extra: str | None = None) -> str:
    if not features.on("auto_update"):
        return "Update checks are off. Turn them on in Settings → Features."
    try:
        if action == "check":
            res = check(arg or None)
            try:
                from . import trust
                trust.audit("update_check", arg or os.environ.get("VANI_UPDATE_URL", "")[:100], res.get("error", ""), bool(res.get("ok")))
            except Exception:
                pass
            return check_text(res)
        if action == "download":
            res = check()
            if not res.get("ok"):
                return f"Update check failed: {res.get('error')}"
            url = res.get("url") or next((a for a in res.get("assets") or [] if a and a.lower().endswith((".exe", ".msi"))), "")
            if not url:
                return "The update feed has no download URL."
            p = download(url)
            return f"Downloaded Deep {res.get('version')} installer to {p}. Run it yourself when ready — I never install silently."
        if action == "status":
            return f"Current version {current_version()}. Update feed: {os.environ.get('VANI_UPDATE_URL') or 'not set (VANI_UPDATE_URL)'}; auto check {'ON' if features.on('auto_update') else 'OFF'}."
    except Exception as e:
        return f"Updater failed: {type(e).__name__}: {str(e)[:160]}"
    return "I don't know that update command."
