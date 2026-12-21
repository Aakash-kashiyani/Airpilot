"""Top-center Skydive-style glowing blue orb + tiny live status/stop capsule."""

from __future__ import annotations

import math

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from airpilot.core.models import AgentState
from airpilot.platform.base import PlatformDriver


class CursorOrb(QWidget):
    """Minimal top-center Skydive widget: glowing blue orb + tiny status & '×' pill when active."""

    voice_toggled = Signal()
    stop_clicked = Signal()
    pause_clicked = Signal()
    expand_bar_requested = Signal()
    settings_requested = Signal()
    quit_requested = Signal()

    def __init__(self, driver: PlatformDriver, exclude_from_capture: bool = True) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.driver = driver
        self._exclude_from_capture = exclude_from_capture
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(360, 108)

        self._state: AgentState = AgentState.IDLE
        self._voice_active: bool = False
        self._level: float = 0.0
        self._phase: float = 0.0
        self._status_text: str = ""
        self._caption_text: str = ""
        self._drag_offset: QPoint | None = None
        self._drag_moved: bool = False
        self._stop_hit_rect: QRectF | None = None
        self._orb_hit_rect = QRectF(152, 4, 56, 56)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        self._caption_timer = QTimer(self)
        self._caption_timer.setSingleShot(True)
        self._caption_timer.timeout.connect(self._clear_caption)

        self._position_top_center()
        self.setToolTip("AirPilot • Click: voice • Ctrl+Shift+V: speak over media • Double-click: bar • Right-click: menu")

    def _position_top_center(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + 6
        self.move(x, y)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if self._exclude_from_capture:
            self.driver.exclude_window_from_capture(int(self.winId()), True)

    def set_capture_exclusion(self, enabled: bool) -> None:
        self._exclude_from_capture = enabled
        if self.isVisible():
            self.driver.exclude_window_from_capture(int(self.winId()), enabled)

    def set_state(self, state: AgentState, message: str = "") -> None:
        self._state = state
        if state in {AgentState.THINKING, AgentState.ACTING, AgentState.PAUSED, AgentState.AWAITING_CONFIRM}:
            self._status_text = (message or state.value)[:32]
        elif state == AgentState.IDLE:
            self._status_text = ""
        if message:
            self.setToolTip(f"AirPilot ({state.value}): {message}\nClick orb: voice • Double-click: bar • Right-click: menu")
        self.update()

    def show_caption(self, text: str, ttl_ms: int = 3400) -> None:
        cleaned = (text or "").strip()
        if not cleaned or cleaned.startswith("Goal: "):
            return
        self._caption_text = cleaned[:72]
        self._caption_timer.start(max(1200, ttl_ms))
        self.update()

    def _clear_caption(self) -> None:
        self._caption_text = ""
        self.update()

    def set_voice_active(self, active: bool) -> None:
        self._voice_active = active
        if not active:
            self._level = 0.0
        self.update()

    def set_voice_level(self, level: float) -> None:
        self._level = max(self._level * 0.6, min(1.0, level))
        self.update()

    def _tick(self) -> None:
        self._phase += 0.11
        self._level *= 0.85
        self.update()

    def _accent_color(self) -> QColor:
        if self._state == AgentState.ERROR:
            return QColor("#F87171")
        if self._state == AgentState.PAUSED:
            return QColor("#FBBF24")
        if self._state == AgentState.AWAITING_CONFIRM:
            return QColor("#F97316")
        if self._state in {AgentState.THINKING, AgentState.ACTING}:
            return QColor("#38BDF8")
        if self._voice_active:
            return QColor("#60A5FA") if self._level < 0.12 else QColor("#38BDF8")
        return QColor("#64748B")

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() / 2.0
        cy = 31.0
        accent = self._accent_color()

        # Slightly larger glowing Skydive orb aura
        pulse = 0.5 + 0.5 * math.sin(self._phase)
        halo_r = 22.0 + (self._level * 11.0 if self._voice_active else pulse * 3.5)
        grad = QRadialGradient(cx, cy, halo_r)
        c1 = QColor(accent)
        c1.setAlpha(int(155 + self._level * 95))
        c2 = QColor(accent)
        c2.setAlpha(0)
        grad.setColorAt(0.0, c1)
        grad.setColorAt(1.0, c2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(grad)
        p.drawEllipse(QRectF(cx - halo_r, cy - halo_r, halo_r * 2, halo_r * 2))

        # Inner luminous sphere (slightly larger)
        sphere_r = 15.5 + self._level * 2.8
        sgrad = QRadialGradient(cx - 4.0, cy - 4.5, sphere_r * 1.45)
        sgrad.setColorAt(0.0, QColor("#E0F2FE"))
        sgrad.setColorAt(0.45, accent)
        sgrad.setColorAt(1.0, QColor("#1D4ED8"))
        p.setBrush(sgrad)
        p.setPen(QPen(QColor(255, 255, 255, 200), 1.3))
        p.drawEllipse(QRectF(cx - sphere_r, cy - sphere_r, sphere_r * 2, sphere_r * 2))
        self._orb_hit_rect = QRectF(cx - 26, cy - 26, 52, 52)

        # Floating status + '×' stop pill or transient heard/reply toast beneath orb
        busy = self._state in {AgentState.THINKING, AgentState.ACTING, AgentState.PAUSED, AgentState.AWAITING_CONFIRM}
        label = (
            self._status_text
            if (busy and self._status_text)
            else (
                "Hearing..."
                if (self._voice_active and self._level >= 0.08)
                else self._caption_text
            )
        )
        self._stop_hit_rect = None
        if label:
            font = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
            p.setFont(font)
            fm = p.fontMetrics()
            tw = min(295, fm.horizontalAdvance(label))
            pill_w = tw + (34 if busy else 20)
            pill = QRectF(cx - pill_w / 2.0, 58.0, pill_w, 24.0)
            p.setBrush(QColor(15, 23, 42, 220))
            p.setPen(QPen(QColor(56, 189, 248, 130), 1.0))
            p.drawRoundedRect(pill, 11.0, 11.0)
            p.setPen(QColor("#F8FAFC"))
            text_rect = pill.adjusted(9, 0, -(22 if busy else 9), 0)
            elided = fm.elidedText(label, Qt.TextElideMode.ElideRight, int(text_rect.width()))
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
            if busy:
                stop_r = QRectF(pill.right() - 19, pill.top() + 3, 16, 16)
                self._stop_hit_rect = stop_r
                p.setBrush(QColor(248, 113, 113, 45))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(stop_r)
                p.setPen(QPen(QColor("#F8FAFC"), 1.3))
                p.drawLine(QPoint(int(stop_r.left() + 5), int(stop_r.top() + 5)), QPoint(int(stop_r.right() - 5), int(stop_r.bottom() - 5)))
                p.drawLine(QPoint(int(stop_r.right() - 5), int(stop_r.top() + 5)), QPoint(int(stop_r.left() + 5), int(stop_r.bottom() - 5)))

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            if self._stop_hit_rect is not None and self._stop_hit_rect.contains(pos):
                self.stop_clicked.emit()
                return
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._drag_moved = False

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._drag_moved = True

    def mouseReleaseEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton and not self._drag_moved:
            if self._stop_hit_rect is None or not self._stop_hit_rect.contains(event.position()):
                self.voice_toggled.emit()
        self._drag_offset = None

    def mouseDoubleClickEvent(self, _event) -> None:  # type: ignore[override]
        self.expand_bar_requested.emit()

    def contextMenuEvent(self, event) -> None:  # type: ignore[override]
        menu = QMenu(self)
        menu.addAction("Stop Task (Esc×2)", self.stop_clicked.emit)
        menu.addAction("Pause / Resume", self.pause_clicked.emit)
        menu.addAction("Toggle Voice", self.voice_toggled.emit)
        menu.addSeparator()
        menu.addAction("Show Command Bar (Ctrl+Space)", self.expand_bar_requested.emit)
        menu.addAction("Settings...", self.settings_requested.emit)
        menu.addSeparator()
        menu.addAction("Quit AirPilot", self.quit_requested.emit)
        menu.exec(event.globalPos())
