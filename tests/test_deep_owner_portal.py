"""0.15.0: owner identity + CV/website memory, greeting, Google-Forms autofill, current-window context,
existing-Chrome focus, managed Second Brain sources (PDF/URL/GitHub), unified portal + audit log."""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import config, context, dashboard, launch, live, owner, profile, quick, second_brain as sb, trust, vault


def make_pdf_bytes(text: str) -> bytes:
    stream = f"BT /F1 72 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


@pytest.fixture
def store(env_sandbox, monkeypatch):
    """Hermetic vault, dashboard DB, Second Brain DB/uploads, portal server files."""
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", env_sandbox / "dashboard.html")
    monkeypatch.setattr(sb, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(sb, "UPLOADS", env_sandbox / "brain_uploads")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""


# ---------------- owner memory, greeting, autofill ----------------
def test_owner_seed_profile_memory_website_cv_and_autofill_plan(store):
    out = owner.bootstrap()
    assert out["profile"]["added"] > 20
    p = profile.get_profile()
    assert p["name"] == "Deepanshu Sharma" and p["email"] == "owner@example.com"
    assert p["phone"] == "+91 90000 00000" and p["city"] == "Your City" and p["pincode"] == "000000"
    assert p["college"] == "Your College / University" and p["degree"] == "Your Degree"
    assert p["portfolio"] == owner.OWNER_WEBSITE and p["gender"] == "Other"
    assert p["projects"] == owner.PROFILE_SEED["projects"] and p["experience"] == owner.PROFILE_SEED["experience"]
    assert p["certifications"] == owner.PROFILE_SEED["certifications"]
    assert p["achievements"] == owner.PROFILE_SEED["achievements"]
    v = vault.default_vault()
    facts = dict(v.list_all(limit=500))
    assert "Deepanshu Sharma" in facts["owner.creator"]
    assert owner.OWNER_WEBSITE in facts["owner.website"]
    assert "Template placeholders" in facts["owner.contact"] and "owner@example.com" in facts["owner.contact"]
    assert "Website sections" in facts["owner.website_sections"]
    # idempotent: a second bootstrap does not overwrite or duplicate memories
    before = len(facts)
    assert owner.bootstrap()["profile"]["added"] == 0
    assert len(dict(vault.default_vault().list_all(limit=500))) == before
    # CV + website are searchable in the local Second Brain, and registered as managed sources
    assert sb.search("work experience")
    assert sb.search("certifications skills")
    srcs = {s["kind"] + ":" + s["value"]: s for s in sb.list_sources()}
    assert any(k.startswith("url:https://example.com") for k in srcs)
    assert any(k.startswith("pdf:") and s["docs"] >= 1 for k, s in srcs.items())
    # owner-aware context blocks for agent hints
    ctx = owner.context_for("tell me about my education and certifications")
    assert "Add your education here" in ctx and "Add your certifications here." in ctx
    ctx2 = owner.context_for("what is open on my computer")  # unrelated: only compact identity, not the whole CV
    assert "Deepanshu Sharma" in ctx2 and "Add your certifications here." not in ctx2
    assert owner.greeting() == ("Hello Deepanshu, how are you? I'm created by you. What kind of help do you need today?")
    # Generic form mapping (text + Google Forms choice + sensitive skip)
    fields = [
        {"ref": "a", "kind": "input", "type": "text", "label": "Full name", "name": "", "id": "", "placeholder": "",
         "autocomplete": "", "aria": "Full name", "group": "", "current": ""},
        {"ref": "b", "kind": "input", "type": "email", "label": "Email address", "autocomplete": "email", "current": ""},
        {"ref": "c", "kind": "input", "type": "tel", "label": "Phone number", "autocomplete": "tel", "current": ""},
        {"ref": "d", "kind": "input", "type": "text", "label": "College / University", "autocomplete": "", "current": ""},
        {"ref": "e", "kind": "input", "type": "text", "label": "Aadhaar number", "autocomplete": "", "current": ""},
        {"ref": "q1", "kind": "choice", "type": "choice", "label": "Gender", "group": "Gender",
         "options": ["Male", "Female", "Other"], "current": ""},
        {"ref": "q2", "kind": "dropdown", "type": "dropdown", "label": "Course / Degree", "group": "Course",
         "options": [], "current": ""},
    ]
    fills, skipped = profile.plan(fields, p)
    assert fills["a"] == "Deepanshu Sharma" and fills["b"] == p["email"] and fills["c"] == p["phone"]
    assert fills["d"].startswith("Your College")
    assert "e" not in fills and any(s["ref"] == "e" and "never autofilled" in s["reason"] for s in skipped)
    choices, skipped2 = profile.plan_choices(fields, p)
    assert choices == {"q1": "Other", "q2": "Your Degree"}
    assert not any(s["ref"] in ("q1", "q2") for s in skipped2)


def test_google_forms_autofill_browser_flow(store):
    owner.seed_memory()

    class GoogleFormBrowser:
        def __init__(self):
            self.calls = []

        def _call_raw(self, op, **kw):
            if op == "tabs":
                return {"active": 5, "tabs": [
                    {"id": 5, "url": "https://docs.google.com/forms/d/e/demo/viewform", "title": "Application form"}]}
            assert op == "cdp"
            expr = kw["params"]["expression"]
            self.calls.append(expr)
            if "async (wants)" in expr:
                assert "deepq0" in expr and "Other" in expr and "deepq1" in expr
                return {"result": {"value": {"n": 2, "done": ["Other", "Your Degree"]}}}
            if "querySelectorAll" in expr:
                return {"result": {"value": [
                    {"ref": "deepfill0", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "", "label": "Full name", "group": "Full name", "aria": "Full name", "current": ""},
                    {"ref": "deepfill1", "kind": "input", "type": "email", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "email", "label": "Email address", "group": "Email address", "aria": "Email",
                     "current": ""},
                    {"ref": "deepfill2", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "", "label": "College / University", "group": "College / University",
                     "aria": "College", "current": ""},
                    {"ref": "deepq0", "kind": "choice", "type": "choice", "label": "Gender", "group": "Gender",
                     "aria": "Gender", "options": ["Male", "Female", "Other"], "current": ""},
                    {"ref": "deepq1", "kind": "dropdown", "type": "dropdown", "label": "Course / Degree",
                     "group": "Course / Degree", "aria": "Course / Degree", "options": [], "current": ""},
                ]}}
            if "Object.entries" in expr:
                assert "Deepanshu Sharma" in expr and "deepfill0" in expr
                return {"result": {"value": 3}}
            raise AssertionError(expr)

    b = GoogleFormBrowser()
    agent = SimpleNamespace(browser=b, backends=None, stop_event=None)
    out = profile.run("fill", None, agent)
    assert "Filled 5 field(s)" in out and "Selected: Other, Your Degree" in out
    assert any("async (wants)" in c for c in b.calls) and any("Object.entries" in c for c in b.calls)
    # sensitive payment fields still never filled
    assert quick.parse("fill this google form") == ("profile", ("fill", None, None))
    assert quick.parse("fill my details in this form") == ("profile", ("fill", None, None))
    assert quick.parse("autofill this google form with my details") == ("profile", ("fill", None, None))
    fields = [
        {"ref": "deepfill9", "kind": "input", "type": "text", "name": "cardnumber", "id": "", "placeholder": "",
         "autocomplete": "cc-number", "label": "Card number", "group": "", "aria": "", "current": ""},
        {"ref": "deepq9", "kind": "choice", "type": "choice", "label": "UPI ID", "group": "UPI ID",
         "options": ["x"], "current": ""},
    ]
    assert profile.plan(fields, profile.get_profile())[0] == {}
    assert profile.plan_choices(fields, profile.get_profile())[0] == {}


def test_worker_startup_greeting_and_settings_toggles(env_sandbox, monkeypatch):
    from vani import app as app_mod
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.bridge = Mock()
    w.cfg = SimpleNamespace(greeting_speak=True)
    w.talk = None
    w.mouth = Mock()
    w._last_answer = ""
    w._greet_startup()
    w.bridge.answer.emit.assert_called_once_with(owner.GREETING)
    w.mouth.say.assert_called_once_with(owner.GREETING, block=False, force=True)
    # silent greeting: card shown, no voice
    w.bridge = Mock(); w.mouth = Mock(); w.cfg = SimpleNamespace(greeting_speak=False)
    w._greet_startup()
    w.bridge.answer.emit.assert_called_once_with(owner.GREETING)
    w.mouth.say.assert_not_called()
    # active live conversation already speaks: don't double-speak
    w.bridge = Mock(); w.mouth = Mock(); w.cfg = SimpleNamespace(greeting_speak=True)
    w.talk = SimpleNamespace(is_open=True)
    w._greet_startup()
    w.mouth.say.assert_not_called()
    # config defaults + env override
    assert config.load_config().startup_greeting is True and config.load_config().greeting_speak is True
    monkeypatch.setenv("VANI_STARTUP_GREETING", "false"); monkeypatch.setenv("VANI_GREETING_SPEAK", "off")
    cfg = config.load_config()
    assert cfg.startup_greeting is False and cfg.greeting_speak is False
    # Settings dialog exposes + saves both
    from unittest.mock import Mock as _M
    from PySide6.QtWidgets import QApplication
    from vani import settings as settings_mod
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(settings_mod, "_set_startup", _M())
    monkeypatch.delenv("VANI_STARTUP_GREETING"); monkeypatch.delenv("VANI_GREETING_SPEAK")
    dlg = settings_mod.SettingsDialog()
    dlg.setAttribute(settings_mod.Qt.WA_DontShowOnScreen); dlg.show(); app.processEvents()
    assert dlg.startup_greeting.isChecked() is True and dlg.greeting_speak.isChecked() is True
    dlg.startup_greeting.setChecked(False); dlg.greeting_speak.setChecked(False)
    dlg.provider_keys["opencode"].setText("k-test")
    dlg.save(); dlg.close()
    txt = (env_sandbox / ".env").read_text(encoding="utf-8")
    assert "VANI_STARTUP_GREETING=false" in txt and "VANI_GREETING_SPEAK=false" in txt


# ---------------- current window / Chrome tab context + existing Chrome focus ----------------
def test_current_context_reports_app_and_chrome_tab_without_opening(monkeypatch):
    class FakeWin:
        def __init__(self, title, exe, cls="", pid=123, iconic=False):
            self.title, self.exe, self.cls, self.pid, self.iconic = title, exe, cls, pid, iconic

    # OpenCode in front
    monkeypatch.setattr("vani.desktop._foreground_info", lambda: FakeWin("main.py — OpenCode", "opencode", "Chrome_WidgetWin_1"))
    monkeypatch.setattr("vani.desktop._raw_foreground", lambda: FakeWin("main.py — OpenCode", "opencode"))
    monkeypatch.setattr("vani.desktop._scan_windows", lambda: [FakeWin("main.py — OpenCode", "opencode")])
    txt = context.current_context(None)
    assert "OpenCode" in txt and "opencode" in txt
    # Chrome in front with an active tab + other tabs through the bridge
    monkeypatch.setattr("vani.desktop._foreground_info", lambda: FakeWin("Deepanshu Sharma — Portfolio - Google Chrome", "chrome"))
    monkeypatch.setattr("vani.desktop._raw_foreground", lambda: FakeWin("Deepanshu Sharma — Portfolio - Google Chrome", "chrome"))
    class Conn:
        email = "deepanshu@example.test"
    class FakeBrowser:
        def __init__(self):
            self.link = SimpleNamespace(conns={"x": object()})
            self.calls = 0
        def _conn(self):
            return Conn()
        def _call_raw(self, op, **kw):
            self.calls += 1
            assert op == "tabs"
            return {"active": 11, "tabs": [
                {"id": 11, "index": 1, "title": "Deepanshu Sharma — Portfolio", "url": "https://example.com/portfolio"},
                {"id": 12, "index": 2, "title": "Google Form", "url": "https://docs.google.com/forms/d/e/x/viewform"}]}
    b = FakeBrowser()
    txt = context.current_context(b)
    assert "Google Chrome" in txt and "Deepanshu Sharma — Portfolio" in txt
    assert "https://example.com/portfolio" in txt and "Google Form" in txt and "deepanshu@example.test" in txt
    assert b.calls == 1
    # Chrome in front without a bridge: honest note, no Chrome launched
    b2 = SimpleNamespace(link=SimpleNamespace(conns={}))
    txt2 = context.current_context(b2)
    assert "Deep Bridge is not connected" in txt2
    # local quick command "where am I" is free and routes to context
    assert quick.parse("where am I") == ("context", None)
    assert quick.parse("which window is open") == ("context", None)
    assert quick.parse("what is open right now") == ("context", None)
    monkeypatch.setattr(context, "current_context", lambda browser=None, include_tabs=True: "Current window: OpenCode")
    out = quick.run(quick.parse("where am I"), None)
    assert out == "Current window: OpenCode"


def test_launch_chrome_focuses_existing_window_instead_of_opening_new(monkeypatch):
    class W:
        def __init__(self, hwnd, title, exe, iconic=False):
            self.hwnd, self.title, self.exe, self.cls, self.iconic, self.pid = hwnd, title, exe, "Chrome_WidgetWin_1", iconic, 2
    w = W(99, "Deepanshu Sharma — Portfolio - Google Chrome", "chrome")
    btn = []
    monkeypatch.setattr("vani.desktop._scan_windows", lambda: [w])
    monkeypatch.setattr("vani.desktop._bring_front_hwnd", lambda hwnd: btn.append(hwnd) or True)
    import subprocess
    def no_popen(*a, **k):
        raise AssertionError("must not open a new Chrome when one is already open")
    monkeypatch.setattr(subprocess, "Popen", no_popen)
    out = launch.launch("chrome")
    assert out.startswith("Switched to the Chrome window already open") and "Deepanshu Sharma" in out and btn == [99]
    assert quick.parse("open chrome") == ("launch", "chrome")
    # nothing open -> launches Chrome normally
    monkeypatch.setattr("vani.desktop._scan_windows", lambda: [])
    started = []
    monkeypatch.setattr("vani.browser.find_chrome", lambda: "C:/Chrome/chrome.exe")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **k: started.append(args))
    assert launch.launch("chrome") == "Opened Google Chrome." and started == [["C:/Chrome/chrome.exe"]]


