"""A moved data folder must be complete and must stop pointing at the old one."""
import sqlite3

import pytest

from app.firstrun import MODE_MOVE, apply_data_dir, write_initial_config
from app.ui.pages import settings_page


def _make_case_database(path, stored_paths, report_path):
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("CREATE TABLE evidence (id INTEGER PRIMARY KEY, stored_path TEXT)")
        connection.execute("CREATE TABLE reports (id INTEGER PRIMARY KEY, file_path TEXT)")
        connection.executemany(
            "INSERT INTO evidence (stored_path) VALUES (?)", [(p,) for p in stored_paths]
        )
        connection.execute("INSERT INTO reports (file_path) VALUES (?)", (report_path,))
        connection.commit()
    finally:
        connection.close()


def _column(database, table, column):
    connection = sqlite3.connect(str(database))
    try:
        return [r[0] for r in connection.execute(f"SELECT {column} FROM {table} ORDER BY id")]
    finally:
        connection.close()


def _write(path, content=b"bytes"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_move_brings_reports_and_repoints_stored_files(config_home, data_dir, tmp_path):
    config = write_initial_config(data_dir)
    image = _write(data_dir / "cases" / "1" / "E001.img")
    pdf = _write(data_dir / "reports" / "1" / "report.pdf")
    _write(data_dir / "report_templates" / "house.json")
    outside = str(tmp_path / "usb" / "disk.img")
    database = data_dir / "idfa.db"
    _make_case_database(database, [str(image), outside, None], str(pdf))

    target = tmp_path / "moved"
    apply_data_dir(config, target, MODE_MOVE)

    assert (target / "reports" / "1" / "report.pdf").exists()
    assert (target / "report_templates" / "house.json").exists()
    assert _column(target / "idfa.db", "evidence", "stored_path") == [
        str(target / "cases" / "1" / "E001.img"),
        outside,
        None,
    ]
    assert _column(target / "idfa.db", "reports", "file_path") == [
        str(target / "reports" / "1" / "report.pdf")
    ]
    # The old folder stays usable as a backup.
    assert _column(database, "evidence", "stored_path")[0] == str(image)


def test_move_never_overwrites_another_database(config_home, data_dir, tmp_path):
    config = write_initial_config(data_dir)
    _make_case_database(data_dir / "idfa.db", [], "mine.pdf")
    other = tmp_path / "other"
    other.mkdir()
    _make_case_database(other / "idfa.db", [], "theirs.pdf")

    with pytest.raises(ValueError, match="already holds"):
        apply_data_dir(config, other, MODE_MOVE)

    assert _column(other / "idfa.db", "reports", "file_path") == ["theirs.pdf"]
    assert config.app.data_dir == data_dir.as_posix()


def test_settings_shows_the_new_folder_straight_away(
    qt_app, config_home, data_dir, tmp_path, monkeypatch
):
    write_initial_config(data_dir)
    target = tmp_path / "chosen"
    monkeypatch.setattr(settings_page.SettingsPage, "_update_services_timer", lambda self: None)
    monkeypatch.setattr(settings_page.QMessageBox, "information", lambda *a, **k: None)

    class _Chosen:
        def __init__(self, *args):
            pass

        def exec(self):
            return settings_page.QDialog.DialogCode.Accepted

        def selected_path(self):
            return target

        def selected_mode(self):
            return MODE_MOVE

    monkeypatch.setattr(settings_page, "ChangeDataFolderDialog", _Chosen)
    page = settings_page.SettingsPage()
    try:
        page._on_change_data_folder()
        assert page.data_dir_display.text() == target.as_posix()
    finally:
        page.close()
