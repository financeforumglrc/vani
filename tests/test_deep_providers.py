"""Multi-provider keys (Cerebras, Groq, NVIDIA Nemotron, OpenRouter, and more) with automatic fallback."""
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import config, llm_util, providers

PREFIXES = ("OPENAI_", "VANI_", "OPENCODE_", "SENSENOVA_", "GEMINI_", "LANGFUSE_", "CEREBRAS_", "GROQ_", "NVIDIA_",
            "NEMOTRON_", "OPENROUTER_", "TOGETHER_", "FIREWORKS_", "DEEPINFRA_", "SAMBANOVA_", "MISTRAL_", "XAI_",
            "HYPERBOLIC_", "GITHUB_MODELS_")


@pytest.fixture
def env(monkeypatch, tmp_path):
    snapshot = dict(os.environ)  # save_setting writes os.environ directly; restore everything afterwards
    for name in list(os.environ):
        if name.startswith(PREFIXES):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    yield monkeypatch
    for name in list(os.environ):
        if name not in snapshot:
            os.environ.pop(name, None)
    for name, value in snapshot.items():
        os.environ[name] = value


def test_registry_and_aliases():
    ids = [p.id for p in providers.PROVIDERS]
    assert ids[:6] == ["opencode", "sensenova", "cerebras", "groq", "nvidia", "openrouter"]
    assert {"sensenova", "cerebras", "groq", "nvidia", "openrouter", "together", "fireworks", "deepinfra",
            "sambanova", "mistral", "xai", "hyperbolic", "github", "gemini", "openai"} <= set(ids)
    assert providers.resolve_pid("Nemetron") == "nvidia"
    assert providers.resolve_pid("nemotron") == "nvidia"
    assert providers.resolve_pid("Cerebris AI") == "cerebras"
    assert providers.resolve_pid("CEREBRAS") == "cerebras"
    assert providers.resolve_pid("Groq") == "groq"
    assert providers.resolve_pid("NVIDIA NIM — Nemotron") == "nvidia"
    assert providers.resolve_pid("GitHub Models") == "github"
    assert providers.resolve_pid("SenseNova") == "sensenova"
    assert providers.resolve_pid("SenseTime") == "sensenova"
    assert providers.resolve_pid("sense time") == "sensenova"
    assert providers.resolve_pid("sensetime") == "sensenova"
    assert providers.resolve_pid("sensenova-ai") == "sensenova"
    assert providers.resolve_pid("SenseNova (SenseTime)") == "sensenova"
    assert providers.resolve_pid("unknown-provider") is None
    p = providers.BY_ID["nvidia"]
    assert p.default_model == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert p.model_options == ("nvidia/nemotron-3.5-super-vl-120b-a12b",
                               "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
                               "nvidia/nemotron-3.5-lightning-30b-a3b")
    assert "api.nvidia.com" in p.default_base
    assert providers.BY_ID["groq"].default_base == "https://api.groq.com/openai/v1"
    assert providers.BY_ID["groq"].default_model == "openai/gpt-oss-120b"
    assert providers.BY_ID["openrouter"].default_model == "nvidia/nemotron-3.5-super-vl:free"
    assert providers.BY_ID["sambanova"].default_model == "gpt-oss-120b"
    assert providers.BY_ID["cerebras"].default_base == "https://api.cerebras.ai/v1"
    sn = providers.BY_ID["sensenova"]
    assert sn.default_base == "https://token.sensenova.ai/v1"
    assert sn.key_envs == ("SENSENOVA_API_KEY",) and sn.base_env == "SENSENOVA_BASE_URL"
    assert sn.model_env == "SENSENOVA_MODEL" and sn.default_model == "sensenova-6.9-flash"
    assert sn.model_options == ("sensenova-6.9-flash", "sensenova-6.8-flash-lite")
    assert providers.reasoning_effort_for("sensenova-6.9-flash") == "low"
    assert providers.reasoning_effort_for("sensenova-6.8-flash-lite") == "low"
    assert providers.reasoning_effort_for("sensenova-6.9-flash", fast=True) == "none"
    assert providers.reasoning_effort_for("deepseek-v4.1-flash") is None


