"""0.12.0 foundations: feature switches, Settings Features UI, i18n, migrations, licence, updater, doctor, benchmark, onboarding."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

import pytest

from vani import features, i18n, license as lic, migrations, updater

PREFIXES = ("VANI_", "OPENAI_", "GEMINI_", "OPENCODE_", "SENSENOVA_", "CEREBRAS_", "GROQ_", "NVIDIA_", "NEMOTRON_",
            "OPENROUTER_")


# ---------------- features ----------------
def test_feature_registry_and_toggles():
    ids = [f.id for f in features.FEATURES]
    assert len(ids) == len(set(ids)) == len(features.FEATURES)
    for need in ("coding_companion", "screen_watch", "auto_write", "auto_continue", "live_preview", "project_brain",
                 "screen_vision", "phone_companion", "remote_approvals", "push_notifications", "encrypted_sync",
                 "documents", "profile_autofill", "job_tracker", "trust_center", "doctor", "circuit_breaker",
                 "smart_router", "benchmark", "live_dashboard", "meeting2", "system_audio", "diarization",
                 "mock_interview", "desktop_recording", "event_triggers", "workspaces", "auto_update", "onboarding",
                 "licensing", "i18n", "plugin_sandbox"):
        assert need in ids
    assert features.on("coding_companion", env={}) is True
    for off_default in ("auto_write", "auto_continue", "system_audio", "encrypted_sync", "remote_approvals", "plugin_sandbox"):
        assert features.on(off_default, env={}) is False, off_default
    assert features.on("auto_continue", env={"VANI_AUTO_CONTINUE": "true"}) is True
    assert features.on("screen_vision", env={"VANI_VISION": "0"}) is False
    assert features.on("live_dashboard", env={"VANI_LIVE_DASHBOARD": "off"}) is False
    assert features.on("plugin_sandbox", env={"VANI_PLUGIN_SANDBOX": "yes"}) is True
    groups = features.groups()
    assert [g for g, _ in groups][0] == "Coding Companion & Project Brain"
    assert sum(len(items) for _, items in groups) == len(features.FEATURES)
    snap = features.snapshot()
    assert snap["trust_center"] is True and len(snap) == len(features.FEATURES)
    with pytest.raises(KeyError):
        features.on("no_such_feature", env={})


def test_features_setting_save_and_settings_dialog(env_sandbox, monkeypatch):
    from PySide6.QtWidgets import QApplication, QCheckBox
    from vani import config, settings, trust
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "_set_startup", Mock())
    env_sandbox.joinpath(".env").write_text("CEREBRAS_API_KEY=old-key\n", encoding="utf-8")
    import os
    os.environ["CEREBRAS_API_KEY"] = "old-key"
    os.environ["VANI_PROVIDER"] = "cerebras"
    dlg = settings.SettingsDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert len(dlg.feature_checks) == len(features.FEATURES)
    assert set(dlg.feature_checks) == {f.id for f in features.FEATURES}
    assert all(isinstance(cb, QCheckBox) for cb in dlg.feature_checks.values())
    # defaults reflected in UI
    assert dlg.feature_checks["coding_companion"].isChecked() is True
    assert dlg.feature_checks["auto_write"].isChecked() is False
    assert dlg.feature_checks["plugin_sandbox"].isChecked() is False
    assert dlg.feature_checks["event_triggers"].isChecked() is True
    assert dlg.pause_check.isChecked() is False
    # every feature has help text tooltip
    assert dlg.feature_checks["circuit_breaker"].toolTip()
    # toggle several and save
    dlg.feature_checks["auto_write"].setChecked(True)
    dlg.feature_checks["auto_continue"].setChecked(True)
    dlg.feature_checks["screen_vision"].setChecked(False)
    dlg.feature_checks["plugin_sandbox"].setChecked(True)
    dlg.pause_check.setChecked(True)
    dlg.save()
    env_text = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_AUTO_WRITE=true" in env_text and "VANI_AUTO_CONTINUE=true" in env_text
    assert "VANI_VISION=false" in env_text and "VANI_PLUGIN_SANDBOX=true" in env_text
    assert features.on("auto_write") is True and features.on("screen_vision") is False
    assert trust.paused() is True
    # pause + feature toggles survive a fresh dialog; unpause & toggle back
    dlg.close()
    dlg2 = settings.SettingsDialog()
    dlg2.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg2.show()
    app.processEvents()
    assert dlg2.feature_checks["auto_write"].isChecked() is True
    assert dlg2.feature_checks["screen_vision"].isChecked() is False
    assert dlg2.pause_check.isChecked() is True
    dlg2.pause_check.setChecked(False)
    dlg2.save()
    assert trust.paused() is False
    assert "CEREBRAS_API_KEY=old-key" in (env_sandbox / ".env").read_text(encoding="utf-8")  # key untouched
    dlg2.close()


def test_feature_commands_and_pause(env_sandbox, monkeypatch):
    from vani import commands, quick, trust
    plan = quick.parse("turn off auto continue")
    assert plan == ("features", ("set", "auto_continue", False))
    out = commands.run(plan, None)
    assert "Auto-continue" in out and "OFF" in out
    assert features.on("auto_continue") is False
    assert features.on("coding_companion") is True
    out = quick.run(quick.parse("turn on plugin sandbox"), None)
    assert "ON" in out and features.on("plugin_sandbox") is True
    out = quick.run(quick.parse("turn off screen vision"), None)
    assert features.on("screen_vision") is False
    listing = quick.run(quick.parse("list features"), None)
    assert "Coding Companion & Project Brain" in listing and "Plugin sandbox" in listing
    # while paused, quick local pause/resume still works
    out = quick.run(quick.parse("pause deep"), None)
    assert trust.paused() is True and "Paused" in out
    out = quick.run(quick.parse("resume deep"), None)
    assert trust.paused() is False and "Resumed" in out


# ---------------- i18n ----------------
def test_i18n_translations_and_group_labels(monkeypatch):
    assert i18n.t("save", "en").startswith("Save and restart")
    assert "सेव" in i18n.t("save", "hi")
    assert "restart" in i18n.t("save", "hinglish").lower()
    assert i18n.t("features_title", "hindi") == i18n.t("features_title", "hi")
    assert i18n.group_label("Screen Vision & OCR", "hi") == "स्क्रीन विज़न और OCR"
    assert i18n.group_label("Screen Vision & OCR", "en") == "Screen Vision & OCR"
    # feature off -> English regardless
    monkeypatch.setenv("VANI_I18N", "false")
    assert i18n.t("save", "hi").startswith("Save and restart")
    monkeypatch.setenv("VANI_I18N", "true")
    assert i18n.norm_lang("हिंदी") == "hi" and i18n.norm_lang("bogus") == "en"
    # Settings labels follow VANI_UI_LANG when feature on
    from PySide6.QtWidgets import QApplication
    from vani import settings
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("VANI_UI_LANG", "hi")
    try:
        dlg = settings.SettingsDialog()
        assert "सेटिंग्स" in dlg.windowTitle()
        dlg.close()
    finally:
        monkeypatch.delenv("VANI_UI_LANG", raising=False)


# ---------------- migrations ----------------
def test_migrations_versioned_and_idempotent(env_sandbox, monkeypatch):
    state = env_sandbox / "migrations.json"
    calls = []
    items = [("1.0.0", "create things", lambda: calls.append("a")),
             ("1.1.0", "add more", lambda: calls.append("b"))]
    now = migrations.run(items, state_file=state)
    assert len(now) == 2 and calls == ["a", "b"]
    assert migrations.run(items, state_file=state) == [] and calls == ["a", "b"]
    st = migrations.load_state(state)
    assert [x["name"] for x in st["applied"]] == ["create things", "add more"] and st["version"] == "1.1.0"
    assert "2 migration" in migrations.status_text(state)
    # a failing migration does not crash and is retried next time
    bad = [("1.2.0", "boom", lambda: (_ for _ in ()).throw(RuntimeError("x")))]
    assert migrations.run(bad, state_file=state) == []
    assert len(migrations.load_state(state)["applied"]) == 2
    # default chain runs on isolated data dir and creates the new folders
    import os
    monkeypatch.setenv("VANI_DATA_DIR", str(env_sandbox / "data2"))
    from vani import second_brain, project_brain, career
    monkeypatch.setattr(second_brain, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(project_brain, "DB", env_sandbox / "pb.db")
    monkeypatch.setattr(career, "DB", env_sandbox / "jobs.db")
    s2 = env_sandbox / "migrations2.json"
    applied = migrations.run(state_file=s2)
    assert len(applied) == len(migrations.DEFAULT_MIGRATIONS)
    for sub in ("coding", "documents", "career", "recordings", "reports"):
        assert (env_sandbox / "data2" / sub).is_dir()
    assert migrations.run(state_file=s2) == []


# ---------------- licence ----------------
def test_licence_issue_verify_activate_and_tamper(env_sandbox, monkeypatch):
    monkeypatch.setattr(lic, "FILE", env_sandbox / "license.json")
    monkeypatch.setattr(lic, "SIGN_KEY_FILE", env_sandbox / "signing.key")
    monkeypatch.setattr(lic, "SIGN_PUB_FILE", env_sandbox / "signing.pub")
    st = lic.status()
    assert st["valid"] is False and st["tier"] == "free"
    key = lic.issue("asha@example.com", "pro", days=30)
    assert key.startswith("DEEP-") and "." in key
    payload = lic.verify(key)
    assert payload["email"] == "asha@example.com" and payload["tier"] == "pro" and payload["expires"]
    # activation persists; status reads it back
    assert "Licence activated" in lic.run("activate", key)
    st = lic.status()
    assert st["valid"] is True and st["tier"] == "pro" and st["email"] == "asha@example.com"
    assert lic.is_pro() is True
    # tampering is rejected
    body, sig = key[5:].rsplit(".", 1)
    other = lic.issue("other@example.com", "pro", days=30)
    mixed = "DEEP-" + body + "." + other[5:].rsplit(".", 1)[1]
    with pytest.raises(ValueError):
        lic.verify(mixed)
    with pytest.raises(ValueError):
        lic.verify(key, public_key_hex="00" * 32)
    # expired licence
    expired_payload = {"email": "old@example.com", "tier": "pro", "issued": "2020-01-01", "expires": "2020-02-01"}
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = lic._local_private()
    b = json.dumps(expired_payload, separators=(",", ":"), sort_keys=True).encode()
    s = Ed25519PrivateKey.from_private_bytes(raw).sign(b)
    expired = "DEEP-" + lic._b64e(b) + "." + lic._b64e(s)
    with pytest.raises(ValueError, match="expired"):
        lic.verify(expired)
    assert lic.run("deactivate").startswith("Licence deactivated")
    assert lic.status()["valid"] is False
    # licence switch off
    monkeypatch.setenv("VANI_LICENSE", "false")
    assert lic.status()["valid"] is False and "off" in lic.run("status").lower()


# ---------------- updater ----------------
class _Feed(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/feed.json"):
            body = json.dumps({"version": "9.9.9", "url": f"http://127.0.0.1:{self.server.server_port}/setup.bin",
                               "notes": "Big release"}).encode()
            ctype = "application/json"
        elif self.path.startswith("/gh.json"):
            body = json.dumps({"tag_name": "v9.8.0", "html_url": "https://example.com/rel",
                               "body": "notes", "assets": [{"browser_download_url": "https://example.com/a.exe"}]}).encode()
            ctype = "application/json"
        elif self.path.startswith("/same.json"):
            body = json.dumps({"version": updater.current_version(), "url": ""}).encode()
            ctype = "application/json"
        elif self.path == "/setup.bin":
            body = b"INSTALLER-BYTES" * 10
            ctype = "application/octet-stream"
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def feed():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Feed)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_updater_versions_check_and_download(env_sandbox, monkeypatch, feed):
    assert updater.parse_version("v1.2.10") == (1, 2, 10)
    assert updater.is_newer("0.13.0", "0.12.0") is True
    assert updater.is_newer("0.12.0", "0.12.0") is False
    assert updater.is_newer("0.9.9", "0.12.0") is False
    res = updater.check(feed + "/feed.json")
    assert res["ok"] and res["newer"] and res["version"] == "9.9.9" and res["notes"] == "Big release"
    assert "Update available" in updater.check_text(res)
    res_gh = updater.check(feed + "/gh.json")
    assert res_gh["ok"] and res_gh["version"] == "9.8.0" and res_gh["url"] == "https://example.com/rel"
    assert res_gh["assets"] == ["https://example.com/a.exe"]
    res_same = updater.check(feed + "/same.json")
    assert res_same["ok"] and res_same["newer"] is False and "up to date" in updater.check_text(res_same)
    # errors are honest, not crashes
    assert updater.check("http://127.0.0.1:1/nope", timeout=1)["ok"] is False
    assert updater.check("")["ok"] is False  # VANI_UPDATE_URL unset
    # download saves the installer locally
    out = env_sandbox / "dl" / "DeepSetup.exe"
    got = updater.download(feed + "/setup.bin", out)
    assert got == out and out.read_bytes().startswith(b"INSTALLER-BYTES")
    # on-demand command uses feature switch and URL env
    monkeypatch.setenv("VANI_UPDATE_URL", feed + "/feed.json")
    msg = updater.run("check")
    assert "Update available" in msg and "9.9.9" in msg
    msg = updater.run("download")
    assert "Downloaded" in msg and "I never install silently" in msg
    assert "Enabled" in updater.run("status") or "Current version" in updater.run("status")
    monkeypatch.setenv("VANI_AUTO_UPDATE", "false")
    assert "off" in updater.run("status").lower()


# ---------------- doctor + benchmark ----------------
def test_doctor_and_benchmark(env_sandbox, monkeypatch):
    from vani import health, second_brain, project_brain
    monkeypatch.setattr(health, "BENCH_FILE", env_sandbox / "benchmark.json")
    monkeypatch.setattr(second_brain, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(project_brain, "DB", env_sandbox / "pb.db")
    checks = health.run_checks(live=False)
    names = {c["name"] for c in checks}
    assert {"Python", "Required modules", "AI keys", "Chrome Bridge", "Microphone", "Disk space", "Data folder",
            "Vault", "Windows OCR", "Plugins", "Features"} <= names
    assert next(c for c in checks if c["name"] == "Python")["status"] == "ok"
    assert next(c for c in checks if c["name"] == "Required modules")["status"] == "ok"
    assert next(c for c in checks if c["name"] == "AI keys")["status"] == "fail"  # no keys in clean env
    assert next(c for c in checks if c["name"] == "Camera")["status"] == "skip"  # never opens camera unless live
    assert all(c["status"] in ("ok", "warn", "fail", "skip") for c in checks)
    txt = health.doctor_text()
    assert txt.startswith("Deep Doctor") and "Summary:" in txt and "checks" in txt
    # doctor command through commands parser (2-tuple data)
    from vani import commands, quick
    plan = quick.parse("deep doctor")
    assert plan == ("health", ("doctor", None))
    out = commands.run(plan, None)
    assert out.startswith("Deep Doctor")
    # benchmark
    assert health.benchmark_text().startswith("No benchmark run yet")
    res = health.run_benchmark()
    assert res["passed"] == res["total"] == 10 and res["ms"] >= 0
    assert all(c["ok"] for c in res["checks"])
    hist = health._bench_load()["history"]
    assert len(hist) == 1
    res2 = health.run_benchmark()
    assert len(health._bench_load()["history"]) == 2
    txt = health.benchmark_text()
    assert "10/10 passed" in txt and "Previous:" in txt and "PASS command routing" in txt
    assert "10/10 passed" in quick.run(quick.parse("run benchmark"), None)
    monkeypatch.setenv("VANI_BENCHMARK", "false")
    assert "off" in health.run("benchmark").lower()


# ---------------- onboarding ----------------
def test_onboarding_wizard(env_sandbox, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vani import config, onboarding, settings
    import os
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(onboarding, "_probe_bridge", lambda port=47821: (True, "Bridge OK"))
    monkeypatch.setattr(onboarding, "_record_mic", lambda seconds=1.5: (True, "Mic heard you"))
    # new PC with no keys: onboarding needed
    assert onboarding.needs_onboarding(config.load_config()) is True
    os.environ["VANI_ONBOARDING_FORCE"] = "1"
    os.environ["GROQ_API_KEY"] = "g-key"
    assert onboarding.needs_onboarding(config.load_config()) is True
    # switch off disables the wizard
    monkeypatch.setenv("VANI_ONBOARDING", "false")
    assert onboarding.needs_onboarding(config.load_config()) is False
    monkeypatch.setenv("VANI_ONBOARDING", "true")
    dlg = onboarding.OnboardingDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.stack.count() == 4 and len(dlg.keys) == 16
    assert dlg.provider.findData("cerebras") >= 0 and dlg.provider.findData("nvidia") >= 0
    assert "sensenova" in dlg.keys
    dlg.keys["cerebras"].setText("cb-key")
    dlg.provider.setCurrentIndex(dlg.provider.findData("cerebras"))
    dlg._next()
    assert dlg.stack.currentIndex() == 1
    dlg._next()
    dlg._check_bridge()
    assert dlg.bridge_ok is True and "Bridge OK" in dlg.bridge_status.text()
    dlg._next()
    dlg._check_mic()
    assert dlg.mic_ok is True and "Mic heard you" in dlg.mic_status.text()
    assert dlg.next_btn.text() == "Start Deep"
    dlg.save()
    assert os.environ["CEREBRAS_API_KEY"] == "cb-key"
    assert os.environ["VANI_PROVIDER"] == "cerebras"
    assert onboarding.is_onboarded() is True
    assert onboarding.needs_onboarding(config.load_config()) is False
    assert "VANI_ONBOARDED=true" in (env_sandbox / ".env").read_text(encoding="utf-8")
    dlg.close()
    # back navigation
    dlg2 = onboarding.OnboardingDialog()
    dlg2._next(); dlg2._next(); dlg2._back()
    assert dlg2.stack.currentIndex() == 1
    dlg2.close()
