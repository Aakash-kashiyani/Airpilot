"""Safety policy engine: risk classification, app allow/blocklists, and takeover helpers."""

from __future__ import annotations

import math
import re
import time

from airpilot.core.config import SafetyConfig
from airpilot.core.models import ActionType, AgentAction, ControlMode, RiskLevel, SafetyVerdict

CRITICAL_SHELL_PATTERNS = [
    r"\brm\s+-[a-z]*r[a-z]*f",
    r"\brm\s+-[a-z]*f[a-z]*r",
    r"\bformat\s+[a-z]:",
    r"\bdiskpart\b",
    r"\bmkfs\b",
    r"\bdd\s+if=",
    r"\bshutdown\b",
    r"\breboot\b",
    r"\breg\s+delete\b",
    r"remove-item\b.*-recurse.*-force",
    r"\bdel\s+/[sq]",
    r"\brmdir\s+/s",
    r"\bcurl\b.*\|\s*(sh|bash|powershell)",
    r"\biwr\b.*\|\s*iex",
    r"\bchmod\s+777\b",
    r"\bsudo\b",
]

HIGH_RISK_TEXT_KEYWORDS = (
    "delete permanently",
    "empty trash",
    "empty recycle bin",
    "factory reset",
    "wire transfer",
    "place order",
    "complete purchase",
    "confirm payment",
    "pay now",
    "send money",
    "terminate account",
    "drop table",
    "drop database",
    "format drive",
)

MEDIUM_RISK_TEXT_KEYWORDS = (
    "send",
    "submit",
    "publish",
    "post",
    "delete",
    "remove",
    "uninstall",
    "overwrite",
    "checkout",
    "buy now",
    "purchase",
    "approve",
    "transfer",
)

DANGEROUS_HOTKEYS = {
    ("ctrl", "alt", "del"),
    ("ctrl", "alt", "delete"),
    ("alt", "f4"),
    ("cmd", "q"),
    ("command", "q"),
    ("shift", "del"),
    ("shift", "delete"),
    ("cmd", "shift", "delete"),
}