def test_provider_chain_ordering_overrides_and_aliases():
    base = {"VANI_PROVIDER": "cerebras", "CEREBRAS_API_KEY": "c-key", "GROQ_API_KEY": "g-key",
            "NVIDIA_API_KEY": "n-key", "OPENROUTER_API_KEY": "o-key", "GEMINI_API_KEY": "gem-key"}
    chain = providers.provider_chain(base)
    assert [e["id"] for e in chain] == ["cerebras", "groq", "nvidia", "openrouter", "gemini"]
    assert chain[0]["base_url"] == "https://api.cerebras.ai/v1" and chain[0]["model"] == "llama-3.3-70b"
    assert chain[1]["model"] == "openai/gpt-oss-120b"
    assert chain[2]["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    # custom fallback priority
    chain = providers.provider_chain({**base, "VANI_FALLBACK_ORDER": "openrouter, nvidia, cerebras"})
    assert [e["id"] for e in chain] == ["cerebras", "openrouter", "nvidia", "groq", "gemini"]
    # fallback off: only the main provider
    chain = providers.provider_chain({**base, "VANI_FALLBACK": "false"})
    assert [e["id"] for e in chain] == ["cerebras"]
    # main provider has no key: next configured provider takes over
    chain = providers.provider_chain({"VANI_PROVIDER": "opencode", "GROQ_API_KEY": "g-key"})
    assert [e["id"] for e in chain] == ["groq"]
    # legacy Nemotron key name works; NVIDIA_API_KEY wins if both present
    chain = providers.provider_chain({"VANI_PROVIDER": "nvidia", "NEMOTRON_API_KEY": "legacy-key"})
    assert chain[0]["key"] == "legacy-key" and chain[0]["id"] == "nvidia"
    chain = providers.provider_chain({"VANI_PROVIDER": "nvidia", "NEMOTRON_API_KEY": "legacy", "NVIDIA_API_KEY": "new"})
    assert chain[0]["key"] == "new"
    # model and endpoint overrides
    chain = providers.provider_chain({"VANI_PROVIDER": "groq", "GROQ_API_KEY": "g", "GROQ_MODEL": "my-model",
                                      "GROQ_BASE_URL": "https://proxy.test/v1/"})
    assert chain[0]["model"] == "my-model" and chain[0]["base_url"] == "https://proxy.test/v1/"
    # legacy VANI_API_KEY / VANI_BASE_URL custom endpoint
    chain = providers.provider_chain({"VANI_PROVIDER": "openai", "VANI_API_KEY": "custom-key",
                                      "VANI_BASE_URL": "http://localhost:11434/v1", "VANI_MODEL": "qwen3"})
    assert chain == [{"id": "openai", "key": "custom-key", "base_url": "http://localhost:11434/v1", "model": "qwen3",
                      "name": "OpenAI / custom endpoint"}]
    # aliases in VANI_PROVIDER
    assert providers.provider_chain({"VANI_PROVIDER": "nemetron", "NVIDIA_API_KEY": "n"})[0]["id"] == "nvidia"
    # SenseNova: default endpoint/model, aliases, and overrides
    sn = providers.provider_chain({"VANI_PROVIDER": "SenseTime", "SENSENOVA_API_KEY": "s-key"})
    assert sn == [{"id": "sensenova", "key": "s-key", "base_url": "https://token.sensenova.ai/v1",
                   "model": "sensenova-6.9-flash", "name": "SenseNova (SenseTime)"}]
    sn = providers.provider_chain({"VANI_PROVIDER": "sensenova", "SENSENOVA_API_KEY": "s-key",
                                   "SENSENOVA_MODEL": "sensenova-6.8-flash-lite",
                                   "SENSENOVA_BASE_URL": "https://token.sensenova.cn/v1"})
    assert sn[0]["model"] == "sensenova-6.8-flash-lite" and sn[0]["base_url"] == "https://token.sensenova.cn/v1"
    # SenseNova preferred first, OpenCode follows automatically when both keys are configured
    chain = providers.provider_chain({"VANI_PROVIDER": "sensenova", "SENSENOVA_API_KEY": "s-key",
                                      "OPENCODE_API_KEY": "o-key", "GEMINI_API_KEY": "g-key"})
    assert [e["id"] for e in chain] == ["sensenova", "opencode", "gemini"]
    assert providers.provider_chain({"VANI_PROVIDER": "sensenova", "OPENCODE_API_KEY": "o-key"})[0]["id"] == "opencode"
    # invalid OpenCode model still rejected
    with pytest.raises(ValueError):
        providers.provider_chain({"VANI_PROVIDER": "opencode", "OPENCODE_API_KEY": "k", "OPENCODE_MODEL": "bad-model"})


def test_sensenova_config_chain_from_env(env):
    env.setenv("VANI_PROVIDER", "sensenova")
    env.setenv("SENSENOVA_API_KEY", "s-key")
    env.setenv("OPENCODE_API_KEY", "o-key")
    cfg = config.load_config()
    assert cfg.provider == "sensenova" and cfg.api_key == "s-key" and cfg.model == "sensenova-6.9-flash"
    assert cfg.base_url == "https://token.sensenova.ai/v1"
    assert cfg.fallbacks == [("o-key", providers.OPENCODE_GO_URL, "deepseek-v4.1-flash")]
    # Key not pasted yet: provider is preferred in .env but the configured OpenCode key stays active
    env.delenv("SENSENOVA_API_KEY")
    cfg = config.load_config()
    assert cfg.provider == "opencode" and cfg.api_key == "o-key"


def test_requested_top_three_order_sensenova_nemotron_opencode(env):
    env.setenv("VANI_PROVIDER", "sensenova")
    env.setenv("VANI_FALLBACK_ORDER", "nvidia, opencode")
    env.setenv("SENSENOVA_API_KEY", "s-key")
    env.setenv("NVIDIA_API_KEY", "n-key")
    env.setenv("OPENCODE_API_KEY", "o-key")
    env.setenv("GROQ_API_KEY", "g-key")
    chain = providers.provider_chain(os.environ)
    assert [e["id"] for e in chain] == ["sensenova", "nvidia", "opencode", "groq"]
    assert [e["model"] for e in chain[:3]] == ["sensenova-6.9-flash",
                                                "nvidia/nemotron-3.5-super-vl-120b-a12b",
                                                "deepseek-v4.1-flash"]
    cfg = config.load_config()
    assert (cfg.provider, cfg.model) == ("sensenova", "sensenova-6.9-flash")
    assert [m for _k, _u, m in cfg.fallbacks[:3]] == ["nvidia/nemotron-3.5-super-vl-120b-a12b",
                                                      "deepseek-v4.1-flash",
                                                      "openai/gpt-oss-120b"]


def test_load_config_builds_chain_and_backup(env):
    env.setenv("VANI_PROVIDER", "cerebras")
    env.setenv("CEREBRAS_API_KEY", "c-key")
    env.setenv("GROQ_API_KEY", "g-key")
    env.setenv("OPENROUTER_API_KEY", "o-key")
    cfg = config.resolve_models(config.load_config())
    assert cfg.provider == "cerebras" and cfg.api_key == "c-key" and cfg.base_url == "https://api.cerebras.ai/v1"
    assert cfg.model == "llama-3.3-70b"
    assert cfg.fallbacks == [("g-key", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
                             ("o-key", "https://openrouter.ai/api/v1", "nvidia/nemotron-3.5-super-vl:free")]
    assert cfg.backup == cfg.fallbacks[0] and cfg.smart is None
    # disabling fallback via env keeps only the main provider
    env.setenv("VANI_FALLBACK", "false")
    cfg = config.load_config()
    assert cfg.api_key == "c-key" and cfg.fallbacks == [] and cfg.backup is None
    # explicit smart model keeps working
    env.setenv("VANI_FALLBACK", "true")
    env.setenv("OPENAI_API_KEY", "openai-key")
    env.setenv("VANI_SMART_MODEL", "gpt-6.3-astra")
    cfg = config.load_config()
    assert cfg.smart and cfg.smart[0] == "openai-key" and cfg.smart[2] == "gpt-6.3-astra"
    # no keys at all: setup mode, nothing configured
    for name in list(os.environ):
        if name.startswith(PREFIXES):
            env.delenv(name)
    env.setenv("VANI_PROVIDER", "groq")
    cfg = config.load_config()
    assert cfg.api_key == "" and cfg.fallbacks == [] and cfg.backup is None and cfg.provider == "groq"


def test_settings_ui_provider_grid_and_fallback_save(env, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QLineEdit
    from vani import settings
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.setattr(settings, "_set_startup", Mock())
    env.setenv("VANI_PROVIDER", "cerebras")
    env.setenv("CEREBRAS_API_KEY", "c-old")
    dlg = settings.SettingsDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert set(dlg.provider_keys) == {p.id for p in providers.PROVIDERS}
    assert set(dlg.provider_models) == {p.id for p in providers.PROVIDERS}
    assert dlg.provider.currentData() == "cerebras"
    assert dlg.provider.findData("nvidia") >= 0 and dlg.provider.findData("groq") >= 0
    assert dlg.provider_keys["groq"].echoMode() == QLineEdit.Password
    assert "saved" in dlg.provider_keys["cerebras"].placeholderText().lower()
    assert dlg.provider_models["cerebras"].currentText() == "llama-3.3-70b"
    assert dlg.provider_models["groq"].currentText() == "openai/gpt-oss-120b"
    assert dlg.provider_models["nvidia"].currentText() == "nvidia/nemotron-3.5-super-vl-120b-a12b"
    assert dlg.fallback_on.isChecked() is True
    # add keys for three providers, set a model and order, then save
    dlg.provider_keys["groq"].setText("g-new")
    dlg.provider_keys["nvidia"].setText("n-new")
    dlg.provider_models["groq"].setCurrentText("openai/gpt-oss-20b")
    dlg.fallback_order.setText("groq, nvidia")
    dlg.custom_base.setText("http://localhost:11434/v1")
    dlg.save()
    cfg = config.load_config()
    assert cfg.provider == "cerebras" and cfg.api_key == "c-old" and cfg.model == "llama-3.3-70b"
    assert [f[0] for f in cfg.fallbacks] == ["g-new", "n-new"]
    assert cfg.fallbacks[0][2] == "openai/gpt-oss-20b"
    assert cfg.fallbacks[1][1] == "https://integrate.api.nvidia.com/v1"
    assert os.environ["CEREBRAS_API_KEY"] == "c-old" and os.environ["GROQ_API_KEY"] == "g-new"
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "GROQ_API_KEY=g-new" in env_text and "NVIDIA_API_KEY=n-new" in env_text and "VANI_FALLBACK=true" in env_text
    # turning fallback off in Settings saves VANI_FALLBACK=false and leaves only the main provider
    dlg.fallback_on.setChecked(False)
    dlg.save()
    cfg = config.load_config()
    assert cfg.api_key == "c-old" and cfg.fallbacks == [] and os.environ["VANI_FALLBACK"] == "false"
    dlg.close()


def test_settings_ui_sensenova_key_model_and_main(env, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QLineEdit
    from vani import settings
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings, "ROOT", tmp_path)
    monkeypatch.setattr(settings, "_set_startup", Mock())
    env.setenv("VANI_PROVIDER", "opencode")
    env.setenv("OPENCODE_API_KEY", "o-key")
    dlg = settings.SettingsDialog()
    dlg.setAttribute(settings.Qt.WA_DontShowOnScreen)
    dlg.show()
    app.processEvents()
    assert dlg.provider.findData("sensenova") >= 0
    assert dlg.provider_keys["sensenova"].echoMode() == QLineEdit.Password
    assert dlg.provider_models["sensenova"].currentText() == "sensenova-6.9-flash"
    assert [dlg.provider_models["sensenova"].itemText(i)
            for i in range(dlg.provider_models["sensenova"].count())][:2] == ["sensenova-6.9-flash",
                                                                            "sensenova-6.8-flash-lite"]
    dlg.provider.setCurrentIndex(dlg.provider.findData("sensenova"))
    dlg.provider_keys["sensenova"].setText("s-new-key")
    dlg.provider_models["sensenova"].setCurrentText("sensenova-6.8-flash-lite")
    dlg.save()
    cfg = config.load_config()
    assert cfg.provider == "sensenova" and cfg.api_key == "s-new-key"
    assert cfg.model == "sensenova-6.8-flash-lite" and cfg.base_url == "https://token.sensenova.ai/v1"
    assert [f[0] for f in cfg.fallbacks] == ["o-key"]
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "SENSENOVA_API_KEY=s-new-key" in env_text and "SENSENOVA_MODEL=sensenova-6.8-flash-lite" in env_text
    assert "VANI_PROVIDER=sensenova" in env_text
    dlg.close()


class _Handler(BaseHTTPRequestHandler):
    hits: list[str] = []
    bodies: list[dict] = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(n)
        _Handler.hits.append(self.path)
        try:
            _Handler.bodies.append(json.loads(raw.decode("utf-8")))
        except Exception:
            _Handler.bodies.append({})
        if self.path.startswith("/bad402"):
            code, body = 402, {"error": {"message": "balance empty", "type": "insufficient_quota"}}
        elif self.path.startswith("/bad400"):
            code, body = 400, {"error": {"message": "model not found", "type": "invalid_request_error"}}
        else:
            code, body = 200, {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
                               "choices": [{"index": 0, "message": {"role": "assistant", "content": "fallback works"},
                                            "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7}}
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


@pytest.fixture
def fake_api(tmp_path, monkeypatch):
    from vani import usage
    monkeypatch.setattr(usage, "LOG", tmp_path / "cost.csv")
    _Handler.hits = []
    _Handler.bodies = []
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", _Handler.hits
    srv.shutdown()


def test_agent_http_fallback_chain_end_to_end(fake_api):
    from vani.agent import Agent
    base, hits = fake_api
    a = Agent(Mock(), "key-1", "model-1", f"{base}/bad402",
              fallbacks=[("key-2", f"{base}/bad400", "model-2"), ("key-3", f"{base}/good", "model-3")],
              step_timeout=5)
    assert len(a.backends) == 3
    resp = a._complete_raw([{"role": "user", "content": "hi"}])
    assert resp.choices[0].message.content == "fallback works"
    assert a._backend == 2
    assert hits == ["/bad402/chat/completions", "/bad400/chat/completions", "/good/chat/completions"]
    # the provider that worked is remembered for the rest of the task: the failing two are not called again
    a._complete_raw([{"role": "user", "content": "again"}])
    assert hits[-1] == "/good/chat/completions" and len(hits) == 4
    # llm_util (selection/study/meeting/watchers) uses the same fallback chain
    b = Agent(Mock(), "key-1", "model-1", f"{base}/bad402",
              fallbacks=[("key-3", f"{base}/good", "model-3")], step_timeout=5)
    assert llm_util.chat(b, [{"role": "user", "content": "hi"}]) == "fallback works"
    assert b._backend == 1
    # primary-only failure surfaces a clear RuntimeError
    c = Agent(Mock(), "key-1", "model-1", f"{base}/bad402", step_timeout=5)
    with pytest.raises(RuntimeError, match="didn't respond"):
        c._complete_raw([{"role": "user", "content": "hi"}])


def test_legacy_backup_tuple_still_supported(fake_api):
    from vani.agent import Agent
    base, hits = fake_api
    a = Agent(Mock(), "key-1", "model-1", f"{base}/bad402",
              backup=("key-2", f"{base}/good", "model-2"), step_timeout=5)
    assert len(a.backends) == 2
    assert a._complete_raw([{"role": "user", "content": "hi"}]).choices[0].message.content == "fallback works"
    assert a._backend == 1


def test_worker_fast_llm_falls_back_through_http(fake_api):
    from vani.app import Worker
    base, hits = fake_api
    w = Worker.__new__(Worker)
    w.cfg = SimpleNamespace(api_key="k1", base_url=f"{base}/bad402", model="deepseek-v4.1-flash",
                            fallbacks=[("k2", f"{base}/good", "backup-model")])
    w._router = None
    w._llm_session = "deep-provider-test"
    r = w._fast_llm([{"role": "user", "content": "route me"}], 32)
    assert r.choices[0].message.content == "fallback works"
    assert hits == ["/bad402/chat/completions", "/good/chat/completions"]
    # cached clients: a second call starts at the failing main again (stateless router) and succeeds on backup
    w._fast_llm([{"role": "user", "content": "again"}], 32)
    assert hits == ["/bad402/chat/completions", "/good/chat/completions"] * 2


def test_worker_fast_backends_dedupes(monkeypatch):
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w.cfg = SimpleNamespace(api_key="k1", base_url="https://a.test/v1", model="m1",
                            fallbacks=[("k1", "https://a.test/v1", "m1"), ("k2", "https://b.test/v1", "m2")],
                            backup=("k2", "https://b.test/v1", "m2"))
    assert w._fast_backends() == [("k1", "https://a.test/v1", "m1"), ("k2", "https://b.test/v1", "m2")]
    w.cfg = SimpleNamespace(api_key="k1", base_url="https://a.test/v1", model="m1", backup=("k2", "https://b.test/v1", "m2"))
    assert w._fast_backends() == [("k1", "https://a.test/v1", "m1"), ("k2", "https://b.test/v1", "m2")]


def test_sensenova_requests_use_compatible_tools_and_low_latency_reasoning(fake_api):
    from vani.agent import Agent
    from vani.app import Worker
    from vani import llm_util
    base, _hits = fake_api
    # Agent loop: OpenAI tool calling + low reasoning (SenseNova defaults to high, which is slow)
    a = Agent(Mock(), "s-key", "sensenova-6.9-flash", f"{base}/good", step_timeout=5)
    resp = a._complete_raw([{"role": "user", "content": "open example.com"}])
    assert resp.choices[0].message.content == "fallback works"
    body = _Handler.bodies[-1]
    assert body["model"] == "sensenova-6.9-flash" and body["reasoning_effort"] == "low"
    assert body["tools"] and body["tool_choice"] == "auto" and body["temperature"] == 0.2
    # Short router/guard call: thinking disabled so small max_tokens is spent on JSON, not hidden reasoning
    w = Worker.__new__(Worker)
    w.cfg = SimpleNamespace(api_key="s-key", base_url=f"{base}/good", model="sensenova-6.8-flash-lite", fallbacks=[])
    w._router = None
    w._llm_session = "deep-sensenova-router-test"
    assert w._fast_llm([{"role": "user", "content": "route me"}], 32).choices[0].message.content == "fallback works"
    body = _Handler.bodies[-1]
    assert body["model"] == "sensenova-6.8-flash-lite" and body["reasoning_effort"] == "none"
    assert body["max_tokens"] >= 256 and body["temperature"] == 0
    # Shared helper (selection/study/meeting/plugins): brief reasoning with room for both thinking and text
    assert llm_util.chat(a, [{"role": "user", "content": "pick one"}], max_tokens=32) == "fallback works"
    body = _Handler.bodies[-1]
    assert body["model"] == "sensenova-6.9-flash" and body["reasoning_effort"] == "low"
    assert body["max_tokens"] >= 512
    # Non-SenseNova providers are unchanged (no reasoning_effort injected)
    b = Agent(Mock(), "k", "llama-3.3-70b", f"{base}/good", step_timeout=5)
    b._complete_raw([{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in _Handler.bodies[-1]
