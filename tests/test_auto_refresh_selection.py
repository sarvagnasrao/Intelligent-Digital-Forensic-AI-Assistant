"""The timed refresh must not drop the row the investigator has selected."""


def test_automatic_refresh_restores_the_selected_row(qt_app):
    from PySide6.QtGui import QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QAbstractItemView, QTableView, QVBoxLayout, QWidget

    from app.ui.auto_refresh import AutoRefreshController

    rows = [("report", "first"), ("report", "second")]

    class Page(QWidget):
        def __init__(self):
            super().__init__()
            self.model = QStandardItemModel()
            self.table = QTableView()
            self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            self.table.setModel(self.model)
            QVBoxLayout(self).addWidget(self.table)
            self.refresh()

        def refresh(self):
            self.model.clear()
            for row in rows:
                self.model.appendRow([QStandardItem(cell) for cell in row])

    page = Page()
    page.show()
    page.table.selectRow(1)
    rows.insert(0, ("report", "new"))

    AutoRefreshController(lambda: page).refresh_now()

    selected = page.table.selectionModel().selectedRows()
    assert [index.siblingAtColumn(1).data() for index in selected] == ["second"]
    page.close()
