"""Persistent configuration and keyring-backed API secret storage."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from airpilot.core.models import CaptureScope, ControlMode

APP_DIR = Path(os.environ.get("AIRPILOT_HOME", Path.home() / ".airpilot"))
CONFIG_PATH = APP_DIR / "config.json"
KEYRING_SERVICE = "airpilot-desktop"

PROVIDER_ENV_KEYS: dict[str, tuple[str, ...]] = {
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "groq": ("GROQ_API_KEY",),
    "compat": ("AIRPILOT_COMPAT_API_KEY", "OPENROUTER_API_KEY", "DEEPSEEK_API_KEY"),
    "ollama": (),
}


@dataclass
class ProviderConfig:
    enabled: bool = True
    api_key_in_keyring: bool = False
    base_url: str = ""
    model: str = ""
    fast_model: str = ""
    live_model: str = ""
    voice: str = ""
    temperature: float = 0.1
    max_tokens: int = 1024


@dataclass
class VoiceConfig:
    enabled: bool = True
    live_provider: str = "auto"  # "auto" | "gemini" | "openai" | "local" | "off"
    auto_start_voice: bool = False
    local_stt_model: str = "base"
    local_language: str = "auto"  # "auto" (all 99+ languages) or ISO code like "en", "hi", "es"
    local_silence_seconds: float = 0.55
    input_device: int | None = None
    output_device: int | None = None
    sample_rate_in: int = 16000
    sample_rate_out: int = 24000
    barge_in_enabled: bool = True
    vad_threshold: float = 0.003
    speak_replies: bool = True
    groq_stt_enabled: bool = True
    groq_stt_model: str = "whisper-large-v3"
    gemini_voice: str = "Puck"
    openai_voice: str = "alloy"


@dataclass
class SafetyConfig:
    mode: str = ControlMode.AUTONOMOUS.value
    mouse_hijack_enabled: bool = True
    mouse_hijack_pixels: int = 32
    max_steps_per_task: int = 40
    confirm_shell: bool = True
    confirm_high_risk: bool = True
    confirm_medium_risk: bool = True
    blocked_apps: list[str] = field(
        default_factory=lambda: [
            "1password",
            "bitwarden",
            "keepass",
            "keychain access",
            "lastpass",
            "credential manager",
        ]
    )
    allowed_apps: list[str] = field(default_factory=list)  # empty = allow all non-blocked
    save_audit_log: bool = True
    save_audit_screenshots: bool = False


@dataclass
class CaptureConfig:
    scope: str = CaptureScope.MONITOR.value
    monitor_index: int = 1
    max_width: int = 1440
    jpeg_quality: int = 82
    live_fps: float = 1.0
    diff_threshold: float = 0.015  # skip identical frames
    exclude_overlay_from_capture: bool = True
    include_ui_tree: bool = True
    ui_tree_max_elements: int = 60


@dataclass
class HotkeyConfig:
    toggle_bar: str = "<ctrl>+<space>"
    emergency_stop: str = "<esc>"
    pause_resume: str = "<ctrl>+<shift>+p"
    push_to_talk: str = "<ctrl>+<shift>+v"
    pick_region: str = "<ctrl>+<shift>+r"


@dataclass
class AirPilotConfig:
    active_provider: str = "auto"  # "auto" | "gemini" | "openai" | "anthropic" | "groq" | "compat" | "ollama" | "demo"
    fallback_order: list[str] = field(default_factory=lambda: ["gemini", "openai", "anthropic", "groq", "compat", "ollama"])
    smart_escalation: bool = True  # escalate from fast_model -> flagship model after repeated failures
    escalation_failures: int = 2
    overlay_enabled: bool = True
    minimal_cursor_mode: bool = True  # Show ONLY the glowing cursor/orb (no bulky command bar)
    show_ai_cursor: bool = True
    show_border_glow: bool = False
    step_delay_ms: int = 15
    typing_mode: str = "auto"  # "auto" | "unicode" | "clipboard"
    action_speed: str = "balanced"  # "deliberate" | "balanced" | "fast"
    custom_tools_path: str = str(APP_DIR / "tools.json")
    providers: dict[str, ProviderConfig] = field(
        default_factory=lambda: {
            "gemini": ProviderConfig(
                model="gemini-4-hydrogen",
                fast_model="gemini-3.8-flash",
                live_model="gemini-live-duplex-1",
                voice="Puck",
            ),
            "openai": ProviderConfig(
                model="gpt-6.1-terra",
                fast_model="gpt-6.1-terra",
                live_model="gpt-realtime-2.1",
                voice="alloy",
            ),
            "anthropic": ProviderConfig(
                model="claude-sonnet-5-5",
                fast_model="claude-sonnet-5-5",
                live_model="",
            ),
            "groq": ProviderConfig(
                enabled=True,
                base_url="https://api.groq.com/openai/v1",
                model="qwen/qwen3.8-27b",
                fast_model="qwen/qwen3.8-27b",
            ),
            "compat": ProviderConfig(
                enabled=False,
                base_url="https://openrouter.ai/api/v1",
                model="openrouter/free",
                fast_model="openrouter/free",
            ),
            "ollama": ProviderConfig(
                enabled=True,
                base_url="http://localhost:11434/v1",
                model="airpilot-pilot",
                fast_model="airpilot-pilot",
            ),
        }
    )
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    safety: SafetyConfig = field(default_factory=SafetyConfig)
    capture: CaptureConfig = field(default_factory=CaptureConfig)
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AirPilotConfig:
        defaults = cls()
        providers: dict[str, ProviderConfig] = {}
        raw_providers = data.get("providers") or {}
        for name, default_pc in defaults.providers.items():
            merged = asdict(default_pc)
            if isinstance(raw_providers.get(name), dict):
                merged.update(raw_providers[name])
            providers[name] = ProviderConfig(**{k: v for k, v in merged.items() if k in asdict(default_pc)})
        for name, extra in raw_providers.items():
            if name not in providers and isinstance(extra, dict):
                providers[name] = ProviderConfig(**{k: v for k, v in extra.items() if k in asdict(ProviderConfig())})

        voice = _merge_dc(VoiceConfig, data.get("voice"))
        safety = _merge_dc(SafetyConfig, data.get("safety"))
        capture = _merge_dc(CaptureConfig, data.get("capture"))
        hotkeys = _merge_dc(HotkeyConfig, data.get("hotkeys"))

        return cls(
            active_provider=str(data.get("active_provider", defaults.active_provider)),
            fallback_order=list(data.get("fallback_order", defaults.fallback_order)),
            smart_escalation=bool(data.get("smart_escalation", defaults.smart_escalation)),
            escalation_failures=int(data.get("escalation_failures", defaults.escalation_failures)),
            overlay_enabled=bool(data.get("overlay_enabled", defaults.overlay_enabled)),
            minimal_cursor_mode=bool(data.get("minimal_cursor_mode", defaults.minimal_cursor_mode)),
            show_ai_cursor=bool(data.get("show_ai_cursor", defaults.show_ai_cursor)),
            show_border_glow=bool(data.get("show_border_glow", defaults.show_border_glow)),
            step_delay_ms=int(data.get("step_delay_ms", defaults.step_delay_ms)),
            typing_mode=str(data.get("typing_mode", defaults.typing_mode)),
            action_speed=str(data.get("action_speed", defaults.action_speed)),
            custom_tools_path=str(data.get("custom_tools_path", defaults.custom_tools_path)),
            providers=providers,
            voice=voice,
            safety=safety,
            capture=capture,
            hotkeys=hotkeys,
        )


def _merge_dc(dc_cls: type[Any], raw: Any) -> Any:
    obj = dc_cls()
    base = asdict(obj)
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in base:
                base[key] = value
    return dc_cls(**base)


class SecretStore:
    """Stores API keys in the OS keyring (with environment variable override and in-memory cache)."""

    def __init__(self, use_keyring: bool = True) -> None:
        self._use_keyring = use_keyring
        self._memory: dict[str, str] = {}
        self._keyring_available = False
        self._keyring = None
        if use_keyring:
            try:
                import keyring  # type: ignore

                self._keyring = keyring
                self._keyring_available = True
            except Exception:
                self._keyring_available = False

    def get(self, provider: str) -> str:
        # 1. Explicit runtime override
        if self._memory.get(provider):
            return self._memory[provider]
        # 2. OS keyring
        if self._keyring_available and self._keyring is not None:
            try:
                val = self._keyring.get_password(KEYRING_SERVICE, provider)
                if val:
                    return val
            except Exception:
                pass
        # 3. Environment variables
        for env_key in PROVIDER_ENV_KEYS.get(provider, ()):
            val = os.environ.get(env_key, "").strip()
            if val:
                return val
        return ""

    def set(self, provider: str, secret: str) -> bool:
        secret = secret.strip()
        if not secret:
            self.delete(provider)
            return True
        self._memory[provider] = secret
        if self._keyring_available and self._keyring is not None:
            try:
                self._keyring.set_password(KEYRING_SERVICE, provider, secret)
                return True
            except Exception:
                return False
        return False

    def delete(self, provider: str) -> None:
        self._memory.pop(provider, None)
        if self._keyring_available and self._keyring is not None:
            try:
                self._keyring.delete_password(KEYRING_SERVICE, provider)
            except Exception:
                pass

    def has_key(self, provider: str) -> bool:
        return bool(self.get(provider))

    @property
    def keyring_available(self) -> bool:
        return self._keyring_available


def ensure_app_dirs() -> Path:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    (APP_DIR / "workflows").mkdir(parents=True, exist_ok=True)
    (APP_DIR / "audit").mkdir(parents=True, exist_ok=True)
    return APP_DIR


def load_config(path: Path | None = None) -> AirPilotConfig:
    target = path or CONFIG_PATH
    if not target.exists():
        return AirPilotConfig()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return AirPilotConfig.from_dict(data)
    except Exception:
        pass
    return AirPilotConfig()


def save_config(cfg: AirPilotConfig, path: Path | None = None) -> Path:
    target = path or CONFIG_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(cfg.to_dict(), indent=2), encoding="utf-8")
    return target
