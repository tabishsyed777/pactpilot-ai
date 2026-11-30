"""Evaluation runner measuring extraction, deadline, grounding, risk, latency, and retry metrics."""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, dataclass
from pathlib import Path

from config import Settings, get_settings
from evaluation.dataset import EvalCase, build_synthetic_dataset
from providers.factory import create_provider
from tools.document_processor import process_contract_bytes
from tools.evidence import is_quote_grounded
from workflows.contract_workflow import run_contract_workflow


@dataclass
class CaseMetricResult:
    case_id: str
    category: str
    status: str
    obligation_precision: float
    obligation_recall: float
    deadline_precision: float
    deadline_recall: float
    deadline_f1: float
    deadline_accuracy: float
    risk_detection_recall: float
    evidence_attribution_accuracy: float
    unsupported_claim_rate: float
    verification_passed: bool
    latency_ms: float
    retry_count: int


@dataclass
class EvaluationSummary:
    provider_name: str
    provider_category: str
    total_cases: int
    obligation_precision: float
    obligation_recall: float
    deadline_precision: float
    deadline_recall: float
    deadline_f1: float
    deadline_extraction_accuracy: float
    risk_detection_recall: float
    evidence_attribution_accuracy: float
    unsupported_claim_rate: float
    workflow_completion_rate: float
    verification_rejection_rate: float
    mean_latency_ms: float
    p95_latency_ms: float
    mean_retry_count: float
    total_retries: int
    cases: list[CaseMetricResult]


def _score_case(case: EvalCase, report) -> CaseMetricResult:
    obligations = report.extraction.obligations if report.extraction else []
    payments = report.extraction.payments if report.extraction else []
    findings = report.risks.findings if report.risks else []

    obl_texts = [o.description.lower() for o in obligations]
    matched_expected = sum(
        1 for kw in case.expected_obligation_keywords if any(kw.lower() in txt for txt in obl_texts)
    )
    matched_predicted = sum(
        1 for txt in obl_texts if any(kw.lower() in txt for kw in case.expected_obligation_keywords)
    )

    recall = (
        matched_expected / len(case.expected_obligation_keywords)
        if case.expected_obligation_keywords
        else 1.0
    )
    precision = (
        matched_predicted / len(obl_texts)
        if obl_texts
        else (1.0 if not case.expected_obligation_keywords else 0.0)
    )

    extracted_dates = {o.deadline_iso for o in obligations if o.deadline_iso} | {
        p.due_date_iso for p in payments if p.due_date_iso
    }
    expected_dates = set(case.expected_deadlines_iso)
    if expected_dates and extracted_dates:
        tp_dates = len(expected_dates & extracted_dates)
        deadline_prec = tp_dates / len(extracted_dates)
        deadline_rec = tp_dates / len(expected_dates)
        deadline_f1 = (
            (2 * deadline_prec * deadline_rec / (deadline_prec + deadline_rec))
            if (deadline_prec + deadline_rec) > 0
            else 0.0
        )
    elif not expected_dates and not extracted_dates:
        deadline_prec = 1.0
        deadline_rec = 1.0
        deadline_f1 = 1.0
    elif not expected_dates and extracted_dates:
        # Penalize hallucinated extra dates when none were expected
        deadline_prec = 0.0
        deadline_rec = 1.0
        deadline_f1 = 0.0
    else:
        deadline_prec = 0.0
        deadline_rec = 0.0
        deadline_f1 = 0.0

    found_risk_cats = {f.category for f in findings}
    if case.expected_risk_categories:
        risk_recall = sum(
            1 for cat in case.expected_risk_categories if cat in found_risk_cats
        ) / len(case.expected_risk_categories)
    else:
        risk_recall = 1.0

    quotes = [o.evidence_quote for o in obligations] + [f.evidence_quote for f in findings]
    if quotes:
        grounded = sum(1 for q in quotes if is_quote_grounded(q, case.contract_text))
        evidence_acc = grounded / len(quotes)
        unsupported_rate = (len(quotes) - grounded) / len(quotes)
    elif case.expected_obligation_keywords or case.expected_risk_categories:
        # Empty extraction/findings when items were expected must not receive 1.0 evidence score
        evidence_acc = 0.0
        unsupported_rate = 0.0
    else:
        evidence_acc = 1.0
        unsupported_rate = 0.0

    ver_passed = bool(report.verification and report.verification.passed)
    return CaseMetricResult(
        case_id=case.case_id,
        category=case.category,
        status=report.status,
        obligation_precision=round(precision, 4),
        obligation_recall=round(recall, 4),
        deadline_precision=round(deadline_prec, 4),
        deadline_recall=round(deadline_rec, 4),
        deadline_f1=round(deadline_f1, 4),
        deadline_accuracy=round(deadline_f1, 4),
        risk_detection_recall=round(risk_recall, 4),
        evidence_attribution_accuracy=round(evidence_acc, 4),
        unsupported_claim_rate=round(unsupported_rate, 4),
        verification_passed=ver_passed,
        latency_ms=report.execution_time_ms,
        retry_count=report.revision_count,
    )


