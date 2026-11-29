"""P02-02: re-enabled bulk/folder intake UI, with safeguards.

These tests exercise the dialog and the registration thread with synthetic
paths and stub services. No real case data, worker or modal dialog is used;
QT_QPA_PLATFORM=offscreen is supplied by tests/conftest.py.
"""
from __future__ import annotations

import pytest


@pytest.fixture
def dialog(qt_app):
    from app.ui.pages.evidence_page import RegisterEvidenceDialog

    widget = RegisterEvidenceDialog()
    yield widget
    widget.deleteLater()


def _files(tmp_path):
    first = tmp_path / "disk.001"
    second = tmp_path / "disk.002"
    other = tmp_path / "note.txt"
    for path in (first, second, other):
        path.write_bytes(b"synthetic")
    return first, second, other


def test_browse_folder_keeps_unrelated_files_separate(dialog, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    folder = tmp_path / "case folder"
    folder.mkdir()
    (folder / "a.txt").write_text("a")
    sub = folder / "sub"
    sub.mkdir()
    (sub / "b.txt").write_text("b")
    (folder / "disk.001").write_bytes(b"one")
    (folder / "disk.002").write_bytes(b"two")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))

    dialog._browse_folder()

    assert sorted(dialog.source_paths) == sorted([
        str(folder / "a.txt"),
        str(sub / "b.txt"),
        str(folder / "disk.001"),
    ]), "segments collapse to one item; unrelated files stay separate"


