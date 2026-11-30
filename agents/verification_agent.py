"""Verification Agent validating evidence grounding, dates, amounts, and DAG integrity."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agents.base import UNTRUSTED_DATA_SECURITY_DIRECTIVE, generate_with_json_repair
from providers.base import LLMProvider
from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult
from schemas.verification import VerificationIssue, VerificationResult, VerificationTarget
from tools.document_processor import wrap_untrusted_contract
from tools.evidence import verify_outputs_against_document


class SemanticAuditResponse(BaseModel):
    """Optional semantic contradiction/omission findings from an LLM verifier pass."""

    issues: list[VerificationIssue] = Field(default_factory=list)


SEMANTIC_VERIFICATION_PROMPT = f"""You are the Verification Agent in PactPilot AI.
{UNTRUSTED_DATA_SECURITY_DIRECTIVE}

Your task:
- Compare the extracted JSON, risk findings, and compliance plan against the contract text.
- Report ONLY clear semantic errors, unsupported claims, misattributed parties, or missed critical payment/delivery obligations.
- Do not repeat formatting nitpicks. Return an empty issues list if outputs accurately reflect the contract."""


class VerificationAgent:
    """Validates all agent outputs against the original contract document."""

    name = "VerificationAgent"

    def run(
        self,
        *,
        provider: LLMProvider,
        contract_text: str,
        extraction: ContractExtractionResult,
        risks: RiskAnalysisResult,
        plan: CompliancePlanResult,
        timeout_seconds: float = 45.0,
    ) -> VerificationResult:
        # 1. Authoritative deterministic verification (quotes, clauses, dates, amounts, duplicates, DAG, emptiness).
        deterministic_result = verify_outputs_against_document(
            document_text=contract_text,
            extraction=extraction,
            risks=risks,
            plan=plan,
        )
        if not deterministic_result.passed or provider.provider_name == "mock":
            return deterministic_result

        # 2. For real LLM providers (Ollama/Gemini), run an additional semantic cross-check.
        user_prompt = (
            f"Extraction JSON:\n{extraction.model_dump_json()}\n\n"
            f"Risk Analysis JSON:\n{risks.model_dump_json()}\n\n"
            f"Compliance Plan JSON:\n{plan.model_dump_json()}\n\n"
            f"{wrap_untrusted_contract(contract_text)}"
        )
        semantic = generate_with_json_repair(
            provider=provider,
            system_prompt=SEMANTIC_VERIFICATION_PROMPT,
            user_prompt=user_prompt,
            schema=SemanticAuditResponse,
            timeout_seconds=timeout_seconds,
        )
        if not semantic.issues:
            return deterministic_result

        merged_issues = list(deterministic_result.issues) + list(semantic.issues)
        targets = {issue.target_agent for issue in merged_issues}
        revision_target: VerificationTarget = "extraction"
        for candidate in ("extraction", "risk", "planning"):
            if candidate in targets:
                revision_target = candidate  # type: ignore[assignment]
                break

        checked = max(deterministic_result.checked_items_count, 1)
        confidence = round(max(0.0, 1.0 - (len(merged_issues) / checked)), 3)
        return VerificationResult(
            passed=False,
            inconclusive=deterministic_result.inconclusive,
            confidence_score=confidence,
            checked_items_count=deterministic_result.checked_items_count,
            issues=merged_issues,
            revision_target=revision_target,
            summary=(
                f"Semantic verification flagged {len(semantic.issues)} additional issue(s); "
                f"routing revision to {revision_target}."
            ),
        )
