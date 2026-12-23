"""Personal memory vault: DPAPI storage, parsing, quick commands and agent context injection."""
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import quick, vault


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "vault.dat"
    monkeypatch.setattr(vault, "FILE", path)
    return path


@pytest.mark.parametrize("text, plan", [
    ("remember my roll number is 2024CS101", ("remember", "my roll number", "2024CS101")),
    ("remember that my email is a@b.com", ("remember", "my email", "a@b.com")),
    ("remember my name is Deepanshu", ("remember", "my name", "Deepanshu")),
    ("remember my favourite colour = blue", ("remember", "my favourite colour", "blue")),
    ("remember that I prefer Flipkart for shopping", ("auto", "I prefer Flipkart for shopping", None)),
    ("yaad rakho mera naam Deepanshu hai", ("auto", "mera naam Deepanshu hai", None)),
    ("what is my roll number", ("get", "roll number", None)),
    ("what's my email", ("get", "email", None)),
    ("tell me my address", ("get", "address", None)),
    ("mera naam kya hai", ("get", "naam", None)),
    ("what do you remember", ("list", None, None)),
    ("show my memories", ("list", None, None)),
    ("what do you remember about shopping", ("recall", "shopping", None)),
    ("forget my email", ("forget", "email", None)),
    ("forget about shopping", ("forget", "shopping", None)),
    ("clear all memories", ("clear", None, None)),
    ("forget everything", ("clear", None, None)),
])
def test_vault_parsing(text, plan):
    assert quick.parse(text) == ("vault", plan)


def test_vault_ignores_non_vault_phrases():
    for text in ("forget it", "forget this", "save learning", "notes", "what time is it", "open notes app"):
        plan = quick.parse(text)
        assert not (plan and plan[0] == "vault"), (text, plan)


def test_dpapi_roundtrip_and_encryption(store):
    v = vault.Vault(store)
    assert v.remember("my Roll Number", "2024CS101") == "roll number"
    assert v.get("roll number") == ("roll number", "2024CS101")
    assert v.get("ROLL NUMBER") == ("roll number", "2024CS101")
    raw = store.read_bytes()
    assert raw.startswith(vault._MAGIC) and b"2024CS101" not in raw  # encrypted, value not visible
    v2 = vault.Vault(store)
    assert v2.get("roll number") == ("roll number", "2024CS101")


def test_plaintext_fallback_roundtrip(tmp_path):
    p = tmp_path / "plain.json"
    v = vault.Vault(p, encrypt=False)
    v.remember("city", "Patna")
    assert b"Patna" in p.read_bytes()
    assert vault.Vault(p, encrypt=False).get("city") == ("city", "Patna")


def test_remember_auto_search_forget_clear(store):
    v = vault.Vault(store)
    assert v.remember_auto("my email is a@b.com") == ("email", "a@b.com")
    k, val = v.remember_auto("I prefer Flipkart for shopping")
    assert "flipkart" in k and val == "I prefer Flipkart for shopping"
    assert len(v) == 2
    hits = v.search("which site do I prefer for shopping")
    assert hits and "Flipkart" in hits[0][1]
    assert v.get("email") == ("email", "a@b.com")
    assert v.get("mail") == ("email", "a@b.com")  # substring match
    assert v.forget("email") == "email"
    assert v.get("email") is None
    assert v.forget("nonexistent") == ""
    assert v.clear() == 1
    assert len(v) == 0


def test_remember_validation(store):
    v = vault.Vault(store)
    with pytest.raises(ValueError):
        v.remember("", "value")
    with pytest.raises(ValueError):
        v.remember("key", "")
    with pytest.raises(ValueError):
        v.remember("key", "x" * 1001)


def test_context_for_relevant_and_form_fill(store):
    v = vault.Vault(store)
    v.remember("roll number", "2024CS101")
    v.remember("email", "me@example.com")
    v.remember("address", "12 Main Street, Patna")
    v.remember("favourite colour", "blue")
    ctx = v.context_for("fill this form with my details")
    assert "roll number" in ctx and "email" in ctx and "address" in ctx
    ctx = v.context_for("what is my roll number")
    assert "roll number: 2024CS101" in ctx and "blue" not in ctx
    assert v.context_for("what is the weather in Delhi today") == ""


def test_quick_run_vault_commands(store, monkeypatch):
    agent = SimpleNamespace(stop_event=threading.Event(), confirm=Mock(return_value=True), browser=Mock())

    def run(text):
        plan = quick.parse(text)
        assert plan and plan[0] == "vault", (text, plan)
        return quick.run(plan, agent)

    assert run("remember my roll number is 2024CS101") == "Remembered roll number: 2024CS101."
    assert run("remember my name is Deepanshu") == "Remembered name: Deepanshu."  # case preserved
    assert run("what is my roll number") == "Your roll number is 2024CS101."
    assert run("what is my name") == "Your name is Deepanshu."
    assert "don't have 'pan number'" in run("what is my pan number")
    out = run("remember that I prefer Flipkart for shopping")
    assert out.startswith("Remembered i prefer flipkart shopping:")
    assert "roll number" in run("what do you remember")
    assert "Flipkart" in run("what do you remember about shopping")
    assert run("forget my email").startswith("I had nothing saved under")
    assert run("forget my name") == "Forgot 'name'."
    assert run("what is my name").startswith("I don't have")
    agent.confirm.return_value = False
    assert "Cancelled" in run("clear all memories")
    assert "roll number" in run("what do you remember")
    agent.confirm.return_value = True
    assert run("clear all memories").startswith("Cleared ")
    assert run("what do you remember").startswith("I don't have any saved memories")


def test_agent_injects_only_relevant_facts(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    v = vault.Vault()
    v.remember("roll number", "2024CS101")
    captured = {}

    def create(**kw):
        captured.update(kw)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=None),
                                                        reasoning_content=None)], usage=None)

    from vani import agent as agent_mod, usage
    monkeypatch.setattr(usage, "blocked", lambda: "")
    monkeypatch.setattr(usage, "agent_call", lambda *a, **k: 0.0)
    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a.browser, a.model, a.max_steps = _Browser(), "deepseek-v4.1-flash", 2
    a.backends, a.client, a._backend, a._main_failed_at = [(client, a.model)], client, 0, 0.0
    a.smart, a.smart_always = None, False
    a.stop_event, a.inbox, a.history = threading.Event(), __import__("queue").Queue(), []
    a.confirm, a.confirm_risky = lambda q: True, False
    a.on_status, a.on_say, a.on_voice = lambda s: None, lambda s: None, None
    a.run("fill my details in this form")
    user = next(str(m["content"]) for m in captured["messages"] if m["role"] == "user" and "fill my details" in str(m["content"]))
    assert "remembered facts about the user" in user and "roll number: 2024CS101" in user
    a.run("what is the weather in Delhi")
    user = next(str(m["content"]) for m in captured["messages"] if m["role"] == "user" and "weather in Delhi" in str(m["content"]))
    assert "remembered facts about the user" not in user


class _Browser:
    def state(self):
        return "URL: https://example.test/\nNo interactive elements visible."
