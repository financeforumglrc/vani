"""0.44.0 — Long comprehensive tasks + casual, speak-less/do-more assistant.

* PC agent: 80-step default budget with one automatic 2x extension while it is making progress, no early
  "finish within the next few steps" nudge; long-task prompt (complete every chained stage: open → search →
  switch to Agent mode → write/find → wait for output → download → attach/send to named contact).
* New browser tools: `wait` (seconds / wait for visible text) and `upload_file` (attach a local file to a file input
  via Playwright set_input_files or CDP DOM.setFileInputFiles); find_files locates the downloaded file.
* Live voice + reply language + phone planner: casual Hinglish (tu/tum, no formal aap/ji/boliye/karoon), ONE short
  sentence (2-8 words), no "Theek hai / Han ji / Vo / Okay" filler, "Hi, bolo." for hello, stay silent on songs/chat,
  do more talk less, pass a whole multi-stage chain in ONE start_task with every step + contact preserved.
APK stays 0.33.0 (15)."""
from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import vani
from vani import agent as agent_mod, android_agent, config, conversation, language, providers
from vani import browser as browser_mod, everyday_chrome as ec_mod


def test_version_0360_and_apk_unchanged():
    assert vani.__version__ == "0.44.0" and providers.VERSION == "0.44.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.44.0"
    assert '#define AppVersion "0.44.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.33.0" and meta["versionCode"] == "20"
    assert Path("assets/DeepPhone.apk").stat().st_size == 492843
    assert 'max_steps=int(env("VANI_MAX_STEPS", "80"))' in Path("vani/config.py").read_text(encoding="utf-8")
    assert "VANI_MAX_STEPS=80" in Path(".env.example").read_text(encoding="utf-8")


def test_long_task_prompts_and_tools():
    full = agent_mod.SYSTEM_PROMPT
    for marker in ("LONG TASK = ONE JOB", "open Chrome", "Agent mode", "research paper", "wait for the output",
                   "download the file", "contact the user named", "wait (seconds up to 60", "find_files",
                   "upload_file", "load_desktop_tools", "ONE short casual Hinglish sentence", "never formal",
                   "Theek hai", "Han ji", "Vo"):
        assert marker in full, marker
    br = agent_mod.BROWSER_PROMPT
    for marker in ("LONG TASK = ONE JOB", "Agent mode", "wait (or wait for_text)", "find_files", "upload_file",
                   "ONE short casual Hinglish sentence", "never start with \"Theek hai\""):
        assert marker in br, marker
    names = [t["function"]["name"] for t in agent_mod.TOOLS]
    assert names[-1] == "finish" and "wait" in names and "upload_file" in names
    bnames = [t["function"]["name"] for t in agent_mod.BROWSER_TOOLS]
    assert "wait" in bnames and "upload_file" in bnames and "find_files" not in bnames
    assert "wait" not in [t["function"]["name"] for t in agent_mod.CORE_BROWSER_TOOLS]
    assert "wait" in agent_mod._REPEAT_OK
    cmd = ("first of all open Chrome search almarena then switch to agent mode and then write find a research "
           "paper and then when the output is ready download the file and then send the file to my contact Rahul")
    prompt, tools = agent_mod.prompt_for(cmd)
    assert prompt == agent_mod.SYSTEM_PROMPT and tools is agent_mod.TOOLS
    tnames = [t["function"]["name"] for t in tools]
    assert {"wait", "upload_file", "find_files", "navigate", "click", "type_text", "finish"} <= set(tnames)
    # no early "finish soon" nudge; milestone checkpoint + auto-extension exist
    assert "Finish within the next" not in full and "Finish within the next" not in br
    src = Path("vani/agent.py").read_text(encoding="utf-8")
    assert "Finish within the next" not in src and "[long task checkpoint]" in src
    assert "hard_limit = steps_limit + max(20, steps_limit)" in src
    assert "long task: step budget extended to" in src
    assert "self._failed) < 8" in src
    # wait timings live in _execute with bounded 60s + for_text polling; upload validates the path and calls browser
    assert 'if name == "wait":' in src and 'if name == "upload_file":' in src
    ec = Path("vani/everyday_chrome.py").read_text(encoding="utf-8")
    assert "def upload_file(" in ec and 'self._cdp("DOM.setFileInputFiles"' in ec and "Runtime.releaseObject" in ec
    bsrc = Path("vani/browser.py").read_text(encoding="utf-8")
    assert "def upload_file(" in bsrc and "set_input_files(str(p)" in bsrc


