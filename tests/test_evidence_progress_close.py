"""An export cannot be stopped, so its progress dialog offers no Cancel."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from PySide6.QtWidgets import QPushButton

from app.ui.pages import evidence_page


def test_export_offers_no_cancel_and_finishes_cleanly(qt_app, monkeypatch):
    page = evidence_page.EvidencePage(nav=None)
    page._single_selection = lambda: SimpleNamespace(id=1)
    page._require_writer = lambda: SimpleNamespace(id=1)
    page._track = lambda thread: None
    monkeypatch.setattr(evidence_page, "_ExportThread", MagicMock())
    monkeypatch.setattr(evidence_page.QFileDialog, "getExistingDirectory",
                        lambda *args: "out")

    page._on_export()

    assert page._progress.findChildren(QPushButton) == []
    page._close_progress()
    assert page._progress is None
