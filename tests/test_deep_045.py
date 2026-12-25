"""0.48.0 — Auto Research lane: “Auto research on <topic> aur PDF bana ke phone bhejo” runs fully automatic
(Wikipedia + Google News RSS + DuckDuckGo fallback → optional $0 OpenCode Go synthesis with citation checks →
DOCX/PDF/XLSX → phone Files tab + notification). No Arena/manual step involved."""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from pathlib import Path

import pytest

from vani import deskflow as df, office, phone, research


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("VANI_DATA_DIR", str(data))
    monkeypatch.setenv("VANI_AUTO_RESEARCH_RUN", "1")
    monkeypatch.setenv("VANI_RESEARCH_AI", "true")
    monkeypatch.setenv("VANI_RESEARCH_WEB", "true")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    df.reset_for_tests()
    yield tmp_path
    df.reset_for_tests()


def _sources():
    return [
        {"n": 1, "title": "Climate finance", "url": "https://en.wikipedia.org/wiki/Climate_finance",
         "snippet": "Climate finance refers to local, national or transnational financing drawn from public, private "
                    "and alternative sources and supports mitigation and adaptation projects.", "kind": "web",
         "source": "en.wikipedia.org"},
        {"n": 2, "title": "Climate Finance takes Centre Stage at Japan Weeks 2026",
         "url": "https://news.example/climate-finance-japan-2026",
         "snippet": "Climate Finance takes Centre Stage at Japan Weeks 2026 — Climate Bonds (Mon, 21 Dec 2026).",
         "kind": "web", "source": "Climate Bonds"},
        {"n": 3, "title": "2026 in Review: Turning ambition into action", "url": "https://news.example/unep-2026-review",
         "snippet": "UNEP Finance Initiative reviews 2026 as turning ambition into action on sustainable finance and "
                    "implementation across members.", "kind": "web", "source": "UNEP Finance Initiative"},
    ]


_VALID_AI_MD = """# Deep Research: climate finance 2026

## Executive Summary
- Climate finance covers local, national and transnational financing for mitigation and adaptation [1].
- Japan Weeks 2026 put climate finance centre stage with fresh announcements [2].
- UNEP's 2026 review frames the year around turning ambition into action [3].

## Key Findings
### Scope and definition
Climate finance draws on public, private and alternative sources [1]. It is broader than any single instrument.

### 2026 momentum
Japan Weeks 2026 highlighted climate finance momentum [2]. UNEP reviewed progress under "Turning ambition into action" [3].

### Implementation gap
The supplied sources stress translating pledges into funded projects [2][3].

## Evidence Snapshot
| Insight | Source | Citation |
| --- | --- | --- |
| Definition and scope | Wikipedia | [1] |
| Policy momentum | Climate Bonds | [2] |
| Annual review | UNEP FI | [3] |

## Practical Implications
- Track funded implementation, not just announcements [2].
- Use the 2026 review to map remaining gaps [3].

## Limitations & Caveats
- The supplied sources are brief excerpts; verify amounts, dates and commitments before acting.

## References
1. Wrong model-written reference that MUST be replaced.
"""


def _fixture_research(monkeypatch, synth=_VALID_AI_MD):
    calls = {"web": 0, "synth": 0}

    def web(topic, limit=7, timeout=5.0):
        calls["web"] += 1
        return [dict(s) for s in _sources()]

    def local(topic, limit=4):
        return []

    def do_synth(topic, sources, style="APA 7", **kw):
        calls["synth"] += 1
        return synth

    monkeypatch.setattr(research, "gather_web", web)
    monkeypatch.setattr(research, "search_local", local)
    monkeypatch.setattr(research, "synthesize_report", do_synth)
    return calls


