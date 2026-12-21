"""Fullscreen transparent, click-through overlay excluded from AI screen capture."""

from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

from airpilot.core.models import AgentState, OverlayItem
from airpilot.platform.base import PlatformDriver


class ScreenOverlay(QWidget):
    """Renders AI cursor, click ripples, target highlights, arrows, callouts, and active border glow."""

    def __init__(self, driver: PlatformDriver, exclude_from_capture: bool = True) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.driver = driver
        self._exclude_from_capture = exclude_from_capture
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)

        self._items: list[OverlayItem] = []
        self._state: AgentState = AgentState.IDLE
        self._show_border_glow: bool = True
        self._cursor_pos: QPointF | None = None
        self._cursor_target: QPointF | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # ~60 FPS only while animating
        self._timer.timeout.connect(self._tick)

        self._fit_virtual_desktop()

    def _fit_virtual_desktop(self) -> None:
        screens = QApplication.screens()
        if not screens:
            return
        geo = screens[0].geometry()
        for scr in screens[1:]:
            geo = geo.united(scr.geometry())
        self.setGeometry(geo)

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        wid = int(self.winId())
        self.driver.make_window_click_through(wid)
        if self._exclude_from_capture:
            self.driver.exclude_window_from_capture(wid, True)

    def set_capture_exclusion(self, enabled: bool) -> None:
        self._exclude_from_capture = enabled
        if self.isVisible():
            self.driver.exclude_window_from_capture(int(self.winId()), enabled)

    def set_border_glow(self, enabled: bool) -> None:
        self._show_border_glow = enabled
        self.update()

    def set_agent_state(self, state: AgentState) -> None:
        self._state = state
        if state in {AgentState.THINKING, AgentState.ACTING, AgentState.LISTENING, AgentState.PAUSED, AgentState.AWAITING_CONFIRM}:
            self._fit_virtual_desktop()
            if not self.isVisible():
                self.show()
            if not self._timer.isActive():
                self._timer.start()
        self.update()

    def add_item(self, item: OverlayItem) -> None:
        if item.created_at <= 0:
            item.created_at = time.monotonic()
        # Keep only the latest cursor item to avoid ghost trails piling up.
        if item.kind == "cursor":
            self._items = [i for i in self._items if i.kind != "cursor"]
            if item.x is not None and item.y is not None:
                tgt = self._to_local(item.x, item.y)
                if self._cursor_pos is None:
                    self._cursor_pos = tgt
                self._cursor_target = tgt
        self._items.append(item)
        self._fit_virtual_desktop()
        if not self.isVisible():
            self.show()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def clear_items(self) -> None:
        self._items.clear()
        self.update()

    def _tick(self) -> None:
        now = time.monotonic()
        self._items = [it for it in self._items if (now - it.created_at) < it.ttl_seconds]
        if self._cursor_pos is not None and self._cursor_target is not None:
            # Smooth exponential glide tightly hugging the OS pointer
            nx = self._cursor_pos.x() + (self._cursor_target.x() - self._cursor_pos.x()) * 0.58
            ny = self._cursor_pos.y() + (self._cursor_target.y() - self._cursor_pos.y()) * 0.58
            self._cursor_pos = QPointF(nx, ny)
        glow_active = self._show_border_glow and self._state in {
            AgentState.THINKING,
            AgentState.ACTING,
            AgentState.LISTENING,
            AgentState.PAUSED,
            AgentState.AWAITING_CONFIRM,
        }
        if not self._items and not glow_active:
            self._timer.stop()
            self.update()
            return
        self.update()

    def _to_local(self, sx: int, sy: int) -> QPointF:
        origin = self.geometry().topLeft()
        dpr = max(1.0, self.devicePixelRatioF())
        return QPointF((sx / dpr) - origin.x(), (sy / dpr) - origin.y())

    def paintEvent(self, _event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        now = time.monotonic()

        if self._show_border_glow and self._state in {
            AgentState.THINKING,
            AgentState.ACTING,
            AgentState.LISTENING,
            AgentState.PAUSED,
            AgentState.AWAITING_CONFIRM,
        }:
            color_map = {
                AgentState.THINKING: "#38BDF8",
                AgentState.ACTING: "#22D3EE",
                AgentState.LISTENING: "#A78BFA",
                AgentState.PAUSED: "#FBBF24",
                AgentState.AWAITING_CONFIRM: "#F97316",
            }
            glow = QColor(color_map.get(self._state, "#38BDF8"))
            pulse = 0.45 + 0.25 * math.sin(now * 3.5)
            for width, alpha in ((12, int(35 * pulse)), (6, int(75 * pulse)), (2, int(190 * pulse))):
                glow.setAlpha(alpha)
                painter.setPen(QPen(glow, width))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(self.rect().adjusted(width // 2, width // 2, -width // 2, -width // 2))

        for item in self._items:
            age = now - item.created_at
            progress = max(0.0, min(1.0, age / max(0.05, item.ttl_seconds)))
            fade = 1.0 if progress < 0.72 else max(0.0, 1.0 - (progress - 0.72) / 0.28)
            color = QColor(item.color)

            if item.kind == "highlight" and item.rect is not None:
                tl = self._to_local(item.rect.x, item.rect.y)
                br = self._to_local(item.rect.right, item.rect.bottom)
                box = QRectF(tl, br)
                fill = QColor(color)
                fill.setAlpha(int(36 * fade))
                stroke = QColor(color)
                stroke.setAlpha(int(235 * fade))
                painter.setBrush(fill)
                painter.setPen(QPen(stroke, 2.5))
                painter.drawRoundedRect(box, 10, 10)
                if item.label:
                    self._draw_chip(painter, box.left(), max(8.0, box.top() - 28.0), item.label, color, fade)

            elif item.kind == "arrow" and item.x is not None and item.y is not None and item.x2 is not None and item.y2 is not None:
                p1 = self._to_local(item.x, item.y)
                p2 = self._to_local(item.x2, item.y2)
                stroke = QColor(color)
                stroke.setAlpha(int(235 * fade))
                painter.setPen(QPen(stroke, 3.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(p1, p2)
                angle = math.atan2(p2.y() - p1.y(), p2.x() - p1.x())
                head_len = 14.0
                left = QPointF(p2.x() - head_len * math.cos(angle - 0.45), p2.y() - head_len * math.sin(angle - 0.45))
                right = QPointF(p2.x() - head_len * math.cos(angle + 0.45), p2.y() - head_len * math.sin(angle + 0.45))
                arrow_head = QPainterPath()
                arrow_head.moveTo(p2)
                arrow_head.lineTo(left)
                arrow_head.lineTo(right)
                arrow_head.closeSubpath()
                painter.setBrush(stroke)
                painter.drawPath(arrow_head)
                if item.label:
                    self._draw_chip(painter, p1.x(), max(8.0, p1.y() - 26.0), item.label, color, fade)

            elif item.kind == "ripple" and item.x is not None and item.y is not None:
                pt = self._to_local(item.x, item.y)
                radius = 10.0 + progress * 38.0
                stroke = QColor(color)
                stroke.setAlpha(int(230 * (1.0 - progress)))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(stroke, 3.0))
                painter.drawEllipse(pt, radius, radius)

            elif item.kind == "cursor" and item.x is not None and item.y is not None:
                pt = self._cursor_pos if self._cursor_pos is not None else self._to_local(item.x, item.y)
                # Skydive-style luminous dual-ring halo around the real pointer tip + clean label chip
                aura_r = 26.0
                grad = QRadialGradient(pt, aura_r)
                c_in = QColor(color)
                c_in.setAlpha(int(120 * fade))
                c_out = QColor(color)
                c_out.setAlpha(0)
                grad.setColorAt(0.0, c_in)
                grad.setColorAt(1.0, c_out)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(grad)
                painter.drawEllipse(pt, aura_r, aura_r)

                ring_col = QColor(color)
                ring_col.setAlpha(int(235 * fade))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(ring_col, 2.2))
                painter.drawEllipse(pt, 14.0, 14.0)

                tag = item.label or "AirPilot"
                self._draw_chip(painter, pt.x() + 20, pt.y() + 16, tag, color, fade)

    def _draw_chip(self, painter: QPainter, x: float, y: float, text: str, accent: QColor, fade: float) -> None:
        font = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
        tw = min(420, metrics.horizontalAdvance(text) + 18)
        rect = QRectF(x, y, tw, 24)
        bg = QColor("#0B1120")
        bg.setAlpha(int(225 * fade))
        border = QColor(accent)
        border.setAlpha(int(220 * fade))
        painter.setBrush(bg)
        painter.setPen(QPen(border, 1.4))
        painter.drawRoundedRect(rect, 7, 7)
        fg = QColor("#F8FAFC")
        fg.setAlpha(int(255 * fade))
        painter.setPen(fg)
        elided = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(tw - 14))
        painter.drawText(rect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)
