"""Investigation tools page: leads, memory, watchlists and comparison."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QLineEdit, QTextEdit, QComboBox, QMessageBox, QSplitter,
)

from app.ui.base import ResponsivePage
from app.ui.theme.tokens import Color, Spacing, Typography
from PySide6.QtGui import QFont


class InvestigationToolsPage(ResponsivePage):
    def __init__(self, nav=None, parent=None):
        self.nav = nav
        self._case_id = None
        super().__init__(parent=parent)

    def _setup_layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        title = QLabel("Investigation Tools")
        title.setFont(QFont(Typography.FONT_FAMILY, Typography.HEADING_LG[0], Typography.HEADING_LG[1]))
        layout.addWidget(title)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_leads_tab(), "Leads")
        self.tabs.addTab(self._build_memory_tab(), "Case Memory")
        self.tabs.addTab(self._build_watchlists_tab(), "Watchlists")
        self.tabs.addTab(self._build_compare_tab(), "Compare")
        self.tabs.addTab(self._build_bundles_tab(), "Bundles")
        layout.addWidget(self.tabs, 1)

    def set_case_context(self, case_context):
        self._case_id = getattr(case_context, "case_id", None) or getattr(case_context, "id", None)
        self._refresh_leads()
        self._refresh_memory()
        self._refresh_watchlists()

    def _authorize_case(self, session, *, write: bool = False):
        """Require the authenticated actor to access the active case."""
        from app.auth.service import AuthService

        actor = self.nav.get_current_user() if self.nav and callable(
            getattr(self.nav, "get_current_user", None)
        ) else None
        return AuthService(session).require_case_access(actor, self._case_id, write=write)

    def _build_leads_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.leads_list = QListWidget()
        layout.addWidget(self.leads_list, 1)
        btn = QPushButton("Refresh leads")
        btn.clicked.connect(self._refresh_leads)
        layout.addWidget(btn)
        return w

    def _refresh_leads(self):
        if self._case_id is None:
            return
        self.leads_list.clear()
        try:
            from app.db.session import get_session_factory
            from app.findings.service import FindingService
            from app.findings.models import Finding
            from sqlalchemy import select
            session = get_session_factory()()
            try:
                self._authorize_case(session)
                rows = session.scalars(select(Finding).where(Finding.case_id == self._case_id).order_by(Finding.id.desc())).all()
                for f in rows:
                    item = QListWidgetItem(f"[{f.status.value}] {f.title}")
                    item.setData(Qt.UserRole, f.id)
                    self.leads_list.addItem(item)
            finally:
                session.close()
        except Exception as exc:
            self.leads_list.addItem(QListWidgetItem(f"Error: {exc}"))

    def _build_memory_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.memory_list = QListWidget()
        layout.addWidget(self.memory_list, 1)
        self.memory_input = QLineEdit()
        self.memory_input.setPlaceholderText("Correction text...")
        layout.addWidget(self.memory_input)
        btn = QPushButton("Refresh memory")
        btn.clicked.connect(self._refresh_memory)
        layout.addWidget(btn)
        return w

    def _refresh_memory(self):
        if self._case_id is None:
            return
        self.memory_list.clear()
        try:
            from app.db.session import get_session_factory
            from app.ai.models import CaseMemory
            from sqlalchemy import select
            session = get_session_factory()()
            try:
                self._authorize_case(session)
                rows = session.scalars(select(CaseMemory).where(CaseMemory.case_id == self._case_id).order_by(CaseMemory.id.desc())).all()
                for m in rows:
                    self.memory_list.addItem(QListWidgetItem(f"[{m.status}] {m.memory_type}: {m.content[:120]}"))
            finally:
                session.close()
        except Exception as exc:
            self.memory_list.addItem(QListWidgetItem(f"Error: {exc}"))

    def _build_watchlists_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.watchlist_list = QListWidget()
        layout.addWidget(self.watchlist_list, 1)
        self.watchlist_name = QLineEdit()
        self.watchlist_name.setPlaceholderText("Name")
        self.watchlist_pattern = QLineEdit()
        self.watchlist_pattern.setPlaceholderText("Pattern")
        layout.addWidget(self.watchlist_name)
        layout.addWidget(self.watchlist_pattern)
        row = QHBoxLayout()
        create_btn = QPushButton("Create")
        create_btn.clicked.connect(self._create_watchlist)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_watchlists)
        row.addWidget(create_btn)
        row.addWidget(refresh_btn)
        layout.addLayout(row)
        return w

    def _create_watchlist(self):
        if self._case_id is None:
            return
        name = self.watchlist_name.text().strip()
        pattern = self.watchlist_pattern.text().strip()
        if not name or not pattern:
            QMessageBox.warning(self, "Watchlist", "Name and pattern required.")
            return
        try:
            from app.db.session import get_session_factory
            from app.analysis.models import Watchlist
            session = get_session_factory()()
            try:
                self._authorize_case(session, write=True)
                session.add(Watchlist(case_id=self._case_id, name=name, pattern=pattern))
                session.commit()
            finally:
                session.close()
            self._refresh_watchlists()
        except Exception as exc:
            QMessageBox.warning(self, "Watchlist", str(exc))

    def _refresh_watchlists(self):
        if self._case_id is None:
            return
        self.watchlist_list.clear()
        try:
            from app.db.session import get_session_factory
            from app.analysis.models import Watchlist
            from sqlalchemy import select
            session = get_session_factory()()
            try:
                self._authorize_case(session)
                rows = session.scalars(select(Watchlist).where(Watchlist.case_id == self._case_id)).all()
                for wl in rows:
                    self.watchlist_list.addItem(QListWidgetItem(f"{wl.name}: {wl.pattern}"))
            finally:
                session.close()
        except Exception as exc:
            self.watchlist_list.addItem(QListWidgetItem(f"Error: {exc}"))

    def _build_compare_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.compare_left = QLineEdit()
        self.compare_left.setPlaceholderText("Left artifact PK")
        self.compare_right = QLineEdit()
        self.compare_right.setPlaceholderText("Right artifact PK")
        layout.addWidget(self.compare_left)
        layout.addWidget(self.compare_right)
        btn = QPushButton("Compare")
        btn.clicked.connect(self._run_compare)
        layout.addWidget(btn)
        self.compare_output = QTextEdit()
        self.compare_output.setReadOnly(True)
        layout.addWidget(self.compare_output, 1)
        return w

    def _run_compare(self):
        if self._case_id is None:
            return
        try:
            left = int(self.compare_left.text().strip())
            right = int(self.compare_right.text().strip())
        except ValueError:
            QMessageBox.warning(self, "Compare", "Enter numeric artifact IDs.")
            return
        try:
            from app.db.session import get_session_factory
            from app.artifacts.comparison_service import ArtifactComparisonService
            session = get_session_factory()()
            try:
                self._authorize_case(session)
                result = ArtifactComparisonService(session).compare(self._case_id, left, right)
            finally:
                session.close()
            self.compare_output.setPlainText(str(result))
        except Exception as exc:
            QMessageBox.warning(self, "Compare", str(exc))

    def _build_bundles_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.bundle_path = QLineEdit()
        self.bundle_path.setPlaceholderText("Bundle file path")
        layout.addWidget(self.bundle_path)
        row = QHBoxLayout()
        export_btn = QPushButton("Export case bundle")
        export_btn.clicked.connect(self._export_bundle)
        import_btn = QPushButton("Validate/import bundle")
        import_btn.clicked.connect(self._import_bundle)
        row.addWidget(export_btn)
        row.addWidget(import_btn)
        layout.addLayout(row)
        self.bundle_output = QTextEdit()
        self.bundle_output.setReadOnly(True)
        layout.addWidget(self.bundle_output, 1)
        return w

    def _export_bundle(self):
        if self._case_id is None:
            return
        path = self.bundle_path.text().strip()
        if not path:
            QMessageBox.warning(self, "Bundle", "Enter a destination path.")
            return
        try:
            from app.db.session import get_session_factory
            from app.cases.bundle_service import CaseBundleService
            session = get_session_factory()()
            try:
                self._authorize_case(session)
                out = CaseBundleService(session).export_case(self._case_id, __import__("pathlib").Path(path))
            finally:
                session.close()
            self.bundle_output.setPlainText(f"Exported bundle to {out}")
        except Exception as exc:
            QMessageBox.warning(self, "Bundle", str(exc))

    def _import_bundle(self):
        path = self.bundle_path.text().strip()
        if not path:
            QMessageBox.warning(self, "Bundle", "Enter a bundle path.")
            return
        try:
            from app.db.session import get_session_factory
            from app.cases.bundle_service import CaseBundleService
            session = get_session_factory()()
            try:
                result = CaseBundleService(session).import_case(__import__("pathlib").Path(path))
            finally:
                session.close()
            self.bundle_output.setPlainText(str(result))
        except Exception as exc:
            QMessageBox.warning(self, "Bundle", str(exc))