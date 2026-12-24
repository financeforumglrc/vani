"""0.32.3 Always-on background agent: Startup shortcut status/repair (starts with Windows, no OpenCode needed),
detached WMI launch, portal-v21 snapshot + `POST /api/portal/always-on` + dashboard card."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from vani import always_on, dashboard, live, phone, providers, vault
import vani


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", env_sandbox / "PhoneFiles")
    live.stop()
    phone.stop()
    live._STATE["token"] = ""
    phone._STATE["token"] = ""
    phone._STATE["pending"].clear()
    phone._DIAG_CACHE.update(at=0.0, data=None)
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None, remote_only=None,
                         remote_only_state=None)
    yield env_sandbox
    phone.stop()
    live.stop()
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def _fake_root(tmp_path):
    root = tmp_path / "deep"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "vani.ico").write_bytes(b"ico")
    py_dir = root / ".venv" / "Scripts"
    py_dir.mkdir(parents=True)
    (py_dir / "pythonw.exe").write_bytes(b"x")
    return root


def test_always_on_status_install_and_repair_detection(tmp_path, monkeypatch):
    root = _fake_root(tmp_path)
    startup = tmp_path / "Startup"
    # nothing installed yet → explicit dirs so the real Startup folder is never touched
    st = always_on.status(root=root, startup=startup)
    assert st["platform"] == "win32" and st["autostart"] is False and st["matches_current"] is False
    assert st["expected_args"] == "-m vani --supervise" and st["expected_target"].lower().endswith("pythonw.exe")
    assert "no OpenCode" in st["phone_brain"].lower() and "Login" in st["method"] or "login" in st["method"].lower()
    assert "Shortcut" in st["note"] or "shortcut" in st["note"]

    # install creates the .lnk with the right target/args/workdir/icon
    st2 = always_on.install_autostart(root=root, startup=startup)
    lnk = startup / "Deep.lnk"
    assert lnk.is_file() and st2["autostart"] is True and st2["matches_current"] is True
    assert Path(st2["target"]).resolve() == (root / ".venv" / "Scripts" / "pythonw.exe").resolve()
    assert st2["args"] == "-m vani --supervise" and Path(st2["workdir"]).resolve() == root.resolve()
    assert "ON" in st2["note"] and "OpenCode" in st2["note"]

    # default paths go through module helpers (monkeypatched → still the temp folder, not the real Startup)
    monkeypatch.setattr(always_on, "ROOT", root)
    monkeypatch.setattr(always_on, "startup_dir", lambda: startup)
    st3 = always_on.status()
    assert st3["autostart"] is True and st3["matches_current"] is True and st3["shortcut"] == str(lnk)
    assert always_on.shortcut_path() == lnk

    # a shortcut pointing at some other code root is reported as stale / needing repair
    other = _fake_root(tmp_path / "other")
    st4 = always_on.status(root=other, startup=startup)
    assert st4["autostart"] is True and st4["matches_current"] is False
    assert "repair" in st4["note"].lower() or "purani" in st4["note"].lower()
    # nor does a missing shortcut path crash
    assert always_on.status(root=root, startup=tmp_path / "nope")["autostart"] is False


def test_launch_detached_builds_wmi_command_and_reports_result(monkeypatch, tmp_path):
    root = _fake_root(tmp_path)
    captured = {}

    def fake_run(cmd, **kw):
        captured["cmd"] = cmd
        return SimpleNamespace(stdout="0 4321\n", stderr="", returncode=0)

    monkeypatch.setattr(always_on.subprocess, "run", fake_run)
    res = always_on.launch_detached(root=root)
    assert res["ok"] is True and res["pid"] == 4321 and res["error"] == ""
    ps = captured["cmd"][-1]
    assert "Invoke-CimMethod" in ps and "Win32_Process" in ps and "Create" in ps
    assert "-m vani --supervise" in ps and str(root).replace("'", "''") in ps
    assert "pythonw.exe" in res["cmd"].lower()

    monkeypatch.setattr(always_on.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout="9 0\n", stderr="", returncode=0))
    bad = always_on.launch_detached(root=root)
    assert bad["ok"] is False and bad["pid"] == 0 and "returned 9" in bad["error"]

    def boom(*a, **k):
        raise OSError("no powershell")

    monkeypatch.setattr(always_on.subprocess, "run", boom)
    err = always_on.launch_detached(root=root)
    assert err["ok"] is False and "OSError" in err["error"]


def test_version_bumped_028():
    assert vani.__version__ == "0.39.0" and providers.VERSION == "0.39.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.39.0"
    iss = Path("installer/vani.iss").read_text(encoding="utf-8")
    assert '#define AppVersion "0.39.0"' in iss
    # APK stays 0.32.3 (code 8) — phone app unchanged in this release
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.32.3" and meta["versionCode"] == "19"


def test_portal_always_on_card_endpoint_and_autostart_install(iso, tmp_path, monkeypatch):
    root = _fake_root(tmp_path)
    startup = tmp_path / "Startup"
    monkeypatch.setattr(always_on, "ROOT", root)
    monkeypatch.setattr(always_on, "startup_dir", lambda: startup)
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    phone.TOKEN_FILE.write_text("portal-028-token-0123456789", encoding="utf-8")
    phone._STATE["token"] = ""
    phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    live.configure(command=lambda t: None)
    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw, _ = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.39.0" and data["portal"] == "portal-v21"
        ao = data["always_on"]
        assert ao["autostart"] is False and ao["matches_current"] is False and ao["expected_args"] == "-m vani --supervise"
        assert "background" in ao["method"].lower() or "startup" in ao["method"].lower()

        # status action → still off, shortcut missing note
        st, raw, _ = _http(base, "/api/portal/always-on", "POST", {"action": "status"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["action"] == "status" and j["always_on"]["autostart"] is False

        # install action → real Startup shortcut created in the temp Startup folder pointing at the temp root
        st, raw, _ = _http(base, "/api/portal/always-on", "POST", {"action": "install"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and j["action"] == "install" and j["always_on"]["autostart"] is True
        assert j["always_on"]["matches_current"] is True and (startup / "Deep.lnk").is_file()
        assert "Auto-start" in j["message"] and "OpenCode" in j["message"]
        assert json.loads(_http(base, "/api/portal")[1])["always_on"]["autostart"] is True

        # launch action → WMI detached start (monkeypatched, nothing spawned in the test)
        seen = {}

        def fake_launch(root=None, pythonw=None):
            seen["called"] = True
            return {"ok": True, "pid": 7777, "cmd": "pythonw -m vani --supervise", "error": ""}

        monkeypatch.setattr(always_on, "launch_detached", fake_launch)
        st, raw, _ = _http(base, "/api/portal/always-on", "POST", {"action": "launch"})
        j = json.loads(raw)
        assert st == 200 and j["ok"] and seen.get("called") and j["always_on"]["launch_ok"] is True and j["always_on"]["launch_pid"] == 7777
        assert "detached" in j["message"].lower() or "background" in j["message"].lower()
        monkeypatch.setattr(always_on, "launch_detached", lambda root=None, pythonw=None: {"ok": False, "pid": 0, "error": "no wmi"})
        st, raw, _ = _http(base, "/api/portal/always-on", "POST", {"action": "launch"})
        j = json.loads(raw)
        assert st == 200 and j["always_on"]["launch_ok"] is False and "fail" in j["message"].lower()

        assert _http(base, "/api/portal/always-on", "POST", {"action": "bogus"})[0] == 400
        audit = json.dumps(json.loads(_http(base, "/api/portal")[1])["audit"])
        assert "always_on" in audit

        st, raw, _ = _http(base, "/sw.js")
        assert st == 200 and "deep-portal-v21" in raw.decode() and "deep-portal-v14" not in raw.decode()
        st, raw, _ = _http(base, "/")
        html = raw.decode("utf-8")
        for marker in ('id="alwaysOnBox"', 'id="aoMsg"', "/api/portal/always-on", "alwaysOnAction",
                       "Always-on background agent", "auto-start ON", "auto-start OFF", "Auto-start", "Background me start karo",
                       "OpenCode/terminal band ho to bhi phone juda rehta hai", "ao.shortcut", "ao.phone_brain"):
            assert marker in html, marker
    finally:
        phone.stop()
        live.stop()
