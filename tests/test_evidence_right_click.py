"""Right-clicking an unselected row acts on that row, not on it plus the old selection."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItem
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from app.ui.pages import evidence_page


class _SilentMenu(QMenu):
    def exec(self, *args):
        return None


def _page(monkeypatch):
    monkeypatch.setattr(evidence_page, "QMenu", _SilentMenu)
    page = evidence_page.EvidencePage()
    for name in ("first", "second", "third"):
        page.table_model.appendRow([QStandardItem(name)])
    page.resize(900, 600)
    page.show()
    QApplication.processEvents()
    return page


def _right_click(page, row):
    view = page.table_view
    point = view.visualRect(page.table_model.index(row, 0)).center()
    QTest.mouseClick(view.viewport(), Qt.MouseButton.RightButton, pos=point)
    page._show_context_menu(point)


def test_unselected_row_replaces_the_selection(qt_app, monkeypatch):
    page = _page(monkeypatch)
    page.table_view.selectRow(0)

    _right_click(page, 1)

    assert page._selected_rows() == [1]
    page.close()


def test_selected_row_keeps_a_multiple_selection(qt_app, monkeypatch):
    page = _page(monkeypatch)
    page.table_view.selectRow(0)
    page.table_view.selectRow(1)

    _right_click(page, 1)

    assert page._selected_rows() == [0, 1]
    page.close()
