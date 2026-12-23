"""Remote access from anywhere — Cloudflare Quick Tunnel (cloudflared) for the phone app (0.23.0).

Downloads ``cloudflared.exe`` once to ``%LOCALAPPDATA%\\Vani\\bin`` if missing, starts
``cloudflared tunnel --url http://127.0.0.1:<phone-port> --no-autoupdate`` in the background and watches its output
for the public HTTPS URL (``https://<random>.trycloudflare.com``). Only the token-protected phone app server is
exposed (never the live dashboard). HTTPS makes the phone app installable as a PWA, enables microphone APIs (phone
voice commands) and works outside the home Wi-Fi. No Cloudflare account is needed (quick tunnel).

``VANI_TUNNEL=auto`` (default) auto-starts at boot when the ``remote_access`` feature is on; ``off`` / ``manual``
disables auto-start (the dashboard Start button still works). ``VANI_CLOUDFLARED_BIN`` overrides the binary path.
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path

from . import features
from .vault import data_dir

DOWNLOAD_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
BIN = data_dir() / "bin" / "cloudflared.exe"
TOKEN_FILE = data_dir() / "cloudflared_token.txt"  # optional: named tunnel token (stable URL/own domain)
HOSTNAME_FILE = data_dir() / "cloudflared_hostname.txt"  # optional: named tunnel public hostname
_URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
HEALTH_ATTEMPTS = 8       # public URL health probe tries (0.29.0)
HEALTH_INTERVAL = 4.0     # seconds between tries
HEALTH_TIMEOUT = 6.0      # HTTPS timeout per probe
MAX_AUTO_RETRIES = 2      # quick-tunnel auto restarts when the issued URL never resolves
_LOCK = threading.RLock()
_PROBE_LOCK = threading.Lock()
_STATE: dict = {"proc": None, "thread": None, "url": "", "state": "off", "error": "", "started": 0.0, "port": 0,
                "tail": "", "event": None, "download_error": "", "provider": "cloudflare-quick",
                "health": "", "dns_ok": False, "public_ok": False, "checked_at": 0.0, "retries": 0}


def _get(env=None):
    if env is None:
        return os.environ.get
    if callable(env):
        return env
    return env.get


def auto_enabled(env=None) -> bool:
    """Whether the tunnel should auto-start at boot (remote_access feature on + VANI_TUNNEL not off/manual)."""
    get = _get(env)
    if not features.on("remote_access", env=get):
        return False
    v = str(get("VANI_TUNNEL") or "auto").strip().lower()
    return v not in ("off", "0", "false", "no", "manual", "disabled")


def binary_path(env=None) -> Path:
    custom = str(_get(env)("VANI_CLOUDFLARED_BIN") or "").strip()
    return Path(custom) if custom else Path(BIN)


def binary_ready(env=None) -> bool:
    try:
        p = binary_path(env)
        return p.is_file() and p.stat().st_size > 100_000
    except OSError:
        return False


def status() -> dict:
    with _LOCK:
        proc = _STATE.get("proc")
        raw_state = str(_STATE.get("state") or "off")
        url = str(_STATE.get("url") or "")
        error = str(_STATE.get("error") or "")
        port = int(_STATE.get("port") or 0)
        started = float(_STATE.get("started") or 0.0)
        tail = str(_STATE.get("tail") or "")[-240:]
        alive = proc is not None and proc.poll() is None
        provider = str(_STATE.get("provider") or "cloudflare-quick")
        health = str(_STATE.get("health") or "")
        dns_ok, public_ok = bool(_STATE.get("dns_ok")), bool(_STATE.get("public_ok"))
        checked_at = float(_STATE.get("checked_at") or 0.0)
        retries = int(_STATE.get("retries") or 0)
    st = raw_state
    named = provider == "cloudflare-named"
    if raw_state == "running":
        if (url or named) and (alive or proc is None):
            st = "running"
        elif not url and not named:
            st = "starting"
        else:
            st = "error"
            error = error or "tunnel process stopped"
    try:
        nc = named_config()
    except Exception:
        nc = {}
    return {"state": st, "running": st == "running", "url": url if url else "", "error": error, "port": port,
            "started": round(started, 1), "binary_ready": binary_ready(), "provider": provider, "tail": tail,
            "health": health if st == "running" else "", "dns_ok": dns_ok, "public_ok": public_ok,
            "checked_at": round(checked_at, 1), "retries": retries, "named_configured": bool(nc),
            "hostname": str(nc.get("hostname") or "")}


def named_config(env=None) -> dict:
    """Optional Cloudflare named tunnel: VANI_TUNNEL_TOKEN (or cloudflared_token.txt) + VANI_TUNNEL_HOSTNAME."""
    get = _get(env if env is not None else os.environ)
    token = str(get("VANI_TUNNEL_TOKEN") or "").strip()
    if not token:
        try:
            token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            token = ""
    if not token:
        return {}
    host = str(get("VANI_TUNNEL_HOSTNAME") or "").strip()
    if not host:
        try:
            host = HOSTNAME_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            host = ""
    if host and "://" not in host:
        host = "https://" + host
    return {"token": token, "hostname": host}


def command_for(binary, port: int, env=None) -> tuple:
    """cloudflared command + meta for the active mode (never logs/exposes the token)."""
    named = named_config(env)
    if named:
        return ([str(binary), "tunnel", "--no-autoupdate", "run", "--token", named["token"]],
                {"provider": "cloudflare-named", "named": True, "url": named.get("hostname") or ""})
    return ([str(binary), "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
            {"provider": "cloudflare-quick", "named": False, "url": ""})


def _resolve(host: str) -> str:
    import socket
    return socket.gethostbyname(host)


def _public_ping(url: str, timeout: float | None = None) -> bool:
    try:
        import urllib.request
        req = urllib.request.Request(url.rstrip("/") + "/api/ping", headers={"User-Agent": "Deep-health"})
        with urllib.request.urlopen(req, timeout=float(timeout or HEALTH_TIMEOUT)) as r:
            return int(getattr(r, "status", 200)) == 200 and b'"ok"' in r.read(200)
    except Exception:
        return False


def refresh_health(max_age: float = 15.0, timeout: float = 3.0) -> str:
    """0.34.4: re-verify a running tunnel's public URL (DNS + HTTPS /api/ping).

    Cloudflare Quick Tunnel hostnames can stop resolving after a few hours while cloudflared is still
    alive, so the boot-time health result must not be trusted forever (the dashboard QR then pointed at
    a dead host). Results are cached for ``max_age`` seconds; never blocks if another probe is running
    and never raises. Returns "ok", "unreachable", or the current health string when not checkable.
    """
    with _LOCK:
        st = str(_STATE.get("state") or "")
        health = str(_STATE.get("health") or "")
        checked = float(_STATE.get("checked_at") or 0.0)
    if st != "running":
        return ""
    if health in ("ok", "unreachable") and time.time() - checked < max(1.0, float(max_age or 0.0)):
        return health
    if not _PROBE_LOCK.acquire(blocking=False):
        return health or "checking"
    try:
        with _LOCK:
            st = str(_STATE.get("state") or "")
            cur_url = str(_STATE.get("url") or "")
            proc = _STATE.get("proc")
            health = str(_STATE.get("health") or "")
            checked = float(_STATE.get("checked_at") or 0.0)
        if st != "running" or not cur_url:
            return health if st == "running" else ""
        if health in ("ok", "unreachable") and time.time() - checked < max(1.0, float(max_age or 0.0)):
            return health
        alive = proc is None or proc.poll() is None
        host = cur_url.split("://", 1)[-1].split("/", 1)[0].split(":", 1)[0] if cur_url else ""
        ip = ""
        if alive and host:
            try:
                ip = str(_resolve(host) or "")
            except Exception:
                ip = ""
        pinged = False
        if ip:
            try:
                pinged = bool(_public_ping(cur_url, timeout=timeout))
            except TypeError:
                pinged = bool(_public_ping(cur_url))
            except Exception:
                pinged = False
        ok = bool(ip and pinged)
        with _LOCK:
            if _STATE.get("state") == "running" and _STATE.get("url") == cur_url:
                prev = str(_STATE.get("health") or "")
                _STATE.update(dns_ok=bool(ip), public_ok=ok, health="ok" if ok else "unreachable",
                              checked_at=time.time())
                if not ok and prev != "unreachable":
                    print("[tunnel] public URL no longer reachable — dashboard ab LAN QR dega; "
                          "Restart remote access dabao")
                elif ok and prev == "unreachable":
                    print("[tunnel] public URL reachable again")
        return "ok" if ok else "unreachable"
    finally:
        _PROBE_LOCK.release()


def _health_loop(proc, url: str, port: int) -> None:
    """0.29.0: verify the issued public URL actually resolves + answers /api/ping; auto-restart on failure."""
    try:
        host = url.split("://", 1)[1].split("/", 1)[0]
    except Exception:
        host = ""
    ok = False
    for _ in range(max(1, int(HEALTH_ATTEMPTS))):
        time.sleep(max(0.01, float(HEALTH_INTERVAL)))
        with _LOCK:
            if _STATE.get("proc") is not proc or _STATE.get("state") != "running":
                return
        ip = ""
        if host:
            try:
                ip = str(_resolve(host) or "")
            except Exception:
                ip = ""
        with _LOCK:
            if _STATE.get("proc") is not proc:
                return
            _STATE["dns_ok"] = bool(ip)
            _STATE["health"] = "dns_ok" if ip else "dns_waiting"
        if ip and _public_ping(url):
            ok = True
            with _LOCK:
                if _STATE.get("proc") is proc:
                    _STATE.update(dns_ok=True, public_ok=True, health="ok", checked_at=time.time(), error="")
            print(f"[tunnel] public HTTPS health OK: {url}")
            return
    with _LOCK:
        if _STATE.get("proc") is not proc or _STATE.get("state") != "running":
            return
        tries = int(_STATE.get("retries") or 0)
        _STATE.update(health="unreachable", public_ok=False, checked_at=time.time())
    if tries < MAX_AUTO_RETRIES:
        print("[tunnel] public URL reachable nahi (DNS/HTTPS) — naya tunnel try kar raha hoon …")
        with _LOCK:
            if _STATE.get("proc") is not proc:
                return
            _STATE["retries"] = tries + 1
            _STATE.update(state="off", proc=None, url="", thread=None)
        _terminate(proc)
        start_async(port, retry=True)
    else:
        with _LOCK:
            if _STATE.get("proc") is proc:
                _STATE["error"] = ("public HTTPS URL resolve nahi ho raha (DNS/Cloudflare) — LAN se phone juda hai; "
                                   "thodi der baad Start dobara dabao.")
        print("[tunnel] public URL health failed after auto-retries; giving up (LAN still works)")


def _download(url: str, dest: Path) -> None:
    import requests
    r = requests.get(url, stream=True, timeout=(15, 180), headers={"User-Agent": "Deep/0.23"})
    r.raise_for_status()
    with open(dest, "wb") as f:
        for chunk in r.iter_content(1024 * 256):
            if chunk:
                f.write(chunk)


def ensure_binary(download_fn=None, env=None) -> Path:
    p = binary_path(env)
    try:
        if p.is_file() and p.stat().st_size > 100_000:
            return p
    except OSError:
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".part")
    print(f"[tunnel] downloading cloudflared (~56 MB) -> {p}")
    try:
        if callable(download_fn):
            download_fn(DOWNLOAD_URL, tmp)
        else:
            _download(DOWNLOAD_URL, tmp)
        if not tmp.is_file() or tmp.stat().st_size < 100_000:
            raise RuntimeError("downloaded file too small")
        tmp.replace(p)
    except Exception as e:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        with _LOCK:
            _STATE["download_error"] = f"{type(e).__name__}: {str(e)[:140]}"
        raise RuntimeError(f"cloudflared download failed: {type(e).__name__}: {str(e)[:120]}") from None
    return p


def _spawn(cmd: list[str]):
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            text=True, encoding="utf-8", errors="replace", bufsize=1, creationflags=flags)


def _terminate(proc) -> None:
    try:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
    except Exception:
        pass


def _reader(proc) -> None:
    """Read cloudflared output: keep a short tail and pick up the https://*.trycloudflare.com URL."""
    try:
        stream = proc.stdout
        if stream is None:
            return
        for line in stream:
            line = str(line).strip()
            if not line:
                continue
            with _LOCK:
                if _STATE.get("proc") is not proc:
                    return
                _STATE["tail"] = ((_STATE.get("tail") or "") + "\n" + line)[-600:]
            m = _URL_RE.search(line)
            if m:
                url = m.group(0)
                ev = None
                with _LOCK:
                    if _STATE.get("proc") is not proc:
                        return
                    if not _STATE.get("url"):
                        _STATE["url"] = url
                        _STATE["state"] = "running"
                        _STATE["started"] = time.time()
                        _STATE["error"] = ""
                        ev = _STATE.get("event")
                if ev is not None:
                    ev.set()
                print(f"[tunnel] public HTTPS URL: {url}  (phone app works from anywhere)")
    except Exception as e:
        with _LOCK:
            if _STATE.get("proc") is proc and not _STATE.get("url"):
                _STATE["error"] = f"tunnel log read failed: {type(e).__name__}: {str(e)[:100]}"
    with _LOCK:
        if _STATE.get("proc") is proc and not _STATE.get("url"):
            rc = None
            try:
                rc = proc.poll()
            except Exception:
                pass
            if _STATE.get("state") == "starting":
                _STATE["state"] = "error"
                _STATE["error"] = f"cloudflared exited before a URL appeared (code {rc})"


