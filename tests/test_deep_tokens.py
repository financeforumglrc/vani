"""Token-saving tiers, dynamic tool loading and OpenCode Go client headers."""
import json
import queue
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import agent as agent_mod
from vani import quick


def names(tools):
    return [t["function"]["name"] for t in tools]


def size(prompt, tools):
    return len(prompt) + len(json.dumps(tools, ensure_ascii=False))


# ---------------- tier selection ----------------
@pytest.mark.parametrize("command", [
    "Summarize this page", "What is the heading of this article?", "Explain this",
    "Tell me what this page says", "Read the tab", "What's on this page?",
])
def test_read_only_tier(command):
    prompt, tools = agent_mod.prompt_for(command)
    assert tools is agent_mod.READ_ONLY_TOOLS
    assert set(names(tools)) == {"read_page", "scroll", "finish"} and len(tools) == 3
    assert prompt == agent_mod.READ_ONLY_PROMPT


@pytest.mark.parametrize("command", [
    "read this file", "read this page and click the login button", "read the article then open the comments",
    "summarize the page and copy it", "read this and paste into docs",
])
def test_not_read_only_when_actions_or_files_are_asked(command):
    _, tools = agent_mod.prompt_for(command)
    assert tools is not agent_mod.READ_ONLY_TOOLS


@pytest.mark.parametrize("command", [
    "click the login button", "fill the form and press enter", "go to example.com and type hello",
    "find flights to Delhi and sort by price", "hello", "what can you do?",
])
def test_core_browser_tier(command):
    prompt, tools = agent_mod.prompt_for(command)
    assert tools is agent_mod.CORE_BROWSER_TOOLS
    assert prompt == agent_mod.BROWSER_PROMPT
    n = names(tools)
    for must in ("navigate", "click", "type_text", "press_key", "read_page", "finish", "load_browser_tools", "load_desktop_tools"):
        assert must in n
    for must_not in ("app_open", "terminal_run", "system", "run_js", "write_program", "copy_page", "open_links"):
        assert must_not not in n


@pytest.mark.parametrize("command", [
    "play a game on this page", "collect this table into a new page", "open all videos on this page",
    "compile these tabs into one page", "paste it into Google Docs", "group these tabs by topic",
    "zoom in on the map", "draft a reply to this email",
])
def test_advanced_browser_tier(command):
    prompt, tools = agent_mod.prompt_for(command)
    assert tools is agent_mod.BROWSER_TOOLS
    n = names(tools)
    for must in ("run_js", "write_program", "open_links", "compile_tabs", "copy_page", "load_desktop_tools", "finish"):
        assert must in n
    for must_not in ("app_open", "terminal_run", "system", "find_files"):
        assert must_not not in n


@pytest.mark.parametrize("command", [
    "open notepad and type hello", "set volume to 30", "open VS Code and create a file",
    "run ipconfig in the terminal", "lock the computer", "open my Downloads folder and find invoice.pdf",
    "rename this file", "take a screenshot", "open Filmora",
])
def test_full_desktop_tier(command):
    prompt, tools = agent_mod.prompt_for(command)
    assert tools is agent_mod.TOOLS and prompt == agent_mod.SYSTEM_PROMPT
    n = names(tools)
    for must in ("app_open", "app_click", "terminal_run", "system", "find_files", "finish"):
        assert must in n
    assert "load_browser_tools" not in n and "load_desktop_tools" not in n


def test_spoken_suffix_is_ignored_for_tier_selection():
    prompt, tools = agent_mod.prompt_for("Summarize this page\n(spoken: इस पेज को समझाओ)")
    assert tools is agent_mod.READ_ONLY_TOOLS


