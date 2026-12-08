"""The link map: one identifier in the middle, its files and links around it."""
from __future__ import annotations

import html
import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QLabel, QPushButton, QWidget

from app.analysis.service import LinkMap, MapIdentifier
from app.ui.theme.tokens import Color

_WIDTH, _HEIGHT = 132, 34  # one point


class _Point(QPushButton):
    """A map point. ``item`` is what selecting it shows."""

    def __init__(self, text: str, tip: str, name: str, kind: str, item, parent: QWidget):
        super().__init__(parent)
        self.full_text = text
        self.item = item
        self.setObjectName(kind)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        # Evidence supplies these strings: tooltips read markup, buttons read "&".
        self.setToolTip(html.escape(tip))
        self.setAccessibleName(name)
        self.fit(_WIDTH)

    def fit(self, width: int) -> None:
        self.setFixedSize(width, _HEIGHT)
        shown = self.fontMetrics().elidedText(
            self.full_text, Qt.TextElideMode.ElideMiddle, width - 26
        )
        self.setText(shown.replace("&", "&&"))


class LinkMapWidget(QWidget):
    selected = Signal(object)  # MapIdentifier or MapFile
    more_requested = Signal(object)  # MapIdentifier for more files, None for more links

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(380, 300)
        self._points: list[_Point] = []  # centre first
        self._edges: list[tuple[_Point, Qt.PenStyle, str]] = []
        self._message = QLabel(self)
        self._message.setObjectName("Faint")
        self._message.setTextFormat(Qt.TextFormat.PlainText)
        self._message.setWordWrap(True)
        self._message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._message.hide()

    def nodes(self) -> list[QPushButton]:
        return list(self._points)

    def edges(self) -> list[tuple[QPushButton, Qt.PenStyle, str]]:
        """(outer point, line style, label) for every line from the centre."""
        return list(self._edges)

    def message(self) -> str:
        return self._message.text()

    def set_map(self, link_map: LinkMap | None, empty_message: str) -> None:
        for point in self._points:
            point.hide()
            point.deleteLater()
        self._points, self._edges = [], []
        self._message.setText("" if link_map else empty_message)
        self._message.setVisible(link_map is None)
        if link_map is not None:
            self._build(link_map)
            self._place()
        self.update()

    def _point(self, text, tip, name, kind, item, on_click) -> _Point:
        point = _Point(text, tip, name, kind, item, self)
        point.clicked.connect(on_click)
        point.show()
        self._points.append(point)
        return point

    def _identifier(self, node: MapIdentifier, name: str, kind: str) -> _Point:
        value = node.identifier.display
        return self._point(value, value, name, kind, node,
                           lambda _=False, n=node: self.selected.emit(n))

    def _build(self, link_map: LinkMap) -> None:
        centre = link_map.centre
        self._identifier(centre, f"Centre: {centre.identifier.display}", "MapCentre")
        for found in link_map.files:
            line = f"line {found.mention_line}" if found.mention_line else ""
            point = self._point(
                found.name, f"{found.name} ({line})" if line else found.name,
                f"File {found.name}", "MapFile", found,
                lambda _=False, f=found: self.selected.emit(f),
            )
            self._edges.append((point, Qt.PenStyle.SolidLine, line))
        if link_map.more_files:
            text = f"+{link_map.more_files} more files"
            point = self._point(
                text, "Show every file with this identifier",
                f"{link_map.more_files} more files", "MapMore", None,
                lambda _=False: self.more_requested.emit(centre),
            )
            self._edges.append((point, Qt.PenStyle.SolidLine, ""))
        for link in link_map.linked:
            confirmed = link.status == "confirmed"
            word = "confirmed link" if confirmed else "suggested link"
            point = self._identifier(
                link.node, f"{link.node.identifier.display}, {word}", "MapEntity"
            )
            style = Qt.PenStyle.SolidLine if confirmed else Qt.PenStyle.DashLine
            self._edges.append((point, style, ""))
        if link_map.more_linked:
            point = self._point(
                f"+{link_map.more_linked} more links", "Open the full map",
                f"{link_map.more_linked} more linked identifiers", "MapMore", None,
                lambda _=False: self.more_requested.emit(None),
            )
            self._edges.append((point, Qt.PenStyle.DashLine, ""))

    def _place(self) -> None:
        self._message.setGeometry(self.rect().adjusted(24, 24, -24, -24))
        if not self._points:
            return
        middle = QPointF(self.width() / 2, self.height() / 2)
        across = (self.width() - _WIDTH) / 2 - 4
        down = (self.height() - _HEIGHT) / 2 - 4
        for point in self._points:
            point.fit(_WIDTH)
        self._move(self._points[0], middle)
        ring = self._points[1:]
        for index, point in enumerate(ring):
            angle = -math.pi / 2 + 2 * math.pi * index / len(ring)
            self._move(point, QPointF(
                middle.x() + across * math.cos(angle), middle.y() + down * math.sin(angle)
            ))
        if self._overlaps():
            self._place_in_columns(middle)

    def _overlaps(self) -> bool:
        boxes = [point.geometry() for point in self._points]
        return any(a.intersects(b) for i, a in enumerate(boxes) for b in boxes[i + 1:])

    def _place_in_columns(self, middle: QPointF) -> None:
        """A full ring does not fit a small map: stack the points either side."""
        width = min(_WIDTH, (self.width() - 16) // 3)
        for point in self._points:
            point.fit(width)
        self._move(self._points[0], middle)
        ring = self._points[1:]
        half = math.ceil(len(ring) / 2)
        for side, column in ((width / 2 + 2, ring[:half]),
                             (self.width() - width / 2 - 2, ring[half:])):
            gap = self.height() / max(1, len(column))
            for row, point in enumerate(column):
                self._move(point, QPointF(side, gap * (row + 0.5)))

    @staticmethod
    def _move(point: QWidget, centre: QPointF) -> None:
        point.move(round(centre.x() - point.width() / 2), round(centre.y() - _HEIGHT / 2))

    def resizeEvent(self, event):  # noqa: N802
        self._place()
        super().resizeEvent(event)

    def paintEvent(self, _event):  # noqa: N802
        if not self._points:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        start = QPointF(self._points[0].geometry().center())
        for point, style, label in self._edges:
            end = QPointF(point.geometry().center())
            painter.setPen(QPen(Color.BORDER_DEFAULT, 1.5, style))
            painter.drawLine(start, end)
            if not label:
                continue
            middle = start + (end - start) * 0.55
            box = QRectF(painter.fontMetrics().boundingRect(label)).adjusted(-8, -3, 8, 3)
            box.moveCenter(middle)
            if any(box.intersects(QRectF(other.geometry())) for other in self._points):
                continue  # half hidden reads worse than the tooltip
            painter.setPen(QPen(Color.BORDER_DEFAULT, 1))
            painter.setBrush(Color.BG_SECONDARY)
            painter.drawRoundedRect(box, 9, 9)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(Color.TEXT_SECONDARY)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)
