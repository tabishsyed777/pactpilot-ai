"""Contract Extraction Agent producing Pydantic-validated structured contract data."""

from __future__ import annotations

from agents.base import UNTRUSTED_DATA_SECURITY_DIRECTIVE, generate_with_json_repair
from providers.base import LLMProvider
from schemas.contracts import ContractExtractionResult
from tools.document_processor import wrap_untrusted_contract

EXTRACTION_SYSTEM_PROMPT = f"""You are the Contract Extraction Agent in PactPilot AI.
{UNTRUSTED_DATA_SECURITY_DIRECTIVE}

Your task:
- Extract contract title, effective date, expiration date, parties, payment terms, key dates,
  contractual obligations, and termination conditions.
- Normalize dates to YYYY-MM-DD when determinable.
- Preserve exact clause references (e.g., "Clause 2") and verbatim evidence_quote substrings
  copied directly from the contract text.
- Never invent obligations, amounts, or dates not present in the contract."""


class ContractExtractionAgent:
    """Extracts parties, dates, payments, obligations, and termination clauses."""

    name = "ContractExtractionAgent"

    def run(
        self,
        *,
        provider: LLMProvider,
        contract_text: str,
        clauses_summary: str,
        revision_feedback: list[str] | None = None,
        timeout_seconds: float = 45.0,
    ) -> ContractExtractionResult:
        feedback_section = ""
        if revision_feedback:
            joined = "\n- ".join(revision_feedback)
            feedback_section = f"\n\nREVISION FEEDBACK TO FIX:\n- {joined}\n"

        user_prompt = (
            f"Contract Clauses Overview:\n{clauses_summary}\n"
            f"{feedback_section}\n"
            f"{wrap_untrusted_contract(contract_text)}"
        )
        return generate_with_json_repair(
            provider=provider,
            system_prompt=EXTRACTION_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            schema=ContractExtractionResult,
            timeout_seconds=timeout_seconds,
        )
