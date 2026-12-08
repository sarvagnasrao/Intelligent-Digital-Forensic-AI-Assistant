"""Visual state regressions that affect investigation workflows."""
from __future__ import annotations


def test_artifact_actions_only_appear_with_a_selected_record(qt_app):
    from app.artifacts.models import Artifact, ArtifactType, IndexStatus
    from app.ui.pages.artifacts_search_page import ArtifactDetailPane

    pane = ArtifactDetailPane()
    assert pane.delete_button.isHidden()
    assert pane.expand_button.isHidden()
    artifact = Artifact(
        artifact_id="ART-TEST", name="notes.txt", artifact_type=ArtifactType.DOCUMENT,
        source_path="/notes.txt", content_text="Investigation notes",
        index_status=IndexStatus.NOT_INDEXED,
    )
    pane.set_artifact(artifact)
    assert not pane.delete_button.isHidden()
    assert pane.delete_button.isEnabled()
    assert pane.content_text.toPlainText() == "Investigation notes"
    pane.set_artifact(None)
    assert pane.delete_button.isHidden()
    assert pane.content_text.toPlainText() == ""
    pane.deleteLater()
