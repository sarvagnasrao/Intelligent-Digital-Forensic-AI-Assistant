"""Closing a cancelable progress dialog must not crash the completion handler."""
from __future__ import annotations

from app.ui.pages.evidence_page import EvidencePage


def test_close_a_cancelable_progress_dialog(qt_app):
    page = EvidencePage(nav=None)
    page._open_progress("Exporting Evidence", "Copying", cancelable=True)

    page._close_progress()

    assert page._progress is None
