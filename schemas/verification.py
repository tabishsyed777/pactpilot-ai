"""Verification agent Pydantic schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

VerificationTarget = Literal["extraction", "risk", "planning"]
VerificationIssueType = Literal[
    "hallucination",
    "unsupported_claim",
    "date_mismatch",
    "amount_mismatch",
    "missing_evidence",
    "insufficient_evidence",
    "duplicate_obligation",
    "circular_dependency",
    "invalid_schema",
]


class VerificationIssue(BaseModel):
    """Single validation problem detected by the Verification Agent."""

    issue_id: str = Field(..., min_length=1)
    target_agent: VerificationTarget
    field_path: str = Field(..., min_length=1)
    item_id: str | None = Field(default=None)
    issue_type: VerificationIssueType
    description: str = Field(..., min_length=1)
    expected_evidence: str | None = Field(default=None)


class VerificationResult(BaseModel):
    """Outcome of verifying agent outputs against original contract text."""

    passed: bool
    inconclusive: bool = Field(default=False)
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    checked_items_count: int = Field(default=0, ge=0)
    issues: list[VerificationIssue] = Field(default_factory=list)
    revision_target: VerificationTarget | None = Field(default=None)
    summary: str = Field(default="")
