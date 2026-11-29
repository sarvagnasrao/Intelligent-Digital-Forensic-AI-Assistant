"""Tools Page - system diagnostics and management."""
from __future__ import annotations

import os
import shutil
import sqlite3
import sys
import threading
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from PySide6.QtCore import QObject, Qt, QThread, Signal
from PySide6.QtGui import QFont, QStandardItem, QStandardItemModel, QTextCursor
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QTableView,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.config import SQLITE_PREFIX, database_path, get_config
from app.ui import qt_threads
from app.ui.base import ResponsivePage
from app.ui.theme.tokens import Color, Spacing, Typography

if TYPE_CHECKING:
    from app.db.session import session_scope


def _read_log_tail(path: Path, level: str) -> str:
    """Show the last 1000 lines, keeping traceback lines with their record."""
    with path.open("r", encoding="utf-8", errors="replace") as file:
        lines = deque(file, maxlen=1000)
    if level == "All":
        return "".join(lines)
    result = []
    include = False
    levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
    for line in lines:
        fields = line.split("|", 2)
        if len(fields) >= 3 and fields[1].strip() in levels:
            include = fields[1].strip() == level
        if include:
            result.append(line)
    return "".join(result)


def pyside_version() -> str:
    """Installed PySide6 and Qt versions.

    ``QApplication`` has no ``version`` attribute; the binding exposes its
    version on the package and Qt's on ``qVersion()``.
    """
    try:
        import PySide6
        from PySide6.QtCore import qVersion

        return f"{PySide6.__version__} (Qt {qVersion()})"
    except Exception:
        return "Unknown"


class DatabaseSafetyError(RuntimeError):
    """A backup or restore cannot be done without risking case data."""


@dataclass(frozen=True)
class RestoreResult:
    """Where a safe restore put the data, and how the operator can undo it."""

    target: Path
    source: Path
    pre_restore_backup: Path
    fingerprint: dict[str, Any]


_SQLITE_HEADER = b"SQLite format 3\x00"

# Tables that carry case/evidence relationships. A partial restore could leave
# the main file readable while silently breaking a chain of custody, so the
# staged copy is compared with the selected backup before it is installed.
_LINKAGE_TABLES = (
    "cases",
    "evidence",
    "evidence_hashes",
    "custody_events",
    "examination_jobs",
    "examination_results",
    "artifacts",
    "findings",
    "finding_artifact_links",
)


def _require_sqlite_file(path: Path) -> None:
    """Reject a non-database path before sqlite3 can create or corrupt a file."""
    if not path.is_file():
        raise DatabaseSafetyError(f"Not a file: {path}")
    with path.open("rb") as handle:
        if handle.read(len(_SQLITE_HEADER)) != _SQLITE_HEADER:
            raise DatabaseSafetyError(f"Not an SQLite database: {path}")


def _connect_readonly(path: Path) -> sqlite3.Connection:
    """Open a database read-only; never create a missing file."""
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=30.0)


def _fingerprint(connection: sqlite3.Connection) -> dict[str, Any]:
    """Describe the schema and evidence-link row counts of an open database."""
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    counts = {
        name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
        for name in _LINKAGE_TABLES
        if name in tables
    }
    triggers = connection.execute(
        "SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger'"
    ).fetchone()[0]
    return {"tables": tables, "linkage_counts": counts, "triggers": triggers}


def verify_sqlite_database(path: str | Path) -> dict[str, Any]:
    """Validate an SQLite file and return its integrity report and fingerprint."""
    candidate = Path(path).expanduser()
    _require_sqlite_file(candidate)
    try:
        connection = _connect_readonly(candidate)
    except sqlite3.DatabaseError as exc:
        raise DatabaseSafetyError(f"Cannot open {candidate}: {exc}") from exc
    try:
        try:
            integrity = [row[0] for row in connection.execute("PRAGMA integrity_check")]
        except sqlite3.DatabaseError as exc:
            raise DatabaseSafetyError(
                f"Integrity check failed for {candidate}: {exc}"
            ) from exc
        if integrity != ["ok"]:
            raise DatabaseSafetyError(
                "Integrity check failed for "
                f"{candidate}: {'; '.join(str(value) for value in integrity[:3])}"
            )
        violations = connection.execute("PRAGMA foreign_key_check").fetchall()
        if violations:
            raise DatabaseSafetyError(
                f"{candidate} has {len(violations)} broken foreign-key reference(s); "
                "refusing to use it as a backup"
            )
        return {
            "path": candidate,
            "size": candidate.stat().st_size,
            "fingerprint": _fingerprint(connection),
        }
    finally:
        connection.close()


def backup_sqlite_database(source: str | Path, destination: str | Path) -> Path:
    """Copy a live SQLite database through its backup API, including WAL rows.

    ``shutil.copy2`` can capture a database mid-write and misses committed rows
    that are still in the write-ahead log. ``Connection.backup`` produces a
    consistent snapshot while the application still has the file open.
    """
    origin = Path(source).expanduser().resolve()
    target = Path(destination).expanduser()
    _require_sqlite_file(origin)
    if target.resolve() == origin:
        raise DatabaseSafetyError("A database cannot be backed up onto itself")
    target.parent.mkdir(parents=True, exist_ok=True)

    # Write beside the destination first: an interrupted backup must not leave
    # a half-written file where a complete backup used to be.
    staging = target.with_name(f".{target.name}.backup-{uuid4().hex}.part")
    try:
        source_conn = _connect_readonly(origin)
        try:
            target_conn = sqlite3.connect(str(staging))
            try:
                source_conn.backup(target_conn)
            finally:
                target_conn.close()
        finally:
            source_conn.close()
        os.replace(staging, target)
    except sqlite3.DatabaseError as exc:
        raise DatabaseSafetyError(f"Could not back up {origin}: {exc}") from exc
    finally:
        _unlink_quietly(staging)
    return target


def _unlink_quietly(path: Path) -> None:
    with suppress(FileNotFoundError):
        path.unlink()


