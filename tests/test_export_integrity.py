"""Exported records must be unambiguous, inert in a spreadsheet and audited."""
import csv
import json
from datetime import datetime
from types import SimpleNamespace

from sqlalchemy import select
from test_audit_transparency_ui import audit_event, custody_event
from test_case_management_actions import case_page  # noqa: F401 - fixture


def _dialogs(monkeypatch, target):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    messages: list[tuple[str, str]] = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(
            QMessageBox, kind, lambda *a, _kind=kind: messages.append((_kind, a[2]))
        )
    return messages


def _export_events(session, case_id):
    from app.audit.models import AuditEvent

    return session.scalars(select(AuditEvent).where(
        AuditEvent.case_id == case_id, AuditEvent.event_type == "export"
    )).all()


def _csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def test_history_export_states_utc_and_neutralises_formulas(qt_app, tmp_path, monkeypatch):
    from app.ui.pages.audit_page import AuditPage

    page = AuditPage()
    page.case_context = SimpleNamespace(case_id=1, case_id_str="case-1")
    event = audit_event("a", "=cmd|' /C calc'!A0")
    page._all_audit_events = [event]
    page._all_custody_events = [custody_event("@SUM(1)")]
    page._update_type_filter()
    page._apply_filters()
    for tab, column, when in ((0, "user", "timestamp"), (1, "performed_by", "timestamp")):
        page.tabs.setCurrentIndex(tab)
        target = tmp_path / f"{tab}.csv"
        _dialogs(monkeypatch, target)
        page._export_current()
        row = _csv_rows(target)[0]
        assert row[column].startswith("'")
        assert row[when] == "2026-01-01T00:00:00+00:00"
    page.close()


def test_history_export_is_audited(qt_app, case_factory, tmp_path, monkeypatch):
    from app.audit.service import AuditService
    from app.ui.pages.audit_page import AuditPage

    factory = case_factory()
    page = AuditPage(nav=SimpleNamespace(get_current_user=lambda: factory.user))
    page.case_context = SimpleNamespace(case_id=factory.case.id, case_id_str="CASE-1")
    page.audit_service = AuditService(factory.session)
    page._all_audit_events = [audit_event("a", "Alice")]
    page._all_custody_events = []
    page._update_type_filter()
    page._apply_filters()
    _dialogs(monkeypatch, tmp_path / "audit.json")
    page._export_current()
    events = _export_events(factory.session, factory.case.id)
    assert [(e.action, e.user_id) for e in events] == [("export_audit_trail", factory.user.id)]
    page.close()


def test_manifest_export_states_utc_neutralises_and_audits(
    qt_app, case_factory, tmp_path, monkeypatch
):
    from app.evidence.service import EvidenceService
    from app.ui.pages.evidence_page import EvidencePage

    factory = case_factory()
    evidence = factory.evidence()
    evidence.name = "=1+1.E01"
    factory.session.commit()
    page = EvidencePage()
    page.case_context = SimpleNamespace(case_id=factory.case.id, case_id_str="CASE-1")
    page.evidence_service = EvidenceService(factory.session)
    monkeypatch.setattr(page, "_require_writer", lambda: factory.user)
    target = tmp_path / "manifest.csv"
    _dialogs(monkeypatch, target)
    page._on_export_manifest()
    row = _csv_rows(target)[0]
    assert row["name"] == "'=1+1.E01"
    assert row["registered_at"].endswith("+00:00")
    events = _export_events(factory.session, factory.case.id)
    assert [e.action for e in events] == ["export_evidence_manifest"]
    page.close()


def test_case_export_with_evidence_succeeds_and_is_audited(case_page, tmp_path, monkeypatch):  # noqa: F811
    from app.evidence.models import Evidence, EvidenceHash, HashAlgorithm

    page, session, user, case = case_page
    evidence = Evidence(
        evidence_id="EVD-1", case_id=case.id, name="disk.E01", source_path="x",
        size_bytes=1, registered_by_id=user.id,
    )
    session.add(evidence)
    session.flush()
    for value, reference in (("aa", True), ("bb", False)):
        session.add(EvidenceHash(
            evidence_id=evidence.id, algorithm=HashAlgorithm.SHA256, hash_value=value,
            is_reference=reference, calculated_by_id=user.id,
        ))
    session.commit()
    target = tmp_path / "case.json"
    messages = _dialogs(monkeypatch, target)

    page._export_case(case)

    assert [kind for kind, _ in messages] == ["information"], messages
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["evidence"][0]["hashes"] == {"sha256": "aa"}
    assert payload["evidence"][0]["removed"] is False
    assert datetime.fromisoformat(payload["case"]["created_at"]).utcoffset() is not None
    assert [e.action for e in _export_events(session, case.id)] == ["export_case"]


def test_case_list_export_is_safe_zoned_and_audited(case_page, tmp_path, monkeypatch):  # noqa: F811
    page, session, _user, case = case_page
    case.title = "+HYPERLINK(1)"
    session.commit()
    page.refresh()
    page.table_view.selectRow(0)
    target = tmp_path / "cases.csv"
    _dialogs(monkeypatch, target)

    page._export_cases_selected()

    row = _csv_rows(target)[0]
    assert row["Title"] == "'+HYPERLINK(1)"
    assert "UTC+05:30" in row["Created"]
    assert [e.action for e in _export_events(session, case.id)] == ["export_case_list"]


def test_report_timestamps_carry_their_utc_offset(config_home):
    from app.reports.generator import ReportGenerator

    event = SimpleNamespace(
        timestamp=datetime(2026, 1, 1), event_type="export", action="export_case",
        result="success", target_type=None, target_id=None, user=None,
    )
    story = ReportGenerator()._build_audit_section([event])
    table = next(item for item in story if hasattr(item, "_cellvalues"))
    assert table._cellvalues[1][0].getPlainText() == "2026-01-01 05:30 UTC+05:30"


def test_case_list_export_without_selection_exports_the_visible_list(
    case_page, tmp_path, monkeypatch  # noqa: F811
):
    page, session, _user, case = case_page
    page.refresh()
    page.table_view.clearSelection()
    target = tmp_path / "all.csv"
    messages = _dialogs(monkeypatch, target)

    page._export_cases_selected()

    assert [kind for kind, _ in messages] == ["information"], messages
    assert "1 case " in messages[0][1]
    assert [r["Case ID"] for r in _csv_rows(target)] == [case.case_id]
