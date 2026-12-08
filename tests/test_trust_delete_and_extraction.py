"""Deleting an artifact must work from the page, and only for users who may write."""
from __future__ import annotations

import pytest
from PySide6.QtWidgets import QMessageBox

from app.artifacts.models import Artifact
from app.artifacts.service import SearchService
from app.auth.models import User, UserRole
from app.ui.base import CaseContext
from tests.test_search import add_artifact, session  # noqa: F401


def make_artifact(session):  # noqa: F811
    return add_artifact(
        session, artifact_id="ART-DEL-1", name="delete-me.txt",
        path="/delete-me.txt", content="temporary",
    )


@pytest.mark.parametrize("role", [UserRole.INVESTIGATOR, UserRole.READ_ONLY])
def test_delete_button_in_the_case_shell(qt_app, monkeypatch, session, role):  # noqa: F811
    from app.ui.main_window import CaseShell

    user = session.query(User).one()
    user.role = role
    session.commit()
    key = make_artifact(session).id

    class Nav:
        sidebar_collapsed = False

        def get_current_user(self):
            return user

    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes
    )
    for kind in ("warning", "critical"):
        monkeypatch.setattr(QMessageBox, kind, lambda _p, _t, text, *a: shown.append(text))

    shell = CaseShell(Nav())
    page = shell.artifacts_page
    page.set_search_service(SearchService(session))
    page.set_case_context(CaseContext(1, "CASE-1", "Case", "open", "normal", "T"))
    page.detail_pane.set_artifact(session.get(Artifact, key))

    page.detail_pane.delete_button.click()

    if role == UserRole.READ_ONLY:
        assert session.get(Artifact, key) is not None
        assert shown and "Read-only" in shown[0]
    else:
        assert shown == []
        assert session.get(Artifact, key) is None
    shell.deleteLater()
