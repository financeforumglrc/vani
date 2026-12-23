"""Skill/Plugin SDK + local Store for Deep.

A plugin is a folder with plugin.json and plugin.py:

    plugin.json: {"id": "unit_converter", "name": "Unit Converter", "version": "1.0.0",
                  "description": "...", "author": "...", "permissions": ["clipboard", "ai"]}
    plugin.py:   def register(api):
                     @api.command(r"convert (\\d+) km to miles", name="km to miles")
                     def convert(api, ctx): return "..."

Commands are matched after Deep's built-in commands. Permission-gated helpers (clipboard, AI) refuse to run
unless the manifest declares them. Plugins run as normal Python in the Deep process, so installing a plugin
always asks the user first; only install code you trust. The bundled Store lives in vani/plugin_store/.
"""
from __future__ import annotations

import importlib.util
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

KNOWN_PERMISSIONS = ("clipboard", "ai", "notify")

PLUGINS_DIR = Path(os.environ["VANI_PLUGINS_DIR"]) if os.environ.get("VANI_PLUGINS_DIR") else data_dir() / "plugins"
STORE_DIR = Path(__file__).resolve().parent / "plugin_store"
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
_COMMANDS: list[dict] = []
_LOADED = False
_AGENT = None
_NOTIFIER = None


class PluginContext:
    def __init__(self, text: str, match: re.Match, agent=None):
        self.text = text
        self.match = match
        self.agent = agent

    def group(self, n=1, default=""):
        try:
            v = self.match.group(n)
            return v if v is not None else default
        except Exception:
            return default


class PluginAPI:
    def __init__(self, manifest: dict, commands_sink: list[dict], agent=None):
        self.manifest = manifest
        self.id = manifest["id"]
        self.name = manifest.get("name", self.id)
        self.permissions = set(manifest.get("permissions") or [])
        self._sink = commands_sink
        self._agent = agent
        self._notifier = _NOTIFIER

    def require(self, permission: str) -> None:
        if permission not in self.permissions:
            raise PermissionError(f"plugin '{self.id}' did not declare the '{permission}' permission")

    def command(self, pattern: str, handler=None, name: str = "", description: str = ""):
        """Register a regex command. Use as @api.command(r"...") or api.command(r"...", fn)."""
        rx = re.compile(pattern, re.I)

        def deco(fn):
            cname = name or getattr(fn, "__name__", "command")
            self._sink.append({"plugin_id": self.id, "plugin_name": self.name, "name": cname,
                               "pattern": rx, "handler": fn, "description": description})
            return fn

        return deco(handler) if handler else deco

    # ---- permission-gated helpers ----
    def clipboard_read(self) -> str:
        self.require("clipboard")
        from .selection import _read_clipboard
        return _read_clipboard()

    def clipboard_write(self, text: str) -> None:
        self.require("clipboard")
        from .selection import _write_clipboard
        _write_clipboard(text)

    def ai(self, messages: list[dict], *, max_tokens: int = 500, temperature: float = 0.3) -> str:
        self.require("ai")
        from . import llm_util
        why = llm_util.blocked()
        if why:
            raise RuntimeError(f"AI budget: {why}")
        agent = self._agent or _AGENT
        if agent is None:
            raise RuntimeError("no AI agent is available for this plugin call")
        return llm_util.chat(agent, messages, max_tokens=max_tokens, temperature=temperature)

    def notify(self, text: str) -> None:
        self.require("notify")
        if self._notifier:
            try:
                self._notifier(str(text))
                return
            except Exception:
                pass
        print(f"[plugin {self.id}] {text}")


# ---------------- manifests ----------------
def validate_manifest(data: dict, folder: Path | None = None) -> dict:
    if not isinstance(data, dict):
        raise ValueError("plugin.json must contain a JSON object")
    pid = str(data.get("id", "")).strip().lower()
    if not _ID_RE.fullmatch(pid):
        raise ValueError("plugin id must be 2-41 lowercase letters, digits, '-' or '_'")
    name = str(data.get("name") or pid).strip()[:80]
    perms = data.get("permissions") or []
    if not isinstance(perms, list) or any(not isinstance(p, str) for p in perms):
        raise ValueError("permissions must be a list of strings")
    perms = sorted({p.strip().lower() for p in perms if p.strip()})
    unknown = [p for p in perms if p not in KNOWN_PERMISSIONS]
    if unknown:
        raise ValueError(f"unknown permission(s): {', '.join(unknown)} (allowed: {', '.join(KNOWN_PERMISSIONS)})")
    m = {"id": pid, "name": name, "version": str(data.get("version") or "1.0.0")[:20],
         "description": str(data.get("description") or "")[:300], "author": str(data.get("author") or "")[:80],
         "permissions": perms}
    if folder is not None:
        if not (folder / "plugin.py").is_file():
            raise ValueError("plugin.py is missing")
    return m


