"""The Board: what connects in a case, what to do next, and the case record."""
from __future__ import annotations

import html
import logging
from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from app.analysis.service import AnalysisService, LinkMap, MapFile, MapIdentifier
from app.artifacts.filters import TimeFilter
from app.audit.service import AuditService
from app.cases.service import CaseService
from app.ui.base import CaseContext, ElidedLabel, ResponsivePage, StateStackedWidget
from app.ui.case_loader import CaseLoader
from app.ui.link_map import LinkMapWidget
from app.ui.theme.tokens import Spacing
from app.util.time import format_local_date

logger = logging.getLogger(__name__)

_STACK_BELOW = 1100  # page width under which the right column moves below the map
_RECORD_ROWS = 6
_MORE_ROWS = 4
_UNBOUNDED = 16777215  # Qt's QWIDGETSIZE_MAX
_PARTS = (("evidence", "Evidence"), ("examine", "Examine"), ("index", "Index"),
          ("findings", "Findings"), ("report", "Report"))
_BUTTONS = {
    "evidence": "Open Evidence",
    "examination": "Open Examination",
    "artifacts": "Open Files",
    "entities": "Open Analysis",
    "findings": "Open Findings",
    "reports": "Open Reports",
}
_STAGES = {
    "evidence": "Evidence", "examination": "Examination",
    "artifacts": "Files and search", "analysis": "Analysis",
}
_KINDS = {"email": "email address", "ip_address": "IP address", "mac_address": "MAC address",
          "url": "URL", "phone": "phone number", "crypto_address": "wallet address",
          "device_id": "device ID", "hash": "digest"}
_STAGE_STATES = {"needs_attention": "needs attention", "in_progress": "in progress"}


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


def _when(value) -> str:
    return format_local_date(value, "%d %b %Y %H:%M") if value else "No date"


def _label(text: str = "", name: str = "") -> QLabel:
    """A wrapping label that never reads evidence text as markup."""
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    return label


def _button(text: str, on_click: Callable, primary: bool = False) -> QPushButton:
    button = QPushButton(text)
    button.setProperty("primary" if primary else "secondary", True)
    button.clicked.connect(lambda _=False: on_click())
    return button


