"""Creating a user, or changing a role, must finish and be recorded."""
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.audit.models import AuditEvent
from app.auth.models import User, UserRole
from app.auth.service import AuthService
from app.config import Config, save_config, set_data_dir
from app.db.session import close_db, init_db, session_scope
from app.ui.pages import user_management_page as page_module


@pytest.fixture
def page(qt_app, config_home, data_dir, monkeypatch):
    save_config(set_data_dir(Config(), data_dir))
    close_db()
    init_db()
    for name in ("information", "warning", "critical"):
        monkeypatch.setattr(page_module.QMessageBox, name, lambda *a, **k: None)
    with session_scope() as session:
        admin = AuthService(session).create_user(
            "boss", "boss@example.test", "long-test-password-0", "Boss", UserRole.ADMIN
        )
        admin_id = admin.id
    widget = page_module.UserManagementPage()
    widget.set_current_user(SimpleNamespace(id=admin_id))
    yield widget
    widget.close()
    close_db()


def _fill_and_accept(monkeypatch, *, role, **fields):
    """Stand in for the person typing into the dialog and pressing OK."""

    def run(dialog):
        for name, value in fields.items():
            getattr(dialog, name).setText(value)
        dialog.role_combo.setCurrentIndex(page_module.ROLE_CHOICES.index(role))
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(page_module.UserDialog, "exec", run)


def _recorded(action):
    with session_scope() as session:
        return [
            event.action
            for event in session.execute(select(AuditEvent)).scalars()
            if event.action == action
        ]


def test_new_user_appears_and_is_recorded_then_role_change_works(page, monkeypatch):
    _fill_and_accept(
        monkeypatch,
        role=UserRole.INVESTIGATOR,
        username_edit="newperson",
        full_name_edit="New Person",
        email_edit="newperson@example.test",
        password_edit="long-test-password-1",
        confirm_edit="long-test-password-1",
    )
    page._on_new_user()

    assert [row.username for row in page._rows] == ["boss", "newperson"]
    assert _recorded("create") == ["create"]

    _fill_and_accept(monkeypatch, role=UserRole.READ_ONLY)
    page._edit_user(page._rows[1])

    with session_scope() as session:
        saved = session.execute(select(User.role).where(User.username == "newperson"))
        assert saved.scalar_one() == UserRole.READ_ONLY
    assert _recorded("update") == ["update"]
