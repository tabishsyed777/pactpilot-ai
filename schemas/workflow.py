"""Workflow state, execution timeline, audit log, and API report schemas."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult
from schemas.verification import VerificationResult

WorkflowStatus = Literal[
    "pending",
    "running",
    "awaiting_approval",
    "approved",
    "rejected",
    "failed",
    "timed_out",
]
HumanDecision = Literal["approved", "rejected"]


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


class AgentExecutionEvent(BaseModel):
    """Single agent execution step in the workflow timeline."""

    event_id: str = Field(..., min_length=1)
    workflow_id: str = Field(..., min_length=1)
    step_number: int = Field(..., ge=1)
    agent_name: str = Field(..., min_length=1)
    status: Literal["started", "completed", "failed", "rerouted", "skipped"]
    timestamp: str = Field(default_factory=utc_now_iso)
    duration_ms: float = Field(default=0.0, ge=0.0)
    revision_round: int = Field(default=0, ge=0)
    message: str = Field(default="")
    details: dict[str, Any] = Field(default_factory=dict)


class AuditLogEntry(BaseModel):
    """Immutable audit log entry for workflow and human review actions."""

    log_id: str = Field(..., min_length=1)
    workflow_id: str = Field(..., min_length=1)
    timestamp: str = Field(default_factory=utc_now_iso)
    actor: str = Field(..., min_length=1)
    action: str = Field(..., min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class ApprovalRequest(BaseModel):
    """Human-in-the-loop approval or rejection payload."""

    decision: HumanDecision
    reviewer_name: str = Field(..., min_length=1, max_length=120)
    comments: str = Field(default="", max_length=2000)


class WorkflowReport(BaseModel):
    """Persisted end-to-end state and report for a contract analysis workflow."""

    workflow_id: str = Field(..., min_length=1)
    owner_id: str = Field(default="local", min_length=1)
    contract_filename: str = Field(..., min_length=1)
    contract_sha256: str = Field(..., min_length=1)
    file_type: Literal["pdf", "txt"]
    status: WorkflowStatus = Field(default="pending")
    provider_used: str = Field(default="mock")
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)
    execution_time_ms: float = Field(default=0.0, ge=0.0)
    revision_count: int = Field(default=0, ge=0)
    max_revisions: int = Field(default=3, ge=1)
    injection_warnings: list[str] = Field(default_factory=list)
    extraction: ContractExtractionResult | None = Field(default=None)
    risks: RiskAnalysisResult | None = Field(default=None)
    plan: CompliancePlanResult | None = Field(default=None)
    verification: VerificationResult | None = Field(default=None)
    approval_decision: HumanDecision | None = Field(default=None)
    reviewer_name: str | None = Field(default=None)
    review_comments: str | None = Field(default=None)
    reviewed_at: str | None = Field(default=None)
    events: list[AgentExecutionEvent] = Field(default_factory=list)
    audit_logs: list[AuditLogEntry] = Field(default_factory=list)
    error: str | None = Field(default=None)
