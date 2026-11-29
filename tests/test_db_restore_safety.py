"""P01-05: isolated verification of safe database backup and restore.

Every fixture uses ``tmp_path``; the real %APPDATA% database is never opened.
``QT_QPA_PLATFORM=offscreen`` comes from ``tests/conftest.py``.
"""
from __future__ import annotations

import hashlib
import inspect
import sqlite3
import threading
from pathlib import Path

import pytest
from PySide6.QtCore import QThread
from PySide6.QtWidgets import QMessageBox

import app.config as config_module
import app.db.session as db_session
import app.ui.pages.tools_page as tools_page
from app.config import Config, database_path, set_data_dir
from app.ui import qt_threads
from app.ui.pages.tools_page import (
    DatabaseManagementDialog,
    DatabaseSafetyError,
    backup_sqlite_database,
    restore_database,
    verify_sqlite_database,
)

_SCHEMA = """
CREATE TABLE cases (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE evidence (
    id INTEGER PRIMARY KEY,
    case_id INTEGER REFERENCES cases(id),
    name TEXT NOT NULL,
    sha256 TEXT NOT NULL
);
CREATE TABLE evidence_hashes (
    id INTEGER PRIMARY KEY,
    evidence_id INTEGER REFERENCES evidence(id),
    value TEXT NOT NULL
);
CREATE TABLE custody_events (
    id INTEGER PRIMARY KEY,
    evidence_id INTEGER REFERENCES evidence(id),
    action TEXT NOT NULL
);
CREATE TABLE findings (
    id INTEGER PRIMARY KEY,
    case_id INTEGER REFERENCES cases(id),
    title TEXT NOT NULL
);
"""


def _write_database(path: Path, case_name: str, evidence_name: str, digest: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(_SCHEMA)
        conn.execute("INSERT INTO cases (id, name) VALUES (1, ?)", (case_name,))
        conn.execute(
            "INSERT INTO evidence (id, case_id, name, sha256) VALUES (1, 1, ?, ?)",
            (evidence_name, digest),
        )
        conn.execute(
            "INSERT INTO evidence_hashes (id, evidence_id, value) VALUES (1, 1, ?)",
            (digest,),
        )
        conn.execute(
            "INSERT INTO custody_events (id, evidence_id, action) VALUES (1, 1, 'acquired')"
        )
        conn.execute(
            "INSERT INTO findings (id, case_id, title) VALUES (1, 1, 'finding')"
        )
        conn.commit()
    finally:
        conn.close()


def _case_name(path: Path) -> str:
    conn = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    try:
        return conn.execute("SELECT name FROM cases WHERE id = 1").fetchone()[0]
    finally:
        conn.close()


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    """A throwaway data root with a populated live database and a backup file."""
    root = tmp_path / "data"
    root.mkdir()
    config = Config()
    set_data_dir(config, root)
    live = database_path(config)
    _write_database(live, "LIVE-CASE", "live.img", "a" * 64)

    backup_dir = tmp_path / "backups"
    backup_dir.mkdir()
    backup = backup_dir / "restore-source.db"
    _write_database(backup, "RESTORED-CASE", "restored.img", "b" * 64)

    monkeypatch.setattr(tools_page, "get_config", lambda: config)
    monkeypatch.setattr(config_module, "get_config", lambda: config)
    monkeypatch.setattr(db_session, "get_config", lambda: config)
    db_session.close_db()
    yield config, live, backup
    db_session.close_db()


def test_backup_uses_sqlite_backup_api_and_includes_wal_rows(tmp_path, isolated_db):
    """A backup taken while a writer holds WAL rows must contain those rows."""
    config, live, _ = isolated_db
    conn = sqlite3.connect(live)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "INSERT INTO cases (id, name) VALUES (2, 'WAL-COMMITTED')"
        )
        conn.commit()
        wal = live.with_name(live.name + "-wal")
        assert wal.exists()
        assert wal.stat().st_size > 0
        destination = tmp_path / "wal-backup.db"
        backup_sqlite_database(live, destination)
    finally:
        conn.close()

    report = verify_sqlite_database(destination)
    assert report["fingerprint"]["linkage_counts"]["cases"] == 2
    check = sqlite3.connect(destination)
    try:
        names = {row[0] for row in check.execute("SELECT name FROM cases")}
    finally:
        check.close()
    assert names == {"LIVE-CASE", "WAL-COMMITTED"}


