"""0.45.0 — Autopilot Everywhere: deeper research (Wikipedia full extracts + arXiv + Crossref + credibility tiers,
Hinglish/brief/memo/assignment templates, one-pager PDF + Excel charts), smart schedules (delta-only, once/monthly,
quiet hours, retry/backoff, history, progress), Phone APK 0.34.0/21 (JobScheduler background sync + notification,
in-app preview, Share/forward), local PDF/receipt/meeting/mesh-VPN extras."""
from __future__ import annotations

import json
import os
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from vani import deskflow as df, docops, meeting, meshvpn, phone, quick, receipts, research, research_schedule as rs


@pytest.fixture(autouse=True)
def _iso(tmp_path, monkeypatch):
    monkeypatch.setenv("VANI_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("VANI_AUTO_RESEARCH_RUN", "1")
    monkeypatch.setenv("VANI_RESEARCH_AI", "true")
    monkeypatch.setenv("VANI_RESEARCH_WEB", "true")
    monkeypatch.delenv("VANI_QUIET_HOURS", raising=False)
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    df.reset_for_tests()
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    rs.reset_for_tests()
    yield tmp_path
    df.reset_for_tests()
    rs.reset_for_tests()


def _sources():
    return [
        {"n": 1, "title": "Climate finance", "url": "https://en.wikipedia.org/wiki/Climate_finance",
         "snippet": "Climate finance refers to local, national or transnational financing drawn from public, private "
                    "and alternative sources and supports mitigation and adaptation projects. " * 6, "kind": "web",
         "source": "en.wikipedia.org", "credibility": "high"},
        {"n": 2, "title": "Climate Finance takes Centre Stage at Japan Weeks 2026",
         "url": "https://news.example/climate-finance-japan-2026",
         "snippet": "Climate Finance takes Centre Stage at Japan Weeks 2026 — Climate Bonds (Mon, 21 Dec 2026).",
         "kind": "web", "source": "Climate Bonds", "credibility": "medium-high"},
        {"n": 3, "title": "2026 in Review: Turning ambition into action", "url": "https://news.example/unep-2026-review",
         "snippet": "UNEP Finance Initiative reviews 2026 as turning ambition into action on sustainable finance.",
         "kind": "web", "source": "UNEP Finance Initiative", "credibility": "medium-high"},
    ]


_AI_MD = """# Deep Research: climate finance 2026

## Executive Summary
- Climate finance covers local, national and transnational financing for mitigation and adaptation [1].
- Japan Weeks 2026 put climate finance centre stage [2].
- UNEP's 2026 review frames the year around turning ambition into action [3].

## Key Findings
### Scope and definition
Climate finance draws on public, private and alternative sources [1]. It is broader than one instrument.

### 2026 momentum
Japan Weeks 2026 highlighted climate finance momentum [2] and UNEP reviewed progress [3].

### Implementation gap
The supplied sources stress translating pledges into funded projects [2][3].

## Evidence Snapshot
| Insight | Source | Tier | Citation |
| --- | --- | --- | --- |
| Definition and scope | Wikipedia | high | [1] |
| Policy momentum | Climate Bonds | medium-high | [2] |

## Practical Implications
- Track funded implementation, not only announcements [2].

## Limitations & Caveats
- The supplied sources are brief excerpts; verify amounts and dates before acting.

## References
1. Climate finance — https://en.wikipedia.org/wiki/Climate_finance
"""


def _fixture_research(monkeypatch, synth=_AI_MD, box=None, capture=None):
    box = box if box is not None else {"list": _sources()}

    def web(topic, limit=9, timeout=5.0):
        return [dict(s) for s in box["list"]]

    def syn(topic, sources, style="APA 7", **kw):
        if capture is not None:
            capture.append({"topic": topic, "style": style, "sources": list(sources), **kw})
        return synth

    monkeypatch.setattr(research, "gather_web", web)
    monkeypatch.setattr(research, "search_local", lambda topic, limit=4: [])
    monkeypatch.setattr(research, "synthesize_report", syn)
    return box


# ---------------- research v2: deeper sources, credibility, synthesis controls ----------------
class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return json.loads(self.text)


def test_research_deep_sources_arxiv_crossref_and_credibility(monkeypatch):
    long_extract = ("Climate finance is a broad field covering mitigation, adaptation and resilience finance from public, "
                    "private and multilateral sources. ") * 8
    rss = ("<rss><channel><item><title>Climate finance 2026 update</title><link>https://news.example/a</link>"
           "<pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate><source>Reuters</source></item></channel></rss>")
    atom = ("<feed><entry><title>Financing the energy transition</title><id>http://arxiv.org/abs/2612.00001v1</id>"
            "<summary>We study transition finance flows and policy effects across emerging economies.</summary>"
            "<published>2026-12-20T00:00:00Z</published></entry>"
            "<entry><title>Climate risk and sovereign bonds</title><id>http://arxiv.org/abs/2612.00002v1</id>"
            "<summary>Evidence on sovereign spreads and climate vulnerability.</summary>"
            "<published>2026-12-19T00:00:00Z</published></entry></feed>")
    cross = {"message": {"items": [
        {"title": ["Global climate finance review 2026"], "URL": "https://doi.org/10.1000/climate.2026",
         "abstract": "<jats:p>We review global climate finance flows and gaps in adaptation finance.</jats:p>",
         "container-title": ["Journal of Climate Finance"], "DOI": "10.1000/climate.2026"},
        {"title": ["Green bonds in India"], "URL": "https://doi.org/10.1000/green.2026", "abstract": "",
         "container-title": ["Economic Review"], "DOI": "10.1000/green.2026"},
    ]}}
    seen_params = []

    def fake_get(url, params=None, headers=None, timeout=None, **kw):
        params = params or {}
        seen_params.append((url, dict(params)))
        if "en.wikipedia.org" in url and params.get("list") == "search":
            return _Resp(200, {"query": {"search": [{"title": "Climate finance"}, {"title": "Climate adaptation"}]}})
        if "en.wikipedia.org" in url and params.get("prop"):
            return _Resp(200, {"query": {"pages": {
                "1": {"title": "Climate finance", "fullurl": "https://en.wikipedia.org/wiki/Climate_finance", "extract": long_extract},
                "2": {"title": "Climate adaptation", "fullurl": "https://en.wikipedia.org/wiki/Climate_adaptation", "extract": "Adaptation means adjusting to climate effects."},
            }}})
        if "news.google.com" in url:
            return _Resp(200, rss)
        if "export.arxiv.org" in url:
            return _Resp(200, atom)
        if "api.crossref.org" in url:
            return _Resp(200, cross)
        if "duckduckgo.com" in url:
            return _Resp(202, "<html>challenge</html>")
        raise AssertionError(url)

    monkeypatch.setattr("requests.get", fake_get)
    # deep Wikipedia full extracts (no exintro/exsentences, long snippet, high tier)
    wiki = research.search_wikipedia("climate finance", limit=2, deep=True)
    assert len(wiki) == 2 and all(w["credibility"] == "high" for w in wiki)
    assert len(wiki[0]["snippet"]) > 520 and "mitigation, adaptation and resilience" in wiki[0]["snippet"]
    prop_calls = [p for u, p in seen_params if "wikipedia.org" in u and p.get("prop")]
    assert prop_calls and "exintro" not in prop_calls[0] and "exsentences" not in prop_calls[0]
    # arXiv Atom
    ax = research.search_arxiv("climate finance", limit=2)
    assert len(ax) == 2 and ax[0]["title"] == "Financing the energy transition"
    assert ax[0]["url"] == "http://arxiv.org/abs/2612.00001v1" and ax[0]["source"] == "arxiv.org"
    assert ax[0]["credibility"] == "high" and "transition finance" in ax[0]["snippet"] and "2026-12-20" in ax[0]["snippet"]
    # Crossref
    cr = research.search_crossref("climate finance", limit=2)
    assert len(cr) == 2 and cr[0]["title"] == "Global climate finance review 2026"
    assert cr[0]["url"] == "https://doi.org/10.1000/climate.2026" and "adaptation finance" in cr[0]["snippet"]
    assert "<jats:p>" not in cr[0]["snippet"] and cr[0]["credibility"] == "high" and cr[0]["source"] == "Journal of Climate Finance"
    assert cr[1]["snippet"].startswith("Green bonds in India")
    # gather_web aggregates wiki + news + arxiv + crossref with unique URLs + credibility tiers
    g = research.gather_web("climate finance", limit=8)
    urls = [x["url"] for x in g]
    assert len(g) >= 6 and len(urls) == len(set(urls))
    srcs = {x["source"] for x in g}
    assert {"en.wikipedia.org", "arxiv.org", "Journal of Climate Finance", "Reuters"} <= srcs
    assert all(x.get("credibility") in ("high", "medium-high", "medium", "local") for x in g)
    # credibility tiers
    assert research.credibility_label("en.wikipedia.org", "https://en.wikipedia.org/wiki/X") == "high"
    assert research.credibility_label("arxiv.org", "https://arxiv.org/abs/1") == "high"
    assert research.credibility_label("rbi.org.in", "https://rbi.org.in/x") == "high"
    assert research.credibility_label("Reuters", "https://www.reuters.com/x") == "medium-high"
    assert research.credibility_label("someblog", "https://random.example/x") == "medium"
    assert research.credibility_label("Second Brain", "") == "local"
    ded = research._dedupe([{**g[0]}, {"title": "dup", "url": g[0]["url"], "snippet": "x"}], limit=5)
    assert len(ded) == 1 and ded[0]["credibility"] == g[0]["credibility"]
    # failures degrade to []
    monkeypatch.setattr("requests.get", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    assert research.search_arxiv("x") == [] and research.search_crossref("x") == []


def _short_md(topic="climate finance"):
    return ("# Deep Research: " + topic + "\n\n## Executive Summary\n- Point one with citation [1] and enough words to "
            "comfortably clear the length threshold for a synthesized brief report body.\n\n## Key Findings\n### Detail\n"
            "A substantive paragraph citing the second source [2] and explaining the evidence clearly for a busy reader.\n\n"
            "### More\nAnother paragraph citing the third source [3] with concrete detail and nuance for decisions.\n\n"
            "## Evidence Snapshot\n| Insight | Source | Tier | Citation |\n| --- | --- | --- | --- |\n| Fact | S | high | [2] |\n\n"
            "## Next Steps\n- Act on the evidence [1][2].\n\n## Limitations & Caveats\n- Snippets only; verify before acting.\n\n"
            "## References\n1. Invented reference — https://evil.example/fake\n")


def test_ai_synthesis_language_template_prompt_and_references():
    srcs = _sources()
    env = {"OPENCODE_API_KEY": "k", "OPENCODE_MODEL": "deepseek-v4.1-flash"}
    seen = []

    def complete(route, msgs):
        seen.append((route, msgs))
        return _short_md()

    md = research.synthesize_report("climate finance 2026", srcs, style="MLA", language="hinglish", template="brief",
                                    complete_fn=complete, env=env)
    route, msgs = seen[0]
    prompt = msgs[1]["content"]
    assert "Language: write in natural Hinglish" in prompt and "Template: brief" in prompt
    assert "## Next Steps" in prompt and "Tier: high" in prompt and "Tier: medium-high" in prompt
    assert "Evidence Snapshot: a compact markdown table (Insight | Source | Tier | Citation)" in prompt
    assert "## References" in md and "(high)" in md and "(medium-high)" in md
    assert "brief template · hinglish" in md and "evil.example" not in md and "Invented reference" not in md
    # other templates change section plan
    seen.clear()
    research.synthesize_report("climate finance", srcs, template="assignment", complete_fn=complete, env=env)
    p2 = seen[-1][1][1]["content"]
    assert "Template: assignment" in p2 and "## Introduction" in p2 and "## Literature Review" in p2
    seen.clear()
    research.synthesize_report("climate finance", srcs, template="memo", complete_fn=complete, env=env)
    p3 = seen[-1][1][1]["content"]
    assert "Template: memo" in p3 and "## Recommendations" in p3
    # unknown template/language normalize safely
    seen.clear()
    md2 = research.synthesize_report("climate finance", srcs, language="klingon", template="weird", complete_fn=complete, env=env)
    p4 = seen[-1][1][1]["content"]
    assert "Template: report" in p4 and "Language: clear, professional English." in p4
    assert md2.startswith("# Deep Research: climate finance")


def test_research_params_language_template_and_topic_cleaning():
    p = df._parse_research_params("Auto research on climate finance 2026 in Hinglish executive brief PDF phone bhejo")
    assert p["topic"] == "climate finance 2026" and p["language"] == "hinglish" and p["template"] == "brief"
    assert p["formats"] == ["docx", "pdf"] and p["style"] == "APA 7" and p["onepager"] is True
    p2 = df._parse_research_params("Auto research on UPI fraud report banao Word me aur phone par bhej do")
    assert p2["topic"] == "UPI fraud" and p2["language"] == "english" and p2["template"] == "report"
    p3 = df._parse_research_params("Deep research on quantum computing 2026 memo banao PDF aur Excel phone bhejo")
    assert p3["topic"] == "quantum computing 2026" and p3["template"] == "memo" and p3["language"] == "english"
    p4 = df._parse_research_params("Auto research on climate policy 2026 in Hindi me assignment banao MLA style PDF phone bhejo")
    assert p4["topic"] == "climate policy 2026" and p4["language"] == "hinglish" and p4["template"] == "assignment"
    assert p4["style"] == "MLA"


def test_full_auto_research_hinglish_brief_onepager_and_charts(monkeypatch, tmp_path):
    cap = []
    _fixture_research(monkeypatch, capture=cap)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m, k)))
    res = df.handle_text("Auto research on climate finance 2026 in Hinglish executive brief PDF aur Excel bana ke phone bhejo",
                         source="voice")
    assert res["action"] == "research" and res["flow"]["status"] == "completed", res.get("answer")
    assert cap and cap[0]["language"] == "hinglish" and cap[0]["template"] == "brief" and cap[0]["style"] == "APA 7"
    outs = res["flow"]["outputs"]
    assert outs["language"] == "hinglish" and outs["template"] == "brief" and outs["engine"] == "ai+extractive"
    docx_p, pdf_p, xlsx_p, op_p = Path(outs["docx"]), Path(outs["pdf"]), Path(outs["xlsx"]), Path(outs["onepager"])
    for p in (docx_p, pdf_p, xlsx_p, op_p):
        assert p.is_file() and p.stat().st_size > 500
    assert op_p.name.endswith("-onepager.pdf") and op_p.read_bytes()[:4] == b"%PDF"
    names = {Path(x).name for x in outs["phone_files"]}
    assert names == {docx_p.name, pdf_p.name, xlsx_p.name, op_p.name}
    from openpyxl import load_workbook
    wb = load_workbook(xlsx_p)
    assert "Charts" in wb.sheetnames and len(wb["Charts"]._charts) >= 2
    summary = {row[0]: row[1] for row in wb["Summary"].iter_rows(values_only=True)}
    assert summary["Language"] == "hinglish" and summary["Template"] == "brief"
    src_rows = list(wb["Sources"].iter_rows(values_only=True))
    assert src_rows[0][3] == "Credibility" and src_rows[1][3] == "high" and src_rows[2][3] == "medium-high"
    md = Path("research-summary.md", ) if False else None
    assert notes[-1][0] == "Files ready" and op_p.name in notes[-1][1]


