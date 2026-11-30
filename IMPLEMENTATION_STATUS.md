# PactPilot AI — Implementation Status

**Last Updated:** 2026-11-30  
**Phase:** Initial Runnable MVP Complete

---

## 1. Completed Features

- **Project Structure & Tooling**: Full modular layout (`agents/`, `workflows/`, `tools/`, `providers/`, `schemas/`, `database/`, `api/`, `dashboard/`, `evaluation/`, `tests/`, `sample_data/`, `docs/`, `.github/workflows/`), `pyproject.toml`, `uv.lock`, `.env.example`, `.gitignore`, and MIT `LICENSE`.
- **Pydantic Schemas (`schemas/`)**: Strict validation for extracted contracts, payments, obligations, termination conditions, risk findings (with non-legal-advice disclaimer), DAG-validated compliance plans (cycle & missing-dependency detection), verification issues, execution events, and audit logs.
- **Document Processing & Security (`tools/document_processor.py`, `tools/parsers.py`)**:
  - `.pdf` extraction via PyMuPDF and `.txt` decoding with size limits (`5 MB` default), empty-file detection, and corrupted PDF rejection.
  - Clause segmentation (`Clause N` / `Section N`) and SHA-256 hashing.
  - Prompt-injection detection and `<UNTRUSTED_CONTRACT_DOCUMENT>` wrapping + security system directives across all agents.
  - Deterministic date normalization and multi-currency (`USD`, `EUR`, `GBP`, `CAD`, `AUD`) amount parsing.
- **Modular LLM Providers (`providers/`)**:
  - `OllamaProvider` (default local provider via HTTPX `/api/chat` JSON mode).
  - `GeminiProvider` (optional via `GEMINI_API_KEY` environment variable).
  - `MockLLMProvider` (deterministic parser-backed offline provider with failure/hallucination simulation hooks).
- **5-Agent LangGraph Orchestration (`agents/`, `workflows/`)**:
  - `SupervisorAgent`, `ContractExtractionAgent`, `RiskAnalysisAgent`, `TaskPlanningAgent`, `VerificationAgent`.
  - Bounded verification-revision routing (`max_revisions = 3`, `MAX_TOTAL_STEPS = 40`, `recursion_limit = 60`), configurable LLM and workflow timeouts, and JSON-repair retry on malformed LLM output.
- **SQLite Persistence & FastAPI (`database/`, `api/`, `tools/reporting.py`)**:
  - Persistent `workflows`, `execution_events`, and `audit_logs` tables in SQLite (WAL mode).
  - REST endpoints for upload/analysis, listing/fetching workflows, human approval/rejection, audit logs, and JSON/CSV report export.
- **Dark-Mode Streamlit Dashboard (`dashboard/app.py`, `.streamlit/config.toml`)**:
  - Supports both FastAPI backend mode and standalone local engine mode.
  - Displays contract upload, sample MSA trigger, agent execution timeline, verification results, extracted obligations, upcoming deadlines & payments, risk assessment panel, actionable task checklist, human approval controls, persistent audit logs, and JSON/CSV downloads.
- **Evaluation Framework (`evaluation/`)**:
  - 22 synthetic contract evaluation cases measuring precision, recall, deadline accuracy, evidence attribution, unsupported claim rate, completion rate, rejection rate, latency, and retry counts.
- **CI Workflow (`.github/workflows/ci.yml`)**:
  - Automated Ruff lint, Pytest suite, and mock evaluation pipeline.

---

## 2. Incomplete / Deferred Features

- **Real-LLM Benchmark Run**: Live evaluation against local `ollama` (`qwen2.5:3b`) and `gemini` models has not been executed in this sandboxed environment; only the deterministic `mock` evaluation suite has been executed.
- **OCR for Scanned PDFs**: Image-only PDFs without embedded text layers are rejected as empty rather than OCR-processed.
- **Live Streaming UI Updates**: Agent steps run synchronously per request and display full execution timeline upon completion rather than streaming token-by-token over WebSockets.

