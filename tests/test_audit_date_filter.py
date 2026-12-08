"""Audit date filters use the local date shown on screen, not the stored UTC date."""
from datetime import datetime
from types import SimpleNamespace

from PySide6.QtCore import QDate

from app.ui.pages.audit_page import AuditPage
from app.ui.pages.global_audit_page import GlobalAuditPage
from app.util import time as app_time


def _event(event_id, utc):
    return SimpleNamespace(
        event_id=event_id, timestamp=utc, event_type="auth", action="login", result="success",
        user=SimpleNamespace(username="alice"), target_type=None, target_id=None,
        details_json=None, error_message=None, ip_address=None, request_id=None,
    )


# In IST: 10 March 01:30 (stored as the 9th) and 11 March 01:30 (stored as the 10th).
_ON_THE_10TH = _event("in", datetime(2026, 3, 9, 20, 0))
_ON_THE_11TH = _event("out", datetime(2026, 3, 10, 20, 0))


def _pick_10_march(page):
    page.date_preset.setCurrentIndex(page.date_preset.findData("custom"))
    page.date_to.setDate(QDate(2026, 3, 10))
    page.date_from.setDate(QDate(2026, 3, 10))


def test_global_audit_filters_by_local_date(qt_app, monkeypatch):
    monkeypatch.setattr(app_time, "_DEFAULT_TZ_NAME", "Asia/Kolkata")
    page = GlobalAuditPage()
    page._all_events = [_ON_THE_10TH, _ON_THE_11TH]
    _pick_10_march(page)
    shown = []
    monkeypatch.setattr(page.table_model, "populate", lambda events: shown.append(list(events)))

    page._apply_filters()

    assert [e.event_id for e in shown[-1]] == ["in"]
    page.close()


def test_case_history_filters_by_local_date(qt_app, monkeypatch):
    monkeypatch.setattr(app_time, "_DEFAULT_TZ_NAME", "Asia/Kolkata")
    page = AuditPage()
    page._all_audit_events = [_ON_THE_10TH, _ON_THE_11TH]
    page._all_custody_events = []
    _pick_10_march(page)
    shown = []
    monkeypatch.setattr(
        page.audit_table.model(), "populate", lambda events: shown.append(list(events))
    )

    page._apply_filters()

    assert [e.event_id for e in shown[-1]] == ["in"]
    page.close()
