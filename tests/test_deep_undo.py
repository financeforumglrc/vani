"""Undoable local file operations: move, copy, rename, delete, organize Downloads and quick commands."""
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vani import quick, undo


@pytest.fixture
def files(tmp_path, monkeypatch):
    dl = tmp_path / "Downloads"
    dl.mkdir()
    monkeypatch.setattr(undo, "UNDO_DIR", tmp_path / "undo")
    monkeypatch.setattr(undo, "MANIFEST", tmp_path / "undo" / "transactions.json")
    monkeypatch.setattr(undo, "downloads_dir", lambda: dl)
    return dl


def test_move_copy_rename_delete_and_undo(files):
    src = files / "a.txt"
    src.write_text("hello", encoding="utf-8")
    arch = files.parent / "Archive"
    # move
    out = undo.move("a.txt", str(arch))
    assert "Moved a.txt to" in out and not src.exists() and (arch / "a.txt").read_text() == "hello"
    # overwrite refused
    other = files / "b.txt"
    other.write_text("other", encoding="utf-8")
    assert "already exists" in undo.move(str(other), str(arch / "a.txt")) and other.exists()
    tx = undo.undo_last()
    assert tx["label"] == "Move a.txt" and src.read_text() == "hello" and not (arch / "a.txt").exists()
    assert undo.undo_last() is None
    # copy
    out = undo.copy("a.txt", "copy.txt")
    assert "Copied a.txt" in out and (files / "copy.txt").read_text() == "hello"
    undo.undo_last()
    assert src.exists() and not (files / "copy.txt").exists()
    # rename
    out = undo.rename("a.txt", "renamed.txt")
    assert "Renamed a.txt to renamed.txt" in out and not src.exists() and (files / "renamed.txt").exists()
    undo.undo_last()
    assert src.exists() and not (files / "renamed.txt").exists()
    # delete (backup)
    out = undo.delete("a.txt")
    assert "Deleted a.txt" in out and not src.exists()
    undo.undo_last()
    assert src.read_text() == "hello"
    # failures do not leave transactions
    assert undo.delete("missing.txt").startswith("FAILED")
    assert undo.rename("missing.txt", "x").startswith("FAILED")
    assert undo.undo_last() is None
    assert len(undo.list_transactions()) == 0


def test_undo_restores_overwritten_directory_and_multiple_transactions(files, tmp_path):
    d = files / "folder"
    d.mkdir()
    (d / "inner.txt").write_text("inner", encoding="utf-8")
    out = undo.copy("folder", str(tmp_path / "folder-copy"))
    assert "Copied folder" in out and (tmp_path / "folder-copy" / "inner.txt").exists()
    undo.undo_last()
    assert not (tmp_path / "folder-copy").exists()
    a = files / "a.txt"
    a.write_text("A", encoding="utf-8")
    undo.copy("a.txt", "a1.txt")
    undo.copy("a.txt", "a2.txt")
    assert len(undo.list_transactions()) == 2
    tx = undo.undo_last()
    assert tx["items"][0]["path"].endswith("a2.txt")
    assert (files / "a1.txt").exists() and not (files / "a2.txt").exists()
    undo.undo_last()
    assert not (files / "a1.txt").exists() and a.exists()


def test_organize_downloads_and_undo(files):
    names = ["report.pdf", "notes.docx", "photo.jpg", "archive.zip", "setup.exe", "song.mp3", "app.py", "data.xyz"]
    for n in names:
        (files / n).write_text(n, encoding="utf-8")
    (files / "PDFs").mkdir()
    (files / "PDFs" / "report.pdf").write_text("existing", encoding="utf-8")  # name collision handled
    out = undo.organize_downloads()
    assert out.startswith("Organized 8 file(s)") and "PDFs (1)" in out and "Documents (1)" in out
    assert (files / "PDFs" / "report (2).pdf").read_text() == "report.pdf"
    assert (files / "PDFs" / "report.pdf").read_text() == "existing"
    assert (files / "Images" / "photo.jpg").exists() and (files / "Other" / "data.xyz").exists()
    assert "already tidy" in undo.organize_downloads()
    tx = undo.undo_last()
    assert tx["label"] == "Organize Downloads" and len(tx["items"]) == 16
    for n in names:
        assert (files / n).exists() and (files / n).read_text() == n
    assert not (files / "Images" / "photo.jpg").exists() and not (files / "Other" / "data.xyz").exists()
    assert (files / "PDFs" / "report.pdf").read_text() == "existing"


def test_quick_file_commands(files, monkeypatch):
    monkeypatch.setattr(undo, "UNDO_DIR", files.parent / "undo")
    monkeypatch.setattr(undo, "MANIFEST", files.parent / "undo" / "transactions.json")
    agent = SimpleNamespace(stop_event=threading.Event(), confirm=Mock(return_value=True), browser=Mock())
    run = lambda text: quick.run(quick.parse(text), agent)
    (files / "a b.txt").write_text("space file", encoding="utf-8")
    assert quick.parse("organize my downloads") == ("files", ("organize", None, None))
    assert quick.parse("undo last file operation") == ("files", ("undo", None, None))
    assert quick.parse("rename file a b.txt to c d.txt") == ("files", ("rename", "a b.txt", "c d.txt"))
    assert quick.parse("move file a.txt to Archive") == ("files", ("move", "a.txt", "Archive"))
    assert quick.parse("copy file a.txt to b.txt") == ("files", ("copy", "a.txt", "b.txt"))
    assert quick.parse("delete file a.txt") == ("files", ("delete", "a.txt", None))
    assert run("rename file a b.txt to c d.txt").startswith("Renamed a b.txt to c d.txt.")
    assert (files / "c d.txt").exists()
    assert run("undo last file operation").startswith("Undid 'Rename a b.txt'")
    assert (files / "a b.txt").exists()
    assert run("delete file a b.txt").startswith("Deleted a b.txt")
    agent.confirm.assert_called()
    agent.confirm.return_value = False
    assert run("delete file a b.txt") == "Cancelled. Nothing was deleted."
    agent.confirm.return_value = True
    assert run("undo last file operation").startswith("Undid 'Delete a b.txt'")
    assert (files / "a b.txt").exists()
    assert run("undo last file operation") == "There is nothing to undo."
    assert run("organize my downloads").startswith("Organized 1 file(s)")
    out = run("undo last file operation")
    assert "Organize Downloads" in out and (files / "a b.txt").exists()
    assert run("move file missing.txt to Archive").startswith("FAILED: file not found")
