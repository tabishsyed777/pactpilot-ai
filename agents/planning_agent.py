"""Task Planning Agent converting verified obligations into an actionable compliance DAG."""

from __future__ import annotations

from agents.base import UNTRUSTED_DATA_SECURITY_DIRECTIVE, generate_with_json_repair
from providers.base import LLMProvider
from schemas.contracts import ContractExtractionResult
from schemas.risks import RiskAnalysisResult
from schemas.tasks import CompliancePlanResult
from tools.document_processor import wrap_untrusted_contract

PLANNING_SYSTEM_PROMPT = f"""You are the Task Planning Agent in PactPilot AI.
{UNTRUSTED_DATA_SECURITY_DIRECTIVE}

Your task:
- Convert extracted contractual obligations and risks into actionable compliance tasks.
- Assign priority (low, medium, high, critical), due_date_iso, suggested_role, and acceptance criteria.
- Define task dependencies using valid task_ids with ZERO circular dependencies (strict DAG).
- Reference source_obligation_id when a task maps to an extracted obligation."""


class TaskPlanningAgent:
    """Converts obligations and risks into a dependency-validated compliance plan."""

    name = "TaskPlanningAgent"

    def run(
        self,
        *,
        provider: LLMProvider,
        contract_text: str,
        extraction: ContractExtractionResult,
        risks: RiskAnalysisResult,
        revision_feedback: list[str] | None = None,
        timeout_seconds: float = 45.0,
    ) -> CompliancePlanResult:
        feedback_section = ""
        if revision_feedback:
            joined = "\n- ".join(revision_feedback)
            feedback_section = f"\n\nREVISION FEEDBACK TO FIX:\n- {joined}\n"

        user_prompt = (
            f"Extraction JSON:\n{extraction.model_dump_json()}\n\n"
            f"Risk Analysis JSON:\n{risks.model_dump_json()}\n"
            f"{feedback_section}\n"
            f"{wrap_untrusted_contract(contract_text)}"
        )
        return generate_with_json_repair(
            provider=provider,
            system_prompt=PLANNING_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            schema=CompliancePlanResult,
            timeout_seconds=timeout_seconds,
        )
