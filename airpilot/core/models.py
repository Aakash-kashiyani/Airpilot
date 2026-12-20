"""Shared domain models for AirPilot actions, state, overlays, and UI elements."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class AgentState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    AWAITING_CONFIRM = "awaiting_confirm"
    PAUSED = "paused"
    STOPPED = "stopped"
    ERROR = "error"


class ControlMode(str, Enum):
    """Execution autonomy level."""

    AUTONOMOUS = "autonomous"  # Acts freely; confirms only high/critical risk actions
    SUPERVISED = "supervised"  # Confirms medium+ risk actions (shell, send, delete, purchase)
    GUIDE = "guide"  # Never moves mouse/keyboard; only highlights, annotates, and speaks


class CaptureScope(str, Enum):
    MONITOR = "monitor"
    ACTIVE_WINDOW = "active_window"
    REGION = "region"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ActionType(str, Enum):
    CLICK = "click"
    DOUBLE_CLICK = "double_click"
    TRIPLE_CLICK = "triple_click"
    RIGHT_CLICK = "right_click"
    MIDDLE_CLICK = "middle_click"
    MOVE = "move"
    DRAG = "drag"
    SCROLL = "scroll"
    TYPE = "type"
    KEY = "key"
    HOTKEY = "hotkey"
    WAIT = "wait"
    SCREENSHOT = "screenshot"
    HIGHLIGHT = "highlight"
    ANNOTATE = "annotate"
    CLEAR_OVERLAY = "clear_overlay"
    OPEN_APP = "open_app"
    SHELL = "shell"
    UI_READ = "ui_read"
    UI_CLICK = "ui_click"
    CLIPBOARD_GET = "clipboard_get"
    CLIPBOARD_SET = "clipboard_set"
    ASK_CONFIRM = "ask_confirm"
    TOOL_CALL = "tool_call"
    DONE = "done"
    ERROR = "error"


@dataclass(slots=True)
class Rect:
    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "width": self.width, "height": self.height}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Rect:
        return cls(
            x=int(data["x"]),
            y=int(data["y"]),
            width=max(1, int(data["width"])),
            height=max(1, int(data["height"])),
        )


@dataclass(slots=True)
class MonitorInfo:
    index: int  # 1-based mss monitor index
    name: str
    rect: Rect
    scale_factor: float = 1.0
    is_primary: bool = False


@dataclass(slots=True)
class UIElement:
    element_id: int
    role: str
    title: str
    value: str
    rect: Rect
    app_name: str = ""
    enabled: bool = True

    def summary(self) -> str:
        label = (self.title or self.value or "").strip().replace("\n", " ")
        if len(label) > 64:
            label = label[:61] + "..."
        return f"[{self.element_id}] {self.role}: {label!r} @ ({self.rect.x},{self.rect.y},{self.rect.width}x{self.rect.height})"

    def summary_norm(self, source_rect: Rect) -> str:
        label = (self.title or self.value or "").strip().replace("\n", " ")
        if len(label) > 48:
            label = label[:45] + "..."
        cx, cy = self.rect.center
        nx = max(0, min(1000, int(round((cx - source_rect.x) * 1000.0 / max(1, source_rect.width - 1)))))
        ny = max(0, min(1000, int(round((cy - source_rect.y) * 1000.0 / max(1, source_rect.height - 1)))))
        return f"[{self.element_id}] {self.role} {label!r} @ ({nx},{ny})"


@dataclass(slots=True)
class OverlayItem:
    kind: str  # "highlight" | "arrow" | "callout" | "ripple" | "cursor"
    rect: Rect | None = None
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    label: str = ""
    color: str = "#38BDF8"
    ttl_seconds: float = 4.0
    created_at: float = 0.0


@dataclass(slots=True)
class AgentAction:
    """Normalized action schema shared across all providers and the platform executor."""

    action: ActionType
    # Normalized 0..1000 coordinates relative to the captured frame (preferred).
    x: float | None = None
    y: float | None = None
    x2: float | None = None
    y2: float | None = None
    # Explicit pixel coordinates (used when provider uses pixel space directly).
    pixel_coords: bool = False
    # Action payload
    text: str = ""
    key: str = ""
    keys: list[str] = field(default_factory=list)
    scroll_dx: int = 0
    scroll_dy: int = 0
    seconds: float = 0.5
    width: float | None = None
    height: float | None = None
    element_id: int | None = None
    element_label: str = ""
    tool_name: str = ""
    tool_args: dict[str, Any] = field(default_factory=dict)
    label: str = ""
    color: str = "#38BDF8"
    reason: str = ""
    # Metadata
    provider: str = ""
    model: str = ""
    steps: list[AgentAction] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out = {
            "action": self.action.value,
            "x": self.x,
            "y": self.y,
            "x2": self.x2,
            "y2": self.y2,
            "pixel_coords": self.pixel_coords,
            "text": self.text,
            "key": self.key,
            "keys": list(self.keys),
            "scroll_dx": self.scroll_dx,
            "scroll_dy": self.scroll_dy,
            "seconds": self.seconds,
            "width": self.width,
            "height": self.height,
            "element_id": self.element_id,
            "tool_name": self.tool_name,
            "tool_args": dict(self.tool_args),
            "label": self.label,
            "color": self.color,
            "reason": self.reason,
        }
        if self.steps:
            out["steps"] = [s.to_dict() for s in self.steps]
        return out

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, _allow_steps: bool = True) -> AgentAction:
        raw_action = str(data.get("action", "error")).lower().strip()
        aliases = {
            "left_click": ActionType.CLICK,
            "mouse_click": ActionType.CLICK,
            "left_double_click": ActionType.DOUBLE_CLICK,
            "left_triple_click": ActionType.TRIPLE_CLICK,
            "mouse_move": ActionType.MOVE,
            "left_click_drag": ActionType.DRAG,
            "hotkey_press": ActionType.HOTKEY,
            "press_hotkey": ActionType.HOTKEY,
            "shortcut": ActionType.HOTKEY,
            "press_key": ActionType.KEY,
            "key_press": ActionType.KEY,
            "type_text": ActionType.TYPE,
            "input_text": ActionType.TYPE,
            "enter_text": ActionType.TYPE,
            "write": ActionType.TYPE,
            "open_url": ActionType.OPEN_APP,
            "launch": ActionType.OPEN_APP,
            "open": ActionType.OPEN_APP,
            "scroll_down": ActionType.SCROLL,
            "scroll_up": ActionType.SCROLL,
            "scroll_page": ActionType.SCROLL,
            "finish": ActionType.DONE,
            "finish_task": ActionType.DONE,
            "complete": ActionType.DONE,
            "reply": ActionType.DONE,
            "answer": ActionType.DONE,
            "message": ActionType.DONE,
        }
        try:
            action_type = ActionType(raw_action)
        except ValueError:
            action_type = aliases.get(raw_action, ActionType.ERROR)

        parsed_steps: list[AgentAction] = []
        if _allow_steps and isinstance(data.get("steps"), list):
            for raw_step in data["steps"][:5]:
                if isinstance(raw_step, dict):
                    step_act = cls.from_dict(raw_step, _allow_steps=False)
                    if step_act.action != ActionType.ERROR:
                        parsed_steps.append(step_act)
        if action_type == ActionType.ERROR and parsed_steps:
            action_type = parsed_steps[0].action

        raw_el = data.get("element_id")
        parsed_el_id: int | None = None
        parsed_el_label = str(data.get("element_label", "") or "")
        if isinstance(raw_el, int) and not isinstance(raw_el, bool):
            parsed_el_id = raw_el
        elif isinstance(raw_el, str) and raw_el.strip():
            stripped = raw_el.strip()
            if stripped.isdigit():
                parsed_el_id = int(stripped)
            else:
                parsed_el_label = parsed_el_label or stripped

        return cls(
            action=action_type,
            x=_opt_float(data.get("x")),
            y=_opt_float(data.get("y")),
            x2=_opt_float(data.get("x2")),
            y2=_opt_float(data.get("y2")),
            pixel_coords=bool(data.get("pixel_coords", False)),
            text=str(data.get("text", "")),
            key=str(data.get("key", "")),
            keys=[str(k) for k in data.get("keys", []) or []],
            scroll_dx=_opt_int(data.get("scroll_dx"), 0),
            scroll_dy=_opt_int(data.get("scroll_dy"), 0),
            seconds=_opt_float(data.get("seconds")) if _opt_float(data.get("seconds")) is not None else 0.5,
            width=_opt_float(data.get("width")),
            height=_opt_float(data.get("height")),
            element_id=parsed_el_id,
            element_label=parsed_el_label,
            tool_name=str(data.get("tool_name", "")),
            tool_args=dict(data.get("tool_args") or {}) if isinstance(data.get("tool_args"), dict) else {},
            label=str(data.get("label", "")),
            color=str(data.get("color", "#38BDF8") or "#38BDF8"),
            reason=str(data.get("reason", "")),
            steps=parsed_steps,
            raw=dict(data),
        )


def _opt_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _opt_int(value: Any, default: int = 0) -> int:
    if value is None or value == "" or isinstance(value, bool):
        return default
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return default


@dataclass(slots=True)
class SafetyVerdict:
    risk: RiskLevel
    requires_confirmation: bool
    blocked: bool
    reason: str


@dataclass(slots=True)
class FramePacket:
    """Captured screen image plus metadata for accurate coordinate mapping."""

    image_bytes: bytes
    mime_type: str
    frame_width: int
    frame_height: int
    source_rect: Rect  # Virtual-desktop coordinates of the captured area
    active_app: str = ""
    active_title: str = ""
    diff_score: float = 1.0  # 0.0 identical .. 1.0 completely different
    captured_at: float = 0.0

    def map_to_screen(
        self,
        x: float | None,
        y: float | None,
        pixel_coords: bool = False,
    ) -> tuple[int, int] | None:
        """Convert normalized (0..1000) or frame/screen pixel coordinates into virtual-desktop pixels."""
        if x is None or y is None:
            return None
        if pixel_coords:
            nx = max(0.0, min(1.0, x / max(1, self.frame_width)))
            ny = max(0.0, min(1.0, y / max(1, self.frame_height)))
        elif x > 1000.0 or y > 1000.0:
            # Model emitted raw screen coordinates instead of 0..1000 normalized — rescale gracefully!
            nx = max(0.0, min(1.0, (x - self.source_rect.x) / max(1, self.source_rect.width) if x > self.source_rect.width else x / max(1, self.source_rect.width)))
            ny = max(0.0, min(1.0, (y - self.source_rect.y) / max(1, self.source_rect.height) if y > self.source_rect.height else y / max(1, self.source_rect.height)))
        else:
            nx = max(0.0, min(1.0, x / 1000.0))
            ny = max(0.0, min(1.0, y / 1000.0))
        sx = int(round(self.source_rect.x + nx * (self.source_rect.width - 1)))
        sy = int(round(self.source_rect.y + ny * (self.source_rect.height - 1)))
        return (sx, sy)

    def map_rect_to_screen(
        self,
        x: float,
        y: float,
        width: float,
        height: float,
        pixel_coords: bool = False,
    ) -> Rect:
        p1 = self.map_to_screen(x, y, pixel_coords=pixel_coords) or (self.source_rect.x, self.source_rect.y)
        p2 = self.map_to_screen(x + width, y + height, pixel_coords=pixel_coords) or (
            self.source_rect.right,
            self.source_rect.bottom,
        )
        return Rect(x=p1[0], y=p1[1], width=max(1, p2[0] - p1[0]), height=max(1, p2[1] - p1[1]))


@dataclass(slots=True)
class StepRecord:
    timestamp: float
    action: dict[str, Any]
    status: str  # "ok" | "denied" | "blocked" | "error" | "guide"
    note: str = ""
    latency_ms: float = 0.0
    provider: str = ""
    model: str = ""
