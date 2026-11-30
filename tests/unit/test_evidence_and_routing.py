"""Unit tests for evidence verification, duplicate detection, risk classification, and routing."""

from __future__ import annotations

from agents.supervisor import route_after_verification
from schemas.contracts import ContractExtractionResult, Obligation, PaymentTerm
from schemas.risks import RiskAnalysisResult, RiskFinding
from schemas.tasks import CompliancePlanResult, TaskItem
from schemas.verification import VerificationResult
from tools.evidence import verify_outputs_against_document

TWO_CLAUSE_CONTRACT = """SERVICES AND PAYMENT AGREEMENT

1. Delivery Schedule
Vendor shall deliver the Cloud Platform to Client no later than March 31, 2026.

2. Payment Schedule
Client shall pay Vendor $15,000.00 USD on April 15, 2026.
"""


def test_verifier_flags_payment_date_from_unrelated_clause() -> None:
    """Regression: March 31 appears in Clause 1, but Payment cites Clause 2 (April 15)."""
    extraction = ContractExtractionResult(
        contract_title="Services and Payment Agreement",
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=15000.0,
                currency="USD",
                raw_amount="$15,000.00 USD",
                due_date_iso="2026-03-31",
                clause_ref="Clause 2",
                evidence_quote="Client shall pay Vendor $15,000.00 USD on April 15, 2026.",
            )
        ],
    )
    result = verify_outputs_against_document(
        TWO_CLAUSE_CONTRACT,
        extraction,
        RiskAnalysisResult(),
        CompliancePlanResult(),
    )
    assert result.passed is False
    assert any(
        i.issue_type == "date_mismatch" and i.field_path == "payments[PAY-1].due_date_iso"
        for i in result.issues
    )


def test_verifier_marks_empty_extraction_as_inconclusive() -> None:
    """Regression: Removing all extracted items must yield passed=False, inconclusive=True, confidence=0."""
    result = verify_outputs_against_document(
        TWO_CLAUSE_CONTRACT,
        ContractExtractionResult(contract_title="Empty Extraction"),
        RiskAnalysisResult(),
        CompliancePlanResult(),
    )
    assert result.passed is False
    assert result.inconclusive is True
    assert result.confidence_score == 0.0
    assert result.revision_target == "extraction"
    assert any(i.issue_type == "insufficient_evidence" for i in result.issues)


def test_verifier_flags_amount_missing_from_cited_quote() -> None:
    """Regression: Amount appearing elsewhere in doc must fail if not in cited payment quote."""
    contract = (
        "1. Deposit\nClient paid $5,000.00 USD deposit.\n\n"
        "2. Final Payment\nClient shall pay remaining balance on May 1, 2026.\n"
    )
    extraction = ContractExtractionResult(
        contract_title="Test",
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=5000.0,
                currency="USD",
                raw_amount="$5,000.00 USD",
                due_date_iso="2026-05-01",
                clause_ref="Clause 2",
                evidence_quote="Client shall pay remaining balance on May 1, 2026.",
            )
        ],
    )
    result = verify_outputs_against_document(
        contract, extraction, RiskAnalysisResult(), CompliancePlanResult()
    )
    assert result.passed is False
    assert any(
        i.issue_type == "amount_mismatch" and i.field_path == "payments[PAY-1].amount"
        for i in result.issues
    )


def test_verifier_does_not_bypass_relative_date_without_trigger_date() -> None:
    """Regression: 'within 15 days' without known effective date must not validate an arbitrary ISO date."""
    contract = "1. Payment\nClient shall pay $5,000.00 USD within 15 days of acceptance.\n"
    extraction = ContractExtractionResult(
        contract_title="Test",
        effective_date=None,
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=5000.0,
                currency="USD",
                raw_amount="$5,000.00 USD",
                due_date_iso="2026-06-01",
                clause_ref="Clause 1",
                evidence_quote="Client shall pay $5,000.00 USD within 15 days of acceptance.",
            )
        ],
    )
    result = verify_outputs_against_document(
        contract, extraction, RiskAnalysisResult(), CompliancePlanResult()
    )
    assert result.passed is False
    assert any(i.issue_type == "date_mismatch" for i in result.issues)


