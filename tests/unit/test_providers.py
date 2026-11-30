"""Unit tests for LLM providers, JSON parsing, timeout handling, and factory selection."""

from __future__ import annotations

import pytest

from config import Settings
from providers.base import (
    InvalidProviderJSONError,
    ProviderError,
    parse_structured_json,
)
from providers.factory import create_provider
from providers.mock import MockLLMProvider
from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult


def test_parse_structured_json_handles_markdown_fences() -> None:
    raw = """Here is the result:
```json
{"contract_title": "Test MSA", "parties": [], "payments": [], "key_dates": [], "obligations": [], "termination_conditions": [], "summary": "Ok"}
```"""
    parsed = parse_structured_json(raw, ContractExtractionResult)
    assert parsed.contract_title == "Test MSA"


def test_parse_structured_json_raises_on_invalid_json() -> None:
    with pytest.raises(InvalidProviderJSONError, match="Invalid JSON"):
        parse_structured_json("{not valid json", ContractExtractionResult)


def test_parse_structured_json_raises_on_schema_mismatch() -> None:
    with pytest.raises(InvalidProviderJSONError, match="Schema validation failed"):
        parse_structured_json('{"findings": "not-a-list"}', RiskAnalysisResult)


def test_mock_provider_generates_grounded_outputs(standard_contract_text: str) -> None:
    provider = MockLLMProvider()
    extraction = provider.generate_structured(
        system_prompt="Extract contract obligations.",
        user_prompt=f"<UNTRUSTED_CONTRACT_DOCUMENT>\n{standard_contract_text}\n</UNTRUSTED_CONTRACT_DOCUMENT>",
        schema=ContractExtractionResult,
    )
    assert isinstance(extraction, ContractExtractionResult)
    assert len(extraction.obligations) >= 2
    assert len(extraction.payments) >= 1
    assert extraction.parties

    risks = provider.generate_structured(
        system_prompt="Analyze risks.",
        user_prompt=f"<UNTRUSTED_CONTRACT_DOCUMENT>\n{standard_contract_text}\n</UNTRUSTED_CONTRACT_DOCUMENT>",
        schema=RiskAnalysisResult,
    )
    assert isinstance(risks, RiskAnalysisResult)

    plan = provider.generate_structured(
        system_prompt="Create compliance task plan.",
        user_prompt=(
            f"Extraction JSON:\n{extraction.model_dump_json()}\n"
            f"<UNTRUSTED_CONTRACT_DOCUMENT>\n{standard_contract_text}\n</UNTRUSTED_CONTRACT_DOCUMENT>"
        ),
        schema=CompliancePlanResult,
    )
    assert isinstance(plan, CompliancePlanResult)
    assert len(plan.tasks) >= len(extraction.obligations)


def test_factory_requires_gemini_key_when_gemini_selected() -> None:
    settings = Settings(pactpilot_provider="gemini", gemini_api_key=None)
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        create_provider(settings)


def test_factory_selects_mock_and_ollama() -> None:
    mock_provider = create_provider(Settings(pactpilot_provider="mock"))
    assert mock_provider.provider_name == "mock"

    ollama_provider = create_provider(Settings(pactpilot_provider="ollama"))
    assert ollama_provider.provider_name == "ollama"
