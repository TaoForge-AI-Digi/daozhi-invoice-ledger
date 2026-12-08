import os
from functools import lru_cache
from typing import Any, Optional

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.services.provider_presets import (
    MODELBEST_BASE_URL,
    MODELBEST_DEFAULT_MODEL,
    PRESET_BY_ID,
    PROVIDER_PRESETS,
    resolve_provider_id,
)


def get_env_file_path() -> str:
    """Return the configured .env file path (defaults to '.env')."""
    return os.getenv("INVOICE_ENV_FILE") or ".env"


ENV_FILE = get_env_file_path()

JEV_MODES = ("systemone", "rm_score", "score", "chat")
MINICPM_OCR_BACKENDS = ("direct", "sdk")
MINICPM_OCR_OUTPUT_MODES = ("fields", "text")


class Settings(BaseSettings):
    # Database — SQLite by default (pure frontend/backend deployment, no container)
    database_url: str = "sqlite+aiosqlite:///./invoice_dev.db"

    # ------------------------------------------------------------------
    # Cloud Vision LLM
    # Only two canonical providers remain: ``modelbest`` (default) and
    # ``openai_compatible`` (custom).  All other vendor presets were removed.
    # ------------------------------------------------------------------
    llm_provider: str = ""  # Active provider (empty = auto-detect, modelbest first)
    default_llm_provider: str = "modelbest"  # Preselected card in the settings UI

    # Explicit vision override; None = infer from preset/model defaults
    llm_supports_vision: Optional[bool] = None

    # Optional admin token for /api/settings/llm/configure
    llm_config_token: str = ""

    # ModelBest (OpenBMB open platform) -- OpenAI-compatible /v1/chat/completions
    # curl -H "Authorization: Bearer ${MODELBEST_API_KEY}" \
    #      -d '{"model":"${MODELBEST_MODEL_ID}", ...}' \
    #      https://api.modelbest.cn/v1/chat/completions
    modelbest_api_key: str = ""
    modelbest_model: str = Field(
        default=MODELBEST_DEFAULT_MODEL,
        validation_alias=AliasChoices("MODELBEST_MODEL_ID", "MODELBEST_MODEL"),
    )
    modelbest_base_url: str = MODELBEST_BASE_URL

    # Custom OpenAI-compatible endpoint
    openai_compatible_api_key: str = ""
    openai_compatible_model: str = ""
    openai_compatible_base_url: str = ""

    # ------------------------------------------------------------------
    # Local MiniCPM-OCR-Jev GGUF quality gate
    # Weights: https://huggingface.co/openbmb/MiniCPM-OCR-Jev-gguf
    # Jev is a 2B scoring model (NOT a text generator). It judges whether an
    # OCR candidate matches the original image and returns a 0..1 score.
    #
    # jev_mode:
    #   rm_score -> official render+score service (18500),
    #               POST /v1/rm/score, /v1/rm/score_best  [default]
    #   score    -> official score-only service (18501), POST /v1/score,
    #               caller supplies original + rendered images
    #   chat     -> llama-server OpenAI-compatible endpoint (18498/18499),
    #               POST /v1/chat/completions, parse verdict/score
    # ------------------------------------------------------------------
    jev_enabled: bool = False
    jev_mode: str = "systemone"
    jev_endpoint: str = "http://127.0.0.1:18500"
    jev_model: str = "minicpm-ocr-jev"
    jev_threshold: float = 0.5
    jev_timeout: float = 30.0
    jev_gguf_file: str = "MiniCPM-OCR-Jev-Q4_K_M.gguf"
    jev_mmproj_file: str = "mmproj-model-f16.gguf"

    # ------------------------------------------------------------------
    # Local MiniCPM-OCR 1.0 GGUF -- 1.3B multimodal RECOGNITION model
    # Weights: https://huggingface.co/openbmb/MiniCPM-OCR-1.0-gguf
    # Unlike Jev (a scorer with no LM head), this model generates text and
    # is served by llama-server at /v1/chat/completions (:18499, alias
    # minicpm-ocr). Required together with mmproj-model-f16-4x.gguf.
    #
    # minicpm_ocr_backend:
    #   direct -> POST the whole page to llama-server vision endpoint
    #             (zero extra Python deps, fully offline) [default]
    #   sdk    -> official two-stage pipeline: PP-DocLayoutV3 layout
    #             detection + per-region recognition, run via the isolated
    #             .venv-ocr Python 3.12 environment (MINICPM_OCR_SDK_PYTHON)
    # minicpm_ocr_output_mode:
    #   fields -> ask for a strict JSON object of invoice fields [default]
    #   text   -> literal transcription, then invoice_core.FieldExtractor
    # ------------------------------------------------------------------
    minicpm_ocr_enabled: bool = False
    minicpm_ocr_backend: str = "direct"
    minicpm_ocr_endpoint: str = "http://127.0.0.1:18499"
    minicpm_ocr_model: str = "minicpm-ocr"
    minicpm_ocr_output_mode: str = "fields"
    minicpm_ocr_timeout: float = 180.0
    minicpm_ocr_max_tokens: int = 1024
    minicpm_ocr_dpi: int = 200
    minicpm_ocr_max_pages: int = 2
    minicpm_ocr_fallback_paddle: bool = True
    minicpm_ocr_gguf_file: str = "MiniCPM-OCR-1_0-Q8_0.gguf"
    minicpm_ocr_mmproj_file: str = "mmproj-model-f16-4x.gguf"
    minicpm_ocr_sdk_python: str = ""
    minicpm_ocr_sdk_device: str = "cpu"
    minicpm_ocr_sdk_timeout: float = 300.0

    # File upload
    max_file_size: int = 10 * 1024 * 1024  # 10MB
    allowed_extensions: list[str] = ["pdf", "jpg", "jpeg", "png"]

    # Reimbursement bundle export safety limits
    reimbursement_export_max_items: int = 200
    reimbursement_export_max_bytes: int = 200 * 1024 * 1024  # 200MB

    # Parallel processing settings
    ocr_max_workers: int = 8   # CPU-bound: ~2x typical core count
    llm_max_workers: int = 15  # I/O-bound: limited by API rate limits

    # Spatial anchors for scanned / photographed invoices. When the engine
    # returns no coordinates (vision models answer with fields only), a
    # PaddleOCR box pass locates each field so the preview highlight lands on
    # the real text instead of a canned layout. It costs ~30s on CPU per
    # image invoice, once, and is skipped automatically when the PDF text
    # layer already provides coordinates.
    spatial_bbox_enabled: bool = True

    # App
    debug: bool = True

    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    @field_validator("llm_supports_vision", mode="before")
    @classmethod
    def _parse_optional_bool(cls, value: Any) -> Optional[bool]:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            cleaned = value.strip().lower()
            if cleaned == "":
                return None
            if cleaned in ("true", "1", "yes", "on"):
                return True
            if cleaned in ("false", "0", "no", "off"):
                return False
        return value

    @field_validator("jev_mode", mode="before")
    @classmethod
    def _normalize_jev_mode(cls, value: Any) -> str:
        cleaned = str(value or "systemone").strip().lower().replace("-", "_")
        aliases = {"rm": "rm_score", "renderscore": "rm_score", "llamacpp": "systemone"}
        cleaned = aliases.get(cleaned, cleaned)
        return cleaned if cleaned in JEV_MODES else "systemone"

    @field_validator("minicpm_ocr_backend", mode="before")
    @classmethod
    def _normalize_minicpm_ocr_backend(cls, value: Any) -> str:
        cleaned = str(value or "direct").strip().lower()
        aliases = {"llamacpp": "direct", "vision": "direct", "pipeline": "sdk", "twostage": "sdk"}
        cleaned = aliases.get(cleaned, cleaned)
        return cleaned if cleaned in MINICPM_OCR_BACKENDS else "direct"

    @field_validator("minicpm_ocr_output_mode", mode="before")
    @classmethod
    def _normalize_minicpm_ocr_output_mode(cls, value: Any) -> str:
        cleaned = str(value or "fields").strip().lower()
        aliases = {"json": "fields", "markdown": "text", "transcript": "text"}
        cleaned = aliases.get(cleaned, cleaned)
        return cleaned if cleaned in MINICPM_OCR_OUTPUT_MODES else "fields"

    def get_provider_credentials(self, provider_id: str) -> tuple[str, str, str]:
        """Return ``(api_key, model, base_url)`` for a canonical provider ID or alias."""
        canonical = resolve_provider_id(provider_id)
        preset = PRESET_BY_ID.get(canonical)
        attr_map: dict[str, tuple[str, str, str]] = {
            "modelbest": (
                self.modelbest_api_key,
                self.modelbest_model,
                self.modelbest_base_url,
            ),
            "openai_compatible": (
                self.openai_compatible_api_key,
                self.openai_compatible_model,
                self.openai_compatible_base_url,
            ),
        }
        api_key, model, base_url = attr_map.get(canonical, ("", "", ""))
        if preset is not None:
            if not model:
                model = preset.default_model
            if not base_url:
                base_url = preset.base_url
        return api_key, model, base_url

    def is_provider_configured(self, provider_id: str) -> bool:
        """Return True if the specified provider has required credentials configured."""
        canonical = resolve_provider_id(provider_id)
        api_key, _model, base_url = self.get_provider_credentials(canonical)
        if not api_key.strip():
            return False
        if canonical == "openai_compatible":
            return bool(base_url.strip())
        return True

    def get_active_llm_provider(self) -> Optional[str]:
        """Get the canonical active LLM provider based on configuration."""
        if self.llm_provider:
            resolved = resolve_provider_id(self.llm_provider)
            if resolved in ("ocr_only", "none", "off", "disabled"):
                return None
            return resolved

        # ModelBest is the default cloud channel; custom is the fallback.
        priority_order = ("modelbest", "openai_compatible", *(p.id for p in PROVIDER_PRESETS))
        seen: set[str] = set()
        for provider_id in priority_order:
            if provider_id in seen:
                continue
            seen.add(provider_id)
            if self.is_provider_configured(provider_id):
                return provider_id

        return None

    def is_llm_configured(self) -> bool:
        """Check if any LLM provider is configured."""
        active = self.get_active_llm_provider()
        if not active:
            return False
        return self.is_provider_configured(active)


@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=get_env_file_path())


def clear_settings_cache():
    """Clear the settings cache to reload from environment."""
    get_settings.cache_clear()
