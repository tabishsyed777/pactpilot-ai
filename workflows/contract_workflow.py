"""LangGraph multi-agent orchestration for contract obligation analysis."""

from __future__ import annotations

import time
import uuid
from typing import Any

from langgraph.graph import END, START, StateGraph

from agents.base import make_audit_log, make_event
from agents.extraction_agent import ContractExtractionAgent
from agents.planning_agent import TaskPlanningAgent
from agents.risk_agent import RiskAnalysisAgent
from agents.supervisor import SupervisorAgent
from agents.verification_agent import VerificationAgent
from config import Settings, get_settings
from providers.base import LLMProvider, ProviderError, ProviderTimeoutError
from providers.factory import create_provider
from schemas.workflow import WorkflowReport, utc_now_iso
from tools.document_processor import ContractDocument
from tools.logging_utils import get_logger
from workflows.state import ContractWorkflowState

logger = get_logger("pactpilot.workflow")


def _remaining_timeout(state: ContractWorkflowState) -> float:
    elapsed = time.monotonic() - float(state.get("started_monotonic", time.monotonic()))
    wf_limit = float(state.get("workflow_timeout_seconds", 180.0))
    llm_limit = float(state.get("llm_timeout_seconds", 45.0))
    remaining = wf_limit - elapsed
    if remaining <= 0:
        raise ProviderTimeoutError(f"Workflow timeout ({wf_limit}s) exceeded.")
    return min(llm_limit, remaining)


