"""Anthropic Claude computer-use provider using the official anthropic SDK."""

from __future__ import annotations

import base64
from typing import Any

from airpilot.core.config import ProviderConfig, SecretStore
from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement
from airpilot.providers.base import (
    DESKTOP_ACTION_SCHEMA,
    ComputerUseProvider,
    build_system_prompt,
    format_history,
    parse_action_text,
)


class AnthropicProvider(ComputerUseProvider):
    name = "anthropic"

    def __init__(self, config: ProviderConfig, secrets: SecretStore) -> None:
        self.config = config
        self.secrets = secrets

    def is_available(self) -> bool:
        return self.config.enabled and self.secrets.has_key("anthropic")

    def active_model(self, escalate: bool = False) -> str:
        if escalate and self.config.model:
            return self.config.model
        return self.config.fast_model or self.config.model or "claude-sonnet-5-5"

    def _client(self) -> Any:
        from anthropic import Anthropic  # type: ignore

        api_key = self.secrets.get("anthropic")
        if not api_key:
            raise RuntimeError("Anthropic API key not configured.")
        return Anthropic(api_key=api_key)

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
        model = self.active_model(escalate=escalate)
        client = self._client()
        b64 = base64.b64encode(frame.image_bytes).decode("ascii")
        system_prompt = build_system_prompt(os_name, mode, ui_elements, custom_tools_desc)
        user_text = (
            f"USER GOAL: {goal}\n"
            f"ACTIVE APP: {frame.active_app} — {frame.active_title}\n"
            f"SCREEN SIZE: {frame.source_rect.width}x{frame.source_rect.height}\n"
            f"RECENT STEPS:\n{format_history(history)}\n\n"
            "Use the desktop_action tool to emit the single best next step."
        )

        # Strip additionalProperties if strict tool validation complains on nested objects
        schema = {k: v for k, v in DESKTOP_ACTION_SCHEMA.items() if k != "additionalProperties"}

        response = client.messages.create(
            model=model,
            system=system_prompt,
            max_tokens=self.config.max_tokens,
            temperature=self.config.temperature,
            tools=[
                {
                    "name": "desktop_action",
                    "description": "Execute a single desktop, overlay, UI-element, shell, or tool action.",
                    "input_schema": schema,
                }
            ],
            tool_choice={"type": "tool", "name": "desktop_action"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": frame.mime_type,
                                "data": b64,
                            },
                        },
                        {"type": "text", "text": user_text},
                    ],
                }
            ],
        )

        text_chunks: list[str] = []
        for block in getattr(response, "content", []) or []:
            if getattr(block, "type", "") == "tool_use" and getattr(block, "name", "") == "desktop_action":
                payload = getattr(block, "input", {}) or {}
                action = AgentAction.from_dict(dict(payload))
                action.provider = self.name
                action.model = model
                return action
            if getattr(block, "type", "") == "text":
                text_chunks.append(getattr(block, "text", "") or "")

        if text_chunks:
            return parse_action_text("\n".join(text_chunks), provider=self.name, model=model)
        return AgentAction(
            action=ActionType.ERROR,
            reason="Anthropic returned no action.",
            provider=self.name,
            model=model,
        )

    def test_connection(self) -> tuple[bool, str]:
        if not self.is_available():
            return False, "Anthropic API key missing (or provider disabled)."
        try:
            client = self._client()
            model = self.active_model()
            resp = client.messages.create(
                model=model,
                max_tokens=16,
                messages=[{"role": "user", "content": "Reply with OK"}],
            )
            txt = ""
            for block in getattr(resp, "content", []) or []:
                if getattr(block, "type", "") == "text":
                    txt += getattr(block, "text", "")
            return True, f"Anthropic ({model}) ready: {txt.strip()[:40] or 'OK'}"
        except Exception as exc:
            return False, f"Anthropic test failed: {exc}"
