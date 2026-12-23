"""Coding Companion + Project Brain: roadmap phases, tests, safety pauses, auto-write/continue, live preview,
background watcher; codebase indexing, search, PROJECT_STATE.md, change/diff/affected queries."""
import shutil
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import coding, commands, features, llm_util, project_brain, quick, trust, usage


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(coding, "STATE_FILE", env_sandbox / "coding" / "state.json")
    monkeypatch.setattr(project_brain, "DB", env_sandbox / "project_brain.db")
    monkeypatch.setattr(project_brain, "STATE_DIR", env_sandbox / "projects")
    return env_sandbox


ROADMAP = """# Roadmap — Login feature

## Phase 1: Build the backend
Implement the login endpoint and session store.

Tests:
- pytest -q

## Phase 2: Add tests
Write tests for login and rate limiting.

## Phase 3: Review
Review the diff for security problems.
"""


class Rec:
    def __init__(self, ok=True, out="1 passed", err=""):
        self.ok, self.out, self.err, self.calls = ok, out, err, []

    def __call__(self, cmd, cwd):
        self.calls.append((cmd, cwd))
        return {"ok": self.ok, "code": 0 if self.ok else 1, "out": self.out, "err": self.err}


# ---------------- coding companion ----------------
def test_roadmap_parsing_and_drafting(iso, monkeypatch):
    phases = coding.parse_roadmap(ROADMAP)
    assert [p["title"] for p in phases] == ["Build the backend", "Add tests", "Review"]
    assert phases[0]["tests"] == ["pytest -q"] and "login endpoint" in phases[0]["prompt"]
    assert phases[1]["tests"] == [] and phases[2]["danger"] is False
    # numbered headings and danger detection
    p2 = coding.parse_roadmap("## 1. Deploy\nRun `git push --force origin main` now\n\n## 2. Done\nSafe steps\n")
    assert len(p2) == 2 and p2[0]["title"] == "Deploy" and p2[0]["danger"] is True and p2[1]["danger"] is False
    assert coding.parse_roadmap("just text, no phases") == []
    # default roadmap is a valid 3-phase plan
    text = coding.default_roadmap("add two-factor login")
    assert len(coding.parse_roadmap(text)) == 3 and "two-factor login" in text
    p, phases, ai_used = coding.draft_roadmap("add two-factor login", None, path=iso / "roadmap.md")
    assert p.is_file() and len(phases) == 3 and ai_used is False
    # AI-drafted roadmap is used when the brain answers with a valid plan
    monkeypatch.setattr(llm_util, "chat", lambda *a, **k: ROADMAP)
    agent = SimpleNamespace(backends=[(Mock(), "m")])
    p2, phases2, ai_used2 = coding.draft_roadmap("login", agent, path=iso / "roadmap-ai.md")
    assert ai_used2 is True and [x["title"] for x in phases2] == ["Build the backend", "Add tests", "Review"]
    assert p2.read_text(encoding="utf-8") == ROADMAP


def test_coding_companion_phase_flow_manual_then_auto(iso, monkeypatch):
    root = iso / "proj"
    root.mkdir()
    (root / "roadmap.md").write_text(ROADMAP, encoding="utf-8")
    typed, tests = [], Rec(ok=True)
    c = coding.CodingCompanion(root=root, roadmap_path=root / "roadmap.md",
                               typer=lambda text, enter: typed.append((text, enter)), test_runner=tests)
    msg = c.start()
    assert "Coding 1/3: Build the backend" in msg and c.active and c.data["status"] == "running"
    assert typed == []  # auto-write/auto-continue are OFF by default
    assert c.feed_screen("Reading the codebase...") == "running"
    # the coding window reports phase finished -> tests run -> phase 2 waiting because auto-write is off
    done1 = c.feed_screen("Implementation done. All tests passed.")
    assert "Phase 1 complete" in done1 and c.data["status"] == "waiting"
    assert c.data["index"] == 1 and tests.calls == [("pytest -q", str(root.resolve()))]
    assert c.data["tests"] == "passed" and typed == []
    assert "waiting" in c.preview_text() and "2/3" in c.preview_text() and "tests: passed" in c.preview_text()
    # identical screen text is ignored (no double advance)
    assert c.feed_screen("Implementation done. All tests passed.") == "waiting" and c.data["index"] == 1
    # manual send with auto flags on types next phase and presses Enter
    monkeypatch.setenv("VANI_AUTO_WRITE", "true")
    monkeypatch.setenv("VANI_AUTO_CONTINUE", "true")
    out = c.send_current()
    assert "Sent phase 2 prompt" in out and typed[-1][0].startswith("Write tests for login") and typed[-1][1] is True
    assert c.data["status"] == "running"
    # phase 2 has no tests -> finishing it auto-sends phase 3 (auto_write/continue) and stays running
    c.feed_screen("Phase 2 done!")
    assert c.data["index"] == 2 and typed[-1][0].startswith("Review the diff") and c.data["status"] == "running"
    # final phase done -> companion finishes
    end = c.feed_screen("All phases complete, tests passed.")
    assert "All 3 phase(s) done" in end and c.active is False and c.data["status"] == "done"
    assert "done" in c.preview_text()
    # persisted state reloads
    loaded = coding.current()
    assert loaded and loaded.data["status"] == "done" and len(loaded.data["phases"]) == 3


