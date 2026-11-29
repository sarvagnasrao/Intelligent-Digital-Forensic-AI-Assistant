"""Regression guard: bulk intake is enabled only with the safeguards in P02-02.

This file used to assert the deliberately disabled UI. Re-enabling intake made
those assertions stale; they are replaced here by the actual contract checks.
The detailed grouping/partial-result coverage lives in tests/test_bulk_intake.py
and tests/test_bulk_evidence_intake.py; this file only proves the old disabled
contract cannot silently return.
"""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QFileDialog, QLabel, QMessageBox, QPushButton

from app.ui.pages.evidence_page import RegisterEvidenceDialog, _RegisterEvidenceThread


def test_browse_folder_is_enabled_without_disabled_placeholder(qt_app):
    dialog = RegisterEvidenceDialog()
    folder = next(b for b in dialog.findChildren(QPushButton) if b.text() == "Browse folder")
    assert folder.isEnabled()
    assert "temporarily disabled" not in folder.toolTip().lower()
    assert not any(
        "temporarily disabled" in label.text().lower()
        for label in dialog.findChildren(QLabel)
    )
    dialog.deleteLater()


def test_single_file_picker_still_works_and_folder_picker_opens(qt_app, monkeypatch, tmp_path):
    dialog = RegisterEvidenceDialog()
    source = tmp_path / "sample.txt"
    source.write_text("synthetic")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *args: (str(source), ""))
    dialog._browse_file()
    assert dialog.source_paths == [str(source)]
    dialog._accept_if_valid()
    assert dialog.result() == QDialog.DialogCode.Accepted
    dialog.deleteLater()

    folder_dialog = RegisterEvidenceDialog()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    folder_dialog._browse_folder()
    assert str(source) in folder_dialog.source_paths
    folder_dialog.deleteLater()


def test_thread_delegates_a_batch_instead_of_rejecting_it(qt_app, monkeypatch):
    from app.db import session as db_session
    from app.ui.pages import evidence_page

    class Session:
        def get(self, *_args):
            return object()

        def rollback(self):
            pass

        def close(self):
            pass

    payload = {
        "requested": 2,
        "groups": 2,
        "registered_count": 1,
        "skipped_count": 1,
        "failed_count": 0,
        "items": [
            {"path": "one.txt", "status": "registered", "detail": "E001"},
            {"path": "two.txt", "status": "skipped", "detail": "Already registered"},
        ],
    }
    calls = []

    class Service:
        def __init__(self, _session):
            pass

        def register_evidence(self, **_kwargs):
            raise AssertionError("single-item path must not be used for a batch")

        def bulk_register(self, **kwargs):
            calls.append(kwargs)
            return payload

    monkeypatch.setattr(db_session, "get_session_factory", lambda: Session)
    monkeypatch.setattr(evidence_page, "EvidenceService", Service)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))

    thread = _RegisterEvidenceThread(
        1,
        {
            "source_paths": ["one.txt", "two.txt"],
            "source_path": "one.txt",
            "name": "Batch",
            "description": None,
            "copy_to_store": True,
            "reference_hash": "",
            "reference_algorithm": "sha256",
        },
        1,
    )
    emitted = []
    failures = []
    thread.registered.connect(emitted.append)
    thread.failed.connect(failures.append)
    thread.run()

    assert len(calls) == 1 and calls[0]["paths"] == ["one.txt", "two.txt"]
    assert emitted == [payload]
    assert failures == []
