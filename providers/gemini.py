"""Optional Google Gemini LLM provider using environment variable API keys."""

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


class GeminiProvider(LLMProvider):
    """Calls Gemini REST API `generateContent` with JSON output enforcement."""

    provider_name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash") -> None:
        if not api_key or not api_key.strip():
            raise ProviderError("GEMINI_API_KEY must be set when using the gemini provider.")
        self.api_key = api_key.strip()
        self.model = model

    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        timeout_seconds: float = 45.0,
    ) -> T:
        schema_hint = json.dumps(schema.model_json_schema(), indent=2)
        endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        payload = {
            "system_instruction": {
                "parts": [
                    {
                        "text": (
                            f"{system_prompt}\n\n"
                            "Return ONLY valid JSON conforming to this JSON Schema:\n"
                            f"{schema_hint}"
                        )
                    }
                ]
            },
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

        try:
            with httpx.Client(timeout=timeout_seconds) as client:
                response = client.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(
                f"Gemini request timed out after {timeout_seconds}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Gemini API error: {exc}") from exc

        try:
            data = response.json()
            raw_content = data["candidates"][0]["content"]["parts"][0]["text"]
        except (ValueError, IndexError, KeyError, TypeError) as exc:
            raise InvalidProviderJSONError("Malformed gemini response envelope") from exc
        if not isinstance(raw_content, str) or not raw_content.strip():
            raise InvalidProviderJSONError("Expected nonempty gemini completion text")
        return parse_structured_json(raw_content, schema)