def _start_sync(port: int, wait_s: float = 40.0, download_fn=None, env=None, retry: bool = False) -> dict:
    port = int(port or 0)
    with _LOCK:
        if _STATE.get("state") not in ("starting",) or _STATE.get("proc") is None:
            _STATE.update(state="starting", error="", url="", port=port, started=time.time(), tail="",
                          health="", dns_ok=False, public_ok=False, checked_at=0.0)
        _STATE["proc"] = None
        _STATE["event"] = threading.Event()
        ev = _STATE["event"]
        if not retry:
            _STATE["retries"] = 0
    try:
        binary = ensure_binary(download_fn, env)
    except Exception as e:
        with _LOCK:
            _STATE.update(state="error", error=str(e)[:220])
        return status()
    with _LOCK:
        if _STATE.get("state") != "starting":  # stop() was called while downloading
            return status()
    cmd, meta = command_for(binary, port, env)
    named = bool(meta.get("named"))
    with _LOCK:
        _STATE["provider"] = meta.get("provider") or "cloudflare-quick"
        _STATE["health"] = "unchecked"
    if named:
        print("[tunnel] starting cloudflared named tunnel (token) …")
    else:
        print(f"[tunnel] starting cloudflared for http://127.0.0.1:{port} …")
    try:
        with _LOCK:
            if _STATE.get("state") != "starting":
                return status()
            proc = _spawn(cmd)
            _STATE["proc"] = proc
            _STATE["port"] = port
            _STATE["started"] = time.time()
        threading.Thread(target=_reader, args=(proc,), daemon=True, name="deep-tunnel-log").start()
    except Exception as e:
        with _LOCK:
            _STATE.update(state="error", error=f"could not start cloudflared: {type(e).__name__}: {str(e)[:140]}")
        return status()
    if named:
        time.sleep(min(2.0, max(0.05, float(wait_s))))
        with _LOCK:
            if _STATE.get("proc") is not proc:
                return status()
            rc = proc.poll()
            if rc is not None:
                _STATE.update(state="error", error=f"named cloudflared exited before connecting (code {rc})")
                return status()
            url = meta.get("url") or ""
            _STATE.update(state="running", url=url, started=time.time(), health="unchecked", dns_ok=False, public_ok=False)
        print("[tunnel] named tunnel running" + (f": {url}" if url else " (token mode) — hostname VANI_TUNNEL_HOSTNAME me set karo"))
        if url:
            threading.Thread(target=_health_loop, args=(proc, url, port), daemon=True, name="deep-tunnel-health").start()
        return status()
    if ev.wait(timeout=max(0.05, float(wait_s))):
        with _LOCK:
            url = str(_STATE.get("url") or "")
            cur = _STATE.get("proc")
        if url and cur is proc:
            threading.Thread(target=_health_loop, args=(proc, url, port), daemon=True, name="deep-tunnel-health").start()
        return status()
    with _LOCK:
        if _STATE.get("state") == "starting":
            rc = None
            try:
                rc = proc.poll()
            except Exception:
                pass
            _STATE["state"] = "error"
            _STATE["error"] = (f"cloudflared exited before a URL appeared (code {rc})" if rc is not None else
                               "timed out waiting for tunnel URL (network/proxy/firewall?)")
        cur = _STATE.get("proc")
    if cur is not None and cur.poll() is None:
        _terminate(cur)
    with _LOCK:
        if _STATE.get("proc") is cur:
            _STATE["proc"] = None
    return status()


