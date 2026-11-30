"""Unit tests for Pydantic schemas and task DAG validation."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from schemas.contracts import ContractExtractionResult, Obligation, PaymentTerm
from schemas.risks import RiskAnalysisResult, RiskFinding
from schemas.tasks import CompliancePlanResult, TaskItem, detect_task_cycles


def test_obligation_rejects_blank_fields() -> None:
    with pytest.raises(ValidationError):
        Obligation(
            obligation_id="OBL-1",
            party="   ",
            description="Deliver report",
            clause_ref="Clause 1",
            evidence_quote="deliver report",
        )


def test_compliance_plan_accepts_valid_dag() -> None:
    plan = CompliancePlanResult(
        tasks=[
            TaskItem(
                task_id="TSK-1",
                title="Kickoff",
                description="Initiate migration",
                priority="high",
                suggested_role="Program Manager",
                dependencies=[],
            ),
            TaskItem(
                task_id="TSK-2",
                title="Verify setup fee",
                description="Pay $25,000 setup fee",
                priority="critical",
                suggested_role="Finance Lead",
                dependencies=["TSK-1"],
            ),
        ],
        checklist_summary="2 tasks planned",
        critical_path_task_ids=["TSK-1", "TSK-2"],
    )
    assert len(plan.tasks) == 2
    assert detect_task_cycles(plan.tasks) == []


def test_compliance_plan_rejects_circular_dependencies() -> None:
    with pytest.raises(ValidationError, match="Circular task dependency"):
        CompliancePlanResult(
            tasks=[
                TaskItem(
                    task_id="TSK-1",
                    title="Step A",
                    description="Do A",
                    suggested_role="Ops",
                    dependencies=["TSK-2"],
                ),
                TaskItem(
                    task_id="TSK-2",
                    title="Step B",
                    description="Do B",
                    suggested_role="Ops",
                    dependencies=["TSK-1"],
                ),
            ]
        )


def test_compliance_plan_rejects_self_dependency() -> None:
    with pytest.raises(ValidationError, match="Circular task dependency"):
        CompliancePlanResult(
            tasks=[
                TaskItem(
                    task_id="TSK-1",
                    title="Self loop",
                    description="Depends on itself",
                    suggested_role="Ops",
                    dependencies=["TSK-1"],
                )
            ]
        )


def test_compliance_plan_rejects_unknown_dependency() -> None:
    with pytest.raises(ValidationError, match="unknown task_id"):
        CompliancePlanResult(
            tasks=[
                TaskItem(
                    task_id="TSK-1",
                    title="Step A",
                    description="Missing dep",
                    suggested_role="Ops",
                    dependencies=["TSK-999"],
                )
            ]
        )


def test_risk_finding_includes_non_legal_disclaimer() -> None:
    finding = RiskFinding(
        risk_id="RSK-1",
        title="Missing deadline",
        severity="medium",
        category="missing_information",
        description="Audit schedule is unspecified.",
        clause_ref="Clause 3",
        evidence_quote="to be determined later",
        recommendation="Clarify annual audit deadline.",
    )
    result = RiskAnalysisResult(overall_risk_level="medium", findings=[finding])
    assert "not formal legal advice" in result.findings[0].disclaimer.lower()


def test_contract_extraction_schema_roundtrip() -> None:
    extraction = ContractExtractionResult(
        contract_title="MSA",
        effective_date="2026-01-15",
        payments=[
            PaymentTerm(
                payment_id="PAY-1",
                amount=25000.0,
                currency="USD",
                raw_amount="$25,000.00 USD",
                due_date_iso="2026-01-30",
                clause_ref="Clause 2",
                evidence_quote="setup fee of $25,000.00 USD",
            )
        ],
    )
    dumped = extraction.model_dump_json()
    loaded = ContractExtractionResult.model_validate_json(dumped)
    assert loaded.payments[0].amount == 25000.0