# ---------------- recipe detection & parsing ----------------
def test_auto_research_recipe_detection_and_hinglish_query_parsing():
    cases = [
        ("Auto research on climate finance 2026 aur PDF bana ke phone bhejo", "climate finance 2026", ["docx", "pdf"]),
        ("Deep research on UPI fraud report banao Word me aur phone par bhej do", "UPI fraud", ["docx", "pdf"]),
        ("Climate finance 2026 par research karke Excel bana ke phone bhejo", "Climate finance 2026", ["xlsx"]),
        ("UPI fraud pe research karo aur report banao phone bhejo", "UPI fraud", ["docx", "pdf"]),
        ("Research karo on quantum computing and make a PDF phone par bhejo", "quantum computing", ["docx", "pdf"]),
        ("Mujhe renewable energy India 2026 par deep research karke PDF aur Word banao aur phone par send karo",
         "renewable energy India 2026", ["docx", "pdf"]),
        ("Auto research on India's AI policy 2026", "India's AI policy 2026", ["docx", "pdf"]),
        ("hey Deep, auto research karo on ESG reporting 2025 aur PDF aur Excel phone par bhejo",
         "ESG reporting 2025", ["pdf", "xlsx"]),
        ("LM Arena par auto research karo climate finance 2026 aur PDF phone bhejo", "climate finance 2026", ["docx", "pdf"]),
    ]
    for text, topic, formats in cases:
        rec = df.create_draft(text, source="voice")
        assert rec["recipe_id"] == "auto_research_document", text
        p = rec["params"]
        assert p["topic"] == topic, (text, p["topic"])
        assert p["formats"] == formats, (text, p["formats"])
        assert p["use_ai"] is True and p["title"].startswith("Deep Research: ")
        prev = df.preview(rec)
        assert prev["step_count"] == 3 and [s["operation"] for s in prev["steps"]] == [
            "research.gather_report", "document.render_auto", "file.deliver_phone"]
        assert prev["steps"][0]["inputs"]["topic"] == topic
    # style override + env toggles
    rec_mla = df.create_draft("Auto research on climate policy 2026 MLA style PDF phone bhejo")
    assert rec_mla["params"]["style"] == "MLA"
    # Arena manual-handoff recipe still wins for Arena search+download requests
    assert df.detect_recipe("Arena se ESG reporting 2025 search karo aur PDF download karke phone par bhejo") == "arena_search_download"
    assert df.detect_recipe("LM Arena me climate finance 2026 search karo aur Excel download karke phone par bhejo") == "arena_search_download"
    # ESG dissertation recipe unchanged (no research-command trigger)
    assert df.detect_recipe("Open Arena, go to Agent, and prepare a dissertation on ESG reporting from 2000 to 2026. "
                            "Review sections, verify citations and give final Word and PDF.") == "esg_reporting_2000_2026"
    assert df.detect_recipe("Open Arena then prepare a research plan") is None
    assert df.detect_recipe("Climate kya hai?") is None


# ---------------- multi-source public research helpers ----------------
class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return json.loads(self.text)


