"""Provider factory resolving Ollama, Gemini, or deterministic Mock provider."""

from __future__ import annotations

from config import Settings, get_settings
from providers.base import LLMProvider, ProviderError
from providers.gemini import GeminiProvider
from providers.mock import MockLLMProvider
from providers.ollama import OllamaProvider


def create_provider(
    settings: Settings | None = None,
    provider_override: str | None = None,
) -> LLMProvider:
    """Instantiate the configured LLM provider without hardcoding secrets."""
    cfg = settings or get_settings()
    selected = (provider_override or cfg.pactpilot_provider).lower().strip()

    if selected == "mock":
        return MockLLMProvider()
    if selected == "ollama":
        return OllamaProvider(base_url=cfg.ollama_base_url, model=cfg.ollama_model)
    if selected == "gemini":
        if not cfg.gemini_api_key:
            raise ProviderError("GEMINI_API_KEY is required when PACTPILOT_PROVIDER=gemini.")
        return GeminiProvider(api_key=cfg.gemini_api_key, model=cfg.gemini_model)

    raise ProviderError(
        f"Unsupported LLM provider '{selected}'. Expected one of: ollama, gemini, mock."
    )
