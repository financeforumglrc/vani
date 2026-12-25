"""0.22.2 AI mode shortcut: two explicit options in Settings.

Option 1 — free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys.
Option 2 — paid quality: only DeepSeek V4.1 via OpenCode (no fallback).

Covers presets/state/select, portal endpoint + live hot-reload + UI, desktop Settings shortcut and Worker reload.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import Mock

import pytest

from vani import aimode, config, dashboard, live, providers, vault

SECRET_SENSENOVA = "sk-sensenova-aimode-secret-123456"
SECRET_OPENCODE = "sk-opencode-aimode-secret-abcdef"
SECRET_NVIDIA = "sk-nvidia-aimode-secret-7890ab"
SECRET_GROQ = "sk-groq-aimode-secret-cdef01"
SECRET_OPENROUTER = "sk-openrouter-aimode-secret-234567"
SECRET_GEMINI = "sk-gemini-aimode-secret-345678"
ALL_SECRETS = (SECRET_SENSENOVA, SECRET_OPENCODE, SECRET_NVIDIA, SECRET_GROQ, SECRET_OPENROUTER, SECRET_GEMINI)
CHAIN_IDS = ["sensenova", "nvidia", "opencode", "groq", "openrouter", "gemini"]

_QT_APP = None


def _qapp():
    global _QT_APP
    from PySide6.QtWidgets import QApplication
    _QT_APP = QApplication.instance() or QApplication([])
    return _QT_APP


def _seed_free_chain(monkeypatch, root: Path) -> None:
    lines = {
        "VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "true", "VANI_FALLBACK_ORDER": "nvidia,opencode",
        "OPENCODE_MODEL": "deepseek-v4.1-flash", "SENSENOVA_MODEL": "sensenova-6.9-flash",
        "NVIDIA_MODEL": "nvidia/nemotron-3.5-super-vl-120b-a12b", "GROQ_MODEL": "openai/gpt-oss-120b",
        "OPENROUTER_MODEL": "nvidia/nemotron-3.5-super-vl:free", "GEMINI_MODEL": "gemini-3.5-flash-lite",
        "SENSENOVA_API_KEY": SECRET_SENSENOVA, "OPENCODE_API_KEY": SECRET_OPENCODE,
        "NVIDIA_API_KEY": SECRET_NVIDIA, "GROQ_API_KEY": SECRET_GROQ,
        "OPENROUTER_API_KEY": SECRET_OPENROUTER, "GEMINI_API_KEY": SECRET_GEMINI,
    }
    for k, v in lines.items():
        monkeypatch.setenv(k, v)
    (root / ".env").write_text("\n".join(f"{k}={v}" for k, v in lines.items()) + "\n", encoding="utf-8")


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None, reload_ai=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(port, path, method="GET", data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            if "json" in r.headers.get("Content-Type", ""):
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


def _env_lines(path: Path, key: str) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip().startswith(key + "=")]


# ---------------- aimode core ----------------
def test_aimode_two_options_state_select_and_env(env_sandbox, monkeypatch):
    _seed_free_chain(monkeypatch, env_sandbox)
    assert aimode.preset({"VANI_PROVIDER": "opencode", "VANI_FALLBACK": "false",
                          "OPENCODE_MODEL": "deepseek-v4.1-flash"}) == "deepseek"
    assert aimode.preset({"VANI_PROVIDER": "opencode", "VANI_FALLBACK": "false"}) == "deepseek"
    assert aimode.preset({"VANI_PROVIDER": "opencode", "VANI_FALLBACK": "false",
                          "OPENCODE_MODEL": "deepseek-v4-pro"}) == "custom"
    assert aimode.preset({"VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "true",
                          "VANI_FALLBACK_ORDER": "nvidia,opencode"}) == "chain"
    assert aimode.preset({"VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "true",
                          "VANI_FALLBACK_ORDER": "nvidia,opencode,groq"}) == "chain"
    assert aimode.preset({"VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "true",
                          "VANI_FALLBACK_ORDER": "opencode,nvidia"}) == "custom"
    assert aimode.preset({"VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "false",
                          "VANI_FALLBACK_ORDER": "nvidia,opencode"}) == "custom"
    assert aimode.preset({"VANI_PROVIDER": "groq", "VANI_FALLBACK": "true"}) == "custom"
    assert aimode.preset({}) == "custom"
    assert aimode.quality_on({"VANI_PROVIDER": "opencode", "VANI_FALLBACK": "false"}) is True
    assert aimode.quality_on({"VANI_PROVIDER": "sensenova", "VANI_FALLBACK": "true",
                              "VANI_FALLBACK_ORDER": "nvidia,opencode"}) is False

    st = aimode.state()
    assert st["preset"] == "chain" and st["option"] == "chain" and st["quality"] is False
    assert st["label"] == "Option 1 — Free chain" and st["mode"] == "free"
    assert st["provider"] == "sensenova" and st["provider_name"] == "SenseNova (SenseTime)"
    assert st["model"] == "sensenova-6.9-flash" and st["opencode_model"] == "deepseek-v4.1-flash"
    assert st["fallback"] is True and st["fallback_order"] == "nvidia,opencode"
    assert st["chain"] == CHAIN_IDS
    assert st["chain_models"] == ["sensenova-6.9-flash", "nvidia/nemotron-3.5-super-vl-120b-a12b",
                                  "deepseek-v4.1-flash", "openai/gpt-oss-120b",
                                  "nvidia/nemotron-3.5-super-vl:free", "gemini-3.5-flash-lite"]
    assert [o["key"] for o in st["options"]] == ["chain", "deepseek"]
    assert [o["active"] for o in st["options"]] == [True, False]
    assert st["options"][0]["label"] == "Option 1 — Free chain"
    assert st["options"][0]["title"] == "SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys"
    assert st["options"][1]["label"] == "Option 2 — Only DeepSeek V4.1"
    assert st["options"][1]["title"] == "Only DeepSeek V4.1 via OpenCode (paid quality, no fallback)"
    assert "backup" not in st and not (env_sandbox / "quality_mode.json").exists()
    for secret in ALL_SECRETS:
        assert secret not in json.dumps(st)

    # Option 2: only DeepSeek V4.1 (OpenCode), no fallback
    res = aimode.select("deepseek")
    assert res["ok"] and res["option"] == "deepseek" and res["preset"] == "deepseek" and res["quality"] is True
    assert res["changed"] and sorted(res["saved"]) == ["VANI_FALLBACK", "VANI_PROVIDER"]
    assert res["message"].startswith("Option 2 — Only DeepSeek V4.1 ON")
    assert "no free fallback chain" in res["message"] and "deepseek-v4.1-flash" in res["message"]
    st = aimode.state()
    assert st["preset"] == "deepseek" and st["quality"] is True and st["label"] == "Option 2 — Only DeepSeek V4.1"
    assert st["provider"] == "opencode" and st["chain"] == ["opencode"] and st["fallback"] is False
    assert st["model"] == st["opencode_model"] == "deepseek-v4.1-flash"
    assert [o["active"] for o in st["options"]] == [False, True]
    env = env_sandbox / ".env"
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=opencode"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=false"]
    assert _env_lines(env, "OPENCODE_MODEL") == ["OPENCODE_MODEL=deepseek-v4.1-flash"]
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]
    cfg = config.load_config()
    assert cfg.provider == "opencode" and cfg.model == "deepseek-v4.1-flash"
    assert cfg.api_key == SECRET_OPENCODE and cfg.fallbacks == [] and cfg.backup is None and cfg.smart is None
    again = aimode.select("deepseek")
    assert again["saved"] == [] and again["changed"] is False and "already active" in again["message"]

    # a leftover V4 Pro selection is switched back to DeepSeek V4.1 by Option 2
    config.save_setting("OPENCODE_MODEL", "deepseek-v4-pro")
    assert aimode.preset() == "custom"
    res = aimode.select("deepseek")
    assert res["saved"] == ["OPENCODE_MODEL"] and "Option 2 — Only DeepSeek V4.1 ON" in res["message"]
    assert aimode.preset() == "deepseek" and aimode.state()["model"] == "deepseek-v4.1-flash"

    # Option 1: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys
    res = aimode.select("chain")
    assert res["ok"] and res["option"] == "chain" and res["preset"] == "chain" and res["quality"] is False
    assert sorted(res["saved"]) == ["VANI_FALLBACK", "VANI_PROVIDER"]
    assert res["message"].startswith("Option 1 — Free chain ON")
    assert "SenseNova → NVIDIA Nemotron → DeepSeek V4.1 (OpenCode)" in res["message"]
    assert "remaining keys: groq, openrouter, gemini" in res["message"]
    st = aimode.state()
    assert st["preset"] == "chain" and st["quality"] is False and st["provider"] == "sensenova"
    assert st["chain"] == CHAIN_IDS and st["fallback"] is True and st["fallback_order"] == "nvidia,opencode"
    assert st["opencode_model"] == "deepseek-v4.1-flash" and st["model"] == "sensenova-6.9-flash"
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=sensenova"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=true"]
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]
    assert _env_lines(env, "OPENCODE_MODEL") == ["OPENCODE_MODEL=deepseek-v4.1-flash"]
    cfg = config.load_config()
    assert cfg.provider == "sensenova" and cfg.model == "sensenova-6.9-flash"
    assert [m for _, _, m in cfg.fallbacks] == ["nvidia/nemotron-3.5-super-vl-120b-a12b", "deepseek-v4.1-flash",
                                                "openai/gpt-oss-120b", "nvidia/nemotron-3.5-super-vl:free",
                                                "gemini-3.5-flash-lite"]
    assert aimode.select("chain")["saved"] == []

    # custom chain → Option 1 fixes both the order and the OpenCode model
    config.save_setting("VANI_FALLBACK_ORDER", "groq")
    config.save_setting("OPENCODE_MODEL", "deepseek-v4-pro")
    st = aimode.state()
    assert st["preset"] == "custom" and st["label"].startswith("Custom chain")
    assert st["chain"][:2] == ["sensenova", "groq"] and len(st["chain"]) == 6
    assert [o["active"] for o in st["options"]] == [False, False]
    res = aimode.select("chain")
    assert set(res["saved"]) == {"VANI_FALLBACK_ORDER", "OPENCODE_MODEL"} and res["preset"] == "chain"
    assert aimode.preset() == "chain" and aimode.select("1")["saved"] == []

    # aliases + legacy set_quality wrapper
    res = aimode.select("Option 2")
    assert res["option"] == "deepseek" and res["saved"] == ["VANI_FALLBACK", "VANI_PROVIDER"]
    assert aimode.preset() == "deepseek"
    assert aimode.set_quality(False)["option"] == "chain" and aimode.preset() == "chain"
    assert aimode.set_quality(True)["option"] == "deepseek" and aimode.preset() == "deepseek"
    with pytest.raises(ValueError):
        aimode.set_quality(True, model="deepseek-v4-pro")
    with pytest.raises(ValueError):
        aimode.select("nope")
    with pytest.raises(ValueError):
        aimode.normalize_option(123)
    assert aimode.preset() == "deepseek"  # rejected inputs changed nothing
    assert not (env_sandbox / "quality_mode.json").exists()


# ---------------- portal endpoint + hot reload + UI ----------------
def test_portal_ai_mode_two_options_hot_reload_and_ui(store, monkeypatch):
    _seed_free_chain(monkeypatch, store)
    seen = []

    def reload_cb():
        c = config.load_config()
        seen.append((c.provider, c.model, tuple(m for _, _, m in c.fallbacks)))
        return True

    live.configure(command=lambda t: None, reload_ai=reload_cb)
    live.start(port=0)
    port = live._STATE["port"]

    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and data["portal"] == "portal-v28"
    mode = data["settings"]["ai_mode"]
    assert mode["preset"] == "chain" and mode["quality"] is False and mode["provider"] == "sensenova"
    assert mode["chain"] == CHAIN_IDS and mode["fallback"] is True and mode["fallback_order"] == "nvidia,opencode"
    assert [o["active"] for o in mode["options"]] == [True, False]
    assert "backup" not in mode
    assert data["agent"]["provider"] == "sensenova" and [c["id"] for c in data["agent"]["chain"]] == CHAIN_IDS

    st, raw, _ = _http(port, "/")
    html = raw.decode("utf-8")
    for marker in ('id="stModeBox"', 'id="stModePill"', 'id="stModeChain"', 'id="stModeDeepseek"', 'id="stModeInfo"',
                   'id="modeMsg"', "function renderAiMode", "function aiModeSelect", "aiModeSelect('chain')",
                   "aiModeSelect('deepseek')", "Option 1 · Free chain: SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys",
                   "Option 2 · Only DeepSeek V4.1 (OpenCode)", "/api/portal/ai-mode"):
        assert marker in html, marker
    for gone in ("stModeToggle", "stModeModel", "AI_MODE_MODELS", "Back to free fallback chain"):
        assert gone not in html

    # Option 2: only DeepSeek V4.1 via OpenCode (hot-applied, no restart)
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "deepseek"})
    assert st == 200 and res["ok"] and res["option"] == "deepseek" and res["quality"] is True, res
    assert res["applied"] is True and res["restart_required"] is False
    assert sorted(res["saved"]) == ["VANI_FALLBACK", "VANI_PROVIDER"]
    assert res["message"].startswith("Option 2 — Only DeepSeek V4.1 ON") and "Turant apply ho gaya" in res["message"]
    assert "Restart Deep dabao" not in res["message"]
    assert seen[-1] == ("opencode", "deepseek-v4.1-flash", ())
    ai = res["settings"]["ai_mode"]
    assert ai["preset"] == "deepseek" and ai["quality"] is True and ai["chain"] == ["opencode"]
    assert res["settings"]["provider"] == "opencode" and res["settings"]["fallback"] is False
    for secret in ALL_SECRETS:
        assert secret not in json.dumps(res)
    env = store / ".env"
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=opencode"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=false"]
    assert _env_lines(env, "OPENCODE_MODEL") == ["OPENCODE_MODEL=deepseek-v4.1-flash"]
    st, data, _ = _http(port, "/api/portal")
    assert data["settings"]["ai_mode"]["preset"] == "deepseek" and data["agent"]["provider"] == "opencode"
    assert data["agent"]["model"] == "deepseek-v4.1-flash" and [c["id"] for c in data["agent"]["chain"]] == ["opencode"]
    audit_txt = json.dumps(data["audit"])
    assert "ai_mode" in audit_txt and "option 2" in audit_txt
    for secret in ALL_SECRETS:
        assert secret not in json.dumps(data) and secret not in audit_txt

    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "deepseek"})
    assert st == 200 and res["saved"] == [] and res["applied"] is False and res["changed"] is False
    assert "already active" in res["message"]

    # Option 1: free chain back (SenseNova → NVIDIA Nemotron → DeepSeek V4.1 → remaining keys), hot-applied
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "chain"})
    assert st == 200 and res["option"] == "chain" and res["preset"] == "chain" and res["quality"] is False
    assert res["applied"] is True and res["restart_required"] is False
    assert sorted(res["saved"]) == ["VANI_FALLBACK", "VANI_PROVIDER"]
    assert res["message"].startswith("Option 1 — Free chain ON")
    assert "remaining keys: groq, openrouter, gemini" in res["message"] and "Turant apply ho gaya" in res["message"]
    assert seen[-1][0] == "sensenova" and seen[-1][1] == "sensenova-6.9-flash" and len(seen[-1][2]) == 5
    ai = res["settings"]["ai_mode"]
    assert ai["preset"] == "chain" and ai["quality"] is False and ai["chain"] == CHAIN_IDS
    assert ai["fallback"] is True and ai["fallback_order"] == "nvidia,opencode"
    assert [o["active"] for o in ai["options"]] == [True, False]
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=sensenova"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=true"]
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]
    st, data, _ = _http(port, "/api/portal")
    assert [c["id"] for c in data["agent"]["chain"]] == CHAIN_IDS and data["agent"]["provider"] == "sensenova"
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "chain"})
    assert st == 200 and res["saved"] == [] and res["applied"] is False and "already active" in res["message"]

    # 0.22.1 compatibility: {"quality": true/false} maps to Option 2 / Option 1
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"quality": True})
    assert st == 200 and res["option"] == "deepseek" and res["quality"] is True and res["applied"] is True
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"quality": False})
    assert st == 200 and res["option"] == "chain" and res["quality"] is False and res["applied"] is True
    assert aimode.preset() == "chain"

    # validation errors never change the saved chain
    before_env = env.read_text(encoding="utf-8")
    for bad in ({}, {"option": "nope"}, {"option": 123}, {"quality": "maybe"}):
        st, res, _ = _http(port, "/api/portal/ai-mode", "POST", bad)
        assert st == 400 and res["ok"] is False, (bad, st, res)
    assert env.read_text(encoding="utf-8") == before_env and aimode.preset() == "chain"

    # portal without a connected Worker: saves to .env but asks for Restart Deep
    live._CONTROL["reload_ai"] = None
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "deepseek"})
    assert st == 200 and res["preset"] == "deepseek" and res["applied"] is False and res["restart_required"] is True
    assert "Restart Deep dabao" in res["message"]
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "chain"})
    assert st == 200 and res["preset"] == "chain" and res["applied"] is False and res["restart_required"] is True
    assert aimode.preset() == "chain"

    # a manual custom provider/fallback save shows as custom; the shortcut still switches cleanly
    live._CONTROL["reload_ai"] = reload_cb
    st, res, _ = _http(port, "/api/portal/settings", "POST",
                       {"provider": "groq", "fallback": True, "fallback_order": "groq"})
    assert st == 200 and res["restart_required"] is True
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "deepseek"})
    assert st == 200 and res["option"] == "deepseek" and res["applied"] is True and aimode.preset() == "deepseek"
    st, res, _ = _http(port, "/api/portal/ai-mode", "POST", {"option": "chain"})
    assert st == 200 and res["option"] == "chain" and res["applied"] is True
    assert res["settings"]["ai_mode"]["chain"] == CHAIN_IDS and res["settings"]["provider"] == "sensenova"
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]


# ---------------- desktop Settings dialog ----------------
def test_desktop_settings_two_options_and_save(env_sandbox, monkeypatch):
    from vani import settings as settings_mod
    _seed_free_chain(monkeypatch, env_sandbox)
    app = _qapp()
    monkeypatch.setattr(settings_mod, "_set_startup", Mock())

    def _dlg():
        d = settings_mod.SettingsDialog()
        d.setAttribute(settings_mod.Qt.WA_DontShowOnScreen)
        d.show()
        app.processEvents()
        return d

    dlg = _dlg()
    assert dlg.ai_preset.currentData() == "chain" and dlg.ai_preset.count() == 2
    assert dlg.ai_preset.itemData(0) == "chain" and dlg.ai_preset.itemData(1) == "deepseek"
    assert "Option 1" in dlg.ai_preset.itemText(0) and "SenseNova → NVIDIA Nemotron → DeepSeek V4.1" in dlg.ai_preset.itemText(0)
    assert "Option 2" in dlg.ai_preset.itemText(1) and "Only DeepSeek V4.1" in dlg.ai_preset.itemText(1)
    assert dlg.provider.currentData() == "sensenova" and dlg.fallback_on.isChecked() is True
    assert dlg.fallback_order.text() == "nvidia,opencode" and dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
    assert "Option 1:" in dlg.ai_preset_info.text() and "remaining keys" in dlg.ai_preset_info.text()

    # choosing Option 2 fills the form (provider OpenCode, fallback off, DeepSeek V4.1) without saving yet
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("deepseek"))
    assert dlg.provider.currentData() == "opencode" and dlg.fallback_on.isChecked() is False
    assert dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
    assert "Option 2:" in dlg.ai_preset_info.text() and "sirf OpenCode DeepSeek V4.1" in dlg.ai_preset_info.text()
    assert aimode.preset() == "chain"  # nothing written until Save
    # choosing Option 1 fills the full old chain back
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("chain"))
    assert dlg.provider.currentData() == "sensenova" and dlg.fallback_on.isChecked() is True
    assert dlg.fallback_order.text() == "nvidia,opencode"
    assert dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
    assert "Option 1:" in dlg.ai_preset_info.text()

    # editing a field manually turns the selection into Custom; picking an option resets it
    dlg.provider_models["opencode"].setCurrentIndex(dlg.provider_models["opencode"].findData("deepseek-v4-pro"))
    assert dlg.ai_preset.currentData() == "custom" and dlg.ai_preset.count() == 3
    assert "Custom chain" in dlg.ai_preset_info.text()
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("deepseek"))
    assert dlg.ai_preset.currentData() == "deepseek" and dlg.ai_preset.count() == 3
    assert dlg.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
    dlg.fallback_on.setChecked(True)  # manual edit after choosing → custom
    assert dlg.ai_preset.currentData() == "custom"
    dlg.provider_models["opencode"].setCurrentIndex(dlg.provider_models["opencode"].findData("deepseek-v4-pro"))
    dlg.ai_preset.setCurrentIndex(dlg.ai_preset.findData("deepseek"))
    dlg.save()
    env = env_sandbox / ".env"
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=opencode"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=false"]
    assert _env_lines(env, "OPENCODE_MODEL") == ["OPENCODE_MODEL=deepseek-v4.1-flash"]
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]
    assert aimode.preset() == "deepseek" and aimode.quality_on() is True
    dlg.close()

    # reopen in Option 2: the combo shows Option 2; switching to Option 1 and saving restores the full chain
    dlg2 = _dlg()
    assert dlg2.ai_preset.currentData() == "deepseek" and dlg2.provider.currentData() == "opencode"
    assert dlg2.fallback_on.isChecked() is False
    assert dlg2.provider_models["opencode"].currentData() == "deepseek-v4.1-flash"
    assert "Option 2:" in dlg2.ai_preset_info.text()
    dlg2.ai_preset.setCurrentIndex(dlg2.ai_preset.findData("chain"))
    assert dlg2.provider.currentData() == "sensenova" and dlg2.fallback_on.isChecked() is True
    assert dlg2.fallback_order.text() == "nvidia,opencode"
    dlg2.save()
    assert aimode.preset() == "chain"
    assert _env_lines(env, "VANI_PROVIDER") == ["VANI_PROVIDER=sensenova"]
    assert _env_lines(env, "VANI_FALLBACK") == ["VANI_FALLBACK=true"]
    assert _env_lines(env, "VANI_FALLBACK_ORDER") == ["VANI_FALLBACK_ORDER=nvidia,opencode"]
    cfg = config.load_config()
    assert cfg.provider == "sensenova" and cfg.model == "sensenova-6.9-flash"
    assert [m for _, _, m in cfg.fallbacks] == ["nvidia/nemotron-3.5-super-vl-120b-a12b", "deepseek-v4.1-flash",
                                                "openai/gpt-oss-120b", "nvidia/nemotron-3.5-super-vl:free",
                                                "gemini-3.5-flash-lite"]
    dlg2.close()

    # custom env state → combo shows a Custom entry, and choosing Option 2 + saving switches
    config.save_setting("VANI_PROVIDER", "groq")
    config.save_setting("VANI_FALLBACK_ORDER", "groq")
    dlg3 = _dlg()
    assert dlg3.ai_preset.currentData() == "custom" and dlg3.ai_preset.count() == 3
    assert dlg3.ai_preset.itemData(2) == "custom" and "Custom chain" in dlg3.ai_preset_info.text()
    dlg3.ai_preset.setCurrentIndex(dlg3.ai_preset.findData("deepseek"))
    assert dlg3.provider.currentData() == "opencode" and dlg3.fallback_on.isChecked() is False
    dlg3.save()
    assert aimode.preset() == "deepseek"
    dlg3.close()


# ---------------- Worker live reload ----------------
def test_worker_reload_ai_config_applies_both_options_live(env_sandbox, monkeypatch, capsys):
    from vani import app as app_mod
    _seed_free_chain(monkeypatch, env_sandbox)
    cfg = config.load_config()
    assert cfg.provider == "sensenova" and len(cfg.fallbacks) == 5
    w = object.__new__(app_mod.Worker)
    w.cfg = cfg
    w._fast_clients = {("old", "client"): object()}
    w.agent = None

    aimode.select("deepseek")
    assert w.reload_ai_config() is True
    out = capsys.readouterr().out
    assert "[config] AI updated live: deepseek-v4.1-flash (opencode) | no fallback chain" in out
    assert w.cfg.provider == "opencode" and w.cfg.model == "deepseek-v4.1-flash"
    assert w.cfg.api_key == SECRET_OPENCODE and w.cfg.base_url == providers.OPENCODE_GO_URL
    assert w.cfg.fallbacks == [] and w.cfg.backup is None and w.cfg.smart is None
    assert w._fast_clients == {}
    for secret in ALL_SECRETS:
        assert secret not in out

    aimode.select("chain")
    w._fast_clients = {("paid", "client"): object()}
    assert w.reload_ai_config() is True
    out = capsys.readouterr().out
    assert "[config] AI updated live: sensenova-6.9-flash (sensenova) | fallbacks: " in out
    assert "nvidia/nemotron-3.5-super-vl-120b-a12b, deepseek-v4.1-flash, openai/gpt-oss-120b, nvidia/nemotron-3.5-super-vl:free, gemini-3.5-flash-lite" in out
    assert w.cfg.provider == "sensenova" and w.cfg.model == "sensenova-6.9-flash"
    assert w.cfg.api_key == SECRET_SENSENOVA and w.cfg.base_url == "https://token.sensenova.ai/v1"
    assert [m for _, _, m in w.cfg.fallbacks] == ["nvidia/nemotron-3.5-super-vl-120b-a12b", "deepseek-v4.1-flash",
                                                  "openai/gpt-oss-120b", "nvidia/nemotron-3.5-super-vl:free",
                                                  "gemini-3.5-flash-lite"]
    assert w._fast_clients == {}

    monkeypatch.setattr(app_mod, "load_config", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert w.reload_ai_config() is False
    out = capsys.readouterr().out
    assert "[config] AI reload failed: RuntimeError: boom" in out
    assert w.cfg.provider == "sensenova" and w.cfg.model == "sensenova-6.9-flash"
