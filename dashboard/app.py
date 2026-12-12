"""PactPilot AI — Dark-mode Streamlit Dashboard for Multi-Agent Contract Management."""

from __future__ import annotations

import sys
from pathlib import Path

# Ensure repository root is importable when launched via `streamlit run dashboard/app.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import httpx
import pandas as pd
import streamlit as st

from config import get_settings
from dashboard.client import DashboardBackendClient
from database.repository import WorkflowRepository
from schemas.workflow import WorkflowReport
from tools.reporting import export_report_csv, export_report_json

st.set_page_config(
    page_title="PactPilot AI | Contract Obligation Manager",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

CUSTOM_CSS = """
<style>
    .stApp {
        background-color: #0B1120;
        color: #F3F4F6;
    }
    .pact-card {
        background: #111827;
        border: 1px solid #1F2937;
        border-radius: 10px;
        padding: 1rem 1.2rem;
        margin-bottom: 0.75rem;
    }
    .badge-high {
        background-color: #7F1D1D;
        color: #FCA5A5;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
    }
    .badge-medium {
        background-color: #78350F;
        color: #FCD34D;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
    }
    .badge-low {
        background-color: #064E3B;
        color: #6EE7B7;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 0.78rem;
        font-weight: 600;
    }
</style>
"""
st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

settings = get_settings()
repo = WorkflowRepository(settings.pactpilot_db_path)


def _api_available(api_url: str) -> bool:
    try:
        resp = httpx.get(f"{api_url.rstrip('/')}/health", timeout=1.5)
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


# Sidebar Controls
with st.sidebar:
    st.title("🛡️ PactPilot AI")
    st.caption("Autonomous Multi-Agent Contract Obligation Manager")

    api_connected = _api_available(settings.pactpilot_api_url)
    use_api = st.toggle(
        "Use FastAPI Backend",
        value=api_connected,
        help="Calls FastAPI for all reads and writes when online; falls back to local SQLite engine.",
    )
    st.caption(f"Backend status: {'🟢 Online' if api_connected else '⚪ Local Engine Mode'}")

    active_api_mode = bool(use_api and api_connected)
    api_key_input = settings.pactpilot_api_key or ""
    user_id_input = "local"
    if active_api_mode:
        api_key_input = st.text_input(
            "API Key (if required)",
            value=api_key_input,
            type="password",
        )
        if settings.pactpilot_trust_user_header:
            st.error(
                "The built-in dashboard cannot supply a verified proxy identity. "
                "Use a proxy-aware dashboard integration or disable trusted-header mode."
            )
            st.stop()
        st.caption(
            "Shared API-key mode uses one service identity. Operator ID is used only "
            "when running the local engine."
        )
    else:
        user_id_input = st.text_input("Operator ID", value="local")

    backend_client = DashboardBackendClient(
        settings=settings,
        repo=repo,
        use_api=active_api_mode,
        api_key=api_key_input,
        user_id=user_id_input,
    )

    provider_options = ["mock", "ollama", "gemini"]
    default_idx = (
        provider_options.index(settings.pactpilot_provider)
        if settings.pactpilot_provider in provider_options
        else 0
    )
    selected_provider = st.selectbox(
        "LLM Provider",
        options=provider_options,
        index=default_idx,
        help="Use 'mock' for deterministic offline execution, 'ollama' for local inference, or 'gemini' with GEMINI_API_KEY.",
    )

    st.divider()
    st.subheader("Workflow History")
    try:
        saved_reports = backend_client.list_reports(limit=25)
    except httpx.HTTPError as exc:
        st.error(f"Failed to load workflow history from backend: {exc}")
        saved_reports = []

    if saved_reports:
        labels = {
            f"{r.contract_filename} ({r.status}) — {r.workflow_id}": r.workflow_id
            for r in saved_reports
        }
        chosen_label = st.selectbox("Select Saved Workflow", options=list(labels.keys()))
        if st.button("Load Selected Workflow", use_container_width=True):
            st.session_state["active_workflow_id"] = labels[chosen_label]
    else:
        st.info("No contracts analyzed yet.")

st.header("Autonomous Multi-Agent Contract Obligation Manager")
st.caption(
    "LangGraph 5-agent orchestration (Supervisor → Extraction → Risk Analysis → Task Planning → Verification) with human-in-the-loop approval."
)

# 1. Contract Upload Section
with st.container(border=True):
    st.subheader("1. Contract Upload & Execution")
    col_up, col_sample = st.columns([3, 1])
    with col_up:
        uploaded_file = st.file_uploader(
            "Upload a business contract (.pdf or .txt, max 5 MB)",
            type=["pdf", "txt"],
        )
    with col_sample:
        sample_path = ROOT_DIR / "sample_data" / "sample_msa.txt"
        load_sample = st.button(
            "Analyze Sample MSA",
            use_container_width=True,
            disabled=not sample_path.exists(),
        )

    analyze_clicked = st.button(
        "Run Multi-Agent Analysis",
        type="primary",
        disabled=uploaded_file is None,
    )

    if analyze_clicked and uploaded_file is not None:
        with st.status("Running multi-agent LangGraph workflow...", expanded=True) as status_box:
            try:
                st.write("Validating & segmenting contract document...")
                report = backend_client.analyze_contract(
                    filename=uploaded_file.name,
                    content=uploaded_file.getvalue(),
                    provider_name=selected_provider,
                )
                st.session_state["active_workflow_id"] = report.workflow_id
                status_box.update(
                    label=f"Workflow {report.workflow_id} finished ({report.status})",
                    state="complete" if report.status == "awaiting_approval" else "error",
                )
            except Exception as exc:
                status_box.update(label=f"Analysis failed: {exc}", state="error")
                st.error(str(exc))

    if load_sample and sample_path.exists():
        with st.status(
            "Running multi-agent workflow on sample_msa.txt...", expanded=True
        ) as status_box:
            try:
                report = backend_client.analyze_contract(
                    filename=sample_path.name,
                    content=sample_path.read_bytes(),
                    provider_name=selected_provider,
                )
                st.session_state["active_workflow_id"] = report.workflow_id
                status_box.update(
                    label=f"Sample workflow {report.workflow_id} finished ({report.status})",
                    state="complete",
                )
            except Exception as exc:
                status_box.update(label=f"Sample analysis failed: {exc}", state="error")
                st.error(str(exc))

active_id = st.session_state.get("active_workflow_id")
active_report: WorkflowReport | None = None
if active_id:
    try:
        active_report = backend_client.get_report(active_id)
    except httpx.HTTPError as exc:
        st.error(f"Failed to load workflow '{active_id}': {exc}")

if active_report is None:
    st.info("Upload a contract or click **Analyze Sample MSA** to start a multi-agent run.")
    st.stop()

# Real observed metrics only (no fabricated metrics)
st.divider()
m1, m2, m3, m4, m5 = st.columns(5)
m1.metric("Workflow Status", active_report.status.replace("_", " ").title())
m2.metric(
    "Obligations",
    len(active_report.extraction.obligations) if active_report.extraction else 0,
)
m3.metric(
    "Risk Findings",
    len(active_report.risks.findings) if active_report.risks else 0,
)
m4.metric(
    "Planned Tasks",
    len(active_report.plan.tasks) if active_report.plan else 0,
)
m5.metric(
    "Revisions / Latency",
    f"{active_report.revision_count} / {active_report.execution_time_ms:.0f} ms",
)

if active_report.error:
    st.error(f"Workflow Error: {active_report.error}")

if active_report.injection_warnings:
    st.warning(
        "Security Scanner Warning — Prompt-injection text detected inside contract and isolated as untrusted data:\n- "
        + "\n- ".join(active_report.injection_warnings)
    )

# 2. Live Agent Execution Status & Verification Results
col_status, col_verify = st.columns(2)

with col_status, st.container(border=True):
    st.subheader("2. Agent Execution Status")
    if active_report.events:
        events_df = pd.DataFrame(
            [
                {
                    "Step": e.step_number,
                    "Agent": e.agent_name,
                    "Status": e.status,
                    "Rev": e.revision_round,
                    "Latency (ms)": e.duration_ms,
                    "Message": e.message,
                }
                for e in active_report.events
            ]
        )
        st.dataframe(events_df, use_container_width=True, hide_index=True)
    else:
        st.info("No execution events recorded.")

with col_verify, st.container(border=True):
    st.subheader("3. Verification Results")
    ver = active_report.verification
    if ver:
        if ver.inconclusive:
            badge = "⚠️ INCONCLUSIVE"
        elif ver.passed:
            badge = "✅ PASSED"
        else:
            badge = "⚠️ FLAGGED"
        st.markdown(
            f"**Result:** {badge} &nbsp;|&nbsp; **Confidence:** `{ver.confidence_score:.2f}` &nbsp;|&nbsp; **Items Checked:** `{ver.checked_items_count}`"
        )
        st.write(ver.summary)
        if ver.issues:
            issues_df = pd.DataFrame(
                [
                    {
                        "ID": i.issue_id,
                        "Target": i.target_agent,
                        "Type": i.issue_type,
                        "Field": i.field_path,
                        "Description": i.description,
                    }
                    for i in ver.issues
                ]
            )
            st.dataframe(issues_df, use_container_width=True, hide_index=True)
    else:
        st.info("Verification did not run.")

# 4. Extracted Obligations & Upcoming Deadlines
col_obl, col_dead = st.columns([3, 2])

with col_obl, st.container(border=True):
    st.subheader("4. Extracted Obligations")
    if active_report.extraction and active_report.extraction.obligations:
        obl_df = pd.DataFrame(
            [
                {
                    "ID": o.obligation_id,
                    "Party": o.party,
                    "Category": o.category,
                    "Deadline": o.deadline_iso or "Unspecified",
                    "Clause": o.clause_ref,
                    "Description": o.description,
                    "Evidence Quote": o.evidence_quote,
                }
                for o in active_report.extraction.obligations
            ]
        )
        st.dataframe(obl_df, use_container_width=True, hide_index=True)
    else:
        st.info("No obligations extracted.")

with col_dead, st.container(border=True):
    st.subheader("5. Upcoming Deadlines & Payments")
    deadline_rows: list[dict[str, str]] = []
    if active_report.extraction:
        for d in active_report.extraction.key_dates:
            deadline_rows.append(
                {
                    "Date": d.date_iso or d.raw_text,
                    "Type": d.label,
                    "Clause": d.clause_ref,
                    "Detail": d.raw_text,
                }
            )
        for p in active_report.extraction.payments:
            deadline_rows.append(
                {
                    "Date": p.due_date_iso or p.schedule,
                    "Type": f"Payment ({p.currency} {p.amount:,.2f})",
                    "Clause": p.clause_ref,
                    "Detail": p.raw_amount,
                }
            )
    if deadline_rows:
        deadline_df = pd.DataFrame(deadline_rows).sort_values(by="Date")
        st.dataframe(deadline_df, use_container_width=True, hide_index=True)
    else:
        st.info("No explicit dates or payment deadlines extracted.")

# 6. Risk Assessment Panel
with st.container(border=True):
    st.subheader("6. Risk Assessment Panel")
    if active_report.risks and active_report.risks.findings:
        st.caption(active_report.risks.summary)
        for finding in active_report.risks.findings:
            badge_cls = f"badge-{finding.severity}"
            st.markdown(
                f"""
                <div class="pact-card">
                    <span class="{badge_cls}">{finding.severity.upper()}</span>
                    &nbsp;<strong>{finding.risk_id}: {finding.title}</strong>
                    &nbsp;<code>{finding.category}</code> &bull; <code>{finding.clause_ref}</code>
                    <p style="margin: 0.45rem 0;">{finding.description}</p>
                    <p style="margin: 0.2rem 0; color: #9CA3AF;"><strong>Evidence:</strong> "{finding.evidence_quote}"</p>
                    <p style="margin: 0.2rem 0; color: #93C5FD;"><strong>Recommendation:</strong> {finding.recommendation}</p>
                    <small style="color: #6B7280;">{finding.disclaimer}</small>
                </div>
                """,
                unsafe_allow_html=True,
            )
    else:
        st.info("No risk findings reported.")

# 7. Actionable Task Checklist & Human Approval Controls
col_tasks, col_hitl = st.columns([3, 2])

with col_tasks, st.container(border=True):
    st.subheader("7. Actionable Compliance Task Checklist")
    if active_report.plan and active_report.plan.tasks:
        tasks_df = pd.DataFrame(
            [
                {
                    "ID": t.task_id,
                    "Title": t.title,
                    "Priority": t.priority.upper(),
                    "Due Date": t.due_date_iso or "TBD",
                    "Owner Role": t.suggested_role,
                    "Depends On": ", ".join(t.dependencies) if t.dependencies else "—",
                    "Status": t.status,
                }
                for t in active_report.plan.tasks
            ]
        )
        st.dataframe(tasks_df, use_container_width=True, hide_index=True)
    else:
        st.info("No compliance tasks generated.")

with col_hitl, st.container(border=True):
    st.subheader("8. Human Approval Controls")
    if active_report.status == "awaiting_approval":
        reviewer_name = st.text_input("Reviewer Name", placeholder="e.g., Jane Doe (Legal Ops)")
        review_comments = st.text_area(
            "Review Notes",
            placeholder="Document any adjustments or sign-off notes...",
        )
        b1, b2 = st.columns(2)
        with b1:
            if st.button("✅ Approve Plan", type="primary", use_container_width=True):
                if not reviewer_name.strip():
                    st.error("Please enter Reviewer Name before approving.")
                else:
                    backend_client.submit_decision(
                        active_report.workflow_id,
                        "approved",
                        reviewer_name,
                        review_comments,
                    )
                    st.rerun()
        with b2:
            if st.button("❌ Reject Plan", use_container_width=True):
                if not reviewer_name.strip():
                    st.error("Please enter Reviewer Name before rejecting.")
                else:
                    backend_client.submit_decision(
                        active_report.workflow_id,
                        "rejected",
                        reviewer_name,
                        review_comments,
                    )
                    st.rerun()
    elif active_report.approval_decision:
        st.success(
            f"Decision: **{active_report.approval_decision.upper()}** by `{active_report.reviewer_name}` at `{active_report.reviewed_at}`"
        )
        if active_report.review_comments:
            st.write(f"Notes: {active_report.review_comments}")
    else:
        st.info(f"Human review unavailable while status is `{active_report.status}`.")

# 9. Agent Execution Audit Logs & 10. Downloadable Reports
col_logs, col_export = st.columns([3, 2])

with col_logs, st.container(border=True):
    st.subheader("9. Persistent Audit Logs")
    if active_report.audit_logs:
        audit_df = pd.DataFrame(
            [
                {
                    "Timestamp": log.timestamp,
                    "Actor": log.actor,
                    "Action": log.action,
                    "Details": str(log.details),
                }
                for log in active_report.audit_logs
            ]
        )
        st.dataframe(audit_df, use_container_width=True, hide_index=True)
    else:
        st.info("No audit entries available.")

with col_export, st.container(border=True):
    st.subheader("10. Downloadable Reports")
    st.download_button(
        "Download JSON Report",
        data=export_report_json(active_report),
        file_name=f"{active_report.workflow_id}_report.json",
        mime="application/json",
        use_container_width=True,
    )
    st.download_button(
        "Download CSV Checklist & Findings",
        data=export_report_csv(active_report),
        file_name=f"{active_report.workflow_id}_report.csv",
        mime="text/csv",
        use_container_width=True,
    )
