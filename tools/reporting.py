"""JSON and CSV export utilities for contract analysis reports."""

from __future__ import annotations

import csv
import io

from schemas.workflow import WorkflowReport


def export_report_json(report: WorkflowReport) -> str:
    """Serialize WorkflowReport to formatted JSON."""
    return report.model_dump_json(indent=2)


def export_report_csv(report: WorkflowReport) -> str:
    """Export extracted obligations, payments, risks, and compliance tasks to CSV."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "section",
            "item_id",
            "title_or_party",
            "description",
            "severity_or_priority",
            "due_date_iso",
            "amount",
            "currency",
            "clause_ref",
            "status_or_role",
            "evidence_quote",
        ]
    )

    if report.extraction:
        for obl in report.extraction.obligations:
            writer.writerow(
                [
                    "OBLIGATION",
                    obl.obligation_id,
                    obl.party,
                    obl.description,
                    obl.category,
                    obl.deadline_iso or "",
                    obl.amount if obl.amount is not None else "",
                    obl.currency or "",
                    obl.clause_ref,
                    "",
                    obl.evidence_quote,
                ]
            )
        for pay in report.extraction.payments:
            writer.writerow(
                [
                    "PAYMENT",
                    pay.payment_id,
                    pay.schedule,
                    pay.raw_amount,
                    "",
                    pay.due_date_iso or "",
                    pay.amount,
                    pay.currency,
                    pay.clause_ref,
                    "",
                    pay.evidence_quote,
                ]
            )

    if report.risks:
        for risk in report.risks.findings:
            writer.writerow(
                [
                    "RISK",
                    risk.risk_id,
                    risk.title,
                    risk.description,
                    risk.severity,
                    "",
                    "",
                    "",
                    risk.clause_ref,
                    risk.category,
                    risk.evidence_quote,
                ]
            )

    if report.plan:
        for task in report.plan.tasks:
            writer.writerow(
                [
                    "TASK",
                    task.task_id,
                    task.title,
                    task.description,
                    task.priority,
                    task.due_date_iso or "",
                    "",
                    "",
                    task.source_obligation_id or "",
                    f"{task.suggested_role} ({task.status})",
                    task.acceptance_criteria,
                ]
            )

    return buffer.getvalue()
