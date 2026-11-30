"""Supervisor Agent responsible for routing, state supervision, and loop prevention."""

from __future__ import annotations

from typing import Any, Literal

from schemas.verification import VerificationResult

RouteTarget = Literal["extraction", "risk", "planning", "verification", "finalize"]


def route_after_verification(
    verification: VerificationResult,
    revision_count: int,
    max_revisions: int = 3,
) -> Literal["extraction", "risk", "planning", "finalize"]:
    """Determine the next node after verification while enforcing bounded revision loops."""
    if verification.passed:
        return "finalize"
    if revision_count >= max_revisions:
        return "finalize"
    target = verification.revision_target or "extraction"
    if target in ("extraction", "risk", "planning"):
        return target
    return "extraction"


class SupervisorAgent:
    """Coordinates specialized agents, maintains workflow state, and prevents infinite loops."""

    name = "SupervisorAgent"
    MAX_TOTAL_STEPS = 40

    def decide_next_step(self, state: dict[str, Any]) -> tuple[RouteTarget, dict[str, Any]]:
        """Inspect shared workflow state and return the next agent target and state updates."""
        step_counter = int(state.get("step_counter", 0))
        revision_count = int(state.get("revision_count", 0))
        max_revisions = int(state.get("max_revisions", 3))

        if state.get("status") in ("failed", "timed_out"):
            return "finalize", {"next_agent": "finalize"}

        if step_counter >= self.MAX_TOTAL_STEPS:
            return "finalize", {
                "next_agent": "finalize",
                "status": "failed",
                "error": f"Supervisor halted workflow after exceeding {self.MAX_TOTAL_STEPS} steps.",
            }

        if state.get("extraction") is None:
            return "extraction", {"next_agent": "extraction"}

        if state.get("risks") is None:
            return "risk", {"next_agent": "risk"}

        if state.get("plan") is None:
            return "planning", {"next_agent": "planning"}

        verification: VerificationResult | None = state.get("verification")
        if verification is None:
            return "verification", {"next_agent": "verification"}

        target = route_after_verification(
            verification=verification,
            revision_count=revision_count,
            max_revisions=max_revisions,
        )
        if target == "finalize":
            return "finalize", {"next_agent": "finalize"}

        feedback_lines = [
            f"[{issue.issue_type}] {issue.field_path}: {issue.description}"
            for issue in verification.issues
        ]
        updates: dict[str, Any] = {
            "next_agent": target,
            "revision_count": revision_count + 1,
            "revision_feedback": feedback_lines,
            "verification": None,
        }
        # If upstream extraction failed verification, regenerate downstream plan afterwards
        if target == "extraction":
            updates["plan"] = None
        return target, updates
