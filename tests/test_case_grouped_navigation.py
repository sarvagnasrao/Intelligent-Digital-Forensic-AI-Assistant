"""The case rail reaches every case page and the shell's account actions."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QMainWindow
from sqlalchemy.orm import sessionmaker

from app.ui.base import CaseContext
from app.ui.case_rail import RAIL_ITEMS, rail_key
from app.ui.main_window import NavigationController

LABELS = ["Board", "Evidence", "Examine", "Files", "Ask AI", "Findings", "Report", "History"]


@pytest.fixture
def nav(qt_app, case_factory, monkeypatch):
    from app.db import session as db

    factory = case_factory()
    engine = factory.session.get_bind()
    monkeypatch.setattr(db, "_engine", engine)
    monkeypatch.setattr(db, "_session_factory",
                        sessionmaker(bind=engine, expire_on_commit=False, autoflush=False))
    window = QMainWindow()
    controller = NavigationController(window)
    yield controller
    controller.shutdown()
    window.deleteLater()


def test_rail_lists_the_case_stages(nav):
    rail = nav.case_shell.rail
    assert [label for _, label in RAIL_ITEMS] == LABELS
    for key, label in RAIL_ITEMS:
        button = rail.button(key)
        assert button.text() == label
        assert button.accessibleName() == label
        assert button.focusPolicy() & Qt.FocusPolicy.TabFocus


def test_each_button_opens_its_page(nav):
    shell = nav.case_shell
    for key, _ in RAIL_ITEMS:
        shell.rail.button(key).click()
        assert shell.pages_stack.currentWidget() is shell._pages_by_key[key]
        assert [k for k, _ in RAIL_ITEMS if shell.rail.button(k).isChecked()] == [key]
    shell.rail.button("audit").click()
    assert shell.rail.button("audit").isChecked()


def test_entities_belongs_to_the_board(nav):
    shell = nav.case_shell
    shell.show_page_by_key("entities")
    assert shell.pages_stack.currentWidget() is shell.entities_page
    assert shell.rail.button("overview").isChecked()
    assert rail_key("entities") == "overview"
    shell.entities_page.back_button.click()
    assert shell.pages_stack.currentWidget() is shell.overview_page
    shell.show_page_by_key("unknown")
    assert shell.pages_stack.currentWidget() is shell.overview_page


def test_next_step_marks_one_button(nav):
    rail = nav.case_shell.rail
    for step, marked in (("evidence", "evidence"), ("entities", "overview")):
        rail.set_next_step(step)
        described = [k for k, _ in RAIL_ITEMS
                     if "next step" in rail.button(k).accessibleDescription()]
        assert described == [marked]
    rail.set_next_step(None)
    assert not any(rail.button(k).accessibleDescription() for k, _ in RAIL_ITEMS)


def test_opening_a_case_marks_its_next_step(qt_app, nav):
    nav.case_shell.set_case_context(CaseContext(1, "CASE-1", "Case", "open", "medium", "T"))
    end = time.monotonic() + 10
    while nav.case_shell.loader.busy() and time.monotonic() < end:
        qt_app.processEvents()
        time.sleep(0.01)
    qt_app.processEvents()
    assert "next step" in nav.case_shell.rail.button("evidence").accessibleDescription()


def test_foot_actions_reach_the_global_handlers(nav, monkeypatch):
    rail = nav.case_shell.rail
    back, shown = [], []
    nav.case_shell.back_requested.connect(lambda: back.append(True))
    rail.mark_button.click()
    assert back

    nav._stack.setCurrentWidget(nav.case_shell)
    rail.settings_action.trigger()
    assert nav._stack.currentWidget() is nav.global_shell
    assert nav.global_shell.pages_stack.currentWidget() is nav.global_shell.settings_page

    from PySide6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "about", lambda *a: shown.append("about"))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: shown.append("logout") or QMessageBox.StandardButton.No)
    rail.about_action.trigger()
    rail.logout_action.trigger()
    assert shown == ["about", "logout"]

    popped = []
    monkeypatch.setattr(nav.global_shell.header._bell_menu, "popup", popped.append)
    rail.notifications_button.click()
    assert popped and isinstance(popped[0], QPoint)

    rail.set_user("Case Investigator")
    assert rail.name_action.text() == "Case Investigator"


def test_the_sidebar_toggle_leaves_the_rail_alone(nav):
    width = nav.case_shell.rail.width()
    nav.case_shell.set_sidebar_collapsed(True)
    assert nav.case_shell.rail.width() == width


def test_no_message_names_a_page_by_its_old_title():
    """"Index it on the X page" is useless when no button says X."""
    import ast
    import re
    from pathlib import Path

    old = re.compile(r"AI Analysis|Artifacts & Search|Audit & Custody")
    found = []
    for path in Path("app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # base.NavItemDelegate keys its icon fallback by title; nobody reads those.
        skipped = {id(key) for node in ast.walk(tree) if isinstance(node, ast.Dict)
                   for key in node.keys}
        skipped |= {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
        found += [f"{path}:{node.lineno}" for node in ast.walk(tree)
                  if isinstance(node, ast.Constant) and isinstance(node.value, str)
                  and id(node) not in skipped and old.search(node.value)]

    assert not found