# ---------------- schedule v2: delta, once/monthly, quiet hours, retry/history ----------------
def test_delta_schedule_only_new_skips_unchanged_then_reports_new_source(monkeypatch, tmp_path):
    box = _fixture_research(monkeypatch)
    phone_dir = tmp_path / "PhoneFiles"
    monkeypatch.setattr(phone, "FILES_DIR", phone_dir)
    notes = []
    monkeypatch.setattr(phone, "notify", lambda t, m, **k: notes.append((t, m, k)))
    r_add = df.handle_text("Auto research on climate finance 2026 roz subah 8 baje sirf naya content aane par schedule karo PDF phone bhejo",
                           source="voice")
    assert r_add["action"] == "research_schedule_add" and r_add["schedule"]["only_new"] is True
    assert "sirf naya content" in r_add["answer"]
    sid = r_add["schedule"]["id"]
    # 1st run (no previous keys): full report + files, source keys recorded
    res1 = rs.run_schedule_job(rs.get_schedule(sid))
    assert res1["ok"] and res1["status"] == "completed" and res1["new_sources"] == 3
    s1 = rs.get_schedule(sid)
    assert len(s1["last_source_keys"]) == 3 and s1["last_new_sources"] == 3
    files1 = sorted(p.name for p in phone_dir.iterdir())
    assert len(files1) == 3 and any("onepager" in n for n in files1)
    snap1 = folder_snapshot(phone_dir)
    # 2nd run same sources → skipped no_change; no docs, no new delivery, no failure notification
    res2 = rs.run_schedule_job(rs.get_schedule(sid))
    assert res2["ok"] and res2["status"] == "no_change" and "koi naya source nahi mila" in res2["message"]
    s2 = rs.get_schedule(sid)
    assert s2["last_status"] == "no_change" and s2["last_new_sources"] == 0 and [h["status"] for h in s2["history"]] == ["completed", "no_change"]
    assert folder_snapshot(phone_dir) == snap1
    flow2 = df.load_flow(res2["flow_id"])
    assert flow2["no_change"] is True
    assert [st["status"] for st in flow2["steps"]] == ["skipped", "skipped", "skipped"]
    assert flow2["steps"][0]["evidence"]["no_change"] is True
    assert not any(n[0] == "Research schedule failed" for n in notes)
    # 3rd run: one new source arrives → delta completed and mentions 1 naye source
    box["list"] = box["list"] + [{"n": 4, "title": "New climate finance data 2026", "url": "https://example.org/new-climate-data",
                                  "snippet": "Fresh 2026 climate finance flows data released today with new figures.", "kind": "web",
                                  "source": "example.org", "credibility": "medium"}]
    res3 = rs.run_schedule_job(rs.get_schedule(sid))
    assert res3["ok"] and res3["status"] == "completed" and res3["new_sources"] == 1
    assert "1 naye source mile" in res3["message"]
    s3 = rs.get_schedule(sid)
    assert len(s3["last_source_keys"]) == 4 and s3["last_new_sources"] == 1
    assert [h["status"] for h in s3["history"]][-1] == "completed" and s3["history"][-1]["new_sources"] == 1


