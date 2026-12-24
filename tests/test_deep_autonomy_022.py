"""0.22.0 Autonomy & creation: durable Missions/Deep Dots, local-first Deep Research, Image Studio, CSV/XLSX analysis,
feature flags, quick commands and portal Missions panel/endpoints."""
from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

import pytest

from vani import (analysis, bench, config, dashboard, features, imagegen, live, missions, quick, research,
                  second_brain, vault)

_QT_APP = None


@pytest.fixture
def store(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", env_sandbox / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", env_sandbox / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", env_sandbox / "dashboard_token.txt")
    live.stop()
    live._STATE["token"] = ""
    old = dict(live._CONTROL)
    live._CONTROL.update(state=None, command=None, stop=None, restart=None)
    yield env_sandbox
    live.stop()
    live._STATE["token"] = ""
    live._CONTROL.clear()
    live._CONTROL.update(old)


def _http(port, path, method="GET", data=None):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            if "json" in r.headers.get("Content-Type", ""):
                return r.status, json.loads(raw.decode("utf-8")), dict(r.headers)
            return r.status, raw, dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode("utf-8")), dict(e.headers)
        except Exception:
            return e.code, raw, dict(e.headers)


def _ts(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi).timestamp()


# ---------------- Missions ----------------
def test_missions_store_schedule_templates_run_poll_and_persistence(env_sandbox):
    now = _ts(2026, 12, 22, 7, 0)  # Tuesday 07:00 local
    assert datetime.fromtimestamp(now).weekday() == 1
    assert missions._extract_schedule("organize my downloads every morning at 8") == {
        "recurring": True, "time": "08:00", "days": None, "schedule": "every morning at 8"}
    sc = missions._extract_schedule("my screen time daily at 8:30 pm")
    assert sc["recurring"] and sc["time"] == "20:30"
    assert missions._extract_schedule("morning briefing weekdays at 09:15")["days"] == [0, 1, 2, 3, 4]
    assert missions._extract_schedule("standup every monday at 9")["days"] == [0]
    assert missions._extract_schedule("take a break")["recurring"] is False
    assert missions.parse_hhmm("09:05") == (9, 5) and missions.parse_hhmm("24:00") is None
    assert missions.normalize_days("weekends") == [5, 6] and missions.normalize_days(None) is None

    m1 = missions.create_from_text("", "organize my downloads every morning at 8", now=now)
    assert m1["recurring"] is True and m1["time"] == "08:00" and m1["steps"] == ["organize my downloads"]
    assert m1["next_run"] == _ts(2026, 12, 22, 8, 0) and m1["name"] == "organize my downloads" and m1["id"] == 1
    m2 = missions.create_from_text("Job digest", "show my job applications", now=now)
    assert m2["recurring"] is False and m2["next_run"] is None and m2["steps"] == ["show my job applications"]
    assert len(missions.template_list()) == 6
    tpl = missions.add_from_template("downloads_cleanup", now=now)
    assert tpl["recurring"] and tpl["days"] == [6] and tpl["time"] == "18:00" and len(tpl["steps"]) == 1
    dt = datetime.fromtimestamp(tpl["next_run"])
    assert dt.weekday() == 6 and (dt.hour, dt.minute) == (18, 0) and tpl["next_run"] == _ts(2026, 12, 27, 18, 0)
    with pytest.raises(ValueError):
        missions.add_from_template("nope", now=now)
    with pytest.raises(ValueError):
        missions.add("Bad", "goal", time_str="", recurring=True, now=now)
    with pytest.raises(ValueError):
        missions.add("Bad", "goal", time_str="25:99", recurring=True, now=now)
    with pytest.raises(ValueError):
        missions.create_from_text("x", "  ", now=now)

    assert missions.STORE.exists()
    items = missions.list_missions(now=now)
    assert sorted(m["id"] for m in items) == [1, 2, 3] and items[0]["id"] == 1  # soonest-due active first
    assert missions.counts(now=now) == {"active": 3, "paused": 0, "done": 0, "total": 3}
    txt = missions.text(now=now)
    assert "3 active" in txt and "#1 organize my downloads" in txt and "next today 08:00" in txt
    summ = missions.summary(now=now)
    assert len(summ["templates"]) == 6 and len(summ["items"]) == 3 and summ["counts"]["active"] == 3

    ran = []
    missions.set_runner(lambda c: ran.append(c))
    r = missions.run_now("Job digest", now=now)
    assert r["ok"] and ran == ["show my job applications"] and r["status"] == "done" and "completed" in r["message"]
    done = missions.list_missions(status="done", now=now)[0]
    assert done["progress"] == "1/1" and done["runs"] == 1 and done["last_step"] == "show my job applications"
    assert missions.run_now("Job digest", now=now)["ok"] is False  # already done

    m4 = missions.add("Two step", "", steps=["my screen time", "take a break"], time_str="09:00", recurring=True, now=now)
    r1 = missions.run_now(m4["id"], now=now)
    r2 = missions.run_now(m4["id"], now=now)
    assert ran[-2:] == ["my screen time", "take a break"] and r1["ok"] and r2["ok"]
    act4 = next(m for m in missions.list_missions(status="active", now=now) if m["id"] == m4["id"])
    assert act4["next_run"] == _ts(2026, 12, 22, 9, 0) and act4["progress"] == "0/2"  # wrapped after two runs
    p = missions.pause(1)
    assert p["ok"] and p["status"] == "paused"
    blocked = missions.run_now(1, now=now)
    assert blocked["ok"] is False and "paused" in blocked["error"]
    rr = missions.resume(1, now=now)
    assert rr["ok"] and rr["status"] == "active" and rr["mission"]["next_run"] == _ts(2026, 12, 22, 8, 0)
    assert missions.run_now("unknown")["ok"] is False

    ran.clear()
    due = missions.poll(now=_ts(2026, 12, 22, 8, 1), runner=lambda c: ran.append(("poll", c)))
    assert ran == [("poll", "organize my downloads")] and [x["id"] for x in due] == [1]
    ran.clear()
    assert missions.poll(now=_ts(2026, 12, 22, 8, 2), runner=lambda c: ran.append(("poll", c))) == [] and not ran
    due2 = missions.poll(now=_ts(2026, 12, 22, 9, 1), runner=lambda c: ran.append(("poll", c)))
    assert ("poll", "my screen time") in ran and any(x["id"] == m4["id"] for x in due2)
    # state survives reload from disk
    assert missions.list_missions(now=now)[0]["name"] == "organize my downloads"
    d = missions.remove(4)
    assert d["ok"] and all(m["id"] != 4 for m in missions.list_missions())
    assert missions.remove(4)["ok"] is False
    assert missions.run_now(1, runner=None)["ok"] is False or missions.runner() is not None