def test_research_multi_source_helpers_and_fallback(monkeypatch):
    rss = """<?xml version="1.0"?><rss><channel>
    <item><title>Climate finance momentum in 2026</title><link>https://news.example/a</link>
      <pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate><source url="https://news.example">Climate Bonds</source></item>
    <item><title>UNEP reviews 2026</title><link>https://news.example/b</link>
      <pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate><source>UNEP FI</source></item>
    <item><title>Broken item without link</title></item>
    </channel></rss>"""
    calls = []

    def fake_get(url, params=None, headers=None, timeout=None, **kw):
        params = params or {}
        calls.append((url, dict(params)))
        if "html.duckduckgo.com" in url:
            return _Resp(202, "<html>challenge page</html>")
        if "wikipedia.org" in url and params.get("list") == "search":
            return _Resp(200, {"query": {"search": [{"title": "Climate finance"}, {"title": "Climate adaptation"}]}})
        if "wikipedia.org" in url and params.get("prop"):
            return _Resp(200, {"query": {"pages": {
                "1": {"title": "Climate finance", "fullurl": "https://en.wikipedia.org/wiki/Climate_finance",
                      "extract": "Climate finance is financing for mitigation and adaptation. It comes from public and private sources."},
                "2": {"title": "Climate adaptation", "fullurl": "https://en.wikipedia.org/wiki/Climate_adaptation",
                      "extract": "Climate adaptation is adjusting to current or expected climate effects."},
            }}})
        if "news.google.com" in url:
            return _Resp(200, rss)
        raise AssertionError(url)

    monkeypatch.setattr("requests.get", fake_get)
    wiki = research.search_wikipedia("climate finance 2026", limit=2)
    assert len(wiki) == 2 and wiki[0]["title"] == "Climate finance" and wiki[0]["source"] == "en.wikipedia.org"
    assert wiki[0]["url"].endswith("Climate_finance") and "public and private" in wiki[0]["snippet"]
    news = research.search_news("climate finance 2026", limit=2)
    assert len(news) == 2 and news[0]["title"] == "Climate finance momentum in 2026"
    assert news[0]["url"] == "https://news.example/a" and news[0]["source"] == "Climate Bonds"
    assert "Dec 2026" in news[0]["snippet"] and news[1]["source"] == "UNEP FI"
    # DuckDuckGo served a bot challenge (202) → search_web falls back to public Wikipedia + News
    fb = research.search_web("climate finance 2026", limit=4)
    assert len(fb) == 4 and [r["source"] for r in fb][:2] == ["en.wikipedia.org", "en.wikipedia.org"]
    assert fb[2]["url"] == "https://news.example/a"
    # gather_web aggregates wiki + news + ddg fallback with URL dedupe
    g = research.gather_web("climate finance 2026", limit=5)
    urls = [r["url"] for r in g]
    assert len(g) == 4 and len(set(urls)) == 4 and "https://en.wikipedia.org/wiki/Climate_adaptation" in urls
    assert "https://news.example/b" in urls
    # failures never raise
    monkeypatch.setattr("requests.get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert research.search_wikipedia("x") == [] and research.search_news("x") == [] and research.search_web("x") == []
    assert research.gather_web("x") == []


# ---------------- AI synthesis policy + citation validation ----------------
def _valid_md_short(topic="climate finance"):
    return ("# Deep Research: " + topic + "\n\n## Executive Summary\n- Point one with citation [1] and more detail "
            "to exceed the minimum length threshold for a synthesis report.\n\n## Key Findings\n### Detail\n"
            "A sufficiently long paragraph citing the second source [2] and explaining what the evidence says in plain "
            "language for a busy reader who wants grounded facts and a clear takeaway.\n\n## Evidence Snapshot\n"
            "| Insight | Source | Citation |\n| --- | --- | --- |\n| Fact | Source | [2] |\n\n## Practical Implications\n"
            "- Act on the evidence [1][2].\n\n## Limitations & Caveats\n- Snippets only; verify before acting.\n\n"
            "## References\n1. Model-invented reference — https://evil.example/fake\n")


def test_ai_synthesis_route_policy_validation_and_canonical_refs():
    srcs = _sources()
    seen = []

    def complete(route, msgs):
        seen.append((route, msgs))
        return _valid_md_short()

    # no key → no route, no call
    assert research.synthesize_report("climate finance", srcs, complete_fn=complete, env={}) == ""
    assert seen == []
    # balance/credit endpoint or unknown model fails closed under the $0 policy
    env_bad_url = {"OPENCODE_API_KEY": "k", "OPENCODE_BASE_URL": "https://opencode.ai/inference/openai/v1"}
    assert research.synthesize_report("climate finance", srcs, complete_fn=complete, env=env_bad_url) == ""
    env_bad_model = {"OPENCODE_API_KEY": "k", "OPENCODE_MODEL": "deepseek-v4-pro-paid"}
    assert research.synthesize_report("climate finance", srcs, complete_fn=complete, env=env_bad_model) == ""
    assert seen == []
    # allowed Go route: prompt includes numbered sources + style, references are rebuilt canonically, no invented ref
    env = {"OPENCODE_API_KEY": "k", "OPENCODE_MODEL": "deepseek-v4.1-flash"}
    md = research.synthesize_report("climate finance", srcs, style="MLA 7", complete_fn=complete, env=env)
    assert md.startswith("# Deep Research: climate finance") and "MLA 7" in seen[0][1][1]["content"]
    route, msgs = seen[0]
    assert route["provider"] == "opencode" and route["endpoint"] == "https://opencode.ai/inference/go/openai/v1"
    assert route["model"] == "deepseek-v4.1-flash" and route["tariff"] == "go" and route["incremental_usd"] == 0.0
    assert "[3] 2026 in Review" in msgs[1]["content"] and "never invent" in msgs[0]["content"].lower()
    assert "evil.example" not in md and "Model-invented" not in md
    assert "## References" in md and "https://en.wikipedia.org/wiki/Climate_finance" in md
    assert "https://news.example/unep-2026-review" in md and "deepseek-v4.1-flash" in md
    # output validation: short, no citations, out-of-range citation, single source cited, <3 sections → fallback ""
    bad_outputs = [
        "too short [1]",
        _valid_md_short().replace("[1]", "").replace("[2]", ""),
        _valid_md_short().replace("[2]", "[9]"),
        _valid_md_short().replace("[2]", "[1]"),
        _valid_md_short().replace("## ", "### ").replace("## References", "### References"),
        "```markdown\n" + _valid_md_short() + "\n```",  # fenced short still fails distinct-source? it has [1]/[2] → allowed (fences stripped)
    ]
    results = [research.synthesize_report("climate finance", srcs, complete_fn=lambda r, m, o=o: o, env=env) for o in bad_outputs]
    assert results[:5] == ["", "", "", "", ""]
    assert results[5].startswith("# Deep Research: climate finance") and "```" not in results[5]
    # exception in transport also falls back cleanly
    def boom(route, msgs):
        raise RuntimeError("network down")
    assert research.synthesize_report("climate finance", srcs, complete_fn=boom, env=env) == ""
    # zero sources or empty topic never calls the model
    assert research.synthesize_report("", srcs, complete_fn=complete, env=env) == ""
    assert research.synthesize_report("x", [], complete_fn=complete, env=env) == ""


# ---------------- full auto lane: research → DOCX/PDF → phone ----------------
def test_auto_research_full_auto_sync_docx_pdf_phone(monkeypatch, tmp_path):
    calls = _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m)))
    md_with_link = _VALID_AI_MD.replace("Climate finance draws on public, private and alternative sources [1].",
                                        "**Climate finance** draws on [public, private and alternative sources](https://en.wikipedia.org/wiki/Climate_finance) [1].")
    md_with_link = md_with_link.replace("1. Wrong model-written reference that MUST be replaced.",
                                        "1. Climate finance — https://en.wikipedia.org/wiki/Climate_finance")
    monkeypatch.setattr(research, "synthesize_report", lambda topic, sources, style="APA 7", **kw: md_with_link)

    res = df.handle_text("Auto research on climate finance 2026 aur PDF bana ke phone bhejo", source="voice")
    assert res["handled"] is True and res["quiet"] is True and res["action"] == "research"
    assert res["background"] is False and "Research ready" in res["answer"] and "AI-synthesized" in res["answer"]
    flow = res["flow"]
    assert flow["status"] == "completed" and flow["recipe_id"] == "auto_research_document"
    assert all(s["status"] == "done" for s in flow["steps"]) and flow["pending"] is None
    rec = df.load_flow(flow["id"])
    assert rec["approved_revision"] == rec["revision"] and rec["approval_method"] == "auto_recipe"
    outs = flow["outputs"]
    assert outs["engine"] == "ai+extractive" and outs["filename"].endswith(".docx")
    docx_p, pdf_p = Path(outs["docx"]), Path(outs["pdf"])
    assert docx_p.is_file() and docx_p.suffix == ".docx" and pdf_p.is_file() and pdf_p.read_bytes()[:4] == b"%PDF"
    summary_p = Path(outs["summary"])
    assert summary_p.is_file()
    summary = summary_p.read_text(encoding="utf-8")
    assert "- Engine: ai+extractive" in summary and "- Topic: climate finance 2026" in summary and "- Sources: 3" in summary
    assert "docx, pdf" in summary
    # report content: cited, cleaned markdown in DOCX, canonical references (no model-invented refs)
    doc_text = office.read_document(docx_p)["text"]
    assert "Executive Summary" in doc_text and "Evidence Snapshot" in doc_text and "[3]" in doc_text
    assert "**" not in doc_text and "Wrong model-written reference" not in doc_text
    assert "Climate finance draws on public, private and alternative sources (https://en.wikipedia.org/wiki/Climate_finance) [1]" in doc_text
    assert "1. Climate finance — https://en.wikipedia.org/wiki/Climate_finance" in doc_text
    # phone delivery: DOCX + PDF + one-pager copied atomically into phone Files dir + notification
    files = outs["phone_files"]
    onepager_p = Path(outs["onepager"])
    assert onepager_p.is_file() and onepager_p.read_bytes()[:4] == b"%PDF" and "onepager" in onepager_p.name
    assert len(files) == 3 and {Path(x).name for x in files} == {docx_p.name, pdf_p.name, onepager_p.name}
    for x in files:
        xn = Path(x).name
        src_x = docx_p if xn == docx_p.name else (pdf_p if xn == pdf_p.name else onepager_p)
        assert Path(x).parent == phone_dir and Path(x).read_bytes() == src_x.read_bytes()
    assert notes and notes[-1][0] == "Files ready" and docx_p.name in notes[-1][1] and "Files tab" in notes[-1][1]
    assert outs["downloaded_file"] == str(docx_p)
    assert calls["web"] == 1
    work = Path(rec["output_root"]) / "work"
    assert (work / "research.md").is_file() and (work / "research-extractive.md").is_file()
    assert len(json.loads((work / "sources.json").read_text(encoding="utf-8"))) == 3


