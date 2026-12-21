"""Unified provider contract, shared prompt, and resilient action parser."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import Any

from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement

DESKTOP_ACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": [a.value for a in ActionType],
            "description": "The single next desktop, overlay, UI-element, shell, or tool action to execute.",
        },
        "x": {"type": ["number", "null"], "description": "Normalized X coordinate 0..1000 relative to the captured image."},
        "y": {"type": ["number", "null"], "description": "Normalized Y coordinate 0..1000 relative to the captured image."},
        "x2": {"type": ["number", "null"], "description": "End X coordinate 0..1000 (for drag or arrow overlay)."},
        "y2": {"type": ["number", "null"], "description": "End Y coordinate 0..1000 (for drag or arrow overlay)."},
        "width": {"type": ["number", "null"], "description": "Width 0..1000 (for highlight overlay)."},
        "height": {"type": ["number", "null"], "description": "Height 0..1000 (for highlight overlay)."},
        "text": {"type": "string", "description": "Text to type, app name (for open_app), shell command, clipboard text, or final message (for done)."},
        "key": {"type": "string", "description": "Single key name (e.g. enter, tab, esc, backspace, up, down)."},
        "keys": {"type": "array", "items": {"type": "string"}, "description": "Hotkey chord list, e.g. ['ctrl', 'c'] or ['cmd', 'l']."},
        "scroll_dx": {"type": "integer", "description": "Horizontal scroll notches."},
        "scroll_dy": {"type": "integer", "description": "Vertical scroll notches (+ up, - down)."},
        "seconds": {"type": "number", "description": "Wait duration or overlay TTL seconds."},
        "element_id": {"type": ["integer", "null"], "description": "UI element ID from the Accessibility/UI tree (for ui_click)."},
        "tool_name": {"type": "string", "description": "Name of registered custom tool (for tool_call)."},
        "tool_args": {"type": "object", "description": "JSON arguments for tool_call."},
        "label": {"type": "string", "description": "Short on-screen caption or overlay callout label."},
        "color": {"type": "string", "description": "Hex highlight color, e.g. #38BDF8."},
        "reason": {"type": "string", "description": "One concise sentence explaining why this step advances the user goal."},
    },
    "required": ["action", "reason"],
    "additionalProperties": False,
}


def build_system_prompt(
    os_name: str,
    mode: ControlMode,
    ui_elements: list[UIElement],
    custom_tools_desc: str = "",
    learned_hints: str = "",
    source_rect: Any | None = None,
) -> str:
    mode_rule = {
        ControlMode.AUTONOMOUS: "Act freely; ONLY 'ask_confirm' before destructive actions (delete, pay, send external messages, admin commands).",
        ControlMode.SUPERVISED: "Safe incremental steps; 'ask_confirm' before sending messages, deleting files, purchases, or state-changing shell.",
        ControlMode.GUIDE: "GUIDE ONLY: NEVER click/type/hotkey/shell. ONLY use 'highlight', 'annotate', 'done'.",
    }[mode]

    if ui_elements:
        prioritized = [e for e in ui_elements if (e.title or e.value).strip()] or ui_elements
        ui_block = "\n".join(
            el.summary_norm(source_rect) if source_rect is not None else el.summary() for el in prioritized[:24]
        )
        ui_rule = "- For 'ui_click', copy exact numeric integer element_id from UI.\n"
    else:
        ui_block = "(none — do NOT use ui_click!)"
        ui_rule = "- No UI tree: do NOT use 'ui_click'; use 'click', 'double_click', 'type', 'key', 'hotkey', or 'open_app'.\n"

    hint_block = f"Skills:\n{learned_hints}\n" if learned_hints else ""
    tools_line = f"Tools: {custom_tools_desc}\n" if custom_tools_desc else ""

    return (
        f"AirPilot desktop copilot ({os_name}, {mode.value}). Understand ANY language; reply in user's language.\n"
        f"{mode_rule}\n"
        "Rules:\n"
        "- Coords: integers 0..1000 (0,0 top-left; 1000,1000 bottom-right). click/move/drag need numeric x,y (never null).\n"
        "- open_app ALWAYS needs non-empty 'text' ('chrome','notepad','https://youtube.com'). Focus app BEFORE hotkeys/typing.\n"
        "- Batch up to 4 steps with \"steps\":[...] (e.g. open_app->wait->hotkey or click->type->enter).\n"
        "- scroll: scroll_dy -5 down, +5 up. Never emit 'error'. Never repeat unchanged failed steps.\n"
        "- Live mic voice & typing are BOTH active while you view the screen — you DO hear the user via STT. Never say you lack microphone access.\n"
        "- Never spam alt+tab or guess blank corners. On YouTube/video players use 'k' (play/pause), 'l' (+10s), 'j' (-10s), 'f' (fullscreen), 'm' (mute).\n"
        "- If input is casual chatter or background commentary (not a command), reply briefly with action='done' and make NO clicks.\n"
        "- Never ask_confirm for questions/apps/tabs/minimizing/typing; answer via action='done' with 'text'.\n"
        f"{ui_rule}"
        'Ex: {"action":"done","text":"Done","steps":[{"action":"open_app","text":"chrome","label":"Chrome"},{"action":"wait","seconds":0.3},{"action":"hotkey","keys":["ctrl","l"]},{"action":"type","text":"youtube.com\\n"}],"reason":"Open"}\n'
        f"UI:\n{ui_block}\n"
        f"{hint_block}"
        f"{tools_line}"
        "Output ONE valid JSON object."
    )


def build_compact_vision_prompt(
    os_name: str,
    mode: ControlMode,
    ui_elements: list[UIElement],
    source_rect: Any | None = None,
) -> str:
    """Crisp, example-clean prompt tuned for local 4B-12B VLMs (avoids spurious clicks/steps loops)."""
    mode_line = (
        "GUIDE ONLY: NEVER click/type/hotkey. ONLY use 'highlight', 'annotate', or 'done'."
        if mode == ControlMode.GUIDE
        else "ONLY 'ask_confirm' before deleting files, paying, or sending external messages."
    )
    if ui_elements:
        prioritized = [e for e in ui_elements if (e.title or e.value).strip()] or ui_elements
        ui_lines = "\n".join(
            el.summary_norm(source_rect) if source_rect is not None else el.summary() for el in prioritized[:14]
        )
        ui_block = f"UI (for ui_click use integer element_id):\n{ui_lines}\n"
    else:
        ui_block = "UI: (none — do NOT use ui_click)\n"
    return (
        f"You are AirPilot ({os_name}, {mode.value}), a desktop voice & vision copilot. "
        "Live microphone STT and typing are active (you DO hear the user). Understand ANY language; reply in user's language.\n"
        f"{mode_line}\n"
        "Reply with ONLY one JSON object:\n"
        '- Click element: {"action":"click","x":0..1000,"y":0..1000,"label":"..."}\n'
        '- Open app/URL: {"action":"open_app","text":"chrome","label":"..."}\n'
        '- Scroll: {"action":"scroll","scroll_dy":-5} (-5=down, +5=up)\n'
        '- Type text: {"action":"type","text":"..."}\n'
        '- Single key: {"action":"key","key":"enter"} (video: k=play/pause, l=+10s, j=-10s, m=mute, f=fullscreen)\n'
        '- Hotkey: {"action":"hotkey","keys":["ctrl","t"]}\n'
        '- Question / screen summary / casual chat / finished: {"action":"done","text":"short answer"}\n'
        "If the user asks a question (can you hear me, what is on screen) or is just chatting, "
        'ALWAYS use {"action":"done","text":"..."} with NO click and NO alt+tab.\n'
        "If RECENT already shows you typed the text, do NOT type it again — press key 'enter' or return action='done'.\n"
        f"{ui_block}"
    )


def format_history(history: list[dict[str, Any]], max_items: int = 12) -> str:
    if not history:
        return "No actions taken yet."
    lines = []
    for i, item in enumerate(history[-max_items:], start=1):
        lines.append(
            f"{i}. {item.get('action', '?')} ({item.get('status', '?')}) "
            f"label={item.get('label', '')!r} note={item.get('note', '')!r}"
        )
    return "\n".join(lines)


def parse_action_text(text: str, provider: str = "", model: str = "") -> AgentAction:
    """Robustly parse a JSON action object from raw model text (strips <think> blocks and markdown fences)."""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    if cleaned.lower().startswith("<think>") and "{" in cleaned:
        cleaned = cleaned[cleaned.find("{") :].strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    candidate = fence.group(1) if fence else cleaned

    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end > start:
            candidate = candidate[start : end + 1]

    try:
        data = json.loads(candidate)
        if isinstance(data, dict):
            action = AgentAction.from_dict(data)
            action.provider = provider
            action.model = model
            return action
    except Exception:
        pass

    if candidate.startswith("{") and "action" in candidate:
        return AgentAction(
            action=ActionType.ERROR,
            reason="Model returned invalid action JSON.",
            provider=provider,
            model=model,
        )

    return AgentAction(
        action=ActionType.DONE,
        text=cleaned[:500] or "Done.",
        reason="Model responded with plain text.",
        provider=provider,
        model=model,
    )


class ComputerUseProvider(ABC):
    """Unified interface for all vision + computer-use AI backends."""

    name: str = "base"

    @abstractmethod
    def is_available(self) -> bool:
        """Return True if credentials/configuration allow calling this provider."""

    @abstractmethod
    def active_model(self, escalate: bool = False) -> str: ...

    @abstractmethod
    def next_action(
        self,
        goal: str,
        frame: FramePacket,
        history: list[dict[str, Any]],
        mode: ControlMode,
        os_name: str,
        ui_elements: list[UIElement],
        custom_tools_desc: str = "",
        escalate: bool = False,
    ) -> AgentAction: ...

    def test_connection(self) -> tuple[bool, str]:
        if not self.is_available():
            return False, f"{self.name}: missing API key or disabled."
        return True, f"{self.name} configured with model '{self.active_model()}'."
