"""Artifacts & Search Page."""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
from PySide6.QtCore import (
    QDate,
    QDateTime,
    QObject,
    QPointF,
    Qt,
    QThread,
    QTime,
    QTimer,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QStandardItem,
    QStandardItemModel,
    QTextCharFormat,
    QTextCursor,
    QTextLayout,
)
from PySide6.QtGui import (
    Qt as GuiQt,
)
from PySide6.QtPdf import QPdfDocument, QPdfSearchModel
from PySide6.QtPdfWidgets import QPdfView
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTabBar,
    QTableView,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from sqlalchemy.orm import Session

from app.artifacts.filters import IdentifierFilter, TimeFilter, headline
from app.artifacts.models import Artifact, ArtifactType
from app.artifacts.service import make_snippet
from app.audit.service import AuditService
from app.config import get_config
from app.ui import qt_threads
from app.ui.base import CaseContext, ElidedLabel, ResponsivePage, fit_columns
from app.ui.layouts import configure_detail_pane, configure_detail_splitter
from app.ui.theme.tokens import Color, Spacing, Typography
from app.util.time import format_local, format_local_date, from_local, to_local


def _enum_value(value) -> str:
    """Normalize SQLAlchemy enums and raw SQLite/FTS values for display."""
    return str(getattr(value, "value", value))


def _has_extracted_text(artifact: Artifact) -> bool:
    """Use stored content, not file type, snippet, or indexing state.

    Older deep scans stored these descriptions instead of extracted text.
    Match only the complete known stand-in, never a substring of real text.
    """
    content = (artifact.content_text or "").strip()
    if not content:
        return False
    return re.fullmatch(
        r"\[(?:Image|Office Document|SQLite Database) - \d+ bytes\]",
        content,
    ) is None


def _evidence_label(artifact: Artifact) -> str:
    """Show the case-visible identifier, never the internal database key."""
    evidence = getattr(artifact, "evidence", None)
    evidence_id = getattr(evidence, "evidence_id", None) or "Unknown ID"
    name = getattr(evidence, "name", None) or "Unknown evidence"
    return f"{evidence_id} — {name}"

def _plain(text: str) -> str:
    """Text for tooltips and message boxes, which would otherwise render markup."""
    return GuiQt.convertFromPlainText(text) if GuiQt.mightBeRichText(text) else text


def match_ranges(text: str, terms: list[str]) -> list[tuple[int, int]]:
    """Where any of the terms occurs in the text, ignoring case."""
    if not terms:
        return []
    longest_first = sorted(terms, key=len, reverse=True)
    pattern = "|".join(re.escape(term) for term in longest_first)
    return [match.span() for match in re.finditer(pattern, text, re.IGNORECASE)]