def _panel() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("Panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(Spacing.MD, Spacing.MD, Spacing.MD, Spacing.MD)
    layout.setSpacing(Spacing.SM)
    return frame, layout


class BoardPage(ResponsivePage):
    """The case's landing page."""

    next_action_requested = Signal(str)
    show_identifier_requested = Signal(object)  # IdentifierFilter
    show_file_requested = Signal(int)
    ask_requested = Signal(str)
    add_to_finding_requested = Signal(object)  # IdentifierFilter
    open_full_map_requested = Signal()
    history_requested = Signal()
    pin_changed = Signal(object, str)  # first seen (or None) and its label

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent=parent)
        self.case_context: CaseContext | None = None
        self.case_service = None
        self.loader = CaseLoader(self)  # the case shell hands in its own
        self.time_field: Callable[[], str] = lambda: "created"
        self._time_filter: TimeFilter | None = None
        self._selected = None
        self._map: LinkMap | None = None
        self._map_case = 0
        self._stats: dict = {}
        self._empty_key = "evidence"
        self._step_key = "evidence"
        self.pin: tuple = (None, "")

    # ------------------------------------------------------------ layout

    def _setup_layout(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        self.scroll_area.setWidget(content)
        outer.addWidget(self.scroll_area)
        self._columns = QBoxLayout(QBoxLayout.Direction.LeftToRight, content)
        self._columns.setContentsMargins(Spacing.SM, Spacing.SM, Spacing.SM, Spacing.SM)
        self._columns.setSpacing(Spacing.MD)
        self._columns.addWidget(self._build_map_panel(), 3)
        self.side = QWidget()
        side = QVBoxLayout(self.side)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(Spacing.MD)
        side.addWidget(self._build_step_card())
        side.addWidget(self._build_inspector())
        side.addWidget(self._build_record(), 1)
        self._columns.addWidget(self.side, 2)

    def _build_map_panel(self) -> QWidget:
        self.map_panel, layout = _panel()
        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.addWidget(_label("What connects in this case", "Headline"))
        titles.addWidget(_label(
            "The most shared identifier and where it appears. Select any point to "
            "inspect it. A dashed line is a suggested link nobody has reviewed.", "Faint"))
        head.addLayout(titles, 1)
        self.full_map_button = _button("Open full map", self.open_full_map_requested.emit)
        head.addWidget(self.full_map_button, alignment=Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        legend = QHBoxLayout()
        legend.addWidget(_label("■ File", "FileTag"))
        legend.addWidget(_label("● Identifier", "EntityTag"))
        legend.addStretch(1)
        layout.addLayout(legend)

        self.map = LinkMapWidget()
        self.map.selected.connect(self._select)
        self.map.more_requested.connect(self._on_more)
        self.map_stack = StateStackedWidget()
        self.map_stack.addWidget(self.map)
        layout.addWidget(self.map_stack, 1)
        self.empty_button = _button("", lambda: self.next_action_requested.emit(self._empty_key))
        self.empty_button.hide()
        layout.addWidget(self.empty_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        return self.map_panel

    def _build_step_card(self) -> QWidget:
        card, layout = _panel()
        layout.addWidget(_label("Next step", "Faint"))
        self.step_title = _label("", "Headline")
        layout.addWidget(self.step_title)
        self.step_detail = _label()
        layout.addWidget(self.step_detail)
        self.step_button = _button(
            "Open", lambda: self.next_action_requested.emit(self._step_key), primary=True)
        layout.addWidget(self.step_button, alignment=Qt.AlignmentFlag.AlignLeft)
        bar = QHBoxLayout()
        bar.setSpacing(Spacing.XS)
        self.parts: list[tuple[QFrame, QLabel]] = []
        for _key, _name in _PARTS:
            column = QVBoxLayout()
            column.setSpacing(2)
            strip = QFrame()
            strip.setObjectName("StepPart")
            strip.setFixedHeight(4)
            column.addWidget(strip)
            text = QLabel()
            text.setObjectName("Faint")
            column.addWidget(text)
            bar.addLayout(column, 1)
            self.parts.append((strip, text))
        layout.addLayout(bar)
        self.stage_list = _label()
        self.stage_list.hide()
        layout.addWidget(self.stage_list)
        self.more_box = QWidget()
        more = QVBoxLayout(self.more_box)
        more.setContentsMargins(0, 0, 0, 0)
        more.setSpacing(Spacing.XS)
        more.addWidget(_label("Also to do", "Faint"))
        self.more_buttons: list[QPushButton] = []
        self._more_pool: list[QPushButton] = []
        for _ in range(_MORE_ROWS):
            button = QPushButton()
            button.setProperty("secondary", True)
            button.hide()
            button.clicked.connect(
                lambda _=False, b=button: self.next_action_requested.emit(b.property("key")))
            more.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
            self._more_pool.append(button)
        self.more_box.hide()
        layout.addWidget(self.more_box)
        return card

    def _build_inspector(self) -> QWidget:
        self.inspector, layout = _panel()
        self.inspector_kind = _label("", "Faint")
        layout.addWidget(self.inspector_kind)
        self.inspector_value = ElidedLabel()
        self.inspector_value.setObjectName("Headline")
        layout.addWidget(self.inspector_value)
        self.inspector_facts = _label()
        self.inspector_facts.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.inspector_facts.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.inspector_facts)
        # One unbroken line, so a copied digest is the digest.
        self.digest = QLabel()
        self.digest.setObjectName("Mono")
        self.digest.setTextFormat(Qt.TextFormat.PlainText)
        self.digest.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.digest.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        layout.addWidget(self.digest)
        self.show_button = _button("", self._show_files, primary=True)
        self.ask_button = _button("Ask AI about it", self._ask)
        self.add_button = _button("Add to finding", self._add)
        self.open_button = _button("Open in Files", self._open_file, primary=True)
        # The main action has its own row, so a narrow column never runs out of width.
        layout.addWidget(self.show_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.open_button, alignment=Qt.AlignmentFlag.AlignLeft)
        actions = QHBoxLayout()
        actions.addWidget(self.ask_button)
        actions.addWidget(self.add_button)
        actions.addStretch(1)
        layout.addLayout(actions)
        self.inspector.hide()
        return self.inspector

    def _build_record(self) -> QWidget:
        panel, layout = _panel()
        layout.addWidget(_label("Case record", "Headline"))
        self.record = QListWidget()
        self.record.setAccessibleName("Latest audit and custody entries")
        self.record.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.record.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.record.setMinimumHeight(110)
        self.record.itemClicked.connect(lambda _item: self.history_requested.emit())
        self.record.itemActivated.connect(lambda _item: self.history_requested.emit())
        layout.addWidget(self.record, 1)
        self.record_note = _label("", "Faint")
        layout.addWidget(self.record_note)
        self.history_note = _label("", "Faint")
        self.history_note.hide()
        layout.addWidget(self.history_note)
        return panel

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        direction = (
            QBoxLayout.Direction.TopToBottom if event.size().width() < _STACK_BELOW
            else QBoxLayout.Direction.LeftToRight
        )
        self._columns.setDirection(direction)
        # Beside the map the right column may be taller than the window; the map
        # must not stretch past the window, or its centre ends up below the fold.
        beside = direction == QBoxLayout.Direction.LeftToRight
        room = self.scroll_area.viewport().height() - 2 * Spacing.SM
        # A top-aligned widget is held to its size hint, so pin the height: as tall
        # as the column beside it, but never taller than the window.
        target = max(self.map_panel.minimumSizeHint().height(),
                     min(room, self.side.sizeHint().height()))
        self.map_panel.setMinimumHeight(target if beside else 0)
        self.map_panel.setMaximumHeight(target if beside else _UNBOUNDED)
        self._columns.setAlignment(
            self.map_panel, Qt.AlignmentFlag.AlignTop if beside else Qt.AlignmentFlag(0))

    # ------------------------------------------------------------ what it is given

    def set_case_service(self, service) -> None:
        self.case_service = service
        self.refresh()

    def set_case_context(self, context: CaseContext) -> None:
        changed = getattr(self.case_context, "case_id", None) != getattr(context, "case_id", None)
        self.case_context = context
        if changed:
            self._time_filter = None
            # Nothing of the last case stays on the card while this one is read.
            self._stats = {}
            self.set_step({"part": "", "key": "evidence", "title": "Reading the case",
                           "detail": ""})
            self.step_button.hide()
            self.set_stages({})
            self.set_more([])
            self.set_history({})
        self.refresh()

    def set_time_filter(self, time_filter: TimeFilter | None) -> None:
        """The range narrows the map and inspector; the card and record stay whole."""
        if time_filter != self._time_filter:
            self._time_filter = time_filter
            self.load_map()

    def on_page_shown(self) -> None:
        self.refresh()

    def shutdown(self) -> None:
        self.loader.shutdown()

    # ------------------------------------------------------------ card and record

    def refresh(self) -> None:
        case_id = getattr(self.case_context, "case_id", 0)
        if self.case_service is None or not case_id:
            return
        self.case_service.session.expire_all()
        self._load_record(case_id)
        self.load_map()
        # Counting every file's text takes long enough to freeze a large case.
        self.loader.load(
            "overview",
            lambda session: CaseService(session).get_case_overview(case_id),
            self._on_overview,
            self._on_overview_error,
        )

    def _on_overview(self, overview: dict) -> None:
        self._stats = overview["stats"]
        self.set_step(overview["next_action"])
        self.set_more(overview.get("more_actions", []))
        self.set_stages(overview["workflow"])
        self.set_history(overview["stats"])
        # An empty map that arrived first chose its words without these counts.
        if self._map is None and self.map_stack.currentIndex() == StateStackedWidget.STATE_CONTENT:
            self._on_map(None)

    def _on_overview_error(self, message: str) -> None:
        self.set_step({"part": "", "key": "evidence", "title": "Next step unavailable",
                       "detail": message})
        self.step_button.hide()
        self.set_stages({})
        self._stats = {}
        if self._map is None and self.map_stack.currentIndex() == StateStackedWidget.STATE_CONTENT:
            self._on_map(None)

    def set_step(self, step: dict) -> None:
        self._step_key = step.get("key", "evidence")
        self.step_title.setText(step.get("title", ""))
        self.step_detail.setText(step.get("detail", ""))
        self.step_button.setText(_BUTTONS.get(self._step_key, "Open"))
        self.step_button.show()
        keys = [key for key, _ in _PARTS]
        part = step.get("part", "")
        current = len(keys) if part == "done" else keys.index(part) if part in keys else -1
        for index, ((strip, label), (_, name)) in enumerate(
            zip(self.parts, _PARTS, strict=True)
        ):
            state = "done" if index < current else "now" if index == current else "later"
            strip.setProperty("state", state)
            strip.style().unpolish(strip)
            strip.style().polish(strip)
            label.setText(f"{name}\n{state.title()}")

    def set_more(self, actions: list[dict]) -> None:
        """Other work that can be done now, besides the main step."""
        self.more_buttons = []
        for button, item in zip(self._more_pool, actions[:_MORE_ROWS], strict=False):
            button.setText(item["title"])
            button.setToolTip(item.get("detail", ""))
            button.setProperty("key", item["key"])
            button.show()
            self.more_buttons.append(button)
        for button in self._more_pool[len(self.more_buttons):]:
            button.hide()
        self.more_box.setVisible(bool(self.more_buttons))

    def set_stages(self, workflow: dict) -> None:
        """List the stages that are running or have a problem."""
        lines = [
            f"{_STAGES.get(key, key)} {_STAGE_STATES[state['status']]}: {state.get('detail', '')}"
            for key, state in workflow.items()
            if state.get("status") in _STAGE_STATES
        ]
        self.stage_list.setText("\n".join(lines))
        self.stage_list.setVisible(bool(lines))

    def set_history(self, stats: dict) -> None:
        removed = int(stats.get("removed_artifacts", 0) or 0)
        reports = int(stats.get("reports", 0) or 0)
        history = []
        if removed:
            history.append(f"{removed} retained artifact(s) from removed evidence")
        if reports:
            history.append(f"{reports} completed report(s) in case history")
        self.history_note.setText(
            "Historical records: " + " · ".join(history) + "." if history else "")
        self.history_note.setVisible(bool(history))

    def _load_record(self, case_id: int) -> None:
        self.record.clear()
        try:
            audit = AuditService(self.case_service.session)
            entries = [
                (event.performed_at, f"{event.evidence.evidence_id}: {event.description}")
                for event in audit.get_case_custody_events(case_id, _RECORD_ROWS)
            ]
            # Custody events are mirrored into the audit log; show each once.
            entries += [
                (event.timestamp, f"{event.action} ({event.result})")
                for event in audit.get_case_audit_events(case_id, _RECORD_ROWS * 3)
                if event.event_type != "custody"
            ]
        except Exception as exc:  # noqa: BLE001 - said in place of the list
            logger.warning("Could not read the case record", exc_info=True)
            self.record_note.setText(f"The case record could not be read: {exc}")
            return
        entries.sort(key=lambda entry: entry[0].replace(tzinfo=None), reverse=True)
        for when, text in entries[:_RECORD_ROWS]:
            self.record.addItem(f"{format_local_date(when, '%d %b %H:%M')}  {text}")
            self.record.item(self.record.count() - 1).setToolTip(html.escape(text))
        self.record_note.setText(
            "Select an entry to open History." if entries
            else "Nothing has been recorded for this case yet.")

    # ------------------------------------------------------------ the map

    def load_map(self) -> None:
        case_id = getattr(self.case_context, "case_id", 0)
        if not case_id:
            return
        time_filter, field = self._time_filter, self.time_field()
        if self._map is None or self._map_case != case_id:
            self._show_map(None, "")
            self.map_stack.set_state(StateStackedWidget.STATE_LOADING, "Reading the links")
            self.empty_button.hide()
        self._map_case = case_id
        self.loader.load(
            "map",
            lambda session: AnalysisService(session).link_map(case_id, field, time_filter),
            self._on_map,
            self._on_map_error,
        )

    def _on_map(self, link_map: LinkMap | None) -> None:
        message, key, button = "", "", ""
        if link_map is None:
            if self._time_filter is not None:
                message = "No identifiers in files in this time range."
            elif not self._stats:  # counts unknown: do not guess what is missing
                message = "No identifiers to map."
            elif not self._stats.get("evidence"):
                message = "Add evidence to start the map."
                key, button = "evidence", "Add evidence"
            elif not self._stats.get("examinations"):
                message = "Run an examination to find identifiers."
                key, button = "examination", "Open Examination"
            else:
                message = "No identifiers yet: wait for analysis or start it."
                key, button = "entities", "Open Analysis"
        self.map_stack.set_state(StateStackedWidget.STATE_CONTENT)
        self._show_map(link_map, message)
        self._empty_key = key
        self.empty_button.setText(button)
        self.empty_button.setVisible(bool(key))

    def _on_map_error(self, message: str) -> None:
        self._show_map(None, "")
        self.empty_button.hide()
        self.map_stack.set_state(
            StateStackedWidget.STATE_ERROR, f"The link map could not be read: {message}",
            self.load_map)

    def _show_map(self, link_map: LinkMap | None, message: str) -> None:
        keep = self._selected
        self._map = link_map
        self.map.set_map(link_map, message)
        # Keep what was being inspected if it is still on the map.
        items = [point.item for point in self.map.nodes() if point.item is not None]
        same = [item for item in items if _same(item, keep)]
        self._select((same or items or [None])[0])

    # ------------------------------------------------------------ the inspector

    def _select(self, item) -> None:
        self._selected = item
        identifier = isinstance(item, MapIdentifier)
        for button in (self.show_button, self.ask_button, self.add_button):
            button.setVisible(identifier)
        self.open_button.setVisible(isinstance(item, MapFile))
        self.inspector.setVisible(item is not None)
        self.pin = (None, "")
        self.digest.setVisible(isinstance(item, MapFile))
        if identifier:
            kind = item.identifier.entity_type.value
            kind = _KINDS.get(kind, kind.replace("_", " "))
            self.inspector_kind.setText(f"Selected: {kind}")
            self.inspect_text(item.identifier.display)
            self.inspector_facts.setText(
                f"Appears in {_files(item.file_count)}\n"
                f"First seen {_when(item.first_seen)}\n"
                f"Last seen {_when(item.last_seen)}")
            self.show_button.setText(
                "Show the file" if item.file_count == 1
                else f"Show the {item.file_count} files")
            if item.first_seen:
                self.pin = (item.first_seen, f"{item.identifier.display[:40]} first seen")
        elif item is not None:
            self.inspector_kind.setText("Selected: file")
            self.inspect_text(item.name)
            facts = [f"{self.time_field().title()} {_when(item.time)}"]
            if item.mention_line:
                facts.append(f"First mention, line {item.mention_line}")
            facts.append("SHA-256")
            self.inspector_facts.setText("\n".join(facts))
            digest = item.sha256 or "not recorded"
            self.digest.setText(digest)
            self.digest.setToolTip(html.escape(digest))
        self.pin_changed.emit(*self.pin)

    def inspect_text(self, value: str) -> None:
        self.inspector_value.setText(value)
        self.inspector_value.setToolTip(html.escape(value))

    def _on_more(self, node) -> None:
        if node is None:
            self.open_full_map_requested.emit()
        else:
            self.show_identifier_requested.emit(node.identifier)

    def _show_files(self) -> None:
        self.show_identifier_requested.emit(self._selected.identifier)

    def _ask(self) -> None:
        # The value comes from evidence: one line, and only filled in, never sent.
        value = " ".join(self._selected.identifier.display.split())
        self.ask_requested.emit(f"What do the files say about {value}?")

    def _add(self) -> None:
        self.add_to_finding_requested.emit(self._selected.identifier)

    def _open_file(self) -> None:
        self.show_file_requested.emit(self._selected.db_id)


def _same(item, other) -> bool:
    if isinstance(item, MapIdentifier) and isinstance(other, MapIdentifier):
        return item.identifier == other.identifier
    return isinstance(item, MapFile) and isinstance(other, MapFile) and item.db_id == other.db_id
