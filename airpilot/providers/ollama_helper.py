"""Local Ollama discovery and model capability (vision vs text-only) inspection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

VISION_NAME_HINTS = (
    "airpilot-pilot",
    "vl",
    "vision",
    "llava",
    "moondream",
    "minicpm-v",
    "pixtral",
    "gemma3",
    "gemma-3",
    "gemma4",
    "molmo",
    "internvl",
    "bakllava",
)

NON_VISION_HINTS = (
    "gpt-oss",
    "allam",
    "prompt-guard",
    "deepseek-chat",
    "deepseek-r1",
    "deepseek-reasoner",
)


@dataclass(slots=True)
class OllamaModelInfo:
    name: str
    size_bytes: int
    has_vision: bool
    has_tools: bool


def _ollama_origin(base_url: str) -> str | None:
    raw = (base_url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return None
    if parsed.port == 11434 or "ollama" in raw.lower():
        return f"{parsed.scheme}://{parsed.netloc}"
    return None


def is_ollama_url(base_url: str) -> bool:
    return _ollama_origin(base_url) is not None


def list_ollama_models(base_url: str = "http://localhost:11434", timeout_s: float = 2.5) -> list[OllamaModelInfo]:
    origin = _ollama_origin(base_url) or base_url.rstrip("/").removesuffix("/v1")
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.get(f"{origin}/api/tags")
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return []

    results: list[OllamaModelInfo] = []
    for item in data.get("models") or []:
        name = str(item.get("name") or item.get("model") or "").strip()
        if not name:
            continue
        caps = [str(c).lower() for c in (item.get("capabilities") or [])]
        low = name.lower()
        has_vision = ("vision" in caps) or any(hint in low for hint in VISION_NAME_HINTS)
        has_tools = "tools" in caps
        results.append(
            OllamaModelInfo(
                name=name,
                size_bytes=int(item.get("size") or 0),
                has_vision=has_vision,
                has_tools=has_tools,
            )
        )
    return results


def model_supports_vision(base_url: str, model: str, timeout_s: float = 2.0) -> bool:
    """Best-effort check whether an Ollama/compat model supports image inputs."""
    low = (model or "").lower()
    if any(hint in low for hint in NON_VISION_HINTS):
        return False
    if any(hint in low for hint in VISION_NAME_HINTS):
        return True
    origin = _ollama_origin(base_url)
    if origin is None:
        # Assume non-Ollama OpenAI-compatible vision endpoints accept image inputs.
        return True
    try:
        with httpx.Client(timeout=timeout_s) as client:
            resp = client.post(f"{origin}/api/show", json={"name": model})
            if resp.status_code == 200:
                info: dict[str, Any] = resp.json()
                caps = [str(c).lower() for c in (info.get("capabilities") or [])]
                if "vision" in caps:
                    return True
                families = [str(f).lower() for f in ((info.get("details") or {}).get("families") or [])]
                if any("clip" in f or "vision" in f or "vl" in f for f in families):
                    return True
                return False
    except Exception:
        pass
    return False


def pick_best_ollama_models(base_url: str = "http://localhost:11434") -> tuple[str | None, str | None, bool]:
    """Return (primary_model, fast_model, has_vision) from locally installed Ollama models."""
    models = list_ollama_models(base_url)
    if not models:
        return None, None, False
    vision_models = [m for m in models if m.has_vision]
    if vision_models:
        # Prefer qwen3-vl:4b-instruct (2-6px exact, 0.35s 100% GPU on 4GB VRAM), then other qwen3-vl instruct models.
        def _rank(m: OllamaModelInfo) -> tuple[int, int, int, int]:
            low = m.name.lower()
            is_4b = 0 if "qwen3-vl:4b-instruct" in low else 1
            is_instruct = 0 if "instruct" in low else 1
            is_qwen3 = 0 if "qwen3-vl" in low else 1
            return (is_4b, is_instruct, is_qwen3, m.size_bytes)

        vision_models.sort(key=_rank)
        chosen = vision_models[0].name
        return chosen, chosen, True
    # Fallback to installed text+tools models (use UI Automation tree instead of images).
    text_models = sorted(models, key=lambda m: (0 if "qwen2.5:7b" in m.name.lower() else 1, -m.size_bytes))
    chosen = text_models[0].name
    fast = text_models[-1].name
    return chosen, fast, False
