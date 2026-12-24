"""0.17.0 comprehensive release: PWA portal + analytics v2, router quota monitor, proactive briefing +
reminders/routines/jobs portal tools, cloud privacy controls, GitHub token + source refresh + brain voice commands,
and opt-in token-protected LAN/PWA access."""
from __future__ import annotations

import base64
import csv
import http.client
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import (briefing, career, config, dashboard, features, live, owner, privacy, profile, quick, router,
                  second_brain as sb, trust, usage, vault, watchers)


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
    out += b"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"
    return out


def make_png() -> bytes:
    from PIL import Image
    import io
    b = io.BytesIO()
    Image.new("RGB", (8, 8), "navy").save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(dashboard, "HTML_PATH", env_sandbox / "dashboard.html")
    monkeypatch.setattr(sb, "DB", env_sandbox / "sb.db")
    monkeypatch.setattr(sb, "UPLOADS", env_sandbox / "brain_uploads")
    monkeypatch.setattr(sb, "GITHUB_TOKEN_FILE", env_sandbox / "github_token.dat")
    monkeypatch.setattr(career, "DB", env_sandbox / "jobs.db")
    monkeypatch.setattr(career, "CAREER_DIR", env_sandbox / "career")
    monkeypatch.setattr(privacy, "FILE", env_sandbox / "privacy.json")
    monkeypatch.setattr(privacy, "FILE", env_sandbox / "privacy.json")
    privacy.reset_stats()
    monkeypatch.setattr(watchers, "STORE", env_sandbox / "watchers.json")
    monkeypatch.setattr(watchers, "MANAGER", None)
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


def _http(port, path, method="GET", data=None, headers=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    hdr = {"Content-Type": "application/json", **(headers or {})}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=hdr)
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


def _raw(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    data = json.dumps(body).encode() if body is not None else None
    hdrs = dict(headers or {})
    if data is not None:
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=data, headers=hdrs)
    r = conn.getresponse()
    raw = r.read()
    status, hdrs_out = r.status, {k.lower(): v for k, v in r.getheaders()}
    conn.close()
    return status, hdrs_out, raw


# ---------------- PWA + analytics v2 ----------------
def test_portal_pwa_manifest_sw_icons_mobile_ui_and_range(store):
    info = live.start(port=0)
    port, base = info["port"], info["url"]
    try:
        st, page, hdrs = _http(port, "/")
        assert st == 200
        for marker in ('rel="manifest" href="/manifest.webmanifest"', 'name="theme-color"', 'rel="apple-touch-icon"',
                       "installBtn", "Today & routines", "Providers & quota", "Cloud sharing control", "rangeDays",
                       "taskCsv", "auditCsv", "briefText", "privacySave", "ghTokenSave", "refreshSources",
                       "serviceWorker", "@media(max-width:720px)", "Open on phone (LAN"):
            assert marker in page, marker
        st, man, hdrs = _http(port, "/manifest.webmanifest")
        assert st == 200 and man["name"].startswith("Deep") and man["short_name"] == "Deep"
        assert man["display"] == "standalone" and man["start_url"] == "/"
        assert {i["sizes"] for i in man["icons"]} == {"192x192", "512x512"}
        assert "manifest+json" in hdrs.get("Content-Type", "")
        st, sw, hdrs = _http(port, "/sw.js")
        assert st == 200 and "deep-portal-v22" in sw and "caches" in sw and "Deep is offline" in sw
        assert hdrs.get("Service-Worker-Allowed") == "/" and "javascript" in hdrs.get("Content-Type", "")
        for path in ("/pwa-192.png", "/pwa-512.png"):
            st, hdrs, raw_icon = _raw(port, "GET", path)
            assert st == 200 and raw_icon.startswith(b"\x89PNG") and hdrs.get("content-type") == "image/png"
        # analytics range parameter: 7 / 30 / 90 days, default 14, clamped
        for days in (7, 30, 90):
            st, data, _ = _http(port, f"/api/portal?days={days}")
            assert st == 200 and data["range_days"] == days and len(data["analytics"]["days"]) == days
        st, data, _ = _http(port, "/api/portal")
        assert data["range_days"] == 14 and len(data["analytics"]["days"]) == 14
        st, data, _ = _http(port, "/api/portal?days=500")
        assert 1 <= data["range_days"] <= 90
        # new snapshot blocks exist even with empty stores
        for key in ("privacy", "quota", "routing", "reminders", "routines", "jobs", "briefing", "github_token", "pwa"):
            assert key in data, key
        assert data["pwa"]["service_worker"] == "/sw.js" and data["pwa"]["lan_enabled"] is False
        assert "categories" in data["privacy"] and len(data["privacy"]["categories"]) == len(privacy.CATEGORIES)
    finally:
        live.stop()


