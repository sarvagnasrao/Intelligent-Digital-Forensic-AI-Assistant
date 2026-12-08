"""An open menu or drop-down must not be rebuilt away by the periodic refresh."""
from PySide6.QtWidgets import QApplication, QWidget

from app.ui.auto_refresh import AutoRefreshController


class _Page(QWidget):
    refreshed = 0

    def refresh(self):
        self.refreshed += 1


def test_refresh_waits_while_a_menu_is_open(qt_app, monkeypatch):
    page = _Page()
    page.show()
    controller = AutoRefreshController(lambda: page)
    monkeypatch.setattr(QApplication, "activePopupWidget", lambda: object())

    controller.refresh_now()
    assert page.refreshed == 0

    monkeypatch.setattr(QApplication, "activePopupWidget", lambda: None)
    controller.refresh_now()
    assert page.refreshed == 1
    page.close()
