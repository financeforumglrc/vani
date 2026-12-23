"""0.16.0 Phase 1: portal Command Center + voice transcript/audit, multi-page Google Forms autofill + custom
field mappings, PDF OCR + DPAPI-encrypted uploads + page citations/preview, tab reuse for open sites, and
filtering of the harmless Windows COM first-chance warning from the log."""
from __future__ import annotations

import base64
import io
import json
import pathlib
import queue
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import config, dashboard, live, owner, profile, quick, second_brain as sb, trust, vault
from vani.everyday_chrome import EverydayChrome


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


def make_scanned_pdf_bytes(lines: list[str]) -> bytes:
    """An image-only PDF (no text layer) built from a rendered text image — exercises local OCR."""
    from PIL import Image, ImageDraw, ImageFont
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    img = Image.new("RGB", (1500, 130 + 90 * len(lines)), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 52)
    except Exception:
        font = ImageFont.load_default()
    for i, text in enumerate(lines):
        draw.text((30, 35 + 90 * i), text, fill="black", font=font)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.drawImage(ImageReader(img), 40, 520, width=515, height=150)
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", env_sandbox / "dashboard.html")
    monkeypatch.setattr(sb, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(sb, "UPLOADS", env_sandbox / "brain_uploads")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(base, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(base.rstrip("/") + path, method=method, data=body, headers=hdr)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            return r.status, (json.loads(raw.decode("utf-8")) if "json" in ctype else raw.decode("utf-8")), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw.decode("utf-8", "replace"), dict(e.headers)


# ---------------- portal Command Center ----------------
def test_command_center_callbacks_endpoints_and_ui(store):
    seen = {"commands": [], "stops": [], "state": {"ready": True, "busy": True, "queued": 2, "paused": False,
                                                   "talk_open": True, "state": "working", "provider": "sensenova",
                                                   "model": "sensenova-6.9-flash",
                                                   "active_tasks": [{"id": 4, "command": "fill this google form",
                                                                     "status": "running", "started": 1.0}]}}
    live.configure(state=lambda: dict(seen["state"]), command=lambda t: seen["commands"].append(t),
                   stop=lambda tid=None: seen["stops"].append(tid))
    base = live.start(port=0)["url"]
    # Page contains the new tabs/controls
    st, html, _ = _http(base, "/")
    assert st == 200
    for marker in ("Command center", "Voice transcript", "Form mapping", "cmdText", "cmdSend", "cmdPause",
                   "cmdStop", "voiceTurns", "voiceStats", "mapLabel", "mapField", "data-preview", "cmdTasks"):
        assert marker in html
    # Send a command
    st, res, _ = _http(base, "/api/portal/command", "POST", {"text": "search my notes for Project Notes"})
    assert st == 200 and res["ok"] and res["queued"] and res["state"]["busy"] is True
    assert seen["commands"] == ["search my notes for Project Notes"]
    # Validation
    st, res, _ = _http(base, "/api/portal/command", "POST", {"text": "   "})
    assert st == 400 and res["ok"] is False
    st, res, _ = _http(base, "/api/portal/command", "POST", {"text": "x" * 2001})
    assert st == 400
    # Stop one task / all tasks
    st, res, _ = _http(base, "/api/portal/stop", "POST", {"task_id": 4})
    assert st == 200 and res["stopped"] == 4 and seen["stops"] == [4]
    st, res, _ = _http(base, "/api/portal/stop", "POST", {})
    assert st == 200 and res["stopped"] == "all" and seen["stops"] == [4, None]
    # Pause / resume
    st, res, _ = _http(base, "/api/portal/pause", "POST", {"paused": True})
    assert st == 200 and res["paused"] is True and trust.paused() is True
    st, res, _ = _http(base, "/api/portal/pause", "POST", {"paused": False})
    assert st == 200 and res["paused"] is False and trust.paused() is False
    # Snapshot carries command center info + audit records portal commands
    st, data, _ = _http(base, "/api/portal")
    assert st == 200 and data["command_center"]["ready"] is True
    assert data["command_center"]["active_tasks"][0]["command"] == "fill this google form"
    events = [a for a in data["audit"] if a["kind"] == "command"]
    assert {e["name"] for e in events} >= {"portal command", "stop task", "stop all tasks", "pause Deep", "resume Deep"}
    # Same-origin JSON is still enforced for the new endpoints
    st, _res, _ = _http(base, "/api/portal/command", "POST", {"text": "hi"}, headers={"Origin": "http://evil.test"})
    assert st == 403
    # Without callbacks the endpoints answer 503 (server running inside tests without the app worker)
    live._CONTROL.update(state=None, command=None, stop=None)
    st, res, _ = _http(base, "/api/portal/command", "POST", {"text": "hi"})
    assert st == 503 and res["ok"] is False
    st, res, _ = _http(base, "/api/portal/stop", "POST", {})
    assert st == 503
    st, data, _ = _http(base, "/api/portal")
    assert data["command_center"]["ready"] is False


def test_worker_portal_command_queue_and_state(monkeypatch):
    from vani import app as app_mod
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.jobs = queue.Queue()
    w.busy = threading.Event()
    w._tasks_lock = threading.Lock()
    w.tasks = {1: {"command": "open youtube", "status": "running", "started": 12.5}}
    w.talk = None
    w.cfg = SimpleNamespace(provider="sensenova", model="sensenova-6.9-flash")
    monkeypatch.setattr(app_mod.activity, "note", lambda *a, **k: None)
    w.portal_command("fill this google form")
    assert w.jobs.get_nowait() == ("text", "fill this google form")
    st = w.portal_command_state()
    assert st["ready"] and st["state"] == "idle" and st["busy"] is False and st["active_tasks"][0]["command"] == "open youtube"
    assert st["provider"] == "sensenova" and st["model"] == "sensenova-6.9-flash"
    w.busy.set()
    assert w.portal_command_state()["state"] == "working"
    trust.pause("test")
    try:
        assert w.portal_command_state()["state"] == "paused"
    finally:
        trust.resume()
    with pytest.raises(ValueError):
        w.portal_command("   ")


# ---------------- live voice transcript + audit ----------------
def test_voice_transcript_stats_audit_and_conversation_store(store):
    from vani.conversation import Conversation
    dashboard.record_voice_turn("user", "Hello Deep", model="gemini-4-live", session_id="voice-a")
    dashboard.record_voice_turn("assistant", "Hi Deepanshu, kaise ho?", latency_ms=850.4, model="gemini-4-live",
                                session_id="voice-a", prompt_tokens=120, response_tokens=35, cost_usd=0.00125)
    dashboard.record_voice_turn("user", "Open YouTube", model="gemini-4-live", session_id="voice-b")
    turns = dashboard.voice_transcript()
    assert [t["role"] for t in turns] == ["user", "assistant", "user"] and turns[0]["text"] == "Open YouTube"
    asst = next(t for t in turns if t["role"] == "assistant")
    assert asst["latency_ms"] == 850.4 and asst["prompt_tokens"] == 120 and asst["response_tokens"] == 35
    assert asst["cost_usd"] == 0.00125 and asst["session_id"] == "voice-a"
    assert len(dashboard.voice_transcript(session_id="voice-a")) == 2
    vs = dashboard.voice_stats()
    assert vs["turns"] == 3 and vs["sessions"] == 2 and vs["avg_latency_ms"] == 850.4
    assert vs["cost_usd"] == 0.00125 and len(vs["recent_sessions"]) == 2
    # assistant turns are audited; user transcript lines are not
    voice_audit = [e for e in dashboard.audit_log() if e["kind"] == "voice"]
    assert len(voice_audit) == 1 and voice_audit[0]["status"] == "ok" and voice_audit[0]["duration_ms"] == 850.4
    assert "Hi Deepanshu" in voice_audit[0]["detail"] and voice_audit[0]["model"] == "gemini-4-live"
    # Conversation._store_turn persists both sides of a live voice turn
    conv = Conversation("test-key", "gemini-4-live", "Puck", lambda name, args: {})
    conv.session_id = "voice-live-1"
    conv._store_turn("what is open right now", "Chrome is showing the portal.", {"promptTokenCount": 55,
                     "responseTokenCount": 18}, 0.002, latency_ms=640.0)
    rows = dashboard.voice_transcript(session_id="voice-live-1")
    assert {r["role"] for r in rows} == {"user", "assistant"}
    answered = next(r for r in rows if r["role"] == "assistant")
    assert answered["latency_ms"] == 640.0 and answered["prompt_tokens"] == 55 and answered["cost_usd"] == 0.002
    # Portal snapshot and the HTTP API expose transcript + stats
    base = live.start(port=0)["url"]
    snapshot = live.portal_snapshot()
    assert snapshot["voice_stats"]["turns"] == 5 and len(snapshot["voice_turns"]) == 5
    st, data, _ = _http(base, "/api/portal")
    assert st == 200 and len(data["voice_turns"]) == 5 and data["voice_stats"]["sessions"] == 3
    assert any(a["kind"] == "voice" for a in data["audit"])


# ---------------- multi-page Google Forms + custom mappings ----------------
def test_custom_form_mappings_are_saved_matched_and_removed_safely(store):
    profile.set_value("name", "Deepanshu Sharma")
    profile.set_value("city", "New Delhi")
    profile.set_value("roll_number", "MBA-2027-042")
    label, field = profile.add_mapping("  Which   district do you live in? ", "City")
    assert label == "which district do you live in" and field == "city"
    maps = profile.list_mappings()
    assert {"label": label, "field": "city", "field_label": profile.FIELDS["city"]} in maps
    prof = profile.get_profile()
    custom_fields = [
        {"ref": "c1", "kind": "input", "type": "text", "label": "Which district do you live in?", "name": "", "id": "",
         "placeholder": "", "autocomplete": "", "aria": "", "group": "", "current": ""},
        {"ref": "c2", "kind": "input", "type": "text", "label": "Candidate Enrolment Code", "name": "", "id": "",
         "placeholder": "", "autocomplete": "", "aria": "", "group": "", "current": ""},
    ]
    # First control uses the saved mapping; the second has no mapping/alias yet
    fills, _skip = profile.plan(custom_fields, prof)
    assert fills == {"c1": "New Delhi"}
    profile.add_mapping("Candidate Enrolment Code", "roll_number")
    fills, _skip = profile.plan(custom_fields, prof)
    assert fills == {"c1": "New Delhi", "c2": "MBA-2027-042"}
    # Custom mappings also work for Google-Forms choice controls
    choice = [{"ref": "q1", "kind": "choice", "type": "choice", "label": "Which district do you live in?",
               "group": "Which district do you live in?", "aria": "", "placeholder": "", "options": ["New Delhi", "Mumbai"]}]
    assert profile.plan_choices(choice, prof)[0] == {"q1": "New Delhi"}
    # Validation
    with pytest.raises(ValueError):
        profile.add_mapping("", "city")
    with pytest.raises(ValueError):
        profile.add_mapping("Some question", "not_a_profile_field")
    # Removing a mapping is exact: it never fuzzy-deletes profile or other memories
    assert profile.remove_mapping("Which district do you live in?") is True
    assert profile.remove_mapping("Which district do you live in?") is False
    assert profile.remove_mapping("city") is False
    assert profile.get_profile()["city"] == "New Delhi" and profile.get_profile()["name"] == "Deepanshu Sharma"
    assert [m["label"] for m in profile.list_mappings()] == ["candidate enrolment code"]
    # Portal JSON snapshot + HTTP add/delete
    base = live.start(port=0)["url"]
    st, data, _ = _http(base, "/api/portal")
    assert st == 200 and data["form_mappings"][0]["label"] == "candidate enrolment code"
    assert any(f["key"] == "city" for f in data["profile_fields"])
    st, res, _ = _http(base, "/api/portal/formmap", "POST", {"label": "How old are you?", "field": "age"})
    assert st == 200 and res["mapping"] == {"label": "how old are you", "field": "age", "field_label": profile.FIELDS["age"]}
    st, data, _ = _http(base, "/api/portal")
    assert {m["label"] for m in data["form_mappings"]} == {"candidate enrolment code", "how old are you"}
    st, res, _ = _http(base, "/api/portal/formmap/delete", "POST", {"label": "How old are you?"})
    assert st == 200 and res["removed"] is True
    st, res, _ = _http(base, "/api/portal/formmap/delete", "POST", {"label": "How old are you?"})
    assert st == 400 and res["ok"] is False
    events = [a for a in dashboard.audit_log() if a["kind"] == "formmap"]
    assert any(e["name"] == "add mapping" and e["status"] == "ok" for e in events)


def test_multipage_google_form_autofill_clicks_next_but_never_submit(store):
    owner.seed_memory()
    profile.add_mapping("Domicile District", "city")

    class MultiPageFormBrowser:
        def __init__(self):
            self.page = 0
            self.clicks = 0
            self.scans = []
            self.filled_exprs = []
            self.calls = []
            pages = [
                [
                    {"ref": "deepfill0", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "name", "label": "Full name", "group": "Full name", "aria": "Full name", "current": ""},
                    {"ref": "deepfill1", "kind": "input", "type": "email", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "email", "label": "Email address", "group": "Email address", "aria": "Email", "current": ""},
                    {"ref": "deepfill2", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "", "label": "Domicile District", "group": "Domicile District", "aria": "", "current": ""},
                    {"ref": "deepfill3", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "", "label": "Aadhaar number", "group": "Aadhaar number", "aria": "", "current": ""},
                    {"ref": "deepq0", "kind": "choice", "type": "choice", "label": "Gender", "group": "Gender",
                     "aria": "Gender", "placeholder": "", "options": ["Male", "Female", "Other"], "current": ""},
                ],
                [
                    {"ref": "deepfill0", "kind": "input", "type": "text", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "", "label": "College / University", "group": "College / University", "aria": "", "current": ""},
                    {"ref": "deepfill1", "kind": "input", "type": "tel", "name": "", "id": "", "placeholder": "",
                     "autocomplete": "tel", "label": "Phone number", "group": "Phone number", "aria": "", "current": ""},
                    {"ref": "deepq0", "kind": "dropdown", "type": "dropdown", "label": "Course / Degree",
                     "group": "Course / Degree", "aria": "Course / Degree", "placeholder": "", "options": [], "current": ""},
                ],
            ]
            self.pages = pages

        def _call_raw(self, op, **kw):
            assert op == "tabs"
            return {"active": 5, "tabs": [{"id": 5, "url": "https://docs.google.com/forms/d/e/demo/viewform",
                                           "title": "Application form"}]}

        def cdp(self, expr):
            self.calls.append(expr)
            if "heads.slice" in expr:  # _JS_PAGE_STATE
                return {"sig": f"page-{self.page}", "next": "Next" if self.page == 0 else "",
                        "headings": ["Section"]}
            if "scrollIntoView" in expr:  # _JS_CLICK_NEXT
                if self.page != 0:
                    raise AssertionError("Next clicked on a page with only Submit")
                self.clicks += 1
                self.page = 1
                return "Next"
            if "async (wants)" in expr:  # _JS_CHOICE_FILL
                return {"n": 1, "done": ["Male" if self.page == 0 else "MBA (Finance)"]}
            if "Object.entries" in expr:  # _JS_FILL
                self.filled_exprs.append((self.page, expr))
                return 3 if self.page == 0 else 2
            if "data-deep-fill" in expr and "getBoundingClientRect" in expr:  # _JS_SCAN
                self.scans.append(self.page)
                return self.pages[self.page]
            raise AssertionError(expr[:120])

    b = MultiPageFormBrowser()

    def fake_eval(browser, tab_id, expression, by_value=True):
        return browser.cdp(expression)

    import vani.profile as profile_mod
    orig = profile_mod._cdp_eval
    profile_mod._cdp_eval = fake_eval
    try:
        out = profile.autofill_page(b, profile.get_profile())
    finally:
        profile_mod._cdp_eval = orig
    assert "Filled 7 field(s) from your profile across 2 page(s)" in out
    assert "skipped 1 payment/password field(s)" in out
    assert "Selected: Male, MBA (Finance)" in out
    assert b.clicks == 1 and b.page == 1 and b.scans == [0, 1]
    page0_expr = b.filled_exprs[0][1]
    assert "Deepanshu Sharma" in page0_expr and "Your City" in page0_expr  # profile value + custom mapping
    assert "+91 90000 00000" not in page0_expr and "Aadhaar" not in page0_expr  # sensitive field never filled
    assert "+91 90000 00000" in b.filled_exprs[1][1] and "Your College / University" in b.filled_exprs[1][1]
    # The two pages were scanned exactly once each (page 2 only after Next)
    assert len(b.scans) == 2
    # Single-page form: no Next → no extra clicks and the classic message stays the same
    b2 = MultiPageFormBrowser()
    b2.page = 1
    b2.cdp = lambda expr: (b2.pages[1] if ("data-deep-fill" in expr and "getBoundingClientRect" in expr)
                           else {"sig": "last", "next": "", "headings": []} if "heads.slice" in expr
                           else {"n": 1, "done": ["MBA (Finance)"]} if "async (wants)" in expr
                           else 2 if "Object.entries" in expr
                           else (_ for _ in ()).throw(AssertionError(expr[:80])))
    profile_mod._cdp_eval = fake_eval
    try:
        out2 = profile.autofill_page(b2, profile.get_profile())
    finally:
        profile_mod._cdp_eval = orig
    assert out2.startswith("Filled 3 field(s) from your profile in https://docs.google.com/forms") and "page(s)" not in out2
    assert b2.clicks == 0


# ---------------- PDF OCR + encrypted uploads + citations/preview ----------------
@pytest.mark.skipif(not sb.capabilities()["ocr"], reason="local OCR engine (pypdfium2 + winocr) not installed")
def test_pdf_ocr_dpapi_encrypted_upload_search_citations_preview_and_portal(store):
    pdf = make_scanned_pdf_bytes(["Scanned Notes: Project Notes AI 8.5 CGPA", "ARIMA Prophet forecasting project 2026"])
    res = sb.add_pdf_bytes("Scanned Notes.pdf", pdf, title="Scanned Notes")
    assert res["ok"] and res["pages"] == 1 and res["ocr_pages"] >= 1 and res["docs"] == 1
    value = pathlib.Path(res["value"])
    assert value.is_file() and value.name.endswith((".pdf", ".pdf.enc"))
    raw = value.read_bytes()
    if sb._dpapi() is not None:
        assert res["encrypted"] is True and raw.startswith(b"DEEPPDF1\n") and b"%PDF-" not in raw[:64]
    else:
        assert raw.startswith(b"%PDF-")
    # OCR text is searchable locally with a page citation
    hits = sb.search("Prophet forecasting")
    assert hits and hits[0]["kind"] == "pdf" and hits[0]["page"] == 1
    assert "Scanned Notes — page 1" in hits[0]["title"]
    prev = sb.doc_preview(hits[0]["path"], max_chars=400)
    assert prev["ok"] and prev["page"] == 1 and prev["chars"] >= 20 and "Prophet" in prev["text"]
    # Reindexing the encrypted/scanned file decrypts + OCRs it again
    again = sb.reindex_source(str(value))
    assert again["pages"] == 1 and again["ocr_pages"] >= 1
    # Source detail advertises OCR + encryption
    src = next(s for s in sb.list_sources() if s["value"] == str(value))
    assert "OCR on 1 page(s)" in src["detail"] and ("encrypted (DPAPI)" in src["detail"] or sb._dpapi() is None)
    # Portal: capabilities, search page citations, text preview endpoint, upload endpoint with OCR
    base = live.start(port=0)["url"]
    st, data, _ = _http(base, "/api/portal")
    assert st == 200 and data["second_brain"]["capabilities"]["ocr"] is True
    assert "DPAPI" in data["second_brain"]["capabilities"]["pdf_encryption"] or sb._dpapi() is None
    st, sr, _ = _http(base, "/api/portal/search?q=Prophet%20forecasting")
    assert st == 200 and sr["results"] and sr["results"][0]["page"] == 1
    path_q = urllib.request.quote(sr["results"][0]["path"], safe="")
    st, doc, _ = _http(base, f"/api/portal/doc?path={path_q}")
    assert st == 200 and doc["ok"] and doc["page"] == 1 and "Prophet" in doc["text"]
    st, missing, _ = _http(base, "/api/portal/doc?path=deep-note%3A%2F%2Fnot-there")
    assert st == 404 and missing["ok"] is False
    p2 = make_scanned_pdf_bytes(["Second Uploaded Scan mentions pangolin habitat survey"])
    st, up, _ = _http(base, "/api/portal/pdf", "POST", {"filename": "Survey Scan.pdf",
                                                        "data": base64.b64encode(p2).decode()})
    assert st == 200 and up["ok"] and up["ocr_pages"] >= 1 and up["encrypted"] is (sb._dpapi() is not None)
    st, sr2, _ = _http(base, "/api/portal/search?q=pangolin%20habitat")
    assert st == 200 and sr2["results"] and "Survey Scan.pdf" in sr2["results"][0]["title"]
    assert sr2["results"][0]["page"] == 1
    # Plain text PDFs still index without OCR
    t = sb.add_pdf_bytes("Text.pdf", make_pdf_bytes("Plain text layer PDF about Project Notes risk models"))
    assert t["pages"] == 1 and t["ocr_pages"] == 0 and t["encrypted"] is (sb._dpapi() is not None)


# ---------------- tab reuse for already-open sites ----------------
def test_open_site_reuses_existing_tab_focuses_or_navigates(monkeypatch):
    ec = EverydayChrome()
    tabs = [
        {"id": 10, "windowId": 1, "url": "https://www.youtube.com/watch?v=abc", "title": "Video", "active": False},
        {"id": 11, "windowId": 1, "url": "https://github.com/", "title": "GitHub", "active": True},
    ]
    calls = []
    front = []

    def fake_call_raw(op, **kw):
        calls.append((op, dict(kw)))
        if op == "all_tabs":
            return {"tabs": [dict(t) for t in tabs]}
        if op == "tabs":
            return {"active": 11, "tabs": [dict(t) for t in tabs]}
        if op == "activate":
            for t in tabs:
                t["active"] = t["id"] == kw["tabId"]
            return {}
        if op == "navigate":
            return {"tabId": kw["tabId"]}
        if op == "new_tab":
            tabs.append({"id": 99, "windowId": 1, "url": kw.get("url", ""), "active": True})
            return {"tabId": 99}
        if op == "focus":
            return {}
        if op == "tab_info":
            tid = kw.get("tabId") or 11
            t = next((x for x in tabs if x["id"] == tid), tabs[-1])
            return {"id": t["id"], "url": t["url"], "status": "complete", "title": t.get("title", "")}
        raise AssertionError(op)

    ec._call_raw = fake_call_raw
    monkeypatch.setattr(ec, "_front", lambda: front.append(1))
    monkeypatch.setattr(ec, "_wf", lambda *a, **k: None)
    monkeypatch.setattr(ec, "_wait_loaded", lambda *a, **k: None)
    # 1) "open youtube" when a YouTube tab is already open in another window: focus it, no new tab
    msg = ec.open_site("https://youtube.com/")
    assert msg == "Focused the existing youtube.com tab."
    assert ("activate", {"tabId": 10}) in calls and not any(op == "new_tab" for op, _ in calls)
    assert not any(op == "navigate" for op, _ in calls)
    assert front
    # 2) searching YouTube reuses and navigates the same tab (instead of duplicating YouTube tabs)
    calls.clear()
    msg = ec.open_site("https://www.youtube.com/results?search_query=laptops")
    assert "in the existing youtube.com tab" in msg
    assert ("activate", {"tabId": 10}) in calls
    assert any(op == "navigate" and kw.get("tabId") == 10 and "search_query=laptops" in kw.get("url", "") for op, kw in calls)
    assert not any(op == "new_tab" for op, _ in calls)
    # 3) a site with no open tab opens a new tab as before
    calls.clear()
    msg = ec.open_site("https://example.org/")
    assert any(op == "new_tab" and kw.get("url") == "https://example.org/" for op, kw in calls) and "new tab" in msg
    # 4) a tab another agent is working in is not stolen: open a new tab instead
    calls.clear()
    ec._owners()[10] = threading.get_ident() + 777
    msg = ec.open_site("https://youtube.com/")
    assert any(op == "new_tab" for op, _ in calls) and "new tab" in msg
    ec._owners().pop(10, None)
    # 5) older bridge without "all_tabs": falls back to "tabs" of the current window
    calls.clear()

    def old_bridge(op, **kw):
        calls.append((op, dict(kw)))
        if op == "all_tabs":
            raise RuntimeError("Unknown command all_tabs")
        if op == "tabs":
            return {"active": 11, "tabs": [{"id": 11, "url": "https://github.com/", "title": "GitHub", "active": True},
                                           {"id": 12, "url": "https://www.youtube.com/", "title": "YouTube", "active": False}]}
        if op == "activate":
            return {}
        if op == "focus":
            return {}
        if op == "tab_info":
            return {"url": "https://www.youtube.com/", "status": "complete", "title": "YouTube"}
        raise AssertionError(op)

    ec._call_raw = old_bridge
    msg = ec.open_site("https://youtube.com/")
    assert msg == "Focused the existing youtube.com tab." and ("activate", {"tabId": 12}) in calls


def test_quick_run_uses_open_site_for_sites_and_search():
    class ReuseBrowser:
        def __init__(self):
            self.reused = []
            self.new_tabs = []

        def open_site(self, url):
            self.reused.append(url)
            return f"Focused the existing tab for {url}."

        def new_tab(self, url):
            self.new_tabs.append(url)
            return f"Opened {url}"

    b = ReuseBrowser()
    agent = SimpleNamespace(browser=b, stop_event=threading.Event(), confirm=Mock(return_value=True))
    assert quick.run(quick.parse("open YouTube and GitHub"), agent) == "Opened youtube.com, github.com in Chrome."
    assert quick.run(quick.parse("search for laptops on Google"), agent) == "Opened a Google search for 'laptops' in Chrome."
    assert b.reused == ["https://youtube.com/", "https://github.com/", "https://www.google.com/search?q=laptops"]
    assert b.new_tabs == []


# ---------------- COM first-chance warning filtered out of the log ----------------
def test_faulthandler_filter_collapses_harmless_com_report_and_keeps_real_crashes():
    from vani import app as app_mod
    lines = [
        "[vani] ready\n",
        "Windows fatal exception: code 0x8001010d\n",
        "\n",
        "Thread 0x000090a0 (most recent call first):\n",
        "  <no Python frame>\n",
        "\n",
        "Thread 0x0000ba64 (most recent call first):\n",
        "  File \"C:\\deep\\listener.py\", line 187 in _loop\n",
        "\n",
        "[answer] still alive\n",
        "Windows fatal exception: code 0xc0000005\n",
        "\n",
        "Thread 0x00001111 (most recent call first):\n",
        "  File \"C:\\deep\\crash.py\", line 10 in boom\n",
        "\n",
        "end\n",
    ]
    out: list[str] = []
    app_mod._filter_faulthandler_lines(lines, out.append)
    text = "".join(out)
    assert "[vani] ready\n" in text and "[answer] still alive\n" in text and "end\n" in text
    assert text.count("[com] ignored handled Windows COM first-chance 0x8001010d (no crash)\n") == 1
    assert "listener.py" not in text and "0x8001010d" not in text.replace("0x8001010d (no crash)", "")
    assert "Windows fatal exception: code 0xc0000005" in text and "crash.py" in text
    # A COM report right before EOF still produces the marker
    out2: list[str] = []
    app_mod._filter_faulthandler_lines(["Windows fatal exception: code 0x8001010d\n", "\n",
                                        "Thread 0x1 (most recent call first):\n", "  <no Python frame>\n"], out2.append)
    assert out2 == ["[com] ignored handled Windows COM first-chance 0x8001010d (no crash)\n"]
