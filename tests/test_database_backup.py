"""Backup must include recent work, and restore must not destroy it blindly."""
import sqlite3
from types import SimpleNamespace

import pytest


def _cases(path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return [row[0] for row in connection.execute("SELECT title FROM cases ORDER BY rowid")]
    finally:
        connection.close()


@pytest.fixture
def live_db(config_home, data_dir, monkeypatch):
    """A database whose newest rows exist only in the write-ahead log."""
    from PySide6.QtWidgets import QMessageBox

    from app.config import Config, database_path, get_config, save_config, set_data_dir

    save_config(set_data_dir(Config(), data_dir))
    path = database_path(get_config())
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")
    connection.execute("CREATE TABLE cases (title TEXT)")
    connection.execute("INSERT INTO cases VALUES ('recent case')")
    connection.commit()
    for name in ("information", "critical"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: None)
    yield SimpleNamespace(path=path, connection=connection)
    connection.close()


def test_tools_backup_includes_rows_still_in_the_log(qt_app, live_db, tmp_path):
    from app.ui.pages.tools_page import DatabaseManagementDialog

    dialog = DatabaseManagementDialog()
    target = tmp_path / "tools.db"
    dialog.backup_path.setText(str(target))
    dialog._backup_database()

    assert _cases(target) == ["recent case"]


def test_settings_backup_includes_rows_still_in_the_log(qt_app, live_db, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog

    from app.ui.pages.settings_page import SettingsPage

    target = tmp_path / "settings.db"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    SettingsPage._on_backup_db(None)

    assert _cases(target) == ["recent case"]


def test_restore_replaces_the_data_and_keeps_a_copy_of_what_was_there(live_db, tmp_path):
    from app.db.backup import backup_database, restore_database

    backup = tmp_path / "old.db"
    backup_database(backup)
    live_db.connection.execute("INSERT INTO cases VALUES ('added after backup')")
    live_db.connection.commit()

    safety = restore_database(backup)

    assert _cases(live_db.path) == ["recent case"]
    assert _cases(safety) == ["recent case", "added after backup"]


@pytest.mark.parametrize("content", [b"not a database", b""])
def test_restore_refuses_a_file_that_is_not_an_idfa_database(live_db, tmp_path, content):
    from app.db.backup import restore_database

    wrong = tmp_path / "wrong.db"
    wrong.write_bytes(content)

    with pytest.raises(ValueError):
        restore_database(wrong)
    assert _cases(live_db.path) == ["recent case"]


def test_backup_refuses_to_overwrite_the_live_database(live_db):
    from app.db.backup import backup_database

    with pytest.raises(ValueError):
        backup_database(live_db.path)
