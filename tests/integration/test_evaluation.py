"""Integration tests for the synthetic evaluation framework."""

from __future__ import annotations

from pathlib import Path

from evaluation.dataset import EvalCase, build_synthetic_dataset
from evaluation.runner import _score_case, run_evaluation
from schemas.contracts import ContractExtractionResult, Obligation
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult
from schemas.verification import VerificationResult
from schemas.workflow import WorkflowReport


def test_evaluation_dataset_has_at_least_20_cases() -> None:
    dataset = build_synthetic_dataset()
    assert len(dataset) >= 20
    assert len({c.case_id for c in dataset}) == len(dataset)


def test_evaluation_runner_computes_mock_metrics(tmp_path: Path) -> None:
    out_file = tmp_path / "eval_mock.json"
    summary = run_evaluation(provider_name="mock", output_path=str(out_file))

    assert summary.provider_category == "mock_deterministic"
    assert summary.total_cases >= 20
    assert summary.workflow_completion_rate == 1.0
    assert summary.evidence_attribution_accuracy == 1.0
    assert summary.unsupported_claim_rate == 0.0
    assert summary.obligation_recall >= 0.85
    assert summary.deadline_extraction_accuracy >= 0.85
    assert summary.deadline_f1 >= 0.85
    assert out_file.exists()


def test_evaluation_scoring_penalizes_extra_dates_and_missing_quotes() -> None:
    case = EvalCase(
        case_id="SYN-1",
        category="test",
        filename="t.txt",
        contract_text="Vendor shall deliver widget by March 31, 2026.",
        expected_obligation_keywords=["deliver widget"],
        expected_deadlines_iso=["2026-03-31"],
        expected_risk_categories=[],
    )
    # Report with an extra wrong date and no obligations/quotes
    empty_report = WorkflowReport(
        workflow_id="wf-1",
        contract_filename="t.txt",
        contract_sha256="abc",
        file_type="txt",
        status="awaiting_approval",
        extraction=ContractExtractionResult(
            obligations=[
                Obligation(
                    obligation_id="OBL-1",
                    party="Vendor",
                    description="Deliver widget",
                    deadline_iso="2026-03-31",
                    clause_ref="Clause 1",
                    evidence_quote="Vendor shall deliver widget by March 31, 2026.",
                ),
                Obligation(
                    obligation_id="OBL-2",
                    party="Vendor",
                    description="Extra deadline",
                    deadline_iso="2026-09-09",
                    clause_ref="Clause 1",
                    evidence_quote="Vendor shall deliver widget by March 31, 2026.",
                ),
            ]
        ),
        risks=RiskAnalysisResult(),
        plan=CompliancePlanResult(),
        verification=VerificationResult(passed=False, confidence_score=0.5, checked_items_count=2),
    )
    scored = _score_case(case, empty_report)
    assert scored.deadline_precision < 1.0
    assert scored.deadline_f1 < 1.0

    no_output_report = WorkflowReport(
        workflow_id="wf-2",
        contract_filename="t.txt",
        contract_sha256="abc",
        file_type="txt",
        status="awaiting_approval",
        extraction=ContractExtractionResult(),
        risks=RiskAnalysisResult(),
        plan=CompliancePlanResult(),
        verification=VerificationResult(
            passed=False, inconclusive=True, confidence_score=0.0, checked_items_count=0
        ),
    )
    empty_scored = _score_case(case, no_output_report)
    assert empty_scored.evidence_attribution_accuracy == 0.0
