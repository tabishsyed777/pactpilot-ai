"""Risk analysis Pydantic schemas."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

RiskSeverity = Literal["low", "medium", "high"]
RiskCategory = Literal[
    "conflicting_clause",
    "ambiguous_term",
    "missing_information",
    "compliance_gap",
    "financial_exposure",
    "prompt_injection_attempt",
]

NON_LEGAL_ADVICE_DISCLAIMER = (
    "Informational contract risk signal only; not formal legal advice. "
    "Review findings with qualified legal counsel before acting."
)


class RiskFinding(BaseModel):
    """Evidence-grounded contractual risk finding."""

    risk_id: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    severity: RiskSeverity
    category: RiskCategory
    description: str = Field(..., min_length=1)
    clause_ref: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)
    recommendation: str = Field(..., min_length=1)
    disclaimer: str = Field(default=NON_LEGAL_ADVICE_DISCLAIMER)


class RiskAnalysisResult(BaseModel):
    """Structured output produced by the Risk Analysis Agent."""

    overall_risk_level: RiskSeverity = Field(default="low")
    findings: list[RiskFinding] = Field(default_factory=list)
    summary: str = Field(default="")
