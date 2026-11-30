"""Base LLM provider abstraction and structured JSON validation."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class ProviderError(RuntimeError):
    """Base exception for LLM provider failures."""


class ProviderTimeoutError(ProviderError):
    """Raised when an LLM call exceeds its configured timeout."""


class InvalidProviderJSONError(ProviderError):
    """Raised when an LLM produces malformed JSON or fails schema validation."""


def _strip_json_fences(raw_text: str) -> str:
    """Extract JSON payload from markdown code fences or surrounding prose."""
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def parse_structured_json[T: BaseModel](raw_text: str, schema: type[T]) -> T:
    """Parse raw model output as JSON and validate against a Pydantic model."""
    candidate = _strip_json_fences(raw_text)
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError as exc:
        raise InvalidProviderJSONError(f"Invalid JSON returned by provider: {exc}") from exc

    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        raise InvalidProviderJSONError(
            f"Schema validation failed for {schema.__name__}: {exc}"
        ) from exc


class LLMProvider(ABC):
    """Abstract interface implemented by Ollama, Gemini, and Mock providers."""

    provider_name: str = "base"

    @abstractmethod
    def generate_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: type[T],
        timeout_seconds: float = 45.0,
    ) -> T:
        """Execute a structured generation call returning a validated Pydantic model."""