# ---------------- Second Brain managed sources: PDF, URL, GitHub ----------------
def test_second_brain_pdf_upload_url_github_sources_and_search_context(store, monkeypatch):
    # PDF upload + page search
    raw = make_pdf_bytes("Chlorophyll absorbs sunlight in the unique photosynthesis solarpunk lab.")
    res = sb.add_pdf_bytes("My Notes.pdf", raw, title="Biology Notes")
    assert res["ok"] and res["pages"] == 1 and res["title"] == "Biology Notes"
    hits = sb.search("chlorophyll solarpunk photosynthesis")
    assert hits and hits[0]["kind"] == "pdf" and "Biology Notes" in hits[0]["title"]
    assert "Second Brain" not in sb.search_context("chlorophyll solarpunk") and "Chlorophyll" in sb.search_context("chlorophyll solarpunk")
    pdf_src = next(s for s in sb.list_sources() if s["kind"] == "pdf")
    assert pdf_src["docs"] == 1 and pdf_src["status"] == "ok"
    # URL source
    monkeypatch.setattr(sb, "_http_get", lambda url, headers=None, timeout=20.0: (
        200, b"<html><head><title>Research Page</title></head><body><p>Unique web phrase quantfinance hedgehog.</p></body></html>",
        {"Content-Type": "text/html"}))
    r = sb.add_url_source("https://example.test/research")
    assert r["ok"] and r["title"] == "Research Page" and r["docs"] == 1
    assert sb.search("quantfinance hedgehog") and sb.search_context("quantfinance hedgehog").find("Research Page") >= 0
    # GitHub source
    readme = base64.b64encode(b"# Demo Repo\nUnique readme phrase zebra about agentic finance.").decode()
    def fake_get(url, headers=None, timeout=20.0):
        if url.endswith("/repos/acme/demo"):
            return 200, json.dumps({"full_name": "acme/demo", "description": "Demo repo unique description",
                                    "default_branch": "main", "html_url": "https://github.com/acme/demo",
                                    "language": "Python", "stargazers_count": 3, "forks_count": 1,
                                    "topics": ["ai", "finance"], "homepage": ""}).encode(), {}
        if url.endswith("/repos/acme/demo/readme"):
            return 200, json.dumps({"content": readme, "name": "README.md"}).encode(), {}
        if "/git/trees/main" in url:
            return 200, json.dumps({"tree": [
                {"type": "blob", "path": "README.md", "size": 50},
                {"type": "blob", "path": "src/app.py", "size": 60},
                {"type": "blob", "path": "node_modules/x.js", "size": 10}]}).encode(), {}
        if url == "https://raw.githubusercontent.com/acme/demo/main/src/app.py":
            return 200, b"def score_msme():\n    # unique source phrase giraffe\n    return 42\n", {}
        raise AssertionError(url)
    monkeypatch.setattr(sb, "_http_get", fake_get)
    g = sb.add_github_repo("https://github.com/acme/demo")
    assert g["ok"] and g["value"] == "https://github.com/acme/demo" and g["docs"] >= 4 and g["files"] == 1
    assert sb.search("unique readme phrase zebra") and sb.search("unique source phrase giraffe")
    gsrc = next(s for s in sb.list_sources() if s["kind"] == "github")
    assert gsrc["title"] == "acme/demo" and gsrc["docs"] >= 4
    # Remove GitHub source -> docs disappear
    rem = sb.remove_source("https://github.com/acme/demo")
    assert rem["ok"] and rem["removed"] >= 4 and not sb.search("giraffe")
    # Reindex PDF keeps working
    rr = sb.reindex_source(pdf_src["value"])
    assert rr["ok"] and rr["pages"] == 1
    # Invalid inputs are honest
    with pytest.raises(ValueError):
        sb.add_pdf_bytes("fake.pdf", b"not a pdf")
    with pytest.raises(ValueError):
        sb.add_github_repo("not a repo slug at all!!")
    with pytest.raises(ValueError):
        sb.add_source("weird-kind", "x")


