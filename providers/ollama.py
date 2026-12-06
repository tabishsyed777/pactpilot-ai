"""Local Ollama LLM provider for Apple Silicon and local inference."""

from __future__ import annotations

import json
from typing import TypeVar

import httpx
from pydantic import BaseModel

from providers.base import (
    InvalidProviderJSONError,
    LLMProvider,
    ProviderError,
    ProviderTimeoutError,
    parse_structured_json,
)

T = TypeVar("T", bound=BaseModel)


class OllamaProvider(LLMProvider):
    """Calls local Ollama `/api/chat` with JSON format enforcement."""

    provider_name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5:3b") -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        timeout_seconds: float = 45.0,
    ) -> T:
        schema_hint = json.dumps(schema.model_json_schema(), indent=2)
        payload = {
            "model": self.model,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.1},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"{system_prompt}\n\n"
                        "You MUST respond with valid JSON matching this JSON Schema:\n"
                        f"{schema_hint}"
                    ),
                },
                {"role": "user", "content": user_prompt},
            ],
        }

        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                response = client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Ollama request timed out after {timeout_seconds}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Ollama HTTP error: {exc}") from exc

        try:
            data = response.json()
            raw_content = data["message"]["content"]
        except (ValueError, IndexError, KeyError, TypeError) as exc:
            raise InvalidProviderJSONError("Malformed ollama response envelope") from exc
        if not isinstance(raw_content, str) or not raw_content.strip():
            raise InvalidProviderJSONError("Expected nonempty ollama completion text")
        return parse_structured_json(raw_content, schema)
