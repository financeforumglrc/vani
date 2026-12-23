"""Phone Companion (local PWA server, approvals, notifications), encrypted sync bundles, live dashboard + reports + ingest."""
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import coding, dashboard, features, live, phone, quick, second_brain, sync, trust, usage, vault


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", env_sandbox / "dashboard.html")
    monkeypatch.setattr(phone, "TOKEN_FILE", env_sandbox / "phone_token.txt")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(second_brain, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(coding, "STATE_FILE", env_sandbox / "coding" / "state.json")
    return env_sandbox


def _http(base, path, method="GET", data=None, token=None, timeout=6):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(base + path, method=method, data=body,
                                 headers={"X-Deep-Token": token or "", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            return r.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


# ---------------- encrypted sync ----------------
def test_sync_encrypt_decrypt_and_bundle(iso, monkeypatch):
    monkeypatch.setenv("VANI_SYNC", "true")
    monkeypatch.setenv("VANI_PROVIDER", "groq")
    monkeypatch.setenv("GROQ_API_KEY", "secret-groq-key")
    monkeypatch.setenv("SENSENOVA_API_KEY", "secret-sensenova-key")
    payload = {"format": 1, "env": {"GROQ_API_KEY": "secret-groq-key"}, "vault": {"college": "Secret Institute"},
               "aliases": [{"phrase": "morning", "expansion": "open youtube"}]}
    blob = sync.encrypt(payload, "correct horse")
    assert blob.startswith(b"DEEPSYNC1\n")
    assert b"secret-groq-key" not in blob and b"Secret Institute" not in blob
    assert sync.decrypt(blob, "correct horse") == payload
    assert sync.decrypt(sync.encrypt(payload, "another pass"), "another pass") == payload
    with pytest.raises(ValueError, match="Wrong passphrase"):
        sync.decrypt(blob, "wrong pass")
    with pytest.raises(ValueError, match="passphrase"):
        sync.encrypt(payload, "ab")
    with pytest.raises(ValueError, match="Not a Deep sync"):
        sync.decrypt(b"garbage" * 10, "correct horse")
    # collect only allowed env keys + vault + aliases
    v = vault.default_vault()
    v.remember("college", "IIT Patna")
    dashboard.learn_alias("morning", "open youtube")
    collected = sync.collect()
    assert collected["env"].get("GROQ_API_KEY") == "secret-groq-key"
    assert collected["env"].get("SENSENOVA_API_KEY") == "secret-sensenova-key"
    assert "VANI_SYNC_PASSPHRASE" not in collected["env"]
    assert collected["vault"]["college"] == "IIT Patna"
    assert {"phrase": "morning", "expansion": "open youtube"} in collected["aliases"]
    # push to folder and pull into a changed PC
    folder = iso / "sync-folder"
    p = sync.sync_to_folder(folder, "pass-1234")
    assert p.is_file() and (folder / "deep-sync-latest.dsync").is_file()
    blob = p.read_bytes()
    # change local vault / shortcuts / env, then pull with merge
    v.remember("city", "Patna")
    v.forget("college")
    dashboard.forget_alias("morning")
    import os
    os.environ["GROQ_API_KEY"] = "other-key"
    res = sync.pull_from_folder(folder, "pass-1234")
    assert res["env"] >= 1 and res["vault"] >= 1 and res["aliases"] == 1
    assert vault.default_vault().get("college") and vault.default_vault().get("college")[1] == "IIT Patna"
    assert vault.default_vault().get("city") is not None  # merge keeps local extras
    assert any(a["phrase"] == "morning" for a in dashboard.list_aliases())
    assert os.environ["GROQ_API_KEY"] == "secret-groq-key"
    # encrypted at rest: the bundle file never holds the plaintext vault fact or API key
    assert b"IIT Patna" not in blob and b"secret-groq-key" not in blob
    with pytest.raises(ValueError):
        sync.pull_from_folder(folder, "nope-nope")
    with pytest.raises(FileNotFoundError):
        sync.pull_from_folder(iso / "no-such-dir", "pass-1234")
    # non-merge import replaces shortcuts
    dashboard.learn_alias("late", "open github")
    sync.apply_bundle(payload, merge=False)
    assert not any(a["phrase"] == "late" for a in dashboard.list_aliases())
    # old bundles prune (keep at most 6)
    for _ in range(8):
        sync.sync_to_folder(folder, "pass-1234")
    assert len(list(folder.glob("deep-sync-*.dsync"))) <= 7


def test_sync_auto_start_commands_and_feature_gate(iso, monkeypatch):
    import os
    # feature off by default
    assert "off" in sync.run("status").lower()
    with pytest.raises(RuntimeError, match="off"):
        sync.export_bundle("pass-1234")
    monkeypatch.setenv("VANI_SYNC", "true")
    folder = iso / "auto-sync"
    monkeypatch.setenv("VANI_SYNC_DIR", str(folder))
    monkeypatch.setenv("VANI_SYNC_PASSPHRASE", "sync-pass")
    monkeypatch.setenv("VANI_PROVIDER", "cerebras")
    assert "ON" in sync.run("status")
    sync.auto_start()  # first run writes the bundle
    assert (folder / "deep-sync-latest.dsync").is_file()
    # change local setting; auto_start pulls the saved bundle (no new remote -> restores)
    os.environ["VANI_PROVIDER"] = "groq"
    sync.auto_start()
    assert os.environ["VANI_PROVIDER"] == "cerebras"
    # commands: export/import with explicit folder + passphrase
    v = vault.default_vault(); v.remember("phone", "+91 90000 00000")
    folder2 = iso / "cmd-sync"
    out = quick.run(quick.parse(f"export encrypted sync to {folder2} with passphrase my pass"), None)
    assert "Encrypted sync bundle written" in out and (folder2 / "deep-sync-latest.dsync").is_file()
    v.forget("phone")
    monkeypatch.delenv("VANI_SYNC_PASSPHRASE")
    out = quick.run(quick.parse(f"import encrypted sync from {folder2} with passphrase my pass"), None)
    assert "Imported encrypted sync" in out and vault.default_vault().get("phone")[1] == "+91 90000 00000"
    os.environ["VANI_SYNC_PASSPHRASE"] = "bad-pass"
    out = quick.run(quick.parse(f"import encrypted sync from {folder2}"), None)
    assert "Wrong passphrase" in out
    # no folder/passphrase guidance
    monkeypatch.delenv("VANI_SYNC_DIR", raising=False)
    monkeypatch.delenv("VANI_SYNC_PASSPHRASE", raising=False)
    assert "Tell me the sync folder" in sync.run("push")
    assert "Set VANI_SYNC_PASSPHRASE" in sync.run("pull", str(folder2))


# ---------------- phone companion ----------------
def test_phone_server_api_pwa_approvals_and_notify(iso, monkeypatch):
    phone.stop()
    state = {"tasks": [{"id": 1, "command": "open youtube", "status": "running"}], "coding": {"phase": 2}}
    seen = []
    info = phone.start(host="127.0.0.1", port=0, state=lambda: state,
                       on_command=lambda text: (seen.append(text), f"Queued: {text}")[1])
    base, tok = f"http://127.0.0.1:{info['port']}", info["token"]
    try:
        assert info["port"] > 0 and len(tok) >= 16 and phone.running()
        # open page + PWA assets need no token (no data inside); APIs require the token
        st, html = _http(base, "/")
        assert st == 200 and 'rel="manifest"' in html and "Deep Phone" in html and "/api/state" in html
        assert "<input id=\"cmd\"" in html or "id=\"cmd\"" in html
        assert _http(base, "/manifest.webmanifest")[0] == 200 and "standalone" in _http(base, "/manifest.webmanifest")[1]
        assert "skipWaiting" in _http(base, "/sw.js")[1] and _http(base, "/icon.svg")[1].startswith("<svg")
        assert _http(base, "/api/state", token="wrong")[0] == 401
        assert _http(base, "/api/state")[0] == 401
        st, raw = _http(base, "/api/state", token=tok)
        assert st == 200
        data = json.loads(raw)
        assert data["tasks"][0]["command"] == "open youtube" and data["paused"] is False and data["approvals"] == []
        assert data["coding"]["phase"] == 2 and isinstance(data["notifications"], list)
        assert phone.clients_recent() is True
        # command endpoint queues and returns reply
        st, raw = _http(base, "/api/command", "POST", {"text": "open github and search pytest"}, tok)
        assert st == 200 and json.loads(raw)["reply"].startswith("Queued:") and seen == ["open github and search pytest"]
        assert _http(base, "/api/command", "POST", {"text": ""}, tok)[0] == 400
        # report endpoint works
        st, raw = _http(base, "/api/report", token=tok)
        assert st == 200 and "Deep session report" in json.loads(raw)["report"]
        # pause / resume through phone
        assert json.loads(_http(base, "/api/pause", "POST", {"paused": True}, tok)[1])["paused"] is True and trust.paused()
        assert json.loads(_http(base, "/api/state", token=tok)[1])["paused"] is True
        assert json.loads(_http(base, "/api/pause", "POST", {"paused": False}, tok)[1])["paused"] is False
        # remote approvals: off by default even with a recently polled phone
        pending = phone.begin_approval("Delete 3 files?")
        assert pending is None
        monkeypatch.setenv("VANI_REMOTE_APPROVALS", "true")
        pending = phone.begin_approval("Delete 3 files?")
        assert pending is not None and phone.pending_approvals()[0]["question"] == "Delete 3 files?"
        assert json.loads(_http(base, "/api/state", token=tok)[1])["approvals"][0]["id"] == pending.id
        assert pending.wait(0.01) is None
        assert _http(base, "/api/approve", "POST", {"id": pending.id, "allow": True}, tok)[0] == 200
        assert pending.wait(1) is True
        assert phone.pending_approvals() == []
        phone.end_approval(pending)
        assert _http(base, "/api/approve", "POST", {"id": "nope", "allow": True}, tok)[0] == 404
        # approve deny path
        p2 = phone.begin_approval("Send email?")
        assert _http(base, "/api/approve", "POST", {"id": p2.id, "allow": False}, tok)[0] == 200
        assert p2.wait(1) is False
        # notifications are queued for the phone and Telegram push is used when configured
        monkeypatch.delenv("VANI_REMOTE_APPROVALS")
        os.environ.pop("VANI_REMOTE_APPROVALS", None)
        phone.notify("Deep finished", "Task opened YouTube")
        assert phone.recent_notes()[-1]["text"] == "Task opened YouTube"
        posts = []
        monkeypatch.setenv("VANI_TELEGRAM_TOKEN", "123:abc")
        monkeypatch.setenv("VANI_TELEGRAM_CHAT", "999")
        import requests
        monkeypatch.setattr(requests, "post", lambda url, json=None, timeout=None: posts.append((url, json)))
        phone.notify("Routine", "Morning routine finished")
        for _ in range(50):
            if posts:
                break
            time.sleep(0.02)
        assert posts and "123:abc/sendMessage" in posts[0][0] and posts[0][1]["chat_id"] == "999"
        # feature switch off: no note recorded
        monkeypatch.setenv("VANI_NOTIFY", "false")
        before = len(phone.recent_notes())
        phone.notify("Off", "not recorded")
        assert len(phone.recent_notes()) == before
        # status + commands
        monkeypatch.delenv("VANI_NOTIFY")
        assert "Phone Companion is on" in phone.status_text()
        link = quick.run(quick.parse("phone link"), None)
        assert "http://" in link and "token=" in link
        assert "Phone Companion is on" in quick.run(quick.parse("phone status"), None)
        monkeypatch.setenv("VANI_PHONE", "false")
        assert "off" in phone.status_text().lower() and "off" in quick.run(quick.parse("phone link"), None).lower()
        assert phone.url() .startswith("http://127.0.0.1:")
    finally:
        phone._STATE["pending"].clear()
        os.environ.pop("VANI_PHONE", None)
        phone.stop()
    assert not phone.running() and phone.url() == ""
    assert "not running" in phone.status_text().lower() or "off" in phone.status_text().lower()


def test_phone_token_file_and_worker_helpers(iso, monkeypatch):
    phone.TOKEN_FILE.write_text("fixed-phone-token", encoding="utf-8")
    phone._STATE["token"] = ""
    monkeypatch.delenv("VANI_PHONE_TOKEN", raising=False)
    assert phone.token() == "fixed-phone-token"
    monkeypatch.setenv("VANI_PHONE_TOKEN", "env-token")
    assert phone.token() == "env-token"
    # Worker helpers without running the whole app
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w.jobs = queue.Queue()
    w.bridge = Mock()
    w._tasks_lock = threading.Lock()
    w.tasks = {1: {"command": "open youtube", "status": "running"}}
    w.cfg = SimpleNamespace(provider="opencode", model="deepseek-v4.1-flash")
    w.busy = threading.Event()
    reply = w._phone_command("open github")
    assert "Queued" in reply and w.jobs.get_nowait() == ("text", "open github")
    assert "Nothing" in w._phone_command("   ")
    st = w._phone_state()
    assert st["tasks"] == [{"id": 1, "command": "open youtube", "status": "running"}]
    assert st["provider"] == "opencode" and st["model"] == "deepseek-v4.1-flash" and st["features_total"] == len(features.FEATURES)
    assert w._phone_command("x") and w.jobs.qsize() == 1


# ---------------- live dashboard ----------------
def test_live_dashboard_snapshot_report_and_server(iso, monkeypatch):
    live.stop()
    # seed tasks, vault, aliases, provider health and a cost file for today
    dashboard.record_task("open youtube", 1.5, "Opened youtube.com in Chrome", source="local")
    dashboard.record_task("organize my downloads", 22.0, "I couldn't find the folder", source="agent")
    vault.default_vault().remember("city", "Patna")
    # cost csv
    cost_file = iso / "cost.csv"
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cost_file.write_text("time,model,audio_in,text_in,audio_out,text_out,usd\n"
                         f"{now},deepseek-v4.1-flash,0,1000,0,500,0.010000\n"
                         f"{now},llama-3.3-70b-versatile,0,2000,0,300,0.020000\n", encoding="utf-8")
    monkeypatch.setattr(usage, "LOG", cost_file)
    from vani import router
    router.record("deepseek-v4.1-flash", True, 120.0)
    router.record("llama-3.3-70b-versatile", False, 80.0, "Error code: 402")
    trust.audit("navigate", "youtube.com", "target", True)
    from vani import health
    monkeypatch.setattr(health, "BENCH_FILE", iso / "benchmark.json")
    health.run_benchmark()
    snap = live.snapshot()
    assert snap["version"] == __import__("vani").__version__
    assert snap["stats"]["total"] == 2 and len(snap["tasks"]) == 2
    assert snap["cost"]["today"] >= 0.03 and abs(snap["cost"]["by_model"]["llama-3.3-70b-versatile"]["usd"] - 0.02) < 1e-6
    assert snap["cost"]["by_model"]["deepseek-v4.1-flash"]["calls"] == 1
    models = {p["model"]: p for p in snap["providers"]}
    assert models["deepseek-v4.1-flash"]["ok"] == 1 and models["llama-3.3-70b-versatile"]["fail"] == 1
    assert snap["benchmark"]["passed"] == 10 and snap["benchmark_history"]
    assert snap["learned"]["shortcuts"] == 0
    assert snap["features"]["total"] == len(features.FEATURES) and "auto_write" in snap["features"]["disabled"]
    assert snap["trust"]["audit"] and snap["trust"]["paused"] is False
    assert snap["second_brain"] is not None
    # search filter
    only = live.snapshot("downloads")
    assert len(only["tasks"]) == 1 and only["tasks"][0]["command"] == "organize my downloads"
    assert live.snapshot("zzz-nothing")["tasks"] == []
    # report markdown + saved file
    rep_paths = list(iso.joinpath("reports").glob("session-*.md")) if iso.joinpath("reports").exists() else []
    md = live.session_report_md(save=True)
    assert "## Tasks" in md and "## Cost" in md and "## Providers" in md and "## Benchmark" in md and "## Features" in md
    assert "deepseek-v4.1-flash" in md and "Saved to" in md
    assert list((iso / "reports").glob("session-*.md"))
    # HTTP server
    info = live.start(port=0)
    base = info["url"]
    try:
        assert live.running() and base.startswith("http://127.0.0.1:")
        html = urllib.request.urlopen(base, timeout=5).read().decode()
        assert "Deep — Live Dashboard" in html and "/api/dashboard" in html and "Live Dashboard" in html
        data = json.loads(urllib.request.urlopen(base + "api/dashboard", timeout=5).read())
        assert len(data["tasks"]) == 2 and data["features"]["total"] == len(features.FEATURES)
        q = json.loads(urllib.request.urlopen(base + "api/dashboard?q=youtube", timeout=5).read())
        assert len(q["tasks"]) == 1
        h = json.loads(urllib.request.urlopen(base + "api/health", timeout=5).read())
        assert h["ok"] and h["version"] == __import__("vani").__version__
        rep = json.loads(urllib.request.urlopen(base + "api/report", timeout=5).read())
        assert "Deep session report" in rep["report"]
        assert _http(base, "/nope")[0] == 404
    finally:
        live.stop()
    assert not live.running() and live.url() == ""
    # commands + feature gate
    out = quick.run(quick.parse("live dashboard status"), None)
    assert "not running" in out.lower() or "http://" in out.lower()
    monkeypatch.setenv("VANI_LIVE_DASHBOARD", "false")
    assert "off" in quick.run(quick.parse("live dashboard status"), None).lower()
    assert live.ingest_task("open youtube", "done") is False


def test_live_ingest_auto_into_second_brain_and_worker_finished(iso, monkeypatch):
    from vani import app as app_mod
    worker = app_mod.Worker.__new__(app_mod.Worker)
    worker.bridge = Mock()
    worker.talk = None
    worker.speak = False
    worker._last_answer = ""
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    phone.NOTES.clear()
    worker._finished(1, "Opened YouTube in Chrome.", time.time() - 0.2, command="open youtube", source="local")
    rows = dashboard.recent_tasks(5)
    assert len(rows) == 1 and rows[0]["command"] == "open youtube" and "YouTube" in rows[0]["answer"]
    res = second_brain.search("opened youtube chrome")
    assert res and any("open youtube" in (r.get("title") or "").lower() for r in res)
    # quick local job (<15 s) does not push a phone notification
    assert phone.recent_notes() == []
    # long task triggers a push notification and the note contains command + answer
    worker._finished(2, "Finished analyzing the big report.", time.time() - 31, command="analyze my report", source="agent")
    notes = phone.recent_notes()
    assert notes and notes[-1]["title"] == "Deep finished" and "analyze my report" in notes[-1]["text"]
    # routine command is notified even when fast
    worker._routine_cmds = {"open my college portal"}
    worker._finished(3, "Portal opened.", time.time() - 1, command="open my college portal", source="local")
    assert "open my college portal" in phone.recent_notes()[-1]["text"]
    assert "open my college portal" not in worker._routine_cmds
    # feature off -> nothing ingested
    monkeypatch.setenv("VANI_LIVE_DASHBOARD", "false")
    assert live.ingest_task("zzz unique command", "zzz unique answer") is False
    assert not second_brain.search("zzz unique")