def _read_manifest(folder: Path) -> dict | None:
    try:
        data = json.loads((folder / "plugin.json").read_text(encoding="utf-8-sig"))
        return validate_manifest(data, folder)
    except Exception:
        return None


def store_catalog() -> list[dict]:
    out = []
    if STORE_DIR.is_dir():
        for d in sorted(STORE_DIR.iterdir()):
            if d.is_dir():
                m = _read_manifest(d)
                if m:
                    m = dict(m, installed=(PLUGINS_DIR / m["id"] / "plugin.json").is_file())
                    out.append(m)
    return out


def installed() -> list[dict]:
    out = []
    if PLUGINS_DIR.is_dir():
        for d in sorted(PLUGINS_DIR.iterdir()):
            if d.is_dir():
                m = _read_manifest(d)
                if m:
                    out.append(m)
    return out


def _find_installed(query: str) -> Path | None:
    q = (query or "").strip().lower()
    if not q or not PLUGINS_DIR.is_dir():
        return None
    for d in sorted(PLUGINS_DIR.iterdir()):
        m = _read_manifest(d) if d.is_dir() else None
        if m and (q == m["id"] or q == m["name"].lower() or q in (m["id"], m["name"].lower())):
            return d
    return None


def resolve_install(query: str) -> tuple[dict, Path]:
    """Find a plugin folder in the local Store or by filesystem path and validate it (no copy yet)."""
    raw = (query or "").strip().strip("\"'")
    direct = Path(raw)
    if direct.is_dir():
        m = validate_manifest(json.loads((direct / "plugin.json").read_text(encoding="utf-8-sig")), direct)
        return m, direct
    def key(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()

    q = key(raw)
    if STORE_DIR.is_dir():
        matches = []
        for d in sorted(STORE_DIR.iterdir()):
            if not d.is_dir():
                continue
            m = _read_manifest(d)
            if not m:
                continue
            keys = (m["id"].lower(), m["name"].lower(), key(m["id"]), key(m["name"]))
            if q in keys:
                return m, d
            if q and any(q in k for k in keys):
                matches.append((m, d))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"no plugin called '{raw}' in the store or as a folder path")


def install(query: str) -> dict:
    m, src = resolve_install(query)
    src, dst = src.resolve(), PLUGINS_DIR / m["id"]
    if dst.resolve() == src:
        load_all(force=True)
        return m
    PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = PLUGINS_DIR / (m["id"] + ".installing")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp)
    shutil.rmtree(dst, ignore_errors=True)
    tmp.rename(dst)
    load_all(force=True)
    return m


def uninstall(query: str) -> tuple[bool, str]:
    d = _find_installed(query)
    if not d:
        return False, query
    m = _read_manifest(d) or {"id": d.name, "name": d.name}
    shutil.rmtree(d, ignore_errors=True)
    load_all(force=True)
    return True, m.get("name") or m["id"]


# ---------------- loading / matching / running ----------------
def load_all(force: bool = False) -> int:
    global _LOADED, _COMMANDS
    if features.on("plugin_sandbox"):  # never execute plugin code in the main process
        _COMMANDS, _LOADED = [], True
        return 0
    if _LOADED and not force:
        return len(_COMMANDS)
    _COMMANDS = []
    if PLUGINS_DIR.is_dir():
        for d in sorted(PLUGINS_DIR.iterdir()):
            if not d.is_dir():
                continue
            m = _read_manifest(d)
            if not m:
                continue
            mod_name = f"deep_plugin_{m['id']}"
            try:
                spec = importlib.util.spec_from_file_location(mod_name, d / "plugin.py")
                mod = importlib.util.module_from_spec(spec)
                sys.modules[mod_name] = mod
                spec.loader.exec_module(mod)
                api = PluginAPI(m, _COMMANDS)
                mod.register(api)
            except Exception as e:
                print(f"[plugins] failed to load {m['id']}: {type(e).__name__}: {str(e)[:120]}")
                _COMMANDS = [c for c in _COMMANDS if c["plugin_id"] != m["id"]]
    _LOADED = True
    return len(_COMMANDS)