---

## 3. Known Bugs & Limitations

- **Mock Provider Heuristic Coverage**: `MockLLMProvider` identifies obligations primarily via modal obligation verbs (`shall`, `must`, `agrees to`, `will deliver/provide/...`, `required to`, `responsible for`). Non-standard passive obligations may be missed in `mock` mode.
- **Verbatim Quote Requirement in Verification**: `VerificationAgent` enforces substring matching (case- and whitespace-normalized) for `evidence_quote`. Smaller local LLMs that paraphrase quotes instead of copying verbatim will trigger verification revision rounds.
- **Single-User Local Review**: Human approval relies on a reviewer name string without user authentication or RBAC.

---

## 4. Key Architectural Decisions

1. **HTTPX over Heavy SDKs for Ollama/Gemini**: Using `httpx` directly against Ollama and Gemini REST APIs avoids heavy transitive dependency trees and keeps memory footprint low on Apple Silicon MacBooks while retaining `langchain-core` and `langgraph` for orchestration.
2. **Authoritative Deterministic Verification**: `VerificationAgent` runs deterministic checks (`verify_outputs_against_document`) for quote grounding, monetary amount consistency, date consistency, duplicate obligation detection, and task DAG acyclicity so hallucinations are caught deterministically regardless of LLM provider.
3. **Dual-Mode Dashboard**: `dashboard/app.py` connects to FastAPI when online and seamlessly falls back to the local LangGraph + SQLite engine so reviewers can launch the dashboard with a single command (`uv run streamlit run dashboard/app.py`).
4. **Untrusted Document Isolation**: Prompt-injection scanning flags suspicious instructions as high-severity `prompt_injection_attempt` risk findings while wrapping contract text in `<UNTRUSTED_CONTRACT_DOCUMENT>` tags so injected instructions cannot hijack agent behavior.

---

## 5. Actual Verification & Test Results

### Test Suite (`uv run pytest -v`)
- **Total Tests**: 54
- **Passed**: 54 (0 failed, 0 skipped)
- **Scope**:
  - `tests/unit/test_schemas.py` (7 passed)
  - `tests/unit/test_document_and_parsers.py` (8 passed)
  - `tests/unit/test_providers.py` (6 passed)
  - `tests/unit/test_evidence_and_routing.py` (8 passed — includes clause-scoped date/amount grounding & empty-extraction inconclusive regression tests)
  - `tests/unit/test_dashboard_client.py` (1 passed — verifies API-mode read/write backend consistency)
  - `tests/integration/test_workflow.py` (5 passed)
  - `tests/integration/test_api_and_db.py` (6 passed — includes streaming 413 size limit, API auth/ownership/reviewer binding, and concurrent SQLite `BEGIN IMMEDIATE` atomicity)
  - `tests/integration/test_edge_cases.py` (10 passed)
  - `tests/integration/test_evaluation.py` (3 passed — includes extra-date penalty and zero-quote empty-extraction penalty checks)

### Linting & Formatting
- `uv run ruff check .`: Passed (`All checks passed!`)
- `uv run ruff format --check .`: Clean (53 files formatted)

### Synthetic Evaluation (`uv run python -m evaluation.runner --provider mock --output evaluation/mock_results.json`)
- **Provider Category**: `mock_deterministic` (strictly separated from real-LLM evaluation)
- **Total Cases**: 22
- **Obligation Precision / Recall**: `1.0` / `1.0`
- **Deadline Precision / Recall / F1**: `1.0` / `1.0` / `1.0`
- **Risk Detection Recall**: `1.0`
- **Evidence Attribution Accuracy**: `1.0` (`Unsupported Claim Rate`: `0.0`)
- **Workflow Completion Rate**: `1.0` (`Verification Rejection Rate`: `0.0`)
- **Mean Latency**: `5.78 ms` (`p95`: `9.63 ms`)
- **Total / Mean Retries**: `0` / `0.0`
