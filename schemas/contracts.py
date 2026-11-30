"""Contract extraction Pydantic schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class ContractParty(BaseModel):
    """A legal entity or individual named in the contract."""

    name: str = Field(..., min_length=1)
    role: str = Field(..., min_length=1, description="e.g., Vendor, Client, Licensor")
    contact: str | None = Field(default=None)


class PaymentTerm(BaseModel):
    """Structured financial payment obligation."""

    payment_id: str = Field(..., min_length=1)
    amount: float = Field(..., ge=0)
    currency: str = Field(default="USD", min_length=1, max_length=10)
    raw_amount: str = Field(..., min_length=1)
    due_date_iso: str | None = Field(default=None, description="YYYY-MM-DD if known")
    schedule: str = Field(default="one-time")
    clause_ref: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)


class ContractDate(BaseModel):
    """Key date or milestone identified in the contract."""

    label: str = Field(..., min_length=1)
    date_iso: str | None = Field(default=None, description="Normalized YYYY-MM-DD date")
    raw_text: str = Field(..., min_length=1)
    clause_ref: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)


class Obligation(BaseModel):
    """A concrete contractual duty assigned to a party."""

    obligation_id: str = Field(..., min_length=1)
    party: str = Field(..., min_length=1)
    description: str = Field(..., min_length=1)
    category: str = Field(
        default="operational",
        description="e.g., payment, delivery, reporting, confidentiality, compliance, termination",
    )
    deadline_iso: str | None = Field(default=None)
    raw_deadline: str | None = Field(default=None)
    amount: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None)
    clause_ref: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)

    @field_validator("description", "party", "clause_ref", "evidence_quote")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be empty or whitespace")
        return cleaned


class TerminationCondition(BaseModel):
    """Condition governing contract termination or renewal."""

    condition_id: str = Field(..., min_length=1)
    trigger: str = Field(..., min_length=1)
    notice_period_days: int | None = Field(default=None, ge=0)
    effect: str = Field(..., min_length=1)
    clause_ref: str = Field(..., min_length=1)
    evidence_quote: str = Field(..., min_length=1)


class ContractExtractionResult(BaseModel):
    """Complete structured output from the Contract Extraction Agent."""

    contract_title: str = Field(default="Untitled Contract")
    effective_date: str | None = Field(default=None)
    expiration_date: str | None = Field(default=None)
    parties: list[ContractParty] = Field(default_factory=list)
    payments: list[PaymentTerm] = Field(default_factory=list)
    key_dates: list[ContractDate] = Field(default_factory=list)
    obligations: list[Obligation] = Field(default_factory=list)
    termination_conditions: list[TerminationCondition] = Field(default_factory=list)
    summary: str = Field(default="")