class SafetyPolicy:
    """Evaluates every action against risk rules, control mode, and app permissions."""

    def __init__(self, config: SafetyConfig | None = None) -> None:
        self.config = config or SafetyConfig()

    def evaluate(
        self,
        action: AgentAction,
        active_app: str = "",
        active_title: str = "",
        mode: ControlMode | None = None,
    ) -> SafetyVerdict:
        effective_mode = mode or ControlMode(self.config.mode)
        app_blob = f"{active_app} {active_title}".lower()

        # Always allow passive inspection & overlay actions
        if action.action in {
            ActionType.SCREENSHOT,
            ActionType.HIGHLIGHT,
            ActionType.ANNOTATE,
            ActionType.CLEAR_OVERLAY,
            ActionType.WAIT,
            ActionType.UI_READ,
            ActionType.DONE,
            ActionType.ERROR,
        }:
            return SafetyVerdict(RiskLevel.LOW, False, False, "Passive/visual action")

        # App blocklist check
        for blocked in self.config.blocked_apps:
            b = blocked.strip().lower()
            if b and b in app_blob:
                return SafetyVerdict(
                    RiskLevel.CRITICAL,
                    True,
                    True,
                    f"Blocked app detected ({blocked}). Disabled in Safety settings.",
                )

        # App allowlist check (if user configured one)
        if self.config.allowed_apps:
            allowed_match = any(a.strip().lower() in app_blob for a in self.config.allowed_apps if a.strip())
            if app_blob.strip() and not allowed_match and action.action != ActionType.OPEN_APP:
                return SafetyVerdict(
                    RiskLevel.HIGH,
                    True,
                    True,
                    f"App '{active_app or active_title}' is not in your allowlist.",
                )

        # Guide mode never allows mutating input or shell execution
        if effective_mode == ControlMode.GUIDE:
            return SafetyVerdict(
                RiskLevel.LOW,
                False,
                True,
                "Guide Only mode is active (visual overlays only).",
            )

        if action.action == ActionType.ASK_CONFIRM:
            return SafetyVerdict(
                RiskLevel.HIGH,
                True,
                False,
                action.reason or action.label or action.text or "Model requested user confirmation.",
            )

        risk = RiskLevel.LOW
        reason = "Routine desktop action"

        if action.action == ActionType.SHELL:
            cmd = action.text.lower()
            if any(re.search(pat, cmd) for pat in CRITICAL_SHELL_PATTERNS):
                risk = RiskLevel.CRITICAL
                reason = f"Potentially destructive shell command: {action.text[:120]}"
            else:
                risk = RiskLevel.HIGH
                reason = f"Shell command execution: {action.text[:120]}"
        elif action.action == ActionType.HOTKEY:
            combo = tuple(k.lower().strip() for k in action.keys)
            if combo in DANGEROUS_HOTKEYS:
                risk = RiskLevel.HIGH
                reason = f"High-impact hotkey: {'+'.join(action.keys)}"
            elif any(k in combo for k in ("delete", "del", "backspace")) and len(combo) >= 2:
                risk = RiskLevel.MEDIUM
                reason = f"Delete hotkey: {'+'.join(action.keys)}"
        elif action.action == ActionType.KEY:
            key = action.key.lower().strip()
            if key in {"delete", "del"}:
                risk = RiskLevel.MEDIUM
                reason = "Delete key press"
        elif action.action == ActionType.TOOL_CALL:
            risk = RiskLevel.MEDIUM
            reason = f"Custom tool call: {action.tool_name}"
        else:
            # Inspect ONLY action label and typed text (not LLM prose 'reason') with word boundaries
            # so benign phrases like "remove the overlay" don't falsely trigger confirmations.
            haystack = f"{action.label} {action.text}".lower()
            if any(re.search(rf"\b{re.escape(kw)}\b", haystack) for kw in HIGH_RISK_TEXT_KEYWORDS):
                risk = RiskLevel.HIGH
                reason = f"High-stakes action detected ({action.label or action.text[:60]})"
            elif any(re.search(rf"\b{re.escape(kw)}\b", haystack) for kw in MEDIUM_RISK_TEXT_KEYWORDS) and action.action in {
                ActionType.CLICK,
                ActionType.DOUBLE_CLICK,
                ActionType.UI_CLICK,
            }:
                risk = RiskLevel.MEDIUM
                reason = f"State-changing click ({action.label})"

        if action.action == ActionType.SHELL and self.config.confirm_shell:
            return SafetyVerdict(risk, True, False, reason)
        if risk in {RiskLevel.CRITICAL, RiskLevel.HIGH} and self.config.confirm_high_risk:
            return SafetyVerdict(risk, True, False, reason)
        if risk == RiskLevel.MEDIUM and effective_mode == ControlMode.SUPERVISED and self.config.confirm_medium_risk:
            return SafetyVerdict(risk, True, False, reason)
        return SafetyVerdict(risk, False, False, reason)


class MouseHijackDetector:
    """Detects when the human moves the physical mouse during AI control."""

    def __init__(self, threshold_px: int = 32, ignore_window_s: float = 0.18) -> None:
        self.threshold_px = max(12, int(threshold_px))
        self.ignore_window_s = ignore_window_s
        self._last_ai_pos: tuple[int, int] | None = None
        self._last_ai_ts: float = 0.0

    def record_ai_move(self, x: int, y: int, now: float | None = None) -> None:
        self._last_ai_pos = (int(x), int(y))
        self._last_ai_ts = time.monotonic() if now is None else now

    def reset(self) -> None:
        self._last_ai_pos = None
        self._last_ai_ts = 0.0

    def is_hijacked(self, current_x: int, current_y: int, now: float | None = None) -> bool:
        if self._last_ai_pos is None:
            return False
        ts = time.monotonic() if now is None else now
        if ts - self._last_ai_ts < self.ignore_window_s:
            return False
        dist = math.hypot(current_x - self._last_ai_pos[0], current_y - self._last_ai_pos[1])
        return dist >= self.threshold_px