def test_casual_speak_less_do_more_prompts():
    sys = conversation.SYSTEM
    for marker in ("LONG TASKS", "call start_task ONCE", "COMPLETE chain", "never shorten, split or drop",
                   "Do more, talk less".upper(), "NEVER formal", "tu/tum", '"Theek hai", "Han ji", "Vo", "Okay", "Sure"',
                   '"Hi, bolo."', "singing, abuse", "stay completely silent", "fluent bilingual friend",
                   "Never repeat a transcription mistake", "clarifying question"):
        assert marker in sys, marker
    setup = conversation.Conversation("k", "m", "Kore", on_tool=lambda n, a: {})._setup()["setup"]
    stext = setup["systemInstruction"]["parts"][0]["text"]
    assert "Hi, bolo." in stext and "Chalu hai." in stext and "one call, whole chain" in stext
    assert "always address him as Deepanshu".lower() in stext.lower() and "formal aap/ji" in stext
    h = language.reply_language_instruction("hinglish")
    for marker in ("ALWAYS reply in short, friendly Hinglish", "fluent", "bilingual", "tech", "word-for-word",
                   "tu/tum", "aap, ji, boliye, karoon, dijiye", "Theek hai", "ONE short sentence"):
        assert marker in h, marker
    assert "formal" in language.reply_language_instruction("auto") and "Hinglish" in language.reply_language_instruction("auto")
    assert "Devanagari" in language.reply_language_instruction("hindi") and "bookish" in language.reply_language_instruction("hindi")
    en = language.reply_language_instruction("english")
    assert "conversational" in en and "contractions" in en and "Okay" in en
    ph = android_agent.SYSTEM_PROMPT
    for marker in ("casual Hinglish sentence", "tu/tum", "NEVER formal aap/ji/boliye/karoon/dijiye",
                   '"Hi, bolo."', "Do more, talk less", "Multi-step/long requests", "Be QUIET while working"):
        assert marker in ph, marker


def test_wait_and_upload_file_tool_execution(tmp_path, monkeypatch):
    a = agent_mod.Agent.__new__(agent_mod.Agent)

    class FakePage:
        def __init__(self):
            self.texts = ["loading 10%", "loading 50%", "Output ready! Download"]
            self.n = 0

        def read_page(self):
            t = self.texts[min(self.n, len(self.texts) - 1)]
            self.n += 1
            return t

    fake = FakePage()
    uploaded = []

    class FakeBrowser:
        def read_page(self):
            return fake.read_page()

        def upload_file(self, path, element_id=None):
            uploaded.append((path, element_id))
            return f"Attached file: {Path(path).name}."

    a.browser = FakeBrowser()
    t0 = __import__("time").time()
    out = agent_mod.Agent._execute(a, "wait", {"seconds": 2, "for_text": "output ready"})
    assert out.startswith("Found 'output ready' after") and __import__("time").time() - t0 < 1.8
    assert agent_mod.Agent._execute(a, "wait", {"seconds": 0.3, "for_text": "never-there"}).startswith(
        "'never-there' not seen after 0.3 s")
    assert agent_mod.Agent._execute(a, "wait", {"seconds": 0.2}) == "Waited 0.2 s. Check the new state."
    f = tmp_path / "Research Paper.pdf"
    f.write_bytes(b"%PDF-1.4 fake")
    res = agent_mod.Agent._execute(a, "upload_file", {"path": str(f), "id": 12})
    assert res == "Attached file: Research Paper.pdf." and uploaded == [(str(f.resolve()), 12)]
    miss = agent_mod.Agent._execute(a, "upload_file", {"path": str(tmp_path / "nope.pdf")})
    assert miss.startswith("FAILED: file nahi mili")
    assert agent_mod.Agent._execute(a, "upload_file", {"path": ""}).startswith("FAILED: path chahiye")
    a.browser = SimpleNamespace()  # no upload_file
    assert "upload_file available nahi" in agent_mod.Agent._execute(a, "upload_file", {"path": str(f)})


def test_everyday_chrome_upload_file_uses_cdp_file_input(tmp_path, monkeypatch):
    ec = ec_mod.EverydayChrome.__new__(ec_mod.EverydayChrome)
    f = tmp_path / "paper.pdf"
    f.write_bytes(b"%PDF-1.4")
    calls = []

    def fake_cdp(method, params=None, tab_id=None):
        calls.append((method, dict(params or {})))
        if method == "Runtime.evaluate":
            expr = (params or {}).get("expression", "")
            if "file" in expr:
                return {"result": {"type": "object", "objectId": "obj-file-1"}}
            return {"result": {"type": "object", "objectId": "obj-other"}}
        return {}

    monkeypatch.setattr(ec, "_front", lambda: None)
    monkeypatch.setattr(ec, "_cdp", fake_cdp)
    monkeypatch.setattr(ec, "_wait_loaded", lambda *a, **k: None)
    monkeypatch.setattr(ec, "_wf", lambda *a, **k: None)
    out = ec.upload_file(str(f))
    assert out == "Attached file: paper.pdf."
    methods = [m for m, _ in calls]
    assert "Runtime.evaluate" in methods and "DOM.setFileInputFiles" in methods
    setcall = [p for m, p in calls if m == "DOM.setFileInputFiles"][0]
    assert setcall == {"files": [str(f)], "objectId": "obj-file-1"}
    assert "Runtime.releaseObject" in methods
    assert ec.upload_file(str(tmp_path / "missing.pdf")).startswith("FAILED: file nahi mili")
    # no object -> clear message telling the user to open Attach first
    monkeypatch.setattr(ec, "_cdp", lambda method, params=None, tab_id=None: {})
    nope = ec.upload_file(str(f))
    assert nope.startswith("FAILED: page par file input nahi mila") and "Attach/Upload" in nope


