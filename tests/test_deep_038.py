"""0.36.0 — QR pairing fix: Cloudflare Quick Tunnel hostnames can die while cloudflared is still alive.

The dashboard used to keep offering the boot-time public HTTPS URL in its QR/link forever, so scanning the QR
opened a dead host and the phone never paired. Now public URLs are re-verified (DNS + HTTPS /api/ping) on use,
LAN is the primary QR (same Wi-Fi always works), a separate public QR only appears when the tunnel is healthy,
and Restart remote access replaces a stale tunnel. Also version 0.36.0.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

import vani
from vani import dashboard, live, phone, providers, remote_desktop, tunnel, vault


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None)
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    tunnel.reset_for_tests()
    remote_desktop.reset_for_tests()
    yield env_sandbox
    phone.stop()
    live.stop()
    tunnel.reset_for_tests()
    remote_desktop.reset_for_tests()
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, timeout=10):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _json(raw):
    return json.loads(raw.decode("utf-8"))


def test_version_0344_and_installer():
    assert vani.__version__ == "0.36.0" and providers.VERSION == "0.36.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.36.0"
    assert '#define AppVersion "0.36.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")


def test_tunnel_refresh_health_detects_dead_quick_tunnel_and_recovers(monkeypatch):
    tunnel.reset_for_tests()
    try:
        class LiveProc:
            def poll(self):
                return None

        tunnel._STATE.update(state="running", url="https://stale-host.trycloudflare.com", proc=LiveProc(),
                             health="ok", checked_at=time.time() - 999, dns_ok=True, public_ok=True)
        calls = {"resolve": 0, "ping": 0}

        def fail_resolve(host):
            calls["resolve"] += 1
            raise OSError("DNS gone")

        def count_ping(url, timeout=None):
            calls["ping"] += 1
            return True

        monkeypatch.setattr(tunnel, "_resolve", fail_resolve)
        monkeypatch.setattr(tunnel, "_public_ping", count_ping)
        assert tunnel.refresh_health(max_age=30, timeout=1) == "unreachable"
        assert tunnel._STATE["health"] == "unreachable" and tunnel._STATE["dns_ok"] is False
        assert tunnel._STATE["public_ok"] is False and calls == {"resolve": 1, "ping": 0}
        st = tunnel.status()
        assert st["state"] == "running" and st["health"] == "unreachable" and st["public_ok"] is False
        # Cached: a second call within max_age does not probe again
        assert tunnel.refresh_health(max_age=30, timeout=1) == "unreachable"
        assert calls["resolve"] == 1
        # Stale again: DNS resolves but HTTPS ping fails -> still unreachable
        tunnel._STATE["checked_at"] = time.time() - 999
        monkeypatch.setattr(tunnel, "_resolve", lambda host: "104.21.0.1")
        monkeypatch.setattr(tunnel, "_public_ping", lambda url, timeout=None: False)
        assert tunnel.refresh_health(max_age=30, timeout=1) == "unreachable"
        # Stale again: ping succeeds -> recovers
        tunnel._STATE["checked_at"] = time.time() - 999
        monkeypatch.setattr(tunnel, "_public_ping", lambda url, timeout=None: True)
        assert tunnel.refresh_health(max_age=30, timeout=1) == "ok"
        assert tunnel._STATE["health"] == "ok" and tunnel._STATE["dns_ok"] and tunnel._STATE["public_ok"]
        st = tunnel.status()
        assert st["health"] == "ok" and st["public_ok"] and st["dns_ok"]
        # A dead cloudflared process is unreachable without any DNS probe
        class DeadProc:
            def poll(self):
                return 9

        monkeypatch.setattr(tunnel, "_resolve", lambda host: (_ for _ in ()).throw(AssertionError("no DNS probe")))
        tunnel._STATE.update(proc=DeadProc(), health="ok", checked_at=time.time() - 999)
        assert tunnel.refresh_health(max_age=1, timeout=1) == "unreachable"
        assert tunnel._STATE["health"] == "unreachable" and tunnel._STATE["public_ok"] is False
        # Tunnel off -> nothing to check
        tunnel._STATE.update(state="off", url="")
        assert tunnel.refresh_health(max_age=0) == ""
    finally:
        tunnel.reset_for_tests()


def test_dashboard_qr_lan_primary_verified_public_and_restart(iso, monkeypatch):
    monkeypatch.delenv("VANI_TUNNEL", raising=False)
    monkeypatch.delenv("VANI_REMOTE_ACCESS", raising=False)
    tok0 = "remote-token-1234567890abcdef"
    phone.TOKEN_FILE.write_text(tok0, encoding="utf-8")
    phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    lan = f"http://{phone._lan_ip()}:{info['port']}/?token={tok0}"
    stale = "https://stale-remote-xyz.trycloudflare.com"
    fresh = "https://fresh-remote-xyz.trycloudflare.com"
    tstate = {"state": "running", "running": True, "url": stale, "error": "", "health": "ok", "port": info["port"]}
    dead = {"v": True}
    started, stopped = [], []

    def fake_refresh(max_age=15.0, timeout=3.0):
        tstate["health"] = "unreachable" if dead["v"] else "ok"
        return tstate["health"]

    def fake_start(port=47830, **kw):
        started.append(port)
        tstate.update(state="running", running=True, url=fresh, error="", health="ok")
        return dict(tstate)

    def fake_stop():
        stopped.append(1)
        tstate.update(state="off", running=False, url="", error="", health="")
        return dict(tstate)

    monkeypatch.setattr(tunnel, "refresh_health", fake_refresh)
    monkeypatch.setattr(tunnel, "status", lambda: dict(tstate))
    monkeypatch.setattr(tunnel, "start_async", fake_start)
    monkeypatch.setattr(tunnel, "stop", fake_stop)
    import vani.remote as remote_mod
    qrs = []
    monkeypatch.setattr(remote_mod, "qr_png", lambda d: (qrs.append(d), b"\x89PNG\r\n\x1a\nX")[1])
    try:
        # 1) Stale/dead public tunnel: snapshot must not offer it; QR uses LAN; public QR is unavailable
        st, raw, _ = _http(base, "/api/portal")
        data = _json(raw)
        rem = data["remote"]
        assert st == 200 and data["version"] == "0.36.0"
        assert rem["phone_url"] == lan
        assert rem["public_url"] == "" and rem["tunnel"]["health"] == "unreachable"
        assert rem["tunnel"]["public_pair_url"] == "" and "tail" not in rem["tunnel"]
        assert _http(base, "/api/portal/qr.png?target=phone")[0] == 200 and qrs[-1] == lan
        assert _http(base, "/api/portal/qr.png?target=phone_lan")[0] == 200 and qrs[-1] == lan
        assert _http(base, "/api/portal/qr.png?target=phone_public")[0] == 404
        assert _http(base, "/api/portal/qr.png?target=public")[0] == 404
        # 2) Dashboard UI has LAN-first QR, a separate healthy-only public QR and a Restart button
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="qrBox"', 'id="phoneLinkPublic"', 'id="copyPhonePublic"',
                       "Same Wi-Fi (LAN)", "From anywhere (HTTPS)", "Restart remote access",
                       "phone_lan", "phone_public", "Public tunnel reachable nahi hai",
                       "Copy LAN link", "Copy public link", "copyPhonePublic"):
            assert marker in html, marker
        # 3) Healthy tunnel: public link/QR appears alongside (not instead of) the LAN QR
        dead["v"] = False
        st, raw, _ = _http(base, "/api/portal")
        rem = _json(raw)["remote"]
        pub = f"{stale}/?token={tok0}"
        assert rem["public_url"] == pub and rem["tunnel"]["public_pair_url"] == pub
        assert rem["tunnel"]["health"] == "ok" and rem["phone_url"] == lan
        assert _http(base, "/api/portal/qr.png?target=phone")[0] == 200 and qrs[-1] == lan
        assert _http(base, "/api/portal/qr.png?target=phone_public")[0] == 200 and qrs[-1] == pub
        assert _http(base, "/api/portal/qr.png?target=phone_lan")[0] == 200 and qrs[-1] == lan
        # 4) Already healthy: start is idempotent (no restart)
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        j = _json(raw)
        assert st == 200 and j["public_url"] == pub and started == [] and stopped == []
        assert "already ON" in j["message"]
        # 5) Tunnel marked unreachable -> Start/Restart replaces it with a fresh tunnel URL
        dead["v"] = False
        tstate.update(health="unreachable")
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        j = _json(raw)
        assert st == 200 and j["ok"] and stopped == [1] and started == [info["port"]]
        assert "naya tunnel" in j["message"] and tstate["url"] == fresh
        assert j["public_url"] == f"{fresh}/?token={tok0}"
        st, raw, _ = _http(base, "/api/portal/remote-access", "POST", {"action": "start"})
        j = _json(raw)
        assert st == 200 and "already ON" in j["message"] and started == [info["port"]] and stopped == [1]
    finally:
        phone.stop()
        live.stop()
