"""An AI answer split into claims, each ticked against its source by hand.

Answer text, file names and passages are untrusted, so they are shown as plain
text. Ticks are not stored: they last as long as the widget does.
"""
from __future__ import annotations

import html
import re
from datetime import datetime

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.ai.claims import Segment, split_claims
from app.analysis.extractors import extract_entities
from app.analysis.relationships import PAIRING_EXCLUDED_TYPES
from app.ui.base import ElidedLabel
from app.ui.markdown import MarkdownView, looks_like_markdown
from app.ui.theme.tokens import Color, Spacing
from app.util.time import format_local_date

_LABEL = re.compile(r"\s*\[Source\s+(\d+(?:\s*,\s*\d+)*)\]", re.IGNORECASE)


def _label(text: str, name: str = "") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    # A long unbroken value (a hash, a path) must not widen the page.
    label.setMinimumWidth(0)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if name:
        label.setObjectName(name)
    return label


def _body(text: str) -> QWidget:
    if not looks_like_markdown(text):
        return _label(text)
    view = MarkdownView(text)
    view.setStyleSheet("QTextBrowser { background: transparent; border: none; padding: 0; }")
    return view


def _restyle(widget: QWidget, name: str, value: bool) -> None:
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class ClaimAnswerView(QWidget):
    """One answer to a case question."""

    ticks_changed = Signal()
    source_clicked = Signal(int)

    def __init__(self, answer: str, citations: list[dict], parent: QWidget | None = None,
                 *, retrieved: int | None = None):
        super().__init__(parent)
        self.answer = answer
        self.citations = citations
        self._claims: list[tuple[QCheckBox, Segment]] = []
        numbers = {
            c["source_number"] for c in citations if isinstance(c.get("source_number"), int)
        }
        segments = split_claims(answer, numbers)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.MD, 0, Spacing.MD, 0)
        layout.setSpacing(Spacing.SM)

        top = QHBoxLayout()
        banner = QLabel("AI wrote this. Check each claim.")
        banner.setObjectName("AIChip")
        banner.setProperty("tone", "brass")
        top.addWidget(banner)
        top.addStretch(1)
        self.counter = QLabel()
        self.counter.setObjectName("Faint")
        top.addWidget(self.counter)
        layout.addLayout(top)

        used = len(numbers) or len(citations)
        if retrieved and used < retrieved:
            layout.addWidget(_label(f"Used {used} of {retrieved} sources", "Faint"))

        if not segments:
            layout.addWidget(_body(answer))
        for segment in segments:
            if not segment.text.strip():
                continue
            if segment.kind == "claim":
                layout.addWidget(self._claim_row(segment))
            elif segment.kind == "unsourced":
                layout.addWidget(self._unsourced_row(segment))
            else:
                layout.addWidget(_body(segment.text.strip()))
        if self._claims:
            layout.addWidget(_label("Ticks last only for this session.", "Faint"))
        self._count()

    def _claim_row(self, segment: Segment) -> QFrame:
        def drop_shown(match: re.Match) -> str:
            # A label naming a source that was never sent stays in the text.
            listed = {int(n) for n in match.group(1).split(",")}
            return "" if listed <= set(segment.sources) else match.group(0)

        text = _LABEL.sub(drop_shown, segment.text).strip()
        row = QFrame()
        row.setObjectName("ClaimRow")
        layout = QHBoxLayout(row)
        box = QCheckBox()
        box.setAccessibleName(f"Checked against source: {text}")
        layout.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.addWidget(_label(text))
        badges = QHBoxLayout()  # under the sentence, not across the row from it
        column.addLayout(badges)
        layout.addLayout(column, 1)
        for number in segment.sources:
            badge = QPushButton(str(number))
            badge.setObjectName("SourceBadge")
            badge.setAccessibleName(f"Show source {number}")
            badge.setCursor(Qt.CursorShape.PointingHandCursor)
            badge.clicked.connect(lambda _=False, n=number: self.source_clicked.emit(n))
            badges.addWidget(badge)
        badges.addStretch(1)
        state = QLabel("Not checked")
        state.setObjectName("Faint")
        layout.addWidget(state, 0, Qt.AlignmentFlag.AlignTop)

        def toggled(on: bool) -> None:
            state.setText("Checked" if on else "Not checked")
            _restyle(row, "checked", on)
            self._count()
            self.ticks_changed.emit()

        box.toggled.connect(toggled)
        self._claims.append((box, segment))
        return row

    def _unsourced_row(self, segment: Segment) -> QFrame:
        row = QFrame()
        row.setObjectName("UnsourcedRow")
        layout = QHBoxLayout(row)
        layout.addWidget(_label(segment.text.strip()), 1)
        note = QLabel("no source")
        note.setObjectName("Faint")
        layout.addWidget(note, 0, Qt.AlignmentFlag.AlignTop)
        return row

    def _count(self) -> None:
        self.counter.setVisible(bool(self._claims))
        self.counter.setText(f"{len(self.ticked())} of {len(self._claims)} checked")

    def ticked(self) -> list[Segment]:
        return [segment for box, segment in self._claims if box.isChecked()]

    def set_ticking_enabled(self, enabled: bool) -> None:
        for box, _segment in self._claims:
            box.setEnabled(enabled)


def _when(value: str | None) -> str:
    try:
        return format_local_date(datetime.fromisoformat(value), "%d %b %H:%M")
    except (TypeError, ValueError):
        return "no date"


def _passage(snippet: str, limit: int = 200) -> QLabel:
    """A passage cut to size around its identifiers, which are marked."""

    def identifiers(text: str):
        return [e for e in extract_entities(text) if e.entity_type not in PAIRING_EXCLUDED_TYPES]

    if len(snippet) > limit:
        found = identifiers(snippet)
        start = max(0, found[0].start - 60) if found and found[0].end > limit - 3 else 0
        cut = snippet[start:start + limit - 3]
        tail = "..." if start + len(cut) < len(snippet) else ""
        snippet = ("..." if start else "") + cut + tail

    marks = identifiers(snippet)
    label = _label(snippet, "Mono")
    if not marks:
        return label
    parts, done = [], 0
    for mark in sorted(marks, key=lambda e: e.start):
        if mark.start < done:
            continue
        parts.append(html.escape(snippet[done:mark.start]))
        parts.append(
            f'<span style="color:{Color.BRASS.name()}; font-weight:700">'
            f"{html.escape(snippet[mark.start:mark.end])}</span>"
        )
        done = mark.end
    parts.append(html.escape(snippet[done:]))
    # Everything from evidence is escaped above; only the spans are markup.
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setText("".join(parts))
    return label


class SourceCard(QFrame):
    """One passage that was sent to the model."""

    opened = Signal(int)

    def __init__(self, citation: dict, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("SourceCard")
        self.number = citation.get("source_number")

        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        if self.number is not None:
            badge = QLabel(str(self.number))
            badge.setObjectName("SourceNumber")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            head.addWidget(badge)
        head.addWidget(
            ElidedLabel(str(citation.get("name") or citation.get("artifact_id") or "Unknown")), 1
        )
        when = QLabel(_when(citation.get("time")))
        when.setObjectName("Faint")
        head.addWidget(when)
        layout.addLayout(head)

        snippet = " ".join(str(citation.get("snippet") or "").split())
        if snippet:
            layout.addWidget(_passage(snippet))

        db_id = citation.get("db_id")
        if isinstance(db_id, int):
            button = QPushButton("Open file")
            button.setProperty("secondary", True)
            button.clicked.connect(lambda: self.opened.emit(db_id))
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)

    def set_selected(self, selected: bool) -> None:
        _restyle(self, "selected", selected)
