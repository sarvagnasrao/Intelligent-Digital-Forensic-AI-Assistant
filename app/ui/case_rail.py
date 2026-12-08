"""The narrow case rail: one button per stage of a case."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QSize, Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFrame, QLabel, QMenu, QToolButton, QVBoxLayout, QWidget

from app.i18n import tr
from app.ui.icons import button_icon
from app.ui.theme.themed import ThemedWidget
from app.ui.theme.tokens import Color

RAIL_ITEMS: tuple[tuple[str, str], ...] = (
    ("overview", "Board"),
    ("evidence", "Evidence"),
    ("examination", "Examine"),
    ("artifacts", "Files"),
    ("ai", "Ask AI"),
    ("findings", "Findings"),
    ("reports", "Report"),
    ("audit", "History"),
)

_ICONS = {
    "overview": "overview", "evidence": "cube", "examination": "flask",
    "artifacts": "search", "ai": "ai", "findings": "flag",
    "reports": "report", "audit": "clock",
}


def rail_key(page_key: str) -> str:
    """The rail button that stands for a page. Entities is opened from the board."""
    return "overview" if page_key == "entities" else page_key


class CaseRail(ThemedWidget, QFrame):
    page_requested = Signal(str)
    cases_requested = Signal()
    settings_requested = Signal()
    about_requested = Signal()
    logout_requested = Signal()
    notifications_requested = Signal(QPoint)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("CaseRail")
        self.setFixedWidth(80)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 10)
        layout.setSpacing(4)

        self.mark_button = self._tool("ID", "All cases")
        self.mark_button.setObjectName("RailMark")
        self.mark_button.clicked.connect(self.cases_requested.emit)
        layout.addWidget(self.mark_button)
        layout.addSpacing(6)

        self._buttons: dict[str, QToolButton] = {}
        self._dots: dict[str, QLabel] = {}
        for key, label in RAIL_ITEMS:
            button = self._tool(tr(label), label)
            button.setCheckable(True)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIconSize(QSize(20, 20))
            button.setFixedSize(68, 50)
            button.clicked.connect(lambda _checked=False, k=key: self._request(k))
            dot = QLabel("●", button)
            dot.setObjectName("RailDot")
            dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            dot.move(52, 2)
            dot.hide()
            self._buttons[key], self._dots[key] = button, dot
            layout.addWidget(button)
        layout.addStretch(1)

        self.notifications_button = self._tool("", "Notifications")
        self.notifications_button.clicked.connect(
            lambda: self.notifications_requested.emit(
                self.notifications_button.mapToGlobal(
                    self.notifications_button.rect().topRight()
                )
            )
        )
        layout.addWidget(self.notifications_button)

        self.user_button = self._tool("?", "Account menu")
        self.user_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.user_button)
        self.name_action = menu.addAction("")
        self.name_action.setEnabled(False)
        menu.addSeparator()
        self.settings_action = menu.addAction(tr("Settings"))
        self.settings_action.triggered.connect(lambda: self.settings_requested.emit())
        self.about_action = menu.addAction(tr("About IDFA"))
        self.about_action.triggered.connect(lambda: self.about_requested.emit())
        self.logout_action = menu.addAction(tr("Log out"))
        self.logout_action.triggered.connect(lambda: self.logout_requested.emit())
        self.user_button.setMenu(menu)
        layout.addWidget(self.user_button)

        self.set_user("")
        self.restyle()

    def _tool(self, text: str, name: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setAccessibleName(name)
        button.setToolTip(name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.setMinimumSize(68, 38)
        return button

    def _request(self, key: str) -> None:
        # Keep the clicked button checked even when it is already the page.
        self.set_current(key)
        self.page_requested.emit(key)

    def button(self, key: str) -> QToolButton:
        return self._buttons[key]

    def set_current(self, key: str) -> None:
        current = rail_key(key)
        for name, button in self._buttons.items():
            button.setChecked(name == current)

    def set_next_step(self, key: str | None) -> None:
        marked = rail_key(key) if key else None
        for name, button in self._buttons.items():
            self._dots[name].setVisible(name == marked)
            button.setAccessibleDescription("next step" if name == marked else "")

    def set_user(self, name: str) -> None:
        name = str(name or "").strip()
        self.user_button.setText(name[:2].upper() or "?")
        self.user_button.setToolTip(name or "Account menu")
        # A single "&" would be read as a keyboard shortcut marker.
        self.name_action.setText(name.replace("&", "&&") or tr("Not signed in"))

    def restyle(self, theme: str | None = None) -> None:
        """Colours come from the application sheet; only the icons are redrawn."""
        for key, button in self._buttons.items():
            icon = button_icon(_ICONS[key], Color.TEXT_SECONDARY.name())
            checked = button_icon(_ICONS[key], Color.BRASS.name())
            icon.addPixmap(checked.pixmap(48, 48), QIcon.Mode.Normal, QIcon.State.On)
            button.setIcon(icon)
        self.notifications_button.setIcon(button_icon("bell", Color.TEXT_SECONDARY.name()))