def test_browse_folder_with_no_selection_changes_nothing(dialog, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    dialog._browse_folder()
    assert dialog.source_paths == []


def test_set_paths_groups_segments_and_reports_duplicate_selections(dialog, tmp_path):
    first, second, other = _files(tmp_path)

    dialog._set_paths([str(second), str(first), str(second), str(other)])

    assert dialog.source_paths == [str(first), str(other)]
    assert "2 items selected" in dialog.path_edit.text()
    assert len(dialog.intake_issues) == 1
    assert "Duplicate" in dialog.intake_issues[0]["reason"]
    assert "excluded" in dialog.detected_type_label.text()


def test_single_segment_selection_names_the_image(dialog, tmp_path):
    first, _second, _other = _files(tmp_path)

    dialog._set_paths([str(first)])

    assert dialog.source_paths == [str(first)]
    assert dialog.name_edit.text() == "disk"
    assert "disk image" in dialog.detected_type_label.text().lower()
    assert dialog.intake_issues == []


def test_known_hash_is_rejected_for_multiple_items(dialog, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox

    first, _second, other = _files(tmp_path)
    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: warnings.append(args[2]))
    dialog._set_paths([str(first), str(other)])
    dialog.reference_hash.setText("a" * 64)

    dialog._accept_if_valid()

    assert dialog.result() != QDialog.DialogCode.Accepted
    assert any("multiple items" in text for text in warnings)


def test_single_item_keeps_its_known_hash_path(dialog, tmp_path):
    from PySide6.QtWidgets import QDialog

    source = tmp_path / "single.txt"
    source.write_bytes(b"single")
    dialog._set_paths([str(source)])
    dialog.name_edit.setText("Single")
    dialog.reference_hash.setText("a" * 64)

    dialog._accept_if_valid()

    assert dialog.result() == QDialog.DialogCode.Accepted
    data = dialog.get_data()
    assert data["source_paths"] == [str(source)]
    assert data["reference_hash"] == "a" * 64


class _Session:
    def __init__(self):
        self.commits = 0
        self.rollbacks = 0

    def get(self, *_args):
        return object()

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


def _data(paths, **overrides):
    data = {
        "source_paths": paths,
        "source_path": paths[0],
        "name": "ignored",
        "description": None,
        "copy_to_store": True,
        "reference_hash": "",
        "reference_algorithm": "sha256",
    }
    data.update(overrides)
    return data


def test_thread_emits_explicit_partial_results(qt_app, monkeypatch):
    from app.db import session as db_session
    from app.ui.pages import evidence_page

    session = _Session()
    payload = {
        "requested": 2, "groups": 2,
        "registered_count": 1, "skipped_count": 1, "failed_count": 0,
        "items": [
            {"path": "a.txt", "status": "registered", "detail": "E001"},
            {"path": "b.txt", "status": "skipped", "detail": "Already registered as E001"},
        ],
    }
    services = []

    class Service:
        def __init__(self, _session):
            services.append(self)

        def bulk_register(self, **kwargs):
            self.kwargs = kwargs
            return payload

        def register_evidence(self, **_kwargs):
            raise AssertionError("bulk intake used the single-item path")

    monkeypatch.setattr(db_session, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(evidence_page, "EvidenceService", Service)

    thread = evidence_page._RegisterEvidenceThread(7, _data(["a.txt", "b.txt"]), 2)
    emitted, failures = [], []
    thread.registered.connect(emitted.append)
    thread.failed.connect(failures.append)
    thread.run()

    assert failures == []
    assert emitted == [payload]
    assert session.commits == 0, "the service commits each item itself"
    assert services[0].kwargs["case_id"] == 7
    assert services[0].kwargs["paths"] == ["a.txt", "b.txt"]
    assert services[0].kwargs["copy_to_store"] is True


def test_thread_keeps_single_item_hashing_and_commit(qt_app, monkeypatch):
    from app.db import session as db_session
    from app.evidence.models import HashAlgorithm
    from app.ui.pages import evidence_page

    session = _Session()
    calls = []

    class Item:
        evidence_id = "E001"

    class Service:
        def __init__(self, _session):
            pass

        def register_evidence(self, **kwargs):
            calls.append(kwargs)
            return Item()

        def bulk_register(self, **_kwargs):
            raise AssertionError("single intake used the bulk path")

    monkeypatch.setattr(db_session, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(evidence_page, "EvidenceService", Service)

    data = _data(["a.txt"], name="Single", reference_hash="b" * 64)
    thread = evidence_page._RegisterEvidenceThread(7, data, 2)
    emitted, failures = [], []
    thread.registered.connect(emitted.append)
    thread.failed.connect(failures.append)
    thread.run()

    assert failures == []
    assert emitted == [[("a.txt", "E001", "")]]
    assert session.commits == 1
    assert calls[0]["name"] == "Single"
    assert calls[0]["reference_hashes"] == {HashAlgorithm.SHA256: "b" * 64}
    assert "reference_hash" not in calls[0]


def test_thread_refuses_a_known_hash_for_multiple_items(qt_app, monkeypatch):
    from app.db import session as db_session
    from app.ui.pages import evidence_page

    session = _Session()

    class Service:
        def __init__(self, _session):
            pass

        def register_evidence(self, **_kwargs):
            raise AssertionError("bulk intake reached registration")

        def bulk_register(self, **_kwargs):
            raise AssertionError("bulk intake accepted a shared known hash")

    monkeypatch.setattr(db_session, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(evidence_page, "EvidenceService", Service)

    data = _data(["a.txt", "b.txt"], reference_hash="a" * 64)
    thread = evidence_page._RegisterEvidenceThread(7, data, 2)
    failures = []
    thread.failed.connect(failures.append)
    thread.run()

    assert session.commits == 0
    assert len(failures) == 1 and "multiple items" in failures[0]


def test_thread_surfaces_bulk_service_failure(qt_app, monkeypatch):
    from app.db import session as db_session
    from app.ui.pages import evidence_page

    session = _Session()

    class Service:
        def __init__(self, _session):
            pass

        def bulk_register(self, **_kwargs):
            raise OSError("case store unavailable")

    monkeypatch.setattr(db_session, "get_session_factory", lambda: lambda: session)
    monkeypatch.setattr(evidence_page, "EvidenceService", Service)

    thread = evidence_page._RegisterEvidenceThread(7, _data(["a.txt", "b.txt"]), 2)
    failures = []
    thread.failed.connect(failures.append)
    thread.run()

    assert session.commits == 0
    assert len(failures) == 1 and "case store unavailable" in failures[0]


def test_registration_dialog_displays_partial_results(qt_app, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from app.ui.pages import evidence_page

    page = evidence_page.EvidencePage()
    captured = []
    monkeypatch.setattr(
        QMessageBox, "warning",
        staticmethod(lambda *_args, **_kwargs: captured.append(_args[2])),
    )
    monkeypatch.setattr(
        QMessageBox, "information",
        staticmethod(lambda *_args, **_kwargs: captured.append(_args[2])),
    )

    page._registration_complete({
        "registered_count": 1, "skipped_count": 1, "failed_count": 1,
        "items": [
            {"path": "a.txt", "status": "registered", "detail": "E001 (registered)"},
            {"path": "b.txt", "status": "skipped", "detail": "Already registered as E001"},
            {"path": "c.txt", "status": "failed", "detail": "copy failed"},
        ],
    })

    assert captured
    assert "1 registered, 1 skipped, 1 failed" in captured[0]
    assert "a.txt: registered" in captured[0]
    assert "b.txt: skipped" in captured[0]
    assert "c.txt: FAILED" in captured[0]
    page.deleteLater()
