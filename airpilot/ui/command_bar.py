"""Sleek floating Skydive-style command bar with live voice meter, mode/scope pills, and live captions."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from airpilot.core.models import AgentState, CaptureScope, ControlMode
from airpilot.platform.base import PlatformDriver


class VoiceMeter(QWidget):
    """Compact animated audio level indicator bars."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(26, 20)
        self._level = 0.0
        self._active = False

    def set_level(self, level: float, active: bool = True) -> None:
        self._level = max(0.0, min(1.0, level))
        self._active = active
        self.update()

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        heights = [0.45, 0.85, 1.0, 0.7]
        for i, factor in enumerate(heights):
            val = self._level * factor if self._active else 0.14
            h = max(3, int(round(val * (self.height() - 4))))
            x = 2 + i * 6
            y = (self.height() - h) // 2
            color = QColor("#A78BFA" if self._active else "#475569")
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(x, y, 4, h, 2, 2)


class CommandBar(QWidget):
    """Draggable translucent command bar that stays on top and stays hidden from AI vision."""

    goal_submitted = Signal(str)
    voice_toggled = Signal()
    mode_cycled = Signal()
    scope_cycled = Signal()
    pause_clicked = Signal()
    stop_clicked = Signal()
    settings_clicked = Signal()
    provider_clicked = Signal()

    def __init__(self, driver: PlatformDriver, exclude_from_capture: bool = True) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool,
        )
        self.driver = driver
        self._exclude_from_capture = exclude_from_capture
        self._drag_offset: QPoint | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)

        self._shell = QFrame()
        self._shell.setObjectName("shell")
        self._shell.setStyleSheet(
            """
            QFrame#shell {
                background-color: rgba(11, 17, 32, 238);
                border: 1px solid rgba(56, 189, 248, 120);
                border-radius: 18px;
            }
            QLineEdit {
                background-color: rgba(30, 41, 59, 170);
                border: 1px solid #334155;
                border-radius: 12px;
                color: #F8FAFC;
                padding: 7px 12px;
                font-size: 13px;
            }
            QLineEdit:focus { border: 1px solid #38BDF8; }
            QPushButton {
                background-color: rgba(30, 41, 59, 190);
                color: #E2E8F0;
                border: 1px solid #334155;
                border-radius: 10px;
                padding: 5px 10px;
                font-size: 12px;
                font-weight: 500;
            }
            QPushButton:hover { border-color: #38BDF8; color: #FFFFFF; }
            QPushButton#micActive {
                background-color: rgba(124, 58, 237, 220);
                border-color: #C4B5FD;
                color: #FFFFFF;
            }
            QPushButton#sendBtn {
                background-color: #0284C7;
                border-color: #38BDF8;
                color: #FFFFFF;
                font-weight: 600;
            }
            QPushButton#stopBtn {
                background-color: rgba(153, 27, 27, 220);
                border-color: #F87171;
                color: #FEE2E2;
                font-weight: 600;
            }
            """
        )
        shell_layout = QVBoxLayout(self._shell)
        shell_layout.setContentsMargins(12, 10, 12, 9)
        shell_layout.setSpacing(7)

        # Row 1: Status dot + input + Send + Voice + Meter
        row1 = QHBoxLayout()
        row1.setSpacing(8)

        self._dot = QLabel("●")
        self._dot.setStyleSheet("color: #34D399; font-size: 14px;")
        self._dot.setToolTip("AirPilot status")
        row1.addWidget(self._dot)

        self._input = QLineEdit()
        self._input.setPlaceholderText("Speak or type anything...  (Ctrl+Space toggle • Esc×2 or move mouse to stop)")
        self._input.setMinimumWidth(390)
        self._input.returnPressed.connect(self._submit)
        row1.addWidget(self._input, 1)

        self._btn_send = QPushButton("Run")
        self._btn_send.setObjectName("sendBtn")
        self._btn_send.clicked.connect(self._submit)
        row1.addWidget(self._btn_send)

        self._btn_mic = QPushButton("Voice")
        self._btn_mic.setToolTip("Toggle real-time live voice + screen stream")
        self._btn_mic.clicked.connect(self.voice_toggled.emit)
        row1.addWidget(self._btn_mic)

        self._meter = VoiceMeter()
        row1.addWidget(self._meter)

        shell_layout.addLayout(row1)

        # Row 2: Compact pills & controls
        row2 = QHBoxLayout()
        row2.setSpacing(6)

        self._btn_mode = QPushButton("Mode: Supervised")
        self._btn_mode.setToolTip("Cycle: Supervised → Autonomous → Guide Only")
        self._btn_mode.clicked.connect(self.mode_cycled.emit)
        row2.addWidget(self._btn_mode)

        self._btn_scope = QPushButton("Scope: Monitor")
        self._btn_scope.setToolTip("Cycle: Monitor → Active Window → Region Picker")
        self._btn_scope.clicked.connect(self.scope_cycled.emit)
        row2.addWidget(self._btn_scope)

        self._btn_provider = QPushButton("demo")
        self._btn_provider.setToolTip("Active AI provider & model (click to configure)")
        self._btn_provider.clicked.connect(self.provider_clicked.emit)
        row2.addWidget(self._btn_provider)

        row2.addStretch(1)

        self._btn_pause = QPushButton("Pause")
        self._btn_pause.setVisible(False)
        self._btn_pause.clicked.connect(self.pause_clicked.emit)
        row2.addWidget(self._btn_pause)

        self._btn_stop = QPushButton("Stop")
        self._btn_stop.setObjectName("stopBtn")
        self._btn_stop.setVisible(False)
        self._btn_stop.clicked.connect(self.stop_clicked.emit)
        row2.addWidget(self._btn_stop)

        self._btn_settings = QPushButton("Settings")
        self._btn_settings.clicked.connect(self.settings_clicked.emit)
        row2.addWidget(self._btn_settings)

        self._btn_hide = QPushButton("Hide")
        self._btn_hide.clicked.connect(self.hide)
        row2.addWidget(self._btn_hide)

        shell_layout.addLayout(row2)

        # Row 3: Live caption strip
        self._caption = QLabel("Ready • Move your mouse or press Esc twice anytime to take back control.")
        self._caption.setStyleSheet("color: #94A3B8; font-size: 11px; padding-left: 4px;")
        self._caption.setWordWrap(True)
        shell_layout.addWidget(self._caption)

        outer.addWidget(self._shell)
        self.setFixedWidth(680)
        self._position_top_center()

    def _position_top_center(self) -> None:
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.x() + (geo.width() - self.width()) // 2
        y = geo.y() + 14
        self.move(x, y)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        if self._exclude_from_capture:
            self.driver.exclude_window_from_capture(int(self.winId()), True)

    def set_capture_exclusion(self, enabled: bool) -> None:
        self._exclude_from_capture = enabled
        if self.isVisible():
            self.driver.exclude_window_from_capture(int(self.winId()), enabled)

    def _submit(self) -> None:
        txt = self._input.text().strip()
        if not txt:
            return
        self._input.clear()
        self.goal_submitted.emit(txt)

    def focus_input(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self._input.setFocus()

    def update_state(self, state: AgentState, message: str = "") -> None:
        colors = {
            AgentState.IDLE: "#34D399",
            AgentState.LISTENING: "#A78BFA",
            AgentState.THINKING: "#38BDF8",
            AgentState.ACTING: "#22D3EE",
            AgentState.AWAITING_CONFIRM: "#F97316",
            AgentState.PAUSED: "#FBBF24",
            AgentState.STOPPED: "#94A3B8",
            AgentState.ERROR: "#F87171",
        }
        self._dot.setStyleSheet(f"color: {colors.get(state, '#34D399')}; font-size: 14px;")
        busy = state in {AgentState.THINKING, AgentState.ACTING, AgentState.PAUSED, AgentState.AWAITING_CONFIRM}
        self._btn_pause.setVisible(busy)
        self._btn_stop.setVisible(busy)
        self._btn_pause.setText("Resume" if state == AgentState.PAUSED else "Pause")
        if message:
            self.set_caption(message)

    def set_caption(self, text: str) -> None:
        self._caption.setText(text[:240])

    def set_mode_label(self, mode: ControlMode) -> None:
        labels = {
            ControlMode.SUPERVISED: "Mode: Supervised",
            ControlMode.AUTONOMOUS: "Mode: Autonomous",
            ControlMode.GUIDE: "Mode: Guide Only",
        }
        self._btn_mode.setText(labels.get(mode, mode.value))

    def set_scope_label(self, scope: CaptureScope) -> None:
        labels = {
            CaptureScope.MONITOR: "Scope: Monitor",
            CaptureScope.ACTIVE_WINDOW: "Scope: Window",
            CaptureScope.REGION: "Scope: Region",
        }
        self._btn_scope.setText(labels.get(scope, scope.value))

    def set_provider_label(self, label: str) -> None:
        self._btn_provider.setText(label[:30])

    def set_voice_active(self, active: bool, status: str = "") -> None:
        self._btn_mic.setObjectName("micActive" if active else "")
        self._btn_mic.style().unpolish(self._btn_mic)
        self._btn_mic.style().polish(self._btn_mic)
        self._btn_mic.setText("Voice On" if active else "Voice")
        if not active:
            self._meter.set_level(0.0, False)
        if status:
            self.set_caption(status)

    def set_voice_level(self, level: float) -> None:
        self._meter.set_level(level, True)

    def mousePressEvent(self, event) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, event) -> None:  # type: ignore[override]
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event) -> None:  # type: ignore[override]
        self._drag_offset = None
