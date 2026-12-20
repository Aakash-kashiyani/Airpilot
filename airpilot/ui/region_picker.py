"""Drag-to-select screen region overlay."""

from __future__ import annotations

from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from airpilot.core.models import Rect


class RegionPicker(QWidget):
    """Lets the user drag a rectangle to scope AirPilot capture to one app/area."""

    region_selected = Signal(object)  # Rect | None

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._start: QPoint | None = None
        self._end: QPoint | None = None

    def begin(self) -> None:
        screens = QApplication.screens()
        if screens:
            geo = screens[0].geometry()
            for scr in screens[1:]:
                geo = geo.united(scr.geometry())
            self.setGeometry(geo)
        self._start = None
        self._end = None
        self.show()
        self.activateWindow()
        self.raise_()

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
            self.region_selected.emit(None)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.globalPosition().toPoint()
            self._end = self._start
            self.update()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._start is not None:
            self._end = event.globalPosition().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if self._start is not None and self._end is not None:
            dpr = max(1.0, self.devicePixelRatioF())
            r = QRect(self._start, self._end).normalized()
            self.hide()
            if r.width() >= 20 and r.height() >= 20:
                self.region_selected.emit(
                    Rect(
                        x=int(r.x() * dpr),
                        y=int(r.y() * dpr),
                        width=int(r.width() * dpr),
                        height=int(r.height() * dpr),
                    )
                )
            else:
                self.region_selected.emit(None)

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(11, 17, 32, 110))
        if self._start is not None and self._end is not None:
            origin = self.geometry().topLeft()
            local = QRect(self._start - origin, self._end - origin).normalized()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(local, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor("#38BDF8"), 2.0))
            painter.drawRect(local)
