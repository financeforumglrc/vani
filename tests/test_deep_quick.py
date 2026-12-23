"""Offline checks for Deep's zero-token local command engine."""
import threading
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from vani import launch, quick


# ---------------- sites ----------------
@pytest.mark.parametrize("text, expected", [
    ("open YouTube", ["https://youtube.com/"]),
    ("YouTube kholo", ["https://youtube.com/"]),
    ("Hey Deep, open YouTube", ["https://youtube.com/"]),
    ("open youtube and github", ["https://youtube.com/", "https://github.com/"]),
    ("open my website example.com", ["https://example.com/"]),
    ("open github.com/trending", ["https://github.com/trending"]),
    ("open google dot com", ["https://google.com/"]),
    ("visit opencode.ai", ["https://opencode.ai/"]),
])
def test_open_sites(text, expected):
    assert quick.parse(text) == ("sites", expected)


@pytest.mark.parametrize("text", ["open not a site", "open http://localhost", "open youtube and not a site", "open "])
def test_open_sites_rejects_non_domains(text):
    assert quick.parse(text) is None


# ---------------- search ----------------
@pytest.mark.parametrize("text, prefix, query", [
    ("search for laptops on Google", "https://www.google.com/search?q=laptops", "laptops"),
    ("search laptops on google", "https://www.google.com/search?q=laptops", "laptops"),
    ("google best laptops 2026", "https://www.google.com/search?q=best+laptops+2026", "best laptops 2026"),
    ("search for best laptops", "https://www.google.com/search?q=best+laptops", "best laptops"),
    ("search YouTube for cricket highlights", "https://www.youtube.com/results?search_query=cricket+highlights", "cricket highlights"),
    ("open YouTube and search for lofi songs", "https://www.youtube.com/results?search_query=lofi+songs", "lofi songs"),
    ("play lofi songs on YouTube", "https://www.youtube.com/results?search_query=lofi+songs", "lofi songs"),
    ("find shoes on Flipkart", "https://www.flipkart.com/search?q=shoes", "shoes"),
    ("search flipkart for shoes", "https://www.flipkart.com/search?q=shoes", "shoes"),
    ("search wikipedia for Alan Turing", "https://en.wikipedia.org/w/index.php?search=alan+turing", "alan turing"),
    ("look up opencode on github", "https://github.com/search?q=opencode", "opencode"),
    ("open youtube.com and search for cricket", "https://www.youtube.com/results?search_query=cricket", "cricket"),
])
def test_search_urls(text, prefix, query):
    kind, (label, url, q) = quick.parse(text)
    assert kind == "search"
    assert url == prefix
    assert q == query
    assert label


def test_search_too_long_is_rejected_without_a_url():
    kind, msg = quick.parse("search for " + "x" * 250)
    assert kind == "invalid" and "too long" in msg


# ---------------- launch allow-list ----------------
@pytest.mark.parametrize("text, kind", [
    ("open notepad", "notepad"), ("start calculator", "calculator"), ("open File Explorer", "explorer"),
    ("open my downloads folder", "downloads"), ("open Task Manager", "taskmgr"),
    ("open Command Prompt", "terminal"), ("launch PowerShell", "terminal"),
    ("open VS Code", "vscode"), ("open Visual Studio Code", "vscode"),
    ("open Windows Settings", "settings"), ("open Microsoft Excel", "excel"),
    ("launch Paint", "paint"), ("open Edge", "edge"), ("Hey Deep, open Notepad", "notepad"),
])
def test_launch_apps(text, kind):
    assert launch.request(text) == kind
    assert quick.parse(text) == ("launch", kind)


@pytest.mark.parametrize("text", [
    "open notepad and type hello", "open camera settings", "open a new tab", "open youtube",
    "open my project folder in VS Code", "don't open notepad", "open settings in Chrome",
    "open camera settings in windows", "take a picture", "look at me",
])
def test_launch_negatives(text):
    assert launch.request(text) is None


def test_launch_notepad_verification(monkeypatch):
    popen = Mock()
    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    monkeypatch.setattr(launch, "_which", lambda *a: r"C:\Windows\System32\notepad.exe")
    monkeypatch.setattr(launch, "_wait_process", lambda names, timeout=6.0: "notepad.exe" in names)
    assert launch.launch("notepad") == "Notepad is open."
    assert popen.call_args.args[0][0].endswith("notepad.exe")


