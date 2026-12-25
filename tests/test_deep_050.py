# -*- coding: utf-8 -*-
"""0.48.0 — Deep Phone Edge Offline Agent + Phone-native AI Brain settings/team UI + auto offline fallback;
APK 0.37.0/24 (517,419 bytes), portal-v29."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from vani import brain, phone


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(brain, "FILE", tmp_path / "brain_settings.json")
    for k in ("OPENCODE_API_KEY", "GROQ_API_KEY", "VANI_AI_ROUTER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    (tmp_path / "files").mkdir()
    yield tmp_path


def _http(base, path, method="GET", data=None, token=None, timeout=15):
    body = json.dumps(data).encode() if data is not None else None
    hdr = {"Content-Type": "application/json"}
    if token:
        hdr["X-Deep-Token"] = token
    req = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except Exception:
            return e.code, {}


def test_phone_brain_endpoints_status_save_test_run_and_auth(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENCODE_API_KEY", "oc-test")
    monkeypatch.setenv("OPENCODE_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("GROQ_API_KEY", "groq-test")
    monkeypatch.setenv("GROQ_MODEL", "openai/gpt-oss-120b")
    phone.stop(); phone._STATE["token"] = ""
    info = phone.start(host="127.0.0.1", port=0, state=lambda: {"tasks": []}, on_command=lambda t: "ok")
    base = f"http://127.0.0.1:{info['port']}"; tok = info["token"]
    try:
        st, _ = _http(base, "/api/brain")
        assert st == 401
        st, j = _http(base, "/api/brain", token=tok)
        assert st == 200 and j["ok"] and j["settings"]["mode"] == "auto"
        assert j["strong_available"] is True and j["strong_model"] == "deepseek-v4.1-flash" and j["free_available"] == ["groq"]
        raw = json.dumps(j); assert "oc-test" not in raw and "groq-test" not in raw  # keys never exposed
        st, j = _http(base, "/api/brain", "POST", {"action": "save", "mode": "free", "multi_agent": False, "strong_max_calls": 2,
                                                   "max_subagents": 3, "verifier": False, "offline_url": "http://127.0.0.1:11434/v1",
                                                   "offline_model": "qwen3:4b"}, token=tok)
        assert st == 200 and j["ok"] and j["brain"]["settings"]["mode"] == "free" and j["brain"]["settings"]["multi_agent"] is False
        assert brain.load()["strong_max_calls"] == 2 and brain.load()["max_subagents"] == 3 and brain.load()["verifier"] is False
        st, j = _http(base, "/api/brain", "POST", {"action": "save", "mode": "bogus"}, token=tok)
        assert st == 400 and j["ok"] is False and "mode" in j["error"]
        monkeypatch.setattr(brain, "ping_offline", lambda cfg=None, timeout=2.5: {"ok": True, "models": ["qwen3:4b"], "model_present": True, "message": "Offline reachable"})
        st, j = _http(base, "/api/brain", "POST", {"action": "test_offline"}, token=tok)
        assert st == 200 and j["ok"] and j["test"]["ok"] and "reachable" in j["message"]
        captured = {}
        def fake_team(goal, context=""):
            captured["goal"] = goal; captured["ctx"] = context
            return {"ok": True, "final": "verified final answer", "verification": {"checked": True, "verified": True, "issues": []},
                    "subtasks": [{"title": "A", "ok": True}], "strong_calls": 1, "plan": "Plan P", "trace": []}
        monkeypatch.setattr(brain, "run_team", fake_team)
        st, j = _http(base, "/api/brain", "POST", {"action": "run", "goal": "Compare UPI fraud 2026", "context": "ctx"}, token=tok)
        assert st == 200 and j["ok"] and j["result"]["final"] == "verified final answer" and captured == {"goal": "Compare UPI fraud 2026", "ctx": "ctx"}
        st, j = _http(base, "/api/brain", "POST", {"action": "run", "goal": ""}, token=tok)
        assert st == 400 and j["ok"] is False
        st, j = _http(base, "/api/brain", "POST", {"action": "nope"}, token=tok)
        assert st == 400
    finally:
        phone.stop()


def test_apk_037_offline_agent_pdf_phone_brain_card_and_auto_fallback():
    root = Path("android/app/src/main/java/com/deep/phone")
    agent = (root / "OfflineAgent.java").read_text(encoding="utf-8")
    for marker in ("SPLIT", "Pattern.compile", "OfflineTools.run", "verified", "steps_done", "steps_total", "after"):
        assert marker in agent, marker
    pdf = (root / "OfflinePdf.java").read_text(encoding="utf-8")
    for marker in ("buildPdf", "MediaStore.Downloads", "application/pdf", "Deep-Offline-Report-", "DeepFileSync.saveIndex", "startxref", "%%EOF"):
        assert marker in pdf, marker
    tools = (root / "OfflineTools.java").read_text(encoding="utf-8")
    for marker in ("OfflinePdf.create", "pdf", "report", "search|dhundo|khojo|find", "OfflineStore.K_NOTES", "OfflineStore.K_REMS"):
        assert marker in tools, marker
    act = (root / "OfflineActivity.java").read_text(encoding="utf-8")
    assert "OfflineAgent.run(OfflineActivity.this" in act
    html = (root / "OfflineHtml.java").read_text(encoding="utf-8")
    for marker in ("multi-step (then)", "offline PDF", "search", "open YouTube then note"):
        assert marker in html, marker
    main = (root / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ('getBoolean("auto_offline", true)', "OfflineActivity.class", "openOfflineMode()", "DeepApp.openOfflineMode()"):
        assert marker in main, marker
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ("AI Brain (PC multi-agent)", "phBrMode", "phBrModel", "phBrCap", "phBrMulti", "phBrVerify", "phBrUrl", "phBrOffModel",
                   "phBrSave", "phBrTest", "phBrRun", "phBrGoal", "phBrOut", "phBrainRender", "phBrainAction", "/api/brain"):
        assert marker in page, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.37.0"' in build and 'VERSION_CODE = "24"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.37.0" and str(meta["versionCode"]) == "24"
    assert meta["size"] == apk.stat().st_size == 517419 and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        dex = z.read("classes.dex")
        for needle in (b"OfflineAgent", b"OfflinePdf", b"Deep-Offline-Report-", b"auto_offline", b"search|dhundo|khojo|find"):
            assert needle in dex, needle


def test_version_048_docs_and_markers():
    import vani
    from vani import providers
    assert vani.__version__ == "0.48.0" and providers.VERSION == "0.48.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.48.0"
    assert '#define AppVersion "0.48.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    assert "portal-v29" in live_src and "deep-portal-v29" in live_src
    readme = Path("README.md").read_text(encoding="utf-8")
    for marker in ("0.48.0", "Phone-native AI Brain", "Auto offline fallback", "Offline Agent", "offline PDF"):
        assert marker.lower() in readme.lower(), marker