# ---------------- router quota + routing ----------------
def test_router_quota_report_routing_and_portal_endpoints(store):
    today = time.strftime("%Y-%m-%d")
    yday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
    old = time.strftime("%Y-%m-%d", time.localtime(time.time() - 30 * 86400))
    usage.LOG.parent.mkdir(parents=True, exist_ok=True)
    with usage.LOG.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "model", "audio_in", "text_in", "audio_out", "text_out", "usd"])
        w.writerow([f"{today} 09:00:00", "sensenova-6.9-flash", 0, 1500, 0, 300, "0.000000"])
        w.writerow([f"{yday} 10:00:00", "nvidia/nemotron", 0, 2000, 0, 500, "0.012300"])
        w.writerow([f"{yday} 10:05:00", "gemini-4-live", 1000, 300, 500, 100, "0.004000"])
        w.writerow([f"{old} 10:00:00", "nvidia/nemotron", 0, 9000, 0, 9000, "0.500000"])
    router.record("sensenova-6.9-flash", True, 800)
    router.record("nvidia/nemotron", False, 0, "HTTP 429 rate limit")
    router.record("nvidia/nemotron", False, 0, "HTTP 429 rate limit")
    chain = [{"id": "sensenova", "name": "SenseNova", "model": "sensenova-6.9-flash"},
             {"id": "nvidia", "name": "NVIDIA", "model": "nvidia/nemotron"}]
    q = router.quota_report(days=7, chain=chain)
    rows = {r["model"]: r for r in q["providers"]}
    sv = rows["sensenova-6.9-flash"]
    assert sv["primary"] is True and sv["free"] is True and sv["calls"] == 1 and sv["cost_usd"] == 0.0
    assert sv["ok"] == 1 and sv["tokens_in"] == 1500 and sv["provider_id"] == "sensenova"
    nv = rows["nvidia/nemotron"]
    assert nv["free"] is False and nv["calls"] == 1 and nv["cost_usd"] == 0.0123 and nv["today_cost_usd"] == 0.0
    assert nv["cooling"] is True and nv["cooldown_s"] > 0 and nv["fail"] == 2 and "429" in nv["last_error"]
    assert "gemini-4-live" in rows and rows["gemini-4-live"]["calls"] == 1 and rows["gemini-4-live"]["cost_usd"] == 0.004
    assert q["totals"]["calls"] == 3 and abs(q["totals"]["cost_usd"] - 0.0163) < 1e-9
    assert abs(q["totals"]["today_cost_usd"] - 0.0) < 1e-9
    assert q["smart"]["enabled"] in (True, False) and "description" in q["smart"]
    # routing preview honours explicit VANI_STRONG_MODEL + smart router feature
    env_on = {"VANI_STRONG_MODEL": "strong-model-x", "VANI_SMART_ROUTER": "1"}
    plan_c = router.route_plan(chain, "refactor this Python module and fix the bug in the algorithm", env=env_on)
    assert plan_c["complexity"] == "complex" and plan_c["chosen_model"] == "strong-model-x"
    assert plan_c["primary_model"] == "sensenova-6.9-flash" and plan_c["strong_model"] == "strong-model-x"
    assert plan_c["fallback_chain"] == ["nvidia/nemotron"]
    plan_s = router.route_plan(chain, "what time is it", env=env_on)
    assert plan_s["complexity"] == "simple" and plan_s["chosen_model"] == "sensenova-6.9-flash"
    plan_off = router.route_plan(chain, "refactor this Python module and fix the bug",
                                 env={"VANI_STRONG_MODEL": "x", "VANI_SMART_ROUTER": "0"})
    assert plan_off["chosen_model"] == "sensenova-6.9-flash" and plan_off["smart_enabled"] is False
    # Portal endpoints: quota in snapshot, route preview, cooldown reset
    import os
    os.environ["VANI_STRONG_MODEL"] = "strong-model-x"
    os.environ["VANI_SMART_ROUTER"] = "1"
    os.environ["SENSENOVA_API_KEY"] = "test-key"
    try:
        live.start(port=0)
        port = live._STATE["port"]
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["quota"]["providers"] and data["quota"]["totals"]["calls"] >= 3
        assert any(p["model"] == "nvidia/nemotron" and p["cooling"] for p in data["quota"]["providers"])
        st, res, _ = _http(port, "/api/portal/route", "POST", {"task": "refactor the Python module and fix the bug"})
        assert st == 200 and res["plan"]["chosen_model"] == "strong-model-x"
        st, res, _ = _http(port, "/api/portal/route", "POST", {"task": "what time is it"})
        assert st == 200 and res["plan"]["chosen_model"] == "sensenova-6.9-flash"
        st, res, _ = _http(port, "/api/portal/router/reset", "POST", {"model": "nvidia/nemotron"})
        assert st == 200 and res["reset"] == "nvidia/nemotron"
        assert all(p["model"] != "nvidia/nemotron" for p in router.snapshot())
        st, res, _ = _http(port, "/api/portal/router/reset", "POST", {})
        assert st == 200 and res["reset"] == "all" and router.snapshot() == []
        assert any(a["kind"] == "router" for a in dashboard.audit_log())
    finally:
        os.environ.pop("VANI_STRONG_MODEL", None)
        os.environ.pop("VANI_SMART_ROUTER", None)
        os.environ.pop("SENSENOVA_API_KEY", None)
        live.stop()