class SnippetDelegate(QStyledItemDelegate):
    """One line of the matched passage, with the matched words marked.

    Drawn with a text layout rather than HTML, so file content is never parsed.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.terms: list[str] = []

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        text = " ".join((option.text or str(index.data(Qt.ItemDataRole.UserRole) or "")).split())
        option.text = ""
        style = option.widget.style() if option.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)

        rect = option.rect.adjusted(8, 0, -8, 0)
        found = match_ranges(text, self.terms)
        if found and found[0][0] > 40:
            text = "…" + text[found[0][0] - 30:]
        text = option.fontMetrics.elidedText(text, Qt.TextElideMode.ElideRight, rect.width())

        formats = []
        highlight = QTextCharFormat()
        highlight.setBackground(Color.BRASS)
        highlight.setForeground(Color.TEXT_INVERSE)
        for start, end in match_ranges(text, self.terms):
            span = QTextLayout.FormatRange()
            # The layout counts UTF-16 code units; Python counts code points.
            span.start = len(text[:start].encode("utf-16-le", "surrogatepass")) // 2
            span.length = len(text[start:end].encode("utf-16-le", "surrogatepass")) // 2
            span.format = highlight
            formats.append(span)

        layout = QTextLayout(text, option.font)
        layout.setFormats(formats)
        layout.beginLayout()
        line = layout.createLine()
        line.setLineWidth(1_000_000)
        layout.endLayout()
        painter.save()
        painter.setClipRect(rect)
        painter.setPen(option.palette.text().color())
        layout.draw(painter, QPointF(rect.left(), rect.top() + (rect.height() - line.height()) / 2))
        painter.restore()


if TYPE_CHECKING:
    from app.artifacts.service import SearchService
    from app.ui.case_loader import CaseLoader


class EvidenceIdDelegate(QStyledItemDelegate):
    """Shows only the evidence ID of an "ID — name" label; the tooltip has the rest."""

    def initStyleOption(self, option, index):  # noqa: N802
        super().initStyleOption(option, index)
        option.text = option.text.split(" — ")[0]


class ArtifactTableModel(QStandardItemModel):
    HEADERS = [
        "Artifact ID", "Type", "Name", "Evidence", "Index", "Matched",
        "Excerpt", "Size", "Created",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHorizontalHeaderLabels(self.HEADERS)
        self._search_results: list[dict] = []

    def populate(self, results: list[dict]):
        """Populate from search results (dict with artifact, source, snippet)."""
        self._search_results = results
        self.removeRows(0, self.rowCount())
        for item in results:
            art = item["artifact"]
            size_str = self._format_size(art.source_size or 0)
            evidence_name = _evidence_label(art)
            index_status = _enum_value(getattr(art, "index_status", "unknown"))
            source = item.get("source", "") or ", ".join(item.get("sources", []))
            matched = ", ".join(item.get("matched_fields") or []) or source
            snippet = item.get("snippet") or ""
            row = [
                QStandardItem(art.artifact_id),
                QStandardItem(_enum_value(art.artifact_type)),
                QStandardItem(art.name),
                QStandardItem(evidence_name),
                QStandardItem(index_status.replace("_", " ").title()),
                QStandardItem(matched),
                QStandardItem(snippet),
                QStandardItem(size_str),
                QStandardItem(
                    format_local(art.created_time, "%d %b %Y %H:%M") if art.created_time else ""
                ),
            ]
            # Shown in place of the excerpt when there is none.
            row[6].setData(art.source_path or "", Qt.ItemDataRole.UserRole)
            tooltip = (
                f"Artifact: {art.artifact_id}\nEvidence: {evidence_name}\n"
                f"Path: {art.source_path or 'N/A'}\n"
                f"SHA-256: {art.content_hash or 'Not available'}"
            )
            for cell in row:
                cell.setEditable(False)
                cell.setToolTip(_plain(f"{cell.text()}\n\n{tooltip}" if cell.text() else tooltip))
            self.appendRow(row)

    @staticmethod
    def _format_size(bytes_val: int) -> str:
        for unit in ["B", "KB", "MB", "GB"]:
            if bytes_val < 1024:
                return f"{bytes_val:.1f} {unit}"
            bytes_val /= 1024
        return f"{bytes_val:.1f} TB"

    def get_artifact_at_row(self, row: int) -> Artifact | None:
        if 0 <= row < len(self._search_results):
            return self._search_results[row]["artifact"]
        return None

    def get_result_at_row(self, row: int) -> dict | None:
        if 0 <= row < len(self._search_results):
            return self._search_results[row]
        return None


class ArtifactDocumentDialog(QDialog):
    """Large in-app viewer for PDFs and extracted document text."""

    def __init__(self, artifact: Artifact, query: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"{artifact.name} — IDFA Document Viewer")
        self.setMinimumSize(500, 400)
        self._artifact = artifact
        self._query = query.strip()
        self._pdf_document: QPdfDocument | None = None
        self._text_matches: list[QTextCursor] = []
        self._text_match_index = -1

        layout = QVBoxLayout(self)
        title = QLabel(f"{artifact.name}  ·  {_enum_value(artifact.artifact_type)}")
        title.setStyleSheet("font-weight: 600;")
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setToolTip(title.text())
        layout.addWidget(title)
        toolbar = QHBoxLayout()
        toolbar.addStretch(1)
        self.previous_match_button = QPushButton("↑")
        self.previous_match_button.setToolTip("Previous occurrence")
        self.previous_match_button.setFixedWidth(38)
        self.previous_match_button.setEnabled(False)
        self.previous_match_button.clicked.connect(lambda: self._move_search_result(-1))
        toolbar.addWidget(self.previous_match_button)
        self.next_match_button = QPushButton("↓")
        self.next_match_button.setToolTip("Next occurrence")
        self.next_match_button.setFixedWidth(38)
        self.next_match_button.setEnabled(False)
        self.next_match_button.clicked.connect(lambda: self._move_search_result(1))
        toolbar.addWidget(self.next_match_button)
        self.match_count_label = QLabel("0 / 0")
        self.match_count_label.setMinimumWidth(55)
        self.match_count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        toolbar.addWidget(self.match_count_label)
        self.maximize_button = QPushButton("□  Maximize")
        self.maximize_button.setToolTip("Maximize or restore this document viewer")
        self.maximize_button.clicked.connect(self._toggle_maximized)
        toolbar.addWidget(self.maximize_button)
        close_button = QPushButton("Close")
        close_button.clicked.connect(self.accept)
        toolbar.addWidget(close_button)
        layout.addLayout(toolbar)

        self.viewer_stack = QVBoxLayout()
        layout.addLayout(self.viewer_stack, 1)
        self.text_view = QTextEdit()
        self.text_view.setReadOnly(True)
        self.text_view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.text_view.setFont(QFont(Typography.FONT_FAMILY, Typography.BODY_MD[0]))

        self._load_document()

    def _toggle_maximized(self):
        if self.isMaximized():
            self.showNormal()
            self.maximize_button.setText("□  Maximize")
        else:
            self.showMaximized()
            self.maximize_button.setText("❐  Restore")

    def _load_document(self):
        extension = (self._artifact.extension or Path(self._artifact.name).suffix).lower()
        evidence = getattr(self._artifact, "evidence", None)
        evidence_paths = [
            getattr(evidence, "stored_path", None),
            getattr(evidence, "source_path", None),
        ]
        evidence_path = next(
            (candidate for candidate in evidence_paths if candidate and Path(candidate).is_file()),
            None,
        )
        if extension == ".pdf":
            # An evidence image is not the selected file, even if it happens to
            # have a PDF extension. source_offset stores the filesystem inode.
            if (self._artifact.source_offset is not None or not evidence_path
                    or Path(evidence_path).suffix.lower() != ".pdf"):
                self.text_view.setPlainText(
                    "The original PDF is not available as a standalone evidence file. "
                    "Showing the selected artifact's extracted text instead.\n\n"
                    + (self._artifact.content_text or "No extracted text is available for this document.")
                )
                self.viewer_stack.addWidget(self.text_view)
                if self._query:
                    self._highlight_query(self._query)
                return
            # PDF loading is asynchronous: add the native page viewer before
            # checking status, otherwise fast status checks incorrectly fall
            # through to the indexed placeholder text.
            pdf_view = QPdfView(self)
            pdf_view.setPageMode(QPdfView.PageMode.MultiPage)
            self.viewer_stack.addWidget(pdf_view)
            self._pdf_document = QPdfDocument(self)
            pdf_view.setDocument(self._pdf_document)
            self._pdf_search_model = QPdfSearchModel(self)
            self._pdf_search_model.setDocument(self._pdf_document)
            pdf_view.setSearchModel(self._pdf_search_model)
            self._pdf_search_model.countChanged.connect(self._on_pdf_search_count_changed)
            pdf_view.currentSearchResultIndexChanged.connect(self._on_pdf_search_index_changed)
            self._pdf_view = pdf_view
            self._pdf_status_label = QLabel("Loading PDF…")
            self._pdf_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.viewer_stack.addWidget(self._pdf_status_label)
            self._pdf_document.statusChanged.connect(self._on_pdf_status_changed)
            if evidence_path:
                self._pdf_document.load(evidence_path)
                if self._query:
                    self._pdf_search_model.setSearchString(self._query)
            else:
                self._pdf_status_label.setText(
                    "PDF source file is unavailable. The original evidence path could not be opened."
                )
            return

        content = self._artifact.content_text or "No extracted text is available for this document."
        self.text_view.setPlainText(content)
        self.viewer_stack.addWidget(self.text_view)
        if self._query:
            self._highlight_query(self._query)

    def _on_pdf_search_count_changed(self, *_args):
        count = self._pdf_search_model.count()
        has_results = count > 0
        self.previous_match_button.setEnabled(has_results)
        self.next_match_button.setEnabled(has_results)
        self.match_count_label.setText(f"{1 if has_results else 0} / {count}")
        if has_results:
            self._pdf_view.setCurrentSearchResultIndex(0)

    def _on_pdf_search_index_changed(self, index: int):
        count = self._pdf_search_model.count()
        if count:
            self.match_count_label.setText(f"{index + 1} / {count}")

    def _move_search_result(self, direction: int):
        if self._pdf_document is not None:
            count = self._pdf_search_model.count()
            if not count:
                return
            current = self._pdf_view.currentSearchResultIndex()
            self._pdf_view.setCurrentSearchResultIndex((current + direction) % count)
            return

        count = len(self._text_matches)
        if not count:
            return
        self._text_match_index = (self._text_match_index + direction) % count
        self.text_view.setTextCursor(self._text_matches[self._text_match_index])
        self.text_view.ensureCursorVisible()
        self.match_count_label.setText(f"{self._text_match_index + 1} / {count}")

    def _on_pdf_status_changed(self, status: QPdfDocument.Status):
        if not hasattr(self, "_pdf_status_label"):
            return
        if status == QPdfDocument.Status.Ready:
            self._pdf_status_label.hide()
        elif status == QPdfDocument.Status.Error:
            self._pdf_status_label.setText(
                "IDFA could not read this PDF. The source may be damaged or encrypted."
            )
            self._pdf_status_label.show()

    def _highlight_query(self, query: str):
        # No space: one value (an e-mail, a phone number), as in the result rows.
        terms = (list(dict.fromkeys(re.findall(r"\w+", query))) if " " in query
                 else [query.strip('"*')])
        selections = []
        self._text_matches = []
        self._text_match_index = -1
        fmt = QTextCharFormat()
        fmt.setBackground(Color.WARNING)
        fmt.setForeground(Color.TEXT_INVERSE)
        for term in terms:
            cursor = QTextCursor(self.text_view.document())
            while True:
                found = self.text_view.document().find(term, cursor)
                if found.isNull():
                    break
                selection = QTextEdit.ExtraSelection()
                selection.cursor = found
                selection.format = fmt
                selections.append(selection)
                self._text_matches.append(QTextCursor(found))
                cursor = QTextCursor(found)
                cursor.setPosition(found.selectionEnd())
        self._text_matches.sort(key=lambda match: match.selectionStart())
        self.text_view.setExtraSelections(selections)
        if self._text_matches:
            self._text_match_index = 0
            self.text_view.setTextCursor(self._text_matches[0])
            self.text_view.ensureCursorVisible()
            count = len(self._text_matches)
            self.previous_match_button.setEnabled(True)
            self.next_match_button.setEnabled(True)
            self.match_count_label.setText(f"1 / {count}")
        else:
            self.previous_match_button.setEnabled(False)
            self.next_match_button.setEnabled(False)
            self.match_count_label.setText("0 / 0")


class _WrappedMetadata(QLabel):
    """Reserve the full wrapped height so provenance remains scrollable."""

    def setText(self, text):
        super().setText(text)
        self.setMinimumHeight(max(0, self.heightForWidth(self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setMinimumHeight(max(0, self.heightForWidth(event.size().width())))


class ArtifactDetailPane(QFrame):
    delete_requested = Signal()
    add_to_finding_requested = Signal(object)  # list of artifact database ids
    also_here_requested = Signal(object)  # IdentifierFilter

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("DetailPane")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        configure_detail_pane(self)
        self.setMinimumWidth(360)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
        layout.setSpacing(Spacing.SM)

        self.title = ElidedLabel("Select artifact to view details")
        self.title.setObjectName("PreviewTitle")
        self.title.setFont(QFont(Typography.FONT_FAMILY, Typography.HEADING_SM[0], Typography.HEADING_SM[1]))
        layout.addWidget(self.title)
        self.where_label = ElidedLabel("")
        self.where_label.setObjectName("Faint")
        layout.addWidget(self.where_label)

        action_row = QHBoxLayout()
        action_row.setSpacing(Spacing.XS)
        self.add_button = QPushButton("Add to finding")
        self.add_button.setProperty("primary", True)
        self.add_button.clicked.connect(self._request_add_to_finding)
        self.expand_button = QPushButton("Open viewer")
        self.expand_button.setProperty("secondary", True)
        self.expand_button.setToolTip("Open a large, maximizable document viewer")
        self.expand_button.clicked.connect(self._open_document_viewer)
        self.copy_menu_button = QToolButton()
        self.copy_menu_button.setObjectName("CopyMenu")
        self.copy_menu_button.setText("Copy")
        self.copy_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.copy_menu_button)
        self.copy_hash_action = menu.addAction("Hash")
        self.copy_hash_action.triggered.connect(
            lambda: QApplication.clipboard().setText(self.hash_value.text())
        )
        self.copy_id_action = menu.addAction("Artifact ID")
        self.copy_id_action.triggered.connect(self._copy_artifact_id)
        self.copy_path_action = menu.addAction("Path")
        self.copy_path_action.triggered.connect(self._copy_artifact_path)
        self.copy_menu_button.setMenu(menu)
        self.delete_button = QPushButton("Delete")
        self.delete_button.setAccessibleName("Delete artifact")
        self.delete_button.setProperty("destructive", True)
        self.delete_button.setToolTip(
            "Permanently remove this extracted record and its derived analysis data. "
            "The registered evidence file is not affected."
        )
        self.delete_button.clicked.connect(self.delete_requested.emit)
        for button in (self.add_button, self.expand_button, self.copy_menu_button, self.delete_button):
            button.setProperty("compact", True)
            action_row.addWidget(button)
        action_row.addStretch(1)
        layout.addLayout(action_row)

        self.content_text = QTextEdit()
        self.content_text.setReadOnly(True)
        self.content_text.setFont(QFont(Typography.FONT_FAMILY, Typography.MONO_SM[0]))
        self.content_text.setMinimumHeight(140)
        layout.addWidget(self.content_text, 1)

        self.match_status = QLabel("")
        self.match_status.setTextFormat(Qt.TextFormat.PlainText)
        self.match_status.setWordWrap(True)
        self.match_status.setStyleSheet(f"color: {Color.TEXT_SECONDARY.name()};")
        layout.addWidget(self.match_status)

        hash_row = QHBoxLayout()
        self.hash_label = QLabel("SHA-256:")
        hash_row.addWidget(self.hash_label)
        self.hash_value = QLineEdit()
        self.hash_value.setReadOnly(True)
        self.hash_value.setMinimumWidth(0)
        self.hash_value.setToolTip("Select or scroll horizontally to inspect the complete value.")
        hash_row.addWidget(self.hash_value, 1)
        self.copy_hash_button = QPushButton("Copy hash")
        self.copy_hash_button.setProperty("compact", True)
        self.copy_hash_button.clicked.connect(lambda: QApplication.clipboard().setText(self.hash_value.text()))
        hash_row.addWidget(self.copy_hash_button)
        layout.addLayout(hash_row)

        self.metadata_label = _WrappedMetadata("")
        self.metadata_label.setTextFormat(Qt.TextFormat.PlainText)
        self.metadata_label.setWordWrap(True)
        self.metadata_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.metadata_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self.metadata_label)

        self.also_box = QWidget()
        also_layout = QVBoxLayout(self.also_box)
        also_layout.setContentsMargins(0, 0, 0, 0)
        also_layout.addWidget(QLabel("Also here"))
        self._also_grid = QGridLayout()
        also_layout.addLayout(self._also_grid)
        self._also_buttons: list[QPushButton] = []
        layout.addWidget(self.also_box)

        self._artifact: Artifact | None = None
        self._query = ""
        self.set_artifact(None)

    def set_artifact(
        self,
        artifact: Artifact | None,
        query: str = "",
        snippet: str = "",
        matched_fields: list[str] | None = None,
    ):
        self._artifact = artifact
        self._query = query
        self.set_also_here([])
        # Show a useful empty state until there is a record to inspect.
        for widget in (
            self.where_label, self.add_button, self.expand_button, self.metadata_label,
            self.copy_menu_button, self.delete_button,
            self.content_text, self.match_status,
            self.hash_label, self.hash_value, self.copy_hash_button,
        ):
            widget.setVisible(artifact is not None)
        if not artifact:
            self.title.setText("Select artifact to view details")
            self.content_text.clear()
            self.title.setToolTip("")
            self.match_status.clear()
            self.where_label.clear()
            self.metadata_label.clear()
            self.hash_value.clear()
            self.delete_button.setEnabled(False)
            return

        self.title.setText(artifact.name)
        self.title.setToolTip(_plain(artifact.name))
        evidence_name = _evidence_label(artifact)
        try:
            extraction = json.loads(artifact.metadata_json or "{}")
        except (TypeError, json.JSONDecodeError):
            extraction = {}
        extraction_status = extraction.get("extraction_status", "legacy_unknown")
        extraction_labels = {
            "extracted": "Text extracted",
            "partial": "Partial extraction",
            "metadata_only_deleted": "Deleted entry — metadata only",
            "unsupported_or_no_text": "No extracted text (unsupported or unreadable format)",
            "error": "Extraction error",
            "legacy_unknown": "Status unavailable (older examination)",
        }
        extraction_text = extraction_labels.get(
            extraction_status, str(extraction_status).replace("_", " ").title()
        )
        if extraction.get("content_truncated"):
            extraction_text += " — partial content"
        if extraction.get("read_error"):
            label = "Extraction warning" if extraction_status == "partial" else "Read error"
            extraction_text += f"\n{label}: {extraction['read_error']}"
        self.metadata_label.setText(
            f"Artifact ID: {artifact.artifact_id}  ·  Type: {_enum_value(artifact.artifact_type)}\n"
            f"Evidence: {evidence_name}\n"
            f"Path: {artifact.source_path or 'N/A'}\n"
            f"Size: {ArtifactTableModel._format_size(artifact.source_size or 0)}  ·  "
            f"Index: {_enum_value(artifact.index_status).replace('_', ' ').title()}\n"
            f"Extraction: {extraction_text}\n"
            f"Created: {format_local_date(artifact.created_time) if artifact.created_time else 'Unknown'}"
        )
        self.hash_value.setText(artifact.content_hash or "Not available")
        self.hash_value.home(False)
        self.copy_hash_button.setEnabled(bool(artifact.content_hash))
        # Without a digest the button only squeezes "Not available" off its box.
        self.copy_hash_button.setVisible(bool(artifact.content_hash))
        self.copy_hash_action.setEnabled(bool(artifact.content_hash))
        self.copy_path_action.setEnabled(bool(artifact.source_path))
        self.delete_button.setEnabled(True)
        where = f"{evidence_name}, {artifact.source_path or 'N/A'}"
        self.where_label.setText(where)
        self.where_label.setToolTip(_plain(where))
        content = artifact.content_text or "(no text content)"
        # Qt keeps one character per line break; CRLF would shift every highlight.
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        terms = list(dict.fromkeys(re.findall(r"\w+", query, flags=re.UNICODE)))
        if " " not in query.strip():
            terms = ["".join(terms)]  # one value: don't mark each "1" of a phone number

        # Center the preview on the first literal search-term occurrence, even
        # when the hit is deep in a long extracted document.
        def term_pattern(term: str) -> re.Pattern:
            # A name/token may be split by spaces or punctuation in extracted
            # document text (for example, "srigowri" vs "Sri Gowri"). Match
            # those separators, but never skip letters or digits.
            pieces = [re.escape(character) for character in term]
            return re.compile(r"[\W_]*".join(pieces), re.IGNORECASE | re.UNICODE)

        patterns = [term_pattern(term) for term in terms if term]
        first_match = None
        for pattern in patterns:
            match = pattern.search(content)
            if match:
                first_match = match.start()
                break

        window_size = 5000
        source_start = 0
        source_end = len(content)
        if len(content) > window_size:
            if first_match is not None:
                source_start = max(0, first_match - window_size // 3)
                source_start = min(source_start, len(content) - window_size)
            source_end = source_start + window_size
        body = content[source_start:source_end]
        prefix = "…\n" if source_start else ""
        suffix = "\n…" if source_end < len(content) else ""
        preview = prefix + body + suffix
        self.content_text.setPlainText(preview)

        selections = []
        first_cursor = None
        highlight_format = QTextCharFormat()
        highlight_format.setBackground(Color.WARNING)
        highlight_format.setForeground(Color.TEXT_INVERSE)
        document = self.content_text.document()
        for pattern in patterns:
            for match in pattern.finditer(body):
                display_start = len(prefix) + match.start()
                display_end = len(prefix) + match.end()
                # QTextCursor positions are UTF-16 code units, while Python
                # regular-expression offsets count Unicode code points.
                start_pos = len(preview[:display_start].encode("utf-16-le", errors="surrogatepass")) // 2
                end_pos = len(preview[:display_end].encode("utf-16-le", errors="surrogatepass")) // 2
                found = QTextCursor(document)
                found.setPosition(start_pos)
                found.setPosition(end_pos, QTextCursor.MoveMode.KeepAnchor)
                selection = QTextEdit.ExtraSelection()
                selection.cursor = found
                selection.format = highlight_format
                selections.append(selection)
                if first_cursor is None:
                    first_cursor = QTextCursor(found)
        self.content_text.setExtraSelections(selections)
        if first_cursor is not None:
            self.content_text.setTextCursor(first_cursor)
            self.content_text.ensureCursorVisible()
            self.match_status.setText(
                f"{len(selections)} matching occurrence(s) highlighted; "
                "the first match is selected."
            )
        elif (query and content != "(no text content)"
              and (not matched_fields or "content" in matched_fields)):
            self.match_status.setText(
                "No literal query match in this document (semantic result); "
                "showing the preview without highlighting unrelated text."
            )
        else:
            self.match_status.setText("")
        if snippet and matched_fields:
            note = f"Matched in {', '.join(matched_fields)}."
            self.match_status.setText(f"{note} {self.match_status.text()}".strip())

    def set_also_here(self, identifiers: list[tuple[IdentifierFilter, int]]) -> None:
        """Chips for the other places this file's identifiers lead."""
        for button in self._also_buttons:
            self._also_grid.removeWidget(button)
            button.hide()
            button.deleteLater()
        self._also_buttons = []
        for position, (identifier, files) in enumerate(identifiers):
            value = identifier.display
            label = value if len(value) <= 24 else f"{value[:23]}…"
            if files > 1:
                label += f" in {files} files"
            button = QPushButton(label.replace("&", "&&"))
            button.setProperty("chip", True)
            button.setToolTip(_plain(f"Show every file with {value}"))
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(
                lambda _checked=False, i=identifier: self.also_here_requested.emit(i)
            )
            self._also_grid.addWidget(button, position // 2, position % 2)
            self._also_buttons.append(button)
        self.also_box.setVisible(bool(identifiers))

    def also_here_buttons(self) -> list[QPushButton]:
        return list(self._also_buttons)

    def _request_add_to_finding(self):
        if self._artifact is not None:
            self.add_to_finding_requested.emit([self._artifact.id])

    def _open_document_viewer(self):
        if self._artifact is None:
            return
        dialog = ArtifactDocumentDialog(self._artifact, self._query, self)
        # showMaximized() before exec() leaves a minimum-size box in the screen corner.
        dialog.setWindowState(Qt.WindowState.WindowMaximized)
        dialog.maximize_button.setText("❐  Restore")
        dialog.exec()

    def _copy_artifact_id(self):
        if self._artifact is not None:
            QApplication.clipboard().setText(self._artifact.artifact_id)

    def _copy_artifact_path(self):
        if self._artifact is not None and self._artifact.source_path:
            QApplication.clipboard().setText(self._artifact.source_path)


def _close_loop(loop, search_service) -> None:
    """Close a worker's event loop together with the connections made in it."""
    if loop is None:
        return
    try:
        close = getattr(search_service, "close", None)
        if close is not None:
            loop.run_until_complete(close())
    except Exception:  # noqa: BLE001 - the result was already reported
        logging.getLogger(__name__).debug("Search connections not closed", exc_info=True)
    finally:
        loop.close()
        asyncio.set_event_loop(None)


class SearchWorker(QObject):
    """Background worker for search operations."""
    finished = Signal(list)
    error = Signal(str)

    def __init__(self, search_service: "SearchService", case_id: int, query: str, 
                 mode: str, artifact_type: ArtifactType | None,
                 time_filter: TimeFilter | None = None,
                 regex: bool = False, evidence_id: int | None = None):
        super().__init__()
        self.search_service = search_service
        self.case_id = case_id
        self.query = query
        self.mode = mode
        self.artifact_type = artifact_type
        self.time_filter = time_filter
        self.regex = regex
        self.evidence_id = evidence_id

    def run(self):
        loop = None
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            if self.mode == "Keyword":
                results = loop.run_until_complete(
                    self.search_service.keyword_search(
                        self.case_id, self.query, self.artifact_type,
                        time_filter=self.time_filter,
                        regex=self.regex, evidence_id=self.evidence_id,
                    )
                )
            elif self.mode == "Semantic":
                results = loop.run_until_complete(
                    self.search_service.semantic_search(
                        self.case_id, self.query, self.artifact_type,
                        time_filter=self.time_filter,
                        evidence_id=self.evidence_id,
                    )
                )
            else:  # Hybrid
                results = loop.run_until_complete(
                    self.search_service.hybrid_search(
                        self.case_id, self.query, self.artifact_type,
                        time_filter=self.time_filter,
                        regex=self.regex, evidence_id=self.evidence_id,
                    )
                )
            
            self.finished.emit(results)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            _close_loop(loop, self.search_service)


class OpenArtifactWorker(QObject):
    """Materialize an artifact to a temporary file for an external viewer."""

    finished = Signal(dict)

    def __init__(self, artifact_info: dict):
        super().__init__()
        self.artifact_info = artifact_info

    def run(self):
        temp_path = None
        try:
            info = self.artifact_info
            extension = (info.get("extension") or Path(info["name"]).suffix).lower()
            supported = {".pdf", ".doc", ".docx", ".rtf", ".txt", ".odt", ".xls", ".xlsx", ".ppt", ".pptx"}
            if extension not in supported:
                raise ValueError(
                    f"Opening .{extension.lstrip('.')} files externally is disabled. "
                    "Supported types are PDF and common office/text documents."
                )

            content: bytes
            evidence_path = info.get("evidence_path") or ""
            direct_path = Path(evidence_path) if evidence_path else None
            if (info.get("inode") is None and direct_path is not None
                    and direct_path.is_file() and direct_path.suffix.lower() == extension):
                if direct_path.stat().st_size > 100 * 1024 * 1024:
                    raise ValueError("Documents over 100 MB cannot be opened from the search page.")
                handle, temp_path = tempfile.mkstemp(
                    prefix="IDFA_artifact_", suffix=extension
                )
                os.close(handle)
                shutil.copyfile(direct_path, temp_path)
                self.finished.emit({"path": temp_path, "error": None})
                return
            else:
                config = get_config()
                payload = {
                    "image_path": evidence_path,
                    "inode": info.get("inode"),
                    "source_path": info.get("source_path"),
                    "partition_offset": int(info.get("partition_offset") or 0),
                }
                response = httpx.post(
                    f"{config.worker.url}/extract-artifact",
                    json=payload,
                    timeout=max(30.0, float(config.worker.timeout_seconds)),
                )
                if response.status_code != 200:
                    try:
                        detail = response.json().get("detail", response.text)
                    except Exception:
                        detail = response.text
                    raise RuntimeError(f"Worker could not extract this file: {detail}")
                content = response.content

            handle, temp_path = tempfile.mkstemp(
                prefix="IDFA_artifact_", suffix=extension
            )
            os.close(handle)
            Path(temp_path).write_bytes(content)
            self.finished.emit({"path": temp_path, "error": None})
        except Exception as exc:
            if temp_path:
                try:
                    Path(temp_path).unlink(missing_ok=True)
                except OSError:
                    pass
            self.finished.emit({"path": "", "error": str(exc)})


class IndexWorker(QObject):
    """Background worker for indexing."""
    finished = Signal(dict)
    error = Signal(str)
    progress = Signal(str, int, int, int, int)

    def __init__(self, search_service: "SearchService", case_id: int, rebuild: bool = False):
        super().__init__()
        self.search_service = search_service
        self.case_id = case_id
        self.rebuild = rebuild

    def run(self):
        loop = None
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            result = loop.run_until_complete(
                self.search_service.index_artifacts(
                    self.case_id, progress_callback=self.progress.emit, rebuild=self.rebuild
                )
            )
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))
        finally:
            _close_loop(loop, self.search_service)


