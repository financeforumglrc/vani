"""Deep Second Brain: file/PDF/docx/history/vault indexing, FTS search with citations, quick commands."""
import threading
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import quick, second_brain as sb, vault


def make_pdf(path: Path, text: str) -> None:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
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
    path.write_bytes(out)


def make_docx(path: Path, text: str) -> None:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                   f'<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>')


@pytest.fixture
def brain(tmp_path, monkeypatch):
    root = tmp_path / "files"
    (root / "sub").mkdir(parents=True)
    (root / "notes.md").write_text("# Biology\nPhotosynthesis converts light into glucose in plants.", encoding="utf-8")
    (root / "sub" / "paper.pdf")
    make_pdf(root / "sub" / "paper.pdf", "Chlorophyll absorbs sunlight during photosynthesis.")
    make_docx(root / "report.docx", "Unique docx phrase about mitochondria and ATP energy.")
    (root / "data.csv").write_text("name,score\nAsha,91\nRavi,84\n", encoding="utf-8")
    (root / "image.bin").write_bytes(b"\x00\x01binary data")
    (root / "empty.txt").write_text("   ", encoding="utf-8")
    monkeypatch.setattr(sb, "DB", tmp_path / "brain.db")
    monkeypatch.setenv("VANI_BRAIN_DIRS", str(root))
    monkeypatch.setenv("VANI_BRAIN_HISTORY", "off")
    monkeypatch.setattr(vault, "FILE", tmp_path / "vault.dat")
    return root


def test_pdf_and_docx_extraction():
    units = sb.extract_units  # noqa
    # covered via fixture below as well


def test_index_search_citations_update_and_delete(brain):
    stats = sb.index_all()
    assert stats["files"] == 5  # notes.md, paper.pdf, report.docx, data.csv, empty.txt
    assert stats["units"] == 4  # CSV, md, pdf page, docx (empty.txt has no text)
    assert stats["history"] == 0 and stats["vault"] == 0
    s = sb.stats()
    assert s["documents"] == 4
    assert set(s["kinds"]) >= {"md", "pdf", "docx", "csv"}
    assert "4 indexed document" in sb.stats_text()

    hits = sb.search("mitochondria ATP")
    assert hits and hits[0]["title"] == "report.docx" and hits[0]["kind"] == "docx"
    assert "mitochondria" in hits[0]["snippet"].lower()
    text = sb.format_results("mitochondria ATP", hits)
    assert "Found 1 source" in text and "report.docx" in text and str(brain / "report.docx") in text

    hits = sb.search("chlorophyll sunlight")
    assert hits and hits[0]["kind"] == "pdf" and "#page=1" in hits[0]["path"]
    text = sb.format_results("chlorophyll sunlight", hits)
    assert "page 1" in text and "Chlorophyll" in text

    hits = sb.search("Asha Ravi")
    assert any(h["kind"] == "csv" for h in hits)
    assert "couldn't find anything about 'quantum gravity'" in sb.format_results("quantum gravity", sb.search("quantum gravity"))
    assert sb.search("the and of") == []  # only stop words

    # changed file is re-indexed
    (brain / "notes.md").write_text("# Biology\nNew unique phrase: xylem transports water.", encoding="utf-8")
    stats = sb.index_all()
    assert stats["units"] == 1
    assert sb.search("xylem") and not sb.search("glucose in plants")
    # deleted file is removed from the index
    (brain / "data.csv").unlink()
    stats = sb.index_all()
    assert stats["removed"] >= 1 and not sb.search("Asha Ravi")


def test_history_and_vault_indexing(brain, monkeypatch):
    fake_profiles = [SimpleNamespace(dir="Default", name="Main", email="me@example.test")]
    monkeypatch.setattr("vani.chrome_profiles.list_profiles", lambda: fake_profiles)
    monkeypatch.setattr("vani.history.History._load",
                        lambda self, profile_dir: [("https://college.test/dbms", "DBMS Results Portal", 4)])
    n = sb.index_history()
    assert n == 1
    hits = sb.search("DBMS results portal")
    assert hits and hits[0]["kind"] == "history" and hits[0]["source"] == "history:Default"
    assert "Chrome history" in sb.stats()["sources"]

    v = vault.Vault()
    v.remember("favourite database", "PostgreSQL")
    assert sb.index_vault() == 1
    hits = sb.search("PostgreSQL database")
    assert any(h["kind"] == "memory" and h["source"] == "vault" for h in hits)
    assert "PostgreSQL" in sb.format_results("PostgreSQL", hits)
    # re-indexing vault does not duplicate
    sb.index_vault()
    assert sum(1 for h in sb.search("PostgreSQL") if h["kind"] == "memory") == 1


def test_quick_brain_commands(brain, monkeypatch):
    monkeypatch.setattr(sb, "index_vault", lambda: 0)
    agent = SimpleNamespace(stop_event=threading.Event(), browser=Mock(), confirm=Mock(return_value=True))
    assert quick.parse("index my files") == ("brain", ("index", None))
    assert quick.parse("update my second brain") == ("brain", ("index", None))
    assert quick.parse("search my second brain for photosynthesis") == ("brain", ("search", "photosynthesis"))
    assert quick.parse("search my notes for photosynthesis") == ("brain", ("search", "photosynthesis"))
    assert quick.parse("find photosynthesis in my files") == ("brain", ("search", "photosynthesis"))
    assert quick.parse("what do my notes say about photosynthesis") == ("brain", ("search", "photosynthesis"))
    assert quick.parse("where did I read about photosynthesis") == ("brain", ("search", "photosynthesis"))
    assert quick.parse("second brain stats") == ("brain", ("stats", None))

    out = quick.run(quick.parse("index my files"), agent)
    assert out.startswith("Second brain updated:") and "4 document(s) changed" in out and "Chrome history entries" in out
    out = quick.run(quick.parse("search my second brain for chlorophyll"), agent)
    assert "Found" in out and "paper.pdf (page 1)" in out and "Chlorophyll" in out
    out = quick.run(quick.parse("second brain stats"), agent)
    assert "4 indexed document(s)" in out
    out = quick.run(quick.parse("where did I read about nothinghere"), agent)
    assert "couldn't find anything about 'nothinghere'" in out


def test_brain_index_survives_corrupt_or_missing_entries(brain):
    # first indexing with a corrupt/new PDF skipped; then fixed and reindexed
    bad = brain / "sub" / "paper.pdf"
    bad.write_bytes(b"%PDF-1.4\nnot a real pdf")
    stats = sb.index_all()
    assert stats["skipped"] >= 1 and any(h["kind"] != "pdf" for h in sb.search("photosynthesis"))
    make_pdf(bad, "Chlorophyll absorbs sunlight during photosynthesis.")
    stats = sb.index_all()
    assert any(h["kind"] == "pdf" for h in sb.search("chlorophyll sunlight"))
