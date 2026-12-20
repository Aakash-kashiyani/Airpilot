"""OpenAI provider supporting the Responses API (gpt-6.1-terra / gpt-6.2-sol / gpt-6.3-astra) with Chat fallback."""

from __future__ import annotations

import base64
import json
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


class OpenAIProvider(ComputerUseProvider):
    name = "openai"

    def __init__(self, config: ProviderConfig, secrets: SecretStore) -> None:
        self.config = config
        self.secrets = secrets

    def is_available(self) -> bool:
        return self.config.enabled and self.secrets.has_key("openai")

    def active_model(self, escalate: bool = False) -> str:
        if escalate and self.config.model:
            return self.config.model
        return self.config.fast_model or self.config.model or "gpt-6.1-terra"

    def _client(self) -> Any:
        from openai import OpenAI  # type: ignore

        api_key = self.secrets.get("openai")
        if not api_key:
            raise RuntimeError("OpenAI API key not configured.")
        kwargs: dict[str, Any] = {"api_key": api_key}
        if self.config.base_url.strip():
            kwargs["base_url"] = self.config.base_url.strip()
        return OpenAI(**kwargs)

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
        data_url = f"data:{frame.mime_type};base64,{b64}"

        system_prompt = build_system_prompt(os_name, mode, ui_elements, custom_tools_desc)
        user_text = (
            f"USER GOAL: {goal}\n"
            f"ACTIVE APP: {frame.active_app} — {frame.active_title}\n"
            f"SCREEN SIZE: {frame.source_rect.width}x{frame.source_rect.height}\n"
            f"RECENT STEPS:\n{format_history(history)}\n\n"
            "Call desktop_action with the single best next step."
        )

        # Primary path: modern OpenAI Responses API
        if hasattr(client, "responses"):
            try:
                response = client.responses.create(
                    model=model,
                    instructions=system_prompt,
                    input=[
                        {
                            "role": "user",
                            "content": [
                                {"type": "input_text", "text": user_text},
                                {"type": "input_image", "image_url": data_url},
                            ],
                        }
                    ],
                    tools=[
                        {
                            "type": "function",
                            "name": "desktop_action",
                            "description": "Execute a single desktop, overlay, UI-element, shell, or tool action.",
                            "parameters": DESKTOP_ACTION_SCHEMA,
                            "strict": False,
                        }
                    ],
                    temperature=self.config.temperature,
                    max_output_tokens=self.config.max_tokens,
                )
                for item in getattr(response, "output", []) or []:
                    if getattr(item, "type", "") == "function_call" and getattr(item, "name", "") == "desktop_action":
                        args = json.loads(getattr(item, "arguments", "{}") or "{}")
                        action = AgentAction.from_dict(args)
                        action.provider = self.name
                        action.model = model
                        return action
                out_text = getattr(response, "output_text", "") or ""
                if out_text:
                    return parse_action_text(out_text, provider=self.name, model=model)
            except Exception as exc:
                # Fall back to chat.completions only if endpoint rejects Responses API
                err_low = str(exc).lower()
                if "not found" not in err_low and "unsupported" not in err_low and "404" not in err_low:
                    raise

        # Fallback path: Chat Completions API
        completion = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {"type": "image_url", "image_url": {"url": data_url}},
                    ],
                },
            ],
            tools=[
                {
                    "type": "function",
                    "function": {
                        "name": "desktop_action",
                        "description": "Execute a single desktop, overlay, UI-element, shell, or tool action.",
                        "parameters": DESKTOP_ACTION_SCHEMA,
                    },
                }
            ],
            tool_choice={"type": "function", "function": {"name": "desktop_action"}},
            temperature=self.config.temperature,
            max_tokens=self.config.max_tokens,
        )
        msg = completion.choices[0].message
        if msg.tool_calls:
            args = json.loads(msg.tool_calls[0].function.arguments or "{}")
            action = AgentAction.from_dict(args)
            action.provider = self.name
            action.model = model
            return action
        if msg.content:
            return parse_action_text(msg.content, provider=self.name, model=model)
        return AgentAction(action=ActionType.ERROR, reason="OpenAI returned no action.", provider=self.name, model=model)

    def test_connection(self) -> tuple[bool, str]:
        if not self.is_available():
            return False, "OpenAI API key missing (or provider disabled)."
        try:
            client = self._client()
            model = self.active_model()
            if hasattr(client, "responses"):
                resp = client.responses.create(model=model, input="Reply with OK")
                txt = (getattr(resp, "output_text", "") or "OK").strip()[:40]
            else:
                resp = client.chat.completions.create(
                    model=model, messages=[{"role": "user", "content": "Reply with OK"}], max_tokens=16
                )
                txt = (resp.choices[0].message.content or "OK").strip()[:40]
            return True, f"OpenAI ({model}) ready: {txt}"
        except Exception as exc:
            return False, f"OpenAI test failed: {exc}"
