"""P10-01 - targeted GUI regressions with synthetic evidence only.

Covers the confirmed artifact-deletion crash, read-only viewing without writes,
visible refresh failures, and the diagnostics thread lifecycle. No real case,
worker, Qdrant or Ollama instance is touched.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox, QWidget

from app.auth.models import UserRole
from app.ui import qt_threads
from app.ui.base import CaseContext
from app.ui.pages.artifacts_search_page import ArtifactsSearchPage
from app.ui.pages.tools_page import DiagnosticWorker, ToolsPage


def _artifact(artifact_id: str = "ART-P10-01"):
    from app.artifacts.models import Artifact, ArtifactType, IndexStatus

    return Artifact(
        artifact_id=artifact_id,
        name="synthetic-notes.txt",
        artifact_type=ArtifactType.DOCUMENT,
        source_path="/synthetic/synthetic-notes.txt",
        content_text="Synthetic investigation notes for P10-01.",
        index_status=IndexStatus.NOT_INDEXED,
    )


def _context() -> CaseContext:
    return CaseContext(1, "CASE-P10-01", "Synthetic case", "open", "normal", "Tester")


def _user(role=UserRole.INVESTIGATOR, active=True):
    return SimpleNamespace(id=7, role=role, is_active=active)


class _Shell(QWidget):
    """Minimal case-shell stand-in that exposes the signed-in user."""

    def __init__(self, user):
        super().__init__()
        self._user = user

    def get_current_user(self):
        return self._user


class _SearchService:
    def __init__(self, user, evidence_error=None, artifact_error=None):
        self.user = user
        self.session = SimpleNamespace(
            commit=lambda: None,
            expire_all=lambda: None,
            rollback=lambda: None,
        )
        self.deleted = []
        self.evidence_error = evidence_error
        self.artifact_error = artifact_error

    def list_case_evidence(self, case_id):
        if self.evidence_error:
            raise RuntimeError(self.evidence_error)
        return []

    def list_case_artifacts(self, case_id, *args, **kwargs):
        if self.artifact_error:
            raise RuntimeError(self.artifact_error)
        return []

    def delete_artifact(self, case_id, artifact_db_id, deleted_by):
        self.deleted.append((case_id, artifact_db_id, deleted_by))
        return True


def _running(thread) -> bool:
    try:
        return thread.isRunning()
    except RuntimeError:
        # The QThread may already have been deleteLater'd after finishing.
        return False


def _pump(qt_app, predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qt_app.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    return bool(predicate())


# --------------------------------------------------------------- deletion


def test_confirmed_synthetic_deletion_uses_shell_user_without_nav(qt_app, monkeypatch):
    """The crash site dereferenced ``self.nav``, which this page never has."""
    user = _user()
    shell = _Shell(user)
    page = ArtifactsSearchPage(parent=shell)
    service = _SearchService(user)
    questions, warnings, criticals = [], [], []
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.question",
        lambda *args, **kwargs: questions.append(args) or QMessageBox.StandardButton.Yes,
    )
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.critical",
        lambda *args, **kwargs: criticals.append(args),
    )
    try:
        page.set_search_service(service)
        page.set_case_context(_context())
        artifact = _artifact()
        page.detail_pane.set_artifact(artifact)
        page._apply_delete_permission()

        page._on_delete_artifact()

        assert len(questions) == 1
        assert warnings == []
        assert criticals == []
        assert service.deleted == [(1, artifact.id, user)]
    finally:
        page.shutdown()
        page.close()


def test_deletion_without_authenticated_user_is_refused_not_a_crash(qt_app, monkeypatch):
    page = ArtifactsSearchPage()  # no nav, no shell ancestor
    service = _SearchService(None)
    warnings = []
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    try:
        page.set_search_service(service)
        page.set_case_context(_context())
        page.detail_pane.set_artifact(_artifact())

        page._on_delete_artifact()

        assert service.deleted == []
        assert len(warnings) == 1
        assert "write access" in warnings[0][-1]
    finally:
        page.shutdown()
        page.close()


def test_read_only_user_can_view_but_cannot_write_synthetic_artifact(qt_app, monkeypatch):
    user = _user(role=UserRole.READ_ONLY)
    shell = _Shell(user)
    page = ArtifactsSearchPage(parent=shell)
    service = _SearchService(user)
    warnings = []
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    try:
        page.set_search_service(service)
        page.set_case_context(_context())
        page.detail_pane.set_artifact(_artifact())
        page._apply_delete_permission()

        # Reading the artifact works and performs no write.
        assert page.detail_pane.content_text.toPlainText() == (
            "Synthetic investigation notes for P10-01."
        )
        assert service.deleted == []
        assert not page.detail_pane.delete_button.isEnabled()
        assert "write access" in page.detail_pane.delete_button.toolTip()

        page._on_delete_artifact()

        assert len(warnings) == 1
        assert service.deleted == []
    finally:
        page.shutdown()
        page.close()


# --------------------------------------------------------------- refresh


def test_evidence_filter_refresh_error_is_visible_and_recoverable(qt_app):
    page = ArtifactsSearchPage()
    try:
        page.set_search_service(_SearchService(None, evidence_error="synthetic refresh failure"))
        page.set_case_context(_context())

        page._refresh_evidence_filter()

        assert not page.evidence_refresh_error.isHidden()
        assert "synthetic refresh failure" in page.evidence_refresh_error.text()
        assert page.evidence_filter.count() == 1  # only "All evidence", no fake entry

        page.set_search_service(_SearchService(None))
        page._refresh_evidence_filter()

        assert page.evidence_refresh_error.isHidden()
        assert page.evidence_filter.itemText(0) == "All evidence"
    finally:
        page.shutdown()
        page.close()


def test_artifact_list_refresh_error_is_visible(qt_app, monkeypatch):
    page = ArtifactsSearchPage()
    errors = []
    monkeypatch.setattr(
        "app.ui.pages.artifacts_search_page.QMessageBox.critical",
        lambda *args, **kwargs: errors.append(args[-1]),
    )
    try:
        page.set_search_service(_SearchService(None, artifact_error="synthetic list failure"))
        page.set_case_context(_context())
        errors.clear()  # set_case_context already attempted one load

        page._load_case_artifacts()

        assert "synthetic list failure" in page.result_summary.text()
        assert errors == ["synthetic list failure"]
    finally:
        page.shutdown()
        page.close()


def test_tools_refresh_errors_are_visible_with_retry_hint(config_home, qt_app, monkeypatch):
    import app.ui.pages.tools_page as tools_module

    def broken_config():
        raise RuntimeError("synthetic config failure")

    monkeypatch.setattr(tools_module, "get_config", broken_config)
    page = ToolsPage()
    try:
        assert "Refresh Stats" in page.cache_size_label.text()
        assert "Refresh Logs" in page.logs_text.toPlainText()
        assert "Refresh System Info" in page.sysinfo_text.toPlainText()
        assert "synthetic config failure" in page.status_bar.text()
    finally:
        page.close()


# ------------------------------------------------------------- diagnostics


def _fast_checks(monkeypatch):
    for name in dir(DiagnosticWorker):
        if name.startswith("_check_"):
            monkeypatch.setattr(
                DiagnosticWorker, name, lambda self, _n=name: (True, f"synthetic {_n}")
            )


class _Cancellable(QThread):
    def __init__(self):
        super().__init__()
        self.stopped = threading.Event()

    def run(self):
        while not self.stopped.wait(0.01):
            pass

    def request_stop(self):
        self.stopped.set()


def test_registry_calls_request_stop_before_waiting():
    thread = qt_threads.track(_Cancellable())
    thread.start()
    try:
        assert qt_threads.stop(thread, wait_ms=3000) is True
        assert thread.stopped.is_set()
        assert not thread.isRunning()
        assert thread not in qt_threads.alive()
    finally:
        if thread.isRunning():
            thread.request_stop()
            thread.wait(3000)


def test_diagnostics_thread_is_tracked_cancellable_and_shuts_down_cleanly(
    config_home, qt_app, monkeypatch
):
    _fast_checks(monkeypatch)
    started = threading.Event()

    def blocked_check(self):
        started.set()
        while not self._cancel.wait(0.01):
            pass
        return True, "synthetic blocked check"

    monkeypatch.setattr(DiagnosticWorker, "_check_database", blocked_check)
    page = ToolsPage()
    try:
        page.run_diagnostics()
        assert started.wait(3), "diagnostics never reached the synthetic check"
        thread = page._thread
        assert thread in qt_threads.alive()
        assert page.cancel_diagnostics_btn.isEnabled()
        assert not page.diagnostics_btn.isEnabled()

        page.shutdown()

        assert _pump(qt_app, lambda: page.status_label.text() == "Diagnostics cancelled")
        assert page.diagnostics_btn.isEnabled()
        assert not page.cancel_diagnostics_btn.isEnabled()
        assert not _running(thread)
        assert thread not in qt_threads.alive()
        qt_app.processEvents()
        assert page.diag_model.rowCount() == 1  # partial result, not "complete"

        # Idempotent: a second shutdown during close must be harmless.
        page.shutdown()
        assert not qt_threads.stop_all(wait_ms=100)
    finally:
        page.shutdown()
        page.close()


def test_diagnostics_cancel_button_stops_a_running_check(config_home, qt_app, monkeypatch):
    _fast_checks(monkeypatch)
    started = threading.Event()

    def blocked_check(self):
        started.set()
        while not self._cancel.wait(0.01):
            pass
        return True, "synthetic blocked check"

    monkeypatch.setattr(DiagnosticWorker, "_check_database", blocked_check)
    page = ToolsPage()
    try:
        page.run_diagnostics()
        assert started.wait(3)
        thread = page._thread

        page.cancel_diagnostics()

        assert _pump(qt_app, lambda: page.status_label.text() == "Diagnostics cancelled")
        assert _pump(qt_app, lambda: not _running(thread))
        assert page.diagnostics_btn.isEnabled()
        assert not page.cancel_diagnostics_btn.isEnabled()
        assert page._thread is None
    finally:
        page.shutdown()
        page.close()


@pytest.mark.parametrize("missing", [None, "thread", "worker"])
def test_tools_shutdown_is_idempotent_with_partial_state(
    config_home, qt_app, monkeypatch, missing
):
    page = ToolsPage()
    try:
        if missing == "thread":
            page._thread = None
        elif missing == "worker":
            page._worker = None
        page.shutdown()
        page.shutdown()
        assert page.diagnostics_btn.isEnabled()
        assert not page.cancel_diagnostics_btn.isEnabled()
    finally:
        page.close()