def test_missions_bad_runner_and_thread_poll(env_sandbox, monkeypatch):
    now = _ts(2026, 12, 22, 7, 0)
    m = missions.add("Quick check", "", steps=["my screen time"], time_str="07:00", recurring=True, now=now)
    missions.set_runner(None)
    res = missions.run_now(m["id"], now=now)
    assert res["ok"] is False and "runner" in res["error"].lower()
    assert missions.poll(now=now + 60) == []
    import time as _time
    ran = []
    # thread: due mission whose next_run is already in the past fires once
    due_ts = _time.time() - 120
    due_hhmm = _time.strftime("%H:%M", _time.localtime(due_ts))
    missions.add("Due mission", "", steps=["take a break"], time_str=due_hhmm, recurring=True, now=due_ts - 60)
    stop = __import__("threading").Event()
    th = missions.MissionsThread(runner=lambda c: ran.append(c), stop_event=stop, interval=0.15)
    th.start()
    deadline = _time.time() + 3.0
    while _time.time() < deadline and not ran:
        _time.sleep(0.05)
    stop.set()
    th.join(timeout=2)
    assert "take a break" in ran


# ---------------- quick commands + gates ----------------
def test_quick_commands_for_new_kinds_and_feature_gates(env_sandbox, monkeypatch, tmp_path):
    assert quick.parse("show my missions") == ("missions", ("list", None))
    assert quick.parse("start a mission: organize my downloads every morning") == (
        "missions", ("add", ("", "organize my downloads every morning")))
    assert quick.parse("run mission Job digest") == ("missions", ("run", "Job digest"))
    assert quick.parse("mission: har subah 8 baje job listings check karo") == (
        "missions", ("add", ("", "har subah 8 baje job listings check karo")))
    hsc = missions._extract_schedule("har subah 8 baje job listings check karo")
    assert hsc["recurring"] and hsc["time"] == "08:00" and hsc["days"] is None
    assert hsc["schedule"] == "har subah 8 baje"
    assert quick.parse("delete mission Job digest") == ("missions", ("delete", "Job digest"))
    assert quick.parse("deep research on UPI fraud") == ("research", "UPI fraud")
    assert quick.parse("UPI fraud par deep research karo") == ("research", "UPI fraud")
    assert quick.parse("make a poster of Exam Week") == ("imagegen", ("generate", "Exam Week"))
    assert quick.parse("analyze data C:\\data\\sales.xlsx") == ("analysis", "C:\\data\\sales.xlsx")
    assert quick.parse("C:\\tmp\\x.csv analyze karo") == ("analysis", "C:\\tmp\\x.csv")

    ran = []
    missions.set_runner(lambda c: ran.append(c))
    assert "No missions yet" in quick.run(quick.parse("show my missions"), None)
    out = quick.run(quick.parse("start a mission: organize my downloads every morning"), None)
    assert out.startswith("Mission #1 'organize my downloads' saved") and "next " in out and "08:00" in out
    out = quick.run(quick.parse("run mission organize my downloads"), None)
    assert "queued" in out and ran == ["organize my downloads"]
    out = quick.run(quick.parse("pause mission organize my downloads"), None)
    assert "is paused" in out
    out = quick.run(quick.parse("resume mission organize my downloads"), None)
    assert "is active" in out
    out = quick.run(quick.parse("delete mission organize my downloads"), None)
    assert "deleted" in out
    assert "No missions yet" in quick.run(quick.parse("show my missions"), None)
    assert quick.run(("missions", ("add", ("", "   "))), None).startswith("Mission failed")

    monkeypatch.setenv("VANI_MISSIONS", "false")
    assert "Missions off" in quick.run(quick.parse("show my missions"), None)
    monkeypatch.delenv("VANI_MISSIONS")
    monkeypatch.setenv("VANI_CREATION_STUDIO", "false")
    for plan in (("research", "x"), ("imagegen", ("generate", "x")), ("analysis", "x.csv")):
        assert "Creation Studio off" in quick.run(plan, None), plan
    monkeypatch.delenv("VANI_CREATION_STUDIO")

    monkeypatch.setattr(imagegen, "OUT_DIR", tmp_path / "studio")
    out = quick.run(quick.parse("make a poster of Exam Week"), None)
    assert "Image ready (local mode):" in out and Path(out.split(": ", 1)[1]).is_file()
    monkeypatch.setattr(research, "research", lambda topic, **kw: {"ok": True, "text": f"Researched {topic}"})
    assert quick.run(quick.parse("deep research on UPI fraud"), None) == "Researched UPI fraud"
    monkeypatch.setattr(analysis, "OUT_DIR", tmp_path / "analysis")
    csvp = tmp_path / "tiny.csv"
    csvp.write_text("A,B\n1,2\n3,4\n", encoding="utf-8")
    out = quick.run(quick.parse(f"analyze this sheet {csvp}"), None)
    assert "Analyzed 2 row(s)" in out and "Report:" in out