def test_auto_research_extractive_fallback_and_env_disable(monkeypatch, tmp_path):
    _fixture_research(monkeypatch, synth="")
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m)))
    res = df.handle_text("Deep research on UPI fraud report banao Word me aur phone par bhej do", source="typed")
    assert res["action"] == "research" and res["flow"]["status"] == "completed"
    outs = res["flow"]["outputs"]
    assert outs["engine"] == "extractive" and "cited extractive report" in res["answer"]
    rec = df.load_flow(res["flow"]["id"])
    md = (Path(rec["output_root"]) / "work" / "research.md").read_text(encoding="utf-8")
    assert md.startswith("# Deep Research: UPI fraud") and "## Findings" in md and "[1]" in md and "[3]" in md
    assert Path(outs["docx"]).is_file() and Path(outs["pdf"]).is_file()
    assert (phone_dir / Path(outs["docx"]).name).is_file()
    # VANI_RESEARCH_AI=false → synthesis function is never called; report stays extractive
    monkeypatch.setenv("VANI_RESEARCH_AI", "false")
    called = []
    monkeypatch.setattr(research, "synthesize_report", lambda *a, **k: called.append(1) or "SHOULD NOT BE USED [1] [2]")
    res2 = df.handle_text("Auto research on climate finance 2026 PDF phone bhejo", source="typed")
    assert res2["flow"]["status"] == "completed" and res2["flow"]["outputs"]["engine"] == "extractive" and called == []


