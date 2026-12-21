"""Smart multi-provider router with automatic best-available selection, escalation, and failover."""

from __future__ import annotations

import re
import time
from typing import Any

from airpilot.core.config import AirPilotConfig, SecretStore
from airpilot.core.models import ActionType, AgentAction, ControlMode, FramePacket, UIElement
from airpilot.providers.anthropic_provider import AnthropicProvider
from airpilot.providers.base import ComputerUseProvider
from airpilot.providers.demo_provider import DemoProvider
from airpilot.providers.gemini_provider import GeminiProvider
from airpilot.providers.ollama_helper import list_ollama_models
from airpilot.providers.openai_compat_provider import OpenAICompatProvider
from airpilot.providers.openai_provider import OpenAIProvider


class ProviderRouter:
    """Routes desktop-control calls to the best configured provider with seamless failover + cooldown."""

    def __init__(self, config: AirPilotConfig, secrets: SecretStore) -> None:
        self.config = config
        self.secrets = secrets
        self.providers: dict[str, ComputerUseProvider] = {}
        self._cooldown_until: dict[str, float] = {}
        self._rate_limit_until: dict[str, float] = {}
        self.rebuild()

    def rebuild(self) -> None:
        self.providers = {
            "gemini": GeminiProvider(self.config.providers["gemini"], self.secrets),
            "openai": OpenAIProvider(self.config.providers["openai"], self.secrets),
            "anthropic": AnthropicProvider(self.config.providers["anthropic"], self.secrets),
            "groq": OpenAICompatProvider(self.config.providers["groq"], self.secrets, provider_name="groq"),
            "compat": OpenAICompatProvider(self.config.providers["compat"], self.secrets, provider_name="compat"),
            "ollama": OpenAICompatProvider(self.config.providers["ollama"], self.secrets, provider_name="ollama"),
            "demo": DemoProvider(),
        }
        self._cooldown_until.clear()
        self._rate_limit_until.clear()

    def _is_in_cooldown(self, name: str) -> bool:
        return time.monotonic() < self._cooldown_until.get(name, 0.0)

    def _is_provider_ready(self, name: str) -> bool:
        prov = self.providers.get(name)
        if not prov or not prov.is_available():
            return False
        if name == "ollama":
            # Only treat Ollama as auto-available if its server responds with >= 1 model
            return bool(list_ollama_models(self.config.providers["ollama"].base_url, timeout_s=0.6))
        return True

    def available_names(self) -> list[str]:
        return [name for name in self.config.fallback_order if self._is_provider_ready(name)]

    def candidate_chain(self) -> list[ComputerUseProvider]:
        choice = self.config.active_provider.lower().strip()
        if choice == "demo":
            return [self.providers["demo"]]
        if choice != "auto" and choice in self.providers:
            primary = self.providers[choice]
            chain = [primary] if (primary.is_available() and not self._is_in_cooldown(choice)) else []
            for name in self.config.fallback_order:
                if name != choice and name in self.providers and not self._is_in_cooldown(name) and self.providers[name].is_available():
                    chain.append(self.providers[name])
            return chain or [primary]

        chain = [
            self.providers[n]
            for n in self.config.fallback_order
            if n in self.providers and not self._is_in_cooldown(n) and self.providers[n].is_available()
        ]
        if not chain:
            return [self.providers["demo"]]
        return chain

    def active_label(self) -> str:
        chain = self.candidate_chain()
        if not chain:
            return "No Provider"
        p = chain[0]
        return f"{p.name}:{p.active_model()}"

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
        chain = self.candidate_chain()
        now = time.monotonic()
        # Never abandon smart cloud AI onto tiny 2B Ollama just because Groq paused <=11s for a 429 token refill!
        cloud_ready = any(
            id(p) and (k := next((n for n, v in self.providers.items() if v is p), p.name)) not in {"ollama", "demo"}
            for p in chain
        )
        if not cloud_ready and self._rate_limit_until:
            soonest = min(
                ((n, ts - now) for n, ts in self._rate_limit_until.items() if n in self.providers and self.providers[n].is_available()),
                key=lambda item: item[1],
                default=None,
            )
            if soonest is not None and 0.0 < soonest[1] <= 11.0:
                time.sleep(soonest[1] + 0.15)
                self._cooldown_until.pop(soonest[0], None)
                self._rate_limit_until.pop(soonest[0], None)
                chain = self.candidate_chain()

        errors: list[str] = []
        name_by_obj = {id(v): k for k, v in self.providers.items()}
        waited_rl: set[str] = set()
        idx = 0
        while idx < len(chain):
            provider = chain[idx]
            slot = name_by_obj.get(id(provider), provider.name)
            idx += 1

            # Before falling back to weak local/demo providers, wait briefly if a cloud model only had a short 429 pause!
            if slot in {"ollama", "demo"} and self._rate_limit_until:
                now_t = time.monotonic()
                soonest = min(
                    (
                        (n, ts - now_t)
                        for n, ts in self._rate_limit_until.items()
                        if n not in waited_rl and n in self.providers and self.providers[n].is_available()
                    ),
                    key=lambda item: item[1],
                    default=None,
                )
                if soonest is not None and soonest[1] <= 18.0:
                    waited_rl.add(soonest[0])
                    if soonest[1] > 0.0:
                        time.sleep(soonest[1] + 0.25)
                    self._cooldown_until.pop(soonest[0], None)
                    self._rate_limit_until.pop(soonest[0], None)
                    chain.insert(idx - 1, self.providers[soonest[0]])
                    idx -= 1
                    continue

            if not provider.is_available() and slot != "demo":
                errors.append(f"{slot}: not configured")
                continue

            try:
                kwargs: dict[str, Any] = {}
                if learned_hints and slot in {"groq", "compat", "ollama"}:
                    kwargs["learned_hints"] = learned_hints
                act = provider.next_action(
                    goal=goal,
                    frame=frame,
                    history=history,
                    mode=mode,
                    os_name=os_name,
                    ui_elements=ui_elements,
                    custom_tools_desc=custom_tools_desc,
                    escalate=escalate,
                    **kwargs,
                )
                self._rate_limit_until.pop(slot, None)
                return act
            except Exception as exc:
                err_msg = str(exc)
                low_err = err_msg.lower()
                is_429 = "429" in low_err or "rate_limit" in low_err or "rate limit" in low_err
                errors.append(f"{slot}: {err_msg}")
                if slot not in {"ollama", "demo"}:
                    wait_s = self._cooldown_seconds_for_error(err_msg)
                    until = time.monotonic() + wait_s
                    self._cooldown_until[slot] = until
                    if is_429:
                        self._rate_limit_until[slot] = until
                continue

        return AgentAction(
            action=ActionType.ERROR,
            reason="All configured providers failed — " + " | ".join(errors),
            provider="router",
        )

    @staticmethod
    def _cooldown_seconds_for_error(err_msg: str) -> float:
        low = err_msg.lower()
        if any(tok in low for tok in ("401", "402", "403", "depleted", "insufficient", "invalid_api_key", "quota")):
            return 120.0
        if "429" in low or "rate_limit" in low or "rate limit" in low:
            m = re.search(r"retry_after=([0-9]+(?:\.[0-9]+)?)", low)
            if not m:
                m = re.search(r"try again in\s+([0-9]+(?:\.[0-9]+)?)s", low)
            if m:
                try:
                    return max(3.0, min(15.0, float(m.group(1)) + 0.5))
                except ValueError:
                    pass
            return 8.0
        if any(tok in low for tok in ("404", "500", "502", "503", "504")):
            return 45.0
        return 20.0