# ---------------- cloud privacy controls ----------------
def test_privacy_toggles_redaction_hooks_and_portal(store):
    owner.seed_memory()
    p = profile.get_profile()
    email, phone, city = p["email"], p["phone"], p["city"]
    assert privacy.snapshot()["enabled"] is False and privacy.blocked() == set()
    # nothing blocked → text unchanged
    sample = f"Email {email}, phone {phone}, lives in {city}, name {p['name']}"
    assert privacy.redact(sample) == sample
    snap = privacy.set_blocked(["contact", "address"])
    assert snap["blocked"] == ["address", "contact"] and snap["enabled"] is True
    by_id = {c["id"]: c for c in snap["categories"]}
    assert by_id["contact"]["blocked"] and by_id["contact"]["values"] >= 2
    assert by_id["address"]["values"] >= 2 and by_id["work"]["blocked"] is False
    red = privacy.redact(sample)
    assert email not in red and phone not in red and city not in red
    assert "Deepanshu Sharma" in red and red.count("[hidden]") >= 3
    assert privacy.snapshot()["redactions"] >= 3
    # owner context for forms gets masked when passed through redact (agent hint path)
    ctx = privacy.redact(owner.context_for("fill this form with my details"))
    assert email not in ctx and phone not in ctx and "[hidden]" in ctx
    # brain snippets can be blocked entirely
    privacy.set_blocked(["brain_snippets"])
    assert privacy.brain_snippets_blocked() is True
    # Live tool dispatcher + agent tool dispatcher honour it
    from vani import app as app_mod
    from vani.conversation import Conversation
    w = app_mod.Worker.__new__(app_mod.Worker)
    w.cfg = SimpleNamespace(model="test-model")
    res = w._tool("search_brain", {"query": "Project Notes"})
    assert "hidden from cloud AI" in res["result"] and "Project Notes" not in res["result"]
    from vani.agent import Agent
    a = Agent.__new__(Agent)
    a.browser = None
    assert "hidden from cloud AI" in a._execute("search_brain", {"query": "Project Notes"})
    # with snippets allowed but contact blocked, tool results are redacted
    privacy.set_blocked(["contact"])
    sb.ingest_text("Contact card", f"Reach Deepanshu at {email} or {phone}.", kind="note", key="contact-card")
    res2 = w._tool("search_brain", {"query": "Reach Deepanshu"})
    assert "hidden from cloud AI" not in res2["result"] and email not in res2["result"] and "[hidden]" in res2["result"]
    conv = Conversation("k", "gemini-4-live", "Puck", lambda n, args: {"result": f"mail {email}"})
    conv._tools([{"id": "c1", "name": "search_brain", "args": {}}])
    msg = conv._out.get_nowait()
    sent = msg["toolResponse"]["functionResponses"][0]["response"]["result"]
    assert email not in sent and "[hidden]" in sent
    # Live system prompt also goes through the same redaction (owner facts blocked → name/website hidden)
    privacy.set_blocked(["owner_facts"])
    sys_txt = conv._setup()["setup"]["systemInstruction"]["parts"][0]["text"]
    assert owner.OWNER_NAME not in sys_txt and owner.OWNER_WEBSITE.rstrip("/") not in sys_txt
    assert "[hidden]" in sys_txt
    privacy.set_blocked(["contact"])  # back to the earlier state for the portal checks below
    # second_brain search_context itself stays local/full; privacy is applied where cloud context is built
    assert email in sb.search_context("Reach Deepanshu", limit=1) or phone in sb.search_context("Reach Deepanshu", limit=1)
    # validation + portal snapshot/save
    with pytest.raises(ValueError):
        privacy.set_blocked(["not-a-category"])
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["privacy"]["blocked"] == ["contact"]
        st, res, _ = _http(port, "/api/portal/privacy", "POST", {"blocked": ["contact", "address", "work"]})
        assert st == 200 and res["privacy"]["blocked"] == ["address", "contact", "work"]
        assert privacy.blocked() == {"contact", "address", "work"}
        st, res, _ = _http(port, "/api/portal/privacy", "POST", {"blocked": "contact"})
        assert st == 400 and res["ok"] is False
        st, res, _ = _http(port, "/api/portal/privacy", "POST", {"blocked": []})
        assert st == 200 and res["privacy"]["enabled"] is False
        ev = [a for a in dashboard.audit_log() if a["kind"] == "privacy"]
        assert ev and "fetch" not in json.dumps(ev).lower() and email not in json.dumps(ev)
        assert any(a["name"] == "update cloud sharing rules" and a["status"] == "ok" for a in ev)
    finally:
        live.stop()


