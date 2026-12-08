"""The case top bar: identity, command box, evidence seal and AI chip."""
from __future__ import annotations

from datetime import UTC, datetime

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QMainWindow

from app.evidence.service import HashState, SealState
from app.ui.base import CaseContext
from app.ui.case_topbar import AIChipState, CaseTopBar, ai_chip_state
from app.ui.quick_switcher import QuickSwitcher


@pytest.mark.parametrize(
    ("provider", "ollama_ok", "available", "text", "tone"),
    [
        ("openai", None, None, "Cloud AI on", "brass"),
        ("ollama", True, True, "Local AI ready", "good"),
        ("ollama", True, False, "Local AI unavailable", "bad"),
        ("ollama", False, None, "Local AI unavailable", "bad"),
        ("ollama", None, None, "Checking", "neutral"),
    ],
)
def test_ai_chip_state(provider, ollama_ok, available, text, tone):
    assert ai_chip_state(provider, ollama_ok, available) == AIChipState(text, tone)


def test_seal_chip_says_what_it_does_and_does_not_check(qt_app):
    bar = CaseTopBar()
    verified = datetime(2026, 3, 4, 9, 30, tzinfo=UTC)
    bar.set_seal(SealState(HashState.MATCHES, oldest_verified=verified))
    assert bar.seal_button.text() == "Evidence hash matches"
    assert bar.seal_button.property("tone") == "good"
    tip = bar.seal_button.toolTip()
    assert "last verification, not the current contents" in tip
    assert "2026-03-04" in tip

    bar.set_seal(SealState(HashState.UNVERIFIED, unverified=2))
    assert bar.seal_button.text() == "2 items not verified"
    assert bar.seal_button.property("tone") == "neutral"
    assert "Oldest" not in bar.seal_button.toolTip()

    chosen = []
    bar.seal_activated.connect(lambda: chosen.append(True))
    bar.seal_button.click()
    assert chosen == [True]


def test_title_menu_lists_case_details_and_edit(qt_app):
    bar = CaseTopBar()
    bar.set_case_context("CASE-7", "Fraud & theft", "on_hold", "high", "A. Rao")
    texts = [a.text() for a in bar.details_button.menu().actions() if a.text()]
    assert texts == [
        "Status: On Hold", "Priority: High", "Investigator: A. Rao", "Edit case",
    ]
    assert bar.title_label.text() == "Fraud & theft"
    assert bar.number_label.text() == "CASE-7"
    edits = []
    bar.edit_case_requested.connect(lambda: edits.append(True))
    bar.details_button.menu().actions()[-1].trigger()
    assert edits == [True]


def test_long_title_elides_inside_the_bar(qt_app):
    bar = CaseTopBar()
    title = "t" * 300
    bar.set_case_context("CASE-2026-001", title, "open", "high", "i" * 200)
    bar.resize(760, bar.height())
    bar.show()
    qt_app.processEvents()
    label = bar.title_label
    assert bar.width() == 760
    assert title in label.toolTip()
    assert label.fontMetrics().horizontalAdvance(label.text()) > label.width()
    for child in (label, bar.command_button, bar.seal_button, bar.ai_chip):
        assert child.mapTo(bar, child.rect().topRight()).x() <= bar.width()
    bar.close()


def test_switcher_offers_a_case_search_for_typed_text(qt_app):
    dialog = QuickSwitcher([("case:ai", "Ask AI", "Workspace")], search_prefix=True)
    assert dialog.results.count() == 1  # empty text: pages only
    assert dialog.results.item(0).data(Qt.ItemDataRole.UserRole) == "case:ai"
    dialog.show()
    qt_app.processEvents()
    dialog.search.setText("zzz")
    assert dialog.results.count() == 1
    assert dialog.results.item(0).text() == "Search this case for “zzz”"
    QTest.keyClick(dialog.search, Qt.Key.Key_Return)
    assert dialog.selected_route == "search:zzz"
    dialog.close()


