"""Main window and navigation controller - Professional Forensic UI."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from app.auth.models import User, UserRole
from app.artifacts.filters import TimeFilter
from app.artifacts.service import SearchService
from app.config import get_config
from app.findings.service import FindingService
from app.i18n import LanguageManager, retranslate_widgets, tr
from app.ui.auto_refresh import AutoRefreshController
from app.ui.base import (
    BrandingHeader,
    CaseContext,
    NavItemDelegate,
    NavList,
    SidebarWidget,
)
from app.ui.case_loader import CaseLoader
from app.ui.case_topbar import CaseTopBar
from app.ui.case_rail import RAIL_ITEMS, CaseRail
from app.ui.header_bar import AppHeaderBar
from app.ui.quick_switcher import QuickSwitcher
from app.ui.pages import (
    AIAnalysisPage,
    ArtifactsSearchPage,
    AuditPage,
    BoardPage,
    CaseManagementPage,
    EntitiesTimelinePage,
    EvidencePage,
    ExaminationPage,
    FindingsPage,
    GlobalAuditPage,
    ReportsPage,
    SettingsPage,
    ToolsPage,
    UserManagementPage,
)
from app.ui.theme.manager import ThemeManager
from app.ui.time_spine import TimeSpine
from app.util.ollama_service import ensure_running as ensure_ollama_running
from app.util.ollama_service import stop_managed as stop_managed_ollama

_GLOBAL_PAGES: tuple[tuple[str, str, bool], ...] = (
    ("cases", "Case Management", False),
    ("audit", "Global Audit", False),
    ("tools", "Tools", False),
    ("users", "User Management", True),
    ("settings", "Settings", False),
)

# Fixed stack order and titles, independent of which pages a user may see.
_PAGE_TITLES = {key: title for key, title, _admin in _GLOBAL_PAGES}


class GlobalShell(QWidget):
    """Global shell - shown after login, before opening a case."""

    open_case_requested = Signal(int, str, str, str, str)  # case_id, title, status, priority, investigator
    logout_requested = Signal()

    def __init__(self, nav_controller: NavigationController, parent: QWidget | None = None):
        super().__init__(parent)
        self.nav = nav_controller
        self._user: User | None = None
        self._current_key: str | None = None
        self._visible_keys: list[str] = [
            key for key, _title, admin_only in _GLOBAL_PAGES if not admin_only
        ]
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Header (search, notifications and user menu are wired here)
        self.header = AppHeaderBar("Case Management")
        self.header.settings_requested.connect(lambda: self.show_page_by_key("settings"))
        self.header.about_requested.connect(self._show_about)
        self.header.logout_requested.connect(self.logout_requested.emit)
        self.header.search_submitted.connect(self._on_header_search)
        layout.addWidget(self.header)

        # Content splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setObjectName("NavigationSplitter")
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        self._splitter = splitter
        layout.addWidget(splitter, 1)

        # Sidebar with branding
        self.sidebar = SidebarWidget()
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_layout.setSpacing(0)

        # Branding header
        self.branding = BrandingHeader()
        self.branding.toggle_requested.connect(self._toggle_sidebar)
        sidebar_layout.addWidget(self.branding)

        # Navigation
        self.nav_list = NavList([])
        self.nav_list.clicked.connect(self._on_nav_clicked)
        self._refresh_nav()
        sidebar_layout.addWidget(self.nav_list, 1)

        splitter.addWidget(self.sidebar)

        # Pages stack
        self.pages_stack = QStackedWidget()
        self.case_mgmt_page = CaseManagementPage(self.nav)
        self.global_audit_page = GlobalAuditPage()
        self.tools_page = ToolsPage()
        self.user_mgmt_page = UserManagementPage()
        self.settings_page = SettingsPage()

        self._pages_by_key = {
            "cases": self.case_mgmt_page,
            "audit": self.global_audit_page,
            "tools": self.tools_page,
            "users": self.user_mgmt_page,
            "settings": self.settings_page,
        }

        # Wire up global audit service
        if self.global_audit_page and hasattr(self.global_audit_page, "set_audit_service"):
            from app.db.session import session_scope
            with session_scope() as session:
                from app.audit.service import AuditService
                audit_service = AuditService(session)
                self.global_audit_page.set_audit_service(audit_service)

        # Forward case open signal from case management page to global shell
        self.case_mgmt_page.open_case_requested.connect(self.open_case_requested.emit)

        # Fixed order: the sidebar filters this list per user, the stack does not.
        for key, _title, _admin_only in _GLOBAL_PAGES:
            self.pages_stack.addWidget(self._pages_by_key[key])

        splitter.addWidget(self.pages_stack)

        # Set splitter sizes
        splitter.setSizes([260, 800])
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        self.set_sidebar_collapsed(bool(getattr(self.nav, "sidebar_collapsed", False)))

    def _toggle_sidebar(self) -> None:
        collapsed = not self.sidebar.collapsed
        self.nav.sidebar_collapsed = collapsed
        for shell in (self.nav.global_shell, self.nav.case_shell):
            shell.set_sidebar_collapsed(collapsed)

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        self.sidebar.collapsed = collapsed
        self.branding.set_collapsed(collapsed)
        self.nav_list.set_collapsed(collapsed)
        width = 68 if collapsed else 260
        self._splitter.setSizes([width, max(1, self._splitter.width() - width)])

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            "About IDFA",
            "<b>IDFA</b><br>Intelligent Digital Forensic Analysis<br><br>"
            "Local-first forensic investigation workspace.<br>"
            "Version 0.1.0",
        )

    # ------------------------------------------------------------- navigation
    @staticmethod
    def _is_admin(user: User | None) -> bool:
        try:
            role = getattr(user, "role", None) if user is not None else None
            value = getattr(role, "value", role)
        except Exception:  # detached/expired ORM instance: fail closed
            return False
        return str(value).strip().lower() == UserRole.ADMIN.value

    def set_user(self, user: User | None) -> None:
        """Apply the signed-in user's role to the navigation and its pages.

        All global pages stay in the stack; only the navigation entries and the
        guard in ``show_page_by_key`` change with the role.
        """
        self._user = user
        # Keep case rows and actions synchronized across logout / re-login.
        # Previously the page kept the prior user's rows while signed out.
        self.case_mgmt_page.set_user(user)
        is_admin = self._is_admin(user)

        self._visible_keys = [
            key
            for key, _title, admin_only in _GLOBAL_PAGES
            if is_admin or not admin_only
        ]
        self._refresh_nav()

        # The page itself also clears its rows when there is no administrator.
        self.user_mgmt_page.set_current_user(user if is_admin else None)

        # Sign-in and sign-out both land on Case Management, as before.
        self.show_page_by_key("cases")

    def show_page_by_key(self, key: str) -> None:
        """Switch page by key, keeping the sidebar selection and title in sync."""
        page = self._pages_by_key.get(key)
        if page is None:
            return
        if self._is_admin_only(key) and not self._is_admin(self._user):
            return

        self.pages_stack.setCurrentWidget(page)
        self._current_key = key

        if key in self._visible_keys:
            model = self.nav_list.model
            if model is not None:
                index = model.index(self._visible_keys.index(key), 0)
                self.nav_list.setCurrentIndex(index)

        if key == "audit" and hasattr(self.global_audit_page, "refresh"):
            self.global_audit_page.refresh()

        self.header.set_title(tr(_PAGE_TITLES[key]))

    def _refresh_nav(self) -> None:
        """Rebuild the sidebar rows for the visible keys in the active language."""
        self.nav_list.set_entries([
            (tr(_PAGE_TITLES[key]), NavItemDelegate.ICONS.get(_PAGE_TITLES[key], "•"))
            for key in self._visible_keys
        ])

    def retranslate(self) -> None:
        """Re-apply the active language to this shell and its navigation."""
        self._refresh_nav()
        retranslate_widgets(self)
        title = _PAGE_TITLES.get(self._current_key or "")
        if title:
            self.header.set_title(tr(title))

    @staticmethod
    def _is_admin_only(key: str) -> bool:
        return any(
            admin_only for page_key, _title, admin_only in _GLOBAL_PAGES if page_key == key
        )

    def _on_nav_clicked(self, index):
        if not index.isValid():
            return
        row = index.row()
        if not 0 <= row < len(self._visible_keys):
            return
        self.show_page_by_key(self._visible_keys[row])

    def _on_header_search(self, text: str) -> None:
        """Header search: jump to Case Management and pass the text on."""
        self.show_page_by_key("cases")
        page = self.case_mgmt_page
        setter = getattr(page, "set_search_text", None)
        if callable(setter):
            setter(text)
            return
        for name in ("search_edit", "search_input", "search_box", "search_field"):
            widget = getattr(page, name, None)
            if isinstance(widget, QLineEdit):
                widget.setText(text)
                widget.returnPressed.emit()
                break


# Every case page, in stack order. Entities has no rail button of its own: it is
# opened from the board.
_CASE_PAGES = (
    *RAIL_ITEMS[:5],
    ("entities", "Entities & Timeline"),
    *RAIL_ITEMS[5:],
)


class CaseShell(QWidget):
    """Case shell - shown when a case is opened."""

    back_requested = Signal()
    command_requested = Signal()

    def __init__(self, nav_controller: NavigationController, parent: QWidget | None = None):
        super().__init__(parent)
        self.nav = nav_controller
        self._case_context: CaseContext | None = None
        self._current_key = "overview"
        self._setup_ui()

    def get_current_user(self) -> User | None:
        """Expose the authenticated user to case-scoped pages.

        Pages receive the case shell as their navigation/context object, while
        authentication state is owned by NavigationController.
        """
        getter = getattr(self.nav, "get_current_user", None)
        return getter() if callable(getter) else None

    def _setup_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.rail = CaseRail()
        self.rail.page_requested.connect(self.show_page_by_key)
        self.rail.cases_requested.connect(self.back_requested.emit)
        layout.addWidget(self.rail)

        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        layout.addLayout(column, 1)

        self.header = CaseTopBar()
        self.header.command_requested.connect(self.command_requested.emit)
        self.header.seal_activated.connect(lambda: self.show_page_by_key("evidence"))
        self.header.edit_case_requested.connect(self._edit_current_case)
        column.addWidget(self.header)

        # Pages stack
        self.pages_stack = QStackedWidget()
        self.overview_page = BoardPage()
        self.evidence_page = EvidencePage(nav=self)
        self.examination_page = ExaminationPage(nav=self)
        self.artifacts_page = ArtifactsSearchPage(nav=self)
        self.ai_page = AIAnalysisPage(nav=self)
        self.entities_page = EntitiesTimelinePage()
        self.findings_page = FindingsPage(nav=self)
        self.reports_page = ReportsPage(nav=self)
        self.audit_page = AuditPage(nav=self)

        pages = [
            self.overview_page, self.evidence_page, self.examination_page,
            self.artifacts_page, self.ai_page, self.entities_page,
            self.findings_page, self.reports_page, self.audit_page
        ]
        self._pages_by_key = {
            key: page for (key, _title), page in zip(_CASE_PAGES, pages)
        }
        for page in pages:
            self.pages_stack.addWidget(page)

        board = self.overview_page
        board.next_action_requested.connect(self.show_page_by_key)
        board.show_identifier_requested.connect(self._show_identifier)
        board.show_file_requested.connect(self.open_artifact)
        board.ask_requested.connect(self._ask_about)
        board.add_to_finding_requested.connect(self._add_identifier_to_finding)
        board.open_full_map_requested.connect(lambda: self.show_page_by_key("entities"))
        board.history_requested.connect(lambda: self.show_page_by_key("audit"))
        board.pin_changed.connect(self._set_pin)
        self.evidence_page.examine_requested.connect(self._start_examination_for)
        self.artifacts_page.detail_pane.add_to_finding_requested.connect(self._add_to_finding)
        self.ai_page.ai_state_changed.connect(self.header.set_ai_state)
        self.ai_page.artifact_requested.connect(self.open_artifact)
        self.evidence_page.evidence_changed.connect(self._update_seal)
        self.entities_page.back_requested.connect(
            lambda: self.show_page_by_key("overview")
        )

        column.addWidget(self.pages_stack, 1)

        # One time range per case, shown under every page.
        self.time_filter: TimeFilter | None = None
        self._finding_sources: set[int] = set()
        self.loader = CaseLoader(self)
        self.artifacts_page.loader = self.loader
        self.overview_page.loader = self.loader
        self.spine = TimeSpine()
        self.overview_page.time_field = self.spine.field
        self.spine.field_changed.connect(self.overview_page.load_map)
        self.spine.range_changed.connect(self._set_time_filter)
        self.spine.undated_requested.connect(self._show_undated)
        self.spine.show_files_requested.connect(lambda: self.show_page_by_key("artifacts"))
        self.artifacts_page.time_filter_changed.connect(self._set_time_filter)
        self.ai_page.citation_panel.sources_changed.connect(self._update_marks)
        self.findings_page.sources_changed.connect(self._update_marks)
        column.addWidget(self.spine)
        self.rail.set_current(self._current_key)

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        """The rail has one width; the global shell's toggle has nothing to do here."""

    def show_page_by_key(self, key: str) -> None:
        """Switch case page by key, keeping the rail selection in sync."""
        page = getattr(self, "_pages_by_key", {}).get(key)
        if page is None:
            return

        self.pages_stack.setCurrentWidget(page)
        self._current_key = key
        self.rail.set_current(key)
        self.spine.set_filtering(key == "artifacts")
        if key != "overview":
            self.spine.set_pin(None, "")
        self._update_marks()
        self._load_times()
        self._update_next_step()
        self._update_seal()
        # Pages that read from the database reload when they are opened, so
        # evidence/jobs created elsewhere show up without pressing Refresh.
        on_shown = getattr(page, "on_page_shown", None)
        if callable(on_shown):
            on_shown()

    def _set_time_filter(self, time_filter: TimeFilter | None) -> None:
        """Hand the case's range to everything that shows it."""
        self.time_filter = time_filter
        self.spine.set_filter(time_filter)
        self.artifacts_page.set_time_filter(time_filter)
        self.ai_page.set_time_range(time_filter is not None)
        self.overview_page.set_time_filter(time_filter)

    def _set_pin(self, when, label: str) -> None:
        """Mark the board's selected identifier on the spine while the board is up."""
        if self._current_key == "overview":
            self.spine.set_pin(when, label)

    def _show_identifier(self, identifier) -> None:
        self.show_page_by_key("artifacts")
        self.artifacts_page.show_identifier(identifier)

    def _ask_about(self, question: str) -> None:
        """Open Ask AI with the question typed in, for the investigator to send."""
        self.show_page_by_key("ai")
        self.ai_page.input_edit.setText(question)
        self.ai_page.input_edit.setFocus()

    def _add_identifier_to_finding(self, identifier) -> None:
        """Offer the files holding an identifier, within the range on screen."""
        case_id = getattr(self._case_context, "case_id", 0)
        service = getattr(self, "_finding_service", None)
        if service is None or not case_id:
            return
        service.session.expire_all()
        search = SearchService(service.session)
        ids = search.artifact_ids_for_identifier(case_id, identifier)
        if self.time_filter is not None:
            ids &= search.artifact_ids_in_time(case_id, self.time_filter)
        if not ids:
            QMessageBox.information(
                self,
                "Add to finding",
                "No files with this identifier in the time range on screen.",
            )
            return
        self._add_to_finding(sorted(ids))

    def _show_undated(self) -> None:
        self._set_time_filter(TimeFilter(self.spine.field(), undated=True))
        self.show_page_by_key("artifacts")

    def _load_times(self) -> None:
        case_id = getattr(self._case_context, "case_id", 0)
        if not case_id:
            return

        def read(session):
            return (
                SearchService(session).case_times(case_id),
                FindingService(session).source_artifact_ids(case_id),
            )

        def show(result):
            rows, self._finding_sources = result
            self.spine.set_rows(rows)
            self._update_marks()

        self.loader.load(
            "times", read, show,
            lambda message: self.spine.set_error(message, self._load_times),
        )

    def _update_marks(self, *_args) -> None:
        """Mark the sources on screen; elsewhere, everything findings rest on."""
        if self._current_key == "ai":
            ids = self.ai_page.citation_panel.db_ids
        elif self._current_key == "findings":
            ids = self.findings_page.shown_source_ids
        else:
            ids = self._finding_sources
        self.spine.set_marks(ids)

    def _start_examination_for(self, evidence_pk: int) -> None:
        """Open Examination with the evidence picked on the Evidence page."""
        self.show_page_by_key("examination")
        starter = getattr(self.examination_page, "start_examination_for", None)
        if callable(starter):
            starter(evidence_pk)

    def _add_to_finding(self, artifact_ids: list) -> None:
        """Put files picked on the Files page onto a finding."""
        from app.artifacts.models import Artifact
        from app.ui import add_to_finding

        service = getattr(self, "_finding_service", None)
        case_id = getattr(self._case_context, "case_id", 0)
        current = self.nav.get_current_user()
        if service is None or not case_id or current is None:
            return
        service.session.expire_all()
        user = service.session.get(User, current.id)
        artifacts = [service.session.get(Artifact, key) for key in artifact_ids]
        artifacts = [item for item in artifacts if item is not None]
        if user is None or not artifacts:
            return
        dialog = add_to_finding.AddToFindingDialog(
            service, case_id, artifacts, user, parent=self
        )
        if dialog.exec():
            QMessageBox.information(
                self,
                "Add to finding",
                f"Added {dialog.added} of {len(artifacts)} to the finding."
                if dialog.added
                else "Nothing added: already on that finding.",
            )

    def open_artifact(self, db_id: int) -> None:
        """Open Files with one file selected."""
        self.show_page_by_key("artifacts")
        self.artifacts_page.show_artifact(db_id)

    def search_case(self, query: str) -> None:
        """Open Files with a query and run it."""
        self.show_page_by_key("artifacts")
        self.artifacts_page.run_query(query)

    def _update_seal(self) -> None:
        """Re-read the evidence seal; show none rather than a stale claim."""
        from app.db.session import session_scope
        from app.evidence.service import EvidenceService

        case_id = getattr(self._case_context, "case_id", 0)
        seal = None
        if case_id:
            try:
                with session_scope() as session:
                    seal = EvidenceService(session).seal_state(case_id)
            except Exception:
                logging.getLogger(__name__).warning(
                    "Could not read the evidence seal", exc_info=True
                )
        self.header.set_seal(seal)

    def _update_next_step(self) -> None:
        """Dot the rail button for the next thing this case needs."""
        case_id = getattr(self._case_context, "case_id", 0)
        if getattr(self, "_case_overview_service", None) is None or not case_id:
            self.rail.set_next_step(None)
            return
        from app.cases.service import CaseService

        # Off the window thread; a failed read only costs the dot.
        self.loader.load(
            "next_step",
            lambda session: CaseService(session).get_case_overview(case_id)["next_action"]["key"],
            self.rail.set_next_step,
            lambda _message: self.rail.set_next_step(None),
        )

    def retranslate(self) -> None:
        """Re-apply the active language to the case shell."""
        retranslate_widgets(self)

    def _edit_current_case(self) -> None:
        """Open the case edit dialog for the case currently loaded."""
        from PySide6.QtWidgets import QDialog

        from app.auth.service import AuthService
        from app.cases.service import CaseService
        from app.db.session import session_scope
        from app.ui.pages.case_management_page import EditCaseDialog

        context = self._case_context
        if context is None or not getattr(context, "case_id", 0):
            return

        try:
            with session_scope() as session:
                case = CaseService(session).get_case_by_id(context.case_id)
                if case is None:
                    QMessageBox.warning(
                        self, "Case not found",
                        "This case no longer exists. Return to Case Management to refresh.",
                    )
                    return
                investigators = [
                    user for user in AuthService(session).list_users()
                    if user.role.value in ("admin", "investigator")
                ]
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to load case: {exc}")
            return

        dialog = EditCaseDialog(case, investigators, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        data = dialog.get_data()
        try:
            with session_scope() as session:
                updated = CaseService(session).update_case(
                    context.case_id,
                    title=data["title"],
                    description=data["description"],
                    objective=data["objective"],
                    priority=data["priority"],
                    status=data["status"],
                    assignee_id=data["assignee_id"],
                )
                if updated is None:
                    raise ValueError("case disappeared before it could be saved")
                assignee = updated.assignee.full_name if updated.assignee else "Unassigned"
                refreshed = CaseContext(
                    updated.id,
                    updated.case_id,
                    updated.title,
                    updated.status,
                    updated.priority,
                    assignee,
                )
        except Exception as exc:
            QMessageBox.critical(self, "Error", f"Failed to update case: {exc}")
            return

        self.set_case_context(refreshed)
        QMessageBox.information(
            self, "Success", f"Case '{context.case_id_str}' updated successfully"
        )

    def set_case_context(self, context: CaseContext):
        previous = getattr(self._case_context, "case_id", None)
        self._case_context = context
        self.loader.reset()
        if previous != getattr(context, "case_id", None):
            self.time_filter = None
            self._finding_sources = set()
            self.spine.set_pin(None, "")
            self.overview_page.set_time_filter(None)
            self.artifacts_page.clear_time_filter()
            self.ai_page.set_time_range(False)
            self.spine.set_filter(None)
            self.spine.set_loading()
            self.rail.set_next_step(None)
        # Case-scoped services own long-lived sessions. Inject them before the
        # pages load, otherwise the Evidence page cannot persist registrations
        # and the Examination page renders empty selectors and tables.
        self._ensure_case_services()
        self.header.set_case_context(
            context.case_id_str, context.title, context.status,
            context.priority, context.investigator
        )
        self._update_next_step()
        self._update_seal()
        # Pass context to all pages
        for page in self._pages_by_key.values():
            if hasattr(page, "set_case_context"):
                page.set_case_context(context)

        # Wire up search service for artifacts page
        if self.artifacts_page and hasattr(self.artifacts_page, "set_search_service"):
            from app.artifacts.service import SearchService
            from app.db.session import get_session_factory

            # The page keeps its session while the case is open, so the last
            # one must give its connection back or the pool runs dry.
            old_session = getattr(self, "_search_session", None)
            self._search_session = get_session_factory()()
            self.artifacts_page.set_search_service(SearchService(self._search_session))
            if old_session is not None:
                old_session.close()
        self._load_times()

        # Start the analysis queue for this case. It runs one job at a time in
        # the background and waits whenever an examination is running.
        runner = getattr(self, "_analysis_runner", None)
        if runner is not None:
            user = self.nav.get_current_user()
            user_id = getattr(user, "id", None) if user is not None else None
            runner.set_case(getattr(context, "case_id", None) or None, user_id)
            if getattr(context, "case_id", 0) and user_id is not None:
                runner.start()

    def _ensure_case_services(self):
        """Create the case-scoped services once and hand them to the pages.

        These sessions stay open for the life of the case shell: a session
        closed by a ``with`` block releases uncommitted writes, which is how
        evidence registrations and examination results used to disappear.
        """
        if getattr(self, "_case_services_ready", False):
            return
        try:
            from app.audit.service import AuditService
            from app.cases.service import CaseService
            from app.db.session import get_session_factory
            from app.evidence.service import EvidenceService
            from app.examination.service import ExaminationService
            from app.findings.service import FindingService

            factory = get_session_factory()
            self._evidence_service = EvidenceService(factory())
            self._exam_service = ExaminationService(factory())
            self._audit_service = AuditService(factory())
            self._case_overview_service = CaseService(factory())
            self._finding_service = FindingService(factory())
        except Exception:
            return

        if hasattr(self.evidence_page, "set_evidence_service"):
            self.evidence_page.set_evidence_service(self._evidence_service)
        if hasattr(self.overview_page, "set_case_service"):
            self.overview_page.set_case_service(self._case_overview_service)
        if hasattr(self.examination_page, "set_exam_service"):
            self.examination_page.set_exam_service(self._exam_service)
        if hasattr(self.examination_page, "set_evidence_service"):
            self.examination_page.set_evidence_service(self._evidence_service)
        if hasattr(self.findings_page, "set_finding_service"):
            self.findings_page.set_finding_service(self._finding_service)
        if self.audit_page and hasattr(self.audit_page, "set_audit_service"):
            self.audit_page.set_audit_service(self._audit_service)

        # Reports need a long-lived session too: generation runs on a worker
        # thread with its own session, while listing/opening reports uses this
        # one.  A session closed by a ``with`` block used to make the page show
        # an empty table and fail with "report service not available".
        if self.reports_page and hasattr(self.reports_page, "set_report_service"):
            try:
                from app.reports.service import ReportService

                self._report_service = ReportService(factory())
                user = None
                get_user = getattr(self.nav, "get_current_user", None)
                if callable(get_user):
                    user = get_user()
                if user is None:
                    from types import SimpleNamespace
                    user = SimpleNamespace(id=1, full_name="Administrator")
                self.reports_page.set_report_service(self._report_service, user)
            except Exception:
                self._report_service = None

        # Entities, relationships and the timeline are produced by a background
        # queue. It gets its own session and runner: the page reads, the runner
        # writes, and neither blocks the window.
        if self.entities_page is not None:
            try:
                from app.analysis.runner import AnalysisRunner
                from app.analysis.service import AnalysisService

                self._analysis_service = AnalysisService(factory())
                if hasattr(self.entities_page, "set_analysis_service"):
                    self.entities_page.set_analysis_service(self._analysis_service)
                if getattr(self, "_analysis_runner", None) is None:
                    self._analysis_runner = AnalysisRunner(self)
                if hasattr(self.entities_page, "set_runner"):
                    self.entities_page.set_runner(self._analysis_runner)
            except Exception:
                self._analysis_runner = None

        self._case_services_ready = True


def _case_reference(case_id: int) -> str:
    """The case ID the investigator typed, as shown in the case list."""
    from app.cases.service import CaseService
    from app.db.session import session_scope

    try:
        with session_scope() as session:
            case = CaseService(session).get_case_by_id(case_id)
            if case is not None:
                return case.case_id
    except Exception:  # a label must never stop a case from opening
        logging.getLogger(__name__).warning("Could not read the case ID", exc_info=True)
    return f"CASE-{case_id:04d}"


class NavigationController(QObject):
    """Controls navigation between global and case shells."""

    logged_out = Signal()  # emitted after the user confirmed log out and state was reset
    command_requested = Signal()  # the case shell's command box or Ctrl+K

    def __init__(self, main_window: QMainWindow):
        super().__init__(main_window)
        self.main_window = main_window
        self.sidebar_collapsed = False
        self._current_user: User | None = None
        self._session_timer = QTimer(self)
        self._session_timer.setSingleShot(True)
        self._session_timer.timeout.connect(self._expire_session)
        QApplication.instance().installEventFilter(self)
        self._stack = QStackedWidget()
        self.main_window.setCentralWidget(self._stack)

        self.global_shell = GlobalShell(self)
        self.case_shell = CaseShell(self)

        self._stack.addWidget(self.global_shell)
        self._stack.addWidget(self.case_shell)

        # Connect signals
        self.global_shell.open_case_requested.connect(self.open_case)
        self.global_shell.logout_requested.connect(self.logout)
        self.case_shell.back_requested.connect(self.show_global)
        self.case_shell.command_requested.connect(self.command_requested.emit)
        rail = self.case_shell.rail
        rail.settings_requested.connect(self._show_settings)
        rail.about_requested.connect(self.global_shell._show_about)
        rail.logout_requested.connect(self.logout)
        rail.notifications_requested.connect(
            self.global_shell.header.popup_notifications
        )

    def _show_settings(self) -> None:
        self.show_global()
        self.global_shell.show_page_by_key("settings")

    def start_session_timer(self) -> None:
        self._session_timer.start(get_config().auth.access_token_expire_minutes * 60_000)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt naming
        # The timeout measures inactivity: any key, click or scroll restarts it.
        activity = (QEvent.Type.KeyPress, QEvent.Type.MouseButtonPress, QEvent.Type.Wheel)
        if event.type() in activity and self._session_timer.isActive():
            self.start_session_timer()
        return False

    def _expire_session(self) -> None:
        # Signing out underneath an open dialog would strand it over the login.
        if QApplication.activeModalWidget() is not None:
            self._session_timer.start(60_000)
            return
        QMessageBox.information(
            self.main_window,
            "Session ended",
            "Your session timed out. Sign in again to continue.",
        )
        self.logout(confirm=False)

    def set_user(self, user: User):
        self._current_user = user
        self.start_session_timer()
        self.global_shell.case_mgmt_page.set_user(user)
        self.global_shell.header.set_user(user)
        self.case_shell.rail.set_user(
            getattr(user, "full_name", None) or getattr(user, "username", "")
        )
        # Filter the sidebar for the role and return to the landing page.
        self.global_shell.set_user(user)
        self.show_global()
        self.global_shell.case_mgmt_page.refresh()
        try:
            username = getattr(user, "username", "")
        except Exception:  # detached/expired ORM instance
            username = ""
        if username:
            self.main_window.statusBar().showMessage(f"Signed in as {username}")

    def notify(self, title: str, message: str = "", level: str = "info") -> None:
        """Add an entry to the header's notification bell."""
        self.global_shell.header.add_notification(title, message, level)

    def open_case(self, case_id: int, title: str, status: str, priority: str, investigator: str, *, notify: bool = True):
        reference = _case_reference(case_id)
        context = CaseContext(case_id, reference, title, status, priority, investigator)
        self.case_shell.set_case_context(context)
        self._stack.setCurrentWidget(self.case_shell)
        self.main_window.statusBar().showMessage(f"Case: {title} ({context.case_id_str})")
        if notify:
            self.global_shell.header.add_notification(
                "Case opened", f"{context.case_id_str} - {title}", "info",
                on_click=lambda: self._open_notified_case(case_id),
            )

    def _open_notified_case(self, case_id: int) -> None:
        """Reopen an accessible case using its current details."""
        page = self.global_shell.case_mgmt_page
        page.refresh()
        case = next((item for item in page._cases_cache if item.id == case_id), None)
        if case is None:
            QMessageBox.warning(self.main_window, "Case unavailable",
                                "This case no longer exists or is no longer accessible.")
            return
        self.open_case(case.id, case.title, case.status, case.priority,
                       case.assignee.full_name if case.assignee else "Unassigned", notify=False)
        self.case_shell.show_page_by_key("overview")

    def show_global(self):
        runner = getattr(self.case_shell, "_analysis_runner", None)
        if runner is not None:
            runner.stop()
        self._stack.setCurrentWidget(self.global_shell)
        # The page title already says "Case Management" in the header, sidebar
        # and page body, so the status bar shows a neutral message instead.
        self.main_window.statusBar().showMessage(tr("Ready"))

    def logout(self, *, confirm: bool = True):
        if confirm:
            reply = QMessageBox.question(
                self.main_window,
                "Log out",
                "Log out of IDFA?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return
        self._session_timer.stop()

        if self._current_user is not None:
            try:
                from app.audit.service import AuditService
                from app.db.session import session_scope

                with session_scope() as session:
                    AuditService(session).log_logout(self._current_user)
            except Exception:
                # Never trap someone in a signed-in session over a log write.
                logging.getLogger(__name__).warning("Logout was not audited", exc_info=True)
        self._current_user = None
        # The runner lives on the case shell; without this it kept polling for
        # the signed-out case every four seconds.
        runner = getattr(self.case_shell, "_analysis_runner", None)
        if runner is not None:
            runner.stop()
        self.global_shell.header.set_user(None)
        self.case_shell.rail.set_user("")
        self.global_shell.header.clear_notifications()
        # Rebuild the sidebar for the signed-out state (no admin pages).
        self.global_shell.set_user(None)
        # Clear case context
        self.case_shell.set_case_context(CaseContext(0, "", "", "", "", ""))
        self.show_global()
        self.logged_out.emit()

    def get_current_user(self) -> User | None:
        return self._current_user

    def shutdown(self) -> None:
        """Stop every page-owned thread before the window goes away.

        Qt aborts the process if a ``QThread`` is destroyed while it is still
        running, which is what closing IDFA during a status check, a search or
        an export used to do. Each page stops its own threads; anything left
        over is reported so the entry point can avoid the abort.
        """
        from app.ui import qt_threads

        # The inactivity filter sits on the whole application; leaving it
        # installed keeps a closed controller seeing every event.
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)

        for shell in (self.global_shell, self.case_shell):
            # The runner belongs to the case shell, which is where it was built.
            runner = getattr(shell, "_analysis_runner", None)
            if runner is not None:
                runner.stop()
            pages = getattr(shell, "_pages_by_key", {})
            for page in pages.values():
                stop_page = getattr(page, "shutdown", None)
                if callable(stop_page):
                    try:
                        stop_page()
                    except Exception:  # noqa: BLE001 - closing must not raise
                        logging.getLogger(__name__).warning(
                            "A page failed to shut down cleanly", exc_info=True
                        )
        self.case_shell.loader.shutdown()
        leftover = qt_threads.stop_all(wait_ms=3000)
        if leftover:
            logging.getLogger(__name__).warning(
                "Closing with %d background thread(s) still running", len(leftover)
            )

    def current_page(self) -> QWidget | None:
        """The page the investigator is actually looking at."""
        shell = self._stack.currentWidget()
        stack = getattr(shell, "pages_stack", None)
        if not isinstance(stack, QStackedWidget):
            return None
        return stack.currentWidget()

    def retranslate(self) -> None:
        """Re-apply the active language to both shells."""
        self.global_shell.retranslate()
        self.case_shell.retranslate()


class MainWindow(QMainWindow):
    """Main application window - Professional Forensic Analysis."""

    def __init__(self):
        super().__init__()
        self.setWindowTitle("IDFA — Intelligent Digital Forensic Analysis")
        self._relogin_handler: Callable[[], User | None] | None = None
        self._fit_to_screen()

        ThemeManager().apply()

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage(tr("Ready"))

        # Navigation controller
        self.nav_controller = NavigationController(self)
        self.nav_controller.logged_out.connect(self._on_logged_out)
        self.nav_controller.command_requested.connect(self._open_quick_switcher)

        # Discoverable, role-aware navigation from every application page.
        self._quick_switch_shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
        self._quick_switch_shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._quick_switch_shortcut.activated.connect(self._open_quick_switcher)
        self.quick_navigation_btn = QToolButton(self)
        self.quick_navigation_btn.setObjectName("QuickNavigationButton")
        self.quick_navigation_btn.setText("Quick navigation   Ctrl+Shift+P")
        self.quick_navigation_btn.setAccessibleName("Open quick navigation")
        self.quick_navigation_btn.setToolTip("Find and open a workspace (Ctrl+Shift+P)")
        self.quick_navigation_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quick_navigation_btn.clicked.connect(self._open_quick_switcher)
        self.status_bar.addPermanentWidget(self.quick_navigation_btn)

        # Background refresh: reloads whatever page is open on the interval
        # chosen in Settings instead of leaving the value unused.
        self.auto_refresh = AutoRefreshController(
            self.nav_controller.current_page, self
        )
        self._apply_ui_settings()
        self.nav_controller.global_shell.settings_page.settings_applied.connect(
            self._apply_ui_settings
        )
        # Language switches rewrite labels in place, but the sidebar rows are
        # model data rather than widget text, so they are rebuilt explicitly.
        LanguageManager().on_change(lambda _language: self.nav_controller.retranslate())
        # Widgets are built in English, so a non-default language has to be
        # applied to them once they exist.
        self.nav_controller.retranslate()

    def _open_quick_switcher(self) -> None:
        """Show only routes authorized by the active navigation shell."""
        if QApplication.activeModalWidget() is not None:
            return  # Never stack navigation over password or confirmation dialogs.
        nav = self.nav_controller
        if nav.get_current_user() is None:
            return
        in_case = nav._stack.currentWidget() is nav.case_shell
        entries: list[tuple[str, str, str]] = []

        if in_case:
            entries.append(("global:cases", "All cases", "Return to case management"))
            entries.extend(
                (f"case:{key}", title, "Current investigation workspace")
                for key, title in _CASE_PAGES
            )
            entries.extend(
                (f"global:{key}", _PAGE_TITLES[key], "Application workspace")
                for key in nav.global_shell._visible_keys
                if key != "cases"
            )
        else:
            entries.extend(
                (f"global:{key}", _PAGE_TITLES[key], "Application workspace")
                for key in nav.global_shell._visible_keys
            )

        dialog = QuickSwitcher(entries, parent=self, search_prefix=in_case)
        if dialog.exec() != QuickSwitcher.DialogCode.Accepted:
            return
        route = dialog.selected_route
        if not route:
            return
        scope, _, key = route.partition(":")
        if scope == "search" and in_case:
            nav.case_shell.search_case(key)
        elif scope == "case" and in_case and key in dict(_CASE_PAGES):
            nav.case_shell.show_page_by_key(key)
        elif scope == "global" and key in nav.global_shell._visible_keys:
            nav.show_global()
            nav.global_shell.show_page_by_key(key)

    def _apply_ui_settings(self) -> None:
        """Push the saved General settings into the live UI."""
        config = get_config()
        self.nav_controller.case_shell.ai_page.apply_composer_style()
        self.auto_refresh.configure(
            config.ui.auto_refresh, config.ui.refresh_interval_seconds
        )
        # Shut down only an Ollama process IDFA owns. If either chat or
        # embeddings still use Ollama, keep/start it for that local feature.
        # Health probing and process launch take seconds, so they run off the
        # GUI thread; any resulting status is picked up by the AI page refresh.
        uses_local_ollama = (
            config.ollama.provider != "openai"
            or config.embeddings.provider != "openai"
        )
        threading.Thread(
            target=(
                ensure_ollama_running if uses_local_ollama else stop_managed_ollama
            ),
            name="idfa-ollama-lifecycle",
            daemon=True,
        ).start()

    def set_relogin_handler(self, handler: Callable[[], User | None]) -> None:
        """Register a function that shows the login dialog again.

        It must return the authenticated User, or None if the person cancelled.
        """
        self._relogin_handler = handler

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt naming
        """Stop page threads before the window is destroyed.

        Without this, a thread that is still running when the window closes is
        destroyed with it and Qt aborts the process instead of exiting.
        """
        try:
            self.nav_controller.shutdown()
        except Exception:  # noqa: BLE001 - closing must not raise
            logging.getLogger(__name__).warning("Shutdown failed", exc_info=True)
        super().closeEvent(event)

    def _on_logged_out(self) -> None:
        if self._relogin_handler is None:
            # Nothing can bring the login screen back, so exit cleanly rather
            # than leaving a signed-out window that still shows data.
            self.close()
            return
        self.hide()
        user = self._relogin_handler()
        if user is not None:
            self.nav_controller.set_user(user)
            self.show()
        else:
            QApplication.quit()

    def _fit_to_screen(self) -> None:
        """Size the window to the usable screen area (excludes the taskbar).

        A fixed 1600x1000 window is taller than the usable area on 1080p
        displays, which pushes the status bar below the taskbar and clips it.
        """
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry()

        width = min(1600, int(avail.width() * 0.94))
        height = min(1000, int(avail.height() * 0.94))

        self.setMinimumSize(min(960, avail.width()), min(600, avail.height()))
        self.resize(width, height)
        self.move(
            avail.x() + (avail.width() - width) // 2,
            avail.y() + (avail.height() - height) // 2,
        )

    def get_nav_controller(self) -> NavigationController:
        return self.nav_controller