def folder_snapshot(directory: Path):
    return sorted((p.name, p.stat().st_size) for p in directory.iterdir() if p.is_file())


def test_schedule_once_monthly_quiet_retry_history_and_labels(monkeypatch):
    # parsing once/monthly/quiet/delta/template/language
    sc_m = rs.match_command("auto research on climate finance 2026 monthly on the 5th at 8 am schedule karo PDF phone bhejo")
    assert sc_m["month_day"] == 5 and sc_m["topic"] == "climate finance 2026" and sc_m["on_date"] is None
    sc_h = rs.match_command("har mahine ki 1 tarikh subah 7 baje climate finance 2026 par auto research karo aur PDF phone bhejo")
    assert sc_h["month_day"] == 1 and sc_h["time"] == "07:00" and sc_h["topic"] == "climate finance 2026"
    sc_t = rs.match_command("auto research on climate finance 2026 kal subah 8 baje in Hinglish executive brief schedule karo PDF phone bhejo")
    tomorrow = (datetime.now().date() + timedelta(days=1)).isoformat()
    assert sc_t["on_date"] == tomorrow and sc_t["language"] == "hinglish" and sc_t["template"] == "brief"
    assert sc_t["topic"] == "climate finance 2026" and sc_t["time"] == "08:00"
    assert rs.parse_on_date_from_text("25 December", now=datetime(2026, 12, 20))[0] == "2026-12-25"
    assert rs.parse_on_date_from_text("25 December", now=datetime(2026, 12, 28))[0] == "2027-12-25"
    assert rs.parse_on_date_from_text("2026-12-31")[0] == "2026-12-31"
    # monthly day-31 clamps to Feb 28
    rs.reset_for_tests()
    mon = rs.add_schedule("monthly topic", "08:00", month_day=31, now=datetime(2026, 1, 1, 6, 0))
    assert mon["days_label"] == "Monthly · day 31"
    due_feb = rs.claim_due(datetime(2026, 2, 28, 8, 5))
    assert [x["id"] for x in due_feb] == [mon["id"]] and rs.get_schedule(mon["id"])["last_fired_date"] == "2026-02-28"
    assert rs.claim_due(datetime(2026, 3, 30, 8, 5)) == []  # not day 31 yet
    # once: fires only on date, then auto-disables after completion
    rs.reset_for_tests()
    once = rs.add_schedule("once topic", "08:00", on_date="2026-12-26", now=datetime(2026, 12, 25, 10, 0))
    assert once["days_label"] == "Once · 2026-12-26" and once["next_run"].startswith("2026-12-26 08:00")
    assert rs.claim_due(datetime(2026, 12, 25, 8, 1)) == []
    assert [x["id"] for x in rs.claim_due(datetime(2026, 12, 26, 8, 1))] == [once["id"]]
    done = rs.mark_result(once["id"], "completed", message="done", now=datetime(2026, 12, 26, 8, 5))
    assert done["enabled"] is False and done["next_run"] == ""
    # quiet hours: 23:30 shifted to 07:00 next day; catch-up measured from 07:00; occurrence date stays 24th
    monkeypatch.setenv("VANI_QUIET_HOURS", "22:00-07:00")
    rs.reset_for_tests()
    q = rs.add_schedule("night topic", "23:30", now=datetime(2026, 12, 24, 10, 0))
    assert rs.list_schedules(datetime(2026, 12, 24, 23, 0))[0]["next_run"] == "2026-12-25 07:00"
    assert rs.claim_due(datetime(2026, 12, 24, 23, 35)) == [] and rs.claim_due(datetime(2026, 12, 25, 6, 55)) == []
    due_q = rs.claim_due(datetime(2026, 12, 25, 7, 1))
    assert [(x["id"], x["_occurrence"]) for x in due_q] == [(q["id"], "2026-12-24 23:30")]
    monkeypatch.delenv("VANI_QUIET_HOURS", raising=False)
    # retry/backoff + history: first failure schedules retry; retry claim does not consume occurrence; second failure stops
    rs.reset_for_tests()
    r = rs.add_schedule("retry topic", "08:00", max_retries=1, retry_delay_s=60, now=datetime(2026, 12, 25, 6, 0))
    assert [x["id"] for x in rs.claim_due(datetime(2026, 12, 25, 8, 0))] == [r["id"]]
    f1 = rs.mark_result(r["id"], "failed", message="boom", now=datetime(2026, 12, 25, 8, 1))
    assert f1["fail_count"] == 1 and abs((f1["next_retry_at"] - datetime(2026, 12, 25, 8, 1).timestamp()) - 60) < 0.01
    assert "retry 1/1 in 1m" in f1["last_message"]
    assert rs.claim_due(datetime(2026, 12, 25, 8, 1, 30)) == []
    retry_claims = rs.claim_due(datetime(2026, 12, 25, 8, 2, 5))
    assert len(retry_claims) == 1 and retry_claims[0].get("_retry") is True and retry_claims[0]["_occurrence"] == "retry"
    f2 = rs.mark_result(r["id"], "failed", message="boom again", now=datetime(2026, 12, 25, 8, 2, 10))
    assert f2["fail_count"] == 2 and f2["next_retry_at"] == 0.0
    assert [h["status"] for h in f2["history"]] == ["failed", "failed"] and len(f2["history"]) == 2
    assert f2["last_status"] == "failed" and f2["last_fired_date"] == "2026-12-25"
    # success resets failures and appends history; view/labels include delta + Hinglish/template
    rs.reset_for_tests()
    d = rs.add_schedule("delta topic", "09:00", only_new=True, language="hinglish", template="brief", max_retries=0)
    assert "sirf naya content" in rs.schedule_brief(d) and "Hinglish" in rs.schedule_brief(d) and "brief template" in rs.schedule_brief(d)
    assert "· delta · Hinglish" in rs.summary_text()
    assert "meta" not in d and d["history"] == [] and d["running"] is False and d["days_label"] == "Every day"
    rs.mark_running(d["id"])
    assert rs.get_schedule(d["id"])["last_status"] == "running"
    res_ok = rs.mark_result(d["id"], "completed", message="ok", outputs={"engine": "ai+extractive"}, now=datetime(2026, 12, 25, 9, 1))
    assert res_ok["fail_count"] == 0 and res_ok["next_retry_at"] == 0.0 and res_ok["history"][-1]["status"] == "completed"