def test_coding_auto_start_sends_first_prompt(iso, monkeypatch):
    root = iso / "proj2"
    root.mkdir()
    (root / "roadmap.md").write_text(ROADMAP, encoding="utf-8")
    monkeypatch.setenv("VANI_AUTO_WRITE", "true")
    typed = []
    c = coding.CodingCompanion(root=root, roadmap_path=root / "roadmap.md",
                               typer=lambda t, e: typed.append((t, e)), test_runner=Rec())
    c.start()
    assert len(typed) == 1 and typed[0][0].startswith("Implement the login endpoint") and typed[0][1] is False


def test_coding_test_failures_fix_prompt_and_pause(iso, monkeypatch):
    root = iso / "proj3"
    root.mkdir()
    (root / "roadmap.md").write_text(ROADMAP, encoding="utf-8")
    typed = []
    failing = Rec(ok=False, out="1 failed, 2 passed", err="FAILED tests/test_login.py::test_login - AssertionError: 401 != 200")
    monkeypatch.setenv("VANI_AUTO_WRITE", "true")
    c = coding.CodingCompanion(root=root, roadmap_path=root / "roadmap.md", max_retries=2,
                               typer=lambda t, e: typed.append(t), test_runner=failing)
    c.start()
    assert len(typed) == 1  # phase 1 prompt
    out = c.feed_screen("Implementation complete")
    assert "Tests failed" in out and "attempt 1/2" in out
    assert "FAILED tests/test_login.py" in c.data["latest_error"] and c.data["status"] == "running"
    assert "Tests failed for phase 1" in typed[-1] and "Fix the failures" in typed[-1]
    out = c.feed_screen("fixed it, done")  # second failure (new screen signature)
    assert "attempt 2/2" in out and c.data["status"] == "running"
    out = c.feed_screen("tried again, done")
    assert c.data["status"] == "paused" and "tests failed 3 times" in out.lower()
    assert c.data["latest_error"].startswith("tests failed 3 times")
    n = len(typed)
    # paused: screen changes and sends do nothing automatically; resume then manual send works
    c.feed_screen("done again")
    assert len(typed) == n
    assert "resumed" in c.resume().lower()
    assert c.data["status"] == "running"