def test_feature_flags_missions_and_creation_studio(env_sandbox):
    assert len(features.FEATURES) == 54
    ids = {f.id: f for f in features.FEATURES}
    assert ids["missions"].env == "VANI_MISSIONS" and ids["missions"].group == "Advanced Packs"
    assert ids["missions"].default is True and ids["creation_studio"].default is True
    assert ids["creation_studio"].env == "VANI_CREATION_STUDIO"
    ftxt = features.summary_text()
    assert "Missions" in ftxt and "Creation Studio" in ftxt
    features.set_feature("missions", False)
    assert features.on("missions") is False
    assert "Missions off" in quick.run(quick.parse("show my missions"), None)
    features.set_feature("missions", True)
    assert features.on("missions") is True


# ---------------- Deep Research ----------------
def test_research_local_web_dedupe_report_pdf_and_ingest(env_sandbox, monkeypatch, tmp_path):
    monkeypatch.setattr(research, "OUT_DIR", tmp_path / "research")
    ingested = []
    monkeypatch.setattr(second_brain, "ingest_text",
                        lambda title, body, **kw: (ingested.append((title, body, kw)), {"ok": True})[1])
    now = _ts(2026, 12, 22, 11, 0)
    local = [
        {"title": "UPI note", "snippet": "UPI fraud cases rose in 2026. Banks use risk scoring.",
         "path": "vault/upi.md", "source": "Second Brain", "kind": "doc"},
        {"title": "UPI note duplicate", "snippet": "dup path", "path": "vault/upi.md", "source": "Second Brain"},
    ]
    web = [
        {"title": "RBI report", "url": "https://rbi.org.in/report",
         "snippet": "RBI mandates two-factor authentication. [see note]", "source": "rbi.org.in"},
        {"title": "RBI dup", "url": "https://rbi.org.in/report", "snippet": "dup url", "source": "rbi.org.in"},
        {"title": "News", "url": "https://news.example/upi", "snippet": "New UPI rules from Jan 2027.",
         "source": "news.example"},
    ]
    calls = {"web": 0}

    def web_fn(topic, limit=5):
        calls["web"] += 1
        assert topic == "UPI fraud"
        return web

    res = research.research("UPI fraud", web_search_fn=web_fn, local_search_fn=lambda t, limit=4: local, now=now)
    assert res["ok"] and res["count"] == 3 and res["local"] == 1 and res["web"] == 2 and calls["web"] == 1
    assert [s["n"] for s in res["sources"]] == [1, 2, 3]
    assert "UPI fraud cases rose" in res["markdown"] and "[1]" in res["markdown"] and "[3]" in res["markdown"]
    assert "## Sources" in res["markdown"] and "## Caveats" in res["markdown"]
    assert "# Deep Research: UPI fraud" in res["markdown"]
    assert Path(res["path"]).is_file() and Path(res["path"]).read_text(encoding="utf-8") == res["markdown"]
    assert res["pdf_path"] and Path(res["pdf_path"]).is_file() and Path(res["pdf_path"]).stat().st_size > 800
    assert res["ingested"] and ingested and ingested[0][0] == "Research: UPI fraud"
    assert ingested[0][2].get("kind") == "research" and ingested[0][1] == res["markdown"]
    assert "Report:" in res["text"] and "3 source(s)" in res["text"]

    calls["web"] = 0
    res2 = research.research("UPI fraud", use_web=False, local_search_fn=lambda t, limit=4: local,
                             web_search_fn=web_fn, now=now, ingest=False)
    assert res2["ok"] and res2["count"] == 1 and res2["web"] == 0 and calls["web"] == 0 and not res2["ingested"]
    r3 = research.research("nothing", use_web=False, local_search_fn=lambda t, limit=4: [], now=now)
    assert r3["ok"] is False and "No local or web sources" in r3["error"]
    assert research.research("   ", use_web=False)["ok"] is False
    # parser for DuckDuckGo HTML
    html = ('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg='
            'https%3A%2F%2Fexample.com%2Fpage">Example <b>Title</b></a>'
            '<a class="result__snippet" href="#">Snippet &amp; more</a>')

    class FakeResp:
        status_code = 200
        text = html

    monkeypatch.setattr("requests.get", lambda *a, **k: FakeResp())
    rows = research.search_web("test", limit=3)
    assert len(rows) == 1 and rows[0]["title"] == "Example Title"
    assert rows[0]["url"] == "https://example.com/page" and rows[0]["snippet"] == "Snippet & more"
    assert research.slug("UPI Fraud 2026!") == "upi-fraud-2026"