def run_evaluation(
    provider_name: str = "mock",
    settings: Settings | None = None,
    output_path: str | None = None,
) -> EvaluationSummary:
    """Run all synthetic evaluation cases and aggregate metrics cleanly by provider category."""
    cfg = settings or get_settings()
    provider = create_provider(cfg, provider_override=provider_name)
    provider_category = "mock_deterministic" if provider.provider_name == "mock" else "real_llm"
    dataset = build_synthetic_dataset()
    case_results: list[CaseMetricResult] = []

    for case in dataset:
        doc = process_contract_bytes(
            filename=case.filename,
            content=case.contract_text.encode("utf-8"),
            max_size_bytes=cfg.pactpilot_max_file_size_bytes,
        )
        report = run_contract_workflow(document=doc, provider=provider, settings=cfg)
        case_results.append(_score_case(case, report))

    n = len(case_results)
    latencies = sorted(r.latency_ms for r in case_results)
    p95_idx = min(n - 1, int(0.95 * n))
    completed = sum(1 for r in case_results if r.status == "awaiting_approval")
    rejected_ver = sum(1 for r in case_results if not r.verification_passed)
    total_retries = sum(r.retry_count for r in case_results)

    summary = EvaluationSummary(
        provider_name=provider.provider_name,
        provider_category=provider_category,
        total_cases=n,
        obligation_precision=round(sum(r.obligation_precision for r in case_results) / n, 4),
        obligation_recall=round(sum(r.obligation_recall for r in case_results) / n, 4),
        deadline_precision=round(sum(r.deadline_precision for r in case_results) / n, 4),
        deadline_recall=round(sum(r.deadline_recall for r in case_results) / n, 4),
        deadline_f1=round(sum(r.deadline_f1 for r in case_results) / n, 4),
        deadline_extraction_accuracy=round(sum(r.deadline_f1 for r in case_results) / n, 4),
        risk_detection_recall=round(sum(r.risk_detection_recall for r in case_results) / n, 4),
        evidence_attribution_accuracy=round(
            sum(r.evidence_attribution_accuracy for r in case_results) / n, 4
        ),
        unsupported_claim_rate=round(sum(r.unsupported_claim_rate for r in case_results) / n, 4),
        workflow_completion_rate=round(completed / n, 4),
        verification_rejection_rate=round(rejected_ver / n, 4),
        mean_latency_ms=round(sum(latencies) / n, 2),
        p95_latency_ms=round(latencies[p95_idx], 2),
        mean_retry_count=round(total_retries / n, 4),
        total_retries=total_retries,
        cases=case_results,
    )

    if output_path:
        out_file = Path(output_path)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(asdict(summary), indent=2), encoding="utf-8")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PactPilot AI evaluation suite.")
    parser.add_argument("--provider", default="mock", choices=["mock", "ollama", "gemini"])
    parser.add_argument(
        "--output",
        default=None,
        help="Optional path to save JSON evaluation results.",
    )
    args = parser.parse_args()
    summary = run_evaluation(provider_name=args.provider, output_path=args.output)
    print(json.dumps(asdict(summary), indent=2))


if __name__ == "__main__":
    main()