def test_estimated_token_savings_are_substantial():
    full_prompt, full_tools = agent_mod.SYSTEM_PROMPT, agent_mod.TOOLS
    core_prompt, core_tools = agent_mod.prompt_for("click the login button")
    adv_prompt, adv_tools = agent_mod.prompt_for("play this game")
    read_prompt, read_tools = agent_mod.prompt_for("Summarize this page")
    full = size(full_prompt, full_tools)
    core, adv, read = size(core_prompt, core_tools), size(adv_prompt, adv_tools), size(read_prompt, read_tools)
    assert core < adv < full
    assert 1 - core / full > 0.55, f"core tier saves {100 * (1 - core / full):.1f}%"
    assert 1 - adv / full > 0.40, f"advanced browser tier saves {100 * (1 - adv / full):.1f}%"
    assert 1 - read / full > 0.90, f"read-only tier saves {100 * (1 - read / full):.1f}%"
    # approximate tokens (4 characters per token) printed for the docs / test log
    print(f"\n[token estimate] full={full // 4} core={core // 4} browser+={adv // 4} read={read // 4}")


def test_local_commands_cost_zero_model_tokens():
    for command in ("open YouTube", "search for laptops on Google", "open notepad", "what time is it",
                    "copy page from tab 1 to tab 2", "game keys left right space", "next tab"):
        assert quick.parse(command) is not None, command


# ---------------- dynamic tool loading ----------------
def _bare_agent():
    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a.browser = Mock()
    a._messages = [{"role": "system", "content": agent_mod.BROWSER_PROMPT}, {"role": "user", "content": "hi"}]
    a._tools = agent_mod.CORE_BROWSER_TOOLS
    return a


def test_load_browser_tools_then_desktop_tools():
    a = _bare_agent()
    msg = a._execute("load_browser_tools", {})
    assert "More Chrome tools" in msg
    assert a._tools is agent_mod.BROWSER_TOOLS
    assert a._messages[0]["content"] == agent_mod.BROWSER_PROMPT
    msg = a._execute("load_desktop_tools", {})
    assert "Windows app" in msg
    assert a._tools is agent_mod.TOOLS
    assert a._messages[0]["content"].startswith(agent_mod.SYSTEM_PROMPT)
    assert "Reply language:" in a._messages[0]["content"]  # default auto-language rule is applied on upgrade


# ---------------- OpenCode Go client ----------------
def test_opencode_client_headers():
    assert agent_mod.opencode_headers(None) is None
    assert agent_mod.opencode_headers("https://api.openai.com/v1") is None
    mock = Mock()
    old = agent_mod.OpenAI
    agent_mod.OpenAI = mock
    try:
        agent_mod.make_client("k", "https://opencode.ai/inference/go/openai/v1", timeout=12, session="deep-abc")
        kw = mock.call_args.kwargs
        assert kw["base_url"] == "https://opencode.ai/inference/go/openai/v1"
        assert kw["timeout"] == 12 and kw["max_retries"] == 0
        assert kw["default_headers"]["x-opencode-session"] == "deep-abc"
        assert kw["default_headers"]["User-Agent"].startswith("Deep-Assistant/")
        mock.reset_mock()
        agent_mod.make_client("k", None, timeout=5)
        assert "default_headers" not in mock.call_args.kwargs
    finally:
        agent_mod.OpenAI = old


def test_agent_uses_its_tier_tools_and_one_session():
    mock = Mock()
    old = agent_mod.OpenAI
    agent_mod.OpenAI = mock
    try:
        a = agent_mod.Agent(Mock(), "k", "deepseek-v4.1-flash", "https://opencode.ai/inference/go/openai/v1")
        headers = mock.call_args.kwargs["default_headers"]
        assert headers["x-opencode-session"].startswith("deep-")
        a._tools = agent_mod.CORE_BROWSER_TOOLS
        a._backend = 0
        a._complete_raw([{"role": "user", "content": "hi"}])
        create = mock.return_value.chat.completions.create.call_args.kwargs
        assert create["tools"] is agent_mod.CORE_BROWSER_TOOLS
        assert create["model"] == "deepseek-v4.1-flash"
    finally:
        agent_mod.OpenAI = old


