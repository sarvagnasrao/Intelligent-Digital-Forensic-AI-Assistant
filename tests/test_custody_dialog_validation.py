"""A missing description must not throw away the rest of the custody form."""
from types import SimpleNamespace


def test_custody_dialog_stays_open_until_described(qt_app, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox

    from app.ui.pages.audit_page import RecordCustodyDialog

    warnings = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warnings.append(a[2]))
    dialog = RecordCustodyDialog([SimpleNamespace(id=1, evidence_id="E001", name="disk")])
    dialog.show()
    dialog.source_edit.setText("Locker 4")

    dialog.accept()
    assert dialog.isVisible() and len(warnings) == 1
    assert dialog.source_edit.text() == "Locker 4"

    dialog.description_edit.setPlainText("Moved to the lab")
    dialog.accept()
    assert dialog.result() == QDialog.DialogCode.Accepted
