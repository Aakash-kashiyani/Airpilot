"""Always-on-top human-in-the-loop Safety Confirmation card."""

from __future__ import annotations

import json

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from airpilot.core.models import AgentAction, RiskLevel, SafetyVerdict
from airpilot.ui.theme import APP_STYLESHEET


class ConfirmDialog(QDialog):
    """Prompts the user before risky or destructive actions execute."""

    decision_made = Signal(str, str)  # (confirm_id, 'approve'|'deny'|'stop')

    def __init__(self, confirm_id: str, action: AgentAction, verdict: SafetyVerdict, parent=None) -> None:
        super().__init__(parent)
        self.confirm_id = confirm_id
        self._resolved = False
        self.setWindowTitle("AirPilot Safety Check")
        self.setWindowFlags(
            Qt.WindowType.Dialog | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint
        )
        self.setStyleSheet(APP_STYLESHEET)
        self.setMinimumWidth(460)

        risk_colors = {
            RiskLevel.LOW: "#34D399",
            RiskLevel.MEDIUM: "#FBBF24",
            RiskLevel.HIGH: "#F97316",
            RiskLevel.CRITICAL: "#F87171",
        }
        badge_color = risk_colors.get(verdict.risk, "#FBBF24")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)

        badge = QLabel(f"RISK: {verdict.risk.value.upper()}  •  {action.action.value}")
        badge.setStyleSheet(f"color: {badge_color}; font-weight: 700; font-size: 13px;")
        layout.addWidget(badge)

        reason = QLabel(verdict.reason)
        reason.setWordWrap(True)
        reason.setStyleSheet("color: #F8FAFC; font-size: 14px; font-weight: 500;")
        layout.addWidget(reason)

        if action.text:
            msg = QLabel(action.text[:300])
            msg.setWordWrap(True)
            msg.setStyleSheet("color: #E2E8F0; background: #111827; padding: 8px; border-radius: 6px; border: 1px solid #334155;")
            layout.addWidget(msg)

        preview = QPlainTextEdit(json.dumps(action.to_dict(), indent=2))
        preview.setReadOnly(True)
        preview.setMaximumHeight(130)
        layout.addWidget(preview)

        btns = QHBoxLayout()
        btn_stop = QPushButton("Stop Task")
        btn_stop.setObjectName("danger")
        btn_deny = QPushButton("Deny Step")
        btn_approve = QPushButton("Approve Once")
        btn_approve.setObjectName("primary")

        btn_stop.clicked.connect(lambda: self._emit("stop"))
        btn_deny.clicked.connect(lambda: self._emit("deny"))
        btn_approve.clicked.connect(lambda: self._emit("approve"))

        btns.addWidget(btn_stop)
        btns.addStretch(1)
        btns.addWidget(btn_deny)
        btns.addWidget(btn_approve)
        layout.addLayout(btns)

    def _emit(self, decision: str) -> None:
        if not self._resolved:
            self._resolved = True
            self.decision_made.emit(self.confirm_id, decision)
            self.accept()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if not self._resolved:
            self._resolved = True
            self.decision_made.emit(self.confirm_id, "deny")
        super().closeEvent(event)