def test_auto_research_excel_workbook_format(monkeypatch, tmp_path):
    _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m)))
    res = df.handle_text("Climate finance 2026 par research karke Excel bana ke phone bhejo", source="typed")
    flow = res["flow"]
    assert flow["status"] == "completed" and flow["params"]["formats"] == ["xlsx"]
    outs = flow["outputs"]
    assert set(outs) >= {"xlsx", "onepager", "phone_files", "engine"} and not outs.get("docx") and not outs.get("pdf")
    xp = Path(outs["xlsx"]); opg = Path(outs["onepager"])
    assert xp.is_file() and xp.suffix == ".xlsx" and (phone_dir / xp.name).read_bytes() == xp.read_bytes()
    assert opg.is_file() and opg.read_bytes()[:4] == b"%PDF" and (phone_dir / opg.name).read_bytes() == opg.read_bytes()
    assert notes[-1][0] == "Files ready" and xp.name in notes[-1][1] and opg.name in notes[-1][1]
    from openpyxl import load_workbook
    wb = load_workbook(xp)
    assert wb.sheetnames == ["Summary", "Key Points", "Sources", "Charts"]
    assert len(wb["Charts"]._charts) >= 2
    summary = {row[0]: row[1] for row in wb["Summary"].iter_rows(values_only=True)}
    assert summary["Style"] == "APA 7" and summary["Engine"] == "ai+extractive" and summary["Sources"] == 3
    assert wb["Sources"].max_row == 4 and "https://en.wikipedia.org/wiki/Climate_finance" in str(
        list(wb["Sources"].iter_rows(values_only=True))[1])
    assert wb["Key Points"].max_row >= 3


