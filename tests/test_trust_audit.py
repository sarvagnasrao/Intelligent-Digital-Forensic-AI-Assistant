"""Logins, logouts, case creation and searches must reach the audit trail."""
from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy import select

from app.audit.models import AuditEvent
from app.ui.base import CaseContext
from tests.test_trust_reports_and_threads import (  # noqa: F401
    EmptySearch,
    database,
    make_case,
    wait_for,
)


def events(db, action):
    with db.session_scope() as session:
        return [
            (e.user_id, e.case_id, e.result, json.loads(e.details_json or "{}"))
            for e in session.scalars(select(AuditEvent).where(AuditEvent.action == action))
        ]


@pytest.mark.parametrize(
    ("username", "right_password", "result"),
    [
        ("login-user", True, "success"),
        ("login-user", False, "failure"),
        ("nobody", False, "failure"),
    ],
)
def test_sign_in_attempts_are_audited(
    qt_app, database, monkeypatch, username, right_password, result  # noqa: F811
):
    import app.__main__ as main
    from app.auth.models import UserRole
    from app.auth.service import AuthService

    password = "a-long-test-passphrase"
    with database.session_scope() as session:
        user_id = AuthService(session).create_user(
            "login-user", "login@example.test", password, "Login", UserRole.INVESTIGATOR
        ).id
    typed = password if right_password else "wrong-test-passphrase"

    class Dialog:
        DialogCode = main.LoginDialog.DialogCode

        def set_login_callback(self, callback):
            self.callback = callback

        def exec(self):
            self.callback(username, typed)
            return self.DialogCode.Rejected

    monkeypatch.setattr(main, "LoginDialog", Dialog)
    main.show_login(database.get_session_factory())

    expected_user = None if username == "nobody" else user_id
    assert events(database, "login") == [(expected_user, None, result, {"username": username})]


def test_logout_is_audited(qt_app, database, monkeypatch):  # noqa: F811
    from app.auth.models import User
    from app.ui.main_window import NavigationController

    _, user_id = make_case(database)
    with database.session_scope() as session:
        user = session.get(User, user_id)
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    nav = MagicMock()
    nav._current_user = user

    NavigationController.logout(nav)

    assert [(e[0], e[2]) for e in events(database, "logout")] == [(user_id, "success")]


def test_creating_a_case_is_audited(database):  # noqa: F811
    from app.auth.models import User
    from app.cases.service import CaseService

    _, user_id = make_case(database)
    with database.session_scope() as session:
        case = CaseService(session).create_case(
            "C-2", "Second", None, None, "high", session.get(User, user_id)
        )
        new_id = case.id

    assert events(database, "create") == [
        (user_id, new_id, "success",
         {"case_reference": "C-2", "title": "Second", "priority": "high"})
    ]


@pytest.mark.parametrize("fails", [False, True])
def test_searches_are_audited(qt_app, database, monkeypatch, fails):  # noqa: F811
    from app.auth.models import User
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    case_id, user_id = make_case(database)
    session = database.get_session_factory()()
    user = session.get(User, user_id)

    class Search(EmptySearch):
        async def keyword_search(self, case_id, query, *args, **kwargs):
            if fails:
                raise RuntimeError("boom")
            return []

    search = Search()
    search.session = session
    nav = MagicMock()
    nav.get_current_user.return_value = user
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    page = ArtifactsSearchPage(nav=nav)
    page.set_search_service(search)
    page.set_case_context(CaseContext(case_id, "C-1", "Case", "open", "normal", "T"))
    page.mode_tabs.setCurrentIndex(0)
    page.query_edit.setText("invoice")

    page._on_search()
    wait_for(qt_app, lambda: not page._search_active and events(database, "search"))

    [(who, where, result, details)] = events(database, "search")
    assert (who, where, result) == (user_id, case_id, "failure" if fails else "success")
    assert details["query"] == "invoice"
    assert details["mode"] == "Keyword"
    assert details.get("results") == (None if fails else 0)
    session.close()
    page.deleteLater()


def test_a_search_that_cannot_be_audited_says_so(qt_app, database, monkeypatch):  # noqa: F811
    from app.audit.service import AuditService
    from app.ui.pages.artifacts_search_page import ArtifactsSearchPage

    def refuse(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(AuditService, "log_event", refuse)
    search = EmptySearch()
    search.session = database.get_session_factory()()
    page = ArtifactsSearchPage()
    page.set_search_service(search)
    page.set_case_context(CaseContext(1, "C-1", "Case", "open", "normal", "T"))
    page.mode_tabs.setCurrentIndex(0)
    page.query_edit.setText("invoice")

    page._on_search()
    wait_for(qt_app, lambda: not page._search_active)

    assert "not written to the audit trail" in page.result_summary.text()
    search.session.close()
    page.deleteLater()