def test_launch_missing_app(monkeypatch):
    monkeypatch.setattr(launch, "_which", lambda *a: None)
    assert "couldn't find" in launch.launch("vscode")


def test_launch_camera_uri_and_check(monkeypatch):
    started = Mock()
    monkeypatch.setattr(launch.os, "startfile", started, raising=False)
    monkeypatch.setattr(launch, "_process_names", lambda: {"windowscamera.exe", "chrome.exe"})
    assert launch.launch("camera") == "Windows Camera is running."
    started.assert_called_once_with("microsoft.windows.camera:")


def test_launch_downloads_command(monkeypatch):
    popen = Mock()
    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    monkeypatch.setattr(launch, "_which", lambda *a: r"C:\Windows\explorer.exe")
    monkeypatch.setattr(launch, "_wait_process", lambda names, timeout=6.0: True)
    assert "Downloads" in launch.launch("downloads")
    assert popen.call_args.args[0][1] == "shell:Downloads"


# ---------------- time and date ----------------
def test_local_time_and_date(monkeypatch):
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 20, 21, 5, 0)

    monkeypatch.setattr(quick, "datetime", FakeDT)
    assert quick.parse("what time is it") == ("answer", "It's 9:05 PM.")
    assert quick.parse("time kya hai") == ("answer", "It's 9:05 PM.")
    assert quick.parse("Hey Deep, what's the time?") == ("answer", "It's 9:05 PM.")
    assert quick.parse("what's today's date") == ("answer", "Today is Sunday, 20 December 2026.")
    assert quick.parse("aaj kya din hai") == ("answer", "Today is Sunday, 20 December 2026.")


# ---------------- copy / paste between tabs ----------------
@pytest.mark.parametrize("text, expected", [
    ("copy page from tab 1 to tab 2", (True, 1, 2)),
    ("copy selected text from tab 2 and paste it into tab 3", (False, 2, 3)),
    ("copy the selection from tab 1 into tab 2", (False, 1, 2)),
    ("copy this and paste into tab 2", (False, None, 2)),
    ("copy selected text and paste it into tab 2", (False, None, 2)),
    ("copy from tab one to tab two", (False, 1, 2)),
    ("copy tab 1 to tab 2", (False, 1, 2)),
    ("copy all text from tab 1 and paste in tab 2", (True, 1, 2)),
    ("copy this and paste it to tab four", (False, None, 4)),
])
def test_transfer_parsing(text, expected):
    assert quick.parse(text) == ("transfer", expected)


@pytest.mark.parametrize("text", [
    "copy this and paste into this", "copy page from tab 1 to tab 1", "copy page from tab 0 to tab 2",
    "copy page from tab 100 to tab 2",
])
def test_transfer_invalid(text):
    kind, msg = quick.parse(text)
    assert kind == "invalid" and msg


# ---------------- tab controls and games ----------------
@pytest.mark.parametrize("text, plan", [
    ("reload this page", ("tab", ("reload",))),
    ("refresh", ("tab", ("reload",))),
    ("go back", ("tab", ("back",))),
    ("new tab", ("tab", ("new",))),
    ("close this tab", ("tab", ("close",))),
    ("next tab", ("tab", ("next",))),
    ("previous tab", ("tab", ("prev",))),
    ("switch to tab 3", ("tab", ("goto", 3))),
    ("scroll down", ("tab", ("scroll", "down"))),
    ("scroll up", ("tab", ("scroll", "up"))),
    ("zoom in", ("tab", ("zoom", "in"))),
    ("zoom out a bit", ("tab", ("zoom", "out"))),
])
def test_tab_commands(text, plan):
    assert quick.parse(text) == plan


def test_switch_tab_invalid_number():
    kind, msg = quick.parse("switch to tab 0")
    assert kind == "invalid" and "tab number" in msg


@pytest.mark.parametrize("text, expected", [
    ("play this game", ()),
    ("play that game", ()),
    ("play this game for me", ()),
    ("play 2048", ()),
    ("play snake for me", ()),
    ("play breakout", ()),
    ("game keys left up right space w", ("arrowleft", "arrowup", "arrowright", "space", "w")),
    ("press keys jump enter a", ("space", "enter", "a")),
])
def test_game_commands(text, expected):
    assert quick.parse(text) == ("game", expected)


def test_tic_tac_toe_is_now_deep_s_own_interactive_game():
    # since 0.12.2 tic-tac-toe opens Deep's own board and she plays back (the old browser page needed an open tab)
    assert quick.parse("play tic tac toe") == ("play", ("start", "tic", ""))
    assert quick.parse("zero kata") == ("play", ("start", "tic", ""))


