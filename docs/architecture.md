# PactPilot AI — Technical Architecture Notes

## State Machine & Bounded Revision Loop

`workflows/contract_workflow.py` compiles a `StateGraph(ContractWorkflowState)` with six nodes:

1. `supervisor` — Evaluates workflow progress, timeout budget (`_remaining_timeout`), and step ceiling (`MAX_TOTAL_STEPS = 40`).
2. `extraction` — Invokes `ContractExtractionAgent` to produce `ContractExtractionResult`.
3. `risk` — Invokes `RiskAnalysisAgent` to produce `RiskAnalysisResult`.
4. `planning` — Invokes `TaskPlanningAgent` to produce `CompliancePlanResult` (DAG-validated).
5. `verification` — Invokes `VerificationAgent` (`verify_outputs_against_document`).
6. `finalize` — Marks workflow as `awaiting_approval` (or `failed`/`timed_out` on error) and writes completion audit log.

When `VerificationAgent` flags issues and `revision_count < max_revisions` (default `3`), `SupervisorAgent` increments `revision_count`, attaches `revision_feedback` strings describing each issue, clears `verification` (and `plan` when rerouting to `extraction`), and routes back to the earliest failing upstream agent (`extraction` -> `risk` -> `planning`).

## Security Model

- **File Validation**: Rejects unsupported extensions, empty files, corrupted PDFs, and payloads over `PACTPILOT_MAX_FILE_SIZE_BYTES` (default `5 MB`).
- **Untrusted Data Isolation**: Contract text is scanned by `detect_prompt_injections`, sanitized against delimiter spoofing, and wrapped inside `<UNTRUSTED_CONTRACT_DOCUMENT>` tags accompanied by `UNTRUSTED_DATA_SECURITY_DIRECTIVE`.
- **No Unapproved External Actions**: Workflow execution ends at `awaiting_approval`. Human approval or rejection is explicitly recorded with reviewer identity and timestamp in SQLite `audit_logs`.
