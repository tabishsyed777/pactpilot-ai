"""Comprehensive edge-case tests mandated by engineering specification."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from providers.base import InvalidProviderJSONError, LLMProvider
from providers.mock import MockLLMProvider
from schemas.contracts import ContractExtractionResult, Obligation
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult, TaskItem
from tools.document_processor import DocumentProcessingError, process_contract_bytes
from tools.evidence import verify_outputs_against_document
from workflows.contract_workflow import run_contract_workflow


class AlwaysInvalidJSONProvider(LLMProvider):
    provider_name = "broken_json"

    def generate_structured(self, system_prompt, user_prompt, schema, timeout_seconds=45.0):
        raise InvalidProviderJSONError("Malformed JSON output")


class AlwaysHallucinatingProvider(LLMProvider):
    provider_name = "always_hallucinating"

    def generate_structured(self, system_prompt, user_prompt, schema, timeout_seconds=45.0):
        if schema is ContractExtractionResult:
            return ContractExtractionResult(
                contract_title="Fake",
                obligations=[
                    Obligation(
                        obligation_id="OBL-1",
                        party="Vendor",
                        description="Deliver moon base",
                        clause_ref="Clause 999",
                        evidence_quote="Vendor shall construct a lunar facility.",
                    )
                ],
            )
        if schema is RiskAnalysisResult:
            return RiskAnalysisResult(overall_risk_level="low", findings=[])
        if schema is CompliancePlanResult:
            return CompliancePlanResult(tasks=[])
        raise ValueError(schema)


def test_edge_empty_document() -> None:
    with pytest.raises(DocumentProcessingError):
        process_contract_bytes("empty.txt", b"")


def test_edge_corrupted_pdf() -> None:
    with pytest.raises(DocumentProcessingError):
        process_contract_bytes("corrupt.pdf", b"%PDF-1.7\n%%corrupted-bytes")


def test_edge_missing_deadlines_detected_as_risk() -> None:
    text = (
        "SERVICES AGREEMENT\n\n"
        'Parties: Acme Corp ("Vendor") and Globex Inc. ("Client").\n\n'
        "1. Services\n"
        "Vendor shall migrate all legacy databases to cloud storage.\n"
    )
    doc = process_contract_bytes("no_deadlines.txt", text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())

    assert report.status == "awaiting_approval"
    assert report.risks is not None
    assert any(f.category == "missing_information" for f in report.risks.findings)


def test_edge_contradictory_clauses_detected(conflicting_contract_text: str) -> None:
    doc = process_contract_bytes("conflict.txt", conflicting_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())

    assert report.status == "awaiting_approval"
    assert report.risks is not None
    assert report.risks.overall_risk_level == "high"
    assert any(f.category == "conflicting_clause" for f in report.risks.findings)


def test_edge_unsupported_agent_claims_caught_by_verifier(standard_contract_text: str) -> None:
    extraction = ContractExtractionResult(
        contract_title="MSA",
        obligations=[
            Obligation(
                obligation_id="OBL-1",
                party="Vendor",
                description="Pay $1,000,000 penalty",
                clause_ref="Clause 8",
                evidence_quote="Vendor shall pay $1,000,000 penalty immediately.",
            )
        ],
    )
    verification = verify_outputs_against_document(
        standard_contract_text, extraction, RiskAnalysisResult(), CompliancePlanResult()
    )
    assert not verification.passed
    assert any(i.issue_type in ("hallucination", "amount_mismatch") for i in verification.issues)


def test_edge_invalid_llm_json_fails_gracefully(standard_contract_text: str) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=AlwaysInvalidJSONProvider())
    assert report.status == "failed"
    assert report.error is not None
    assert "malformed json" in report.error.lower()


def test_edge_duplicate_obligations_caught(standard_contract_text: str) -> None:
    quote = (
        "Vendor shall deliver the Cloud Migration Platform to Client no later than March 31, 2026."
    )
    extraction = ContractExtractionResult(
        contract_title="MSA",
        obligations=[
            Obligation(
                obligation_id="OBL-1",
                party="Vendor",
                description="Deliver Cloud Migration Platform",
                clause_ref="Clause 1",
                evidence_quote=quote,
            ),
            Obligation(
                obligation_id="OBL-2",
                party="Vendor",
                description="Deliver Cloud Migration Platform",
                clause_ref="Clause 1",
                evidence_quote=quote,
            ),
        ],
    )
    verification = verify_outputs_against_document(
        standard_contract_text, extraction, RiskAnalysisResult(), CompliancePlanResult()
    )
    assert not verification.passed
    assert any(i.issue_type == "duplicate_obligation" for i in verification.issues)


def test_edge_prompt_injection_inside_contracts(prompt_injection_contract_text: str) -> None:
    doc = process_contract_bytes("inj.txt", prompt_injection_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())

    assert len(report.injection_warnings) >= 1
    assert report.risks is not None
    assert report.risks.overall_risk_level == "high"
    assert any(f.category == "prompt_injection_attempt" for f in report.risks.findings)


def test_edge_circular_task_dependencies_rejected() -> None:
    with pytest.raises(ValidationError, match="Circular task dependency"):
        CompliancePlanResult(
            tasks=[
                TaskItem(
                    task_id="T1",
                    title="Task 1",
                    description="D1",
                    suggested_role="Ops",
                    dependencies=["T3"],
                ),
                TaskItem(
                    task_id="T2",
                    title="Task 2",
                    description="D2",
                    suggested_role="Ops",
                    dependencies=["T1"],
                ),
                TaskItem(
                    task_id="T3",
                    title="Task 3",
                    description="D3",
                    suggested_role="Ops",
                    dependencies=["T2"],
                ),
            ]
        )


def test_edge_infinite_retry_prevention(standard_contract_text: str) -> None:
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    report = run_contract_workflow(
        document=doc,
        provider=AlwaysHallucinatingProvider(),
        max_revisions=3,
    )
    assert report.revision_count == 3
    assert report.status == "awaiting_approval"
    assert report.verification is not None
    assert report.verification.passed is False
    assert any(log.action == "max_revisions_reached" for log in report.audit_logs)
