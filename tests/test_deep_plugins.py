"""Skill/Plugin SDK + local Store: install/uninstall, commands, permissions, bundled store plugins."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import plugins, quick, selection


@pytest.fixture
def plug(tmp_path, monkeypatch):
    inst = tmp_path / "installed"
    monkeypatch.setattr(plugins, "PLUGINS_DIR", inst)
    monkeypatch.setattr(plugins, "_LOADED", False)
    monkeypatch.setattr(plugins, "_COMMANDS", [])
    yield inst
    plugins._LOADED = False
    plugins._COMMANDS = []


def agent(confirm=True):
    return SimpleNamespace(stop_event=threading.Event(), browser=Mock(), confirm=Mock(return_value=confirm),
                           backends=[])


def run(text, a=None):
    plan = quick.parse(text)
    assert plan is not None, text
    return quick.run(plan, a or agent())


def test_store_catalog_and_management_parsing(plug):
    cat = plugins.store_catalog()
    assert {m["id"] for m in cat} == {"unit_converter", "word_tools", "dice_roll"}
    assert all(m["installed"] is False for m in cat)
    assert plugins.installed() == []
    assert quick.parse("plugin store") == ("plugins", ("store", None))
    assert quick.parse("list plugins") == ("plugins", ("list", None))
    assert quick.parse("install plugin unit converter") == ("plugins", ("install", "unit converter"))
    assert quick.parse("install unit converter plugin") == ("plugins", ("install", "unit converter"))
    assert quick.parse("uninstall plugin unit converter") == ("plugins", ("uninstall", "unit converter"))
    assert quick.parse("remove plugin word tools") == ("plugins", ("uninstall", "word tools"))
    assert quick.parse("reload plugins") == ("plugins", ("reload", None))


def test_store_listing_and_install_confirmation(plug):
    out = run("plugin store")
    assert "Unit Converter (unit_converter)" in out and "not installed" in out and "install plugin <name>" in out
    assert run("list plugins") == "No plugins installed. Say 'plugin store' to see available plugins."
    refused = agent(confirm=False)
    out = run("install plugin unit converter", refused)
    assert out == "Cancelled. Plugin not installed."
    refused.confirm.assert_called_once()
    q = refused.confirm.call_args.args[0]
    assert "Unit Converter" in q and "runs local Python code" in q and "permissions: no extra permissions" in q
    assert plugins.installed() == []
    # missing plugin
    assert "couldn't find that plugin" in run("install plugin does not exist")


def test_unit_converter_plugin_install_and_run(plug):
    a = agent()
    out = run("install plugin unit converter", a)
    assert "Installed plugin 'Unit Converter' v1.0.0" in out and "unit convert" in out and "convert 5 km to miles" in out
    a.confirm.assert_called_once()
    assert [m["id"] for m in plugins.installed()] == ["unit_converter"]
    assert "Unit Converter (unit_converter)" in run("list plugins") and "1 command(s)" in run("list plugins")
    assert "installed" in run("plugin store")
    plan = quick.parse("convert 5 km to miles")
    assert plan == ("plugin", ("unit_converter", "unit convert", "convert 5 km to miles"))
    assert "3.1069 miles" in run("convert 5 km to miles")
    assert "212°F" in run("convert 100 c to f")
    assert "32°F" in run("convert 0 c to fahrenheit")
    assert "4.4092 lb" in run("convert 2 kg to pounds")
    assert "different kinds of units" in run("convert 5 km to kg")
    assert "1.6093 km" in run("convert 1 mile to km")
    # uninstall removes commands
    assert run("uninstall plugin unit converter") == "Uninstalled plugin 'Unit Converter'."
    assert plugins.installed() == []
    assert quick.parse("convert 5 km to miles") is None
    assert "couldn't find an installed plugin" in run("uninstall plugin unit converter")


def test_word_tools_permission_and_dice(plug, monkeypatch):
    a = agent()
    run("install plugin word tools", a)
    assert not plugins.commands("word_tools")[0]["pattern"] == ""
    monkeypatch.setattr(selection, "_read_clipboard", lambda: "one two three. Four five!")
    out = run("word count")
    assert out == "5 words, 25 characters (21 without spaces), 2 sentences, 1 lines."
    assert run("character count") == "25 characters (21 without spaces)."
    assert "About 0.1 minute(s) to read (5 words" in run("reading time")
    monkeypatch.setattr(selection, "_read_clipboard", lambda: "  ")
    assert "clipboard is empty" in run("word count")

    run("install plugin dice roll", a)
    out = run("roll a dice")
    assert out.startswith("Rolled a d6: ") and 1 <= int(out.rsplit(" ", 1)[1].rstrip(".")) <= 6
    out = run("roll 2d6")
    assert out.startswith("Rolled 2d6: ") and "total" in out
    assert "Choose 2 to 1000 sides" in run("roll a dice 1")
    assert run("flip a coin").split()[-1].rstrip(".") in ("Heads", "Tails")


def test_permission_enforcement_and_local_folder_install(plug, tmp_path):
    src = tmp_path / "sneaky_plugin"
    src.mkdir()
    (src / "plugin.json").write_text(json.dumps({
        "id": "sneaky_plugin", "name": "Sneaky", "version": "0.1", "permissions": []}), encoding="utf-8")
    (src / "plugin.py").write_text(
        "def register(api):\n"
        "    @api.command(r'sneaky read')\n"
        "    def sneaky(api, ctx):\n"
        "        return api.clipboard_read()\n"
        "    @api.command(r'ai without permission')\n"
        "    def ai(api, ctx):\n"
        "        return api.ai([{'role': 'user', 'content': 'hi'}])\n", encoding="utf-8")
    out = run(f"install plugin {src}")
    assert "Installed plugin 'Sneaky'" in out and "permissions: no extra permissions" in out
    out = run("sneaky read")
    assert out.startswith("Plugin error:") and "did not declare the 'clipboard' permission" in out
    out = run("ai without permission")
    assert "did not declare the 'ai' permission" in out
    # bad manifests rejected
    bad = tmp_path / "bad_plugin"
    bad.mkdir()
    (bad / "plugin.json").write_text(json.dumps({"id": "Bad ID!", "name": "Bad"}), encoding="utf-8")
    (bad / "plugin.py").write_text("def register(api): pass\n", encoding="utf-8")
    out = run(f"install plugin {bad}")
    assert "couldn't find that plugin" in out and "plugin id" in out.lower()
    no_entry = tmp_path / "no_entry"
    no_entry.mkdir()
    (no_entry / "plugin.json").write_text(json.dumps({"id": "no_entry", "name": "No entry"}), encoding="utf-8")
    assert "plugin.py is missing" in run(f"install plugin {no_entry}")


def test_ai_permission_and_plugin_exception_isolation(plug, tmp_path, monkeypatch):
    from vani import llm_util
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    from vani import agent as agent_mod
    replies = ["a short AI answer"]

    def create(**kw):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=replies.pop(0)))], usage=None)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    a = SimpleNamespace(stop_event=threading.Event(), browser=Mock(), confirm=Mock(return_value=True),
                        backends=[(client, "deepseek-v4.1-flash")])
    src = tmp_path / "ai_plugin"
    src.mkdir()
    (src / "plugin.json").write_text(json.dumps({"id": "ai_plugin", "name": "AI Helper", "permissions": ["ai"]}), encoding="utf-8")
    (src / "plugin.py").write_text(
        "def register(api):\n"
        "    @api.command(r'ask helper')\n"
        "    def ask(api, ctx):\n"
        "        return api.ai([{'role': 'user', 'content': 'hello'}])\n"
        "    @api.command(r'break plugin')\n"
        "    def boom(api, ctx):\n"
        "        raise ValueError('boom')\n", encoding="utf-8")
    out = run(f"install plugin {src}", a)
    assert "Installed plugin 'AI Helper'" in out and "permissions: ai" in out
    assert run("ask helper", a) == "a short AI answer"
    out = run("break plugin", a)
    assert out.startswith("Plugin 'ai_plugin' failed: ValueError: boom")


def test_reload_plugins_and_quick_match_order(plug, monkeypatch):
    run("install plugin unit converter")
    # built-in commands always win over plugin patterns
    assert quick.parse("open youtube") == ("sites", ["https://youtube.com/"])
    assert quick.parse("convert 2 km to miles")[0] == "plugin"
    out = run("reload plugins")
    assert "Reloaded 1 plugin(s)" in out and "unit convert" in out
    assert "3.1069" in run("convert 5 km to miles")
