"""One press of Enter must make one sign-in attempt."""
from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest


@pytest.fixture
def login(qt_app):
    from app.ui.login_dialog import LoginDialog

    calls = []
    dialog = LoginDialog()

    def reject(username, password):
        calls.append(username)
        return False, None

    dialog.login_callback = reject
    dialog.show()
    qt_app.processEvents()
    yield dialog, calls
    dialog.close()


def press_enter(qt_app, widget):
    widget.setFocus()
    qt_app.processEvents()
    QTest.keyClick(widget, Qt.Key.Key_Return)
    qt_app.processEvents()


def test_enter_with_a_wrong_password_reports_invalid_credentials(qt_app, login):
    dialog, calls = login
    dialog.username_edit.setText("someone")
    dialog.password_edit.setText("wrong")

    press_enter(qt_app, dialog.password_edit)

    assert calls == ["someone"]
    assert dialog.error_label.text() == "Invalid username or password."


def test_enter_in_the_username_box_only_moves_to_the_password(qt_app, login):
    dialog, calls = login
    dialog.username_edit.setText("someone")

    press_enter(qt_app, dialog.username_edit)

    assert calls == []
    assert dialog.error_label.isHidden()
    assert dialog.focusWidget() is dialog.password_edit


def test_enter_on_the_sign_in_button_still_signs_in(qt_app, login):
    dialog, calls = login
    dialog.username_edit.setText("someone")
    dialog.password_edit.setText("wrong")

    press_enter(qt_app, dialog.login_btn)

    assert calls == ["someone"]
    assert dialog.error_label.text() == "Invalid username or password."
