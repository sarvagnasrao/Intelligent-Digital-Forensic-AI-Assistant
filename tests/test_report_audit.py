"""Producing a report and handing out a copy both belong in the case history."""
from types import SimpleNamespace

from sqlalchemy import select


def _events(session, case_id, action):
    from app.audit.models import AuditEvent

    return session.scalars(select(AuditEvent).where(
        AuditEvent.case_id == case_id, AuditEvent.action == action
    )).all()


def test_generating_and_exporting_a_report_are_audited(
    qt_app, case_factory, tmp_path, monkeypatch
):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from app.reports.service import ReportService
    from app.ui.pages.reports_page import ReportsPage

    factory = case_factory()
    session, case_id, user = factory.session, factory.case.id, factory.user
    service = ReportService(session)
    report = service.generate_report(case_id=case_id, title="Audit me", generated_by=user)

    events = _events(session, case_id, "generate")
    assert [(e.event_type, e.user_id) for e in events] == [("report", user.id)]
    assert report.report_id in events[0].details_json

    page = ReportsPage(nav=SimpleNamespace(get_current_user=lambda: user))
    page.case_context = SimpleNamespace(case_id=case_id, case_id_str="CASE-1")
    page.report_service = service
    monkeypatch.setattr(page, "_selected_report", lambda: report)
    target = tmp_path / "copy.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    page._on_export()

    assert target.exists()
    assert [e.user_id for e in _events(session, case_id, "export_report")] == [user.id]
    page.close()