# -- inside the shell ------------------------------------------------------
@pytest.fixture
def nav(qt_app, case_factory, monkeypatch):
    from sqlalchemy.orm import sessionmaker

    import app.db.session as db
    from app.ui.main_window import NavigationController

    factory = case_factory()
    engine = factory.session.get_bind()
    monkeypatch.setattr(db, "_engine", engine)
    monkeypatch.setattr(db, "_session_factory", sessionmaker(bind=engine))
    window = QMainWindow()
    controller = NavigationController(window)
    window.setCentralWidget(controller._stack)
    controller.factory = factory
    controller.window = window
    yield controller
    controller.shutdown()
    window.close()


def _open(nav):
    case = nav.factory.case
    nav.case_shell.set_case_context(
        CaseContext(case.id, case.case_id, case.title, "open", "medium", "T")
    )
    nav._stack.setCurrentWidget(nav.case_shell)


def test_seal_follows_the_case_and_opens_evidence(nav):
    _open(nav)
    shell = nav.case_shell
    assert shell.header.seal_button.text() == "No evidence yet"
    nav.factory.evidence("disk.dd")
    shell.show_page_by_key("overview")
    assert shell.header.seal_button.text() == "1 item not verified"
    shell.header.seal_button.click()
    assert shell.pages_stack.currentWidget() is shell.evidence_page


def test_ctrl_k_opens_the_switcher_only_in_the_case(nav, qt_app):
    asked = []
    nav.command_requested.connect(lambda: asked.append(True))
    nav.window.show()
    nav.window.activateWindow()
    _open(nav)
    qt_app.processEvents()
    QTest.keyClick(nav.window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    assert asked == [True]

    nav.show_global()
    qt_app.processEvents()
    QTest.keyClick(nav.window, Qt.Key.Key_K, Qt.KeyboardModifier.ControlModifier)
    qt_app.processEvents()
    assert asked == [True]
    assert nav.global_shell.header._search_edit.hasFocus()


def test_model_selection_updates_the_chip(nav, monkeypatch):
    from app.ui.pages import ai_analysis_page as page

    shell = nav.case_shell
    ai = shell.ai_page
    monkeypatch.setattr(page.get_config().ollama, "chat_connections", None)
    ai.model_combo.blockSignals(True)
    ai.model_combo.clear()
    ai.model_combo.addItem("Local", ("ollama", "phi3:mini"))
    ai.model_combo.addItem("Cloud", ("openai", "some-model"))
    ai.model_combo.addItem("Other", ("ollama", "absent"))
    ai.model_combo.blockSignals(False)

    ai._ollama_check = (True, ["phi3:mini"])
    ai.model_combo.setCurrentIndex(1)
    assert shell.header.ai_chip.text() == "Cloud AI on"
    ai.model_combo.setCurrentIndex(0)
    assert shell.header.ai_chip.text() == "Local AI ready"
    ai.model_combo.setCurrentIndex(2)
    assert shell.header.ai_chip.text() == "Local AI unavailable"


@pytest.mark.parametrize(
    ("worker", "ollama", "expected"),
    [
        ("ok", {"state": "ok", "models": ["phi3:mini:latest"]}, "Local AI ready"),
        ("error", {"state": "ok", "models": ["phi3:mini"]}, "Local AI unavailable"),
        ("ok", {"state": "error"}, "Local AI unavailable"),
        ("ok", {"state": "ok", "detail": "not needed"}, "Local AI unavailable"),
    ],
)
def test_status_check_decides_the_chip(nav, monkeypatch, worker, ollama, expected):
    from app.ui.pages import ai_analysis_page as page

    shell = nav.case_shell
    ai = shell.ai_page
    monkeypatch.setattr(page.get_config().ollama, "chat_connections", None)
    ai._model_selection = ("ollama", "phi3:mini")
    ai._on_status_checked({
        "case_id": ai._case_id, "Worker": {"state": worker}, "Ollama": ollama,
    })
    assert shell.header.ai_chip.text() == expected


def test_search_case_runs_the_query_on_files(nav, monkeypatch):
    _open(nav)
    shell = nav.case_shell
    ran = []
    monkeypatch.setattr(
        shell.artifacts_page, "_on_search",
        lambda: ran.append(shell.artifacts_page.query_edit.text()),
    )
    shell.search_case("wallet")
    assert shell.pages_stack.currentWidget() is shell.artifacts_page
    assert ran == ["wallet"]