# ---------------- repeat guard keeps read-only tools honest ----------------
def _tool_call(name, args="{}", call_id="c1"):
    return SimpleNamespace(id=call_id, type="function", function=SimpleNamespace(name=name, arguments=args))


class _FakeLoopBrowser:
    def __init__(self):
        self.reads, self.clicks = 0, 0

    def state(self):
        return "URL: https://example.test/\nVisible interactive elements:\n[1] button \"Go\""

    def _call(self, op, **kw):
        return {"url": "https://example.test/"}

    def label_of(self, element_id):
        return 'button "Go"'

    def read_page(self):
        self.reads += 1
        return "Received: Deep Agent"

    def click(self, element_id):
        self.clicks += 1
        return "Clicked."


def _loop_agent(monkeypatch, browser, responses):
    from vani import usage
    monkeypatch.setattr(usage, "blocked", lambda: "")
    monkeypatch.setattr(usage, "agent_call", lambda *a, **k: 0.0)
    seq = list(responses)

    def create(**kwargs):
        msg = seq.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None)

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    a = agent_mod.Agent.__new__(agent_mod.Agent)
    a.browser, a.model, a.max_steps = browser, "deepseek-v4.1-flash", 6
    a.backends, a.client, a._backend, a._main_failed_at = [(client, a.model)], client, 0, 0.0
    a.smart, a.smart_always = None, False
    a.stop_event, a.inbox, a.history = threading.Event(), queue.Queue(), []
    a.confirm, a.confirm_risky = lambda q: True, False
    a.on_status, a.on_say, a.on_voice = lambda s: None, lambda s: None, None
    return a


def test_repeated_read_page_is_not_blocked(monkeypatch):
    b = _FakeLoopBrowser()
    reads = [SimpleNamespace(content="", tool_calls=[_tool_call("read_page")]),
             SimpleNamespace(content="", tool_calls=[_tool_call("read_page", call_id="c2")]),
             SimpleNamespace(content="", tool_calls=[_tool_call("finish", '{"message": "Received: Deep Agent"}', "c3")])]
    a = _loop_agent(monkeypatch, b, reads)
    ans = a.run("read this page")
    assert b.reads == 2 and ans == "Received: Deep Agent"


def test_repeated_click_is_still_blocked(monkeypatch):
    b = _FakeLoopBrowser()
    arg = '{"id": 1, "irreversible": false}'
    replies = [SimpleNamespace(content="", tool_calls=[_tool_call("click", arg)]),
               SimpleNamespace(content="", tool_calls=[_tool_call("click", arg, "c2")]),
               SimpleNamespace(content="", tool_calls=[_tool_call("finish", '{"message": "Done."}', "c3")])]
    a = _loop_agent(monkeypatch, b, replies)
    assert a.run("click the Go button") == "Done."
    assert b.clicks == 1  # the duplicate click was refused


def test_repeat_ok_tools_are_read_only():
    assert {"read_page", "program_status"} <= agent_mod._REPEAT_OK
    assert not ({"click", "type_text", "navigate", "run_js"} & agent_mod._REPEAT_OK)


def test_deepseek_usage_uses_go_prices(tmp_path, monkeypatch):
    from vani import usage
    monkeypatch.setattr(usage, "LOG", tmp_path / "cost.csv")
    monkeypatch.delenv("VANI_PRICE_AGENT_IN", raising=False)
    monkeypatch.delenv("VANI_PRICE_AGENT_OUT", raising=False)
    usd = usage.agent_call("deepseek-v4.1-flash", 1_000_000, 1_000_000)
    assert abs(usd - 0.75) < 1e-6  # 0.15 input + 0.60 output
    pro = usage.agent_call("deepseek-v4-pro", 1_000_000, 1_000_000)
    assert abs(pro - 2.64) < 1e-6  # 0.66 + 1.98
    generic = usage.agent_call("gpt-6.3-astra", 1_000_000, 100_000)
    assert abs(generic - (2.50 + 1.00)) < 1e-6


