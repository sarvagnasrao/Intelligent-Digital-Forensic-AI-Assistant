"""Rows loaded into a table already on screen must still be readable."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHeaderView

from app.findings.models import FindingOrigin, FindingStatus
from app.reports.models import ReportStatus

CONTEXT = SimpleNamespace(case_id=1, case_id_str="C-1")
LONG = "a rather long investigator supplied value "
WHEN = datetime(2026, 1, 1, 10, 30)


def findings():
    from app.ui.pages.findings_page import FindingsPage

    page = FindingsPage()
    service = Mock()
    service.list_findings.return_value = [SimpleNamespace(
        finding_id="F001", title="Payment instructions found on the seized drive",
        status=FindingStatus.VERIFIED, origin=FindingOrigin.INVESTIGATOR,
        created_by=SimpleNamespace(full_name="Administrator Account"),
        created_at=WHEN, verified_at=WHEN,
    )]
    service.get_finding_by_finding_id.return_value = None  # the page opens the first row; detail is not under test
    page.case_context, page.finding_service = CONTEXT, service
    return page, page.table_view, page.refresh


def reports():
    from app.ui.pages.reports_page import ReportsPage

    page = ReportsPage()
    service = Mock()
    service.list_reports.return_value = [SimpleNamespace(
        report_id="RPT-0001-0123456789", title="Forensic Examination Report",
        template_name="Court report", template=None, parameters_json=None,
        status=ReportStatus.COMPLETED, generated_at=WHEN, file_size_bytes=27_000,
        included_sections_json=None,
        error_message=None,
    )]
    page.case_context, page.report_service = CONTEXT, service
    return page, page.table_view, page.refresh


def artifacts():
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    page = ArtifactsSearchPage()
    service = Mock()
    service.list_case_artifacts.return_value = [{"artifact": SimpleNamespace(
        id=1, artifact_id="ART-0001-0038", artifact_type="file",
        name="quarterly_transfer_ledger.xlsx", source_size=4600, index_status="not_indexed",
        evidence=SimpleNamespace(evidence_id="E001", name="Aurora synthetic image"),
        evidence_id=1, source_path="/a", content_hash=None, created_time=WHEN,
        content_text="x", metadata_json=None,
    ), "source": "case listing", "snippet": LONG * 20}]
    service.artifact_identifiers.return_value = []
    page.case_context, page.search_service = CONTEXT, service
    return page, page.table_view, page._load_case_artifacts


def audit():
    from app.ui.pages.audit_page import AuditPage

    page = AuditPage()
    service = Mock()
    service.get_case_audit_events.return_value = [SimpleNamespace(
        event_id="a", timestamp=WHEN, event_type="finding", action="invalidate_review",
        result="success", user=SimpleNamespace(username="investigator.account"),
        target_type="finding", target_id=2, details_json='{"reason": "' + LONG * 20 + '"}',
        error_message=None, ip_address=None, request_id=None,
    )]
    service.get_case_custody_events.return_value = []
    page.case_context, page.audit_service = CONTEXT, service
    return page, page.audit_table, page.refresh


@pytest.mark.parametrize("build", [findings, reports, artifacts, audit])
def test_columns_are_readable_after_rows_arrive(qt_app, build):
    page, table, load = build()
    page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.resize(1106, 650)
    page.show()
    qt_app.processEvents()

    load()
    qt_app.processEvents()

    assert table.model().rowCount() == 1
    header = table.horizontalHeader()
    for column in range(table.model().columnCount()):
        if table.isColumnHidden(column):
            continue
        if header.sectionResizeMode(column) == QHeaderView.ResizeMode.Stretch:
            continue  # shares the leftover width; its text is on hover
        # The Files list caps names lower so the excerpt keeps its room.
        cap = 220 if build is artifacts else 320
        needed = min(table.sizeHintForColumn(column), cap)
        title = table.model().headerData(column, Qt.Orientation.Horizontal)
        assert header.sectionSize(column) >= needed, title
        # Very long text is capped so that one column cannot push the rest away.
        assert header.sectionSize(column) <= 700, title
    page.close()