def test_evidence_verifier_flags_hallucinated_quote_and_amount_mismatch(
    standard_contract_text: str,
) -> None:
    extraction = ContractExtractionResult(
        contract_title="MSA",
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=99999.0,
                currency="USD",
                raw_amount="$99,999.00 USD",
                due_date_iso="2026-01-30",
                clause_ref="Clause 2",
                evidence_quote="Client shall pay Vendor a setup fee of $25,000.00 USD",
            )
        ],
        obligations=[
            Obligation(
                obligation_id="OBL-1",
                party="Vendor",
                description="Provide flying cars",
                category="delivery",
                deadline_iso="2026-05-01",
                clause_ref="Clause 9",
                evidence_quote="Vendor shall deliver 100 autonomous vehicles",
            )
        ],
    )
    risks = RiskAnalysisResult(overall_risk_level="low", findings=[])
    plan = CompliancePlanResult(tasks=[])

    result = verify_outputs_against_document(standard_contract_text, extraction, risks, plan)
    assert not result.passed
    issue_types = {issue.issue_type for issue in result.issues}
    assert "hallucination" in issue_types or "missing_evidence" in issue_types
    assert "amount_mismatch" in issue_types
    assert result.revision_target == "extraction"


def test_evidence_verifier_flags_duplicate_obligations(standard_contract_text: str) -> None:
    quote = (
        "Vendor shall deliver the Cloud Migration Platform to Client no later than March 31, 2026."
    )
    extraction = ContractExtractionResult(
        contract_title="MSA",
        obligations=[
            Obligation(
                obligation_id="OBL-1",
                party="Vendor",
                description="Deliver the Cloud Migration Platform",
                category="delivery",
                deadline_iso="2026-03-31",
                clause_ref="Clause 1",
                evidence_quote=quote,
            ),
            Obligation(
                obligation_id="OBL-2",
                party="Vendor",
                description="Deliver the Cloud Migration Platform",
                category="delivery",
                deadline_iso="2026-03-31",
                clause_ref="Clause 1",
                evidence_quote=quote,
            ),
        ],
    )
    result = verify_outputs_against_document(
        standard_contract_text,
        extraction,
        RiskAnalysisResult(),
        CompliancePlanResult(),
    )
    assert not result.passed
    assert any(i.issue_type == "duplicate_obligation" for i in result.issues)


def test_evidence_verifier_passes_grounded_outputs(standard_contract_text: str) -> None:
    extraction = ContractExtractionResult(
        contract_title="MASTER SERVICES AGREEMENT",
        effective_date="2026-01-15",
        expiration_date="2027-01-15",
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=25000.0,
                currency="USD",
                raw_amount="$25,000.00 USD",
                due_date_iso="2026-01-30",
                clause_ref="Clause 2",
                evidence_quote=(
                    "Client shall pay Vendor a setup fee of $25,000.00 USD within 15 days "
                    "of Effective Date (due January 30, 2026)."
                ),
            )
        ],
        obligations=[
            Obligation(
                obligation_id="OBL-1",
                party="Vendor",
                description="Deliver the Cloud Migration Platform",
                category="delivery",
                deadline_iso="2026-03-31",
                clause_ref="Clause 1",
                evidence_quote=(
                    "Vendor shall deliver the Cloud Migration Platform to Client "
                    "no later than March 31, 2026."
                ),
            )
        ],
    )
    risks = RiskAnalysisResult(
        overall_risk_level="low",
        findings=[
            RiskFinding(
                risk_id="RSK-1",
                title="Short incident notification window",
                severity="low",
                category="compliance_gap",
                description="48-hour breach notice requires automated monitoring.",
                clause_ref="Clause 3",
                evidence_quote="Vendor must notify Client within 48 hours of any confirmed security incident.",
                recommendation="Establish on-call security alerting.",
            )
        ],
    )
    plan = CompliancePlanResult(
        tasks=[
            TaskItem(
                task_id="TSK-1",
                title="Deliver Cloud Migration Platform",
                description="Complete migration milestone",
                source_obligation_id="OBL-1",
                priority="high",
                due_date_iso="2026-03-31",
                suggested_role="Delivery Lead",
                dependencies=[],
            )
        ]
    )
    result = verify_outputs_against_document(standard_contract_text, extraction, risks, plan)
    assert result.passed
    assert result.inconclusive is False
    assert result.issues == []


def test_supervisor_routing_respects_max_revision_limit() -> None:
    failed = VerificationResult(
        passed=False,
        confidence_score=0.4,
        checked_items_count=2,
        issues=[],
        revision_target="extraction",
        summary="Needs fix",
    )
    assert route_after_verification(failed, revision_count=0, max_revisions=3) == "extraction"
    assert route_after_verification(failed, revision_count=2, max_revisions=3) == "extraction"
    assert route_after_verification(failed, revision_count=3, max_revisions=3) == "finalize"

    passed = VerificationResult(
        passed=True,
        confidence_score=0.95,
        checked_items_count=2,
        issues=[],
        revision_target=None,
        summary="All checks passed",
    )
    assert route_after_verification(passed, revision_count=0, max_revisions=3) == "finalize"