def test_backup_rejects_invalid_sources_and_never_overwrites_live(tmp_path, isolated_db):
    _, live, _ = isolated_db
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not sqlite at all")
    destination = tmp_path / "should-not-exist.db"

    with pytest.raises(DatabaseSafetyError, match="Not an SQLite database"):
        backup_sqlite_database(junk, destination)
    assert not destination.exists()

    with pytest.raises(DatabaseSafetyError, match="onto itself"):
        backup_sqlite_database(live, live)
    assert _case_name(live) == "LIVE-CASE"


def test_verify_rejects_a_damaged_backup(tmp_path, isolated_db):
    _, _, backup = isolated_db
    damaged = tmp_path / "damaged.db"
    payload = backup.read_bytes()
    assert len(payload) > 4096
    damaged.write_bytes(payload[: len(payload) - 4096])  # chop off a whole page

    with pytest.raises(DatabaseSafetyError, match="Integrity check failed|malformed|corrupt"):
        verify_sqlite_database(damaged)


def test_restore_target_is_the_canonical_configured_database(isolated_db):
    config, live, backup = isolated_db
    decoy = live.parent / "decoy.db"
    _write_database(decoy, "DECOY", "decoy.img", "c" * 64)
    decoy_digest = _digest(decoy)
    source_digest = _digest(backup)

    result = restore_database(backup, config=config)

    assert result.target == live.resolve()
    assert _case_name(live) == "RESTORED-CASE"
    assert _digest(decoy) == decoy_digest
    assert _digest(backup) == source_digest  # source is never modified


def test_restore_refuses_live_source_and_non_sqlite_url(isolated_db):
    config, live, _ = isolated_db
    before = _digest(live)

    with pytest.raises(DatabaseSafetyError, match="live database"):
        restore_database(live, config=config)
    assert _digest(live) == before

    config.database.url = "postgresql://localhost/idfa"
    with pytest.raises(DatabaseSafetyError, match="Only the configured SQLite"):
        restore_database(live.parent / "anything.db", config=config)
    assert _digest(live) == before


def test_restore_creates_verified_recovery_copy_and_reopens(isolated_db):
    config, live, backup = isolated_db
    original_report = verify_sqlite_database(live)
    source_digest = _digest(backup)

    result = restore_database(backup, config=config)

    assert result.pre_restore_backup.is_file()
    assert verify_sqlite_database(result.pre_restore_backup)["fingerprint"] == (
        original_report["fingerprint"]
    )
    assert not list(live.parent.glob(".*restore-*.part"))
    assert _digest(backup) == source_digest

    # Simulate an application restart: a fresh engine/session must read the
    # restored rows, with no stale pooled connection from the old database.
    db_session.close_db()
    with db_session.session_scope() as session:
        from sqlalchemy import text

        row = session.execute(text("SELECT name FROM evidence WHERE id = 1")).first()
    assert row[0] == "restored.img"
    assert verify_sqlite_database(live)["fingerprint"] == result.fingerprint


def test_interrupted_restore_before_install_recovers(isolated_db, monkeypatch):
    config, live, backup = isolated_db
    original = verify_sqlite_database(live)["fingerprint"]
    real_replace = tools_page.os.replace
    calls: list[tuple[Path, Path]] = []

    def interrupt_install_rename(src, dst):
        calls.append((Path(src), Path(dst)))
        # 1 = safety copy, 2 = staged copy, 3 = install of the staged copy.
        if len(calls) == 3:
            raise OSError("simulated interruption")
        return real_replace(src, dst)

    monkeypatch.setattr(tools_page.os, "replace", interrupt_install_rename)

    with pytest.raises(DatabaseSafetyError, match="interrupted") as excinfo:
        restore_database(backup, config=config)

    message = str(excinfo.value)
    assert "Pre-restore backup:" in message
    assert verify_sqlite_database(live)["fingerprint"] == original
    assert _case_name(live) == "LIVE-CASE"
    assert len(calls) == 5  # safety copy, stage, failed install, rollback copy, rollback
    assert any(".rollback-" in src.name for src, _ in calls)
    assert not list(live.parent.glob(".*restore-*.part"))
    assert not list(live.parent.glob(".*rollback-*.part"))
    assert not list(live.parent.glob(".*backup-*.part"))

    db_session.close_db()
    assert _case_name(live) == "LIVE-CASE"


