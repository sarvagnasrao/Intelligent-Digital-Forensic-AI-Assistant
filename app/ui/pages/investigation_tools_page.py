"""Investigation tools page: leads, memory, watchlists and comparison."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTabWidget, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QLineEdit, QTextEdit, QComboBox, QMessageBox, QSplitter,
)

from app.ai.case_memory import note_identifiers
from app.ui.base import ResponsivePage
from app.ui.theme.tokens import Color, Spacing, Typography
from PySide6.QtGui import QFont
from sqlalchemy import select

# Bounds for the read-only observation/reconsideration surfaces. A case with a
# very large examination must not turn a tab refresh into an unbounded query.
OBSERVATION_LIMIT = 200
RECONSIDERATION_LIMIT = 50


class InvestigationToolsPage(ResponsivePage):
    watchlist_artifact_requested = Signal(int)  # Artifact primary key of a match row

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
        self.tabs.addTab(self._build_observations_tab(), "Observations")
        layout.addWidget(self.tabs, 1)

    def set_case_context(self, case_context):
        self._case_id = getattr(case_context, "case_id", None) or getattr(case_context, "id", None)
        self._case_context = case_context
        self._refresh_leads()
        self._refresh_memory()
        self._refresh_watchlists()
        self._refresh_observations()
        if hasattr(self, "compare_left"):
            self._populate_compare_choices()

    def on_page_shown(self):
        """Reload the visible tab so records changed elsewhere are not stale."""
        if self._case_id is None or not hasattr(self, "tabs"):
            return
        index = self.tabs.currentIndex()
        if index == 0:
            self._refresh_leads()
        elif index == 1:
            self._refresh_memory()
        elif index == 2:
            self._refresh_watchlists()
        elif index == 3:
            self._populate_compare_choices()
        elif index == 5:
            self._refresh_observations()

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
        if self._case_id is None or not AuthService(session).user_can_access_case(user, self._case_id):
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
        self.lead_reconsiderations = QListWidget()
        self.lead_reconsiderations.setMaximumHeight(120)
        self.lead_reconsiderations.setToolTip(
            "Read-only, case-wide history of lead re-evaluations. The per-lead "
            "detail above also lists the rows that concern the selected lead."
        )
        layout.addWidget(QLabel("Lead reconsiderations (case-wide, read-only)"))
        layout.addWidget(self.lead_reconsiderations)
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
        if hasattr(self, "lead_reconsiderations"):
            self.lead_reconsiderations.clear()
        try:
            from app.analysis.models import LeadReconsideration
            from app.findings.models import Finding, FindingOrigin

            # A lead here is an AI-suggested draft finding. Investigator-authored
            # findings belong to the Findings page and are deliberately excluded.
            rows = session.scalars(
                select(Finding)
                .where(
                    Finding.case_id == self._case_id,
                    Finding.origin == FindingOrigin.AI_SUGGESTED,
                )
                .order_by(Finding.id.desc())
            ).all()
            if not rows:
                self.leads_list.addItem(QListWidgetItem("No AI-suggested leads recorded for this case."))
            for f in rows:
                item = QListWidgetItem(f"[{f.status.value}] {f.title}")
                item.setData(Qt.UserRole, f.id)
                self.leads_list.addItem(item)

            # The same LeadReconsideration rows shown in the per-lead detail and
            # in Case Memory, surfaced here so a reviewer sees them in the tab.
            recs = session.scalars(
                select(LeadReconsideration)
                .where(LeadReconsideration.case_id == self._case_id)
                .order_by(LeadReconsideration.id.desc())
                .limit(RECONSIDERATION_LIMIT)
            ).all()
            if not recs:
                self.lead_reconsiderations.addItem(
                    QListWidgetItem("No reconsiderations recorded for this case.")
                )
            for rec in recs:
                when = rec.created_at.strftime("%Y-%m-%d %H:%M") if rec.created_at else "?"
                self.lead_reconsiderations.addItem(QListWidgetItem(
                    f"{when} — finding {rec.finding_id}: {rec.outcome}: {(rec.reason or '')[:100]}"
                ))
            if len(recs) == RECONSIDERATION_LIMIT:
                self.lead_reconsiderations.addItem(QListWidgetItem(
                    f"Showing the first {RECONSIDERATION_LIMIT} reconsiderations only."
                ))
        except Exception as exc:
            self.leads_list.addItem(QListWidgetItem(f"Error: {exc}"))
            if hasattr(self, "lead_reconsiderations"):
                self.lead_reconsiderations.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

    def _build_memory_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        self.memory_list = QListWidget()
        layout.addWidget(self.memory_list, 1)
        self.reconsideration_list = QListWidget()
        self.reconsideration_list.setMaximumHeight(120)
        self.reconsideration_list.setToolTip(
            "Read-only, case-wide history of lead re-evaluations recorded after memory corrections."
        )
        layout.addWidget(QLabel("Reconsideration history (case-wide, read-only)"))
        layout.addWidget(self.reconsideration_list)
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
            from app.analysis.case_memory_correlation import (
                correlate_memory,
                reconsider_leads_for_memory,
            )

            AuthService(session).require_case_access(user, self._case_id, write=True)
            # Mirror the AI Analysis correction path: supersede the prior active
            # memory when the correction plausibly targets it, then flag its
            # dependent leads for reconsideration in the same transaction.
            previous = session.scalar(
                select(CaseMemory)
                .where(
                    CaseMemory.case_id == self._case_id,
                    CaseMemory.status == "active",
                )
                .order_by(CaseMemory.id.desc())
            )
            memory = CaseMemory(
                case_id=self._case_id,
                author_id=user.id,
                memory_type="correction",
                content=text,
                extracted_identifiers=note_identifiers(text),
                status="active",
                correction_of_id=previous.id if previous is not None else None,
            )
            session.add(memory)
            session.flush()
            reconsidered = 0
            if previous is not None:
                prev_tokens = set((previous.content or "").lower().split())
                corr_tokens = set(text.lower().split())
                if prev_tokens & corr_tokens:
                    previous.status = "superseded"
                    previous.superseded_by_id = memory.id
                    memory.correction_of_id = previous.id
                reconsidered = reconsider_leads_for_memory(session, self._case_id, previous.id)
            created = correlate_memory(session, self._case_id, memory.id)
            session.commit()
            self.memory_input.clear()
            QMessageBox.information(
                self, "Case memory",
                f"Correction saved. {created} candidate lead(s) correlated with existing evidence. "
                f"{reconsidered} linked lead(s) flagged for reconsideration.",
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
        self.reconsideration_list.clear()
        try:
            from app.ai.models import CaseMemory
            from app.analysis.models import LeadReconsideration
            from sqlalchemy import select
            rows = session.scalars(select(CaseMemory).where(CaseMemory.case_id == self._case_id).order_by(CaseMemory.id.desc())).all()
            if not rows:
                self.memory_list.addItem(QListWidgetItem("No case memory recorded for this case."))
            for m in rows:
                self.memory_list.addItem(QListWidgetItem(f"[{m.status}] {m.memory_type}: {m.content[:120]}"))
            # Case-scoped, read-only history; the service that writes these rows
            # owns the records, this list never edits them.
            recs = session.scalars(
                select(LeadReconsideration)
                .where(LeadReconsideration.case_id == self._case_id)
                .order_by(LeadReconsideration.id.desc())
                .limit(RECONSIDERATION_LIMIT)
            ).all()
            if not recs:
                self.reconsideration_list.addItem(
                    QListWidgetItem("No reconsiderations recorded for this case.")
                )
            for rec in recs:
                when = rec.created_at.strftime("%Y-%m-%d %H:%M") if rec.created_at else "?"
                self.reconsideration_list.addItem(QListWidgetItem(
                    f"{when} — {rec.outcome}: {(rec.reason or '')[:100]}"
                ))
        except Exception as exc:
            self.memory_list.addItem(QListWidgetItem(f"Error: {exc}"))
            self.reconsideration_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

    # --- Detector observations -------------------------------------------

    @staticmethod
    def _clean_observation_value(value):
        """Strip a re-scan marker before matching the observation's lead key."""
        from app.analysis.lead_service import OBSOLETE_MARKER, SUPERSEDED_MARKER

        return (value or "").split(OBSOLETE_MARKER)[0].split(SUPERSEDED_MARKER)[0]

    @classmethod
    def _observation_source_key(cls, kind, row):
        """Mirror LeadService source keys so a review targets the same lead."""
        clean = cls._clean_observation_value
        if kind == "anomaly":
            return f"anomaly:{row.rule}:{row.artifact_id}:{clean(row.source_ref)}"
        if kind == "credential":
            return (
                f"credential:{row.indicator_type}:{row.artifact_id}:"
                f"{clean(row.source_ref)}"
            )
        if kind == "contradiction":
            return (
                f"contradiction:{getattr(row, 'candidate_key', None) or ''}:"
                f"{clean(row.left_ref)}:{clean(row.right_ref)}"
            )
        return ""

    def _build_observations_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel(
            "Detector observations are read-only. Confirm/Reject/Reopen record a "
            "review on the linked AI lead through FindingService; contradictions "
            "are also reviewed through ContradictionService.review_observation."
        ))
        row = QHBoxLayout()
        row.addWidget(QLabel("Show"))
        self.observation_kind = QComboBox()
        self.observation_kind.addItem("All", "all")
        self.observation_kind.addItem("Anomalies", "anomaly")
        self.observation_kind.addItem("Credentials", "credential")
        self.observation_kind.addItem("Contradictions", "contradiction")
        self.observation_kind.currentIndexChanged.connect(self._refresh_observations)
        row.addWidget(self.observation_kind)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_observations)
        row.addWidget(refresh_btn)
        row.addStretch()
        layout.addLayout(row)

        self.observation_list = QListWidget()
        self.observation_list.setToolTip(
            "Case-scoped observations from AnomalyService, CredentialService and "
            "ContradictionService. Values are never edited in this table."
        )
        layout.addWidget(self.observation_list, 1)
        self.observation_detail = QTextEdit()
        self.observation_detail.setReadOnly(True)
        self.observation_detail.setMaximumHeight(200)
        self.observation_detail.setPlaceholderText(
            "Select an observation to inspect its source and review state."
        )
        layout.addWidget(self.observation_detail)

        review_row = QHBoxLayout()
        for label, handler in (
            ("Confirm", self._observation_confirm),
            ("Reject", self._observation_reject),
            ("Reopen", self._observation_reopen),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(handler)
            review_row.addWidget(btn)
        review_row.addStretch()
        layout.addLayout(review_row)
        self.observation_list.currentItemChanged.connect(self._on_observation_selected)
        return w

    def _refresh_observations(self, *_args):
        """Load a bounded, read-only view of detector observations and their leads."""
        if self._case_id is None or not hasattr(self, "observation_list"):
            return
        reader = self._reader()
        if reader is None:
            return
        _user, session = reader
        self.observation_list.clear()
        try:
            from app.analysis.anomaly_service import is_obsolete as anomaly_obsolete
            from app.analysis.credential_service import is_obsolete as credential_obsolete
            from app.analysis.models import (
                AnomalyObservation, ContradictionObservation, CredentialIndicator,
            )
            from app.findings.models import FindingOrigin
            from app.findings.service import FindingService

            kind_filter = self.observation_kind.currentData()
            leads = {
                finding.ai_question: finding
                for finding in FindingService(session).list_findings(
                    self._case_id, origin=FindingOrigin.AI_SUGGESTED
                )
                if finding.ai_question
            }
            items: list[QListWidgetItem] = []
            truncated = False

            if kind_filter in ("all", "anomaly"):
                rows = session.scalars(
                    select(AnomalyObservation)
                    .where(AnomalyObservation.case_id == self._case_id)
                    .order_by(AnomalyObservation.id.desc())
                    .limit(OBSERVATION_LIMIT)
                ).all()
                truncated = truncated or len(rows) == OBSERVATION_LIMIT
                for obs in rows:
                    state = "obsolete" if anomaly_obsolete(obs) else "active"
                    finding = leads.get(self._observation_source_key("anomaly", obs))
                    item = QListWidgetItem(
                        f"[anomaly/{state}] {obs.rule} — {obs.source_ref or 'no source ref'}"
                        + (f" — lead {finding.status.value}" if finding else " — no linked lead")
                    )
                    item.setData(Qt.UserRole, (
                        "anomaly", obs.id, finding.id if finding is not None else None,
                    ))
                    items.append(item)

            if kind_filter in ("all", "credential"):
                rows = session.scalars(
                    select(CredentialIndicator)
                    .where(CredentialIndicator.case_id == self._case_id)
                    .order_by(CredentialIndicator.id.desc())
                    .limit(OBSERVATION_LIMIT)
                ).all()
                truncated = truncated or len(rows) == OBSERVATION_LIMIT
                for obs in rows:
                    state = "obsolete" if credential_obsolete(obs) else "active"
                    finding = leads.get(self._observation_source_key("credential", obs))
                    # Only the masked value is ever displayed; the secret is not
                    # stored by CredentialService and cannot be recovered here.
                    item = QListWidgetItem(
                        f"[credential/{state}] {obs.indicator_type} {obs.masked_value} "
                        f"— {obs.source_ref or 'no source ref'}"
                        + (f" — lead {finding.status.value}" if finding else " — no linked lead")
                    )
                    item.setData(Qt.UserRole, (
                        "credential", obs.id, finding.id if finding is not None else None,
                    ))
                    items.append(item)

            if kind_filter in ("all", "contradiction"):
                rows = session.scalars(
                    select(ContradictionObservation)
                    .where(ContradictionObservation.case_id == self._case_id)
                    .order_by(ContradictionObservation.id.desc())
                    .limit(OBSERVATION_LIMIT)
                ).all()
                truncated = truncated or len(rows) == OBSERVATION_LIMIT
                for obs in rows:
                    finding = leads.get(self._observation_source_key("contradiction", obs))
                    item = QListWidgetItem(
                        f"[contradiction/{obs.review_status}] {obs.subject or 'candidate'} — "
                        f"{obs.left_ref or 'left source'} ↔ {obs.right_ref or 'right source'}"
                        + (f" — lead {finding.status.value}" if finding else " — no linked lead")
                    )
                    item.setData(Qt.UserRole, (
                        "contradiction", obs.id, finding.id if finding is not None else None,
                    ))
                    items.append(item)

            if not items:
                self.observation_list.addItem(
                    QListWidgetItem("No detector observations recorded for this case.")
                )
            for item in items:
                self.observation_list.addItem(item)
            if truncated:
                self.observation_list.addItem(QListWidgetItem(
                    f"Showing at most {OBSERVATION_LIMIT} observations per kind."
                ))
        except Exception as exc:
            self.observation_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()
        self._on_observation_selected()

    def _selected_observation(self):
        item = self.observation_list.currentItem() if hasattr(self, "observation_list") else None
        if item is None:
            return None
        data = item.data(Qt.UserRole)
        if not isinstance(data, tuple) or len(data) != 3:
            return None
        return data

    def _on_observation_selected(self, *_args):
        selected = self._selected_observation()
        if selected is None or self._case_id is None:
            self.observation_detail.clear()
            return
        kind, observation_id, finding_id = selected
        reader = self._reader()
        if reader is None:
            return
        _user, session = reader
        try:
            if kind == "anomaly":
                from app.analysis.anomaly_service import is_obsolete
                from app.analysis.models import AnomalyObservation

                obs = session.get(AnomalyObservation, observation_id)
                if obs is None or obs.case_id != self._case_id:
                    self.observation_detail.clear()
                    return
                lines = [
                    "Kind: anomaly",
                    f"Rule: {obs.rule}",
                    f"Score: {obs.score}",
                    f"Detector state: {'obsolete' if is_obsolete(obs) else 'active'}",
                    f"Source: {obs.source_ref or 'not recorded'}",
                    "",
                    obs.description or "",
                ]
            elif kind == "credential":
                from app.analysis.credential_service import is_obsolete
                from app.analysis.models import CredentialIndicator

                obs = session.get(CredentialIndicator, observation_id)
                if obs is None or obs.case_id != self._case_id:
                    self.observation_detail.clear()
                    return
                lines = [
                    "Kind: credential indicator",
                    f"Type: {obs.indicator_type}",
                    f"Masked value: {obs.masked_value}",
                    f"Detector state: {'obsolete' if is_obsolete(obs) else 'active'}",
                    f"Source: {obs.source_ref or 'not recorded'}",
                    "",
                    "The matched secret value is never stored or displayed.",
                ]
            else:
                from app.analysis.models import ContradictionObservation

                obs = session.get(ContradictionObservation, observation_id)
                if obs is None or obs.case_id != self._case_id:
                    self.observation_detail.clear()
                    return
                lines = [
                    "Kind: contradiction candidate",
                    f"Review status: {obs.review_status}",
                    f"Subject: {obs.subject or 'not recorded'}",
                    f"Left: {obs.left_ref or 'not recorded'}",
                    f"Right: {obs.right_ref or 'not recorded'}",
                    f"Candidate key: {getattr(obs, 'candidate_key', None) or 'field-derived'}",
                    "",
                    obs.description or "",
                ]
            lines.extend([
                "",
                f"Linked AI lead: {finding_id if finding_id is not None else 'none'}",
                "Review actions change the linked finding; detector rows are not edited.",
            ])
            self.observation_detail.setPlainText("\n".join(lines))
        except Exception as exc:
            self.observation_detail.setPlainText(f"Error: {exc}")
        finally:
            session.close()

    def _observation_review(self, action):
        """Apply a real confirm/reject/reopen decision through existing services."""
        selected = self._selected_observation()
        if selected is None or self._case_id is None:
            QMessageBox.information(self, "Observation review", "Select an observation first.")
            return
        kind, observation_id, finding_id = selected
        if finding_id is None:
            QMessageBox.information(
                self, "Observation review",
                "This observation has no linked AI lead yet. Run analysis to create "
                "reviewable leads before recording a decision.",
            )
            return
        inv = self._investigator()
        if inv is None:
            return
        user, session = inv
        try:
            if kind == "contradiction":
                from app.analysis.contradiction_service import ContradictionService

                status = {
                    "confirm": "confirmed",
                    "reject": "rejected",
                    "reopen": "pending",
                }[action]
                if not ContradictionService(session).review_observation(observation_id, status):
                    QMessageBox.warning(
                        self, "Observation review", "That contradiction no longer exists."
                    )
                    return
            from app.findings.models import FindingStatus
            from app.findings.service import FindingService

            service = FindingService(session)
            notes = f"Observation review: {action} ({kind} observation {observation_id})."
            if action == "confirm":
                service.verify_finding(finding_id, user, notes)
            elif action == "reject":
                service.reject_finding(finding_id, user, notes)
            else:
                service.update_finding(finding_id, status=FindingStatus.DRAFT, updated_by=user)
            session.commit()
            self._refresh_observations()
            self._refresh_leads()
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Observation review", str(exc))
        finally:
            session.close()

    def _observation_confirm(self):
        self._observation_review("confirm")

    def _observation_reject(self):
        self._observation_review("reject")

    def _observation_reopen(self):
        self._observation_review("reopen")

    def _build_watchlists_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("Case watchlists"))
        self.watchlist_list = QListWidget()
        self.watchlist_list.setMaximumHeight(140)
        layout.addWidget(self.watchlist_list)
        layout.addWidget(QLabel("Match results (from the last scan, bounded to 200)"))
        self.watchlist_matches = QListWidget()
        self.watchlist_matches.setToolTip(
            "Keyword hits recorded by WatchlistService.scan. Excerpts are evidence text, not findings."
        )
        layout.addWidget(self.watchlist_matches, 1)
        self.match_open_artifact_btn = QPushButton("Open source artifact")
        self.match_open_artifact_btn.setEnabled(False)
        self.match_open_artifact_btn.clicked.connect(self._open_watchlist_artifact)
        layout.addWidget(self.match_open_artifact_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        self.watchlist_matches.currentItemChanged.connect(self._on_watchlist_match_selected)
        self.watchlist_name = QLineEdit()
        self.watchlist_name.setPlaceholderText("Name")
        self.watchlist_pattern = QLineEdit()
        self.watchlist_pattern.setPlaceholderText("Pattern (regular expression)")
        layout.addWidget(self.watchlist_name)
        layout.addWidget(self.watchlist_pattern)
        self.edit_watchlist_btn = QPushButton("Edit selected")
        self.edit_watchlist_btn.setEnabled(False)
        self.edit_watchlist_btn.clicked.connect(self._edit_watchlist)
        self.delete_watchlist_btn = QPushButton("Delete selected")
        self.delete_watchlist_btn.setEnabled(False)
        self.delete_watchlist_btn.setProperty("secondary", True)
        self.delete_watchlist_btn.clicked.connect(self._delete_watchlist)
        self.watchlist_list.currentItemChanged.connect(self._on_watchlist_selected)
        row = QHBoxLayout()
        create_btn = QPushButton("Create and scan")
        create_btn.clicked.connect(self._create_watchlist)
        scan_btn = QPushButton("Run scan")
        scan_btn.setToolTip("Rebuild the match results for every watchlist in this case.")
        scan_btn.clicked.connect(self._run_watchlist_scan)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self._refresh_watchlists)
        row.addWidget(create_btn)
        row.addWidget(scan_btn)
        row.addWidget(self.edit_watchlist_btn)
        row.addWidget(self.delete_watchlist_btn)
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
        _user, session = result
        try:
            from app.analysis.watchlist_service import WatchlistService
            service = WatchlistService(session)
            service.create_watchlist(self._case_id, name, pattern)
            service.scan(self._case_id)
            session.commit()
            self.watchlist_name.clear()
            self.watchlist_pattern.clear()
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
        _user, session = reader
        self.watchlist_list.clear()
        try:
            from app.analysis.watchlist_service import WatchlistService
            rows = WatchlistService(session).list_watchlists(self._case_id)
            if not rows:
                self.watchlist_list.addItem(QListWidgetItem("No watchlists for this case."))
            for wl in rows:
                item = QListWidgetItem(
                    f"{wl.name}: {wl.pattern}" + ("" if getattr(wl, "active", True) else " (inactive)")
                )
                item.setData(Qt.ItemDataRole.UserRole, wl.id)
                item.setData(Qt.ItemDataRole.UserRole + 1, wl.name)
                item.setData(Qt.ItemDataRole.UserRole + 2, wl.pattern)
                self.watchlist_list.addItem(item)
        except Exception as exc:
            self.watchlist_list.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()
        self._on_watchlist_selected()
        self._refresh_watchlist_matches()

    def _on_watchlist_selected(self, *_args):
        item = self.watchlist_list.currentItem() if hasattr(self, "watchlist_list") else None
        pk = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        enabled = pk is not None
        if hasattr(self, "edit_watchlist_btn"):
            self.edit_watchlist_btn.setEnabled(enabled)
            self.delete_watchlist_btn.setEnabled(enabled)
        if enabled:
            self.watchlist_name.setText(str(item.data(Qt.ItemDataRole.UserRole + 1) or ""))
            self.watchlist_pattern.setText(str(item.data(Qt.ItemDataRole.UserRole + 2) or ""))

    def _edit_watchlist(self):
        """Persist a case-scoped watchlist rename/pattern change via the service."""
        item = self.watchlist_list.currentItem()
        if item is None:
            return
        pk = item.data(Qt.ItemDataRole.UserRole)
        result = self._investigator()
        if result is None or pk is None:
            return
        _user, session = result
        try:
            from app.analysis.watchlist_service import WatchlistService
            service = WatchlistService(session)
            if service.update_watchlist(
                self._case_id, int(pk),
                name=self.watchlist_name.text().strip(),
                pattern=self.watchlist_pattern.text().strip(),
            ) is None:
                QMessageBox.warning(self, "Watchlist", "That watchlist no longer exists.")
            session.commit()
            self._refresh_watchlists()
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Watchlist", str(exc))
        finally:
            session.close()

    def _delete_watchlist(self):
        """Delete/deactivate a case-scoped watchlist through the service."""
        item = self.watchlist_list.currentItem()
        if item is None:
            return
        pk = item.data(Qt.ItemDataRole.UserRole)
        if pk is None:
            return
        answer = QMessageBox.question(
            self, "Delete watchlist",
            "Remove this watchlist configuration? Recorded findings are not altered.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        result = self._investigator()
        if result is None:
            return
        _user, session = result
        try:
            from app.analysis.watchlist_service import WatchlistService
            WatchlistService(session).delete_watchlist(self._case_id, int(pk))
            session.commit()
            self._refresh_watchlists()
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Watchlist", str(exc))
        finally:
            session.close()

    def _run_watchlist_scan(self):
        """Rebuild deterministic keyword hits using the real watchlist service."""
        if self._case_id is None:
            return
        result = self._investigator()
        if result is None:
            return
        _user, session = result
        try:
            from app.analysis.watchlist_service import WatchlistService
            written = WatchlistService(session).scan(self._case_id)
            session.commit()
            QMessageBox.information(self, "Watchlist scan", f"{written:,} match record(s) written.")
        except Exception as exc:
            session.rollback()
            QMessageBox.warning(self, "Watchlist scan", f"Scan failed: {exc}")
        finally:
            session.close()
        self._refresh_watchlists()

    def _refresh_watchlist_matches(self):
        """Show the persisted match results for this case, read-only."""
        if self._case_id is None or not hasattr(self, "watchlist_matches"):
            return
        reader = self._reader()
        if reader is None:
            return
        _user, session = reader
        self.watchlist_matches.clear()
        self.match_open_artifact_btn.setEnabled(False)
        try:
            from app.analysis.models import Watchlist
            from app.analysis.watchlist_service import WatchlistService, is_obsolete
            from app.artifacts.models import Artifact

            rows = WatchlistService(session).list_matches(self._case_id, limit=200)
            if not rows:
                self.watchlist_matches.addItem(
                    QListWidgetItem("No matches recorded. Create a watchlist and run a scan.")
                )
                return
            for row in rows:
                watchlist = session.get(Watchlist, row.watchlist_id) if row.watchlist_id else None
                artifact = session.get(Artifact, row.artifact_id) if row.artifact_id else None
                excerpt = (row.excerpt or "").split("\n[idfa:obsolete]")[0].strip()
                state = "obsolete" if is_obsolete(row) else "active"
                label = (
                    f"[{state}] {watchlist.name if watchlist else 'deleted watchlist'} → "
                    f"{artifact.name if artifact else 'source artifact removed'} "
                    f"({artifact.artifact_id if artifact else 'artifact id cleared'})"
                )
                item = QListWidgetItem(f"{label}: {excerpt[:160]}")
                item.setData(Qt.ItemDataRole.UserRole, row.artifact_id)
                item.setToolTip(
                    f"Match key: {getattr(row, 'match_key', '') or 'field-derived'}\n"
                    f"Excerpt: {excerpt or 'not recorded'}"
                )
                self.watchlist_matches.addItem(item)
            if len(rows) == 200:
                self.watchlist_matches.addItem(
                    QListWidgetItem("Showing the first 200 match records only.")
                )
        except Exception as exc:
            self.watchlist_matches.addItem(QListWidgetItem(f"Error: {exc}"))
        finally:
            session.close()

    def _on_watchlist_match_selected(self, *_args):
        item = self.watchlist_matches.currentItem() if hasattr(self, "watchlist_matches") else None
        pk = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if hasattr(self, "match_open_artifact_btn"):
            self.match_open_artifact_btn.setEnabled(pk is not None)

    def _open_watchlist_artifact(self, *_args):
        item = self.watchlist_matches.currentItem()
        if item is None:
            return
        pk = item.data(Qt.ItemDataRole.UserRole)
        if pk is not None:
            self.watchlist_artifact_requested.emit(int(pk))

    def _build_compare_tab(self):
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.addWidget(QLabel("Select two artifacts from this case (pickers use artifact names/IDs, not database keys)"))
        self.compare_left = QComboBox()
        self.compare_right = QComboBox()
        self.compare_left.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.compare_right.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        layout.addWidget(QLabel("Left artifact"))
        layout.addWidget(self.compare_left)
        layout.addWidget(QLabel("Right artifact"))
        layout.addWidget(self.compare_right)
        row = QHBoxLayout()
        refresh_btn = QPushButton("Refresh artifact list")
        refresh_btn.setProperty("secondary", True)
        refresh_btn.clicked.connect(self._populate_compare_choices)
        btn = QPushButton("Compare")
        btn.clicked.connect(self._run_compare)
        row.addWidget(refresh_btn)
        row.addWidget(btn)
        layout.addLayout(row)
        self.compare_output = QTextEdit()
        self.compare_output.setReadOnly(True)
        self.compare_output.setPlaceholderText(
            "Choose two artifacts and select Compare. Differences are computed from stored text and metadata."
        )
        layout.addWidget(self.compare_output, 1)
        return w

    def _populate_compare_choices(self):
        """Fill both pickers from this case's artifacts, bounded and ordered."""
        if self._case_id is None:
            return
        reader = self._reader()
        if reader is None:
            return
        _user, session = reader
        try:
            from app.artifacts.models import Artifact
            from sqlalchemy import select

            artifacts = session.scalars(
                select(Artifact)
                .where(Artifact.case_id == self._case_id)
                .order_by(Artifact.id)
                .limit(500)
            ).all()
            for combo in (self.compare_left, self.compare_right):
                current = combo.currentData()
                combo.clear()
                combo.addItem("— select artifact —", None)
                for artifact in artifacts:
                    combo.addItem(
                        f"{artifact.name or artifact.artifact_id} ({artifact.artifact_id})",
                        artifact.id,
                    )
                index = combo.findData(current)
                combo.setCurrentIndex(index if index >= 0 else 0)
        except Exception as exc:
            QMessageBox.warning(self, "Compare", f"Could not load artifacts: {exc}")
        finally:
            session.close()

    def _run_compare(self):
        if self._case_id is None:
            return
        left, right = self.compare_left.currentData(), self.compare_right.currentData()
        if not left or not right:
            QMessageBox.information(self, "Compare", "Select two artifacts from the pickers.")
            return
        if left == right:
            QMessageBox.information(self, "Compare", "Choose two different artifacts.")
            return
        result = self._reader()
        if result is None:
            return
        _user, session = result
        try:
            from app.artifacts.comparison_service import ArtifactComparisonService
            res = ArtifactComparisonService(session).compare(self._case_id, left, right)
            lines = [
                f"Left:  {res['left']['name']} ({res['left']['artifact_id']})",
                f"Right: {res['right']['name']} ({res['right']['artifact_id']})",
                f"Same stored content hash: {res['identifiers']['same_content']}",
                "",
                "Metadata differences:",
            ]
            metadata = res.get("metadata_diff") or {}
            if metadata:
                lines.extend(
                    f"  {field}: left={values['left']!r} | right={values['right']!r}"
                    for field, values in metadata.items()
                )
            else:
                lines.append("  None recorded.")
            lines.extend(["", "Text diff (unified, first 500 lines):"])
            diff = res.get("text_diff") or []
            lines.extend(diff[:500] if diff else ["  No textual difference."])
            self.compare_output.setPlainText("\n".join(lines))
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