def test_free_models_logged_at_zero_and_lower_live_context_guard(tmp_path, monkeypatch):
    from vani import usage
    monkeypatch.setattr(usage, "LOG", tmp_path / "cost.csv")
    for name in ("VANI_PRICE_AGENT_IN", "VANI_PRICE_AGENT_OUT", "VANI_DAILY_BUDGET", "VANI_HOURLY_BUDGET",
                 "VANI_LIVE_HARD_TOKENS"):
        monkeypatch.delenv(name, raising=False)
    # SenseNova public-beta models and OpenRouter ":free" models are free: log $0 instead of the generic rate
    assert usage.agent_call("sensenova-6.9-flash", 1_000_000, 500_000) == 0.0
    assert usage.agent_call("sensenova-6.8-flash-lite", 800_000, 200_000) == 0.0
    assert usage.agent_call("nvidia/nemotron-3.5-super-vl:free", 1_000_000, 100_000) == 0.0
    assert usage.agent_call("deepseek-v4.1-flash", 1_000_000, 1_000_000) == pytest.approx(0.75)
    rows = (tmp_path / "cost.csv").read_text(encoding="utf-8").splitlines()
    assert sum(1 for r in rows if "sensenova-6.9-flash" in r and r.endswith(",0.000000")) == 1
    assert sum(1 for r in rows if ":free" in r and r.endswith(",0.000000")) == 1
    # explicit VANI_PRICE_AGENT_IN/OUT still overrides everything (even the free table)
    monkeypatch.setenv("VANI_PRICE_AGENT_IN", "1")
    monkeypatch.setenv("VANI_PRICE_AGENT_OUT", "2")
    assert usage.agent_call("sensenova-6.9-flash", 1_000_000, 1_000_000) == pytest.approx(3.0)
    monkeypatch.delenv("VANI_PRICE_AGENT_IN"); monkeypatch.delenv("VANI_PRICE_AGENT_OUT")
    # Live context hygiene default is now 18k tokens (unlimited money budget still never blocks voice)
    assert usage.limits()["turn_tokens"] == 18000
    monkeypatch.setenv("VANI_DAILY_BUDGET", "0")
    monkeypatch.setenv("VANI_HOURLY_BUDGET", "0")
    assert usage.blocked() == ""
    assert usage.check_turn({"promptTokenCount": 15000}, 0.01)[0] == "ok"
    action, why = usage.check_turn({"promptTokenCount": 19000}, 0.01)
    assert action == "reset" and "19,000" in why


# ---------------- worker routing helpers ----------------
def _worker_for_router(model="deepseek-v4.1-flash"):
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w.cfg = SimpleNamespace(api_key="k", base_url="https://opencode.ai/inference/go/openai/v1", model=model)
    w._router = None
    w._llm_session = "deep-router-test"
    return w


def test_fast_llm_reasoning_model_gets_output_room(monkeypatch):
    from vani import app as app_mod
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="new"))])
    maker = Mock(return_value=client)
    monkeypatch.setattr(app_mod, "make_client", maker)
    w = _worker_for_router()
    r = w._fast_llm([{"role": "user", "content": "hi"}], 32)
    assert r.choices[0].message.content == "new"
    maker.assert_called_once()
    assert maker.call_args.kwargs["base_url"].endswith("/inference/go/openai/v1")
    assert maker.call_args.kwargs["session"] == "deep-router-test"
    kw = client.chat.completions.create.call_args.kwargs
    assert kw["max_tokens"] >= 256 and kw["reasoning_effort"] == "low"
    assert kw["model"] == "deepseek-v4.1-flash"


def test_fast_llm_other_model_keeps_small_budget(monkeypatch):
    w = _worker_for_router("gemini-3.5-flash-lite")
    w._router = Mock()
    w._router.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="yes"))])
    w._fast_llm([{"role": "user", "content": "hi"}], 32)
    kw = w._router.chat.completions.create.call_args.kwargs
    assert kw["max_tokens"] == 32 and "reasoning_effort" not in kw


