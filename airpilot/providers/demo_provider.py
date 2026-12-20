"""Built-in interactive Demo provider so users can test overlays, voice UI, safety confirms, and workflows with zero API keys."""

from __future__ import annotations

from typing import Any

from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement
from airpilot.providers.base import ComputerUseProvider


class DemoProvider(ComputerUseProvider):
    """Non-destructive visual walkthrough demonstrating AirPilot's Skydive-style UX."""

    name = "demo"

    def is_available(self) -> bool:
        return True

    def active_model(self, escalate: bool = False) -> str:
        return "airpilot-demo-v1"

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
    ) -> AgentAction:
        step = len(history)
        if step == 0:
            return AgentAction(
                action=ActionType.HIGHLIGHT,
                x=320,
                y=260,
                width=360,
                height=180,
                color="#38BDF8",
                seconds=4.5,
                label="AirPilot Demo: Live Screen Focus",
                reason=f"Highlighting the active desktop area for goal: {goal[:60]}",
                provider=self.name,
                model=self.active_model(),
            )
        if step == 1:
            return AgentAction(
                action=ActionType.ANNOTATE,
                x=180,
                y=160,
                x2=490,
                y2=340,
                color="#A78BFA",
                seconds=4.5,
                label="Click-through overlay (hidden from AI vision!)",
                reason="Drawing an arrow callout without disturbing your mouse or apps.",
                provider=self.name,
                model=self.active_model(),
            )
        if step == 2 and mode != ControlMode.GUIDE:
            return AgentAction(
                action=ActionType.ASK_CONFIRM,
                label="Demo Safety Gate",
                text="This is a simulated confirmation prompt. Approve to finish the demo tour.",
                reason="Demonstrating human-in-the-loop safety confirmation before risky actions.",
                provider=self.name,
                model=self.active_model(),
            )
        return AgentAction(
            action=ActionType.DONE,
            label="Demo complete",
            text=(
                "Demo finished! AirPilot's command bar, click-through overlay, safety gate, "
                "and workflow recorder are ready. Add a Gemini, OpenAI, Anthropic, or custom "
                "API key in Settings to enable full autonomous desktop control."
            ),
            reason="Completed interactive visual demo.",
            provider=self.name,
            model=self.active_model(),
        )