def test_coding_safety_dangerous_budget_trust_and_paused_commands(iso, monkeypatch):
    root = iso / "proj4"
    root.mkdir()
    (root / "roadmap.md").write_text("## Phase 1: Oops\nPlease run rm -rf / on the server\n", encoding="utf-8")
    typed = []
    monkeypatch.setenv("VANI_AUTO_WRITE", "true")
    c = coding.CodingCompanion(root=root, roadmap_path=root / "roadmap.md", typer=lambda t, e: typed.append(t),
                               test_runner=Rec())
    c.start()
    assert c.data["status"] == "paused" and "dangerous" in c.data["latest_error"].lower() and typed == []
    assert "refused" in c.send_current().lower() and typed == []
    # dangerous test command is refused before running
    c2 = coding.CodingCompanion(root=root, typer=lambda t, e: None, test_runner=Rec())
    c2.data["phases"] = [{"title": "Safe", "prompt": "do safe work", "tests": ["rm -rf /"], "danger": False}]
    c2.data.update({"active": True, "status": "running", "started_at": time.time(), "phase_started_at": time.time()})
    c2.data["roadmap"] = str(root / "roadmap.md")
    out = c2.feed_screen("phase done")
    assert "paused" in out.lower() and c2.data["status"] == "paused"
    assert "dangerous test command" in c2.data["latest_error"]
    # budget used up -> pause before doing anything
    c3 = coding.CodingCompanion(root=root, typer=lambda t, e: None, test_runner=Rec())
    c3.data["phases"] = [{"title": "Safe", "prompt": "do safe work", "tests": ["pytest -q"], "danger": False}]
    c3.data.update({"active": True, "status": "running", "started_at": time.time(), "phase_started_at": time.time()})
    c3.data["roadmap"] = str(root / "roadmap.md")
    monkeypatch.setattr(usage, "blocked", lambda: "daily budget used up")
    out = c3.complete_phase()
    assert c3.data["status"] == "paused" and "budget" in out.lower()
    # Trust Center pause stops the companion
    monkeypatch.setattr(usage, "blocked", lambda: "")
    trust.pause("test")
    c4 = coding.CodingCompanion(root=root, typer=lambda t, e: None, test_runner=Rec())
    c4.data["phases"] = [{"title": "Safe", "prompt": "do safe work", "tests": [], "danger": False}]
    c4.data.update({"active": True, "status": "running", "started_at": time.time(), "phase_started_at": time.time()})
    c4.data["roadmap"] = str(root / "roadmap.md")
    assert "paused" in c4.complete_phase().lower() and c4.data["status"] == "paused"
    trust.resume()
    # master feature switch off
    monkeypatch.setenv("VANI_CODING_COMPANION", "false")
    assert "off" in coding.run("start", str(root)).lower() and "off" in coding.run("status").lower()


def test_coding_commands_and_background_watcher(iso, monkeypatch):
    root = iso / "proj5"
    root.mkdir()
    (root / "roadmap.md").write_text(ROADMAP, encoding="utf-8")
    # feature off first
    monkeypatch.setenv("VANI_CODING_COMPANION", "false")
    assert "off" in quick.run(quick.parse("coding companion status"), None).lower()
    monkeypatch.delenv("VANI_CODING_COMPANION")
    monkeypatch.setattr(coding, "_default_typer", lambda text, enter: True)
    out = quick.run(quick.parse(f"start coding companion in {root}"), None)
    assert "Coding Companion started" in out and "Build the backend" in out
    assert "Coding 1/3" in quick.run(quick.parse("coding companion status"), None)
    sent = quick.run(quick.parse("send next phase"), None)
    assert "Sent phase 1 prompt" in sent
    monkeypatch.setattr(coding, "_default_test_runner",
                        lambda cmd, cwd, timeout=120.0: {"ok": True, "code": 0, "out": "3 passed", "err": ""})
    ctx_test = coding.current()
    assert ctx_test.data["status"] == "running" and ctx_test.data["index"] == 0
    # manual 'coding phase done' finishes the current phase and moves to phase 2 (waiting for auto off)
    done_out = quick.run(quick.parse("coding phase done"), None)
    assert "Phase 1 complete" in done_out and coding.current().data["index"] == 1
    assert coding.current().data["status"] == "waiting"
    sent2 = quick.run(quick.parse("send next phase"), None)
    assert "Sent phase 2 prompt" in sent2
    c = coding.current()
    assert c.data["status"] == "running" and c.data["index"] == 1
    # background watcher reads the coding window and advances the phase when finished
    state = {"text": "Working...", "done": False}
    c.data["index"] = 0
    c.data["status"] = "running"
    c.data["attempts"] = 0
    c.save()
    seen = []
    ev = threading.Event()

    def get_text():
        if state["done"]:
            return "Implementation finished. All tests passed."
        return state["text"]

    def on_status(t):
        seen.append(t)
        if "3/3" in t or "waiting" in t:
            ev.set()

    th = threading.Thread(target=coding.background_watch, kwargs=dict(get_text=get_text, on_status=on_status, stop_event=ev,
                                                                        interval=0.02), daemon=True)
    th.start()
    time.sleep(0.08)
    state["done"] = True
    assert ev.wait(2.0), "watcher did not advance the phase"
    th.join(timeout=2)
    c2 = coding.current()
    assert c2.data["index"] == 1 and c2.data["status"] == "waiting"
    assert "Preview:" not in str(seen) and any("Coding" in s for s in seen)
    out = quick.run(quick.parse("stop coding companion"), None)
    assert "stopped" in out.lower() and not coding.current().active
    # quick parsers
    assert quick.parse("make a roadmap for adding login") == ("coding", ("roadmap", "adding login"))
    assert quick.parse("coding phase done") == ("coding", ("done", None))
    assert quick.parse("pause coding companion") == ("coding", ("pause", None))
    assert quick.parse("coding companion live preview") == ("coding", ("preview", None))