# ---------------- Image Studio ----------------
def test_imagegen_local_poster_provider_fallback_and_edit(env_sandbox, monkeypatch, tmp_path):
    from PIL import Image
    monkeypatch.setattr(imagegen, "OUT_DIR", tmp_path / "studio")
    r = imagegen.generate("Exam Week study plan", filename="poster.png")
    p = Path(r["path"])
    assert r["ok"] and r["mode"] == "local" and p == tmp_path / "studio" / "poster.png" and p.is_file()
    img = Image.open(p)
    assert img.size == (1024, 1024) and img.mode == "RGB"
    assert len(img.resize((32, 32)).getcolors(maxcolors=5000)) > 8
    r_hi = imagegen.generate("पढ़ाई मोड — Exam Week", width=512, height=640, filename="hindi.png")
    assert r_hi["ok"] and Path(r_hi["path"]).is_file() and Image.open(r_hi["path"]).size == (512, 640)
    assert imagegen.generate("   ")["ok"] is False
    bio = io.BytesIO()
    Image.new("RGB", (64, 64), (10, 200, 30)).save(bio, "PNG")
    png = bio.getvalue()
    got = []
    rp = imagegen.generate("Exam Week", filename="prov.png", provider_fn=lambda pr, w, h: (got.append((pr, w, h)), png)[1])
    assert rp["ok"] and rp["mode"] == "provider" and not rp["error"] and got == [("Exam Week", 1024, 1024)]
    assert Image.open(rp["path"]).size == (64, 64)
    rf = imagegen.generate("Fallback poster", filename="fallback.png",
                           provider_fn=lambda *a: (_ for _ in ()).throw(RuntimeError("quota")))
    assert rf["ok"] and rf["mode"] == "local" and "quota" in rf["error"]
    assert Image.open(rf["path"]).size == (1024, 1024)
    rb = imagegen.generate("Bad bytes", filename="bad.png", provider_fn=lambda *a: b"not an image")
    assert rb["ok"] and rb["mode"] == "local" and rb["error"]
    src = Image.new("RGB", (400, 300), (30, 60, 90))
    sp = tmp_path / "pic.png"
    src.save(sp)
    ed = imagegen.edit(str(sp), "Add caption: Fees due Friday")
    assert ed["ok"] and ed["mode"] == "local-caption" and Path(ed["path"]).is_file()
    assert Image.open(ed["path"]).size == (400, 300 + max(70, int(300 * 0.16)))
    edp = imagegen.edit(str(sp), "make it bright", provider_fn=lambda path, instr: png)
    assert edp["ok"] and edp["mode"] == "provider" and Image.open(edp["path"]).size == (64, 64)
    assert imagegen.edit(str(tmp_path / "missing.png"), "x")["ok"] is False
    assert imagegen.edit(str(sp), "  ")["ok"] is False