def test_game_keys_invalid():
    kind, msg = quick.parse("game keys left banana")
    assert kind == "invalid" and "arrow" in msg
    assert quick.parse("play this") is None


def test_stop_list_status():
    assert quick.parse("stop task 2") == ("stop", 2)
    assert quick.parse("stop everything") == ("stop", None)
    assert quick.parse("list tasks") == ("status", None)


# ---------------- quick.run with fake browsers ----------------
class FakeSiteBrowser:
    def __init__(self, fail_on=None):
        self.urls, self.fail_on = [], fail_on

    def new_tab(self, url):
        self.urls.append(url)
        return "FAILED: nope" if url == self.fail_on else f"Opened {url}"


def agent_for(browser):
    return SimpleNamespace(browser=browser, stop_event=threading.Event(), confirm=Mock(return_value=True))


def test_run_sites_and_search():
    b = FakeSiteBrowser()
    a = agent_for(b)
    assert quick.run(quick.parse("open YouTube and GitHub"), a) == "Opened youtube.com, github.com in Chrome."
    assert quick.run(quick.parse("search for laptops on Google"), a) == "Opened a Google search for 'laptops' in Chrome."
    assert b.urls == ["https://youtube.com/", "https://github.com/", "https://www.google.com/search?q=laptops"]


def test_run_sites_partial_failure():
    b = FakeSiteBrowser(fail_on="https://github.com/")
    a = agent_for(b)
    assert quick.run(quick.parse("open YouTube and GitHub"), a) == "Opened 1 tabs. The next address failed."


def test_run_stopped_before_start():
    a = agent_for(FakeSiteBrowser())
    a.stop_event.set()
    assert quick.run(quick.parse("open YouTube"), a) == "Stopped."


def test_run_launch_uses_launch(monkeypatch):
    with patch.object(launch, "launch", return_value="Notepad is open.") as launched:
        a = agent_for(Mock())
        assert quick.run(quick.parse("open notepad"), a) == "Notepad is open."
        launched.assert_called_once_with("notepad")
        a.browser.new_tab.assert_not_called()


class FakeChrome:
    def __init__(self, busy=False):
        self.tabs = [{"id": 11, "index": 0, "url": "https://a.test/"}, {"id": 22, "index": 1, "url": "https://b.test/"},
                     {"id": 33, "index": 2, "url": "https://c.test/"}]
        self.active, self.calls, self.busy, self._mine = 11, [], busy, {11}
        self._tl_tab = None

    def tab_in_use(self, tid):
        return self.busy

    def _call_raw(self, op, **kw):
        self.calls.append((op, kw))
        if op == "tabs":
            return {"active": self.active, "tabs": [dict(t) for t in self.tabs]}
        if op == "close":
            self.tabs = [t for t in self.tabs if t["id"] not in kw["tabIds"]]
            self.active = self.tabs[0]["id"] if self.tabs else None
            return {}
        if op == "cdp":
            return {"result": {"value": "ok"}}
        return {}

    def _call(self, op, **kw):
        self.calls.append((op, kw))
        if op == "activate":
            self.active = kw["tabId"]
        return {}

    def _front(self):
        self.calls.append(("front", {}))

    def _cdp(self, method, params=None, tab_id=None):
        self.calls.append(("cdp", {"method": method, "params": params or {}}))
        return {}

    def new_tab(self, *a):
        return "Opened a new tab."

    def go_back(self):
        return "Went back."

    def scroll(self, d):
        return f"Scrolled {d}."

    def zoom(self, d):
        return f"Zoomed {d}."


def test_tab_actions_extension():
    b = FakeChrome()
    a = agent_for(b)
    assert quick.run(quick.parse("next tab"), a) == "Switched to tab 2."
    assert b.active == 22
    assert quick.run(quick.parse("next tab"), a) == "Switched to tab 3."
    assert quick.run(quick.parse("next tab"), a) == "Switched to tab 1."  # wraps around
    assert quick.run(quick.parse("previous tab"), a) == "Switched to tab 3."
    assert quick.run(quick.parse("switch to tab 2"), a) == "Switched to tab 2."
    assert b.active == 22
    assert quick.run(quick.parse("switch to tab 9"), a) == "There is no tab 9."
    assert quick.run(quick.parse("reload this page"), a) == "Reloaded this page."
    assert any(c[0] == "cdp" and c[1].get("method") == "Page.reload" for c in b.calls)
    assert quick.run(quick.parse("scroll up"), a) == "Scrolled up."
    assert quick.run(quick.parse("zoom in"), a) == "Zoomed in."
    assert quick.run(quick.parse("close this tab"), a) == "Closed tab 2."
    assert [t["id"] for t in b.tabs] == [11, 33]


