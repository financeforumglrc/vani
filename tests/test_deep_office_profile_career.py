"""Documents & Office (docx/xlsx/pptx/pdf), My Profile + safe autofill, Job tracker + resume/cover letters."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import career, commands, llm_util, office, profile, quick, trust, vault


@pytest.fixture
def iso(env_sandbox, monkeypatch):
    monkeypatch.setattr(vault, "FILE", env_sandbox / "vault.dat")
    monkeypatch.setattr(office, "DOCS_DIR", env_sandbox / "documents")
    monkeypatch.setattr(career, "DB", env_sandbox / "jobs.db")
    monkeypatch.setattr(career, "CAREER_DIR", env_sandbox / "career")
    monkeypatch.setattr(llm_util, "blocked", lambda: "")
    return env_sandbox


# ---------------- office ----------------
def test_office_create_read_all_formats(iso):
    d = iso / "out"
    p = office.create_docx(d / "report.docx", "Quarterly Report", [
        {"heading": "Summary", "body": "Revenue grew.\nCosts fell.", "bullets": ["Point A", "Point B"],
         "table": [["Metric", "Value"], ["Revenue", "100"]]}])
    rd = office.read_document(p)
    assert rd["kind"] == "docx" and "Quarterly Report" in rd["text"] and "Revenue grew." in rd["text"]
    assert "Point A" in rd["text"] and "Revenue | 100" in rd["text"]

    p = office.create_xlsx(d / "data.xlsx", {"Scores": [["name", "score"], ["Asha", "91"], ["Ravi", 84]],
                                             "Extra": [["x"], [1]]})
    rd = office.read_document(p)
    assert rd["kind"] == "xlsx" and "## Sheet: Scores" in rd["text"] and "Asha\t91" in rd["text"]
    assert "## Sheet: Extra" in rd["text"]

    p = office.create_pptx(d / "deck.pptx", "Solar System", [
        {"title": "Sun", "bullets": ["Center star", "Hot plasma"]}, {"title": "Earth", "body": "Blue planet\nHas water"}])
    rd = office.read_document(p)
    assert rd["kind"] == "pptx" and "Solar System" in rd["text"] and "Center star" in rd["text"] and "Blue planet" in rd["text"]
    assert "## Slide 1" in rd["text"] and "## Slide 3" in rd["text"]

    p = office.create_pdf(d / "paper.pdf", "My Paper", [
        {"heading": "Introduction", "body": "This paper studies things.", "bullets": ["first point"],
         "table": [["A", "B"], ["1", "2"]]}, "Closing paragraph."])
    rd = office.read_document(p)
    assert rd["kind"] == "pdf" and "My Paper" in rd["text"] and "Introduction" in rd["text"] and "Closing paragraph" in rd["text"]

    (d / "notes.md").write_text("# Notes\nSome notes here.", encoding="utf-8")
    assert office.read_document(d / "notes.md")["kind"] == "md"
    with pytest.raises(FileNotFoundError):
        office.read_document(d / "missing.docx")
    (d / "x.bin").write_bytes(b"\x00\x01")
    with pytest.raises(ValueError):
        office.read_document(d / "x.bin")


def test_office_parsing_and_conversion(iso):
    title, secs = office.parse_sections("# Title\n\n## One\nHello **world**\n- bullet a\n- bullet b\n\n"
                                        "| A | B |\n|---|---|\n| 1 | 2 |\n\n```json\n{\"x\":1}\n```\n")
    assert title == "Title" and secs[0]["heading"] == "One"
    assert "Hello world" in secs[0]["body"] and secs[0]["bullets"] == ["bullet a", "bullet b"]
    assert secs[0]["table"] == [["A", "B"], ["1", "2"]]
    assert office.parse_table_text("| a | b |\n|---|---|\n| 1 | 2 |") == [["a", "b"], ["1", "2"]]
    assert office.parse_table_text("a\tb\n1\t2") == [["a", "b"], ["1", "2"]]
    assert office.parse_table_text("a,b\n1,2\n3,4") == [["a", "b"], ["1", "2"], ["3", "4"]]
    assert office.parse_table_text("Name: Asha\nCity: Patna") == [["Name", "Asha"], ["City", "Patna"]]
    assert office.parse_table_text("one\ntwo") == [["one"], ["two"]]
    assert office._extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert office._extract_json('prefix {"b": [1, 2]} suffix') == {"b": [1, 2]}
    assert office._extract_json("no json") is None
    assert office._norm_kind("excel") == "xlsx" and office._norm_kind("slides") == "pptx" and office._norm_kind("exe") is None

    d = iso / "conv"
    docx = office.create_docx(d / "src.docx", "Source Doc", [{"heading": "Part 1", "body": "Line one\nLine two"}])
    pdf_out = office.convert_document(docx, "pdf")
    assert "Converted src.docx (docx)" in pdf_out and "PDF" in pdf_out
    assert "Source Doc" in office.read_document(d / "src.pdf")["text"]
    xlsx_out = office.convert_document(docx, "sheet")
    assert "XLSX" in xlsx_out and office.read_document(d / "src.xlsx")["kind"] == "xlsx"
    pptx_out = office.convert_document(docx, "slides")
    assert "PPTX" in pptx_out and office.read_document(d / "src.pptx")["kind"] == "pptx"
    assert "PDF" in office.convert_document(docx, "pdf")
    bad = office.convert_document(iso / "nope.docx", "pdf")
    assert "couldn't read" in bad


def test_office_draft_local_and_ai(iso, monkeypatch):
    text = office.draft_document("docx", "Make a report about solar energy", [], None)
    assert "Created DOCX" in text and list(office.DOCS_DIR.glob("*.docx"))
    sheets = iso / "table.txt"
    sheets.write_text("name,score\nAsha,91\nRavi,84\n", encoding="utf-8")
    text = office.draft_document("xlsx", "create an excel sheet from this table", [sheets], None)
    assert "sheet(s), 3 row(s)" in text and "1 row(s)" not in text
    text = office.draft_document("pptx", "make 4 slides about trees", [], None)
    assert "Created PowerPoint" in text
    text = office.draft_document("pdf", "make a pdf about climate", [], None)
    assert "Created PDF" in text and list(office.DOCS_DIR.glob("*.pdf"))

    # AI drafting: markdown for docx/pdf, JSON for xlsx/pptx
    replies = iter([
        "# AI Report\n\n## Findings\nSolar is cheap.\n- fact one",
        '{"title":"Budget","sheets":[{"name":"Plan","rows":[["Item","Cost"],["Panels",500]]}]}',
        '{"title":"AI Deck","slides":[{"title":"Why solar","bullets":["Clean","Cheap"]},{"title":"Next","bullets":["Install"]}]}',
    ])
    monkeypatch.setattr(llm_util, "chat", lambda *a, **k: next(replies))
    agent = SimpleNamespace(backends=[(Mock(), "m")])
    out = office.draft_document("docx", "write about solar", [], agent)
    assert "Created DOCX" in out and "Findings" in office.read_document(next((office.DOCS_DIR).glob("AI-Report.docx")))["text"]
    out = office.draft_document("xlsx", "budget", [], agent)
    assert "1 sheet(s), 2 row(s)" in out
    xl = sorted(office.DOCS_DIR.glob("Budget.xlsx"))[-1]
    assert "Panels" in office.read_document(xl)["text"]
    out = office.draft_document("pptx", "deck", [], agent)
    assert "2 content slide(s)" in out and "AI Deck" in office.read_document(sorted(office.DOCS_DIR.glob("AI-Deck.pptx"))[-1])["text"]
    bad = office.draft_document("exe", "nope")
    assert "can not" in bad.lower() or "not 'exe'" in bad.lower() or "Not 'exe'" in bad
    monkeypatch.setenv("VANI_DOCUMENTS", "false")
    assert "off" in office.draft_document("docx", "x").lower() and "off" in office.run("read", "x").lower()


def test_office_commands_and_page_draft(iso, monkeypatch):
    assert quick.parse("make a report from this page") == ("docs", ("make_page", "docx", "make a report from this page"))
    assert quick.parse("turn these notes into a 10-slide PPT")[0] == "docs"
    assert quick.parse("turn these notes into a 10-slide PPT")[1][0] == "make"
    assert quick.parse("convert C:\\work\\a.docx to pdf") == ("docs", ("convert", "C:\\work\\a.docx", "pdf"))
    assert quick.parse("read document C:\\work\\a.pdf") == ("docs", ("read", "C:\\work\\a.pdf"))
    # page -> spreadsheet
    class ReadB:
        def read_page(self):
            return "name,score\nAsha,91\nRavi,84"
    agent = SimpleNamespace(browser=ReadB(), backends=None)
    out = quick.run(quick.parse("create an excel sheet from this table"), agent)
    assert "Created Excel workbook" in out and "3 row(s)" in out
    # page -> notes for docx (local no AI since backends None)
    out = quick.run(quick.parse("make a report from this page"), agent)
    assert "Created DOCX" in out
    # read a real created file through quick.run
    p = office.create_docx(iso / "q.docx", "Quick", [{"heading": "H", "body": "Body text"}])
    out = quick.run(quick.parse(f"read document {p}"), agent)
    assert "Quick" in out and "Body text" in out
    # page draft with empty page
    agent2 = SimpleNamespace(browser=SimpleNamespace(read_page=lambda: ""), backends=None)
    assert "no readable page text" in quick.run(quick.parse("make a report from this page"), agent2).lower()


# ---------------- profile + autofill ----------------
def test_profile_fields_and_safe_plan(iso):
    assert "No profile saved" in profile.profile_text()
    assert profile.set_value("full name", "Asha Verma") == ("name", "Asha Verma")
    assert profile.set_value("college", "IIT Patna")[0] == "college"
    assert profile.set_value("skills", "Python, SQL, React")[0] == "skills"
    assert profile.set_value("e-mail", "asha@example.com")[0] == "email"
    with pytest.raises(ValueError):
        profile.set_value("favourite alien", "ET")
    with pytest.raises(ValueError):
        profile.set_value("email", "")
    got = profile.get_profile()
    assert got["name"] == "Asha Verma" and got["college"] == "IIT Patna"
    txt = profile.profile_text()
    assert "Asha Verma" in txt and "as…om" in txt  # email masked
    fields = [
        {"ref": "a", "name": "fullname", "type": "text", "label": "Full Name", "autocomplete": "name", "current": ""},
        {"ref": "b", "name": "email", "type": "email", "label": "Email Address", "autocomplete": "", "current": ""},
        {"ref": "c", "name": "college_name", "type": "text", "label": "College / University", "autocomplete": "", "current": ""},
        {"ref": "d", "name": "cardnumber", "type": "text", "label": "Card number", "autocomplete": "cc-number", "current": ""},
        {"ref": "e", "name": "cvv", "type": "password", "label": "CVV", "autocomplete": "", "current": ""},
        {"ref": "f", "name": "phone", "type": "tel", "label": "Mobile", "autocomplete": "", "current": ""},
        {"ref": "g", "name": "company", "type": "text", "label": "Company", "autocomplete": "", "current": ""},
        {"ref": "h", "name": "fullname2", "type": "text", "label": "Your name", "autocomplete": "", "current": "Already typed"},
        {"ref": "i", "name": "notes", "type": "text", "label": "UPI ID", "autocomplete": "", "current": ""},
    ]
    fills, skipped = profile.plan(fields, got)
    # phone not in profile -> not filled; card/cvv/UPI skipped; prefilled field untouched
    assert fills == {"a": "Asha Verma", "b": "asha@example.com", "c": "IIT Patna"}
    reasons = {s["ref"]: s["reason"] for s in skipped}
    assert "never autofilled" in reasons["d"] and "never autofilled" in reasons["e"] and "never autofilled" in reasons["i"]
    # sensitive regex direct
    for meta in ({"ref": "x", "name": "password", "type": "text"}, {"ref": "x", "name": "otp", "type": "text"},
                 {"ref": "x", "name": "aadhaar", "type": "text"}, {"ref": "x", "name": "iban", "type": "text"},
                 {"ref": "x", "name": "ifsc", "type": "text"}, {"ref": "x", "name": "security_answer", "type": "text"}):
        f, s = profile.plan([meta], {"name": "A"})
        assert f == {} and s and "never autofilled" in s[0]["reason"]
    # phone filled when saved
    profile.set_value("phone", "+91 98765 43210")
    f2, _ = profile.plan([{"ref": "p", "name": "mobile", "type": "tel", "label": "Mobile"}], profile.get_profile())
    assert f2 == {"p": "+91 98765 43210"}
    assert profile.clear_profile() >= 5 and profile.get_profile() == {}


class _FakeFormBrowser:
    def __init__(self, fields, url="https://jobs.example.com/apply"):
        self.fields, self.url, self.filled = fields, url, None

    def _call_raw(self, kind, **kw):
        if kind == "tabs":
            return {"active": 7, "tabs": [{"id": 7, "url": self.url, "title": "Apply"}]}
        if kind == "cdp":
            expr = kw["params"]["expression"]
            if "querySelectorAll" in expr:
                return {"result": {"value": self.fields}}
            if "Object.entries" in expr:
                self.filled = expr
                return {"result": {"value": 2}}
        raise AssertionError(kind)


def test_profile_autofill_browser_trust_and_commands(iso, monkeypatch):
    profile.set_value("name", "Asha Verma")
    profile.set_value("email", "asha@example.com")
    fields = [
        {"ref": "deepfill0", "name": "fullname", "type": "text", "label": "Full Name", "autocomplete": "name", "current": ""},
        {"ref": "deepfill1", "name": "email", "type": "email", "label": "Email", "autocomplete": "email", "current": ""},
        {"ref": "deepfill2", "name": "card", "type": "text", "label": "Credit card", "autocomplete": "cc-number", "current": ""},
    ]
    b = _FakeFormBrowser(fields)
    agent = SimpleNamespace(browser=b, backends=None)
    out = profile.run("fill", None, agent)
    assert "Filled 2 field(s)" in out and "skipped 1 payment" in out and b.filled and "Asha Verma" in b.filled
    assert "asha@example.com" in b.filled and "deepfill2" not in b.filled
    # Trust Center never_autofill rule blocks the page
    trust.add_rule("site", "jobs.example.com", "never_autofill")
    blocked = profile.run("fill", None, agent)
    assert "never autofills" in blocked and b.filled  # no new fill
    trust.remove_rule("jobs.example.com")
    # block_all also blocks
    trust.add_rule("site", "jobs.example.com", "block_all")
    assert "blocks all actions" in profile.run("fill", None, agent)
    trust.remove_rule("jobs.example.com")
    # no browser / no profile
    assert "Open a form in Chrome" in profile.run("fill", None, SimpleNamespace(browser=None))
    # commands: set fields + show + fill via quick.run; multi-field profile update
    out = quick.run(quick.parse("my name is Asha Verma"), None)
    assert "Saved Full name" in out
    out = quick.run(quick.parse("update my profile: college is IIT Patna, skills is Python"), None)
    assert "Saved 2 profile field" in out
    show = quick.run(quick.parse("what is my profile"), None)
    assert show.startswith("My Profile") and "IIT Patna" in show
    # feature off
    monkeypatch.setenv("VANI_PROFILE_AUTOFILL", "false")
    assert "off" in profile.run("show").lower() and "off" in profile.run("fill", None, agent).lower()


# ---------------- career ----------------
def test_job_tracker_crud(iso):
    empty = career.applications_text()
    assert "No job applications tracked" in empty
    with pytest.raises(ValueError):
        career.add_application("", "Dev")
    with pytest.raises(ValueError):
        career.add_application("Acme", "Dev", status="weird")
    a = career.add_application("Acme Corp", "Software Intern", url="https://acme.test/jobs/1", salary="20k")
    b = career.add_application("Beta Ltd", "Data Analyst", status="saved")
    assert a["id"] < b["id"] and a["status"] == "applied"
    rows = career.list_applications()
    assert [r["company"] for r in rows] == ["Beta Ltd", "Acme Corp"]  # newest first
    assert len(career.list_applications("saved")) == 1
    st = career.stats()
    assert st["total"] == 2 and st["by_status"] == {"applied": 1, "saved": 1}
    upd = career.update_application(a["id"], status="interview", notes="Technical round")
    assert upd["status"] == "interview" and upd["notes"] == "Technical round"
    assert career.update_application(999, status="offer") is None
    with pytest.raises(ValueError):
        career.update_application(a["id"], status="nope")
    assert career.stats()["interviews"] == 1
    txt = career.applications_text()
    assert "Software Intern at Acme Corp" in txt and "[interview]" in txt and "Technical round" in txt
    assert "#2 [saved] Data Analyst at Beta Ltd" in txt


def test_career_tailor_cover_local_and_ai(iso, monkeypatch):
    profile.set_value("name", "Asha Verma")
    profile.set_value("email", "asha@example.com")
    profile.set_value("skills", "Python, SQL, React")
    profile.set_value("college", "IIT Patna")
    profile.set_value("degree", "B.Tech")
    jd = "We need a Python intern with SQL and Docker experience to build APIs. Must know Kubernetes."
    out = career.tailor_resume(jd, None, role="Python Intern", company="Acme")
    assert "Tailored resume" in out and "Python Intern" in out and "Acme" in out
    assert "Python" in out and "SQL" in out and "Docker" in out  # Docker is a missing keyword listed honestly
    assert "keyword-match" in out and list(career.CAREER_DIR.glob("resume-*.md"))
    out = career.cover_letter(jd, None, role="Python Intern", company="Acme")
    assert "Dear Hiring Team at Acme" in out and "Asha Verma" in out and "asha@example.com" in out
    assert list(career.CAREER_DIR.glob("cover-*.md"))
    assert "Save your profile first" in career.tailor_resume(jd, None) if not profile.get_profile() else True
    # no JD
    assert "Give me the job description" in career.tailor_resume("", None)
    # AI path
    monkeypatch.setattr(llm_util, "chat", lambda *a, **k: "## Tailored Summary\nAI-written resume bullets")
    agent = SimpleNamespace(backends=[(Mock(), "m")], browser=None)
    out = career.tailor_resume(jd, agent, role="Python Intern", company="Acme")
    assert "AI-tailored" in out and "AI-written resume bullets" in out
    monkeypatch.setattr(llm_util, "chat", lambda *a, **k: "Dear Acme, AI cover letter text.")
    out = career.cover_letter(jd, agent, role="Python Intern", company="Acme")
    assert "AI cover letter text" in out
    # page-based tailoring reads the page
    class PageB:
        def read_page(self):
            return "Hiring: Backend Intern at Gamma Labs. Skills: Python, FastAPI, Postgres."
    ag = SimpleNamespace(backends=None, browser=PageB())
    out = career.run("tailor_page", None, None, ag)
    assert "Tailored resume" in out and "Backend Intern" in out and "Gamma Labs" in out
    out = career.run("cover_page", None, None, ag)
    assert "Gamma Labs" in out
    assert "couldn't read" in career.run("tailor_page", None, None, SimpleNamespace(browser=SimpleNamespace(read_page=lambda: ""))).lower()


def test_career_commands_and_feature_switch(iso, monkeypatch):
    profile.set_value("name", "Asha Verma")
    profile.set_value("skills", "Python, SQL")
    out = quick.run(quick.parse("I applied to Software Intern at Acme Corp"), None)
    assert "Tracked application #1" in out and "Software Intern" in out and "Acme Corp" in out
    out = quick.run(quick.parse("track job Data Analyst at Beta Ltd"), None)
    assert "#2" in out and "Data Analyst" in out and "Beta Ltd" in out
    listing = quick.run(quick.parse("my job applications"), None)
    assert "2 shown" in listing and "Software Intern" in listing
    out = quick.run(quick.parse("update application 1 to interview"), None)
    assert "interview" in out and "Software Intern" in out
    out = quick.run(quick.parse("tailor my resume for Python SQL intern"), None)
    assert "Tailored resume" in out
    out = quick.run(quick.parse("write a cover letter for Python SQL intern"), None)
    assert "Dear Hiring Team" in out
    assert quick.parse("tailor my resume for this job") == ("career", ("tailor_page", None, None))
    assert quick.parse("draft a cover letter for this page") == ("career", ("cover_page", None, None))
    monkeypatch.setenv("VANI_JOB_TRACKER", "false")
    assert "off" in career.run("list").lower() and "off" in quick.run(quick.parse("my job applications"), None).lower()