class ArtifactsSearchPage(ResponsivePage):
    artifact_file_ready = Signal(dict, str)

    DATE_PRESETS = (
        ("Any time", "any"),
        ("Today", "today"),
        ("Last 7 days", "last7"),
        ("Last 30 days", "last30"),
        ("Last 90 days", "last90"),
        ("This year", "year"),
        ("Custom range", "custom"),
        ("No date", "undated"),
    )
    time_filter_changed = Signal(object)  # TimeFilter or None, from the date chip

    def __init__(self, parent: QWidget | None = None, nav=None):
        super().__init__(parent=parent)
        self.nav = nav
        self.artifact_file_ready.connect(self._on_artifact_file_ready)
        self.case_context: CaseContext | None = None
        self.search_service: "SearchService | None" = None
        self._last_search_query = ""
        self._search_generation = 0
        self._search_active = False
        self._rerun_pending = False
        self._identifier: IdentifierFilter | None = None
        self._open_threads: list[QThread] = []
        # Set by the case shell; without one the listing loads in place.
        self.loader: CaseLoader | None = None
        self._pending_select: int | None = None
        

    def _setup_layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.LG, Spacing.LG, Spacing.LG, Spacing.LG)
        layout.setSpacing(Spacing.SM)

        # The headline says what the list holds; the mode sits beside it.
        header = QHBoxLayout()
        header.setSpacing(Spacing.MD)
        self.headline_label = ElidedLabel("Files")
        self.headline_label.setObjectName("Headline")
        header.addWidget(self.headline_label, 1)
        self.mode_tabs = QTabBar()
        self.mode_tabs.setObjectName("ModeTabs")
        self.mode_tabs.setDrawBase(False)
        self.mode_tabs.setExpanding(False)
        self.mode_tabs.addTab("Exact words")
        self.mode_tabs.addTab("By meaning")
        self.mode_tabs.addTab("Both")
        header.addWidget(self.mode_tabs)
        layout.addLayout(header)

        search_bar = QHBoxLayout()
        search_bar.setSpacing(Spacing.SM)

        # Query input
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText(
            'Search names, paths and content — "exact phrase", OR, NOT, NEAR'
        )
        self.query_edit.setToolTip(
            "Plain words match every word (prefix). Use quotes for a phrase, "
            "OR / NOT / NEAR for FTS5 syntax, or tick Regex."
        )
        self.query_edit.returnPressed.connect(self._on_search)
        self.query_edit.setClearButtonEnabled(True)
        search_bar.addWidget(self.query_edit, 1)

        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self._on_search)
        search_bar.addWidget(self.search_btn)
        layout.addLayout(search_bar)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(Spacing.SM)
        self.regex_check = QCheckBox("Regex")
        self.regex_check.setToolTip(
            "Treat the query as a regular expression over names, paths and "
            "content. Slower on large cases."
        )

        # Type filter
        self.type_filter = QComboBox()
        self.type_filter.addItem("All types")
        for t in ArtifactType:
            self.type_filter.addItem(t.value)
        filter_row.addWidget(self.type_filter)

        self.content_filter = QComboBox()
        self.content_filter.addItem("Any content", "all")
        self.content_filter.addItem("With extracted text", "with_text")
        self.content_filter.addItem("Without extracted text", "without_text")
        self.content_filter.setToolTip(
            "Filter by stored extracted text, independently of artifact type or indexing status. "
            "Empty, whitespace-only and known legacy placeholder text count as no text. "
            "Applies as soon as you choose it. "
            "Search results are filtered after backend result limits, so other matching "
            "artifacts may not be shown. Semantic search only retrieves indexed text."
        )

        self.evidence_filter = QComboBox()
        self.evidence_filter.addItem("All evidence", None)
        self.evidence_filter.setToolTip(
            "Limit results to one active evidence item. Older semantic indexes may require rebuilding."
        )
        filter_row.addWidget(self.evidence_filter)
        filter_row.addWidget(self.content_filter)
        filter_row.addWidget(self.regex_check)

        # Default to an explicit no-date-limit state rather than displaying a
        # misleading sentinel such as 2000-01-01.
        self.date_preset = QComboBox()
        self.date_preset.setAccessibleName("Date range")
        self.date_preset.setToolTip(
            "Filter by the file's created or modified time. Files without that time "
            "are left out; choose No date to list them."
        )
        for label, key in self.DATE_PRESETS:
            self.date_preset.addItem(label, key)
        filter_row.addWidget(self.date_preset)
        self.date_field = QComboBox()
        self.date_field.setAccessibleName("Which time to filter")
        self.date_field.addItem("Created", "created")
        self.date_field.addItem("Modified", "modified")
        self.date_field.setProperty("chip", True)
        self.date_field.hide()
        filter_row.addWidget(self.date_field)

        self.identifier_chip = QPushButton("")
        self.identifier_chip.setToolTip("Remove this filter")
        self.identifier_chip.clicked.connect(self._remove_identifier)
        self.identifier_chip.hide()
        filter_row.addWidget(self.identifier_chip)
        filter_row.addStretch(1)
        for chip in (
            self.type_filter, self.evidence_filter, self.content_filter,
            self.regex_check, self.date_preset, self.identifier_chip,
        ):
            chip.setProperty("chip", True)
        # Sized by a fixed length, not the longest item, so the row fits a
        # 1000 px window.
        for combo, length in (
            (self.type_filter, 9), (self.evidence_filter, 12),
            (self.content_filter, 11), (self.date_preset, 10),
        ):
            combo.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            combo.setMinimumContentsLength(length)
        layout.addLayout(filter_row)

        self.custom_range = QWidget()
        custom_row = QHBoxLayout(self.custom_range)
        custom_row.setContentsMargins(0, 0, 0, 0)
        self.date_from = QDateTimeEdit()
        self.date_to = QDateTimeEdit()
        for picker in (self.date_from, self.date_to):
            picker.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
            picker.setCalendarPopup(True)
            # Evidence timestamps can predate 2000 or be in the future when
            # a device clock was incorrect. Do not silently exclude them.
            # Year 100 is Qt's floor; a zero FILETIME is 1601.
            picker.setMinimumDate(QDate(100, 1, 1))
            picker.setMaximumDate(QDate(9999, 12, 31))
        today = QDate.currentDate()
        self.date_from.setDateTime(QDateTime(today.addDays(-29), QTime(0, 0, 0)))
        self.date_to.setDateTime(QDateTime(today, QTime(23, 59, 59)))
        custom_row.addWidget(QLabel("From:"))
        custom_row.addWidget(self.date_from)
        custom_row.addWidget(QLabel("To:"))
        custom_row.addWidget(self.date_to)
        custom_row.addStretch(1)
        self.custom_range.hide()
        self.show_all_btn = QPushButton("Show all")
        self.show_all_btn.setProperty("secondary", True)
        self.show_all_btn.setToolTip(
            "Clear the query and filters and list every active case artifact"
        )
        self.show_all_btn.clicked.connect(self._show_all_artifacts)
        layout.addWidget(self.custom_range)

        index_row = QHBoxLayout()
        index_row.setSpacing(Spacing.SM)

        self.index_options_toggle = QToolButton()
        self.index_options_toggle.setText("Semantic indexing")
        self.index_options_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.index_options_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.index_options_toggle.setCheckable(True)
        self.index_options_toggle.setToolTip(
            "Show indexing and rebuild actions for semantic search"
        )
        index_row.addWidget(self.index_options_toggle)
        self.result_summary = QLabel("")
        self.result_summary.setProperty("muted", True)
        self.result_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.result_summary.setWordWrap(True)
        index_row.addWidget(self.result_summary, 1)
        index_row.addWidget(self.show_all_btn)
        layout.addLayout(index_row)

        self.index_options = QWidget()
        index_actions = QHBoxLayout(self.index_options)
        index_actions.setContentsMargins(0, 0, 0, 0)
        index_actions.setSpacing(Spacing.SM)
        self.index_options.hide()
        self.index_options_toggle.toggled.connect(self.index_options.setVisible)
        self.index_options_toggle.toggled.connect(
            lambda expanded: self.index_options_toggle.setArrowType(
                Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
            )
        )

        # Index button
        self.index_btn = QPushButton("Index for Semantic Search")
        self.index_btn.setProperty("secondary", True)
        self.index_btn.setToolTip(
            "Embed each artifact's text in passages and store the vectors in "
            "Qdrant. Artifacts already indexed are skipped."
        )
        self.index_btn.clicked.connect(self._on_index)
        index_actions.addWidget(self.index_btn)
        self.rebuild_index_btn = QPushButton("Rebuild semantic index")
        self.rebuild_index_btn.setProperty("secondary", True)
        self.rebuild_index_btn.setToolTip("Re-embed all active case artifacts using current settings.")
        self.rebuild_index_btn.clicked.connect(lambda: self._on_index(rebuild=True))
        index_actions.addWidget(self.rebuild_index_btn)
        index_actions.addStretch()
        layout.addWidget(self.index_options)
        # `activated`/`clicked` fire for the user's choice only, not for resets in code.
        for box in (self.type_filter, self.content_filter, self.evidence_filter):
            box.activated.connect(lambda _index: self._apply_filters())
        self.regex_check.clicked.connect(lambda _checked: self._apply_filters())
        self.date_preset.currentIndexChanged.connect(self._on_date_changed)
        self.date_field.currentIndexChanged.connect(self._on_date_changed)
        self.date_from.dateTimeChanged.connect(self._on_date_changed)
        self.date_to.dateTimeChanged.connect(self._on_date_changed)
        self.mode_tabs.currentChanged.connect(
            lambda index: self.regex_check.setEnabled(index != 1)
        )

        # Progress bar (hidden initially)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate
        self.progress_bar.hide()
        layout.addWidget(self.progress_bar)

        self.index_status_label = QLabel("")
        self.index_status_label.setObjectName("SemanticIndexStatus")
        self.index_status_label.setWordWrap(True)
        self.index_status_label.hide()
        layout.addWidget(self.index_status_label)

        self.index_progress_bar = QProgressBar()
        self.index_progress_bar.setRange(0, 1000)
        self.index_progress_bar.setValue(0)
        self.index_progress_bar.hide()
        layout.addWidget(self.index_progress_bar)

        # Results splitter
        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.results_splitter = splitter

        # Results table
        self.table_view = QTableView()
        self.table_model = ArtifactTableModel(self.table_view)
        self.table_view.setModel(self.table_model)
        self.table_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table_view.verticalHeader().setVisible(False)
        self.table_view.verticalHeader().setDefaultSectionSize(36)
        # A row is the name, its evidence, the matched passage and when the file was made;
        # everything else is in the preview and the row's tooltip.
        header = self.table_view.horizontalHeader()
        header.setVisible(False)
        header.setStretchLastSection(False)
        for column in range(self.table_model.columnCount()):
            self.table_view.setColumnHidden(column, column not in (2, 3, 6, 8))
        header.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table_view.setItemDelegateForColumn(3, EvidenceIdDelegate(self.table_view))
        self.snippet_delegate = SnippetDelegate(self.table_view)
        self.table_view.setItemDelegateForColumn(6, self.snippet_delegate)
        self.table_view.setShowGrid(False)
        self.table_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table_view.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.table_view.doubleClicked.connect(self._on_result_double_clicked)
        self.table_view.setToolTip(
            "Double-click a PDF or document result to extract a temporary copy and open it externally."
        )
        results_container = QWidget()
        results_layout = QVBoxLayout(results_container)
        results_layout.setContentsMargins(0, 0, 0, 0)
        self.empty_results = QLabel("No artifacts to display. Add evidence and run an examination to extract artifacts.")
        self.empty_results.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_results.setWordWrap(True)
        self.empty_results.setProperty("muted", True)
        results_layout.addWidget(self.empty_results, 1)
        self.empty_results.hide()
        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(lambda: self._load_case_artifacts())
        results_layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignHCenter)
        self.retry_button.hide()
        results_layout.addWidget(self.table_view, 1)
        splitter.addWidget(results_container)

        # Detail pane
        self.detail_pane = ArtifactDetailPane()
        self.detail_pane.setMaximumWidth(16777215)
        self.detail_pane.delete_requested.connect(self._on_delete_artifact)
        self.detail_pane.also_here_requested.connect(self.show_identifier)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_scroll.setWidget(self.detail_pane)
        splitter.addWidget(self.detail_scroll)

        configure_detail_splitter(splitter, preferred_detail_width=420)
        layout.addWidget(splitter, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "results_splitter"):
            orientation = (Qt.Orientation.Vertical if event.size().width() < 1020
                           else Qt.Orientation.Horizontal)
            if self.results_splitter.orientation() != orientation:
                self.results_splitter.setOrientation(orientation)
                # After the layout pass, when the splitter has its real size.
                QTimer.singleShot(0, self._share_split)

    def _share_split(self) -> None:
        splitter = self.results_splitter
        if splitter.orientation() == Qt.Orientation.Vertical:
            total = splitter.height()
            splitter.setSizes([total - total * 2 // 5, total * 2 // 5])
        else:
            splitter.setSizes([max(1, splitter.width() - 420), 420])

    def _set_empty_results(self, message: str | None) -> None:
        self.empty_results.setText(message or "")
        self.empty_results.setVisible(bool(message))
        self.retry_button.hide()
        self.table_view.setVisible(not message)
        # An empty inspector duplicates the empty-state message and consumes
        # valuable space on a laptop. Restore it when results are available.
        self.detail_scroll.setVisible(not message)

    def set_case_context(self, context: CaseContext):
        self._invalidate_search()
        self._set_identifier(None)
        if getattr(self.case_context, "case_id", None) != getattr(context, "case_id", None):
            self.query_edit.clear()  # one case's search is not another's
        self.case_context = context
        self._refresh_evidence_filter()
        if self.search_service:
            self._load_case_artifacts()

    def on_page_shown(self):
        self._refresh_evidence_filter()
        if self.search_service and self.case_context and not self._last_search_query:
            self._load_case_artifacts()

    def shutdown(self) -> None:
        """Stop search and indexing so closing the window cannot abort Qt."""
        self._rerun_pending = False
        qt_threads.stop(getattr(self, "_worker_thread", None))
        qt_threads.stop(getattr(self, "_index_thread", None))
        for thread in list(self._open_threads):
            qt_threads.stop(thread, wait_ms=1000)

    def _show_date_controls(self) -> None:
        key = self.date_preset.currentData()
        self.custom_range.setVisible(key == "custom")
        self.date_field.setVisible(key != "any")

    def _on_date_changed(self, *_args):
        self._show_date_controls()
        self.time_filter_changed.emit(self.time_filter())
        self._apply_filters()

    def _apply_filters(self) -> None:
        if not self.search_service or not self.case_context:
            return
        searching = bool(self._last_search_query)
        self._invalidate_search()
        if not (searching and self.query_edit.text().strip()):
            self._load_case_artifacts()
        elif self._search_active:
            self._rerun_pending = True
        else:
            self._on_search()

    def time_filter(self) -> TimeFilter | None:
        """What the date chip is set to, in local days and times."""
        key = self.date_preset.currentData()
        field = self.date_field.currentData()
        if key == "any":
            return None
        if key == "undated":
            return TimeFilter(field, undated=True)
        if key == "custom":
            start, end = sorted(
                datetime.combine(
                    picker.date().toPython(), picker.time().toPython().replace(microsecond=0)
                )
                for picker in (self.date_from, self.date_to)
            )
        else:
            today = QDate.currentDate().toPython()
            first = {
                "today": today,
                "last7": today - timedelta(days=6),
                "last30": today - timedelta(days=29),
                "last90": today - timedelta(days=89),
                "year": date(today.year, 1, 1),
            }[key]
            start = datetime.combine(first, time.min)
            end = datetime.combine(today, time(23, 59, 59))
        return TimeFilter(field, from_local(start), from_local(end))

    def set_time_filter(self, time_filter: TimeFilter | None) -> None:
        """Show and apply a range chosen elsewhere, without announcing it back."""
        if time_filter == self.time_filter():
            return
        self._show_time_filter(time_filter)
        self._apply_filters()

    def clear_time_filter(self) -> None:
        """Forget the range without loading anything; the case is changing."""
        self._show_time_filter(None)

    def _show_time_filter(self, time_filter: TimeFilter | None) -> None:
        controls = (self.date_preset, self.date_field, self.date_from, self.date_to)
        for control in controls:
            control.blockSignals(True)
        if time_filter is None:
            key = "any"
        else:
            key = "undated" if time_filter.undated else "custom"
            self.date_field.setCurrentIndex(self.date_field.findData(time_filter.field))
            if key == "custom":
                for picker, value, open_end in (
                    (self.date_from, time_filter.start, datetime(100, 1, 1)),
                    (self.date_to, time_filter.end, datetime(9999, 12, 31, 23, 59, 59)),
                ):
                    wall = to_local(value) if value else open_end
                    picker.setDateTime(QDateTime(
                        QDate(wall.year, wall.month, wall.day),
                        QTime(wall.hour, wall.minute, wall.second),
                    ))
        self.date_preset.setCurrentIndex(self.date_preset.findData(key))
        for control in controls:
            control.blockSignals(False)
        self._show_date_controls()

    def _filter_results_by_content(self, results: list[dict]) -> list[dict]:
        mode = self.content_filter.currentData()
        if mode == "all":
            return results
        return [
            item for item in results
            if _has_extracted_text(item["artifact"]) == (mode == "with_text")
        ]

    def set_search_service(self, service: "SearchService"):
        self._invalidate_search()
        self.search_service = service
        self._refresh_evidence_filter()
        # Enable semantic/hybrid tabs if service is available
        self.mode_tabs.setTabEnabled(1, True)
        self.mode_tabs.setTabEnabled(2, True)
        self.mode_tabs.setTabToolTip(1, "")
        self.mode_tabs.setTabToolTip(2, "")
        if self.case_context:
            self._load_case_artifacts()

    def _refresh_evidence_filter(self):
        previous = self.evidence_filter.currentData()
        self.evidence_filter.clear()
        self.evidence_filter.addItem("All evidence", None)
        if self.search_service and self.case_context:
            for evidence in self.search_service.list_case_evidence(self.case_context.case_id):
                self.evidence_filter.addItem(f"{evidence.evidence_id} — {evidence.name}", evidence.id)
        index = self.evidence_filter.findData(previous)
        if index >= 0:
            self.evidence_filter.setCurrentIndex(index)

    def _load_case_artifacts(self):
        """Display the case inventory when no search query is active."""
        if not self.search_service or not self.case_context:
            return
        artifact_type = (
            ArtifactType(self.type_filter.currentText())
            if self.type_filter.currentIndex() > 0 else None
        )
        wanted = (self.case_context.case_id, artifact_type, self.time_filter())
        extra = {"evidence_id": self.evidence_filter.currentData()}
        if self._identifier:
            extra["identifier"] = self._identifier
        if self.loader is None:
            try:
                results = self.search_service.list_case_artifacts(*wanted, **extra)
            except Exception as exc:
                self.result_summary.setText("Could not load artifacts")
                QMessageBox.critical(self, "Artifact List Error", str(exc))
                return
            self._show_case_artifacts(results)
            return
        # A large case takes seconds to list, so the window does not wait for it.
        from app.artifacts.service import SearchService

        self._populate([], [])
        self.detail_pane.set_artifact(None)
        self._set_empty_results("Loading files")
        self._set_headline("Loading files")
        self.result_summary.clear()
        self.loader.load(
            "files",
            lambda session: SearchService(session).list_case_artifacts(*wanted, **extra),
            self._show_case_artifacts,
            self._show_load_error,
        )

    def _show_load_error(self, message: str) -> None:
        self._set_headline("Files not loaded")
        self._set_empty_results(f"Could not load files: {message}")
        self.retry_button.show()

    def _show_case_artifacts(self, results: list[dict]) -> None:
        identifier = self._identifier
        results = self._filter_results_by_content(results)
        # File-system records ($FAT1, $MBR) go last, so real files are seen first.
        results = sorted(results, key=lambda item: (item["artifact"].name or "").startswith("$"))
        if identifier:
            for item in results:
                item["snippet"] = make_snippet(
                    item["artifact"].content_text, [identifier.display.lower()]
                )
        self._populate(results, [identifier.display] if identifier else [])
        filtered = self._is_narrowed()
        self._set_empty_results(None if results else (
            "No artifacts match these filters. Try changing or clearing them." if filtered else
            "No artifacts yet. Add evidence and run an examination to extract artifacts."
        ))
        self.table_view.clearSelection()
        if results:
            self.table_view.selectRow(0)
            self._select_pending()
        else:
            self.detail_pane.set_artifact(None)
        self._set_headline(headline(
            len(results), query="", mode="Keyword", identifier=identifier,
            capped=False, regex=False, narrowed=filtered,
        ))
        self.result_summary.clear()

    def _is_narrowed(self) -> bool:
        return any(box.currentIndex() > 0 for box in (
            self.type_filter, self.content_filter, self.evidence_filter, self.date_preset,
        ))

    def _set_headline(self, text: str) -> None:
        self.headline_label.setText(text)
        self.headline_label.setToolTip(_plain(text))

    def _populate(self, results: list[dict], terms: list[str]) -> None:
        self.snippet_delegate.terms = terms
        self.table_model.populate(results)
        fit_columns(self.table_view, max_width=220)

    def _set_identifier(self, identifier: IdentifierFilter | None) -> None:
        self._identifier = identifier
        self.identifier_chip.setVisible(identifier is not None)
        if identifier is not None:
            value = identifier.display
            label = value if len(value) <= 28 else f"{value[:27]}…"
            self.identifier_chip.setText(f"{label}  ✕".replace("&", "&&"))
            self.identifier_chip.setAccessibleName(f"Remove filter {value}")
            self.identifier_chip.setToolTip(_plain(f"Remove the filter {value}"))

    def _remove_identifier(self):
        self._set_identifier(None)
        if self.query_edit.text().strip():
            self.run_query(self.query_edit.text())
        else:
            self._invalidate_search()
            self._load_case_artifacts()

    def run_query(self, query: str) -> None:
        """Search the case for this text, replacing whatever is on screen."""
        self._invalidate_search()
        self._set_identifier(None)
        self.query_edit.setText(query)
        if self._search_active and query.strip():
            self._rerun_pending = True
        else:
            self._on_search()

    def show_identifier(self, identifier: IdentifierFilter) -> None:
        """List the files that hold one identifier."""
        # The count the investigator clicked was taken within the range.
        self._reset_filters(keep_range=True)
        self._set_identifier(identifier)
        self._load_case_artifacts()

    def show_artifact(self, db_id: int) -> None:
        """Select one file in the case inventory."""
        self._reset_filters()
        self._pending_select = db_id
        self._load_case_artifacts()

    def _select_pending(self) -> None:
        db_id, self._pending_select = self._pending_select, None
        if db_id is None:
            return
        for row in range(self.table_model.rowCount()):
            if self.table_model.get_artifact_at_row(row).id == db_id:
                self.table_view.selectRow(row)
                self.table_view.scrollTo(self.table_model.index(row, 2))
                return

    def _show_all_artifacts(self):
        self._reset_filters()
        self._load_case_artifacts()

    def _reset_filters(self, *, keep_range: bool = False):
        self._invalidate_search()
        self._rerun_pending = False
        self._set_identifier(None)
        self.query_edit.clear()
        self.type_filter.setCurrentIndex(0)
        self.content_filter.setCurrentIndex(0)
        self.evidence_filter.setCurrentIndex(0)
        if not keep_range and self.time_filter() is not None:
            self._show_time_filter(None)
            self.time_filter_changed.emit(None)
        self.regex_check.setChecked(False)
        self._last_search_query = ""

    def _on_search(self):
        if not self.search_service or not self.case_context:
            QMessageBox.warning(self, "Not Ready", "Search service not available")
            return

        query = self.query_edit.text().strip()
        if not query:
            self._invalidate_search()
            self._last_search_query = ""
            self._load_case_artifacts()
            return
        if self._search_active:
            return
        self._search_active = True
        self._search_generation += 1
        # One search runs at a time, so the page can remember which it is.
        self._active_generation = self._search_generation
        self._last_search_query = query

        mode_idx = self.mode_tabs.currentIndex()
        modes = ["Keyword", "Semantic", "Hybrid"]
        mode = modes[mode_idx]
        self._active_mode = mode

        artifact_type = None
        if self.type_filter.currentIndex() > 0:
            artifact_type = ArtifactType(self.type_filter.currentText())

        time_filter = self.time_filter()
        self._active_regex = self.regex_check.isChecked() and mode != "Semantic"
        self._active_identifier = self._identifier
        self._active_narrowed = self._is_narrowed()

        # Captured now: the user or case may change before the search returns.
        getter = getattr(self.nav, "get_current_user", None)
        self._active_audit = (
            self.case_context.case_id,
            getter() if callable(getter) else None,
            {
                "query": query,
                "mode": mode,
                "type": artifact_type.value if artifact_type else None,
                "field": time_filter.field if time_filter else None,
                "start": (
                    time_filter.start.isoformat()
                    if time_filter and time_filter.start else None
                ),
                "end": (
                    time_filter.end.isoformat() if time_filter and time_filter.end else None
                ),
                "undated": bool(time_filter and time_filter.undated),
                "regex": self._active_regex,
                "evidence_id": self.evidence_filter.currentData(),
                "identifier": (
                    f"{self._identifier.entity_type.value}:{self._identifier.normalized_value}"
                    if self._identifier else None
                ),
            },
        )

        # Show progress
        self.progress_bar.show()
        self.search_btn.setEnabled(False)

        # Run search in background thread
        self._worker_thread = QThread()
        qt_threads.track(self._worker_thread)
        self._worker = SearchWorker(
            self.search_service, 
            self.case_context.case_id, 
            query, 
            mode, 
            artifact_type,
            time_filter,
            regex=self._active_regex,
            evidence_id=self.evidence_filter.currentData(),
        )
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        # Bound methods, not lambdas: Qt queues these onto the GUI thread.
        self._worker.finished.connect(self._deliver_search_results)
        self._worker.error.connect(self._deliver_search_error)
        self._worker.finished.connect(self._worker_thread.quit)
        self._worker.finished.connect(self._worker.deleteLater)
        self._worker.error.connect(self._worker_thread.quit)
        self._worker.error.connect(self._worker.deleteLater)
        self._worker_thread.finished.connect(self._search_thread_finished)
        self._worker_thread.finished.connect(self._worker_thread.deleteLater)
        self._worker_thread.start()

    def _invalidate_search(self):
        self._search_generation += 1
        if self.loader is not None:
            self.loader.cancel("files")
        self._last_search_query = ""
        self.progress_bar.hide()

    def _deliver_search_results(self, results: list[dict]):
        # Audited even when superseded: the search still ran.
        extra = {"results": len(results)}
        if self._active_audit[2]["mode"] == "Hybrid":
            warning = getattr(self.search_service, "last_warning", None)
            if warning:
                extra["warning"] = warning
        audited = self._audit_search("success", extra)
        if self._active_generation == self._search_generation:
            self._on_search_finished(results)
            if not audited:
                self.result_summary.setText(
                    f"{self.result_summary.text()}\n⚠️ This search was not written "
                    "to the audit trail.".strip()
                )

    def _deliver_search_error(self, error: str):
        self._audit_search("failure", {}, error)
        if self._active_generation == self._search_generation:
            self._on_search_error(error)

    def _audit_search(self, result: str, extra: dict, error: str | None = None) -> bool:
        """Record one search in its own session, away from the worker threads."""
        session = getattr(self.search_service, "session", None)
        if session is None:
            return True  # nothing is stored behind this search service
        case_id, user, details = self._active_audit
        try:
            with Session(session.get_bind()) as audit_session:
                AuditService(audit_session).log_event(
                    event_type="search", action="search", result=result, user=user,
                    case_id=case_id, details={**details, **extra}, error_message=error,
                )
                audit_session.commit()
        except Exception:
            logging.getLogger(__name__).warning("Search was not audited", exc_info=True)
            return False
        return True

    def _search_thread_finished(self):
        self._search_active = False
        self.progress_bar.hide()
        self.search_btn.setEnabled(True)
        if self._rerun_pending:
            self._rerun_pending = False
            # Not from inside the old thread's own signal.
            QTimer.singleShot(0, self._on_search)

    def _search_terms(self, query: str) -> list[str]:
        """What to mark in the result rows."""
        if getattr(self, "_active_regex", False):
            return []
        if " " not in query:
            return [query.strip('"*')] if query.strip('"*') else []
        return [
            word for word in re.findall(r"\w+", query)
            if word not in ("AND", "OR", "NOT", "NEAR")
        ]

    def _on_search_finished(self, results: list[dict]):
        self.progress_bar.hide()
        identifier = getattr(self, "_active_identifier", None)
        if identifier:
            ids = self.search_service.artifact_ids_for_identifier(
                self.case_context.case_id, identifier
            )
            results = [item for item in results if item["artifact"].id in ids]
        returned_count = len(results)
        results = self._filter_results_by_content(results)
        self._populate(results, self._search_terms(self._last_search_query))
        self._set_empty_results(None if results else
                                "No results found. Try another query or clear your filters.")
        self.table_view.clearSelection()
        if results:
            self.table_view.selectRow(0)
        else:
            self.detail_pane.set_artifact(None)
        mode = getattr(self, "_active_mode", "Keyword")
        regex = getattr(self, "_active_regex", False)
        capped = getattr(self.search_service, "last_capped", False)
        self._set_headline(headline(
            len(results), query=self._last_search_query, mode=mode, identifier=identifier,
            capped=capped, regex=regex, narrowed=getattr(self, "_active_narrowed", False),
        ))
        notices = []
        if self.content_filter.currentData() != "all":
            notices.append(
                f"{len(results)} of {returned_count} returned result(s) · "
                "content filter applied after search limits"
            )
        if regex and capped:
            notices.append("Regex search stopped at its limit; there may be more matches.")
        warning = getattr(self.search_service, "last_warning", None) if mode == "Hybrid" else None
        if warning:
            notices.append(f"⚠️ {warning}")
        self.result_summary.setText("\n".join(notices))

    def _on_search_error(self, error: str):
        self.progress_bar.hide()
        # Said in place, so the previous search's list is not left looking current.
        self._populate([], [])
        self.detail_pane.set_artifact(None)
        self._set_headline("Search did not run")
        self._set_empty_results(error)
        self.result_summary.setText("")

    def _on_index(self, rebuild=False):
        if not self.search_service or not self.case_context:
            return
        
        self.index_status_label.setText("Starting semantic indexing…")
        self.index_status_label.show()
        self.index_progress_bar.setValue(0)
        self.index_progress_bar.setFormat("Preparing…")
        self.index_progress_bar.show()
        self.index_btn.setEnabled(False)
        self.rebuild_index_btn.setEnabled(False)
        self.index_btn.setText("Indexing…")
        
        # Run indexing in background
        self._index_thread = QThread()
        qt_threads.track(self._index_thread)
        self._index_worker = IndexWorker(self.search_service, self.case_context.case_id, rebuild)
        self._index_worker.moveToThread(self._index_thread)
        self._index_thread.started.connect(self._index_worker.run)
        self._index_worker.progress.connect(self._on_index_progress)
        self._index_worker.finished.connect(self._on_index_finished)
        self._index_worker.error.connect(self._on_index_error)
        self._index_worker.error.connect(self._index_thread.quit)
        self._index_worker.error.connect(self._index_worker.deleteLater)
        self._index_worker.finished.connect(self._index_thread.quit)
        self._index_worker.finished.connect(self._index_worker.deleteLater)
        self._index_thread.finished.connect(self._index_thread.deleteLater)
        self._index_thread.start()

    def _on_index_finished(self, result: dict):
        self.index_btn.setEnabled(True)
        self.rebuild_index_btn.setEnabled(True)
        self.index_btn.setText("Index for Semantic Search")
        if "error" in result:
            self.index_status_label.setText(f"Semantic indexing failed: {result['error']}")
            self.index_progress_bar.hide()
            QMessageBox.critical(self, "Index Error", result["error"])
        else:
            indexed = result.get("indexed", 0)
            total = result.get("total", 0)
            failures = result.get("errors") or []
            message = f"Indexed {indexed} of {total} eligible artifacts."
            if total:
                self.index_progress_bar.setValue(1000)
                self.index_progress_bar.setFormat(f"Complete · {total:,}/{total:,} artifacts")
                self.index_status_label.setText(
                    f"Semantic indexing complete · {indexed:,} indexed · "
                    f"{len(failures):,} failed"
                )
            else:
                self.index_progress_bar.hide()
                self.index_status_label.setText(
                    result.get("message", "No text-bearing artifacts need indexing.")
                )
            if failures:
                message += "\n\nSome artifacts could not be indexed:\n" + "\n".join(failures[:8])
                if len(failures) > 8:
                    message += f"\n…and {len(failures) - 8} more."
            elif not total:
                message = result.get("message", "No text-bearing artifacts need indexing.")
            selected_row = self.table_view.currentIndex().row()
            self._populate(self.table_model._search_results, self.snippet_delegate.terms)
            if 0 <= selected_row < self.table_model.rowCount():
                self.table_view.selectRow(selected_row)
            QMessageBox.information(self, "Indexing Complete", message)

    def _on_index_error(self, error: str):
        self.index_status_label.setText(f"Semantic indexing failed: {error}")
        self.index_progress_bar.hide()
        self.index_btn.setEnabled(True)
        self.rebuild_index_btn.setEnabled(True)
        self.index_btn.setText("Index for Semantic Search")
        QMessageBox.critical(self, "Index Error", error)

    def _on_index_progress(
        self,
        message: str,
        current: int,
        total: int,
        indexed: int,
        failed: int,
    ) -> None:
        if total > 0:
            bounded = max(0, min(total, current))
            value = int(bounded * 1000 / total)
            self.index_progress_bar.setValue(value)
            self.index_progress_bar.setFormat(
                f"{bounded:,}/{total:,} artifacts · {value // 10}%"
            )
        else:
            self.index_progress_bar.setValue(0)
            self.index_progress_bar.setFormat("Preparing…")
        self.index_status_label.setText(
            f"{message} · {indexed:,} indexed · {failed:,} failed"
        )

    def _on_selection_changed(self):
        indexes = self.table_view.selectionModel().selectedRows()
        if indexes:
            row = indexes[0].row()
            result = self.table_model.get_result_at_row(row)
            if result:
                self._show_in_pane(
                    result["artifact"], result.get("snippet", ""), result.get("matched_fields")
                )
                return
        self.detail_pane.set_artifact(None)

    def _show_in_pane(self, artifact, snippet="", matched_fields=None):
        query = self._last_search_query or (
            self._identifier.display if self._identifier else ""
        )
        self.detail_pane.set_artifact(artifact, query, snippet, matched_fields)
        lookup = getattr(self.search_service, "artifact_identifiers", None)
        if lookup and self.case_context:
            self.detail_pane.set_also_here(lookup(self.case_context.case_id, artifact.id))

    def _on_delete_artifact(self):
        artifact = self.detail_pane._artifact
        if artifact is None or self.search_service is None or self.case_context is None:
            return
        answer = QMessageBox.question(
            self,
            "Delete extracted artifact?",
            _plain(
                f"Permanently delete {artifact.artifact_id} — {artifact.name}?\n\n"
                "This removes the artifact record, extracted text/chunks, entity and "
                "timeline results, graph links, and finding links. Registered evidence "
                "and source files are not deleted. This cannot be undone."
            ),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        getter = getattr(self.nav, "get_current_user", None)
        user = getter() if callable(getter) else None
        if user is None:
            QMessageBox.warning(
                self, "Investigator required", "A signed-in investigator is required."
            )
            return
        try:
            deleted = self.search_service.delete_artifact(
                self.case_context.case_id, artifact.id, user
            )
            if not deleted:
                raise ValueError("The artifact no longer exists in this case.")
            self.search_service.session.commit()
            self.search_service.session.expire_all()
        except Exception as exc:
            self.search_service.session.rollback()
            QMessageBox.critical(self, "Artifact deletion failed", str(exc))
            return
        self.detail_pane.set_artifact(None)
        if self._last_search_query:
            self._on_search()
        else:
            self._load_case_artifacts()

    def _on_result_double_clicked(self, index):
        artifact = self.table_model.get_artifact_at_row(index.row())
        if artifact is None:
            return
        # Open the in-app, maximized viewer immediately. It renders a standalone
        # PDF with QtPdf and uses the extracted text for other document formats;
        # double-click no longer waits on external-file materialization.
        self._show_in_pane(artifact)
        self.detail_pane._open_document_viewer()

    def _forget_open_thread(self, thread: QThread):
        if thread in self._open_threads:
            self._open_threads.remove(thread)

    @staticmethod
    def _open_in_word(path: str, query: str) -> bool:
        """Open Word and use its Find selection to highlight the query."""
        try:
            encoded_path = base64.b64encode(path.encode("utf-8")).decode("ascii")
            encoded_query = base64.b64encode(query.encode("utf-8")).decode("ascii")
            script = rf"""
$ErrorActionPreference = 'Stop'
$p = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded_path}'))
$q = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded_query}'))
try {{
    $word = New-Object -ComObject Word.Application
    # Automation enables macros by default; evidence must never run them.
    $word.AutomationSecurity = 3
    $word.Visible = $true
    $doc = $word.Documents.Open($p, $false, $true)
    if ($q) {{
        $find = $word.Selection.Find
        $find.ClearFormatting()
        $find.Text = $q
        $find.Forward = $true
        $find.Wrap = 1
        [void]$find.Execute()
    }}
}} catch {{ Start-Process -FilePath $p }}
"""
            creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            creation_flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creation_flags,
            )
            return True
        except OSError:
            return False

    @staticmethod
    def _open_external_document(path: str, query: str) -> bool:
        extension = Path(path).suffix.lower()
        if extension in {".doc", ".docx", ".rtf"} and ArtifactsSearchPage._open_in_word(path, query):
            return True

        url = QUrl.fromLocalFile(path)
        if extension == ".pdf" and query:
            # Chromium/Edge's built-in PDF viewer honors #search= and selects
            # the matching text when the PDF contains searchable text.
            url.setFragment("search=" + query)
            edge_paths = [
                Path(os.environ.get("ProgramFiles(x86)", "")) / "Microsoft/Edge/Application/msedge.exe",
                Path(os.environ.get("ProgramFiles", "")) / "Microsoft/Edge/Application/msedge.exe",
                Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
            ]
            edge = next((candidate for candidate in edge_paths if candidate.is_file()), None)
            if edge is not None:
                creation_flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                creation_flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                subprocess.Popen(
                    [str(edge), url.toString()],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation_flags,
                )
                return True
        return QDesktopServices.openUrl(url)

    @Slot(dict, str)
    def _on_artifact_file_ready(self, result: dict, query: str):
        if result.get("error"):
            self.detail_pane.match_status.setText("External document open failed.")
            QMessageBox.warning(self, "Cannot Open Document", result["error"])
            return
        path = result.get("path")
        if not path or not self._open_external_document(path, query):
            QMessageBox.warning(
                self, "Cannot Open Document",
                "Windows could not launch an application for this document type.",
            )
            return
        self.detail_pane.match_status.setText(
            f"Opened a temporary extracted copy externally. Search requested: {query or '(none)'}. "
            "The viewer highlights it only if the document contains the term."
        )
