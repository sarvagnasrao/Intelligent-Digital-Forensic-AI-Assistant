"""Case controls and source review for background cloud evidence analysis."""
from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.analysis.cloud_authorization import cloud_evidence_scope
from app.analysis.cloud_client import CloudAnalysisError, snapshot_cloud_selection
from app.analysis.service import AnalysisService
from app.auth.models import Case, User
from app.auth.service import AuthService
from app.config import get_config
from app.db.session import session_scope
from app.ui.theme.tokens import Spacing


RESULT_LIMIT = 100


class CloudEvidencePanel(QWidget):
    authorization_requested = Signal()
    source_requested = Signal(int, dict)

    def __init__(self, current_user: Callable, parent: QWidget | None = None):
        super().__init__(parent)
        self._current_user = current_user
        self._case_id: int | None = None
        self.runner = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(Spacing.SM)

        self.extraction_status = self._status_label()
        self.set_extraction_status("")
        layout.addWidget(self.extraction_status)
        self.index_status = self._status_label()
        layout.addWidget(self.index_status)
        self.cloud_status = self._status_label()
        layout.addWidget(self.cloud_status)

        actions = QHBoxLayout()
        self.consent_btn = QPushButton("Authorize cloud evidence analysis…")
        self.consent_btn.clicked.connect(self._configure_authorization)
        actions.addWidget(self.consent_btn)
        self.analyze_btn = QPushButton("Analyze existing evidence / resume")
        self.analyze_btn.setToolTip(
            "Queue cloud analysis for already extracted evidence and resume the analysis queue."
        )
        self.analyze_btn.clicked.connect(self._analyze_existing)
        actions.addWidget(self.analyze_btn)
        actions.addStretch(1)
        layout.addLayout(actions)

        self.action_status = self._status_label()
        self.action_status.hide()
        layout.addWidget(self.action_status)

        layout.addWidget(self._status_label(
            f"Validated cloud outputs · Up to {RESULT_LIMIT} passages. "
            "Cross-source review runs after passage analysis. Its draft leads appear in Findings. "
            "Use “Lead:” in AI Analysis to guide the review."
        ))
        result_row = QHBoxLayout()
        self.result_picker = QComboBox()
        self.result_picker.setMinimumContentsLength(18)
        self.result_picker.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.result_picker.currentIndexChanged.connect(self._show_result)
        result_row.addWidget(self.result_picker, 1)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        result_row.addWidget(refresh_btn)
        self.source_btn = QPushButton("Open source artifact")
        self.source_btn.clicked.connect(self._open_source)
        result_row.addWidget(self.source_btn)
        layout.addLayout(result_row)

        self.result_detail = QPlainTextEdit()
        self.result_detail.setReadOnly(True)
        layout.addWidget(self.result_detail, 1)
        self.set_case(None)

    @staticmethod
    def _status_label(text: str = "") -> QLabel:
        label = QLabel(text)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setProperty("sectionHint", True)
        return label

    def set_case(self, case_id: int | None) -> None:
        if self._case_id != case_id:
            self._case_id = case_id
            self.set_extraction_status("")
            self._set_action_status("")
        self._show_results([])
        self.cloud_status.setText("Select Cloud Evidence to load the case analysis status.")
        self.consent_btn.setEnabled(False)
        self.analyze_btn.setEnabled(False)

    def set_extraction_status(self, text: str) -> None:
        self.extraction_status.setText(
            text or "Local extraction · Open Examination to start a scan or review its progress."
        )

    def refresh(self, *, progress_only: bool = False) -> None:
        case_id = self._case_id
        config = get_config()
        indexing_disabled = config.embeddings.provider == "disabled"
        self.index_status.setText("Semantic indexing pending · Embeddings disabled")
        self.index_status.setVisible(indexing_disabled)

        selection, selection_error = None, ""
        try:
            selection = snapshot_cloud_selection(config)
        except CloudAnalysisError as exc:
            selection_error = str(exc)

        writer, authorized = False, False
        try:
            if not case_id:
                self.cloud_status.setText("Open a case to view cloud evidence analysis.")
                return
            with session_scope() as session:
                auth = AuthService(session)
                actor = auth.require_case_access(self._current_user(), case_id)
                case = session.get(Case, case_id)
                closed = case.status.casefold() == "closed"
                writer = not closed and auth.user_can_write_case(actor, case_id)
                service = AnalysisService(session)
                if selection:
                    authorized = not closed and self._is_authorized(session, case, selection)
                    progress = service.cloud_progress(case_id)
                    availability = (
                        " · Case closed" if closed else
                        "" if authorized else " · Waiting for authorization"
                    )
                    text = (
                        f"Cloud analysis · Provider: {selection['connection_name']} · "
                        f"Model: {selection['model']}\n"
                        f"Destination: {selection['endpoint']}\n"
                        "Extracted evidence text passages and passage references may be sent here.\n"
                        f"Case progress: {progress['finished']:,} finished of "
                        f"{progress['eligible']:,} eligible passages identified" + availability
                    )
                    if progress["failed"]:
                        text += f" · {progress['failed']:,} failed"
                    if progress["no_text"]:
                        text += f" · {progress['no_text']:,} files without usable text"
                    if progress.get("error"):
                        text += f"\n{progress['error']}"
                    elif progress.get("message"):
                        text += f"\n{progress['message']}"
                    self.cloud_status.setText(text)
                else:
                    self.cloud_status.setText(selection_error or "Cloud evidence analysis is disabled.")
                if not progress_only:
                    self._show_results(service.cloud_results(case_id, limit=RESULT_LIMIT))
        except Exception:
            self.cloud_status.setText("Cloud evidence analysis status could not be loaded.")
            self._show_results([])
            writer, authorized = False, False
        finally:
            self.consent_btn.setText(
                "Manage cloud authorization…" if authorized else "Authorize cloud evidence analysis…"
            )
            self.consent_btn.setEnabled(writer and selection is not None)
            self.analyze_btn.setEnabled(writer and authorized)

    @staticmethod
    def _is_authorized(session, case: Case, selection: dict) -> bool:
        if not case.cloud_ai_consent_at or case.cloud_evidence_scope != cloud_evidence_scope(selection):
            return False
        actor = session.get(User, case.cloud_ai_consent_by_id) if case.cloud_ai_consent_by_id else None
        return bool(actor and actor.is_active)

    def _configure_authorization(self) -> None:
        self.authorization_requested.emit()
        self.refresh()

    def _analyze_existing(self) -> None:
        case_id = self._case_id
        config = get_config()
        try:
            selection = snapshot_cloud_selection(config)
            if not case_id or selection is None:
                self.refresh()
                return
            with session_scope() as session:
                actor = AuthService(session).require_case_access(self._current_user(), case_id, write=True)
                case = session.get(Case, case_id)
                if case.status.casefold() == "closed" or not self._is_authorized(session, case, selection):
                    raise PermissionError("Authorize this case for the configured cloud destination first.")
                count = AnalysisService(session).enqueue_cloud_existing(case_id, actor)
        except (CloudAnalysisError, PermissionError) as exc:
            self._set_action_status(str(exc))
            self.refresh()
            return
        except Exception:
            self._set_action_status("Could not queue cloud evidence analysis. Try refreshing this case.")
            return

        if self.runner is not None:
            self.runner.resume()
        self._set_action_status(
            f"Queued {count:,} cloud analysis job(s)." if count else
            "No additional examinations were queued. See Analysis Queue for existing work."
        )
        self.refresh()

    def _set_action_status(self, text: str) -> None:
        self.action_status.setText(text)
        self.action_status.setVisible(bool(text))

    def _show_results(self, results: list[dict]) -> None:
        previous = self.result_picker.currentData()
        previous_key = previous and (previous["artifact_pk"], previous["passage_id"])
        index = 0
        self.result_picker.blockSignals(True)
        self.result_picker.clear()
        for row in results:
            self.result_picker.addItem(
                f"{row['artifact_id']} · Characters {row['start']}–{row['end']}", row
            )
            if (row["artifact_pk"], row["passage_id"]) == previous_key:
                index = self.result_picker.count() - 1
        self.result_picker.setCurrentIndex(index)
        self.result_picker.blockSignals(False)
        self.result_picker.setEnabled(bool(results))
        self._show_result()

    def _show_result(self, _index: int = -1) -> None:
        row = self.result_picker.currentData()
        self.source_btn.setEnabled(row is not None)
        detail = _format_result(row) if row is not None else "No validated cloud results available yet."
        if detail != self.result_detail.toPlainText():
            self.result_detail.setPlainText(detail)

    def _open_source(self) -> None:
        case_id = self._case_id
        row = self.result_picker.currentData()
        if not case_id or row is None:
            return
        try:
            with session_scope() as session:
                AuthService(session).require_case_access(self._current_user(), case_id)
        except Exception:
            QMessageBox.warning(self, "Source unavailable", "Access to the case could not be confirmed.")
            self.refresh()
            return
        self.source_requested.emit(case_id, {
            "db_id": row["artifact_pk"],
            "artifact_id": row["artifact_id"],
            "char_start": row["start"],
            "char_end": row["end"],
        })


def _format_result(row: dict) -> str:
    lines = [
        f"Source: {row['artifact_id']} · {row['path']}",
        f"Passage: {row['passage_id']}",
        f"Text offsets: {row['start']}–{row['end']} (end exclusive)",
        f"Provider: {row['provider']} · Model: {row['model']}",
    ]
    result = row["result"]
    summary = result.get("summary")
    if summary and summary.get("text"):
        lines.extend(("", f"Summary: {summary['text']}"))
        if summary.get("excerpt"):
            lines.append(f"  Excerpt: {summary['excerpt']}")
    for entity in result.get("entities", []):
        lines.extend(("", f"Entity ({entity['type']}): {entity['value']}",
                      f"  Excerpt: {entity['excerpt']}"))
    for link in result.get("relationships", []):
        lines.extend(("", f"Relationship: {link['subject']} · {link['predicate']} · {link['object']}",
                      f"  Excerpt: {link['excerpt']}"))
    for finding in result.get("findings", []):
        lines.extend(("", f"Suggested finding: {finding['title']}", finding["description"],
                      f"  Excerpt: {finding['excerpt']}"))
    return "\n".join(lines)
