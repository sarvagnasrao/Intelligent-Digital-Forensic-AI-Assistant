"""The chain of proof: each linked file, its examination and its evidence item."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app.evidence.service import SealState
from app.findings.service import ProofFile, ProofGroup
from app.ui.base import ElidedLabel
from app.util.time import format_local_date

_RELEVANCE = {"supports": "Supports", "contradicts": "Contradicts", "contextual": "Context"}


def _label(text: str, name: str = "") -> QLabel:
    """Evidence supplies much of this text, so it is never read as markup."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setObjectName(name)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    # Unbroken evidence text must not widen the column.
    label.setMinimumWidth(1)
    return label


def _card(name: str = "Panel") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName(name)
    box = QVBoxLayout(frame)
    box.setContentsMargins(12, 8, 12, 8)
    box.setSpacing(4)
    return frame, box


class ProofChain(QWidget):
    unlink_requested = Signal(int)  # artifact database id
    open_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.set_groups(None)

    def set_groups(self, groups: list[ProofGroup] | None) -> None:
        """Show a finding's chain; None means no finding is selected."""
        while self._layout.count():
            widget = self._layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._layout.addWidget(_label("Chain of proof", "Headline"))
        if groups is None:
            self._layout.addWidget(_label("Select a finding to see its chain of proof.", "Faint"))
        elif not groups:
            self._layout.addWidget(_label(
                "No files linked yet. Use More, then Link file, to add one.", "Faint"))
        for group in groups or []:
            for found in group.files:
                self._layout.addWidget(self._file(found))
            self._layout.addWidget(self._examination(group))
            self._layout.addWidget(self._evidence(group))
        self._layout.addStretch()

    def _file(self, found: ProofFile) -> QFrame:
        frame, box = _card()
        name = ElidedLabel(found.label)
        name.setToolTip(f"<p>{html.escape(found.label)}</p>")
        box.addWidget(name)
        when = (f"{found.time_field.capitalize()} "
                f"{format_local_date(found.time, '%d %b %Y %H:%M')}" if found.time else "No date")
        relevance = _RELEVANCE.get(found.relevance, found.relevance)
        box.addWidget(_label(f"{relevance}. {when}", "Faint"))
        if found.snippet:
            box.addWidget(_label(found.snippet, "Mono"))
        digest = found.sha256
        shown = f"{digest[:8]}…{digest[-8:]}" if digest else "not recorded"
        line = _label(f"{found.artifact_id}\nSHA-256 {shown}", "Faint")
        if digest:
            line.setToolTip(f"<p>SHA-256 {html.escape(digest)}</p>")
        box.addWidget(line)
        row = QHBoxLayout()
        for text, signal in (("Open", self.open_requested), ("Unlink", self.unlink_requested)):
            button = QPushButton(text)
            button.setAccessibleName(f"{text} {found.artifact_id}")
            button.clicked.connect(
                lambda _=False, s=signal, key=found.db_id: s.emit(key))
            row.addWidget(button)
        row.addStretch()
        box.addLayout(row)
        return frame

    @staticmethod
    def _examination(group: ProofGroup) -> QFrame:
        frame, box = _card()
        if group.examination:
            box.addWidget(_label(group.examination))
        else:
            box.addWidget(_label("Examination record missing", "ProofMissing"))
        return frame

    @staticmethod
    def _evidence(group: ProofGroup) -> QFrame:
        frame, box = _card("ProofEvidence")
        if group.evidence is None or group.hash_state is None:
            frame.setProperty("tone", "bad")
            box.addWidget(_label("Evidence unavailable", "ProofMissing"))
            return frame
        # The seal's words, for this one item.
        seal = SealState(group.hash_state, unverified=1)
        frame.setProperty("tone", seal.tone)
        box.addWidget(_label(group.evidence))
        state = _label(seal.text, "ProofState")
        state.setProperty("tone", seal.tone)
        box.addWidget(state)
        return frame
