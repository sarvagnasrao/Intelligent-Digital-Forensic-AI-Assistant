"""The preview and the viewer must mark the searched value, and only that."""
from __future__ import annotations

from types import SimpleNamespace

PHONE = "+1-202-555-0147"
TEXT = f"first line\r\nsecond line 2026-10-28\r\ncall {PHONE} today\r\n"


def _artifact():
    return SimpleNamespace(
        artifact_id="ART-1", artifact_type="file", name="calls.log", evidence=None,
        source_size=1, index_status="not_indexed", created_time=None,
        source_path="/calls.log", source_offset=None, content_hash=None,
        metadata_json="{}", content_text=TEXT, extension=".log",
    )


def _marked(view):
    return [selection.cursor.selectedText() for selection in view.extraSelections()]


def test_preview_marks_the_whole_identifier_in_windows_text(qt_app):
    from app.ui.pages.artifacts_search_page import ArtifactDetailPane

    pane = ArtifactDetailPane()
    pane.set_artifact(_artifact(), PHONE)

    assert _marked(pane.content_text) == [PHONE.lstrip("+")]


def test_viewer_marks_the_whole_identifier(qt_app):
    from app.ui.pages.artifacts_search_page import ArtifactDocumentDialog

    dialog = ArtifactDocumentDialog(_artifact(), PHONE)

    assert _marked(dialog.text_view) == [PHONE]


def test_viewer_opens_maximized(qt_app, monkeypatch):
    # Only QT_QPA_PLATFORM=windows can fail this; offscreen does not reproduce it.
    from PySide6.QtCore import QTimer

    from app.ui.pages.artifacts_search_page import ArtifactDetailPane, ArtifactDocumentDialog

    seen = []

    def run(dialog):
        def look():
            seen.append((dialog.size(), dialog.screen().availableGeometry().size()))
            dialog.accept()

        QTimer.singleShot(200, look)
        return real(dialog)

    real = ArtifactDocumentDialog.exec
    monkeypatch.setattr(ArtifactDocumentDialog, "exec", run)
    pane = ArtifactDetailPane()
    pane.set_artifact(_artifact())
    pane.expand_button.click()

    (size, screen), = seen
    assert size.width() >= screen.width() - 20
