"""Static LLM provider presets and backward-compatible alias mapping.

The cloud Vision LLM catalog is intentionally kept minimal:

* ``modelbest`` -- the default/recommended channel (OpenBMB ModelBest open platform,
  OpenAI-compatible ``/v1/chat/completions``).  Credentials come from
  ``MODELBEST_API_KEY`` / ``MODELBEST_MODEL_ID``.
* ``openai_compatible`` -- the only surviving legacy entry, a free-form custom
  OpenAI-compatible endpoint for self-hosted gateways / Ollama / aggregators.

Local engines (PaddleOCR, MiniCPM-OCR-Jev GGUF) are NOT presets here: they are
handled by ``app.services.ocr_service`` and ``app.services.jev_service`` and are
reported through ``GET /api/settings/local-engines``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

ProviderCategory = Literal["recommended", "domestic", "global", "custom"]
ProviderProtocol = Literal["openai_compatible", "anthropic"]

MODELBEST_BASE_URL = "https://api.modelbest.cn/v1"
MODELBEST_DOCS_URL = "https://platform.modelbest.cn/"
MODELBEST_DEFAULT_MODEL = "MiniCPM-V-4.7-35B-A3B"


@dataclass(frozen=True)
class ProviderPreset:
    """Static definition of an LLM provider preset."""

    id: str
    name: str
    category: ProviderCategory
    protocol: ProviderProtocol
    base_url: str
    docs_url: str
    default_model: str
    models: tuple[dict[str, Any], ...]
    supports_vision: bool
    recommended: bool = False
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "protocol": self.protocol,
            "base_url": self.base_url,
            "docs_url": self.docs_url,
            "default_model": self.default_model,
            "models": [dict(m) for m in self.models],
            "supports_vision": self.supports_vision,
            "recommended": self.recommended,
            "description": self.description,
        }


# Single static preset registry.  Only ModelBest + custom are exposed.
PROVIDER_PRESETS: tuple[ProviderPreset, ...] = (
    ProviderPreset(
        id="modelbest",
        name="ModelBest 面壁智能",
        category="recommended",
        protocol="openai_compatible",
        base_url=MODELBEST_BASE_URL,
        docs_url=MODELBEST_DOCS_URL,
        default_model=MODELBEST_DEFAULT_MODEL,
        models=(
            {
                "id": "MiniCPM-V-4.7-35B-A3B",
                "name": "MiniCPM-V 4.7 35B-A3B (视觉推荐)",
                "vision": True,
            },
            {
                "id": "MiniCPM-V-4.7-1B",
                "name": "MiniCPM-V 4.7 1B (端侧轻量)",
                "vision": True,
            },
            {
                "id": "MiniCPM-OCR-1.0",
                "name": "MiniCPM-OCR 1.0 (文档解析)",
                "vision": True,
            },
            {
                "id": "MiniCPM-OCR-Jev",
                "name": "MiniCPM-OCR-Jev (质量评估)",
                "vision": True,
            },
            {"id": "MiniCPM-V-4.6-1B", "name": "MiniCPM-V 4.6 1B (视觉)", "vision": True},
            {
                "id": "MiniCPM-V-4.6-Thinking",
                "name": "MiniCPM-V 4.6 Thinking (视觉推理)",
                "vision": True,
            },
            {"id": "MiniCPM-V-4.5-9B", "name": "MiniCPM-V 4.5 9B (视觉)", "vision": True},
            {"id": "MiniCPM-O-4.5-9B", "name": "MiniCPM-O 4.5 9B (全模态)", "vision": True},
        ),
        supports_vision=True,
        recommended=True,
        description=(
            "默认通道 · OpenAI 兼容 https://api.modelbest.cn/v1/chat/completions，"
            "Bearer ${MODELBEST_API_KEY}，模型填 ${MODELBEST_MODEL_ID}"
        ),
    ),
    ProviderPreset(
        id="openai_compatible",
        name="自定义 OpenAI 兼容 / 聚合服务",
        category="custom",
        protocol="openai_compatible",
        base_url="",
        docs_url="",
        default_model="",
        models=(),
        supports_vision=True,
        recommended=False,
        description="适用于任意兼容 OpenAI Chat Completions 的自建或第三方聚合服务",
    ),
)

PRESET_BY_ID: dict[str, ProviderPreset] = {preset.id: preset for preset in PROVIDER_PRESETS}

# Backward-compatible aliases.  Legacy vendor IDs from older releases are NOT
# mapped here: those presets were removed, so an old LLM_PROVIDER value degrades
# safely to "provider not configured" instead of silently reusing its API key
# against a different endpoint.
PROVIDER_ALIASES: dict[str, str] = {
    "custom": "openai_compatible",
    "model-best": "modelbest",
    "modelbest_api": "modelbest",
    "openbmb": "modelbest",
    "minicpm": "modelbest",
}

# Mapping from canonical provider ID to (API_KEY_ENV, MODEL_ENV, BASE_URL_ENV)
PROVIDER_ENV_VARS: dict[str, tuple[str, str, str]] = {
    "modelbest": ("MODELBEST_API_KEY", "MODELBEST_MODEL_ID", "MODELBEST_BASE_URL"),
    "openai_compatible": (
        "OPENAI_COMPATIBLE_API_KEY",
        "OPENAI_COMPATIBLE_MODEL",
        "OPENAI_COMPATIBLE_BASE_URL",
    ),
}


def resolve_provider_id(provider: str) -> str:
    """Resolve legacy or alias provider IDs to canonical preset IDs."""
    key = provider.strip().lower()
    return PROVIDER_ALIASES.get(key, key)


def get_preset(provider: str) -> Optional[ProviderPreset]:
    """Return the static preset for a provider ID or alias, or None if unknown."""
    return PRESET_BY_ID.get(resolve_provider_id(provider))


def list_presets() -> list[dict[str, Any]]:
    """Return all static presets serialized as dictionaries."""
    return [preset.to_dict() for preset in PROVIDER_PRESETS]