# ---------------- Sheet analysis ----------------
def test_analysis_csv_xlsx_stats_report_and_chart(env_sandbox, monkeypatch, tmp_path):
    from PIL import Image
    monkeypatch.setattr(analysis, "OUT_DIR", tmp_path / "analysis")
    csvp = tmp_path / "sales.csv"
    csvp.write_text("Name,Revenue,Units,Notes\nAsha,1000,2,ok\nRavi,1500,,\nNeha,\"2,500\",5,late\n", encoding="utf-8")
    r = analysis.analyze(str(csvp))
    assert r["ok"] and r["rows"] == 3 and r["columns"] == 4 and r["headers"] == ["Name", "Revenue", "Units", "Notes"]
    assert r["numeric"]["Revenue"] == {"count": 3, "sum": 5000, "mean": 1666.67, "min": 1000, "max": 2500}
    assert r["numeric"]["Units"] == {"count": 2, "sum": 7, "mean": 3.5, "min": 2, "max": 5}
    assert "Name" not in r["numeric"] and r["missing"] == {"Name": 0, "Revenue": 0, "Units": 1, "Notes": 1}
    md = Path(r["report_path"]).read_text(encoding="utf-8")
    assert md.startswith("# Spreadsheet analysis — sales.csv")
    assert "| Revenue | 3 | 5000 | 1666.67 | 1000 | 2500 |" in md and "## Preview" in md
    assert Path(r["chart_path"]).is_file() and Image.open(r["chart_path"]).size == (900, 500)
    assert "Analyzed 3 row(s) × 4 column(s)" in r["text"] and "Revenue: sum 5000" in r["text"]

    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Item", "Qty", "Price"])
    ws.append(["Pen", 10, 5])
    ws.append(["Book", 2, 120])
    xp = tmp_path / "stock.xlsx"
    wb.save(xp)
    rx = analysis.analyze(str(xp))
    assert rx["ok"] and rx["rows"] == 2 and rx["numeric"]["Qty"]["sum"] == 12 and rx["numeric"]["Price"]["sum"] == 125
    assert analysis.analyze(str(tmp_path / "missing.csv"))["ok"] is False
    bad = tmp_path / "x.pdf"
    bad.write_text("x", encoding="utf-8")
    assert analysis.analyze(str(bad))["ok"] is False
    empty = tmp_path / "empty.csv"
    empty.write_text("", encoding="utf-8")
    assert analysis.analyze(str(empty))["ok"] is False