def test_long_task_step_budget_extends_and_finishes(monkeypatch, tmp_path):
    # isolate external collaborators touched by Agent.run
    monkeypatch.setattr("vani.launch.request", lambda *a, **k: "")
    monkeypatch.setattr("vani.vault.default_vault", lambda: SimpleNamespace(context_for=lambda q: ""))
    monkeypatch.setattr("vani.owner.context_for", lambda q: "")
    monkeypatch.setattr("vani.owner.owner_block", lambda: "")
    monkeypatch.setattr("vani.context.current_context", lambda b: "")
    monkeypatch.setattr("vani.second_brain.search_context", lambda q: "")
    monkeypatch.setattr("vani.dashboard.record_tool", lambda *a, **k: None)
    monkeypatch.setattr("vani.metrics.first_action", lambda *a, **k: None)

    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a.browser = SimpleNamespace(state=lambda: "URL: https://example.test/page", bridge_fallback=False, link=None,
                                _call=lambda *args, **k: {"url": "https://example.test/page"},
                                label_of=lambda i: "", read_page=lambda: "ok")
    a.max_steps = 15
    a.on_status = lambda s: None
    a.on_say = lambda s: None
    a.confirm = lambda q: False
    a.confirm_risky = False
    a.stop_event = threading.Event()
    a.inbox = queue.Queue()
    a.history = []
    a.task_id = 0
    a.custom_instructions = ""
    a.reply_language = "hinglish"
    a.smart = None
    a.smart_always = False
    a.smart = None
    a._smart_on = False
    a.smart = None
    a.backends = [(None, "test-model")]
    a.client = a.backends[0][0]
    a._backend = 0
    a._main_failed_at = 0.0
    a.model = "test-model"
    a._app_in = ""
    a._app_steps = []
    a._unverified = []
    a._failed = []
    a._last_js = None
    a._action_js = 0
    a._used_skill = False
    a._visits = {}
    a._opened_links = False
    a._clicked_on = None
    a._pending_image = ""
    a.tools_used = []
    a.steps_run = 0
    a.last_error = ""
    a.cached_tokens = 0
    seen = []
    counter = {"n": 0}

    def fake_complete(messages):
        counter["n"] += 1
        notes = [m.get("content") for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
        seen.append((counter["n"], notes))
        if counter["n"] <= 15:
            return _resp_tool("read_page", {}, f"t{counter['n']}")
        if counter["n"] == 16:
            assert any("[long task checkpoint]" in n for n in notes)
            assert any("The task is not finished yet" in n for n in notes)
            assert not any("Finish within the next" in n for n in notes)
        return _resp_tool("finish", {"message": "Ho gaya — file Rahul ko bhej di."}, f"t{counter['n']}")

    a._complete = fake_complete
    a._execute_traced = lambda name, args: "Read the page." if name == "read_page" else str(args)
    cmd = ("first open Chrome search almarena then switch to agent mode then find a research paper and when the "
           "output is ready download the file and send it to my contact Rahul")
    ans = agent_mod.Agent.run.__wrapped__(a, cmd) if hasattr(agent_mod.Agent.run, "__wrapped__") else agent_mod.Agent.run(a, cmd)
    assert ans == "Ho gaya — file Rahul ko bhej di."
    assert counter["n"] == 16 and a.steps_run == 16
    all_notes = "\n".join(n for _, notes in seen for n in notes)
    assert "[long task checkpoint]" in all_notes
    assert "[note] The task is not finished yet" in all_notes
    assert "Finish within the next" not in all_notes
    assert "[note] The task is not finished yet" not in "\n".join(seen[0][1])  # extension note only after the limit


def _resp_tool(name, args, call_id):
    tc = SimpleNamespace(id=call_id, function=SimpleNamespace(name=name, arguments=json.dumps(args)))
    msg = SimpleNamespace(content="", tool_calls=[tc], reasoning_content=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)
