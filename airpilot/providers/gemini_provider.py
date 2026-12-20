"""Google Gemini computer-use provider using the official google-genai SDK."""

from __future__ import annotations

import base64
from typing import Any

from airpilot.core.config import ProviderConfig, SecretStore
from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement
from airpilot.providers.base import (
    ComputerUseProvider,
    build_system_prompt,
    format_history,
    parse_action_text,
)


class GeminiProvider(ComputerUseProvider):
    name = "gemini"

    def __init__(self, config: ProviderConfig, secrets: SecretStore) -> None:
        self.config = config
        self.secrets = secrets

    def is_available(self) -> bool:
        return self.config.enabled and self.secrets.has_key("gemini")

    def active_model(self, escalate: bool = False) -> str:
        if escalate and self.config.model:
            return self.config.model
        return self.config.fast_model or self.config.model or "gemini-4-hydrogen"

    def _client(self) -> Any:
        from google import genai  # type: ignore

        api_key = self.secrets.get("gemini")
        if not api_key:
            raise RuntimeError("Gemini API key not configured.")
        return genai.Client(api_key=api_key)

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
        from google.genai import types  # type: ignore

        model = self.active_model(escalate=escalate)
        client = self._client()
        system_prompt = build_system_prompt(os_name, mode, ui_elements, custom_tools_desc)
        user_text = (
            f"USER GOAL: {goal}\n"
            f"ACTIVE APP: {frame.active_app} — {frame.active_title}\n"
            f"SCREEN SIZE: {frame.source_rect.width}x{frame.source_rect.height}\n"
            f"RECENT STEPS:\n{format_history(history)}\n\n"
            "Respond ONLY with a valid JSON object matching the action schema."
        )

        response = client.models.generate_content(
            model=model,
            contents=[
                types.Part.from_bytes(data=frame.image_bytes, mime_type=frame.mime_type),
                user_text,
            ],
            config=types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=self.config.temperature,
                max_output_tokens=self.config.max_tokens,
                response_mime_type="application/json",
            ),
        )
        raw_text = getattr(response, "text", "") or ""
        if not raw_text and getattr(response, "candidates", None):
            parts = response.candidates[0].content.parts or []
            raw_text = "".join(getattr(p, "text", "") or "" for p in parts)
        if not raw_text:
            return AgentAction(
                action=ActionType.ERROR,
                reason="Gemini returned an empty response.",
                provider=self.name,
                model=model,
            )
        return parse_action_text(raw_text, provider=self.name, model=model)

    def test_connection(self) -> tuple[bool, str]:
        if not self.is_available():
            return False, "Gemini API key missing (or provider disabled)."
        try:
            client = self._client()
            model = self.active_model()
            resp = client.models.generate_content(model=model, contents="Reply with OK")
            txt = (getattr(resp, "text", "") or "OK").strip()[:40]
            return True, f"Gemini ({model}) ready: {txt}"
        except Exception as exc:
            return False, f"Gemini test failed: {exc}"