def _remove_wal_sidecars(path: Path) -> None:
    """Drop stale WAL/shared-memory files after the main file was replaced."""
    for suffix in ("-wal", "-shm"):
        _unlink_quietly(path.with_name(path.name + suffix))


def _assert_no_active_threads() -> None:
    """Refuse to restore while a page-owned background task can write to SQLite."""
    try:
        from app.ui import qt_threads

        running = qt_threads.alive()
    except Exception:
        running = []
    if running:
        raise DatabaseSafetyError(
            f"{len(running)} background task(s) are still running. "
            "Wait for them to finish before restoring."
        )


def _quiesce_database() -> None:
    """Close the app's engine so no pooled connection owns the database file."""
    from app.db.session import close_db, get_engine

    engine = get_engine()
    pool = getattr(engine, "pool", None)
    checked_out = getattr(pool, "checkedout", lambda: 0)
    try:
        count = int(checked_out())
    except Exception:
        count = 0
    if count:
        raise DatabaseSafetyError(
            f"{count} database connection(s) are still checked out. "
            "Finish the current work and restart IDFA before restoring."
        )
    close_db()


def _attempt_rollback(
    target: Path, safety_copy: Path, expected: dict[str, Any]
) -> bool:
    """Best-effort recovery from the verified pre-restore backup."""
    stage = target.with_name(f".{target.name}.rollback-{uuid4().hex}.part")
    try:
        backup_sqlite_database(safety_copy, stage)
        if verify_sqlite_database(stage)["fingerprint"] != expected:
            return False
        _remove_wal_sidecars(target)
        os.replace(stage, target)
        return verify_sqlite_database(target)["fingerprint"] == expected
    except Exception:
        return False
    finally:
        _unlink_quietly(stage)


def _recovery_message(recovered: bool, safety_copy: Path) -> str:
    outcome = (
        "The original database was restored automatically."
        if recovered
        else "AUTOMATIC ROLLBACK FAILED - restore the pre-restore backup manually."
    )
    return f"{outcome} Pre-restore backup: {safety_copy}"


def restore_database(backup_path: str | Path, config=None) -> RestoreResult:
    """Safely replace the live case database with a verified backup.

    Ordering is deliberate: validate the selected backup, quiesce in-process
    sessions, make and verify a pre-restore copy, build and verify a staged
    copy, then install it with one atomic rename. Any failure before the rename
    leaves the live file untouched; any failure after it triggers a rollback.
    The caller must restart the application before using the database again.
    """
    source = Path(backup_path).expanduser().resolve()
    active = config or get_config()
    if not active.database.url.startswith(SQLITE_PREFIX):
        raise DatabaseSafetyError("Only the configured SQLite database can be restored")
    target = database_path(active).expanduser().resolve()
    if not target.is_file():
        raise DatabaseSafetyError(f"Live database not found: {target}")
    if source == target:
        raise DatabaseSafetyError("The selected file is the live database; nothing to restore")
    sidecar_names = (target.name + "-wal", target.name + "-shm")
    if source.parent == target.parent and source.name in sidecar_names:
        raise DatabaseSafetyError("Select a database file, not a SQLite journal sidecar")

    source_report = verify_sqlite_database(source)
    _assert_no_active_threads()
    _quiesce_database()
    target_report = verify_sqlite_database(target)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    safety_copy = target.with_name(f"{target.stem}.pre-restore-{stamp}{target.suffix}")
    backup_sqlite_database(target, safety_copy)
    if verify_sqlite_database(safety_copy)["fingerprint"] != target_report["fingerprint"]:
        raise DatabaseSafetyError(
            "The pre-restore backup failed verification; the live database was not changed"
        )

    stage = target.with_name(f".{target.name}.restore-{uuid4().hex}.part")
    sidecars_removed = False
    try:
        backup_sqlite_database(source, stage)
        if verify_sqlite_database(stage)["fingerprint"] != source_report["fingerprint"]:
            raise DatabaseSafetyError("The staged copy does not match the selected backup")
        # Re-check immediately before discarding WAL sidecars: a job started
        # while the staging copy was built must not race the file replacement.
        _assert_no_active_threads()
        _remove_wal_sidecars(target)
        sidecars_removed = True
        os.replace(stage, target)
    except Exception as exc:
        _unlink_quietly(stage)
        if sidecars_removed:
            recovered = _attempt_rollback(target, safety_copy, target_report["fingerprint"])
            raise DatabaseSafetyError(
                f"Restore was interrupted: {exc}. "
                f"{_recovery_message(recovered, safety_copy)}"
            ) from exc
        raise

    try:
        installed = verify_sqlite_database(target)
        if installed["fingerprint"] != source_report["fingerprint"]:
            raise DatabaseSafetyError("The restored database failed post-install verification")
    except Exception as exc:
        recovered = _attempt_rollback(target, safety_copy, target_report["fingerprint"])
        raise DatabaseSafetyError(
            f"Restore failed after installation: {exc}. "
            f"{_recovery_message(recovered, safety_copy)}"
        ) from exc
    finally:
        _unlink_quietly(stage)

    return RestoreResult(
        target=target,
        source=source,
        pre_restore_backup=safety_copy,
        fingerprint=installed["fingerprint"],
    )


