"""The strip of file times under every case page. Drag it to choose a range."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.artifacts.filters import TimeFilter
from app.artifacts.timeline_bins import build_bins
from app.ui.base import ElidedLabel
from app.ui.theme.tokens import Color, Spacing
from app.util.time import to_local

_BAR_ROOM = 8  # pixels each bar may take
_AXIS = 14


def _files(count: int) -> str:
    return f"{count} file{'' if count == 1 else 's'}"


def _stamp(value: datetime, other: datetime) -> str:
    year = "" if value.year == other.year else f" {value.year}"
    return f"{value.day} {value:%b}{year} {value:%H:%M}"


class _Chart(QWidget):
    """The bars. It holds the cursor; the spine holds what they mean."""

    def __init__(self, spine: TimeSpine):
        super().__init__(spine)
        self.spine = spine
        self.cursor_bin = 0
        self.anchor_bin = 0
        self._dragging = False
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(48)
        self.setAccessibleName("Time spine")
        self.setToolTip("Drag to choose a time range. Arrows move, Shift+arrows extend.")

    def bin_rect(self, index: int) -> QRectF:
        step = self.width() / max(1, len(self.spine.bins()))
        return QRectF(index * step, 0, step, self.height() - _AXIS)

    def _bin_at(self, x: float) -> int:
        count = len(self.spine.bins())
        return max(0, min(count - 1, int(x * count / max(1, self.width()))))

    def resizeEvent(self, event):  # noqa: N802
        self.spine.rebin()
        super().resizeEvent(event)

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.spine.bins():
            self._dragging = True
            self.anchor_bin = self.cursor_bin = self._bin_at(event.position().x())
            self.update()

    def mouseMoveEvent(self, event):  # noqa: N802
        if self._dragging:
            self.cursor_bin = self._bin_at(event.position().x())
            self.update()

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._dragging:
            self._dragging = False
            self.cursor_bin = self._bin_at(event.position().x())
            self.spine.choose_bins(self.anchor_bin, self.cursor_bin)

    def keyPressEvent(self, event):  # noqa: N802
        key = event.key()
        count = len(self.spine.bins())
        if key == Qt.Key.Key_Escape:
            self.spine.clear_range()
        elif not count:
            super().keyPressEvent(event)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            step = 1 if key == Qt.Key.Key_Right else -1
            self.cursor_bin = max(0, min(count - 1, self.cursor_bin + step))
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.spine.choose_bins(self.anchor_bin, self.cursor_bin)
            else:
                self.anchor_bin = self.cursor_bin
            self.update()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.spine.choose_bins(self.cursor_bin, self.cursor_bin)
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):  # noqa: N802
        bins = self.spine.bins()
        if not bins:
            return
        painter = QPainter(self)
        base = self.height() - _AXIS
        peak = max(count for _, _, count in bins)
        chosen = self.spine.chosen_bins()
        if self._dragging:
            low, high = sorted((self.anchor_bin, self.cursor_bin))
            chosen = range(low, high + 1)
        if chosen:
            box = self.bin_rect(chosen[0]).united(self.bin_rect(chosen[-1]))
            painter.fillRect(box, Color.BG_TERTIARY)
            painter.setPen(QPen(Color.BRASS, 1))
            painter.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
        marked = self.spine.marked_bins()
        for index, (_, _, count) in enumerate(bins):
            slot = self.bin_rect(index)
            width = max(1.0, slot.width() - 2)
            height = max(2.0, (base - 8) * count / peak) if count else 1.0
            color = Color.BRASS if index in chosen else Color.TEXT_MUTED
            if not count:
                color = Color.BORDER_DEFAULT
            painter.fillRect(QRectF(slot.x() + 1, base - height, width, height), color)
            if index in marked:
                painter.fillRect(QRectF(slot.center().x() - 3, 0, 6, 6), Color.BRASS)
        pin, label = self.spine.pin() or (None, "")
        for index, (start, end, _) in enumerate(bins):
            if pin is not None and start <= pin < end:
                x = self.bin_rect(index).center().x()
                painter.setPen(QPen(Color.ENTITY, 2))
                painter.drawLine(int(x), 0, int(x), base)
                room = self.width() - x - 8
                # Near the right edge the label goes to the left of its line.
                left = room < 160
                box = QRectF(0 if left else x + 6, 0, x - 6 if left else room, 14)
                side = Qt.AlignmentFlag.AlignRight if left else Qt.AlignmentFlag.AlignLeft
                text = painter.fontMetrics().elidedText(
                    label, Qt.TextElideMode.ElideMiddle, int(box.width()))
                # A bar can fill the whole height, so the words get their own ground.
                ground = painter.boundingRect(box, side, text).adjusted(-3, 0, 3, 0)
                painter.fillRect(ground, Color.BG_SECONDARY)
                painter.drawText(box, side, text)
        if self.hasFocus():
            painter.setPen(QPen(Color.TEXT_PRIMARY, 1, Qt.PenStyle.DotLine))
            painter.drawRect(self.bin_rect(self.cursor_bin).adjusted(0.5, 0.5, -0.5, -0.5))
        painter.setPen(Color.TEXT_MUTED)
        first, last = bins[0][0], bins[-1][1]
        axis = QRectF(0, base, self.width(), _AXIS)
        painter.drawText(axis, Qt.AlignmentFlag.AlignLeft, f"{first.day} {first:%b %Y %H:%M}")
        painter.drawText(axis, Qt.AlignmentFlag.AlignRight, f"{last.day} {last:%b %Y %H:%M}")


class TimeSpine(QWidget):
    range_changed = Signal(object)  # TimeFilter | None, only for what the user does here
    undated_requested = Signal()
    show_files_requested = Signal()
    field_changed = Signal()  # now showing the other of created and modified

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("TimeSpine")
        self._rows: list = []
        self._times: dict[str, list[tuple[int, datetime]]] = {"created": [], "modified": []}
        self._bins: list[tuple[datetime, datetime, int]] = []
        self._filter: TimeFilter | None = None
        self._marks: set[int] = set()
        self._pin: tuple[datetime, str] | None = None
        self._filtering = False
        self._field_chosen = False
        self._retry: Callable | None = None
        self._status = ""  # loading or error text, which replaces the bars

        layout = QVBoxLayout(self)
        layout.setContentsMargins(Spacing.MD, Spacing.XS, Spacing.MD, Spacing.XS)
        layout.setSpacing(2)
        rule = QFrame()
        rule.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(rule)

        head = QHBoxLayout()
        head.setSpacing(Spacing.SM)
        title = QLabel("Time spine")
        title.setToolTip("File timestamps in local time")
        head.addWidget(title)
        self.field_box = QComboBox()
        self.field_box.addItem("Created", "created")
        self.field_box.addItem("Modified", "modified")
        self.field_box.setAccessibleName("Time shown")
        self.field_box.currentIndexChanged.connect(self._on_field)
        head.addWidget(self.field_box)
        self.undated_chip = QPushButton()
        self.undated_chip.setToolTip("List the files that have no date")
        self.undated_chip.clicked.connect(self.undated_requested.emit)
        head.addWidget(self.undated_chip)
        # Takes the spare room and elides, so a long range cannot widen the window.
        self.readout = ElidedLabel()
        self.readout.setObjectName("Faint")
        self.readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self.readout, 1)
        self.show_button = QPushButton("Show these files")
        self.show_button.clicked.connect(self.show_files_requested.emit)
        head.addWidget(self.show_button)
        self.all_button = QPushButton()
        self.all_button.clicked.connect(self.clear_range)
        head.addWidget(self.all_button)
        self.retry_button = QPushButton("Retry")
        self.retry_button.clicked.connect(lambda: self._retry() if self._retry else None)
        head.addWidget(self.retry_button)
        layout.addLayout(head)

        self.chart = _Chart(self)
        layout.addWidget(self.chart)
        self.message = QLabel()
        self.message.setObjectName("Faint")
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self._refresh()

    # ------------------------------------------------------------ what it is given

    def set_rows(self, rows: list) -> None:
        """Rows of (file id, created, modified) as the database holds them."""
        self._rows = list(rows)
        self._status, self._retry = "", None
        for column, field in ((1, "created"), (2, "modified")):
            self._times[field] = [
                (row[0], to_local(row[column])) for row in self._rows if row[column] is not None
            ]
        shown = self.field()
        if self._filter is None and not self._field_chosen:
            self._show_field("created" if self._times["created"] or not self._times["modified"]
                             else "modified")
        self.rebin()
        if self.field() != shown:
            self.field_changed.emit()

    def set_marks(self, db_ids: set[int]) -> None:
        self._marks = set(db_ids)
        self.chart.update()

    def set_pin(self, when: datetime | None, label: str) -> None:
        """Point at one moment, given as the database holds it."""
        self._pin = None if when is None else (to_local(when), label)
        self.chart.update()

    def pin(self) -> tuple[datetime, str] | None:
        return self._pin

    def marks(self) -> set[int]:
        return set(self._marks)

    def set_filter(self, time_filter: TimeFilter | None) -> None:
        """Show a range chosen elsewhere, without announcing it back."""
        self._filter = time_filter
        if time_filter is not None and time_filter.field != self.field():
            self._show_field(time_filter.field)
            self.rebin()
        else:
            self._refresh()

    def time_filter(self) -> TimeFilter | None:
        return self._filter

    def set_filtering(self, filtering: bool) -> None:
        """Whether the page above is narrowed by the range, or only marked."""
        self._filtering = filtering
        self._refresh()

    def set_loading(self) -> None:
        self._field_chosen = False
        self._rows, self._marks = [], set()
        self._times = {"created": [], "modified": []}
        self._status, self._retry = "Loading file times", None
        self.rebin()

    def set_error(self, message: str, retry: Callable) -> None:
        self._rows = []
        self._times = {"created": [], "modified": []}
        self._status, self._retry = f"Could not load file times: {message}", retry
        self.rebin()

    # ------------------------------------------------------------ what it shows

    def field(self) -> str:
        return self.field_box.currentData()

    def bins(self) -> list[tuple[datetime, datetime, int]]:
        return self._bins

    def rebin(self) -> None:
        self._bins = build_bins(
            [value for _, value in self._times[self.field()]],
            max(1, self.chart.width() // _BAR_ROOM),
        )
        last = max(0, len(self._bins) - 1)
        self.chart.cursor_bin = min(self.chart.cursor_bin, last)
        self.chart.anchor_bin = min(self.chart.anchor_bin, last)
        self._refresh()

    def chosen_bins(self) -> range:
        chosen = self._filter
        if chosen is None or chosen.undated:
            return range(0)
        inside = [
            index for index, (start, end, _) in enumerate(self._bins)
            if (chosen.start is None or end > chosen.start)
            and (chosen.end is None or start <= chosen.end)
        ]
        return range(inside[0], inside[-1] + 1) if inside else range(0)

    def marked_bins(self) -> set[int]:
        times = [value for key, value in self._times[self.field()] if key in self._marks]
        return {
            index for index, (start, end, _) in enumerate(self._bins)
            if any(start <= value < end for value in times)
        }

    def choose_bins(self, first: int, last: int) -> None:
        low, high = sorted((first, last))
        self._choose(TimeFilter(
            self.field(), self._bins[low][0], self._bins[high][1] - timedelta(seconds=1)
        ))

    def clear_range(self) -> None:
        if self._filter is not None:
            self._choose(None)

    def _choose(self, time_filter: TimeFilter | None) -> None:
        self._filter = time_filter
        self._refresh()
        self.range_changed.emit(time_filter)

    def _show_field(self, field: str) -> None:
        self.field_box.blockSignals(True)
        self.field_box.setCurrentIndex(self.field_box.findData(field))
        self.field_box.blockSignals(False)

    def _on_field(self) -> None:
        self._field_chosen = True
        chosen = self._filter
        if chosen is not None:
            self._filter = replace(chosen, field=self.field())
        self.rebin()
        if chosen is not None:
            self.range_changed.emit(self._filter)
        self.field_changed.emit()

    def _in_range(self) -> int:
        chosen = self._filter
        times = self._times[self.field()]
        if chosen.undated:
            return len(self._rows) - len(times)
        return sum(
            1 for _, value in times
            # Inclusive to the second, as the Files query is.
            if (chosen.start is None or value >= chosen.start)
            and (chosen.end is None or value.replace(microsecond=0) <= chosen.end)
        )

    def _refresh(self) -> None:
        times = self._times[self.field()]
        total, undated = len(self._rows), len(self._rows) - len(times)
        chosen = self._filter
        name = self.field_box.currentText()

        line = self._status
        if not line:
            if not total:
                line = "No files yet."
            elif not (self._times["created"] or self._times["modified"]):
                line = "No file in this case has a created or modified date."
            elif not times:
                line = f"No file has a {self.field()} date."
        self.message.setText(line)
        self.message.setVisible(bool(line))
        self.chart.setVisible(not line)
        self.chart.update()

        hidden = ", hidden" if chosen is not None and not chosen.undated else ""
        verb = "has" if undated == 1 else "have"
        self.undated_chip.setText(f"{_files(undated)} {verb} no date{hidden}")
        self.undated_chip.setVisible(undated > 0)

        if self._status:
            text = ""
        elif chosen is None:
            text = f"{name} time, local"
        elif chosen.undated:
            text = f"{_files(self._in_range())} with no {self.field()} date"
        else:
            start = chosen.start or chosen.end
            end = chosen.end or chosen.start
            span = f"{_stamp(start, end)} to {_stamp(end, start)}" if start else ""
            text = f"{name} {span}, {_files(self._in_range())}"
        self.readout.setText(text)
        self.readout.setToolTip(text)

        # With nothing dated the strip is just its one line.
        dated = bool(self._times["created"] or self._times["modified"])
        self.field_box.setVisible(dated)
        self.readout.setVisible(dated)
        self.retry_button.setVisible(self._retry is not None)
        self.show_button.setVisible(chosen is not None and not self._filtering)
        self.all_button.setText(f"All {_files(total)}")
        self.all_button.setVisible(chosen is not None or total > 0)
        self.all_button.setEnabled(chosen is not None)