# ---------------- portal UI/API + extras + APK markers + version ----------------
def test_schedule_portal_api_new_fields_and_ui_markers(monkeypatch, tmp_path, env_sandbox):
    from vani import dashboard, live, vault
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    monkeypatch.setattr(dashboard, "DB", tmp_path / "deep.db")
    monkeypatch.setattr(live, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(live, "TOKEN_FILE", tmp_path / "dashboard_token.txt")
    monkeypatch.setattr(phone, "TOKEN_FILE", tmp_path / "phone_token.txt")
    monkeypatch.setattr(phone, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(df, "DIR", tmp_path / "flows")
    monkeypatch.setattr(rs, "FILE", tmp_path / "schedules.json")
    live.stop(); phone.stop(); live._STATE["token"] = ""

    def _http(base, path, method="GET", data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = urllib.request.Request(base + path, method=method, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, r.read().decode("utf-8", "replace")

    live.start(port=0); base = f"http://127.0.0.1:{live._STATE['port']}"
    try:
        st, raw = _http(base, "/api/portal")
        d = json.loads(raw)
        assert "mesh_vpn" in d and d["portal"] == "portal-v26" and d["version"] == "0.45.0"
        st, raw = _http(base, "/api/portal/research-schedule", "POST",
                        {"action": "add", "topic": "climate finance 2026", "time": "08:00", "month_day": 5,
                         "formats": ["docx", "pdf"], "only_new": True, "language": "hinglish", "template": "brief"})
        j = json.loads(raw)
        sc = j["schedule"]
        assert st == 200 and j["ok"] and sc["month_day"] == 5 and sc["days_label"] == "Monthly · day 5"
        assert sc["only_new"] is True and sc["language"] == "hinglish" and sc["template"] == "brief"
        assert "sirf naya content" in j["message"] and "Hinglish" in j["message"] and "brief template" in j["message"]
        st, raw = _http(base, "/api/portal/research-schedule", "POST",
                        {"action": "update", "id": sc["id"], "on_date": "2026-12-31", "days": None, "only_new": False})
        ju = json.loads(raw)["schedule"]
        assert ju["on_date"] == "2026-12-31" and ju["month_day"] is None and ju["days_label"] == "Once · 2026-12-31"
        assert ju["only_new"] is False
        st, html = _http(base, "/")
        for marker in ('id="rsMonthDay"', 'id="rsDate"', 'id="rsOnlyNew"', 'id="rsLang"', 'id="rsTemplate"',
                       "renderResearchSchedules()", "history", "running", "VANI_QUIET_HOURS"):
            assert marker in html, marker
        st, sw = _http(base, "/sw.js")
        assert "deep-portal-v26" in sw and "deep-portal-v25" not in sw
    finally:
        live.stop()


def test_docops_pdf_merge_split_protect_and_quick_commands(env_sandbox, tmp_path):
    from reportlab.pdfgen import canvas as rl_canvas

    def mkpdf(name, pages):
        p = tmp_path / name
        c = rl_canvas.Canvas(str(p))
        for i in range(pages):
            c.drawString(72, 720, f"{name} page {i + 1}"); c.showPage()
        c.save(); return p

    a, b = mkpdf("a.pdf", 2), mkpdf("b b.pdf", 2)
    q1 = quick.parse(f'merge pdfs "{a}" and "{b}"')
    assert q1[0] == "docops" and q1[1][0] == "merge" and q1[1][1] == [str(a), str(b)]
    msg = quick.run(q1, None)
    assert "Merged 2 PDFs" in msg and "4 pages" in msg
    merged = docops.merge_pdfs([a, b], tmp_path / "merged.pdf")
    assert merged["pages"] == 4 and merged["inputs"] == 2 and Path(merged["path"]).is_file()
    sp = docops.split_pdf(a, "1-1,2", out_dir=tmp_path / "split")
    assert len(sp["files"]) == 2 and all(Path(f).is_file() for f in sp["files"])
    from pypdf import PdfReader
    assert len(PdfReader(sp["files"][0]).pages) == 1 and len(PdfReader(sp["files"][1]).pages) == 1
    q2 = quick.parse(f'split pdf "{a}" pages 1-2')
    assert q2[0] == "docops" and q2[1] == ("split", str(a), "1-2")
    assert "Split 2-page PDF → 1 file(s)" in quick.run(q2, None)
    q3 = quick.parse(f'lock pdf "{a}" with password secret123')
    assert q3[0] == "docops" and q3[1] == ("protect", str(a), "secret123")
    msg3 = quick.run(q3, None)
    locked = next(docops._dir().glob("a-locked-*.pdf"))
    r = PdfReader(str(locked))
    assert r.is_encrypted and r.decrypt("secret123") == 2 and len(r.pages) == 2
    assert "Password-protected PDF" in msg3
    with pytest.raises(ValueError):
        docops.protect_pdf(str(a), "ab")
    with pytest.raises(ValueError):
        docops.merge_pdfs([str(a)])
    with pytest.raises(ValueError):
        docops.parse_ranges("0-3", 2)
    with pytest.raises(FileNotFoundError):
        docops.split_pdf(str(tmp_path / "missing.pdf"), "1")


def test_receipts_ocr_to_excel_and_meeting_actions(env_sandbox, tmp_path, monkeypatch):
    bill = tmp_path / "bill.png"; bill.write_bytes(b"fake-image-bytes")
    text = ("SHARMA MEDICAL STORE\nGSTIN 22AAAAA0000A1Z5\nDate: 25/12/2026\nInvoice No 1234\n"
            "Paracetamol 2 x 50.00  100.00\nVitamin C  150.00\nGrand Total  INR 250.00\nThank you")
    p = receipts.parse_receipt_text(text)
    assert p["vendor"] == "SHARMA MEDICAL STORE" and p["date"] == "2026-12-25" and p["amount"] == 250.0 and p["currency"] == "INR"
    usd = receipts.parse_receipt_text("Acme Cafe\nDate: 12/25/2026\nCoffee 4.50\nTotal $12.50")
    assert usd["date"] == "2026-12-25" and usd["amount"] == 12.5 and usd["currency"] == "USD" and usd["vendor"].startswith("Acme")
    res = receipts.add_receipt(str(bill), ocr_fn=lambda path: {"text": text})
    assert res["ok"] and res["row"] == {"date": "2026-12-25", "vendor": "SHARMA MEDICAL STORE", "amount": 250.0, "currency": "INR"}
    assert res["rows"] == 1 and Path(res["path"]).is_file()
    res2 = receipts.add_receipt(str(bill), ocr_fn=lambda path: {"text": usd and "Acme Cafe\nDate: 12/25/2026\nTotal $12.50"})
    assert res2["rows"] == 2
    rows = receipts.list_receipts()
    assert len(rows) == 2 and rows[0]["Vendor"] == "SHARMA MEDICAL STORE" and rows[1]["Amount"] == 12.5
    assert quick.parse(f"add receipt {bill}") == ("receipts", ("add", str(bill), None))
    assert quick.parse("list receipts") == ("receipts", ("list", None, None))
    assert "Receipts (2)" in quick.run(("receipts", ("list", None, None)), None)
    bad = receipts.add_receipt(str(tmp_path / "missing.png"))
    assert bad["ok"] is False

    notes_dir = tmp_path / "meetings"; notes_dir.mkdir()
    (notes_dir / "meeting-20261225-1000.md").write_text(
        "# Meeting / lecture notes — Friday 25 December 2026\n\n## Transcript\n"
        "- **00:10** Action: Ankit ko report bhejna hai\n- **00:20** normal discussion about weather\n"
        "- [ ] Prepare demo by Friday\n- **00:30** Kal call karna hai\n- **00:40** follow-up: send invoice to client\n",
        encoding="utf-8")
    acts = meeting.extract_actions((notes_dir / "meeting-20261225-1000.md").read_text(encoding="utf-8"))
    assert len(acts) == 4 and any("Ankit ko report" in a for a in acts) and any("Prepare demo" in a for a in acts)
    assert not any("weather" in a for a in acts)
    w = meeting.write_actions(notes_dir=str(notes_dir))
    assert w["ok"] and len(w["actions"]) == 4 and Path(w["path"]).is_file()
    md = Path(w["path"]).read_text(encoding="utf-8")
    assert "- [ ] " in md and "Prepare demo by Friday" in md and "Source: meeting-20261225-1000.md" in md
    monkeypatch.setattr(meeting, "MEETING_DIR", notes_dir)
    assert quick.parse("meeting action items nikaalo") == ("meeting_actions", None)
    out = quick.run(("meeting_actions", None), None)
    assert "4 action item(s)" in out and "meeting-actions-" in out
    empty = meeting.write_actions("just casual talk about lunch", notes_dir=str(tmp_path))
    assert empty["ok"] is False


def test_mesh_vpn_detection_and_quick_command(monkeypatch):
    monkeypatch.setattr(meshvpn.shutil, "which", lambda n: r"C:\Tailscale\tailscale.exe" if n in ("tailscale", "tailscale.exe") else None)

    def fake_run(cmd, timeout=3.0):
        c = " ".join(str(x) for x in cmd)
        if "ip -4" in c:
            return "100.64.0.5\nfd7a:115c::1\n"
        if "status --json" in c:
            return '{"BackendState":"Running","Online":true}'
        if "listnetworks" in c:
            return ""
        return ""

    monkeypatch.setattr(meshvpn, "_run", fake_run)
    info = meshvpn.detect()
    assert info["tailscale"]["installed"] and info["tailscale"]["ips"] == ["100.64.0.5"] and info["tailscale"]["online"]
    assert info["recommended"] == "tailscale"
    assert meshvpn.urls(47830) == [{"provider": "tailscale", "url": "http://100.64.0.5:47830/"}]
    s = meshvpn.summary(47830)
    assert "Tailscale: 100.64.0.5" in s and "http://100.64.0.5:47830/" in s
    monkeypatch.setattr(meshvpn.shutil, "which", lambda n: None)
    monkeypatch.setattr(meshvpn, "_run", lambda *a, **k: "")
    assert meshvpn.detect()["recommended"] == "" and meshvpn.urls() == []
    assert "Tailscale" in meshvpn.summary() and "ZeroTier" in meshvpn.summary()
    assert quick.parse("mesh vpn") == ("meshvpn", None)
    assert "Mesh VPN" in quick.run(("meshvpn", None), None)


def test_apk_034_background_preview_share_sources_and_dex_markers():
    root = Path("android/app/src/main/java/com/deep/phone")
    job = (root / "DeepFileJob.java").read_text(encoding="utf-8")
    for marker in ("extends JobService", "JobScheduler", "setPeriodic(15L", "setPersisted(true)", "DeepFileSync.doSync",
                   "postSavedNotification", "onStartJob", "onStopJob"):
        assert marker in job, marker
    boot = (root / "DeepBootReceiver.java").read_text(encoding="utf-8")
    assert "extends BroadcastReceiver" in boot and "DeepFileJob.schedule" in boot
    preview = (root / "FilePreviewActivity.java").read_text(encoding="utf-8")
    for marker in ("extends Activity", "PdfRenderer", "openFileDescriptor", "extractDocx", "extractXlsx", "extractPptx",
                   "word/document.xml", "xl/sharedStrings.xml", "ppt/slides/slide", "Open with", "Share"):
        assert marker in preview, marker
    sync = (root / "DeepFileSync.java").read_text(encoding="utf-8")
    for marker in ("postSavedNotification", "openShare", "ACTION_SEND", "EXTRA_STREAM", "Intent.createChooser",
                   "notification", "NotificationChannel", 'open.putExtra("open_files", true)'):
        assert marker in sync, marker
    main = (root / "MainActivity.java").read_text(encoding="utf-8")
    for marker in ("previewSavedFile", "shareSavedFile", "open_files", "DeepFileJob.schedule(this)",
                   "boolean openAgent, boolean openFiles"):
        assert marker in main, marker
    manifest = Path("android/app/src/main/AndroidManifest.xml").read_text(encoding="utf-8")
    for marker in ('android:name=".DeepFileJob"', 'android:permission="android.permission.BIND_JOB_SERVICE"',
                   'android:name=".DeepBootReceiver"', "android.intent.action.BOOT_COMPLETED",
                   "android.intent.action.MY_PACKAGE_REPLACED", "android.permission.RECEIVE_BOOT_COMPLETED",
                   "android.permission.ACCESS_NETWORK_STATE", 'android:name=".FilePreviewActivity"'):
        assert marker in manifest, marker
    build = Path("android/build_apk.py").read_text(encoding="utf-8")
    assert 'VERSION_NAME = "0.34.0"' in build and 'VERSION_CODE = "21"' in build
    meta = json.loads(Path("assets/DeepPhone.json").read_text(encoding="utf-8"))
    apk = Path("assets/DeepPhone.apk")
    assert meta["versionName"] == "0.34.0" and str(meta["versionCode"]) == "21"
    assert meta["size"] == apk.stat().st_size == 501035 and len(meta["sha256"]) == 64
    with zipfile.ZipFile(apk) as z:
        assert {"AndroidManifest.xml", "classes.dex", "resources.arsc", "META-INF/MANIFEST.MF"} <= set(z.namelist())
        dex = z.read("classes.dex")
        for needle in (b"DeepFileJob", b"DeepBootReceiver", b"FilePreviewActivity", b"previewSavedFile", b"shareSavedFile",
                       b"PdfRenderer", b"open_files", b"DeepFileSync"):
            assert needle in dex, needle
    page = Path("vani/phone.py").read_text(encoding="utf-8")
    for marker in ("data-preview-saved", "data-share-saved", "previewSavedFile", "shareSavedFile", "APK 0.34.0+",
                   "DeepApp.previewSavedFile", "DeepApp.shareSavedFile"):
        assert marker in page, marker


def test_version_045_markers_env_and_docs():
    import vani
    from vani import providers
    assert vani.__version__ == "0.45.0" and providers.VERSION == "0.45.0"
    assert providers.USER_AGENT == "Deep-Assistant/0.45.0"
    assert '#define AppVersion "0.45.0"' in Path("installer/vani.iss").read_text(encoding="utf-8")
    env_ex = Path(".env.example").read_text(encoding="utf-8")
    assert "VANI_RESEARCH_SCHEDULER=true" in env_ex and "VANI_QUIET_HOURS" in env_ex
    live_src = Path("vani/live.py").read_text(encoding="utf-8")
    for marker in ("portal-v26", "deep-portal-v26", "mesh_vpn", "research_schedules", 'id="rsCard"', 'id="rsOnlyNew"',
                   "history", "onepager"):
        assert marker in live_src, marker
    app_src = Path("vani/app.py").read_text(encoding="utf-8")
    assert "ResearchScheduler(worker=self)" in app_src and "VANI_RESEARCH_SCHEDULER" in app_src
    qsrc = Path("vani/quick.py").read_text(encoding="utf-8")
    assert "def _parse_docops" in qsrc and "meeting_actions" in qsrc and "meshvpn" in qsrc
