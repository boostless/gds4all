"""Live plots: one strip per signal over a shared time axis, as their units differ."""
import time
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ui import theme

WINDOW = 60.0  # seconds
LEFT, RIGHT, HEADER, TITLE, FOOTER = 64, 14, 34, 22, 20


class PlotStack(QWidget):
    def __init__(self, empty: str) -> None:
        super().__init__()
        self._empty = empty
        self._series: dict[int, tuple] = {}  # key: (node, deque of (time, value, text))
        self._hover: float | None = None
        self.setMouseTracking(True)
        self.setMinimumWidth(240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_nodes(self, nodes: list) -> None:
        self._series = {id(x): self._series.get(id(x), (x, deque())) for x in nodes}
        self.update()

    def clear(self) -> None:
        for _, points in self._series.values():
            points.clear()
        self.update()

    def add(self, when: float, readings: dict) -> None:
        for key, (_, points) in self._series.items():
            reading = readings.get(key)
            if reading is not None and reading.value is not None:
                points.append((when, reading.value, reading.text))
            while points and points[0][0] < when - WINDOW - 5:
                points.popleft()
        self.update()

    def mouseMoveEvent(self, event) -> None:
        self._hover = event.position().x()
        self.update()

    def leaveEvent(self, event) -> None:
        self._hover = None
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.SURFACE))
        if not self._series:
            painter.setPen(QColor(theme.INK_SECONDARY))
            painter.drawText(self.rect().adjusted(24, 24, -24, -24), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._empty)
            return
        latest = max((p[-1][0] for _, p in self._series.values() if p), default=time.time())
        height = (self.height() - FOOTER) / len(self._series)
        area = QRectF(LEFT, 0, max(self.width() - LEFT - RIGHT, 1), 0)
        hover_time = None
        if self._hover is not None and area.left() <= self._hover <= area.right():
            hover_time = latest - WINDOW * (area.right() - self._hover) / area.width()
        for i, (node, points) in enumerate(self._series.values()):
            strip = QRectF(area.left(), i * height + HEADER, area.width(), max(height - HEADER - 10, 10))
            self._draw_strip(painter, strip, node, points, latest, hover_time)
        painter.setPen(QColor(theme.INK_SECONDARY))
        for seconds in range(0, int(WINDOW) + 1, 15):
            x = area.right() - area.width() * seconds / WINDOW
            label = 'now' if not seconds else '-{} s'.format(seconds)
            align = Qt.AlignmentFlag.AlignRight if not seconds else Qt.AlignmentFlag.AlignHCenter
            box = QRectF(x - 60, self.height() - FOOTER, 60 + (RIGHT if not seconds else 60), FOOTER)
            painter.drawText(box, align | Qt.AlignmentFlag.AlignVCenter, label)

    def _draw_strip(self, painter, strip: QRectF, node, points, latest: float, hover_time) -> None:
        visible = [p for p in points if p[0] >= latest - WINDOW]
        shown = visible[-1] if visible else None
        if hover_time is not None and visible:
            shown = min(visible, key=lambda p: abs(p[0] - hover_time))

        title = node.name + (' ({})'.format(node.unit) if node.unit else '')
        value = shown[2] if shown else '–'
        painter.setPen(QColor(theme.INK))
        metrics = painter.fontMetrics()
        value_width = metrics.horizontalAdvance(value) + 8
        header = QRectF(8, strip.top() - HEADER, strip.right() - 8, TITLE)
        painter.drawText(header, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, value)
        painter.drawText(header, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         metrics.elidedText(title, Qt.TextElideMode.ElideRight, int(header.width() - value_width)))

        low, high = (min(p[1] for p in visible), max(p[1] for p in visible)) if visible else (0, 1)
        padding = (high - low) * 0.1 or max(abs(high) * 0.05, 0.5)
        low, high = low - padding, high + padding

        def y(v: float) -> float:
            return strip.bottom() - (v - low) / (high - low) * strip.height()

        for fraction in (0, 0.5, 1):
            v = low + (high - low) * fraction
            painter.setPen(QPen(QColor(theme.GRID if fraction else theme.AXIS), 1))
            painter.drawLine(QPointF(strip.left(), y(v)), QPointF(strip.right(), y(v)))
            painter.setPen(QColor(theme.INK_SECONDARY))
            painter.drawText(QRectF(0, y(v) - 8, LEFT - 8, 16),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, '{:.4g}'.format(v))
        if not visible:
            return

        def x(t: float) -> float:
            return strip.right() - (latest - t) / WINDOW * strip.width()

        painter.setPen(QPen(QColor(theme.SERIES), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.drawPolyline(QPolygonF([QPointF(x(p[0]), y(p[1])) for p in visible]))
        if hover_time is not None:
            painter.setPen(QPen(QColor(theme.AXIS), 1))
            painter.drawLine(QPointF(x(shown[0]), strip.top()), QPointF(x(shown[0]), strip.bottom()))
        painter.setPen(QPen(QColor(theme.SURFACE), 2))
        painter.setBrush(QColor(theme.SERIES))
        painter.drawEllipse(QPointF(x(shown[0]), y(shown[1])), 5, 5)
        painter.setBrush(Qt.BrushStyle.NoBrush)