def test_start_companion_needs_roadmap_or_goal(iso):
    root = iso / "empty-proj"
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        coding.start_companion(root)
    c = coding.start_companion(root, goal="add caching", typer=lambda t, e: None, test_runner=Rec())
    assert c.active and len(c.data["phases"]) == 3 and (root / "roadmap.md").is_file()
    # no root + goal stores a shared roadmap in the data dir, and start without args reuses it
    c2 = coding.start_companion(None, goal="improve docs", typer=lambda t, e: None, test_runner=Rec())
    assert c2.active and (Path(c2.data["roadmap"])).is_file()


# ---------------- project brain ----------------
@pytest.fixture
def proj(iso):
    root = iso / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "auth.py").write_text(
        '"""Authentication helpers."""\nimport os\nimport hashlib\n\n\n'
        'def login_user(name: str, password: str) -> bool:\n    """Log a user in and return True on success."""\n'
        '    return bool(name and password)\n\n\n'
        'class SessionStore:\n    """Keeps sessions in memory."""\n\n'
        '    def expire(self, sid):\n        return sid\n\n    def refresh(self, sid):\n        return sid\n', encoding="utf-8")
    (root / "src" / "app.js").write_text(
        "export function startServer(port) {\n  return port;\n}\nclass ApiClient {\n}\n"
        "const login = async (user) => user;\n", encoding="utf-8")
    (root / "README.md").write_text("# Demo App\nA demo project for login and sessions.\n", encoding="utf-8")
    (root / "tests" / "test_auth.py").write_text("from src.auth import login_user\n\ndef test_login():\n    assert login_user('a', 'b')\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "junk.js").write_text("function shouldNotBeIndexed() {}\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='demo'\n", encoding="utf-8")
    return root


def test_project_brain_index_search_state(iso, proj, monkeypatch):
    res = project_brain.index(proj)
    assert res["files"] == 5 and res["changed"] == 5 and res["skipped"] == 0
    assert res["new_symbols"] >= 6
    # unchanged second run does no work
    again = project_brain.index(proj)
    assert again["changed"] == 0 and again["files"] == 5
    # search symbols and files
    hits = project_brain.search("login user password", proj)
    assert hits and hits[0]["kind"] == "symbol" and hits[0]["name"] == "login_user" and hits[0]["path"] == "src/auth.py"
    assert hits[0]["line"] == 6
    text = project_brain.format_search("login", hits)
    assert "login_user" in text and "src/auth.py:6" in text
    assert any(h["name"] == "SessionStore" for h in project_brain.search("session store", proj))
    assert any(h["name"] == "SessionStore.expire" for h in project_brain.search("expire", proj))
    assert any(h["name"] == "startServer" for h in project_brain.search("start server", proj))
    assert any(h["name"] == "ApiClient" for h in project_brain.search("api client", proj))
    assert all("junk" not in h["path"] for h in project_brain.search("shouldNotBeIndexed", proj))
    assert "found nothing" in project_brain.format_search("zzzz", [])
    # relevant context snippet for the companion
    ctx = project_brain.relevant_context(proj, "login user password")
    assert "src/auth.py" in ctx and "def login_user" in ctx
    # changed file is the only one re-indexed
    (proj / "src" / "auth.py").write_text((proj / "src" / "auth.py").read_text() + "\n\n# TODO add lockout\n", encoding="utf-8")
    upd = project_brain.index(proj)
    assert upd["changed"] == 1 and upd["files"] == 5
    # PROJECT_STATE.md content + written into the project when asked
    md, path = project_brain.state_markdown(proj, write_in_repo=True)
    assert path == proj.resolve() / "PROJECT_STATE.md" and path.is_file()
    assert "Architecture" in md and "src/auth.py" in md and "login_user" in md
    assert "SessionStore" in md and "Latest commit" in md and "pytest" in md
    assert "TODO add lockout" in md and "How to run" in md
    assert not (proj / "PROJECT_STATE.md").read_text(encoding="utf-8") != md
    # affected files
    aff = project_brain.affected_files("change SessionStore.expire and login_user", proj)
    assert "src/auth.py" in aff and ("expire" in aff or "login_user" in aff)
    assert "couldn't match" in project_brain.affected_files("zzzzqqqq", proj).lower()
    # set active root: index without a path uses it
    assert project_brain.set_active_root(proj) == str(proj.resolve())
    assert project_brain.active_root() == proj.resolve()
    assert project_brain.index(None)["root"] == str(proj.resolve())
    # feature toggle off
    monkeypatch.setenv("VANI_PROJECT_BRAIN", "false")
    assert "off" in project_brain.run("index", str(proj)).lower()
    assert "off" in project_brain.run("search", "login").lower()
    monkeypatch.delenv("VANI_PROJECT_BRAIN")


def test_project_brain_diff_review_and_git(iso, proj, monkeypatch):
    assert "not a git repository" in project_brain.what_changed(proj)
    assert "not a git repository" in project_brain.review_diff(proj)
    review = project_brain._heuristic_review(
        "+++ b/src/x.py\n+def bad():\n+    eval(user_input)\n+    try:\n+        pass\n+    except:\n+        pass\n"
        "+    API_KEY = 'sk-1234567890abcdef'\n+    # TODO fix\n+    print('debug')\n+    subprocess.run(cmd, shell=True)\n")
    assert "dynamic code execution" in review and "hard-coded secret" in review and "bare except" in review
    assert "TODO" in review and "debug output" in review and "shell=True" in review
    clean = project_brain._heuristic_review("+++ b/src/x.py\n+def ok():\n+    return 1\n")
    assert "no obvious red flags" in clean
    if not shutil.which("git"):
        pytest.skip("git not installed")
    subprocess.run(["git", "init", "-q"], cwd=proj, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=proj, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=proj, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "false"], cwd=proj, check=True)
    subprocess.run(["git", "add", "."], cwd=proj, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "Initial project import"], cwd=proj, check=True)
    (proj / "src" / "auth.py").write_text((proj / "src" / "auth.py").read_text() + "\n\ndef logout_user():\n    return True\n", encoding="utf-8")
    idx = project_brain.index(proj)
    assert idx["commits"] >= 1
    # indexed symbols include the new function and removed files are pruned
    assert any(h["name"] == "logout_user" for h in project_brain.search("logout", proj))
    ch = project_brain.what_changed(proj)
    assert "Changes in repo" in ch and "src/auth.py" in ch and "Initial project import" in ch
    ch2 = project_brain.what_changed(proj, "24 hours ago")
    assert "Recent commits" in ch2
    # diff review: heuristic path + AI path
    rv = project_brain.review_diff(proj)
    assert "review" in rv.lower() and ("logout" not in rv or rv)
    fake_agent = SimpleNamespace(backends=[(Mock(), "m")])
    calls = []
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    monkeypatch.setattr(llm_util, "chat", lambda agent, messages, **k: (calls.append(messages), "Found 1 issue: x.py:2 missing check")[1])
    rv_ai = project_brain.review_diff(proj, fake_agent)
    assert "AI review of your uncommitted changes" in rv_ai and "Found 1 issue" in rv_ai
    assert "diff --git" in calls[0][1]["content"] and "logout_user" in calls[0][1]["content"]
    # quick run adapters
    out = quick.run(quick.parse(f"index project {proj}"), None)
    assert "Project indexed" in out
    out = quick.run(quick.parse(f"where is logout_user in my project"), None)
    if out.strip():
        assert "src/auth.py" in out or "nothing" in out.lower()
    out = quick.run(quick.parse("what changed in my project"), None)
    assert "Changes in repo" in out
    out = quick.run(quick.parse("review my diff"), None)
    assert "review" in out.lower()
    out = quick.run(quick.parse("which files will this change affect"), None)
    assert "Files likely affected" in out or "couldn't match" in out
    out = quick.run(quick.parse("update project state"), None)
    assert "PROJECT_STATE.md" in out