def ensure_loaded() -> None:
    if not _LOADED:
        load_all()


def commands(plugin_id: str | None = None) -> list[dict]:
    ensure_loaded()
    return [{"plugin_id": c["plugin_id"], "name": c["name"], "pattern": c["pattern"].pattern,
             "description": c["description"]} for c in _COMMANDS if plugin_id is None or c["plugin_id"] == plugin_id]


_SANDBOX_BOOT = r"""
import importlib.util, json, sys
from vani.plugins import PluginAPI, PluginContext
folder, manifest_json, text = sys.argv[1], sys.argv[2], sys.argv[3]
mode = sys.argv[4] if len(sys.argv) > 4 else "run"
manifest = json.loads(manifest_json)
proto = sys.stdout
sys.stdout = sys.stderr  # plugin prints must never corrupt the protocol stream
def emit(obj):
    proto.write(json.dumps(obj, ensure_ascii=False) + "\n"); proto.flush()
class SandboxAPI(PluginAPI):
    def ai(self, messages, *, max_tokens=500, temperature=0.3):
        self.require("ai")
        emit({"kind": "ai", "messages": messages, "max_tokens": max_tokens, "temperature": temperature})
        line = sys.stdin.readline()
        if not line:
            raise RuntimeError("AI bridge closed")
        resp = json.loads(line)
        if not resp.get("ok"):
            raise RuntimeError(resp.get("error", "AI failed"))
        return resp.get("value", "")
    def notify(self, text):
        self.require("notify")
        emit({"kind": "notify", "text": str(text)})
commands = []
api = SandboxAPI(manifest, commands, agent=None)
try:
    spec = importlib.util.spec_from_file_location("deep_sandbox_plugin", folder + "/plugin.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.register(api)
except Exception as e:
    emit({"kind": "error", "message": "Plugin '%s' failed to load: %s: %s" % (manifest.get("id"), type(e).__name__, str(e)[:160])})
    sys.exit(0)
for c in commands:
    m = c["pattern"].fullmatch(text)
    if not m:
        continue
    if mode == "probe":
        emit({"kind": "match", "name": c["name"]})
        sys.exit(0)
    try:
        out = c["handler"](api, PluginContext(text, m, None))
        emit({"kind": "ok", "name": c["name"], "value": str(out) if out is not None else "Done."})
    except PermissionError as e:
        emit({"kind": "error", "name": c["name"], "message": "Plugin error: %s" % e})
    except Exception as e:
        emit({"kind": "error", "name": c["name"], "message": "Plugin '%s' failed: %s: %s" % (manifest.get("id"), type(e).__name__, str(e)[:160])})
    sys.exit(0)
emit({"kind": "nomatch"})
"""


