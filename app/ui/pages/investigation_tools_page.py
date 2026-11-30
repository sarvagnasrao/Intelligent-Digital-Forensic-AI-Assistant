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
from sqlalchemy import select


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
        self._case_context = case_context
        self._refresh_leads()
        self._refresh_memory()
        self._refresh_watchlists()

    def _reader(self):
        from app.auth.models import User
        from app.auth.service import AuthService
        from app.db.session import get_session_factory
        getter = getattr(self.nav, "get_current_user", None)
        current = getter() if callable(getter) else None
        if current is None:
            QMessageBox.warning(self, "Not signed in", "Sign in before performing this action.")
            return None
        session = get_session_factory()()
        user = session.get(User, current.id)
        if user is None:
            session.close()
            QMessageBox.warning(self, "Not signed in", "Sign in before performing this action.")
            return None
        if self._case_id is None or not AuthService(session).user_can_read_case(user, self._case_id):
            session.close()
            QMessageBox.warning(self, "Permission denied", "Your account does not have read access to this case.")
            return None
        return user, session

    def _investigator(self):
        from app.auth.models import User
        from app.auth.service import AuthService
        from app.db.session import get_session_factory
        getter = getattr(self.nav, "get_current_user", None)
        current = getter() if callable(getter) else None
        if current is None:
            QMessageBox.warning(self, "Not signed in", "Sign in before performing this action.")
            return None
        session = get_session_factory()()
        user = session.get(User, current.id)
        if user is None:
            session.close()
            QMessageBox.warning(self, "Not signed in", "Sign in before performing this action.")
            return None
        if self._case_id is None or not AuthService(session).user_can_write_case(user, self._case_id):
            session.close()
            QMessageBox.warning(self, "Permission denied", "Your account does not have write access to this case.")
            return None
        return user, session

    def _build_leads_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.leads_list = QListWidget()
        layout.addWidget(self.leads_list, 1)
        row = QHBoxLayout()
        for label, handler in (
            ("Refresh", self._refresh_leads),
            ("Move to review", self._lead_to_review),
            ("Verify", self._lead_verify),
            ("Reject", self._lead_reject),
            ("Reopen", self._lead_reopen),
        ):
            b = QPushButton(label)
            b.clicked.connect(handler)
            row.addWidget(b)
        layout.addLayout(row)
        self.lead_detail = QTextEdit()
        self.lead_detail.setReadOnly(True)
        self.lead_detail.setMaximumHeight(160)
        self.lead_detail.setPlaceholderText("Select a lead to inspect its description and supporting artifacts.")
        layout.addWidget(self.lead_detail)
        self.leads_list.currentItemChanged.connect(self._on_lead_selected)
        return w

    def _selected_lead(self):
        item = self.leads_list.currentItem()
        if item is None:
            return None
        return item.data(Qt.UserRole)

    def _on_lead_selected(self, *_args):
        pk = self._selected_lead()
        if pk is None or self._case_id is None:
            self.lead_detail.clear()
            return
        reader = self._reader()
        if reader is None:
            return
        user, session = reader
        try:
            from app.findings.models import Finding, FindingArtifactLink
            from app.artifacts.models import Artifact
            f = session.get(Finding, pk)
            if f is None or f.case_id != self._case_id:
                self.lead_detail.clear()
                return
            links = session.execute(
                select(FindingArtifactLink).where(FindingArtifactLink.finding_id == pk)
            ).scalars().all()
            artifacts = [session.get(Artifact, l.artifact_id) for l in links]
            lines = [f"Title: {f.title}", f"Status: {f.status.value}", f"Origin: {f.origin.value}", "", f.description or ""]
            lines.append("")
            lines.append("Review history:")
            if f.verified_at is not None:
                reviewer = session.get(__import__("app.auth.models", fromlist=["User"]).User, f.verified_by_id)
                lines.append(f"  - Reviewed {f.verified_at.isoformat()} by {getattr(reviewer, 'username', 'unknown')} — status {f.status.value}")
                if f.verification_notes:
                    lines.append(f"    Notes: {f.verification_notes}")
            else:
                lines.append("  - No recorded review")
            lines.append("Reconsiderations:")
            from app.analysis.models import LeadReconsideration
            reconsiderations = session.execute(
                select(LeadReconsideration).where(LeadReconsideration.finding_id == pk).order_by(LeadReconsideration.id)
            ).scalars().all()
            if reconsiderations:
                for rec in reconsiderations:
                    lines.append(f"  - {rec.outcome}: {rec.reason} ({rec.created_at.isoformat()})")
            else:
                lines.append("  - None")
            lines.append("")
            lines.append("Supporting artifacts:")
            for a in artifacts:
                if a is not None:
                    lines.append(f"  - {a.name} ({a.artifact_id})")
            self.lead_detail.setPlainText("\n".join(lines))
        except Exception as exc:
            self.lead_detail.setPlainText(f"Error: {exc}")
        finally:
            session.close()

    def _lead_status_change(self, status, notes: str | None = None):
        pk = self._selected_lead()
        if pk is None:
            return
        inv = self._investigator()
        if inv is None:
            return
        user, session = inv
        try:
            from app.findings.models import Finding, FindingStatus
            from app.findings.service import FindingService
            f = session.get(Finding, pk)
            if f is None or f.case_id != self._case_id:
                return
            service = FindingService(session)
            if status == FindingStatus.VERIFIED:
                service.verify_finding(pk, user, notes)
            elif status == FindingStatus.REJECTED:
                service.reject_finding(pk, user, notes)
            else:
                f.status = status
                if notes:
                    f.verification_notes = notes
                session.flush()
            session.commit()
            self._refresh_leads()
            self._on_lead_selected()
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Lead review", str(exc))
        finally:
            session.close()

    def _lead_with_notes(self, status, title):
        from PySide6.QtWidgets import QInputDialog
        notes, ok = QInputDialog.getText(self, title, "Review notes (optional):")
        if not ok:
            return
        self._lead_status_change(status, notes or None)

    def _lead_to_review(self):
        from app.findings.models import FindingStatus
        self._lead_status_change(FindingStatus.UNDER_REVIEW)

    def _lead_verify(self):
        from app.findings.models import FindingStatus
        self._lead_with_notes(FindingStatus.VERIFIED, "Verify lead")

    def _lead_reject(self):
        from app.findings.models import FindingStatus
        self._lead_with_notes(FindingStatus.REJECTED, "Reject lead")

    def _lead_reopen(self):
        from app.findings.models import FindingStatus
        self._lead_status_change(FindingStatus.DRAFT)

    def _refresh_leads(self):
        if self._case_id is None:
            return
        reader = self._reader()
        if reader is None:
            return
        user, session = reader
        self.leads_list.clear()
        try:
            from app.findings.models import Finding
            from sqlalchemy import select
            rows = session.scalars(select(Finding).where(Finding.case_id == self._case_id).order_by(Finding.id.desc())).all()
            for f in rows:
                item = QListWidgetItem(f"[{f.status.value}] {f.title}")
                item.setData(Qt.UserRole, f.id)
                self.leads_list.addItem(item)
        except Exception as exc:
            self.leads_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

    def _build_memory_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.memory_list = QListWidget()
        layout.addWidget(self.memory_list, 1)
        self.memory_input = QLineEdit()
        self.memory_input.setPlaceholderText("Correction text...")
        layout.addWidget(self.memory_input)
        save_btn = QPushButton("Add correction")
        save_btn.setProperty("secondary", True)
        save_btn.clicked.connect(self._add_memory_correction)
        layout.addWidget(save_btn)
        btn = QPushButton("Refresh memory")
        btn.clicked.connect(self._refresh_memory)
        layout.addWidget(btn)
        return w

    def _add_memory_correction(self):
        """Persist an investigator correction as structured case memory."""
        text = (self.memory_input.text() or "").strip()
        if not text or self._case_id is None:
            QMessageBox.information(self, "Case memory", "Enter correction text first.")
            return
        reader = self._reader()
        if reader is None:
            return
        user, session = reader
        try:
            from app.auth.service import AuthService
            from app.ai.models import CaseMemory
            from app.analysis.case_memory_correlation import correlate_memory, extract_identifiers

            AuthService(session).require_case_access(user, self._case_id, write=True)
            memory = CaseMemory(
                case_id=self._case_id,
                author_id=user.id,
                memory_type="correction",
                content=text,
                extracted_identifiers=",".join(dict.fromkeys(extract_identifiers(text))),
                status="active",
            )
            session.add(memory)
            session.flush()
            created = correlate_memory(session, self._case_id, memory.id)
            session.commit()
            self.memory_input.clear()
            QMessageBox.information(
                self, "Case memory",
                f"Correction saved. {created} candidate lead(s) correlated with existing evidence.",
            )
            self._refresh_memory()
            self._refresh_leads()
        except Exception as exc:  # noqa: BLE001 - surface failure in the UI
            session.rollback()
            QMessageBox.warning(self, "Case memory", f"Could not save correction: {exc}")
        finally:
            session.close()

    def _refresh_memory(self):
        if self._case_id is None:
            return
        reader = self._reader()
        if reader is None:
            return
        user, session = reader
        self.memory_list.clear()
        try:
            from app.ai.models import CaseMemory
            from sqlalchemy import select
            rows = session.scalars(select(CaseMemory).where(CaseMemory.case_id == self._case_id).order_by(CaseMemory.id.desc())).all()
            for m in rows:
                self.memory_list.addItem(QListWidgetItem(f"[{m.status}] {m.memory_type}: {m.content[:120]}"))
        except Exception as exc:
            self.memory_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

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
        result = self._investigator()
        if result is None:
            return
        user, session = result
        try:
            from app.analysis.models import Watchlist
            from app.analysis.watchlist_service import WatchlistService
            session.add(Watchlist(case_id=self._case_id, name=name, pattern=pattern))
            session.commit()
            WatchlistService(session).scan(self._case_id)
            session.commit()
            self._refresh_watchlists()
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Watchlist", str(exc))
        finally:
            session.close()

    def _refresh_watchlists(self):
        if self._case_id is None:
            return
        reader = self._reader()
        if reader is None:
            return
        user, session = reader
        self.watchlist_list.clear()
        try:
            from app.analysis.models import Watchlist
            from sqlalchemy import select
            rows = session.scalars(select(Watchlist).where(Watchlist.case_id == self._case_id)).all()
            for wl in rows:
                self.watchlist_list.addItem(QListWidgetItem(f"{wl.name}: {wl.pattern}"))
        except Exception as exc:
            self.watchlist_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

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
        result = self._reader()
        if result is None:
            return
        user, session = result
        try:
            from app.artifacts.comparison_service import ArtifactComparisonService
            res = ArtifactComparisonService(session).compare(self._case_id, left, right)
            self.compare_output.setPlainText(str(res))
        except Exception as exc:
            QMessageBox.warning(self, "Compare", str(exc))
        finally:
            session.close()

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
        result = self._reader()
        if result is None:
            return
        user, session = result
        try:
            from app.cases.bundle_service import CaseBundleService
            out = CaseBundleService(session, actor=user).export_case(self._case_id, __import__("pathlib").Path(path))
            session.commit()
            self.bundle_output.setPlainText(f"Exported bundle to {out}")
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Bundle", str(exc))
        finally:
            session.close()

    def _import_bundle(self):
        path = self.bundle_path.text().strip()
        if not path:
            QMessageBox.warning(self, "Bundle", "Enter a bundle path.")
            return
        result = self._investigator()
        if result is None:
            return
        user, session = result
        try:
            from app.cases.bundle_service import CaseBundleService
            import json
            from pathlib import Path
            # Preview
            p = Path(path)
            if not CaseBundleService(session, actor=user).verify_bundle(p):
                QMessageBox.warning(self, "Bundle", "Integrity check failed.")
                session.close()
                return
            data = json.loads(p.read_bytes().decode("utf-8"))
            preview = (
                f"Bundle version: {data.get('version')}\n"
                f"Case: {data.get('case', {}).get('title')}\n"
                f"Evidence: {len(data.get('evidence', []))}\n"
                f"Artifacts: {len(data.get('artifacts', []))}\n"
                f"Findings: {len(data.get('findings', []))}\n"
                f"Memory: {len(data.get('memories', []))}\n"
                f"Anomalies: {len(data.get('anomalies', []))}\n"
            )
            confirm = QMessageBox.question(
                self, "Confirm import", preview + "\nProceed with import?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if confirm != QMessageBox.StandardButton.Yes:
                session.close()
                return
            res = CaseBundleService(session, actor=user).import_case(p)
            session.commit()
            self.bundle_output.setPlainText(str(res))
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Bundle", str(exc))
        finally:
            session.close()