# ---------------- proactive assistant: briefing + reminders/routines/jobs ----------------
def test_briefing_reminders_routines_jobs_and_portal(store):
    now = datetime(2026, 12, 21, 9, 0, 0)  # Monday
    mgr = watchers.manager()
    due = datetime(2026, 12, 21, 14, 30).timestamp()
    mgr.add_reminder("Submit the finance assignment", due)
    mgr.add_routine("Morning start", "09:00", "morning briefing", days=[0, 1, 2, 3, 4])
    mgr.add_routine("Weekend cleanup", "10:00", "organize my downloads", days=[5, 6])
    a = career.add_application("Acme Corp", "Finance Intern")
    old_ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(due - 10 * 86400))
    con = career._connect()
    con.execute("UPDATE applications SET applied_at=? WHERE id=?", (old_ts, a["id"]))
    con.commit(); con.close()
    career.add_application("Beta Ltd", "Analyst", status="interview")
    # a failed source and a stale web source show up in the briefing
    sb.register_source("url", "https://fresh.test/", "Fresh page", tag="src:url:https://fresh.test/")
    sb.register_source("url", "https://stale.test/", "Stale page", tag="src:url:https://stale.test/")
    con = sb._connect()
    con.execute("UPDATE sources SET last_indexed=? WHERE value=?", (time.time() - 48 * 3600, "https://stale.test/"))
    con.commit(); con.close()
    sb.register_source("github", "https://github.com/o/broken", "Broken repo", tag="src:github:https://github.com/o/broken",
                       status="error", detail="HTTP 500")
    b = briefing.morning_briefing(now=now)
    assert b["greeting"] == "Good morning" and b["name"] == "Deepanshu Sharma" and "Monday, 21 December 2026" in b["date"]
    assert [r["text"] for r in b["reminders"]] == ["Submit the finance assignment"]
    assert {r["name"] for r in b["routines"]} == {"Morning start"}  # weekend routine not on Monday
    fu = [j for j in b["followups"] if j["company"] == "Acme Corp"]
    assert fu and 9 <= fu[0]["age_days"] <= 11 and "Follow up with Acme Corp" in " ".join(b["items"])
    assert any("Submit the finance assignment" in x for x in b["items"])
    assert any("stale" in x.lower() for x in b["items"]) and any("errors" in x for x in b["items"])
    for expected in ("Good morning, Deepanshu Sharma", "Submit the finance assignment", "09:00 — Morning start",
                     "Acme Corp", "follow up", "Second Brain:", "Action items:"):
        assert expected in b["text"], expected
    assert dashboard._outcome(b["text"] + " 0 failed") == "done"  # "0 failed" in a briefing is a success
    assert dashboard._outcome("It failed: permission denied") == "failed"
    assert dashboard.classify_task("morning briefing") == "Briefing / Today"
    # a local briefing that mentions failed tasks is still recorded as done when the app marks it done
    tid = dashboard.record_task("morning briefing", 0.02, "Tasks: 11 done, 2 failed", source="local", status="done")
    row = next(t for t in dashboard.recent_tasks(10) if t["id"] == tid)
    assert row["status"] == "done" and row["error"] == ""
    # quick commands
    for phrase in ("morning briefing", "brief me", "aaj ki briefing", "daily briefing", "good morning deep"):
        assert quick.parse(phrase) == ("briefing", None), phrase
    agent = SimpleNamespace(browser=None, stop_event=threading.Event(), confirm=Mock(return_value=True))
    out = quick.run(quick.parse("morning briefing"), agent)
    assert "Here is your briefing" in out and "Deepanshu Sharma" in out
    # portal snapshot + endpoints
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["briefing"]["name"] == "Deepanshu Sharma"
        assert len(data["reminders"]) == 1 and len(data["routines"]) == 2
        assert len(data["jobs"]) == 2 and data["job_stats"]["total"] == 2
        assert next(j for j in data["jobs"] if j["company"] == "Acme Corp")["followup"] is True
        st, b2, _ = _http(port, "/api/portal/briefing")
        assert st == 200 and b2["ok"] and "Here is your briefing" in b2["briefing"]["text"]
        # reminders
        st, res, _ = _http(port, "/api/portal/reminder", "POST", {"text": "Call the bank", "minutes": 45})
        assert st == 200 and res["ok"] and res["reminder"]["text"] == "Call the bank"
        assert len(res["reminders"]) == 2
        st, res, _ = _http(port, "/api/portal/reminder", "POST", {"text": "Later", "due": "2030-01-02T10:30"})
        assert st == 200 and res["reminder"]["due"] > time.time()
        st, res, _ = _http(port, "/api/portal/reminder", "POST", {"text": "Too late", "minutes": -5})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/reminder", "POST", {"text": "Past", "due": "2020-01-01T10:00"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/reminder", "POST", {"text": "", "minutes": 10})
        assert st == 400
        # routines
        st, res, _ = _http(port, "/api/portal/routine", "POST",
                           {"name": "Evening wrap", "time": "21:30", "command": "what is open right now", "days": "weekdays"})
        assert st == 200 and res["routine"]["time"] == "21:30" and res["routine"]["days"] == [0, 1, 2, 3, 4]
        st, res, _ = _http(port, "/api/portal/routine", "POST",
                           {"name": "Sunday review", "time": "9:05", "command": "second brain stats", "days": [6]})
        assert st == 200 and res["routine"]["time"] == "09:05" and res["routine"]["days"] == [6]
        st, res, _ = _http(port, "/api/portal/routine", "POST", {"time": "25:99", "command": "x"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/routine", "POST", {"time": "09:00", "command": ""})
        assert st == 400
        # delete an item (reminder/routine)
        rid = watchers.manager().items()["reminders"][0]["id"]
        st, res, _ = _http(port, "/api/portal/item/delete", "POST", {"id": rid})
        assert st == 200 and res["removed"] is True and len(res["reminders"]) == 2
        st, res, _ = _http(port, "/api/portal/item/delete", "POST", {"id": 99999})
        assert st == 400
        # jobs
        st, res, _ = _http(port, "/api/portal/job", "POST",
                           {"company": "Gamma Inc", "role": "Data Analyst", "url": "https://gamma.test/job", "status": "applied"})
        assert st == 200 and res["application"]["company"] == "Gamma Inc" and len(res["jobs"]) == 3
        jid = res["application"]["id"]
        st, res, _ = _http(port, "/api/portal/job/update", "POST", {"id": jid, "status": "interview", "notes": "HR round"})
        assert st == 200 and res["application"]["status"] == "interview" and res["application"]["notes"] == "HR round"
        st, res, _ = _http(port, "/api/portal/job/update", "POST", {"id": jid, "status": "nonsense"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/job", "POST", {"company": "", "role": ""})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/job/delete", "POST", {"id": jid})
        assert st == 200 and len(res["jobs"]) == 2
        st, res, _ = _http(port, "/api/portal/job/delete", "POST", {"id": jid})
        assert st == 400
        kinds = {a["kind"] for a in dashboard.audit_log()}
        assert {"routine", "job"} <= kinds
    finally:
        live.stop()


# ---------------- GitHub token + source refresh + brain commands ----------------
def test_github_token_encrypted_refresh_and_brain_quick_commands(store, monkeypatch):
    if sb._dpapi() is None:
        pytest.skip("Windows DPAPI not available")
    assert sb.github_token_status() == {"configured": False, "source": ""}
    tok = "ghp_example_secret_token_1234567890"
    sb.set_github_token(tok)
    raw = sb.GITHUB_TOKEN_FILE.read_bytes()
    assert raw.startswith(b"DEEPTKN1\n") and tok.encode() not in raw
    assert sb.github_token() == tok and sb.github_token_status() == {"configured": True, "source": "encrypted file"}
    monkeypatch.setenv("VANI_GITHUB_TOKEN", "env-token-wins")
    assert sb.github_token() == "env-token-wins"
    monkeypatch.delenv("VANI_GITHUB_TOKEN")
    assert sb.github_token() == tok
    with pytest.raises(ValueError):
        sb.set_github_token("bad token with spaces")
    # token sent to GitHub API from encrypted store
    seen_auth = []
    def fake_http(url, headers=None, timeout=20.0):
        seen_auth.append((url, (headers or {}).get("Authorization", "")))
        if url.endswith("/repos/acme/private-repo"):
            return 200, json.dumps({"full_name": "acme/private-repo", "default_branch": "main", "description": "Secret project",
                                    "html_url": "https://github.com/acme/private-repo"}).encode(), {}
        if url.endswith("/readme"):
            return 200, json.dumps({"name": "README.md", "content": base64.b64encode(b"# Private repo readme").decode()}).encode(), {}
        if "/git/trees/" in url:
            return 200, json.dumps({"tree": []}).encode(), {}
        raise AssertionError(url)
    monkeypatch.setattr(sb, "_http_get", fake_http)
    res = sb.add_github_repo("acme/private-repo")
    assert res["title"] == "acme/private-repo" and res["docs"] >= 2
    assert any(u.endswith("/repos/acme/private-repo") and a == f"Bearer {tok}" for u, a in seen_auth)
    # refresh_due / refresh_all_web
    calls = []
    def fake_reindex(value):
        calls.append(value)
        if "broken" in value:
            raise RuntimeError("HTTP 500")
        return {"ok": True, "title": value, "docs": 1}
    monkeypatch.setattr(sb, "reindex_source", fake_reindex)
    sb.register_source("url", "https://fresh.example/", "Fresh", tag="src:url:https://fresh.example/")
    sb.register_source("url", "https://stale.example/", "Stale", tag="src:url:https://stale.example/")
    con = sb._connect(); con.execute("UPDATE sources SET last_indexed=? WHERE value=?", (time.time() - 48 * 3600, "https://stale.example/")); con.commit(); con.close()
    sb.register_source("url", "https://broken.example/", "Broken", tag="src:url:https://broken.example/", status="error")
    sb.register_source("pdf", "/tmp/x.pdf", "PDF", tag="src:pdf:/tmp/x.pdf")
    sb.register_source("url", "https://owner.test/", "Owner site", tag="owner:website")
    out = sb.refresh_due(max_age_hours=24)
    assert "https://stale.example/" in calls and "https://broken.example/" in calls
    assert "https://fresh.example/" not in calls and "/tmp/x.pdf" not in calls and "https://owner.test/" not in calls
    assert out["refreshed"] == 1 and out["failed"] == 1 and out["skipped"] == 2  # fresh URL + fresh GitHub repo
    assert any(r["ok"] is False and "broken" in r["value"] for r in out["results"])
    calls.clear()
    out2 = sb.refresh_all_web()
    assert set(calls) >= {"https://fresh.example/", "https://stale.example/", "https://broken.example/"}
    assert "https://owner.test/" not in calls and "/tmp/x.pdf" not in calls
    assert out2["failed"] == 1 and out2["refreshed"] == len(calls) - 1
    # portal token save/clear + refresh endpoint + snapshot
    live.start(port=0)
    port = live._STATE["port"]
    try:
        st, data, _ = _http(port, "/api/portal")
        assert st == 200 and data["github_token"]["configured"] is True
        assert tok not in json.dumps(data)  # never exposed in portal JSON
        st, res, _ = _http(port, "/api/portal/github-token", "POST", {"token": "ghp_new_token_abcdefghijkl"})
        assert st == 200 and res["ok"] and res["configured"] is True and res["source"] == "encrypted file"
        assert "ghp_new_token" not in json.dumps(res)
        assert sb.github_token() == "ghp_new_token_abcdefghijkl"
        st, res, _ = _http(port, "/api/portal/github-token", "POST", {"token": "bad token"})
        assert st == 400
        st, res, _ = _http(port, "/api/portal/github-token", "POST", {"clear": True})
        assert st == 200 and res["configured"] is False and not sb.GITHUB_TOKEN_FILE.exists()
        calls.clear()
        st, res, _ = _http(port, "/api/portal/sources/refresh", "POST", {})
        assert st == 200 and res["ok"] and res["failed"] == 1 and res["refreshed"] == len(calls) - 1
        ev = [a for a in dashboard.audit_log() if a["kind"] == "brain"]
        assert any(a["name"] == "refresh web sources" for a in ev)
        assert any(a["name"] == "github token saved" and "ghp_" not in a["detail"] for a in ev)
        # quick voice commands
        assert quick.parse("add this github repo to your brain") == ("brain", ("add_github", "__current__"))
        assert quick.parse("add github repo acme/demo to my brain") == ("brain", ("add_github", "acme/demo"))
        assert quick.parse("attach PDF C:\\files\\report.pdf to my brain") == ("brain", ("add_pdf", "C:\\files\\report.pdf"))
        assert quick.parse("attach this pdf to my brain") == ("brain", ("add_pdf", "__current__"))
        assert quick.parse("refresh my brain sources") == ("brain", ("refresh", None))
        assert quick.parse("sync my sources") == ("brain", ("refresh", None))
        class TabBrowser:
            def __init__(self, url): self.url = url
            def _call_raw(self, op, **kw):
                assert op == "tabs"
                return {"active": 1, "tabs": [{"id": 1, "url": self.url}]}
        agent = SimpleNamespace(browser=TabBrowser("https://github.com/acme/from-tab"), stop_event=threading.Event(), confirm=Mock(return_value=True))
        added = []
        monkeypatch.setattr(sb, "add_github_repo", lambda spec, **k: (added.append(spec) or {"title": "acme/from-tab", "docs": 3, "files": 2}))
        ans = quick.run(quick.parse("add this github repo to your brain"), agent)
        assert added == ["https://github.com/acme/from-tab"] and "Added GitHub repo acme/from-tab" in ans and "3 document(s)" in ans
        agent.browser = TabBrowser("https://example.test/page")
        assert "Open the GitHub repository" in quick.run(quick.parse("add this github repo to your brain"), agent)
        pdfs = []
        monkeypatch.setattr(sb, "add_pdf_bytes", lambda name, raw, **k: (pdfs.append((name, raw)) or {"title": name, "pages": 2, "ocr_pages": 1}))
        monkeypatch.setattr(sb, "_http_get", lambda url, headers=None, timeout=20.0: (200, make_pdf_bytes("Added by voice"), {}))
        agent.browser = TabBrowser("https://example.test/files/Report.pdf?dl=1")
        ans2 = quick.run(quick.parse("attach this pdf to my brain"), agent)
        assert pdfs and pdfs[0][0] == "Report.pdf" and "2 page(s)" in ans2 and "OCR on 1 page(s)" in ans2
        agent.browser = TabBrowser("https://example.test/page")
        assert "Open a PDF link" in quick.run(quick.parse("attach this pdf to my brain"), agent)
        monkeypatch.setattr(sb, "refresh_all_web", lambda: {"refreshed": 2, "failed": 0, "skipped": 0, "results": []})
        assert quick.run(quick.parse("refresh my brain sources"), agent) == "Refreshed 2 web source(s)."
    finally:
        live.stop()


# ---------------- optional LAN access (token required) ----------------
def test_lan_access_is_opt_in_and_token_protected(store, monkeypatch):
    live.start(port=0)
    port = live._STATE["port"]
    try:
        # default: spoofed Host is rejected (localhost only)
        st, hdrs, raw = _raw(port, "GET", "/api/portal", headers={"Host": "evil.test"})
        assert st == 403
        st, hdrs, raw = _raw(port, "GET", "/", headers={"Host": "192.168.1.50:47840"})
        assert st == 403
    finally:
        live.stop()
    # opt in to LAN
    monkeypatch.setenv("VANI_LIVE_LAN", "true")
    live.start(port=0)
    port = live._STATE["port"]
    phone_host = "192.168.1.50:47840"
    tok = live.session_token()
    try:
        assert live._lan_enabled() is True
        url = live._lan_url()
        assert url.startswith("http://") and f":{port}/?token={tok}" in url
        # phone without token is rejected
        st, hdrs, raw = _raw(port, "GET", "/api/portal", headers={"Host": phone_host})
        assert st == 403
        st, hdrs, raw = _raw(port, "GET", f"/?token=wrong", headers={"Host": phone_host})
        assert st == 403
        # first visit with the right token sets the cookie and redirects
        st, hdrs, raw = _raw(port, "GET", f"/?token={tok}", headers={"Host": phone_host})
        assert st == 302 and hdrs.get("location") == "/" and "deep_dash_session=" in hdrs.get("set-cookie", "")
        cookie = hdrs["set-cookie"].split(";")[0]
        # cookie authorises JSON reads from the phone
        st, hdrs, raw = _raw(port, "GET", "/api/portal", headers={"Host": phone_host, "Cookie": cookie})
        assert st == 200 and json.loads(raw)["owner"]["name"] == "Deepanshu Sharma"
        st, hdrs, raw = _raw(port, "GET", "/manifest.webmanifest", headers={"Host": phone_host})
        assert st == 403  # static files also need the cookie on the LAN
        st, hdrs, raw = _raw(port, "GET", "/manifest.webmanifest", headers={"Host": phone_host, "Cookie": cookie})
        assert st == 200
        # POST needs cookie + same-origin host on the LAN
        st, hdrs, raw = _raw(port, "POST", "/api/portal/privacy", headers={"Host": phone_host, "Origin": f"http://{phone_host}"},
                             body={"blocked": []})
        assert st == 403
        st, hdrs, raw = _raw(port, "POST", "/api/portal/privacy",
                             headers={"Host": phone_host, "Origin": f"http://{phone_host}", "Cookie": cookie},
                             body={"blocked": ["contact"]})
        assert st == 200 and json.loads(raw)["privacy"]["blocked"] == ["contact"]
        st, hdrs, raw = _raw(port, "POST", "/api/portal/privacy",
                             headers={"Host": phone_host, "Origin": "http://evil.test", "Cookie": cookie},
                             body={"blocked": []})
        assert st == 403
        # header token also works for API clients
        st, hdrs, raw = _raw(port, "GET", "/api/portal", headers={"Host": phone_host, "X-Deep-Token": tok})
        assert st == 200
    finally:
        live.stop()


# ---------------- worker source refresh startup guard ----------------
def test_worker_start_source_refresh_env_guard(monkeypatch):
    from vani import app as app_mod
    started = []
    monkeypatch.setattr(app_mod.threading, "Thread",
                        lambda *a, **k: (started.append(k.get("name")) or SimpleNamespace(start=lambda: None)))
    w = app_mod.Worker.__new__(app_mod.Worker)
    monkeypatch.setenv("VANI_SOURCE_REFRESH_HOURS", "0")
    w._start_source_refresh()
    assert started == []
    monkeypatch.setenv("VANI_SOURCE_REFRESH_HOURS", "12")
    w._start_source_refresh()
    assert started == ["deep-brain-refresh"]