def _sandbox_call(folder: Path, manifest: dict, text: str, agent=None, mode: str = "run",
                  timeout: float = 12.0) -> dict:
    """Run one plugin command (or just probe its pattern) in a separate Python process."""
    import_root = str(Path(__file__).resolve().parent.parent)
    try:
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-c", _SANDBOX_BOOT, str(folder),
             json.dumps(manifest, ensure_ascii=False), text, mode],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
            errors="replace", cwd=import_root, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:
        return {"kind": "error", "message": f"Plugin sandbox failed to start: {type(e).__name__}: {str(e)[:120]}"}
    lines: queue.Queue = queue.Queue()
    errbuf: list[str] = []

    def read_out():
        try:
            for line in proc.stdout:
                line = line.strip()
                if line:
                    lines.put(line)
        except Exception:
            pass
        finally:
            lines.put(None)

    def read_err():
        try:
            for chunk in iter(lambda: proc.stderr.read(512), ""):
                if not chunk:
                    break
                errbuf.append(chunk)
                if sum(len(x) for x in errbuf) > 4000:
                    del errbuf[0]
        except Exception:
            pass

    threading.Thread(target=read_out, daemon=True, name="deep-sbx-out").start()
    threading.Thread(target=read_err, daemon=True, name="deep-sbx-err").start()
    deadline = time.time() + timeout
    result: dict | None = None
    try:
        while time.time() < deadline:
            try:
                line = lines.get(timeout=0.1)
            except queue.Empty:
                if proc.poll() is not None and lines.empty():
                    break
                continue
            if line is None:
                break
            try:
                msg = json.loads(line)
            except Exception:
                continue
            kind = msg.get("kind")
            if kind == "ai":
                try:
                    if agent is None:
                        raise RuntimeError("no AI agent is available for this plugin call")
                    from . import llm_util
                    why = llm_util.blocked()
                    if why:
                        raise RuntimeError("AI budget: " + why)
                    val = llm_util.chat(agent, msg.get("messages") or [], max_tokens=int(msg.get("max_tokens") or 500),
                                        temperature=float(msg.get("temperature") or 0.3))
                    proc.stdin.write(json.dumps({"ok": True, "value": val}, ensure_ascii=False) + "\n")
                except Exception as e:
                    try:
                        proc.stdin.write(json.dumps({"ok": False, "error": str(e)[:200]}, ensure_ascii=False) + "\n")
                    except Exception:
                        pass
                try:
                    proc.stdin.flush()
                except Exception:
                    pass
                deadline = time.time() + max(15.0, timeout)
                continue
            if kind == "notify":
                print(f"[plugin] {msg.get('text', '')}")
                continue
            result = msg
            break
        if result is None:
            if proc.poll() is None:
                result = {"kind": "error", "message": f"Plugin stopped: timed out after {timeout:.0f} s (sandboxed)."}
            else:
                tail = "".join(errbuf).strip()[-160:]
                result = {"kind": "error", "message": f"Plugin process exited with code {proc.poll()}" + (f": {tail}" if tail else "")}
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=2)
        except Exception:
            pass
        for pipe in (proc.stdin, proc.stdout, proc.stderr):
            try:
                pipe.close()
            except Exception:
                pass
    return result


def match(text: str) -> tuple | None:
    """If a plugin command matches the text, return a quick-plan tuple ('plugin', (plugin_id, name, text))."""
    ensure_loaded()
    if features.on("plugin_sandbox"):
        for m in installed():
            folder = PLUGINS_DIR / m["id"]
            if not (folder / "plugin.py").is_file():
                continue
            res = _sandbox_call(folder, m, text, mode="probe", timeout=8.0)
            if res.get("kind") == "match" and res.get("name"):
                return "plugin", (m["id"], res["name"], text)
            if res.get("kind") == "error" and not res.get("name"):
                print(f"[plugins] sandbox: {res.get('message')}")
        return None
    for c in _COMMANDS:
        if c["pattern"].fullmatch(text):
            return "plugin", (c["plugin_id"], c["name"], text)
    return None


def run(data, agent=None) -> str:
    plugin_id, cmd_name, text = data
    ensure_loaded()
    if features.on("plugin_sandbox"):
        m = next((x for x in installed() if x["id"] == plugin_id), None)
        folder = PLUGINS_DIR / plugin_id if plugin_id else None
        if not m or not folder or not (folder / "plugin.py").is_file():
            return f"Plugin '{plugin_id}' is no longer installed."
        res = _sandbox_call(folder, m, text, agent=agent, mode="run")
        kind = res.get("kind")
        if kind == "ok":
            return str(res.get("value") or "Done.")
        if kind == "error":
            return str(res.get("message") or f"Plugin '{plugin_id}' failed.")
        return f"Plugin command '{cmd_name}' is no longer installed."
    for c in _COMMANDS:
        if c["plugin_id"] == plugin_id and c["name"] == cmd_name:
            m = c["pattern"].fullmatch(text)
            if not m:
                return f"Plugin command '{cmd_name}' did not match."
            api = PluginAPI({"id": plugin_id, "name": c["plugin_name"], "permissions": (
                next((x["permissions"] for x in installed() if x["id"] == plugin_id), []))}, [], agent=agent)
            api._notifier = _NOTIFIER
            ctx = PluginContext(text, m, agent)
            try:
                out = c["handler"](api, ctx)
            except PermissionError as e:
                return f"Plugin error: {e}"
            except Exception as e:
                return f"Plugin '{plugin_id}' failed: {type(e).__name__}: {str(e)[:160]}"
            return str(out) if out is not None else "Done."
    return f"Plugin command '{cmd_name}' is no longer installed."