def test_auto_research_run_toggle_background_worker_and_honest_failure(monkeypatch, tmp_path):
    _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m)))

    # toggle off → behaves like the regular Run-gated draft (nothing runs)
    monkeypatch.setenv("VANI_AUTO_RESEARCH_RUN", "0")
    res = df.handle_text("Auto research on climate finance 2026 aur PDF bana ke phone bhejo", source="typed")
    assert res["action"] == "draft" and res["flow"]["status"] == "draft" and res["flow"]["outputs"] == {}
    assert notes == [] and not phone_dir.exists()
    rec = df.load_flow(res["flow"]["id"])
    assert rec["approved_revision"] is None
    df.approve_run(rec["id"], rec["revision"], method="run_button")
    out = df.run_flow(rec["id"], adapters=df.DefaultAdapters(fixture=True), fixture=True)
    assert out["status"] == "completed" and (phone_dir / Path(out["outputs"]["docx"]).name).is_file()
    monkeypatch.setenv("VANI_AUTO_RESEARCH_RUN", "1")

    # background worker path used by the live app: returns immediately, emits answer when done
    emitted = []

    class Bridge:
        class _Sig:
            def emit(self, msg):
                emitted.append(msg)
        answer = _Sig()

    class Worker:
        bridge = Bridge()

    res2 = df.handle_text("Auto research on climate finance 2026 PDF phone bhejo", source="voice", worker=Worker())
    assert res2["action"] == "research_started" and res2["background"] is True
    assert "Auto research shuru" in res2["answer"]
    fid = res2["flow"]["id"]
    deadline = time.time() + 25
    while time.time() < deadline:
        rec2 = df.load_flow(fid)
        if rec2 and rec2.get("status") == "completed" and emitted:
            break
        time.sleep(0.05)
    assert df.load_flow(fid)["status"] == "completed", df.preview(fid)["steps"]
    assert emitted and "Research ready" in emitted[-1] and len(notes) >= 2

    # no sources at all → honest failure message, nothing delivered/notified
    before = len(notes)
    monkeypatch.setattr(research, "gather_web", lambda *a, **k: [])
    res3 = df.handle_text("Auto research on zzz unknown topic 2099 PDF phone bhejo", source="typed")
    assert res3["action"] == "research" and res3["flow"]["status"] == "failed"
    assert "Research plan failed" in res3["answer"] and "No local or web sources" in res3["answer"]
    assert len(notes) == before and not res3["flow"]["outputs"]


