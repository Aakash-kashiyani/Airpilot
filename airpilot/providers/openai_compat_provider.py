"""Universal OpenAI-compatible vision/UI provider (OpenRouter, Groq, DeepSeek, vLLM, LM Studio, Ollama)."""

from __future__ import annotations

import base64
import io
import re
import time
from typing import Any

import httpx
from PIL import Image

from airpilot.core.config import ProviderConfig, SecretStore
from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement
from airpilot.providers.base import (
    ComputerUseProvider,
    build_compact_vision_prompt,
    build_system_prompt,
    format_history,
    parse_action_text,
)
from airpilot.providers.ollama_helper import is_ollama_url, model_supports_vision


class OpenAICompatProvider(ComputerUseProvider):
    def __init__(self, config: ProviderConfig, secrets: SecretStore, provider_name: str = "compat") -> None:
        self.name = provider_name
        self.config = config
        self.secrets = secrets
        self._vision_cache: dict[tuple[str, str], bool] = {}
        self._http = httpx.Client(timeout=90.0)

    def _ollama_chat_endpoint(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/v1"):
            base = base[:-3]
        return f"{base}/api/chat"

    def warm_up_async(self) -> None:
        """Pre-load local Ollama model with compact 2048 ctx into GPU VRAM so first action is fast."""
        if not self.is_available() or not is_ollama_url(self.config.base_url):
            return
        import threading

        def _ping() -> None:
            try:
                self._http.post(
                    self._ollama_chat_endpoint(),
                    headers=self._headers(),
                    json={
                        "model": self.active_model(),
                        "stream": False,
                        "options": {"num_ctx": 2048, "num_predict": 1},
                        "keep_alive": "30m",
                        "messages": [{"role": "user", "content": "ok"}],
                    },
                    timeout=30.0,
                )
            except Exception:
                pass

        threading.Thread(target=_ping, daemon=True, name="airpilot-ollama-warmup").start()

    def is_available(self) -> bool:
        if not self.config.enabled or not self.config.base_url.strip():
            return False
        low = self.config.base_url.lower()
        is_local = any(host in low for host in ("localhost", "127.0.0.1", "0.0.0.0"))
        return is_local or self.secrets.has_key(self.name)

    def active_model(self, escalate: bool = False) -> str:
        if escalate and self.config.model:
            return self.config.model
        return self.config.fast_model or self.config.model or ("airpilot-pilot" if is_ollama_url(self.config.base_url) else "openrouter/free")

    def supports_vision(self, model: str | None = None) -> bool:
        chosen = model or self.active_model()
        key = (self.config.base_url.strip(), chosen)
        if key not in self._vision_cache:
            self._vision_cache[key] = model_supports_vision(key[0], chosen)
        return self._vision_cache[key]

    def _endpoint(self) -> str:
        base = self.config.base_url.strip().rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        key = self.secrets.get(self.name)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    @staticmethod
    def _parse_retry_after_s(resp: httpx.Response) -> float | None:
        raw_hdr = resp.headers.get("retry-after")
        if raw_hdr:
            try:
                return max(0.5, float(raw_hdr))
            except ValueError:
                pass
        m = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)s", resp.text or "", flags=re.IGNORECASE)
        if m:
            try:
                return max(0.5, float(m.group(1)))
            except ValueError:
                pass
        return None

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
        learned_hints: str = "",
    ) -> AgentAction:
        model = self.active_model(escalate=escalate)
        use_vision = self.supports_vision(model)
        is_groq = "groq.com" in self.config.base_url.lower()
        ui_subset = ui_elements[:14] if is_groq else ui_elements
        system_prompt = build_system_prompt(
            os_name,
            mode,
            ui_subset,
            custom_tools_desc,
            learned_hints=learned_hints,
            source_rect=frame.source_rect,
        )
        if not use_vision:
            system_prompt += (
                "\n\nNOTE: TEXT+UI-TREE ONLY (no image attached). "
                "Do NOT guess pixel coordinates. Use 'open_app', 'hotkey', 'key', 'type', 'ui_click', 'shell', or 'done'."
            )
        user_text = (
            f"GOAL: {goal}\n"
            f"ACTIVE: {frame.active_app} — {frame.active_title[:64]}\n"
            f"RECENT:\n{format_history(history, max_items=4 if is_groq else 6)}\n"
            "Return ONE valid JSON object (0..1000 coords)."
        )

        if use_vision:
            img_bytes = frame.image_bytes
            if is_groq and frame.frame_width > 1024:
                # Groq free tier enforces 8,000 TPM; 1024px @ q72 cuts image tokens ~60% while staying UI-sharp.
                try:
                    with Image.open(io.BytesIO(frame.image_bytes)) as im:
                        new_h = max(1, int(round(im.height * (1024.0 / im.width))))
                        resized = im.convert("RGB").resize((1024, new_h), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        resized.save(buf, format="JPEG", quality=72, optimize=True)
                        img_bytes = buf.getvalue()
                except Exception:
                    pass
            b64 = base64.b64encode(img_bytes).decode("ascii")
        else:
            b64 = ""

        if is_ollama_url(self.config.base_url):
            # Native Ollama /api/chat with compact 2048 ctx + clean prompt (prevents 4B VLM click/alt+tab loops!).
            ollama_sys = (
                build_compact_vision_prompt(os_name, mode, ui_elements, source_rect=frame.source_rect)
                if use_vision
                else (
                    system_prompt
                    + "\n\nNOTE: TEXT+UI-TREE ONLY (no image attached). "
                    "Do NOT guess pixel coordinates. Use 'open_app', 'hotkey', 'key', 'type', 'ui_click', 'shell', or 'done'."
                )
            )
            msg: dict[str, Any] = {"role": "user", "content": f"USER: {goal}\nACTIVE: {frame.active_app} — {frame.active_title[:64]}\nRECENT:\n{format_history(history, max_items=4)}"}
            if use_vision and b64:
                msg["images"] = [b64]
            messages = [{"role": "system", "content": ollama_sys}, msg]
            payload: dict[str, Any] = {
                "model": model,
                "stream": False,
                "format": "json",
                "keep_alive": "30m",
                "options": {"num_ctx": 2048, "num_predict": 110, "temperature": 0.0},
                "messages": messages,
            }
            resp = self._http.post(self._ollama_chat_endpoint(), headers=self._headers(), json=payload)
            if resp.status_code >= 400 and use_vision:
                self._vision_cache[(self.config.base_url.strip(), model)] = False
                msg.pop("images", None)
                resp = self._http.post(self._ollama_chat_endpoint(), headers=self._headers(), json=payload)
            resp.raise_for_status()
            data = resp.json()
            content = (data.get("message") or {}).get("content", "")
            action = parse_action_text(str(content), provider=self.name, model=model)
            if action.action == ActionType.OPEN_APP and not action.text.strip():
                retry_payload = dict(payload)
                retry_payload["messages"] = list(payload["messages"]) + [
                    {"role": "assistant", "content": str(content)},
                    {
                        "role": "user",
                        "content": 'open_app had empty text. Output valid JSON with non-empty app/URL in "text", e.g. {"action":"open_app","text":"chrome","label":"Chrome","reason":"Open Chrome"}',
                    },
                ]
                r2 = self._http.post(self._ollama_chat_endpoint(), headers=self._headers(), json=retry_payload, timeout=60.0)
                if r2.status_code < 400:
                    c2 = (r2.json().get("message") or {}).get("content", "")
                    if c2:
                        action = parse_action_text(str(c2), provider=self.name, model=model)
            elif action.action in {
                ActionType.CLICK,
                ActionType.DOUBLE_CLICK,
                ActionType.RIGHT_CLICK,
                ActionType.MIDDLE_CLICK,
                ActionType.MOVE,
            } and (action.x is None or action.y is None):
                retry_payload = dict(payload)
                retry_payload["messages"] = list(payload["messages"]) + [
                    {"role": "assistant", "content": str(content)},
                    {
                        "role": "user",
                        "content": 'Your JSON omitted x or y. Output ONLY JSON with integer x,y (0..1000): {"action":"click","x":500,"y":500,"label":"Click","reason":"Click target"}',
                    },
                ]
                r2 = self._http.post(self._ollama_chat_endpoint(), headers=self._headers(), json=retry_payload, timeout=60.0)
                if r2.status_code < 400:
                    c2 = (r2.json().get("message") or {}).get("content", "")
                    if c2:
                        action = parse_action_text(str(c2), provider=self.name, model=model)
            return action

        if use_vision:
            data_url = f"data:{frame.mime_type};base64,{b64}"
            user_content: Any = [
                {"type": "text", "text": user_text},
                {"type": "image_url", "image_url": {"url": data_url}},
            ]
        else:
            user_content = user_text

        payload = {
            "model": model,
            "temperature": self.config.temperature,
            "max_tokens": min(240 if is_groq else 700, self.config.max_tokens),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        resp = self._http.post(self._endpoint(), headers=self._headers(), json=payload)
        if resp.status_code == 429:
            retry_s = self._parse_retry_after_s(resp)
            if retry_s is not None and retry_s <= 12.0:
                time.sleep(retry_s + 0.25)
                resp = self._http.post(self._endpoint(), headers=self._headers(), json=payload)
            else:
                hint = f" retry_after={retry_s:.1f}s" if retry_s is not None else ""
                raise RuntimeError(f"429 rate_limit_exceeded{hint}: {resp.text[:160]}")
        resp.raise_for_status()
        data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            return AgentAction(
                action=ActionType.ERROR,
                reason="Empty response from compatible endpoint.",
                provider=self.name,
                model=model,
            )
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
        return parse_action_text(str(content), provider=self.name, model=model)

    def test_connection(self) -> tuple[bool, str]:
        if not self.is_available():
            return False, "Compatible endpoint disabled, missing base URL, or missing API key."
        try:
            model = self.active_model()
            vision = self.supports_vision(model)
            payload = {
                "model": model,
                "max_tokens": 16,
                "messages": [{"role": "user", "content": "Reply with OK"}],
            }
            resp = self._http.post(self._endpoint(), headers=self._headers(), json=payload, timeout=20.0)
            resp.raise_for_status()
            data = resp.json()
            txt = data.get("choices", [{}])[0].get("message", {}).get("content", "OK")
            mode_tag = "vision+UI" if vision else "UI-tree only"
            return True, f"Connected ({model}, {mode_tag}): {str(txt).strip()[:40]}"
        except Exception as exc:
            return False, f"Custom endpoint test failed: {exc}"
