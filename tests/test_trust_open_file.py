"""Evidence must never be executed by being opened."""
from __future__ import annotations

import subprocess
from types import SimpleNamespace

import pytest


@pytest.fixture
def opened(qt_app, monkeypatch):
    from app.ui.pages.evidence_page import EvidencePage

    page = EvidencePage()
    calls: list[str] = []
    monkeypatch.setattr(page, "_open_folder", lambda path: calls.append("folder"))
    monkeypatch.setattr(page, "_open_path", lambda path: calls.append("file"))
    yield page, calls
    page.deleteLater()


def open_both_ways(page, monkeypatch, path):
    evidence = SimpleNamespace(stored_path=str(path), source_path=str(path),
                               mime_type="text/plain")
    monkeypatch.setattr(page, "_single_selection", lambda: evidence)
    page._on_open_file()
    page._on_detail_action(f"open_file:{path}", 1)


@pytest.mark.parametrize(
    "name", ["run.bat", "run.ps1", "page.html", "report.pdf.exe", "logo.svg", "noext"]
)
def test_anything_that_could_run_opens_the_folder(opened, monkeypatch, tmp_path, name):
    page, calls = opened
    path = tmp_path / name
    path.write_bytes(b"x")

    open_both_ways(page, monkeypatch, path)

    assert calls == ["folder", "folder"]


@pytest.mark.parametrize("name", ["NOTES.TXT", "photo.png", "scan.pdf", "sys.log"])
def test_passive_files_open(opened, monkeypatch, tmp_path, name):
    page, calls = opened
    path = tmp_path / name
    path.write_bytes(b"x")

    open_both_ways(page, monkeypatch, path)

    assert calls == ["file", "file"]


def test_word_opens_evidence_with_macros_disabled(monkeypatch):
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    commands: list[list[str]] = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kwargs: commands.append(args))

    assert ArtifactsSearchPage._open_in_word("C:/x/evil.doc", "term")

    script = commands[0][-1]
    assert "$word.AutomationSecurity = 3" in script
    assert script.index("$word.AutomationSecurity = 3") < script.index("Documents.Open")
