"""System tray / macOS menu bar icon for quick AirPilot access."""

from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu, QSystemTrayIcon


def create_app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#0B1120"))
    p.setPen(QColor("#38BDF8"))
    p.drawRoundedRect(4, 4, 56, 56, 16, 16)
    plane = QPolygonF([QPointF(16, 36), QPointF(48, 16), QPointF(38, 48), QPointF(30, 36)])
    p.setBrush(QColor("#38BDF8"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(plane)
    p.end()
    return QIcon(pix)


class AirPilotTray(QSystemTrayIcon):
    toggle_bar_requested = Signal()
    voice_requested = Signal()
    settings_requested = Signal()
    stop_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(create_app_icon(), parent)
        self.setToolTip("AirPilot — Desktop Copilot")
        menu = QMenu()
        a_show = QAction("Show / Hide Command Bar", self)
        a_show.triggered.connect(self.toggle_bar_requested.emit)
        a_voice = QAction("Toggle Live Voice", self)
        a_voice.triggered.connect(self.voice_requested.emit)
        a_settings = QAction("Control Center / Settings...", self)
        a_settings.triggered.connect(self.settings_requested.emit)
        a_stop = QAction("Emergency Stop", self)
        a_stop.triggered.connect(self.stop_requested.emit)
        a_quit = QAction("Quit AirPilot", self)
        a_quit.triggered.connect(self.quit_requested.emit)

        menu.addAction(a_show)
        menu.addAction(a_voice)
        menu.addAction(a_settings)
        menu.addSeparator()
        menu.addAction(a_stop)
        menu.addSeparator()
        menu.addAction(a_quit)
        self.setContextMenu(menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in {QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick}:
            self.toggle_bar_requested.emit()
