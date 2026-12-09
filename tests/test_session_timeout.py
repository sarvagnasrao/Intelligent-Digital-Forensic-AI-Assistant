"""The Session timeout setting must actually end the session."""
from types import SimpleNamespace

from PySide6.QtCore import QEvent, QObject, QTimer, Signal

from app.ui import main_window


class _Nav(QObject):
    """The real session methods on an otherwise empty controller."""

    logged_out = Signal()
    start_session_timer = main_window.NavigationController.start_session_timer
    _expire_session = main_window.NavigationController._expire_session
    eventFilter = main_window.NavigationController.eventFilter

    def __init__(self):
        super().__init__()
        self.main_window = None
        self.ended = 0
        self._session_timer = QTimer(self)
        self._session_timer.setSingleShot(True)

    def logout(self, *, confirm=True):
        assert confirm is False
        self.ended += 1


def _config(minutes):
    return lambda: SimpleNamespace(auth=SimpleNamespace(access_token_expire_minutes=minutes))


def test_signing_in_starts_the_configured_timeout(qt_app, monkeypatch):
    monkeypatch.setattr(main_window, "get_config", _config(30))
    nav = _Nav()

    nav.start_session_timer()

    assert nav._session_timer.isActive()
    assert nav._session_timer.interval() == 30 * 60_000


def test_expiry_signs_out_and_says_why(qt_app, monkeypatch):
    shown = []
    monkeypatch.setattr(main_window.QApplication, "activeModalWidget", lambda: None)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a: shown.append(a[2]))
    nav = _Nav()

    nav._expire_session()

    assert nav.ended == 1
    assert "timed out" in shown[0]


def test_expiry_waits_while_a_dialog_is_open(qt_app, monkeypatch):
    monkeypatch.setattr(main_window.QApplication, "activeModalWidget", lambda: object())
    nav = _Nav()

    nav._expire_session()

    assert nav.ended == 0
    assert nav._session_timer.isActive()


def test_typing_or_clicking_restarts_the_countdown(qt_app, monkeypatch):
    monkeypatch.setattr(main_window, "get_config", _config(30))
    nav = _Nav()
    nav._session_timer.start(5_000)  # nearly out of time

    nav.eventFilter(nav, QEvent(QEvent.Type.KeyPress))

    assert nav._session_timer.interval() == 30 * 60_000


def test_input_after_sign_out_does_not_start_a_countdown(qt_app, monkeypatch):
    monkeypatch.setattr(main_window, "get_config", _config(30))
    nav = _Nav()

    nav.eventFilter(nav, QEvent(QEvent.Type.MouseButtonPress))

    assert not nav._session_timer.isActive()