def start_async(port: int, wait_s: float = 40.0, download_fn=None, env=None, retry: bool = False) -> dict:
    """Start the tunnel in a background thread (non-blocking, safe to call at boot)."""
    port = int(port or 0)
    if port <= 0:
        with _LOCK:
            _STATE.update(state="error", error="phone server port is not available")
        return status()
    with _LOCK:
        proc = _STATE.get("proc")
        t = _STATE.get("thread")
        named_running = (str(_STATE.get("provider")) == "cloudflare-named" and _STATE.get("url") == "")
        if (str(_STATE.get("state")) == "running" and proc is not None and proc.poll() is None
                and (_STATE.get("url") or named_running) and not retry):
            return status()
        if str(_STATE.get("state")) == "starting" and t is not None and t.is_alive():
            return status()
        _STATE.update(state="starting", error="", url="", port=port, started=time.time(), tail="", health="",
                      dns_ok=False, public_ok=False, checked_at=0.0)
        if not retry:
            _STATE["retries"] = 0
        _STATE["proc"] = None

        def run():
            try:
                _start_sync(port, wait_s=wait_s, download_fn=download_fn, env=env, retry=retry)
            except Exception as e:
                with _LOCK:
                    _STATE.update(state="error", error=f"{type(e).__name__}: {str(e)[:140]}")

        t = threading.Thread(target=run, daemon=True, name="deep-tunnel-start")
        _STATE["thread"] = t
        t.start()
    return status()


