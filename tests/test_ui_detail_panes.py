"""What the details panes print has to match what the tables show."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

# Stored values are UTC; the demo zone is IST (UTC+05:30).
WHEN = datetime(2026, 1, 1, 20, 0, 5)
SHOWN = "Timestamp: 2026-01-02 01:30:05 UTC+05:30 (2026-01-01 20:00:05 UTC)"

AUDIT = SimpleNamespace(
    event_id="AUD-1", timestamp=WHEN, event_type="finding", action="create",
    result="success", target_type=None, target_id=None, user=None,
    ip_address=None, request_id=None, details_json=None, error_message=None,
)
CUSTODY = SimpleNamespace(
    id=1, performed_at=WHEN, evidence=None, event_type="registered",
    performed_by=None, description="Registered", source_location=None,
    destination_location=None, tool_used=None, metadata_json=None,
)


def case_audit():
    from app.ui.pages.audit_page import AuditDetailPane

    pane = AuditDetailPane()
    pane.set_audit_event(AUDIT)
    return pane


def case_custody():
    from app.ui.pages.audit_page import AuditDetailPane

    pane = AuditDetailPane()
    pane.set_custody_event(CUSTODY)
    return pane


def global_audit():
    from app.ui.pages.global_audit_page import AuditDetailPane

    pane = AuditDetailPane()
    pane.set_event(AUDIT)
    return pane


@pytest.mark.parametrize("build", [case_audit, case_custody, global_audit])
def test_detail_pane_shows_local_time_and_labels_both_zones(qt_app, build):
    assert SHOWN in build().detail_text.toPlainText().splitlines()


def test_missing_hash_gives_the_text_the_whole_row(qt_app):
    from app.ui.pages.artifacts_search_page import ArtifactDetailPane

    artifact = SimpleNamespace(
        artifact_id="ART-1", artifact_type="file", name="$FAT1", evidence=None,
        source_size=0, index_status="not_indexed", created_time=None,
        source_path="/$FAT1", content_hash=None, metadata_json="{}", content_text="",
    )
    pane = ArtifactDetailPane()
    pane.set_artifact(artifact)
    assert pane.copy_hash_button.isHidden()

    artifact.content_hash = "ab" * 32
    pane.set_artifact(artifact)
    assert not pane.copy_hash_button.isHidden()