def build_contract_graph(provider: LLMProvider):
    """Construct and compile the 5-agent LangGraph StateGraph."""
    supervisor = SupervisorAgent()
    extractor = ContractExtractionAgent()
    risk_analyzer = RiskAnalysisAgent()
    planner = TaskPlanningAgent()
    verifier = VerificationAgent()

    def supervisor_node(state: ContractWorkflowState) -> dict[str, Any]:
        t0 = time.monotonic()
        events = list(state.get("events", []))
        audit_logs = list(state.get("audit_logs", []))
        step_num = int(state.get("step_counter", 0)) + 1

        try:
            _remaining_timeout(state)
        except ProviderTimeoutError as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=supervisor.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=int(state.get("revision_count", 0)),
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "next_agent": "finalize",
                "status": "timed_out",
                "error": str(exc),
                "events": events,
            }

        target, updates = supervisor.decide_next_step(dict(state))
        is_reroute = updates.get("revision_count", state.get("revision_count", 0)) > state.get(
            "revision_count", 0
        )
        evt_status = "rerouted" if is_reroute else "completed"
        msg = (
            f"Rerouting to '{target}' (revision {updates['revision_count']}/{state.get('max_revisions', 3)})"
            if is_reroute
            else f"Routing workflow to '{target}'"
        )
        events.append(
            make_event(
                workflow_id=state["workflow_id"],
                step_number=step_num,
                agent_name=supervisor.name,
                status=evt_status,
                duration_ms=(time.monotonic() - t0) * 1000,
                revision_round=int(updates.get("revision_count", state.get("revision_count", 0))),
                message=msg,
                details={"target": target},
            )
        )
        if is_reroute:
            audit_logs.append(
                make_audit_log(
                    workflow_id=state["workflow_id"],
                    actor=supervisor.name,
                    action="verification_reroute",
                    details={
                        "target": target,
                        "revision_count": updates["revision_count"],
                        "feedback": updates.get("revision_feedback", []),
                    },
                )
            )
        elif (
            (verification := state.get("verification")) is not None
            and not verification.passed
            and target == "finalize"
        ):
            audit_logs.append(
                make_audit_log(
                    workflow_id=state["workflow_id"],
                    actor=supervisor.name,
                    action="max_revisions_reached",
                    details={
                        "revision_count": state.get("revision_count", 0),
                        "remaining_issues": len(verification.issues),
                    },
                )
            )

        updates["step_counter"] = step_num
        updates["events"] = events
        updates["audit_logs"] = audit_logs
        return updates

    def extraction_node(state: ContractWorkflowState) -> dict[str, Any]:
        t0 = time.monotonic()
        events = list(state.get("events", []))
        step_num = int(state.get("step_counter", 0)) + 1
        rev = int(state.get("revision_count", 0))
        try:
            timeout = _remaining_timeout(state)
            result = extractor.run(
                provider=provider,
                contract_text=state["contract_text"],
                clauses_summary=state.get("clauses_summary", ""),
                revision_feedback=state.get("revision_feedback"),
                timeout_seconds=timeout,
            )
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=extractor.name,
                    status="completed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=result.summary,
                    details={
                        "obligations": len(result.obligations),
                        "payments": len(result.payments),
                    },
                )
            )
            return {
                "step_counter": step_num,
                "extraction": result,
                "events": events,
            }
        except ProviderTimeoutError as exc:
            logger.warning("Extraction timed out", extra={"extra_fields": {"error": str(exc)}})
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=extractor.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "timed_out",
                "error": str(exc),
                "events": events,
            }
        except (ProviderError, Exception) as exc:
            logger.exception("Extraction failed", extra={"extra_fields": {"error": str(exc)}})
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=extractor.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "failed",
                "error": str(exc),
                "events": events,
            }

    def risk_node(state: ContractWorkflowState) -> dict[str, Any]:
        t0 = time.monotonic()
        events = list(state.get("events", []))
        step_num = int(state.get("step_counter", 0)) + 1
        rev = int(state.get("revision_count", 0))
        try:
            timeout = _remaining_timeout(state)
            extraction = state.get("extraction")
            if extraction is None:
                raise RuntimeError("RiskAnalysisAgent requires completed extraction.")
            result = risk_analyzer.run(
                provider=provider,
                contract_text=state["contract_text"],
                extraction=extraction,
                injection_warnings=state.get("injection_warnings", []),
                revision_feedback=state.get("revision_feedback"),
                timeout_seconds=timeout,
            )
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=risk_analyzer.name,
                    status="completed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=result.summary,
                    details={
                        "overall_risk": result.overall_risk_level,
                        "findings": len(result.findings),
                    },
                )
            )
            return {"step_counter": step_num, "risks": result, "events": events}
        except ProviderTimeoutError as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=risk_analyzer.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "timed_out",
                "error": str(exc),
                "events": events,
            }
        except (ProviderError, Exception) as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=risk_analyzer.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "failed",
                "error": str(exc),
                "events": events,
            }

    def planning_node(state: ContractWorkflowState) -> dict[str, Any]:
        t0 = time.monotonic()
        events = list(state.get("events", []))
        step_num = int(state.get("step_counter", 0)) + 1
        rev = int(state.get("revision_count", 0))
        try:
            timeout = _remaining_timeout(state)
            extraction = state.get("extraction")
            risks = state.get("risks")
            if extraction is None or risks is None:
                raise RuntimeError("TaskPlanningAgent requires extraction and risk analysis.")
            result = planner.run(
                provider=provider,
                contract_text=state["contract_text"],
                extraction=extraction,
                risks=risks,
                revision_feedback=state.get("revision_feedback"),
                timeout_seconds=timeout,
            )
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=planner.name,
                    status="completed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=result.checklist_summary,
                    details={"tasks": len(result.tasks)},
                )
            )
            return {"step_counter": step_num, "plan": result, "events": events}
        except ProviderTimeoutError as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=planner.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "timed_out",
                "error": str(exc),
                "events": events,
            }
        except (ProviderError, Exception) as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=planner.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "failed",
                "error": str(exc),
                "events": events,
            }

    def verification_node(state: ContractWorkflowState) -> dict[str, Any]:
        t0 = time.monotonic()
        events = list(state.get("events", []))
        step_num = int(state.get("step_counter", 0)) + 1
        rev = int(state.get("revision_count", 0))
        try:
            timeout = _remaining_timeout(state)
            extraction = state.get("extraction")
            risks = state.get("risks")
            plan = state.get("plan")
            if extraction is None or risks is None or plan is None:
                raise RuntimeError("VerificationAgent requires extraction, risks, and plan.")
            result = verifier.run(
                provider=provider,
                contract_text=state["contract_text"],
                extraction=extraction,
                risks=risks,
                plan=plan,
                timeout_seconds=timeout,
            )
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=verifier.name,
                    status="completed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=result.summary,
                    details={
                        "passed": result.passed,
                        "issues": len(result.issues),
                        "confidence": result.confidence_score,
                    },
                )
            )
            return {"step_counter": step_num, "verification": result, "events": events}
        except ProviderTimeoutError as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=verifier.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "timed_out",
                "error": str(exc),
                "events": events,
            }
        except (ProviderError, Exception) as exc:
            events.append(
                make_event(
                    workflow_id=state["workflow_id"],
                    step_number=step_num,
                    agent_name=verifier.name,
                    status="failed",
                    duration_ms=(time.monotonic() - t0) * 1000,
                    revision_round=rev,
                    message=str(exc),
                )
            )
            return {
                "step_counter": step_num,
                "status": "failed",
                "error": str(exc),
                "events": events,
            }

    def finalize_node(state: ContractWorkflowState) -> dict[str, Any]:
        audit_logs = list(state.get("audit_logs", []))
        current_status = state.get("status", "running")
        final_status = (
            current_status if current_status in ("failed", "timed_out") else "awaiting_approval"
        )
        audit_logs.append(
            make_audit_log(
                workflow_id=state["workflow_id"],
                actor="WorkflowEngine",
                action="workflow_completed"
                if final_status == "awaiting_approval"
                else f"workflow_{final_status}",
                details={
                    "status": final_status,
                    "revision_count": state.get("revision_count", 0),
                    "error": state.get("error"),
                },
            )
        )
        return {"status": final_status, "audit_logs": audit_logs}

    def route_from_supervisor(state: ContractWorkflowState) -> str:
        return state.get("next_agent", "finalize")

    graph = StateGraph(ContractWorkflowState)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("extraction", extraction_node)
    graph.add_node("risk", risk_node)
    graph.add_node("planning", planning_node)
    graph.add_node("verification", verification_node)
    graph.add_node("finalize", finalize_node)

    graph.add_edge(START, "supervisor")
    graph.add_conditional_edges(
        "supervisor",
        route_from_supervisor,
        {
            "extraction": "extraction",
            "risk": "risk",
            "planning": "planning",
            "verification": "verification",
            "finalize": "finalize",
        },
    )
    graph.add_edge("extraction", "supervisor")
    graph.add_edge("risk", "supervisor")
    graph.add_edge("planning", "supervisor")
    graph.add_edge("verification", "supervisor")
    graph.add_edge("finalize", END)

    return graph.compile()


