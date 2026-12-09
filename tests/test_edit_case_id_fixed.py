"""Edit Case shows the case ID as text, not as a box that looks editable."""
from types import SimpleNamespace

from PySide6.QtWidgets import QLineEdit

from app.ui.pages.case_management_page import EditCaseDialog


def test_case_id_is_not_offered_as_an_input(qt_app):
    case = SimpleNamespace(
        case_id="CASE-2026-009", title="T", description=None, objective=None,
        priority="medium", status="open", assignee_id=None, closed_at=None,
    )

    dialog = EditCaseDialog(case, [])

    assert [box.text() for box in dialog.findChildren(QLineEdit)] == ["T"]
    assert dialog.case_id_label.text() == "CASE-2026-009"