# ---------------- Portal missions + HTML + quick ----------------
def test_portal_missions_snapshot_endpoints_quick_and_html(store, monkeypatch):
    ran = []
    missions.set_runner(lambda c: ran.append(c))
    live.configure(command=lambda t: None)
    live.start(port=0)
    port = live._STATE["port"]
    st, data, _ = _http(port, "/api/portal")
    assert st == 200 and data["portal"] == "portal-v23"
    assert len(data["features_detail"]) == 54 and {"missions", "creation_studio"} <= {f["id"] for f in data["features_detail"]}
    ms = data["missions"]
    assert ms["enabled"] is True and len(ms["templates"]) == 6 and ms["items"] == []
    st, res, _ = _http(port, "/api/portal/mission", "POST",
                       {"action": "add", "name": "Portal mission", "text": "my screen time daily at 9 am"})
    assert st == 200 and res["ok"] and res["mission"]["recurring"] is True and res["mission"]["time"] == "09:00"
    assert "Mission #1 saved" in res["message"] and res["missions"]["counts"]["active"] == 1
    mid = res["mission"]["id"]
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "add_template", "template": "wellness_check"})
    assert st == 200 and res["mission"]["name"] == "Wellness check" and res["mission"]["total"] == 2
    assert res["mission"]["time"] == "15:00"
    st, data, _ = _http(port, "/api/portal")
    assert len(data["missions"]["items"]) == 2 and data["missions"]["counts"]["active"] == 2
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "run", "id": mid})
    assert st == 200 and ran == ["my screen time"] and "queued" in res["message"]
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "pause", "id": mid})
    assert st == 200 and res["result"]["status"] == "paused"
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "run", "id": mid})
    assert st == 400 and res["ok"] is False and "paused" in res["error"]
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "resume", "id": mid})
    assert st == 200 and res["result"]["status"] == "active"
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "delete", "id": mid})
    assert st == 200 and "deleted" in res["message"] and len(res["missions"]["items"]) == 1
    for bad in ({"action": "add", "text": "  "}, {"action": "add_template", "template": "nope"},
                {"action": "run", "id": 999}, {"action": "bogus"}):
        st, res, _ = _http(port, "/api/portal/mission", "POST", bad)
        assert st == 400 and res["ok"] is False, (bad, st, res)
    monkeypatch.setenv("VANI_MISSIONS", "false")
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "add", "text": "my screen time"})
    assert st == 400 and "Missions off" in res["error"]
    st, res, _ = _http(port, "/api/portal/mission", "POST", {"action": "list"})
    assert st == 200
    monkeypatch.delenv("VANI_MISSIONS")

    st, raw, _ = _http(port, "/")
    html = raw.decode("utf-8")
    for marker in ('id="msnRows"', 'id="msnAdd"', 'id="msnTemplate"', "function renderMissions",
                   "async function missionAction", "Missions — Deep Dots", "show my missions"):
        assert marker in html, marker
    out = quick.run(quick.parse("show my missions"), None)
    assert "Missions — 1 active, 0 paused, 0 done" in out and "Wellness check" in out
    out = quick.run(quick.parse("start a mission: my screen time every day at 8 am"), None)
    assert out.startswith("Mission #3") and "saved" in out and "08:00" in out
    out = quick.run(quick.parse("pause mission Wellness check"), None)
    assert "is paused" in out
    out = quick.run(quick.parse("delete mission Wellness check"), None)
    assert "deleted" in out