def run_contract_workflow(
    *,
    document: ContractDocument,
    provider: LLMProvider | None = None,
    settings: Settings | None = None,
    workflow_id: str | None = None,
    owner_id: str = "local",
    max_revisions: int | None = None,
    llm_timeout_seconds: float | None = None,
    workflow_timeout_seconds: float | None = None,
) -> WorkflowReport:
    """Execute the complete multi-agent contract analysis workflow and return a WorkflowReport."""
    cfg = settings or get_settings()
    active_provider = provider or create_provider(cfg)
    wf_id = workflow_id or f"wf-{uuid.uuid4().hex[:12]}"
    created_at = utc_now_iso()
    started = time.monotonic()

    clauses_summary = "\n".join(
        f"- {clause.clause_ref}: {clause.text.splitlines()[0][:100]}" for clause in document.clauses
    )

    initial_audit = [
        make_audit_log(
            workflow_id=wf_id,
            actor="DocumentProcessor",
            action="contract_ingested",
            details={
                "filename": document.filename,
                "file_type": document.file_type,
                "sha256": document.sha256,
                "size_bytes": document.size_bytes,
                "injection_warnings": document.injection_warnings,
            },
        )
    ]

    initial_state: ContractWorkflowState = {
        "workflow_id": wf_id,
        "contract_filename": document.filename,
        "contract_text": document.clean_text,
        "clauses_summary": clauses_summary,
        "injection_warnings": document.injection_warnings,
        "objective": "Extract contractual obligations, analyze risks, generate compliance plan, and verify against source text.",
        "revision_count": 0,
        "max_revisions": max_revisions
        if max_revisions is not None
        else cfg.pactpilot_max_revisions,
        "step_counter": 0,
        "started_monotonic": started,
        "llm_timeout_seconds": (
            llm_timeout_seconds
            if llm_timeout_seconds is not None
            else cfg.pactpilot_llm_timeout_seconds
        ),
        "workflow_timeout_seconds": (
            workflow_timeout_seconds
            if workflow_timeout_seconds is not None
            else cfg.pactpilot_workflow_timeout_seconds
        ),
        "extraction": None,
        "risks": None,
        "plan": None,
        "verification": None,
        "revision_feedback": [],
        "events": [],
        "audit_logs": initial_audit,
        "status": "running",
        "error": None,
    }

    compiled = build_contract_graph(active_provider)
    final_state = compiled.invoke(initial_state, config={"recursion_limit": 60})
    elapsed_ms = round((time.monotonic() - started) * 1000, 2)

    return WorkflowReport(
        workflow_id=wf_id,
        owner_id=owner_id,
        contract_filename=document.filename,
        contract_sha256=document.sha256,
        file_type=document.file_type,
        status=final_state.get("status", "failed"),  # type: ignore[arg-type]
        provider_used=active_provider.provider_name,
        created_at=created_at,
        updated_at=utc_now_iso(),
        execution_time_ms=elapsed_ms,
        revision_count=int(final_state.get("revision_count", 0)),
        max_revisions=int(initial_state["max_revisions"]),
        injection_warnings=document.injection_warnings,
        extraction=final_state.get("extraction"),
        risks=final_state.get("risks"),
        plan=final_state.get("plan"),
        verification=final_state.get("verification"),
        events=list(final_state.get("events", [])),
        audit_logs=list(final_state.get("audit_logs", [])),
        error=final_state.get("error"),
    )
