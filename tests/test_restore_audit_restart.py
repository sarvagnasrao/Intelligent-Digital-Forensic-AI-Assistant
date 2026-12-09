"""A restore is recorded in the restored database and IDFA then closes."""
import json
import sqlite3

from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox


def test_restore_is_audited_and_closes_the_app(qt_app, config_home, data_dir, tmp_path,
                                               monkeypatch):
    from app.config import Config, database_path, get_config, save_config, set_data_dir
    from app.db import backup, session
    from app.ui.pages.tools_page import DatabaseManagementDialog

    save_config(set_data_dir(Config(), data_dir))
    monkeypatch.setattr(session, "_engine", None)
    monkeypatch.setattr(session, "_session_factory", None)
    session.init_db()
    source = tmp_path / "earlier.db"
    backup.backup_database(source)

    closed, shown = [], []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(source), ""))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a: shown.append(a[2]))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a: shown.append(a[2]))
    monkeypatch.setattr(QApplication, "closeAllWindows", lambda: closed.append(True))

    DatabaseManagementDialog()._restore_database()
    session.get_engine().dispose()

    connection = sqlite3.connect(database_path(get_config()))
    rows = connection.execute(
        "SELECT action, details_json FROM audit_events WHERE event_type = 'database'"
    ).fetchall()
    connection.close()
    assert [row[0] for row in rows] == ["restore"]
    assert json.loads(rows[0][1])["source"] == str(source)
    assert "close" in shown[0]
    assert closed == [True]