def test_interrupted_verification_after_install_rolls_back(isolated_db, monkeypatch):
    config, live, backup = isolated_db
    original = verify_sqlite_database(live)["fingerprint"]
    real_verify = tools_page.verify_sqlite_database
    calls = []

    def fail_installed_check(path):
        calls.append(Path(path).resolve())
        if len(calls) == 5 and calls[-1] == live.resolve():
            raise DatabaseSafetyError("simulated interruption after install")
        return real_verify(path)

    monkeypatch.setattr(tools_page, "verify_sqlite_database", fail_installed_check)

    with pytest.raises(DatabaseSafetyError, match="after installation") as excinfo:
        restore_database(backup, config=config)

    assert "restored automatically" in str(excinfo.value)
    assert verify_sqlite_database(live)["fingerprint"] == original
    assert _case_name(live) == "LIVE-CASE"
    db_session.close_db()
    assert _case_name(live) == "LIVE-CASE"


def test_restore_aborts_if_a_job_starts_while_staging(isolated_db, monkeypatch):
    config, live, backup = isolated_db
    original = verify_sqlite_database(live)["fingerprint"]
    real_check = tools_page._assert_no_active_threads
    calls = []

    def job_started_during_staging():
        calls.append(1)
        if len(calls) == 2:
            raise DatabaseSafetyError("job started during staging")
        return real_check()

    monkeypatch.setattr(tools_page, "_assert_no_active_threads", job_started_during_staging)

    with pytest.raises(DatabaseSafetyError, match="during staging"):
        restore_database(backup, config=config)

    assert len(calls) == 2
    assert verify_sqlite_database(live)["fingerprint"] == original
    assert _case_name(live) == "LIVE-CASE"
    recovery = list(live.parent.glob("*.pre-restore-*.db"))
    assert len(recovery) == 1
    assert verify_sqlite_database(recovery[0])["fingerprint"] == original
    assert not list(live.parent.glob(".*restore-*.part"))


def test_restore_button_never_uses_direct_file_copy():
    source = inspect.getsource(DatabaseManagementDialog._restore_database)
    assert "copy2" not in source
    assert "restore_database(" in source


def test_dialog_restore_warns_and_uses_safe_path(qt_app, isolated_db, monkeypatch):
    _, live, backup = isolated_db
    messages: list[tuple[str, str]] = []

    monkeypatch.setattr(
        tools_page.QFileDialog,
        "getOpenFileName",
        lambda *args, **kwargs: (str(backup), ""),
    )
    monkeypatch.setattr(
        tools_page.QMessageBox,
        "warning",
        lambda parent, title, text, *args, **kwargs: (
            messages.append((title, text)) or QMessageBox.StandardButton.Yes
        ),
    )
    monkeypatch.setattr(
        tools_page.QMessageBox,
        "information",
        lambda parent, title, text, *args, **kwargs: messages.append((title, text)),
    )
    monkeypatch.setattr(
        tools_page.QMessageBox,
        "critical",
        lambda parent, title, text, *args, **kwargs: messages.append((title, text)),
    )

    dialog = DatabaseManagementDialog()
    dialog._restore_database()

    assert any("restart IDFA" in text for _, text in messages)
    titles = [title for title, _ in messages]
    assert "Restore Failed" not in titles
    assert "Pre-restore backup:" in messages[-1][1]
    assert _case_name(live) == "RESTORED-CASE"


def test_dialog_refuses_restore_while_background_thread_runs(
    qt_app, isolated_db, monkeypatch
):
    _, _, backup = isolated_db

    class BusyThread(QThread):
        def __init__(self):
            super().__init__()
            self.release = threading.Event()

        def run(self):
            self.release.wait(5)

    thread = BusyThread()
    qt_threads.track(thread)
    thread.start()
    try:
        dialog = DatabaseManagementDialog()
        with pytest.raises(DatabaseSafetyError, match="background task"):
            dialog._assert_idle_for_restore()
    finally:
        thread.release.set()
        thread.wait(5000)

    # Once the tracked thread is stopped, restore is allowed again.
    result = tools_page.restore_database(backup, config=isolated_db[0])
    assert _case_name(result.target) == "RESTORED-CASE"