def test_auto_research_portal_snapshot_latest_and_card_markers(monkeypatch, tmp_path, env_sandbox):
    from vani import dashboard, live, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    live.stop(); phone.stop()
    live._STATE["token"] = ""

    def _http(base, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode("utf-8", "replace")

    live.start(port=0)
    base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        data = json.loads(raw)
        assert st == 200 and data["version"] == "0.48.0" and data["portal"] == "portal-v29"
        assert data["deskflow"]["enabled"] is True and "latest" in data["deskflow"]
        st, raw = _http(base, "/api/portal/deskflow", "POST",
                        {"action": "draft", "text": "Auto research on climate finance 2026 aur PDF bana ke phone bhejo"})
        j = json.loads(raw)
        act = j["deskflow"]["active"]
        assert st == 200 and j["ok"] and act["recipe_id"] == "auto_research_document" and act["step_count"] == 3
        assert act["approved"] is False and j["deskflow"]["latest"]["id"] == act["id"]
        st, raw = _http(base, f"/api/portal/deskflow", "POST", {"action": "cancel", "id": act["id"]})
        j2 = json.loads(raw)
        assert j2["deskflow"]["active"] is None and j2["deskflow"]["latest"]["status"] == "cancelled"
        st, html = _http(base, "/")
        for marker in ("Auto Research", "x.latest", "Report files", "Phone Files tab", "s.error",
                       'id="dfCard"', 'id="dfRun"', "editable plan"):
            assert marker in html, marker
        st, sw = _http(base, "/sw.js")
        assert "deep-portal-v29" in sw and "deep-portal-v23" not in sw
    finally:
        live.stop()


def test_md_plain_and_template_sections_clean_markdown_for_documents():
    md = ("# Deep Research Title\n\n## Findings\n**Bold lead** with a [link](https://example.org/x) and `code`.\n"
          "- Bullet with *italic* and [ref](https://example.org/r)\n\n| Year | Note |\n| --- | --- |\n| 2026 | **42%** growth |\n")
    title, secs = df._template_sections(md)
    assert title == "Deep Research Title" and secs[0]["heading"] == "Findings"
    assert secs[0]["body"] == "Bold lead with a link (https://example.org/x) and code."
    assert secs[0]["bullets"] == ["Bullet with italic and ref (https://example.org/r)"]
    assert secs[0]["table"] == [["Year", "Note"], ["2026", "42% growth"]]
    assert df._md_plain("_note_") == "note" and df._md_plain("**x** __y__") == "x y"


def test_version_043_markers_and_env_defaults():
    import vani
    from vani import providers
    assert vani.__version__ == "0.48.0" and providers.VERSION == "0.48.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.48.0"
    assert '#define AppVersion "0.48.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_AUTO_RESEARCH_RUN=true" in env_ex and "VANI_RESEARCH_AI=true" in env_ex
    assert "VANI_DESKTOP_UPGRADE=true" in env_ex
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    assert meta["versionName"] == "0.37.0" and str(meta["versionCode"]) == "24" and meta["size"] == 517419
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ("portal-v29", "deep-portal-v29", '"latest": flows[0] if flows else None', "x.active||x.latest||null",
                   "Report files", "Phone Files tab", "s.error"):
        assert marker in live_src, marker
    df_src = Path("vani/deskflow.py").read_text(encoding="utf-8")
    for marker in ("auto_research_document", "auto_recipe", "def _run_auto_research_job", "research.gather_report",
                   "document.render_auto", "VANI_AUTO_RESEARCH_RUN", "_auto_research_enabled"):
        assert marker in df_src, marker
    rs_src = Path("vani/research.py").read_text(encoding="utf-8")
    for marker in ("def search_wikipedia", "def search_news", "def gather_web", "def synthesize_report",
                   "def _clean_ai_report", "x-opencode-session", "OpenCode Go"):
        assert marker in rs_src, marker
