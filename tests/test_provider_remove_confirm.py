"""Removing an AI provider asks first."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.ui.pages import settings_page


@pytest.mark.parametrize(("answer", "left"), [("No", 2), ("Yes", 1)])
def test_provider_is_removed_only_after_yes(monkeypatch, answer, left):
    asked = []
    buttons = settings_page.QMessageBox.StandardButton
    monkeypatch.setattr(
        settings_page.QMessageBox, "question",
        lambda *args: asked.append(args[2]) or getattr(buttons, answer),
    )
    page = SimpleNamespace(
        _connection_index=1,
        _connections=[SimpleNamespace(id="local", name="Local"),
                      SimpleNamespace(id="x", name="Review provider")],
        connection_combo=MagicMock(),
        _select_connection=MagicMock(),
        _rebuild_model_tree=MagicMock(),
    )

    settings_page.SettingsPage._remove_connection(page)

    assert len(page._connections) == left
    assert "Review provider" in asked[0]
