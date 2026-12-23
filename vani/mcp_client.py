"""Deep MCP client (0.30.0): connect Deep to external MCP servers (stdio JSON-RPC 2.0).

Config file: ``%LOCALAPPDATA%\\Vani\\mcp_servers.json`` (or ``VANI_DATA_DIR``)::

    {"servers": {"deep": {"command": "C:/path/.venv/Scripts/python.exe",
                          "args": ["-m", "vani.mcp_server"], "env": {}, "cwd": ""}}}

Each server is spawned on demand, initialized (``initialize`` → ``notifications/initialized``), tools are listed
with ``tools/list`` and called with ``tools/call``; the process is closed after each helper call. Feature switch:
``mcp_client`` (VANI_MCP_CLIENT=false disables). No secrets are logged; stdio only (no network ports).
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path

from . import __version__, features
from .vault import data_dir

FEATURE_ID = "mcp_client"
CONFIG = data_dir() / "mcp_servers.json"
DEFAULT_TIMEOUT = 25.0
PROTOCOL = "2024-11-05"


class McpError(RuntimeError):
    pass


def load_config() -> dict:
    """Return ``{name: {command, args, env, cwd}}`` from the config file (empty dict when missing/invalid)."""
    try:
        raw = json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(raw, dict):
        return {}
    servers = raw.get("servers") if isinstance(raw.get("servers"), dict) else raw
    out = {}
    for name, cfg in (servers or {}).items():
        if not isinstance(cfg, dict):
            continue
        cmd = str(cfg.get("command") or "").strip()
        if not cmd or str(name).startswith("_"):
            continue
        args = cfg.get("args") if isinstance(cfg.get("args"), list) else []
        out[str(name)] = {"command": cmd, "args": [str(a) for a in args],
                          "env": {str(k): str(v) for k, v in (cfg.get("env") or {}).items()} if isinstance(cfg.get("env"), dict) else {},
                          "cwd": str(cfg.get("cwd") or "")}
    return out


def server_names() -> list[str]:
    return sorted(load_config())


class McpClient:
    """Minimal synchronous MCP stdio client with per-request timeout."""

    def __init__(self, command: str, args: list[str] | None = None, env: dict | None = None, cwd: str | None = None,
                 timeout: float = DEFAULT_TIMEOUT):
        self.command = str(command)
        self.args = [str(a) for a in (args or [])]
        self.env = {**os.environ, **{str(k): str(v) for k, v in (env or {}).items()}}
        self.cwd = str(cwd) if cwd else None
        self.timeout = float(timeout or DEFAULT_TIMEOUT)
        self._proc = None
        self._lines: "queue.Queue[str | None]" = queue.Queue()
        self._next_id = 0
        self.server_info: dict = {}
        self._stderr_tail = ""

    def _reader(self, proc) -> None:
        try:
            for line in proc.stdout:
                self._lines.put(line)
        except Exception:
            pass
        self._lines.put(None)

    def _err_reader(self, proc) -> None:
        try:
            for line in proc.stderr:
                self._stderr_tail = (self._stderr_tail + "\n" + line)[-600:]
        except Exception:
            pass

    def start(self) -> "McpClient":
        if self._proc is not None and self._proc.poll() is None:
            return self
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self._proc = subprocess.Popen([self.command] + self.args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
                                          bufsize=1, env=self.env, cwd=self.cwd, creationflags=flags)
        except Exception as e:
            raise McpError(f"could not start MCP server: {type(e).__name__}: {str(e)[:120]}") from e
        self._lines = queue.Queue()
        threading.Thread(target=self._reader, args=(self._proc,), daemon=True, name="deep-mcp-out").start()
        threading.Thread(target=self._err_reader, args=(self._proc,), daemon=True, name="deep-mcp-err").start()
        res = self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                           "clientInfo": {"name": "deep-assistant", "version": __version__}})
        self._notify("notifications/initialized")
        self.server_info = (res or {}).get("serverInfo") or {}
        return self

    def _send(self, obj: dict) -> None:
        if self._proc is None or self._proc.stdin is None:
            raise McpError("MCP server is not running")
        try:
            self._proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
            self._proc.stdin.flush()
        except Exception as e:
            raise McpError(f"could not write to MCP server: {type(e).__name__}") from e

    def _notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)

    def _request(self, method: str, params: dict | None = None, timeout: float | None = None):
        self._next_id += 1
        mid = self._next_id
        msg = {"jsonrpc": "2.0", "id": mid, "method": method}
        if params is not None:
            msg["params"] = params
        self._send(msg)
        deadline = time.time() + float(timeout or self.timeout)
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise McpError(f"MCP {method} timed out after {self.timeout:.0f}s")
            try:
                line = self._lines.get(timeout=remain)
            except queue.Empty:
                raise McpError(f"MCP {method} timed out after {self.timeout:.0f}s") from None
            if line is None:
                err = self._stderr_tail.strip().splitlines()[-1:] or [""]
                raise McpError(f"MCP server closed the connection ({err[0][:140]})")
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if not isinstance(obj, dict) or obj.get("id") != mid:
                continue  # notification or unrelated message
            if "error" in obj:
                e = obj.get("error") or {}
                raise McpError(f"MCP error {e.get('code')}: {str(e.get('message') or '')[:160]}")
            return obj.get("result")

    def list_tools(self) -> list[dict]:
        return list((self._request("tools/list") or {}).get("tools") or [])

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        res = self._request("tools/call", {"name": str(name), "arguments": arguments or {}}) or {}
        texts = []
        for c in res.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "text":
                texts.append(str(c.get("text") or ""))
        return {"isError": bool(res.get("isError")), "text": "\n".join(texts), "raw": res}

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
        except Exception:
            pass

    def __enter__(self) -> "McpClient":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.close()


def _server_cfg(name: str) -> dict:
    cfg = load_config().get(str(name))
    if not cfg:
        raise McpError(f"MCP server {name!r} config me nahi mila ({CONFIG})")
    return cfg


def list_server_tools(name: str, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Connect to one configured server, list its tools and return {ok, server, tools:[names], error}."""
    try:
        cfg = _server_cfg(name)
        with McpClient(cfg["command"], cfg["args"], cfg["env"], cfg["cwd"], timeout=timeout) as c:
            tools = c.list_tools()
            return {"ok": True, "server": name, "server_info": c.server_info,
                    "tools": [{"name": t.get("name"), "description": str(t.get("description") or "")[:200]} for t in tools],
                    "error": ""}
    except Exception as e:
        return {"ok": False, "server": str(name), "tools": [], "error": f"{type(e).__name__}: {str(e)[:160]}"}


def call(server: str, tool: str, arguments: dict | None = None, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Call a tool on a configured external MCP server: {ok, isError, text, error}."""
    try:
        cfg = _server_cfg(server)
        with McpClient(cfg["command"], cfg["args"], cfg["env"], cfg["cwd"], timeout=timeout) as c:
            res = c.call_tool(tool, arguments or {})
            return {"ok": not res["isError"], "isError": res["isError"], "text": res["text"], "error": "" if not res["isError"] else res["text"][:200]}
    except Exception as e:
        return {"ok": False, "isError": True, "text": "", "error": f"{type(e).__name__}: {str(e)[:160]}"}


def enabled() -> bool:
    return bool(features.on(FEATURE_ID))
