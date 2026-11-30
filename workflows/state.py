"""Shared TypedDict state for the LangGraph multi-agent contract workflow."""

from __future__ import annotations

from typing import TypedDict

from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult
from schemas.verification import VerificationResult
from schemas.workflow import AgentExecutionEvent, AuditLogEntry


class ContractWorkflowState(TypedDict, total=False):
    """Mutable workflow state passed across LangGraph agent nodes."""

    workflow_id: str
    contract_filename: str
    contract_text: str
    clauses_summary: str
    injection_warnings: list[str]
    objective: str
    next_agent: str
    revision_count: int
    max_revisions: int
    step_counter: int
    started_monotonic: float
    llm_timeout_seconds: float
    workflow_timeout_seconds: float
    extraction: ContractExtractionResult | None
    risks: RiskAnalysisResult | None
    plan: CompliancePlanResult | None
    verification: VerificationResult | None
    revision_feedback: list[str]
    events: list[AgentExecutionEvent]
    audit_logs: list[AuditLogEntry]
    status: str
    error: str | None