def _dispatch_worker(tasks=None):
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w.tasks_lock = w._tasks_lock = threading.Lock()
    w.tasks = tasks if tasks is not None else {}
    w.jobs = queue.Queue()
    w.busy = threading.Event()
    if w.tasks:
        w.busy.set()
    w.bridge = Mock()
    w._router = Mock()
    w.cfg = SimpleNamespace(api_key="k", base_url="https://opencode.ai/inference/go/openai/v1", model="deepseek-v4.1-flash")
    w.request_stop = Mock()
    w._reply = Mock()
    w._route = Mock(return_value=("add", 1))
    return w


def test_dispatch_handles_stop_and_status_locally_without_router():
    w = _dispatch_worker()
    w._dispatch("stop task 2")
    w.request_stop.assert_called_once_with(2)
    w._dispatch("list tasks")
    w._reply.assert_called_once_with("No active tasks.")
    w._router.chat.completions.create.assert_not_called()


def test_dispatch_runs_local_jobs_in_parallel_without_router():
    agent = SimpleNamespace(inbox=queue.Queue())
    w = _dispatch_worker({1: {"command": "read a long article", "agent": agent, "status": "running"}})
    for cmd in ("open youtube", "search for laptops on google", "what time is it", "open notepad",
                "copy page from tab 1 to tab 2", "play this game"):
        w._dispatch(cmd)
        job = w.jobs.get_nowait()
        assert job == ("text", cmd)
    w._router.chat.completions.create.assert_not_called()
    assert w.tasks[1]["agent"].inbox.empty()
    # invalid local command is answered at once instead of paying for a model call
    w._dispatch("copy this and paste into this")
    assert "paste into tab 2" in w._reply.call_args.args[0]
    w._router.chat.completions.create.assert_not_called()


def test_dispatch_still_routes_contextual_tab_commands():
    agent = SimpleNamespace(inbox=queue.Queue())
    w = _dispatch_worker({1: {"command": "read a long article", "agent": agent, "status": "running"}})
    w._dispatch("scroll down")
    w._route.assert_called_once()
    assert agent.inbox.get_nowait() == "scroll down"


def test_request_stop_drops_cancelled_queued_tasks():
    from vani.app import Worker
    w = Worker.__new__(Worker)
    w._tasks_lock = threading.Lock()
    w.mouth = Mock()
    w.jobs = queue.Queue()
    w.busy = threading.Event()
    w.busy.set()
    w.bridge = Mock()
    w._answer_ev = threading.Event()
    w._answer = None
    running_agent = SimpleNamespace(stop_event=threading.Event(), browser=Mock(), inbox=queue.Queue(), _action_js=0)
    queued_agent = SimpleNamespace(stop_event=threading.Event(), browser=Mock(), inbox=queue.Queue())
    queued_agent.inbox.put("follow-up")
    future = Mock()
    future.cancel.return_value = True
    w.tasks = {1: {"command": "one", "agent": running_agent, "status": "running"},
               2: {"command": "two", "agent": queued_agent, "status": "queued", "future": future}}
    w.agent = running_agent
    w.request_stop(None)
    future.cancel.assert_called_once()
    assert set(w.tasks) == {1}
    assert w.tasks[1]["status"] == "stopping"
    assert running_agent.stop_event.is_set() and queued_agent.stop_event.is_set()
    assert w.jobs.get_nowait() == ("text", "follow-up")
    assert w.busy.is_set() and w.bridge.done.emit.call_count == 0

    # stopping the last running task: once its worker thread cleans up, idle is announced
    future2 = Mock()
    future2.cancel.return_value = True
    w.tasks = {3: {"command": "three", "agent": queued_agent, "status": "queued", "future": future2}}
    w.request_stop(None)
    assert not w.tasks and not w.busy.is_set()
    w.bridge.state.emit.assert_called_with("idle")
    w.bridge.done.emit.assert_called_once()