def stop() -> dict:
    with _LOCK:
        proc = _STATE.get("proc")
        ev = _STATE.get("event")
        had = proc is not None or str(_STATE.get("state")) not in ("off", "", "error")
        _STATE["proc"] = None
        _STATE["url"] = ""
        _STATE["state"] = "off"
        _STATE["error"] = ""
        _STATE["tail"] = ""
        _STATE["thread"] = None
        _STATE.update(provider="cloudflare-quick", health="", dns_ok=False, public_ok=False, checked_at=0.0, retries=0)
        if ev is not None:
            try:
                ev.set()
            except Exception:
                pass
    if proc is not None:
        _terminate(proc)
    if had:
        print("[tunnel] remote access stopped")
    return status()


def reset_for_tests() -> None:
    try:
        stop()
    except Exception:
        pass
    with _LOCK:
        _STATE.update(proc=None, thread=None, url="", state="off", error="", started=0.0, port=0, tail="",
                      event=None, download_error="", provider="cloudflare-quick", health="", dns_ok=False,
                      public_ok=False, checked_at=0.0, retries=0)


def save_named(token: str | None = None, hostname: str | None = None) -> dict:
    """Save (or clear with empty strings) named-tunnel token/hostname in local files. Token is write-only:
    it is never returned by this function or by status()."""
    if token is not None:
        tok = str(token or "").strip()
        if tok:
            TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_FILE.write_text(tok, encoding="utf-8")
        else:
            try:
                TOKEN_FILE.unlink(missing_ok=True)
            except OSError:
                pass
    if hostname is not None:
        host = str(hostname or "").strip().rstrip("/")
        if host:
            if "://" in host:
                host = host.split("://", 1)[1]
            HOSTNAME_FILE.parent.mkdir(parents=True, exist_ok=True)
            HOSTNAME_FILE.write_text(host, encoding="utf-8")
        else:
            try:
                HOSTNAME_FILE.unlink(missing_ok=True)
            except OSError:
                pass
    nc = named_config({})
    return {"ok": True, "named_configured": bool(nc), "hostname": str(nc.get("hostname") or ""),
            "token_set": bool(nc.get("token"))}


def clear_named() -> dict:
    return save_named("", "")
