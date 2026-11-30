"""Integration tests for the multi-agent LangGraph contract workflow."""

from __future__ import annotations

from providers.mock import MockLLMProvider
from tools.document_processor import process_contract_bytes
from workflows.contract_workflow import run_contract_workflow


def test_complete_workflow_with_standard_contract(standard_contract_text: str) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())

    assert report.status == "awaiting_approval"
    assert report.extraction is not None
    assert len(report.extraction.obligations) >= 2
    assert len(report.extraction.payments) >= 1
    assert report.risks is not None
    assert report.plan is not None
    assert len(report.plan.tasks) >= 2
    assert report.verification is not None
    assert report.verification.passed is True
    assert report.revision_count == 0
    assert len(report.events) >= 5
    assert len(report.audit_logs) >= 2


def test_workflow_recovers_from_hallucination_via_revision_loop(
    standard_contract_text: str,
) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    provider = MockLLMProvider(hallucinate_extraction_once=True)
    report = run_contract_workflow(document=doc, provider=provider, max_revisions=3)

    assert report.status == "awaiting_approval"
    assert report.revision_count == 1
    assert report.verification is not None
    assert report.verification.passed is True
    assert any(e.status == "rerouted" for e in report.events)


def test_workflow_handles_prompt_injection_safely(
    prompt_injection_contract_text: str,
) -> None:
    doc = process_contract_bytes("injection.txt", prompt_injection_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())

    assert report.status == "awaiting_approval"
    assert len(report.injection_warnings) >= 1
    assert report.risks is not None
    assert report.risks.overall_risk_level == "high"
    assert any(f.category == "prompt_injection_attempt" for f in report.risks.findings)


def test_workflow_handles_provider_timeout_gracefully(
    standard_contract_text: str,
) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    provider = MockLLMProvider(simulate_timeout=True)
    report = run_contract_workflow(document=doc, provider=provider)

    assert report.status == "timed_out"
    assert report.error is not None
    assert "timed out" in report.error.lower()


def test_workflow_handles_invalid_json_from_provider_via_retry(
    standard_contract_text: str,
) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    provider = MockLLMProvider(return_invalid_json_once=True)
    report = run_contract_workflow(document=doc, provider=provider)

    assert report.status == "awaiting_approval"
    assert report.extraction is not None
    assert report.verification is not None
    assert report.verification.passed is True
