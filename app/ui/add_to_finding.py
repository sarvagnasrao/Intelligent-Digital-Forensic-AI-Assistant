"""Dialog that puts files from the Files page onto a draft finding."""
from __future__ import annotations

import html

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QVBoxLayout,
)

from app.audit.service import AuditService

NEW_FINDING = "New finding"


class AddToFindingDialog(QDialog):
    """Pick a draft (or name a new one); accepting commits the links."""

    def __init__(self, service, case_id, artifacts, user, parent=None):
        super().__init__(parent)
        self.service = service
        self.case_id = case_id
        self.artifacts = artifacts
        self.user = user
        self.added = 0
        self.setWindowTitle("Add to finding")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        count = len(artifacts)
        # File names come from evidence: never let Qt read them as markup.
        heading = QLabel()
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        if count == 1:
            name = artifacts[0].name
            # A name with no spaces cannot wrap and would stretch the dialog.
            heading.setText(
                heading.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, 380)
            )
            heading.setToolTip(html.escape(name))
        else:
            heading.setText(f"{count} files")
        layout.addWidget(heading)
        self.files = QListWidget()
        self.files.addItems([artifact.name for artifact in artifacts])
        self.files.setMaximumHeight(140)
        self.files.setVisible(count > 1)
        layout.addWidget(self.files)

        form = QFormLayout()
        self.target = QComboBox()
        self.target.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.target.setMinimumContentsLength(28)
        self.target.addItem(NEW_FINDING, None)
        for finding in service.draft_targets(case_id):
            self.target.addItem(f"{finding.finding_id}: {finding.title}", finding.id)
        form.addRow("Finding", self.target)
        self.title_edit = QLineEdit()
        self.title_edit.setMaxLength(256)
        form.addRow("Title", self.title_edit)
        self.relevance = QComboBox()
        for label, value in (
            ("Supports", "supports"),
            ("Contradicts", "contradicts"),
            ("Context only", "contextual"),
        ):
            self.relevance.addItem(label, value)
        form.addRow("This evidence", self.relevance)
        layout.addLayout(form)
        self.target.currentIndexChanged.connect(
            lambda: self.title_edit.setEnabled(self.target.currentData() is None)
        )

        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        add = buttons.addButton("Add", QDialogButtonBox.ButtonRole.AcceptRole)
        add.setProperty("primary", True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self) -> None:
        finding_id = self.target.currentData()
        title = self.title_edit.text().strip()
        if finding_id is None and not title:
            self.message.setText("Give the new finding a title.")
            return
        session = self.service.session
        try:
            if finding_id is None:
                finding = self.service.create_finding(self.case_id, title, "", self.user)
                finding_id = finding.id
                AuditService(session).log_event(
                    event_type="finding", action="create", result="success", user=self.user,
                    case_id=self.case_id, target_type="finding", target_id=finding_id,
                    details={"finding_id": finding.finding_id},
                )
            self.added = self.service.add_sources(
                finding_id,
                [artifact.id for artifact in self.artifacts],
                self.relevance.currentData(),
                self.user,
            )
            session.commit()
        except Exception as exc:  # shown in the dialog so nothing is half-written
            session.rollback()
            self.message.setText(str(exc))
            return
        super().accept()