class ToolsPage(ResponsivePage):
    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent=parent)

    def _setup_layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.LG)

        # Header with title and primary action
        header = QHBoxLayout()
        title = QLabel("Tools & Diagnostics")
        title.setFont(QFont(Typography.FONT_FAMILY, Typography.HEADING_LG[0], Typography.HEADING_LG[1]))
        header.addWidget(title)
        header.addStretch()

        self.diagnostics_btn = QPushButton("Run Full Diagnostics")
        self.diagnostics_btn.clicked.connect(self.run_diagnostics)
        header.addWidget(self.diagnostics_btn)

        # Cancellation is explicit, not a second click on a disabled button.
        self.cancel_diagnostics_btn = QPushButton("Cancel diagnostics")
        self.cancel_diagnostics_btn.setProperty("secondary", True)
        self.cancel_diagnostics_btn.setEnabled(False)
        self.cancel_diagnostics_btn.setToolTip(
            "Stop the current run after the check in progress finishes."
        )
        self.cancel_diagnostics_btn.clicked.connect(self.cancel_diagnostics)
        header.addWidget(self.cancel_diagnostics_btn)

        layout.addLayout(header)

        # Secondary actions open the dedicated tool dialogs. They sit on their
        # own row so the title bar never crowds the primary action.
        actions = QHBoxLayout()
        actions.setSpacing(Spacing.SM)

        self.db_mgmt_btn = QPushButton("Database Management")
        self.db_mgmt_btn.setProperty("secondary", True)
        self.db_mgmt_btn.clicked.connect(self._open_db_management)
        actions.addWidget(self.db_mgmt_btn)

        self.cache_mgmt_btn = QPushButton("Cache Management")
        self.cache_mgmt_btn.setProperty("secondary", True)
        self.cache_mgmt_btn.clicked.connect(self._open_cache_management)
        actions.addWidget(self.cache_mgmt_btn)

        self.logs_btn = QPushButton("View Logs")
        self.logs_btn.setProperty("secondary", True)
        self.logs_btn.clicked.connect(self._open_logs)
        actions.addWidget(self.logs_btn)

        self.sysinfo_btn = QPushButton("System Info")
        self.sysinfo_btn.setProperty("secondary", True)
        self.sysinfo_btn.clicked.connect(self._open_sysinfo)
        actions.addWidget(self.sysinfo_btn)

        actions.addStretch()
        layout.addLayout(actions)

        # Tab widget for different tool categories
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        # Diagnostics Tab
        self.diag_tab = QWidget()
        diag_layout = QVBoxLayout(self.diag_tab)
        diag_layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        diag_layout.setSpacing(Spacing.MD)

        # Service status table
        self.diag_table = QTableView()
        self.diag_model = QStandardItemModel()
        self.diag_model.setHorizontalHeaderLabels(["Service", "Status", "Details", "Actions"])
        self.diag_table.setModel(self.diag_model)
        self.diag_table.verticalHeader().setVisible(False)
        header_view = self.diag_table.horizontalHeader()
        header_view.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        header_view.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.diag_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.diag_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.diag_table.setAlternatingRowColors(True)
        self.diag_table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.diag_table.setShowGrid(False)
        diag_layout.addWidget(self.diag_table, 1)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.hide()
        diag_layout.addWidget(self.progress_bar)

        # Status label
        self.status_label = QLabel("Run diagnostics to check service and tool availability.")
        self.status_label.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()}; font-size: {Typography.BODY_SM[0]}px;")
        diag_layout.addWidget(self.status_label)

        self.tabs.addTab(self.diag_tab, "Diagnostics")

        # Database Tab
        self.db_tab = QWidget()
        db_layout = QVBoxLayout(self.db_tab)
        db_layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        db_layout.setSpacing(Spacing.MD)

        db_info = QLabel(
            "Back up, restore, or run maintenance on the local SQLite case database. "
            "These operations open the database management dialog."
        )
        db_info.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        db_info.setWordWrap(True)
        db_layout.addWidget(db_info)

        db_btn_row = QHBoxLayout()
        db_btn_row.setSpacing(Spacing.SM)
        db_backup_btn = QPushButton("Backup Database")
        db_backup_btn.clicked.connect(self._open_db_management)
        db_btn_row.addWidget(db_backup_btn)

        db_restore_btn = QPushButton("Restore Database")
        db_restore_btn.setProperty("secondary", True)
        db_restore_btn.clicked.connect(self._open_db_management)
        db_btn_row.addWidget(db_restore_btn)

        db_maint_btn = QPushButton("Maintenance (VACUUM/ANALYZE)")
        db_maint_btn.setProperty("secondary", True)
        db_maint_btn.clicked.connect(self._open_db_management)
        db_btn_row.addWidget(db_maint_btn)
        db_btn_row.addStretch()
        db_layout.addLayout(db_btn_row)

        db_layout.addStretch()

        self.tabs.addTab(self.db_tab, "Database")

        # Cache Tab
        self.cache_tab = QWidget()
        cache_layout = QVBoxLayout(self.cache_tab)
        cache_layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        cache_layout.setSpacing(Spacing.MD)

        cache_info = QLabel("Review and clear temporary files stored by the application.")
        cache_info.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        cache_info.setWordWrap(True)
        cache_layout.addWidget(cache_info)

        self.cache_size_label = QLabel("Calculating cache size...")
        self.cache_size_label.setFont(
            QFont(Typography.FONT_FAMILY, Typography.BODY_MD[0], Typography.BODY_MD[1])
        )
        cache_layout.addWidget(self.cache_size_label)

        cache_btn_row = QHBoxLayout()
        cache_btn_row.setSpacing(Spacing.SM)
        self.clear_cache_btn = QPushButton("Clear All Cache")
        self.clear_cache_btn.setProperty("danger", True)
        self.clear_cache_btn.clicked.connect(self._clear_cache)
        cache_btn_row.addWidget(self.clear_cache_btn)

        cache_refresh_btn = QPushButton("Refresh Stats")
        cache_refresh_btn.setProperty("secondary", True)
        cache_refresh_btn.clicked.connect(self._refresh_cache_info)
        cache_btn_row.addWidget(cache_refresh_btn)
        cache_btn_row.addStretch()
        cache_layout.addLayout(cache_btn_row)

        cache_layout.addStretch()

        self.tabs.addTab(self.cache_tab, "Cache")

        # Logs Tab
        self.logs_tab = QWidget()
        logs_layout = QVBoxLayout(self.logs_tab)
        logs_layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        logs_layout.setSpacing(Spacing.MD)

        logs_top_row = QHBoxLayout()
        logs_top_row.setSpacing(Spacing.SM)
        refresh_logs_btn = QPushButton("Refresh Logs")
        refresh_logs_btn.setProperty("secondary", True)
        refresh_logs_btn.clicked.connect(self._refresh_logs)
        logs_top_row.addWidget(refresh_logs_btn)

        self.log_filter = QComboBox()
        self.log_filter.addItems(["All", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
        self.log_filter.setToolTip("Filter the last 1,000 log lines by severity.")
        self.log_filter.setMinimumWidth(140)
        self.log_filter.currentTextChanged.connect(self._filter_logs)
        logs_top_row.addWidget(self.log_filter)
        logs_top_row.addStretch()
        logs_layout.addLayout(logs_top_row)

        self.logs_text = QTextEdit()
        self.logs_text.setReadOnly(True)
        self.logs_text.setFont(QFont("Consolas", 10))
        self.logs_text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.logs_text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        logs_layout.addWidget(self.logs_text, 1)

        self.tabs.addTab(self.logs_tab, "Logs")

        # System Info Tab
        self.sysinfo_tab = QWidget()
        sysinfo_layout = QVBoxLayout(self.sysinfo_tab)
        sysinfo_layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        sysinfo_layout.setSpacing(Spacing.MD)

        sysinfo_top_row = QHBoxLayout()
        sysinfo_top_row.setSpacing(Spacing.SM)
        refresh_sysinfo_btn = QPushButton("Refresh System Info")
        refresh_sysinfo_btn.setProperty("secondary", True)
        refresh_sysinfo_btn.clicked.connect(self._refresh_sysinfo)
        sysinfo_top_row.addWidget(refresh_sysinfo_btn)
        sysinfo_top_row.addStretch()
        sysinfo_layout.addLayout(sysinfo_top_row)

        self.sysinfo_text = QTextEdit()
        self.sysinfo_text.setReadOnly(True)
        self.sysinfo_text.setFont(QFont("Consolas", 10))
        self.sysinfo_text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        sysinfo_layout.addWidget(self.sysinfo_text, 1)

        self.tabs.addTab(self.sysinfo_tab, "System Info")

        # Status bar at bottom
        self.status_bar = QLabel("Ready")
        self.status_bar.setObjectName("ToolStatusBar")
        layout.addWidget(self.status_bar)

        self._refresh_cache_info()
        self._refresh_sysinfo()
        self._refresh_logs()

    def _open_db_management(self):
        dialog = DatabaseManagementDialog(self)
        dialog.exec()

    def _open_cache_management(self):
        dialog = CacheManagementDialog(self)
        dialog.exec()

    def _open_logs(self):
        dialog = LogViewerDialog(self)
        dialog.exec()

    def _open_sysinfo(self):
        dialog = SystemInfoDialog(self)
        dialog.exec()

    def run_diagnostics(self):
        # One run at a time: Qt aborts when a running thread is destroyed, so a
        # second start must never replace an in-flight thread.
        if getattr(self, "_thread", None) is not None:
            return
        self.diag_model.removeRows(0, self.diag_model.rowCount())
        self.progress_bar.show()
        self.diagnostics_btn.setEnabled(False)
        self.cancel_diagnostics_btn.setEnabled(True)
        self.status_label.setText("Running diagnostics...")

        self._worker = DiagnosticWorker()
        self._thread = DiagnosticThread(self._worker)
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        # Connect to bound methods, not lambdas: PySide6 invokes a bare Python
        # callable in the *emitting* thread, which would update widgets off the
        # GUI thread. Bound slots are queued to the page's thread as intended.
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.cancelled.connect(self._on_cancelled)
        for signal in (self._worker.finished, self._worker.cancelled):
            signal.connect(self._thread.quit)
            signal.connect(self._worker.deleteLater)
        thread = self._thread
        thread.finished.connect(self._on_diagnostics_thread_finished)
        thread.finished.connect(thread.deleteLater)
        # Register with the single shutdown registry so closing the window
        # cancels and joins this thread like every other page-owned thread.
        qt_threads.track(thread)
        thread.start()

    def _on_diagnostics_thread_finished(self):
        self._thread = None
        self._worker = None
        self.diagnostics_btn.setEnabled(True)
        self.cancel_diagnostics_btn.setEnabled(False)

    def cancel_diagnostics(self):
        """Ask the worker to stop after the check currently in progress."""
        worker = getattr(self, "_worker", None)
        if worker is None:
            return
        worker.request_stop()
        self.status_label.setText("Cancelling diagnostics…")
        self.status_bar.setText("Cancelling diagnostics…")
        self.cancel_diagnostics_btn.setEnabled(False)

    def shutdown(self) -> None:
        """Cancel diagnostics and join the thread before Qt tears it down."""
        try:
            worker = getattr(self, "_worker", None)
            if worker is not None:
                worker.request_stop()
            thread = getattr(self, "_thread", None)
            if thread is not None:
                qt_threads.stop(thread, wait_ms=3000)
            self.progress_bar.hide()
            self.diagnostics_btn.setEnabled(True)
            self.cancel_diagnostics_btn.setEnabled(False)
        except RuntimeError:
            # Widgets can already be under deletion during close; shutdown must
            # not turn a clean exit into an exception dialog.
            pass

    def _on_progress(self, message: str):
        self.status_label.setText(message)
        self.status_bar.setText(message)

    def _on_finished(self, results: list):
        self._show_diagnostics_results(results, "Diagnostics complete")
        self.status_label.setToolTip("")

    def _on_cancelled(self, results: list):
        self._show_diagnostics_results(results, "Diagnostics cancelled")
        self.status_label.setToolTip(
            "Only checks finished before cancellation are shown."
        )

    def _show_diagnostics_results(self, results: list, status_text: str):
        self.progress_bar.hide()
        self.diagnostics_btn.setEnabled(True)
        self.cancel_diagnostics_btn.setEnabled(False)
        self.status_label.setText(status_text)
        self.status_bar.setText(status_text)

        self.diag_model.removeRows(0, self.diag_model.rowCount())
        for name, status, details in results:
            row = [
                QStandardItem(name),
                QStandardItem("✅ OK" if status else "❌ Unavailable"),
                QStandardItem(details),
                QStandardItem(""),
            ]
            for item in row:
                item.setEditable(False)
                item.setToolTip(item.text())
            self.diag_model.appendRow(row)

        # Resize after populating: Qt's content sizing can otherwise retain the
        # narrow widths calculated for the initially empty model.
        for column in (0, 1):
            self.diag_table.resizeColumnToContents(column)
            widest = max(
                (self.diag_table.fontMetrics().horizontalAdvance(
                    self.diag_model.item(row, column).text()
                )
                 for row in range(self.diag_model.rowCount())),
                default=0,
            )
            self.diag_table.setColumnWidth(
                column, max(self.diag_table.columnWidth(column), widest + 32)
            )

    def _refresh_cache_info(self):
        try:
            config = get_config()
            cache_dir = Path(config.app.data_dir) / "cache"
            if cache_dir.exists():
                total_size = sum(f.stat().st_size for f in cache_dir.rglob("*") if f.is_file())
                file_count = sum(1 for f in cache_dir.rglob("*") if f.is_file())
                self.cache_size_label.setText(
                    f"Cache Size: {self._format_size(total_size)} | Files: {file_count}"
                )
            else:
                self.cache_size_label.setText("Cache Size: 0 B | Files: 0")
        except Exception as e:
            message = f"Error: {e} — press Refresh Stats to retry"
            self.cache_size_label.setText(message)
            self.status_bar.setText(message)

    @staticmethod
    def _format_size(bytes_val):
        for unit in ["B", "KB", "MB", "GB"]:
            if bytes_val < 1024:
                return f"{bytes_val:.1f} {unit}"
            bytes_val /= 1024
        return f"{bytes_val:.1f} TB"

    def _clear_cache(self):
        reply = QMessageBox.question(
            self,
            "Clear Cache",
            "Are you sure you want to clear all cached data?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            config = get_config()
            cache_dir = Path(config.app.data_dir) / "cache"
            if cache_dir.exists():
                shutil.rmtree(cache_dir)
            cache_dir.mkdir(parents=True, exist_ok=True)
            QMessageBox.information(self, "Success", "Cache cleared successfully")
            self._refresh_cache_info()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to clear cache: {e}")

    def _refresh_logs(self):
        try:
            config = get_config()
            log_path = Path(config.app.logs_dir) / "idfa.log"
            if log_path.exists():
                self.logs_text.setPlainText(_read_log_tail(log_path, self.log_filter.currentText()))
                self.logs_text.moveCursor(QTextCursor.MoveOperation.End)
            else:
                self.logs_text.setPlainText("Log file not found")
        except Exception as e:
            message = f"Error loading logs: {e} — press Refresh Logs to retry"
            self.logs_text.setPlainText(message)
            self.status_bar.setText(message)

    def _filter_logs(self, level: str):
        self._refresh_logs()

    def _refresh_sysinfo(self):
        try:
            import platform
            import psutil

            info = [
                f"OS: {platform.system()} {platform.release()} ({platform.version()})",
                f"Architecture: {platform.machine()}",
                f"Processor: {platform.processor()}",
                f"Python: {sys.version.split()[0]}",
                f"PySide6: {self._get_pyside_version()}",
                f"CPU Cores: {psutil.cpu_count(logical=True)}",
                f"Memory: {psutil.virtual_memory().total / (1024**3):.1f} GB",
                f"Disk: {shutil.disk_usage(get_config().app.data_dir).total / (1024**3):.1f} GB",
            ]

            try:
                import pytsk3
                info.append("pytsk3: Available")
            except ImportError:
                info.append("pytsk3: Not installed (disk examination unavailable)")

            try:
                import pyewf
                info.append("pyewf: Available")
            except ImportError:
                info.append("pyewf: Not installed (E01 images unsupported)")

            self.sysinfo_text.setPlainText("\n".join(info))
        except Exception as e:
            message = f"Error: {e} — press Refresh System Info to retry"
            self.sysinfo_text.setPlainText(message)
            self.status_bar.setText(message)

    def _get_pyside_version(self):
        return pyside_version()


class DiagnosticThread(QThread):
    """Diagnostics thread with a cancellation hook for :func:`qt_threads.stop`.

    ``quit()`` cannot interrupt the worker's ``run()`` slot, so the registry's
    ``stop()`` calls ``request_stop()`` first and only then waits.
    """

    def __init__(self, worker: DiagnosticWorker):
        super().__init__()
        self._worker = worker

    def request_stop(self):
        self._worker.request_stop()


class DiagnosticWorker(QObject):
    """Background worker for running diagnostics."""
    progress = Signal(str)
    finished = Signal(list)
    cancelled = Signal(list)

    def __init__(self):
        super().__init__()
        # Set from the GUI thread; checked between checks in the worker thread.
        self._cancel = threading.Event()

    def request_stop(self):
        """Ask the run to stop after the check in progress. Safe from any thread."""
        self._cancel.set()

    def run(self):
        checks = [
            ("Database", self._check_database),
            ("Data folder", self._check_data_folder),
            ("PySide6", self._check_pyside6),
            ("Forensic Worker", self._check_worker),
            ("pytsk3", self._check_ptsk3),
            ("EWF images (pyewf)", self._check_pyewf),
            ("Ollama", self._check_ollama),
            ("Embedding model", self._check_embeddings),
            ("Qdrant", self._check_qdrant),
            ("ReportLab", self._check_reportlab),
            ("Disk Space", self._check_disk_space),
        ]

        results = []
        for name, check_func in checks:
            if self._cancel.is_set():
                # Report the checks that did finish instead of pretending the
                # run succeeded or silently dropping the partial results.
                self.cancelled.emit(results)
                return
            self.progress.emit(f"Checking {name}...")
            try:
                result = check_func()
                results.append((name, *result))
            except Exception as e:
                results.append((name, False, f"Error: {e}"))
            self.progress.emit(f"Done: {name}")

        self.finished.emit(results)

    def _check_database(self):
        try:
            from app.db.session import init_db, get_engine
            from sqlalchemy import text
            engine = get_engine()
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True, "SQLite connected and accessible"
        except Exception as e:
            return False, f"Database error: {e}"

    def _check_pyside6(self):
        try:
            version = pyside_version()
            if version == "Unknown":
                return False, "PySide6 is installed but its version is unknown"
            return True, f"PySide6 {version}"
        except Exception as e:
            return False, str(e)

    def _check_worker(self):
        try:
            import httpx
            config = get_config()
            response = httpx.get(f"{config.worker.url}/health", timeout=5.0)
            if response.status_code == 200:
                data = response.json()
                return True, f"Worker healthy: {data}"
            return False, f"Worker returned {response.status_code}"
        except Exception as e:
            return False, f"Worker unreachable: {e}"

    def _check_ptsk3(self):
        """pytsk3 runs inside the GUI process now, so check the import."""
        try:
            import pytsk3
            return True, f"pytsk3 {getattr(pytsk3, '__version__', 'available')}"
        except ImportError:
            return False, "pytsk3 is not installed: pip install pytsk3"

    def _check_pyewf(self):
        """EWF (E01) support is optional and comes from ``libewf-python``."""
        try:
            import pyewf
            version = getattr(pyewf, "__version__", "available")
            return True, f"pyewf {version} (E01 images supported)"
        except ImportError:
            return False, "pyewf is not installed: pip install libewf-python"

    def _check_data_folder(self):
        """The data folder holds the database, evidence and vector store."""
        try:
            from app.config import check_data_folder

            config = get_config()
            usable, reason = check_data_folder(config.app.data_dir)
            return usable, config.app.data_dir if usable else f"{config.app.data_dir}: {reason}"
        except Exception as e:
            return False, str(e)

    def _check_ollama(self):
        try:
            import httpx
            config = get_config()
            response = httpx.get(f"{config.ollama.host}/api/tags", timeout=5.0)
            if response.status_code == 200:
                models = response.json().get("models", [])
                model_names = [m["name"] for m in models]
                return True, f"Ollama running with {len(model_names)} model(s): {', '.join(model_names)}"
            return False, f"Ollama returned {response.status_code}"
        except Exception as e:
            return False, f"Ollama unreachable: {e}"

    def _check_embeddings(self):
        """Semantic search needs the embedding model pulled in Ollama."""
        try:
            import httpx
            from app.ai.embeddings import model_id

            config = get_config()
            response = httpx.get(f"{config.ollama.host}/api/tags", timeout=5.0)
            if response.status_code != 200:
                return False, f"Ollama returned {response.status_code}; cannot verify {model_id()}"
            names = [m.get("name", "") for m in response.json().get("models", [])]
            found = any(name == model_id() or name.startswith(f"{model_id()}:") for name in names)
            if found:
                return True, f"{model_id()} available ({config.qdrant.vector_size}-dim vectors)"
            return False, (
                f"{model_id()} is not pulled: run \"ollama pull {model_id()}\" "
                "to enable semantic search"
            )
        except Exception as e:
            return False, f"Embedding check failed: {e}"

    def _check_qdrant(self):
        try:
            import httpx
            config = get_config()
            response = httpx.get(f"{config.qdrant.url}/healthz", timeout=5.0)
            if response.status_code == 200:
                return True, f"Qdrant healthy at {config.qdrant.url}"
            return False, f"Qdrant returned {response.status_code}"
        except Exception as e:
            return False, f"Qdrant unreachable: {e}"

    def _check_reportlab(self):
        try:
            import reportlab
            return True, f"ReportLab {reportlab.Version}"
        except Exception as e:
            return False, str(e)

    def _check_disk_space(self):
        try:
            import shutil
            data_dir = get_config().app.data_dir
            total, used, free = shutil.disk_usage(data_dir)
            free_gb = free / (1024**3)
            total_gb = total / (1024**3)
            return free_gb > 1, f"Data drive: {free_gb:.1f}GB free of {total_gb:.1f}GB"
        except Exception as e:
            return False, f"Disk check failed: {e}"


class DatabaseManagementDialog(QDialog):
    """Dialog for database management operations."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Database Management")
        self.setModal(True)
        self.resize(640, 520)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.MD)

        header = QVBoxLayout()
        header.setSpacing(Spacing.XS)
        title = QLabel("Database Management")
        title.setFont(
            QFont(Typography.FONT_FAMILY, Typography.HEADING_MD[0], Typography.HEADING_MD[1])
        )
        header.addWidget(title)

        subtitle = QLabel("Back up, restore, and maintain the local SQLite case database.")
        subtitle.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        subtitle.setWordWrap(True)
        header.addWidget(subtitle)
        layout.addLayout(header)

        # Backup section
        backup_group = QGroupBox("Backup && Restore")
        backup_layout = QVBoxLayout(backup_group)
        backup_layout.setContentsMargins(Spacing.MD, Spacing.LG, Spacing.MD, Spacing.MD)
        backup_layout.setSpacing(Spacing.MD)

        path_label = QLabel("Backup File")
        path_label.setProperty("fieldLabel", True)
        backup_layout.addWidget(path_label)

        backup_row = QHBoxLayout()
        backup_row.setSpacing(Spacing.SM)
        self.backup_path = QLineEdit()
        self.backup_path.setPlaceholderText("Choose a destination file for the backup...")
        self.backup_path.setReadOnly(True)
        backup_row.addWidget(self.backup_path, 1)

        browse_btn = QPushButton("Browse...")
        browse_btn.setProperty("secondary", True)
        browse_btn.clicked.connect(self._browse_backup)
        backup_row.addWidget(browse_btn)
        backup_layout.addLayout(backup_row)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(Spacing.SM)
        backup_btn = QPushButton("Backup Database")
        backup_btn.clicked.connect(self._backup_database)
        btn_row.addWidget(backup_btn)

        self.restore_btn = QPushButton("Restore Database")
        self.restore_btn.setProperty("secondary", True)
        self.restore_btn.setToolTip(
            "Restores only from a verified backup and requires an application restart."
        )
        self.restore_btn.clicked.connect(self._restore_database)
        btn_row.addWidget(self.restore_btn)
        btn_row.addStretch()
        backup_layout.addLayout(btn_row)

        restore_note = QLabel(
            "Restore first makes and verifies a recovery copy of the live database, "
            "then installs a verified staged copy. Close and restart IDFA before "
            "using the restored database."
        )
        restore_note.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        restore_note.setWordWrap(True)
        backup_layout.addWidget(restore_note)

        layout.addWidget(backup_group)

        # Maintenance section
        maint_group = QGroupBox("Maintenance")
        maint_layout = QVBoxLayout(maint_group)
        maint_layout.setContentsMargins(Spacing.MD, Spacing.LG, Spacing.MD, Spacing.MD)
        maint_layout.setSpacing(Spacing.MD)

        maint_info = QLabel("Compact and re-index the database to improve query performance.")
        maint_info.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        maint_info.setWordWrap(True)
        maint_layout.addWidget(maint_info)

        maint_btn_row = QHBoxLayout()
        maint_btn_row.setSpacing(Spacing.SM)
        vacuum_btn = QPushButton("VACUUM")
        vacuum_btn.setProperty("secondary", True)
        vacuum_btn.clicked.connect(self._vacuum_db)
        maint_btn_row.addWidget(vacuum_btn)

        analyze_btn = QPushButton("ANALYZE")
        analyze_btn.setProperty("secondary", True)
        analyze_btn.clicked.connect(self._analyze_db)
        maint_btn_row.addWidget(analyze_btn)
        maint_btn_row.addStretch()
        maint_layout.addLayout(maint_btn_row)

        layout.addWidget(maint_group)
        layout.addStretch()

        # Buttons
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def _browse_backup(self):
        path, _ = QFileDialog.getSaveFileName(self, "Backup Database", "idfa_backup.db", "SQLite (*.db *.sqlite)")
        if path:
            self.backup_path.setText(path)

    def _backup_database(self):
        path = self.backup_path.text().strip()
        if not path:
            QMessageBox.warning(self, "No Path", "Please select a backup file path.")
            return
        try:
            saved = backup_sqlite_database(database_path(get_config()), Path(path))
            verify_sqlite_database(saved)
            QMessageBox.information(
                self, "Success", f"Verified backup written to {saved}"
            )
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Backup failed: {e}")

    def _assert_idle_for_restore(self):
        """Block restore while this page or another page can still write to SQLite."""
        page = self.parent()
        thread = getattr(page, "_thread", None)
        if thread is not None:
            try:
                running = thread.isRunning()
            except RuntimeError:
                running = False
            if running:
                raise DatabaseSafetyError(
                    "Diagnostics are still running. Wait for them to finish before restoring."
                )
        _assert_no_active_threads()

    def _restore_database(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Restore Database", "", "SQLite (*.db *.sqlite)"
        )
        if not path:
            return
        try:
            self._assert_idle_for_restore()
        except DatabaseSafetyError as e:
            QMessageBox.warning(
                self, "Restore Not Available",
                f"{e}\nClose and restart IDFA, then try again.",
            )
            return

        reply = QMessageBox.warning(
            self, "Confirm Restore",
            "This replaces the live case database. A verified recovery copy will "
            "be made first. Close and restart IDFA before using the restored data. "
            "Continue?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            result = restore_database(Path(path), config=get_config())
        except Exception as e:
            QMessageBox.critical(
                self, "Restore Failed",
                f"{e}\nNo unverified data was installed. Close and restart IDFA, "
                "and keep the pre-restore backup if one was reported.",
            )
            return
        QMessageBox.information(
            self, "Restore Complete",
            f"Database restored from a verified backup.\n"
            f"Pre-restore backup: {result.pre_restore_backup}\n"
            f"Close and restart IDFA before using the case database again.",
        )

    def _vacuum_db(self):
        try:
            from app.db.session import get_engine
            from sqlalchemy import text
            engine = get_engine()
            with engine.connect() as conn:
                conn.execute(text("VACUUM"))
            QMessageBox.information(self, "Success", "Database vacuumed successfully")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Vacuum failed: {e}")

    def _analyze_db(self):
        try:
            from app.db.session import get_engine
            from sqlalchemy import text
            engine = get_engine()
            with engine.connect() as conn:
                conn.execute(text("ANALYZE"))
            QMessageBox.information(self, "Success", "Database analyzed successfully")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Analyze failed: {e}")


class CacheManagementDialog(QDialog):
    """Dialog for cache management."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Cache Management")
        self.setModal(True)
        self.resize(520, 360)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.MD)

        header = QVBoxLayout()
        header.setSpacing(Spacing.XS)
        title = QLabel("Cache Management")
        title.setFont(
            QFont(Typography.FONT_FAMILY, Typography.HEADING_MD[0], Typography.HEADING_MD[1])
        )
        header.addWidget(title)

        subtitle = QLabel("Review and clear temporary files stored by the application.")
        subtitle.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        subtitle.setWordWrap(True)
        header.addWidget(subtitle)
        layout.addLayout(header)

        # Cache info
        info_group = QGroupBox("Cache Information")
        info_layout = QVBoxLayout(info_group)
        info_layout.setContentsMargins(Spacing.MD, Spacing.LG, Spacing.MD, Spacing.MD)
        info_layout.setSpacing(Spacing.SM)

        self.cache_size_label = QLabel("Cache Size: calculating...")
        self.cache_size_label.setFont(
            QFont(Typography.FONT_FAMILY, Typography.BODY_MD[0], Typography.BODY_MD[1])
        )
        info_layout.addWidget(self.cache_size_label)

        self.cache_count_label = QLabel("Files: calculating...")
        self.cache_count_label.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        info_layout.addWidget(self.cache_count_label)

        layout.addWidget(info_group)
        layout.addStretch()

        # Actions
        btn_row = QHBoxLayout()
        btn_row.setSpacing(Spacing.SM)
        clear_btn = QPushButton("Clear All Cache")
        clear_btn.setProperty("danger", True)
        clear_btn.clicked.connect(self._clear_cache)
        btn_row.addWidget(clear_btn)

        refresh_btn = QPushButton("Refresh Info")
        refresh_btn.setProperty("secondary", True)
        refresh_btn.clicked.connect(self._refresh_info)
        btn_row.addWidget(refresh_btn)
        btn_row.addStretch()
        layout.addLayout(btn_row)

        # Buttons
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

        # Initial load
        self._refresh_info()

    def _refresh_info(self):
        try:
            from app.config import get_config
            config = get_config()
            cache_dir = Path(config.app.data_dir) / "cache"
            if cache_dir.exists():
                total_size = sum(f.stat().st_size for f in cache_dir.rglob("*") if f.is_file())
                file_count = sum(1 for f in cache_dir.rglob("*") if f.is_file())
                self.cache_size_label.setText(f"Cache Size: {self._format_size(total_size)}")
                self.cache_count_label.setText(f"Files: {file_count}")
            else:
                self.cache_size_label.setText("Cache Size: 0 B")
                self.cache_count_label.setText("Files: 0")
        except Exception as e:
            self.cache_size_label.setText(f"Error: {e}")

    def _format_size(self, bytes_val):
        for unit in ["B", "KB", "MB", "GB"]:
            if bytes_val < 1024:
                return f"{bytes_val:.1f} {unit}"
            bytes_val /= 1024
        return f"{bytes_val:.1f} TB"

    def _clear_cache(self):
        reply = QMessageBox.question(self, "Clear Cache",
            "Are you sure you want to clear all cached data?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try:
                from app.config import get_config
                import shutil
                config = get_config()
                cache_dir = Path(config.app.data_dir) / "cache"
                if cache_dir.exists():
                    shutil.rmtree(cache_dir)
                    cache_dir.mkdir(parents=True)
                QMessageBox.information(self, "Success", "Cache cleared successfully")
                self._refresh_info()
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to clear cache: {e}")


class LogViewerDialog(QDialog):
    """Dialog for viewing application logs."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Log Viewer")
        self.setModal(True)
        self.resize(800, 600)
        self._setup_ui()
        self._load_logs()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.MD)

        # Header
        header = QHBoxLayout()
        header.setSpacing(Spacing.SM)

        title = QLabel("Application Logs")
        title.setFont(
            QFont(Typography.FONT_FAMILY, Typography.HEADING_MD[0], Typography.HEADING_MD[1])
        )
        header.addWidget(title)
        header.addStretch()

        filter_label = QLabel("Level")
        filter_label.setProperty("fieldLabel", True)
        header.addWidget(filter_label, 0, Qt.AlignmentFlag.AlignVCenter)

        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["All", "DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
        self.filter_combo.setToolTip("Filter the last 1,000 log lines by severity.")
        self.filter_combo.setMinimumWidth(140)
        self.filter_combo.currentTextChanged.connect(self._filter_logs)
        header.addWidget(self.filter_combo)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.setProperty("secondary", True)
        refresh_btn.clicked.connect(self._load_logs)
        header.addWidget(refresh_btn)
        layout.addLayout(header)

        # Log display
        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setFont(QFont("Consolas", 10))
        self.log_text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.log_text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout.addWidget(self.log_text, 1)

        # Buttons
        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

    def _load_logs(self):
        try:
            from app.config import get_config
            config = get_config()
            log_path = Path(config.app.logs_dir) / "idfa.log"
            if log_path.exists():
                self.log_text.setPlainText(_read_log_tail(log_path, self.filter_combo.currentText()))
                # Scroll to bottom
                cursor = self.log_text.textCursor()
                cursor.movePosition(QTextCursor.MoveOperation.End)
                self.log_text.setTextCursor(cursor)
            else:
                self.log_text.setPlainText("Log file not found")
        except Exception as e:
            self.log_text.setPlainText(f"Error loading logs: {e}")

    def _filter_logs(self, level: str):
        self._load_logs()


class SystemInfoDialog(QDialog):
    """Dialog showing system information."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("System Information")
        self.setModal(True)
        self.resize(600, 500)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.MD)

        header = QVBoxLayout()
        header.setSpacing(Spacing.XS)
        title = QLabel("System Information")
        title.setFont(
            QFont(Typography.FONT_FAMILY, Typography.HEADING_MD[0], Typography.HEADING_MD[1])
        )
        header.addWidget(title)

        subtitle = QLabel("Host platform, hardware, and forensic library availability.")
        subtitle.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        subtitle.setWordWrap(True)
        header.addWidget(subtitle)
        layout.addLayout(header)

        self.info_text = QTextEdit()
        self.info_text.setReadOnly(True)
        self.info_text.setFont(QFont("Consolas", 10))
        self.info_text.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        layout.addWidget(self.info_text, 1)

        btn_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

        self._load_info()

    def _load_info(self):
        import platform
        import sys
        import psutil

        info = []
        info.append(f"OS: {platform.system()} {platform.release()} ({platform.version()})")
        info.append(f"Architecture: {platform.machine()}")
        info.append(f"Processor: {platform.processor()}")
        info.append(f"Python: {sys.version.split()[0]}")
        info.append(f"PySide6: {self._get_pyside_version()}")
        info.append(f"CPU Cores: {psutil.cpu_count(logical=True)}")
        info.append(f"Memory: {psutil.virtual_memory().total / (1024**3):.1f} GB")
        info.append(f"Disk: {shutil.disk_usage(get_config().app.data_dir).total / (1024**3):.1f} GB")

        try:
            import pytsk3
            info.append("pytsk3: Available")
        except ImportError:
            info.append("pytsk3: Not installed (disk examination unavailable)")

        try:
            import pyewf
            info.append("pyewf: Available")
        except ImportError:
            info.append("pyewf: Not installed (E01 images unsupported)")

        self.info_text.setPlainText("\n".join(info))

    def _get_pyside_version(self):
        return pyside_version()
