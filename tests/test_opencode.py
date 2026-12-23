import os
from unittest.mock import Mock
import pytest

@pytest.fixture
def empty(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("OPENAI_", "VANI_", "OPENCODE_", "SENSENOVA_", "GEMINI_", "LANGFUSE_", "CEREBRAS_", "GROQ_", "NVIDIA_",
                            "NEMOTRON_", "OPENROUTER_", "TOGETHER_", "FIREWORKS_", "DEEPINFRA_", "SAMBANOVA_", "MISTRAL_",
                            "XAI_", "HYPERBOLIC_", "GITHUB_MODELS_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("VANI_PROVIDER", "opencode")
    from vani import config
    monkeypatch.setattr(config, "ROOT", tmp_path)
    return config

def test_missing_primary_key_falls_back_to_configured_provider(empty, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    cfg = empty.load_config()
    assert cfg.api_key == "test-only" and cfg.provider == "openai" and cfg.backup is None and cfg.smart is None
    monkeypatch.setenv("VANI_FALLBACK", "false")  # explicit opt-out keeps only the chosen Main AI
    cfg = empty.load_config()
    assert not cfg.api_key and cfg.backup is None and cfg.smart is None

def test_opencode_settings(empty, monkeypatch):
    from PySide6.QtWidgets import QApplication, QLineEdit
    from vani import settings, agent
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "_set_startup", Mock())
    monkeypatch.setenv("VANI_PROVIDER", "gemini")
    dlg = settings.SettingsDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.provider.currentData() == "gemini"
    for provider in ("gemini", "opencode", "openai", "groq", "cerebras", "nvidia", "opencode"):
        dlg.provider.setCurrentIndex(dlg.provider.findData(provider))
        app.processEvents()
        assert dlg.opencode_key.isVisible()
        assert dlg.opencode_key.isEnabled()
        assert dlg.openai_key.isVisible()  # all provider keys stay visible for the fallback chain
        assert dlg.gemini_model.isVisible()
        assert dlg.provider_keys["groq"].isVisible() and dlg.provider_keys["cerebras"].isVisible()
        assert dlg.profile.isVisible()
    assert dlg.provider.currentData() == "opencode"
    assert not dlg.opencode_key.isHidden()
    assert dlg.opencode_key.echoMode() == QLineEdit.Password
    dlg.opencode_key.setText("test-only")
    dlg.save()
    cfg = empty.resolve_models(empty.load_config())
    assert cfg.api_key == "test-only"
    assert cfg.base_url == "https://opencode.ai/inference/go/openai/v1"
    assert cfg.model == "deepseek-v4.1-flash"
    assert not cfg.talk and cfg.listen_engine == "local"
    mock = Mock()
    monkeypatch.setattr(agent, "OpenAI", mock)
    a = agent.Agent(Mock(), cfg.api_key, cfg.model, cfg.base_url)
    a._backend = 0
    a._complete_raw([{"role":"user","content":"hello"}])
    assert mock.call_args.kwargs["base_url"] == cfg.base_url
    headers = mock.call_args.kwargs["default_headers"]
    assert headers["x-opencode-session"].startswith("deep-")
    assert headers["User-Agent"].startswith("Deep-Assistant/")
    assert mock.return_value.chat.completions.create.call_args.kwargs["model"] == cfg.model
    assert a.PROGRAM_MODEL == cfg.model
    dlg.close()