def test_tab_action_refuses_busy_tab():
    b = FakeChrome(busy=True)
    a = agent_for(b)
    assert "busy" in quick.run(quick.parse("close this tab"), a)
    assert "busy" in quick.run(quick.parse("previous tab"), a)
    assert "busy" in quick.run(quick.parse("reload this page"), a)
    assert "busy" in quick.run(quick.parse("scroll up"), a)
    assert len(b.tabs) == 3


# ---------------- transfer safety ----------------
class FakeBridge:
    def __init__(self, page_text="Hello from Deep", tabs=None, busy=False):
        self.tabs = tabs if tabs is not None else [
            {"id": 11, "index": 0, "title": "One", "url": "https://one.test/"},
            {"id": 22, "index": 1, "title": "Two", "url": "https://two.test/"}]
        self.active, self.page_text, self.busy, self.cdp = 11, page_text, busy, []

    def tab_in_use(self, tid):
        return self.busy

    def _call_raw(self, op, **kw):
        if op == "tabs":
            return {"active": self.active, "tabs": [dict(t) for t in self.tabs]}
        if op == "cdp":
            self.cdp.append(kw)
            expr = kw.get("params", {}).get("expression", "")
            if "setRangeText" in expr or "insertText" in expr:
                return {"result": {"value": True}}
            if "querySelector('main')" in expr:
                return {"result": {"value": self.page_text}}
            return {"result": {"value": self.page_text}}
        return {}


def transfer_agent(browser, answer=True):
    a = agent_for(browser)
    a.confirm = Mock(return_value=answer)
    return a


def test_transfer_success_whole_page_never_sends():
    b = FakeBridge()
    a = transfer_agent(b)
    out = quick.run(quick.parse("copy page from tab 1 to tab 2"), a)
    assert out == "Pasted 15 characters into tab 2. I didn't press Send."
    assert a.confirm.call_count == 1
    pasted = [c for c in b.cdp if "setRangeText" in c["params"]["expression"]]
    assert len(pasted) == 1
    script = pasted[0]["params"]["expression"]
    assert "Hello from Deep" in script and "https://two.test/" in script
    assert "Enter" not in script and ".submit(" not in script and "execCommand('paste')" not in script


def test_transfer_from_active_tab_when_source_omitted():
    b = FakeBridge()
    a = transfer_agent(b)
    out = quick.run(quick.parse("copy this and paste into tab 2"), a)
    assert out.startswith("Pasted 15 characters into tab 2")
    assert "from tab 1 (" in a.confirm.call_args.args[0]


def test_transfer_declined():
    b = FakeBridge()
    a = transfer_agent(b, answer=False)
    assert quick.run(quick.parse("copy page from tab 1 to tab 2"), a) == "Cancelled. Nothing was pasted."
    assert not any("setRangeText" in c["params"]["expression"] for c in b.cdp)


def test_transfer_refuses_secret_and_empty_and_busy():
    a = transfer_agent(FakeBridge(page_text="password=supersecret"))
    assert "may include a secret" in quick.run(quick.parse("copy page from tab 1 to tab 2"), a)
    a = transfer_agent(FakeBridge(page_text="   "))
    assert "Select the source text" in quick.run(quick.parse("copy page from tab 1 to tab 2"), a)
    a = transfer_agent(FakeBridge(busy=True))
    assert "busy" in quick.run(quick.parse("copy page from tab 1 to tab 2"), a)


def test_transfer_bad_tabs():
    tabs = [{"id": 11, "index": 0, "url": "chrome://extensions"}, {"id": 22, "index": 1, "url": "https://two.test/"}]
    a = transfer_agent(FakeBridge(tabs=tabs))
    assert quick.run(quick.parse("copy page from tab 1 to tab 2"), a) == "Choose two open website tabs in this window, starting at 1."
    a = transfer_agent(FakeBridge())
    assert quick.run(quick.parse("copy page from tab 1 to tab 5"), a) == "Choose two open website tabs in this window, starting at 1."
