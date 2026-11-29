"""P01-08 - isolated authentication lifecycle checks (synthetic data only).

No real casework, no real ``%APPDATA%`` config and no production database are
used. ``tests/conftest.py`` already points the config at a throwaway directory
and forces the offscreen Qt platform.
"""
from __future__ import annotations

import hashlib
import importlib
from datetime import timedelta

import pytest
from PySide6.QtWidgets import QDialog, QLabel, QWidget
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.auth.service as auth_module
from app.auth.models import User, UserRole
from app.auth.service import AuthService, clear_login_lockouts, verify_password
from app.db import load_all_models
from app.db.base import Base

PASSWORD = "a-correct-horse-battery"


@pytest.fixture
def auth_db():
    load_all_models()
    engine = create_engine(
        "sqlite+pysqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    try:
        yield sessionmaker(bind=engine, class_=Session, expire_on_commit=False)
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def clean_lockouts():
    """The policy is process-local; never leak state into another test."""
    clear_login_lockouts()
    yield
    clear_login_lockouts()


def _add_user(factory, username, password=PASSWORD, *, role=UserRole.INVESTIGATOR,
              active=True, legacy=False) -> int:
    with factory() as session:
        if legacy:
            salt = "8ab197db5bc1438a"
            digest = hashlib.sha256((salt + password).encode()).hexdigest()
            password_hash = f"sha256${salt}${digest}"
        else:
            password_hash = AuthService(session).hash_password(password)
        user = User(
            username=username,
            email=f"{username}@synthetic.test",
            password_hash=password_hash,
            full_name=username.title(),
            role=role,
            is_active=active,
        )
        session.add(user)
        session.commit()
        return user.id


# --- First-run provisioning -------------------------------------------------

def test_first_run_creates_one_admin_from_an_operator_password(auth_db, monkeypatch):
    entry = importlib.import_module("app.__main__")
    monkeypatch.setattr(entry, "get_session_factory", lambda: auth_db)
    warnings: list[str] = []
    answers = iter([
        ("short", True),                 # rejected by the 12-character minimum
        (PASSWORD, True),                # accepted password
        (PASSWORD, True),                # confirmation
    ])

    class FakeMessageBox:
        @staticmethod
        def information(*_args, **_kwargs):
            return None

        @staticmethod
        def warning(*_args, **_kwargs):
            warnings.append("warning")

    class FakeInputDialog:
        @staticmethod
        def getText(*_args, **_kwargs):  # noqa: N802 - Qt static method name
            return next(answers)

    monkeypatch.setattr(entry, "QMessageBox", FakeMessageBox)
    monkeypatch.setattr(entry, "QInputDialog", FakeInputDialog)

    assert entry.create_default_user() is True
    assert warnings  # a short password was refused, not silently accepted

    with auth_db() as session:
        users = session.query(User).all()
        assert len(users) == 1
        assert users[0].username == "admin"
        assert users[0].role == UserRole.ADMIN
        assert verify_password(PASSWORD, users[0].password_hash)

    # A second launch must not create a replacement/default account.
    assert entry.create_default_user() is True
    with auth_db() as session:
        assert session.query(User).count() == 1


def test_cancelled_first_run_never_creates_a_default_account(auth_db, monkeypatch):
    entry = importlib.import_module("app.__main__")
    monkeypatch.setattr(entry, "get_session_factory", lambda: auth_db)

    class FakeMessageBox:
        @staticmethod
        def information(*_args, **_kwargs):
            return None

    class FakeInputDialog:
        @staticmethod
        def getText(*_args, **_kwargs):  # noqa: N802 - Qt static method name
            return "", False  # operator cancelled

    monkeypatch.setattr(entry, "QMessageBox", FakeMessageBox)
    monkeypatch.setattr(entry, "QInputDialog", FakeInputDialog)

    assert entry.create_default_user() is False
    with auth_db() as session:
        assert session.query(User).count() == 0


def test_actorless_provisioning_stops_after_the_first_admin(auth_db):
    """P01-06 actor enforcement is unchanged: no public self-registration."""
    with auth_db() as session:
        auth = AuthService(session)
        with pytest.raises(PermissionError):
            auth.create_user(
                "self-registered", "s@example.test", PASSWORD, "Self",
                UserRole.INVESTIGATOR,
            )
        first = auth.create_user(
            "admin", "a@synthetic.test", PASSWORD, "Admin", UserRole.ADMIN
        )
        session.commit()
        with pytest.raises(PermissionError):
            auth.create_user(
                "second", "b@synthetic.test", PASSWORD, "Second", UserRole.ADMIN
            )
        assert auth.get_user_by_username("second") is None
        assert auth.count_active_admins() == 1
        assert first.role == UserRole.ADMIN


# --- Credential lifecycle ---------------------------------------------------

def test_legacy_hash_migrates_only_after_a_successful_sign_in(auth_db):
    user_id = _add_user(auth_db, "legacy", legacy=True)
    with auth_db() as session:
        original = session.get(User, user_id).password_hash
        auth = AuthService(session)
        assert auth.authenticate_user("legacy", "wrong") is None
        assert session.get(User, user_id).password_hash == original

        assert auth.authenticate_user("legacy", PASSWORD) is not None
        migrated = session.get(User, user_id).password_hash
        assert migrated.startswith("pbkdf2_sha256$")
        assert verify_password(PASSWORD, migrated)
        session.commit()

    with auth_db() as session:
        assert session.get(User, user_id).password_hash == migrated
        assert AuthService(session).authenticate_user("legacy", PASSWORD) is not None
        assert session.get(User, user_id).password_hash == migrated


def test_password_change_requires_the_current_password(auth_db):
    user_id = _add_user(auth_db, "changer")
    with auth_db() as session:
        auth = AuthService(session)
        assert auth.change_password(user_id, "not-current", "new-password") is False
        assert verify_password(PASSWORD, session.get(User, user_id).password_hash)
        assert auth.change_password(user_id, PASSWORD, "new-password") is True
        session.commit()

    with auth_db() as session:
        auth = AuthService(session)
        assert auth.authenticate_user("changer", PASSWORD) is None
        assert auth.authenticate_user("changer", "new-password") is not None


def test_admin_reset_still_requires_a_persisted_admin_actor(auth_db):
    admin_id = _add_user(auth_db, "root", role=UserRole.ADMIN)
    target_id = _add_user(auth_db, "target")
    with auth_db() as session:
        auth = AuthService(session)
        with pytest.raises(PermissionError):
            auth.admin_reset_password(target_id, "reset-password", actor=None)
        assert verify_password(PASSWORD, session.get(User, target_id).password_hash)

        admin = session.get(User, admin_id)
        assert auth.admin_reset_password(target_id, "reset-password", actor=admin)
        session.commit()
    assert AuthService(auth_db()).authenticate_user("target", "reset-password") is not None


# --- Rate / lockout policy --------------------------------------------------

def test_production_lockout_policy_constants():
    """The shipped policy is fixed; the tests below only shorten its timing."""
    assert auth_module.MAX_FAILED_LOGINS == 5
    assert auth_module.LOGIN_LOCKOUT_SECONDS == 15 * 60


def test_unknown_username_still_runs_the_kdf(auth_db, monkeypatch):
    """Unknown names must not skip the KDF (a timing enumeration oracle)."""
    calls = []
    real_verify = auth_module.verify_password

    def counting_verify(password, hashed):
        calls.append(hashed)
        return real_verify(password, hashed)

    monkeypatch.setattr(auth_module, "verify_password", counting_verify)
    with auth_db() as session:
        assert AuthService(session).authenticate_user("ghost", "any-password") is None
    assert len(calls) == 1
    assert calls[0] == auth_module._DUMMY_PASSWORD_HASH


def test_five_failures_lock_the_account_even_for_the_right_password(
    auth_db, monkeypatch
):
    clock = [1000.0]
    monkeypatch.setattr(auth_module, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(auth_module, "MAX_FAILED_LOGINS", 3)
    monkeypatch.setattr(auth_module, "LOGIN_LOCKOUT_SECONDS", 60)
    user_id = _add_user(auth_db, "locked")

    with auth_db() as session:
        auth = AuthService(session)
        for _ in range(3):
            assert auth.authenticate_user("locked", "wrong") is None
        assert session.get(User, user_id).password_hash.startswith("pbkdf2_sha256$")
        assert auth.is_account_locked("locked") is True
        assert auth.lockout_remaining_seconds("locked") == 60

        # The lockout must not be bypassable by supplying the real password.
        assert auth.authenticate_user("locked", PASSWORD) is None

        clock[0] += 60
        assert auth.is_account_locked("locked") is False
        assert auth.authenticate_user("locked", PASSWORD) is not None
        assert auth.lockout_remaining_seconds("locked") == 0


def test_successful_sign_in_resets_the_failure_counter(auth_db, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(auth_module, "_monotonic", lambda: clock[0])
    monkeypatch.setattr(auth_module, "MAX_FAILED_LOGINS", 3)
    _add_user(auth_db, "flaky")

    with auth_db() as session:
        auth = AuthService(session)
        for _ in range(2):
            assert auth.authenticate_user("flaky", "wrong") is None
        assert auth.authenticate_user("flaky", PASSWORD) is not None
        for _ in range(2):
            assert auth.authenticate_user("flaky", "wrong") is None
        assert auth.is_account_locked("flaky") is False
        assert auth.authenticate_user("flaky", PASSWORD) is not None


def test_unknown_usernames_are_throttled_and_lockout_can_be_cleared(auth_db, monkeypatch):
    monkeypatch.setattr(auth_module, "MAX_FAILED_LOGINS", 2)
    _add_user(auth_db, "known")

    with auth_db() as session:
        auth = AuthService(session)
        for _ in range(2):
            assert auth.authenticate_user("ghost", "any") is None
        assert auth.is_account_locked("ghost") is True
        assert auth.is_account_locked("GHOST") is True  # case-insensitive key

        auth.clear_lockout("ghost")
        assert auth.is_account_locked("ghost") is False
        # Clearing a lock is not authentication: bad credentials still fail.
        assert auth.authenticate_user("known", "bad") is None

        auth.clear_lockout()
        assert auth.is_account_locked("known") is False


# --- Tokens and dialog contract --------------------------------------------

def test_token_pair_is_type_separated_and_expiry_is_enforced(auth_db):
    user_id = _add_user(auth_db, "tokenuser")
    with auth_db() as session:
        auth = AuthService(session)
        user = session.get(User, user_id)
        access, refresh = auth.create_token_pair(user)
        assert auth.verify_access_token(access)["sub"] == str(user_id)
        assert auth.verify_refresh_token(refresh)["sub"] == str(user_id)
        assert auth.verify_access_token(refresh) is None
        assert auth.verify_refresh_token(access) is None
        assert auth.verify_access_token(access + "tampered") is None
        expired = auth.create_access_token(
            {"sub": str(user_id)}, timedelta(seconds=-5)
        )
        assert auth.verify_access_token(expired) is None


def test_login_dialog_reports_failure_without_inert_signup_or_remember_controls(qt_app):
    from app.ui.login_dialog import LoginDialog

    dialog = LoginDialog()
    dialog.set_login_callback(lambda _username, _password: (False, None))
    dialog.username_edit.setText("admin")
    dialog.password_edit.setText("wrong")
    dialog._on_login()

    # The dialog itself is not shown offscreen, so use isHidden() rather than
    # isVisible(), which is false for every child of a hidden parent.
    assert not dialog.error_label.isHidden()
    assert "temporarily locked" in dialog.error_label.text()
    assert dialog.password_edit.text() == ""

    texts = [
        widget.text() for widget in dialog.findChildren(QWidget)
        if callable(getattr(widget, "text", None))
    ]
    joined = " ".join(texts).casefold()
    assert "remember me" not in joined
    assert "sign up" not in joined
    assert "register" not in joined


def test_login_dialog_emits_the_authenticated_user(qt_app):
    from app.ui.login_dialog import LoginDialog

    sentinel = object()
    received: list[object] = []
    dialog = LoginDialog()
    dialog.login_success.connect(lambda user: received.append(user))
    dialog.set_login_callback(lambda _username, _password: (True, sentinel))
    dialog.username_edit.setText("admin")
    dialog.password_edit.setText(PASSWORD)
    dialog._on_login()

    assert received == [sentinel]
    assert dialog.error_label.isHidden()


def test_show_login_passes_credentials_and_honours_cancellation(auth_db, monkeypatch):
    """The GUI's only session is the returned User; logout simply drops it."""
    entry = importlib.import_module("app.__main__")
    _add_user(auth_db, "admin", role=UserRole.ADMIN)

    def fake_dialog(outcomes):
        class Dialog:
            DialogCode = QDialog.DialogCode

            def __init__(self):
                self.callback = None

            def set_login_callback(self, callback):
                self.callback = callback

            def exec(self):
                accepted, password = outcomes.pop(0)
                if password is not None:
                    self.callback("admin", password)
                return (
                    QDialog.DialogCode.Accepted if accepted
                    else QDialog.DialogCode.Rejected
                )

        return Dialog

    monkeypatch.setattr(
        entry, "LoginDialog", fake_dialog([(True, PASSWORD), (False, None)])
    )
    user = entry.show_login(auth_db)
    assert user is not None
    assert user.username == "admin"

    assert entry.show_login(auth_db) is None  # cancelled / signed out


def test_settings_security_pane_shows_the_real_contract(qt_app, monkeypatch):
    from app.ui.pages import settings_page as page_module

    monkeypatch.setattr(page_module.SettingsPage, "_refresh_paths", lambda self: None)
    monkeypatch.setattr(
        page_module.SettingsPage, "_update_services_timer", lambda self: None
    )
    page = page_module.SettingsPage()

    assert not hasattr(page, "session_timeout")
    assert not hasattr(page, "bcrypt_rounds")
    text = "\n".join(label.text() for label in page.findChildren(QLabel))
    assert "PBKDF2" in text
    assert "15 minutes" in text
    assert "opt-in" in text
