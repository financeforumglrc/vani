"""Shared pytest setup: keep tests hermetic (never write provider health / trust state into the real app data)."""
import os

import pytest

# Tests are hermetic: never let module-level load_dotenv() read the user's real .env into os.environ.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"


@pytest.fixture(autouse=True)
def _isolate_runtime_state(monkeypatch, tmp_path):
    try:
        from vani import router
        monkeypatch.setattr(router, "HEALTH", tmp_path / "provider_health.json")
    except Exception:
        pass
    try:
        from vani import trust
        monkeypatch.setattr(trust, "FILE", tmp_path / "trust.json")
        monkeypatch.setattr(trust, "AUDIT", tmp_path / "trust_audit.db")
        monkeypatch.setattr(trust, "AUDIT_SHOTS", tmp_path / "audit_shots")
        monkeypatch.setattr(trust, "PAUSED_FILE", tmp_path / "PAUSED")
    except Exception:
        pass
    try:
        # never let tests read or write the user's real voice/AI spending log (budget guard would trip!)
        from vani import usage
        monkeypatch.setattr(usage, "LOG", tmp_path / "cost.csv")
    except Exception:
        pass
    for _mod, _attr, _name in (("dashboard", "DB", "deep.db"), ("second_brain", "DB", "second_brain.db"),
                               ("second_brain", "UPLOADS", "brain_uploads"),
                               ("second_brain", "GITHUB_TOKEN_FILE", "github_token.dat"),
                               ("career", "DB", "jobs.db"), ("privacy", "FILE", "privacy.json"),
                               ("watchers", "STORE", "watchers.json"), ("modes", "STORE", "modes.json"),
                               ("ownerlock", "FILE", "ownerlock.json"), ("voiceprint", "FILE", "voiceprint.json"),
                               ("wellness", "FILE", "wellness.json"), ("workflows", "STORE", "workflows.json"),
                               ("metrics", "DIR", "metrics"), ("bench", "DIR", "bench"),
                               ("safety_review", "JOURNAL", "safety_journal.jsonl"),
                               ("missions", "STORE", "missions.json"), ("research", "OUT_DIR", "research"),
                               ("task_journal", "DIR", "tasks"), ("deskflow", "DIR", "flows"),
                               ("imagegen", "OUT_DIR", "studio"), ("analysis", "OUT_DIR", "analysis"),
                               ("tunnel", "BIN", "cloudflared.exe"), ("tunnel", "TOKEN_FILE", "cloudflared_token.txt"), ("tunnel", "HOSTNAME_FILE", "cloudflared_hostname.txt"),
                               ("computer_history", "DB", "computer_history.db"), ("mcp_client", "CONFIG", "mcp_servers.json"),
                               ("phone", "TOKEN_FILE", "phone_token.txt"),
                               ("evolve", "FILE", "evolve.json"),
                               ("phone", "FILES_DIR", "PhoneFiles")):
        try:
            import importlib
            _m = importlib.import_module("vani." + _mod)
            monkeypatch.setattr(_m, _attr, tmp_path / _name)
        except Exception:
            pass
    try:
        from vani import (watchers, modes, ownerlock, voiceprint, wellness, storygen, remote, agentcursor,
                          safety_review, missions, research, imagegen, analysis, tunnel, remote_desktop,
                          android_agent, computer_history)
        monkeypatch.setattr(watchers, "MANAGER", None)
        modes.reset_for_tests()
        ownerlock.reset_for_tests()
        voiceprint.clear()
        remote.stop_telegram()
        agentcursor.reset_for_tests()
        safety_review.reset_for_tests()
        missions.reset_for_tests()
        research.reset_for_tests()
        imagegen.reset_for_tests()
        analysis.reset_for_tests()
        tunnel.reset_for_tests()
        remote_desktop.reset_for_tests()
        android_agent.reset_for_tests()
        computer_history.reset_for_tests()
        monkeypatch.setattr(storygen, "OUT_DIR", tmp_path / "scrapbook")
        monkeypatch.setattr(storygen, "picture_dirs", lambda: [tmp_path / "pictures"])
    except Exception:
        pass
    try:
        from vani import live, phone
        monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
        monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
        monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
        phone.set_agent_brain(None)
    except Exception:
        pass
    yield


_ENV_PREFIXES = ("VANI_", "OPENAI_", "GEMINI_", "OPENCODE_", "SENSENOVA_", "LANGFUSE_", "CEREBRAS_", "GROQ_", "NVIDIA_",
                 "NEMOTRON_", "OPENROUTER_", "TOGETHER_", "FIREWORKS_", "DEEPINFRA_", "SAMBANOVA_", "MISTRAL_",
                 "XAI_", "HYPERBOLIC_", "GITHUB_MODELS_", "TELEGRAM_", "PYTHON_DOTENV")


@pytest.fixture
def env_sandbox(monkeypatch, tmp_path):
    """Clean, isolated environment for tests that call load_config / save_setting / feature switches."""
    from vani import config, settings
    saved = dict(os.environ)
    for k in list(os.environ):
        if k.startswith(_ENV_PREFIXES):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    try:
        yield tmp_path
    finally:
        for k in list(os.environ):
            if k not in saved:
                os.environ.pop(k, None)
        for k, v in saved.items():
            os.environ[k] = v
