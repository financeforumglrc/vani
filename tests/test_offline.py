"""Offline tests. Upstream checks are executable scripts that exit at module scope."""
import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.startswith(("VANI_", "OPENAI_", "GEMINI_", "LANGFUSE_", "PINECONE_", "FIREBASE_", "OPENCODE_", "SENSENOVA_",
                            "CEREBRAS_", "GROQ_", "NVIDIA_", "NEMOTRON_", "OPENROUTER_", "TOGETHER_", "FIREWORKS_",
                            "DEEPINFRA_", "SAMBANOVA_", "MISTRAL_", "XAI_", "HYPERBOLIC_", "GITHUB_MODELS_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("VANI_CLOUD", "off")
    monkeypatch.setenv("VANI_PINECONE", "off")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("PYTHONUTF8", "1")


@pytest.mark.parametrize("suite", ["auth", "budget", "cloud", "harness"])
def test_upstream(suite):
    subprocess.run([sys.executable, str(ROOT / "tests" / f"{suite}_test.py")],
                   cwd=ROOT, check=True, timeout=90)


def test_extension():
    from vani.everyday_chrome import DEFAULT_PORT, EXTENSION_ID
    folder = ROOT / "chrome-extension"
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8-sig"))
    digest = hashlib.sha256(base64.b64decode(manifest["key"])).hexdigest()[:32]
    assert "".join(chr(97 + int(h, 16)) for h in digest) == EXTENSION_ID
    service = (folder / manifest["background"]["service_worker"]).read_text(encoding="utf-8-sig")
    assert f"const PORT = {DEFAULT_PORT};" in service
    assert "ws://127.0.0.1:$"+"{PORT}/vani" in service


def test_wake_and_setup():
    from vani.voice import split_wake
    from vani.app import Worker
    from vani.config import load_config
    called, command = split_wake("Hey Vani, open Chrome")
    assert called and "open chrome" in command.lower()
    assert not split_wake("I told Vani about lunch")[0]
    worker = Worker.__new__(Worker)
    worker.cfg, worker.bridge = load_config(), Mock()
    assert not worker.cfg.api_key
    worker.request_listen()
    worker.bridge.answer.emit.assert_called_once()


@pytest.mark.parametrize("tool, arguments, label", [
    ("click", {"id": 1}, "Send"),
    ("click", {"id": 1}, "Bank transfer"),
    ("app_click", {"name": "Delete"}, "Delete"),
    ("app_point_click", {"irreversible": True, "x": 10, "y": 10}, "Delete"),
    ("terminal_run", {"command": "git commit"}, "Commit"),
    ("terminal_run", {"command": "Remove-Item example.tmp"}, "Delete"),
])
def test_declined_action(tool, arguments, label):
    from vani.agent import Agent
    agent = Agent.__new__(Agent)
    agent._command = label
    agent.browser, agent._desk_call = Mock(), Mock()
    agent.browser.label_of.return_value = label
    agent.confirm_risky, agent.confirm = True, Mock(return_value=False)
    agent._execute(tool, arguments)
    agent.confirm.assert_called_once()
    agent.browser.click.assert_not_called()
    agent._desk_call.assert_not_called()