# ---------------- unified portal HTTP API + auto-login + charts + audit ----------------
def _http(base, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(base.rstrip("/") + path, method=method, data=body, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=12) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            return r.status, (json.loads(raw.decode("utf-8")) if "json" in ctype else raw.decode("utf-8")), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw.decode("utf-8", "replace"), dict(e.headers)


def test_unified_portal_auto_login_charts_audit_memory_sources(store, monkeypatch):
    monkeypatch.setenv("VANI_PROVIDER", "sensenova")
    monkeypatch.setenv("VANI_FALLBACK_ORDER", "nvidia,opencode")
    for k in ("SENSENOVA_API_KEY", "NVIDIA_API_KEY", "OPENCODE_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY",
              "GEMINI_API_KEY"):
        monkeypatch.setenv(k, "test-key")
    owner.bootstrap()
    # Seed representative tasks + tool audit records (success, failure, latency, model, steps)
    t1 = dashboard.record_task("open youtube", 1.25, "Opened YouTube in Chrome.", source="local")
    t2 = dashboard.record_task("fill this google form with my profile", 4.5, "Filled 4 field(s) from your profile.",
                               source="agent", model="sensenova-6.9-flash", steps=2,
                               tools=[{"name": "autofill_form", "ms": 140.0, "ok": True, "detail": "4 fields"}])
    t3 = dashboard.record_task("organize my downloads", 8.0, "It failed: permission denied while moving files.",
                               source="agent", model="nvidia/nemotron-3.5-super-vl-120b-a12b", steps=3,
                               tools=[{"name": "app_click", "ms": 55.0, "ok": False, "detail": "permission denied"}],
                               error="permission denied")
    assert t1 < t2 < t3
    dashboard.record_tool("autofill_form", "filled 4 fields", ok=True, duration_ms=140.0, model="sensenova-6.9-flash", task_id=t2)
    dashboard.record_event("portal", "source add", "test event", status="ok", duration_ms=12.0)
    # pair of records older than 7 days should not break analytics
    dash_rows = dashboard.recent_tasks(10)
    assert len(dash_rows) == 3 and dash_rows[0]["command"] == "organize my downloads"
    assert dash_rows[0]["task_type"] == "General" and dash_rows[1]["task_type"] == "Form / Autofill"
    assert dash_rows[0]["model"].startswith("nvidia/") and dash_rows[1]["steps"] == 2 and dash_rows[1]["tools"][0]["name"] == "autofill_form"

    info = live.start(port=0)
    base = info["url"]
    try:
        # Auto-login page: no login form, cookie + header set automatically
        st, html, hdrs = _http(base, "/")
        assert st == 200 and "Deep — Live Dashboard" in html and "/api/dashboard" in html and "Live Dashboard" in html
        assert "Auto-login" in html and "chartDaily" in html and "chartStatus" in html and "auditRows" in html
        assert "memory" in html.lower() and "GitHub" in html and "Upload & index PDF" in html
        assert "deep_dash_session=" in hdrs.get("Set-Cookie", "") and hdrs.get("X-Deep-Auto-Login") == "Deepanshu Sharma"
        # Portal JSON
        st, data, _ = _http(base, "/api/portal")
        assert st == 200 and data["owner"]["name"] == "Deepanshu Sharma"
        assert data["owner"]["website"] == owner.OWNER_WEBSITE and data["owner"]["greeting"] == owner.GREETING
        assert data["profile"]["email"] == "owner@example.com"
        an = data["analytics"]
        assert len(an["days"]) == 14 and an["status"].get("done", 0) >= 1 and an["status"].get("failed", 0) == 1
        assert an["types"].get("Form / Autofill", 0) >= 1 and an["latency"]["max_ms"] >= 8000
        assert any(p["prompt"].startswith("fill this google form") for p in an["prompts"])
        assert data["audit"] and {a["kind"] for a in data["audit"]} >= {"task", "tool", "portal"}
        assert data["audit_counts"]["failed"] >= 1
        assert any(t["tools"] and t["tools"][0]["name"] == "autofill_form" for t in data["tasks"])
        assert len(data["memory"]) > 20 and data["sources"] and data["second_brain"]["documents"] >= 2
        assert data["agent"]["owner"] == "Deepanshu Sharma" and data["agent"]["model"] == "sensenova-6.9-flash"
        assert data["agent"]["chain"][0]["id"] == "sensenova"
        # Legacy dashboard snapshot + search still work
        st, snap, _ = _http(base, "/api/dashboard?q=google")
        assert st == 200 and len(snap["tasks"]) == 1 and snap["tasks"][0]["command"].startswith("fill this google")
        assert snap["analytics"]["days"] and snap["audit"]
        # Add / update / delete memory
        st, res, _ = _http(base, "/api/portal/memory", "POST", {"key": "favourite colour", "value": "blue"})
        assert st == 200 and res["ok"] and res["key"] == "favourite colour"
        st, data, _ = _http(base, "/api/portal")
        assert any(m["key"] == "favourite colour" and m["value"] == "blue" for m in data["memory"])
        st, sr, _ = _http(base, "/api/portal/search?q=favourite%20colour%20blue")
        assert st == 200 and sr["results"]
        st, res, _ = _http(base, "/api/portal/memory/delete", "POST", {"key": "favourite colour"})
        assert st == 200 and res["removed"]
        st, data, _ = _http(base, "/api/portal")
        assert not any(m["key"] == "favourite colour" for m in data["memory"])
        # Source add (URL) + PDF upload + search + remove
        monkeypatch.setattr(sb, "_http_get", lambda url, headers=None, timeout=20.0: (
            200, b"<html><head><title>Portal Source Page</title></head><body>Unique portal web phrase capybara.</body></html>",
            {"Content-Type": "text/html"}))
        st, res, _ = _http(base, "/api/portal/source", "POST", {"kind": "url", "value": "https://example.test/portal"})
        assert st == 200 and res["ok"] and res["title"] == "Portal Source Page"
        pdf = make_pdf_bytes("Unique attached pdf phrase pangolin in the research report.")
        st, res, _ = _http(base, "/api/portal/pdf", "POST", {"filename": "Report.pdf", "data": base64.b64encode(pdf).decode()})
        assert st == 200 and res["ok"] and res["pages"] == 1
        st, sr, _ = _http(base, "/api/portal/search?q=pangolin%20pangolin%20research")
        assert st == 200 and sr["results"] and "Report.pdf" in sr["results"][0]["title"]
        st, data, _ = _http(base, "/api/portal")
        assert any(s["kind"] == "pdf" and "Report.pdf" in s["title"] for s in data["sources"])
        assert any(s["kind"] == "url" and s["value"] == "https://example.test/portal" for s in data["sources"])
        pdf_val = next(s["value"] for s in data["sources"] if s["kind"] == "pdf" and "Report.pdf" in s["title"])
        st, res, _ = _http(base, "/api/portal/source/remove", "POST", {"value": pdf_val})
        assert st == 200 and res["ok"] and res["removed"] >= 1
        # Validation + security errors
        st, res, _ = _http(base, "/api/portal/source", "POST", {"kind": "pdf", "value": "C:/does/not/exist.pdf"})
        assert st == 400 and res["ok"] is False and "not found" in res["error"].lower()
        st, res, _ = _http(base, "/api/portal/memory", "POST", {"key": "", "value": ""})
        assert st == 400 and res["ok"] is False
        st, res, _ = _http(base, "/api/portal/memory", "POST", {"key": "x", "value": "y"}, headers={"Origin": "http://evil.test"})
        assert st == 403
        st, res, _ = _http(base, "/api/portal/memory", "POST", {"key": "x", "value": "y"}, headers={"Content-Type": "text/plain"})
        assert st == 415
        # Audit log now contains portal + brain actions too
        st, data, _ = _http(base, "/api/portal")
        kinds = {a["kind"] for a in data["audit"]}
        assert {"memory", "brain", "portal", "task", "tool"} <= kinds
    finally:
        live.stop()
