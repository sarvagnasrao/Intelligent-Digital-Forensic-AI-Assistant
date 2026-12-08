"""Case top bar: identity, command box, evidence seal and AI chip."""
from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Literal

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QWidget,
)

from app.evidence.service import SealState
from app.i18n import tr
from app.ui.base import ElidedLabel
from app.util.time import format_local_date


@dataclass(frozen=True)
class AIChipState:
    text: str
    tone: Literal["brass", "good", "neutral", "bad"]


def ai_chip_state(
    provider: str | None, ollama_ok: bool | None, model_available: bool | None
) -> AIChipState:
    """What the selected model can do. Cloud is flagged because data leaves."""
    if provider == "openai":
        return AIChipState("Cloud AI on", "brass")
    if ollama_ok is False or model_available is False:
        return AIChipState("Local AI unavailable", "bad")
    if ollama_ok and model_available:
        return AIChipState("Local AI ready", "good")
    return AIChipState("Checking", "neutral")


_SEAL_NOTE = (
    "Reports the last verification, not the current contents. "
    "Select to open Evidence."
)


class CaseTopBar(QFrame):
    command_requested = Signal()
    seal_activated = Signal()
    edit_case_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CaseTopBar")
        self.setFixedHeight(52)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(8)

        identity = QHBoxLayout()
        identity.setSpacing(8)
        self.title_label = ElidedLabel("No case loaded")
        self.title_label.setObjectName("Headline")
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred
        )
        # An explicit minimum lets it shrink below the full text and elide.
        self.title_label.setMinimumWidth(1)
        identity.addWidget(self.title_label)
        self.details_button = QToolButton()
        self.details_button.setText("▾")
        self.details_button.setToolTip("Case details")
        self.details_button.setAccessibleName("Case details")
        self.details_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.details_button.setMenu(QMenu(self.details_button))
        identity.addWidget(self.details_button)
        self.number_label = QLabel()
        self.number_label.setObjectName("Mono")
        self.number_label.setTextFormat(Qt.TextFormat.PlainText)
        identity.addWidget(self.number_label)
        identity.addStretch(1)
        layout.addLayout(identity, 3)

        self.command_button = QPushButton(tr("Search or run a command") + "   Ctrl K")
        self.command_button.setAccessibleName("Search this case or run a command")
        self.command_button.setMinimumWidth(240)
        self.command_button.setMaximumWidth(420)
        self.command_button.clicked.connect(self.command_requested.emit)
        layout.addWidget(self.command_button, 2)
        layout.addStretch(1)

        self.seal_button = QPushButton()
        self.seal_button.setObjectName("SealChip")
        self.seal_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.seal_button.clicked.connect(self.seal_activated.emit)
        layout.addWidget(self.seal_button)

        self.ai_chip = QLabel()
        self.ai_chip.setObjectName("AIChip")
        self.ai_chip.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.ai_chip)

        # Parented to this bar, so it only fires while the case shell shows.
        shortcut = QShortcut(QKeySequence("Ctrl+K"), self)
        shortcut.activated.connect(self.command_requested.emit)

        self.set_ai_state(AIChipState("Checking", "neutral"))
        self.seal_button.hide()

    def set_case_context(
        self, case_id: str, title: str, status: str, priority: str, investigator: str
    ) -> None:
        title = str(title or "").strip()
        number = str(case_id or "").strip()
        self.title_label.setText(title or number or "No case loaded")
        self.title_label.setToolTip(f"<qt>{html.escape(title)}</qt>" if title else "")
        self.number_label.setText(number)

        menu = self.details_button.menu()
        menu.clear()
        for line in (
            f"Status: {str(status or 'Unknown').replace('_', ' ').title()}",
            f"Priority: {str(priority or 'Normal').replace('_', ' ').title()}",
            f"Investigator: {str(investigator or 'Unassigned').strip()}",
        ):
            # "&" would otherwise become a keyboard mnemonic and vanish.
            menu.addAction(line.replace("&", "&&")).setEnabled(False)
        menu.addSeparator()
        menu.addAction(tr("Edit case")).triggered.connect(
            lambda: self.edit_case_requested.emit()
        )

    def set_seal(self, seal: SealState | None) -> None:
        """Show the seal, or nothing when it could not be read."""
        self.seal_button.setVisible(seal is not None)
        if seal is None:
            return
        note = _SEAL_NOTE
        if seal.oldest_verified:
            note += f"\nOldest verification: {format_local_date(seal.oldest_verified)}"
        self.seal_button.setText(seal.text)
        self.seal_button.setToolTip(note)
        self.seal_button.setAccessibleDescription(note)
        self._set_tone(self.seal_button, seal.tone)

    def set_ai_state(self, state: AIChipState) -> None:
        self.ai_chip.setText(state.text)
        self._set_tone(self.ai_chip, state.tone)

    @staticmethod
    def _set_tone(widget: QWidget, tone: str) -> None:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
