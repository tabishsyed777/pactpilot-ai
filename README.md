# PactPilot AI — Autonomous Multi-Agent Contract Obligation Manager

PactPilot AI is a multi-agent contract intelligence and compliance planning system built with **LangGraph**, **FastAPI**, **SQLite**, **PyMuPDF**, and **Streamlit**. Given an uploaded business contract (`.pdf` or `.txt`), five specialized agents collaborate to extract structured obligations, detect evidence-grounded risks, build a dependency-validated compliance task plan, verify every claim against the source document, and pause for human-in-the-loop (HITL) approval.

---

## Problem Statement

Business contracts contain critical deadlines, payment schedules, security SLAs, termination rules, and subtle ambiguities buried across dense legal clauses. Standard PDF chatbots only answer ad-hoc questions—they do not maintain workflow state, verify their own claims against source text, enforce bounded self-correction loops, or produce an auditable, human-approved compliance task plan.

PactPilot AI solves this by orchestrating specialized agents in a stateful LangGraph pipeline with deterministic evidence verification, prompt-injection isolation, persistent SQLite audit logs, and mandatory human sign-off.

---

## Architecture Diagram

```mermaid
flowchart TD
    Upload["Contract Upload (.pdf / .txt)"] --> DocProc["Document Processor (PyMuPDF + Size/Integrity + Injection Scanner)"]
    DocProc --> Sup["Supervisor Agent (State, Routing & Loop Guard)"]
    Sup -->|extraction is None| Ext["Contract Extraction Agent (Pydantic JSON)"]
    Ext --> Sup
    Sup -->|risks is None| Risk["Risk Analysis Agent (Evidence-Grounded Findings)"]
    Risk --> Sup
    Sup -->|plan is None| Plan["Task Planning Agent (Acyclic Task DAG)"]
    Plan --> Sup
    Sup -->|verification is None| Ver["Verification Agent (Quote, Date, Amount, Duplicate & DAG Checks)"]
    Ver --> Sup
    Sup -->|"Verification Failed & revisions < 3"| Ext
    Sup -->|"Passed or Max Revisions (3) Reached"| Fin["Finalize Node (awaiting_approval)"]
    Fin --> DB[("SQLite Repository (Workflows, Events, Audit Logs)")]
    DB --> HITL["Human-in-the-Loop Review (Approve / Reject via Streamlit or FastAPI)"]
    HITL --> Export["JSON / CSV Compliance Report Export"]
```

---

## Agent Responsibilities

1. **Supervisor Agent (`agents/supervisor.py`)**
   - Maintains shared `ContractWorkflowState`, orchestrates execution order, routes verification failures back to the responsible upstream agent, and enforces both `max_revisions` (default `3`) and `MAX_TOTAL_STEPS` (`40`) to prevent infinite loops.
2. **Contract Extraction Agent (`agents/extraction_agent.py`)**
   - Extracts parties, effective/expiration dates, payment terms, obligations, and termination conditions into strict Pydantic schemas (`ContractExtractionResult`) while preserving clause references and verbatim evidence quotes.
3. **Risk Analysis Agent (`agents/risk_agent.py`)**
   - Detects conflicting clauses, ambiguous/TBD terms, missing deadlines, financial exposures, tight compliance SLAs, and embedded prompt-injection attempts. Every finding includes a verbatim quote, recommendation, and an explicit non-legal-advice disclaimer.
4. **Task Planning Agent (`agents/planning_agent.py`)**
   - Converts verified obligations into actionable tasks (`CompliancePlanResult`) with priorities, deadlines, suggested owner roles, acceptance criteria, and validated acyclic dependencies (DAG).
5. **Verification Agent (`agents/verification_agent.py`)**
   - Audits extracted claims, dates, monetary amounts, duplicate obligations, risk quotes, and task dependencies against the original contract text (`tools/evidence.py`), routing failed checks back for targeted revision.

---

## Technology Stack

- **Python 3.12** & **uv**
- **LangGraph** & **LangChain Core** (stateful multi-agent graph orchestration)
- **FastAPI** & **Uvicorn** (REST API backend)
- **Pydantic v2** & **Pydantic Settings** (strict schema validation & configuration)
- **SQLite** (persistent workflow state, execution timeline, and audit logs)
- **Streamlit** & **Pandas** (dark-mode interactive review dashboard)
- **PyMuPDF** (local PDF text extraction)
- **HTTPX** (lightweight Ollama & Gemini REST clients)
- **Pytest** & **Ruff** (TDD test suite and linting/formatting)

---

## Installation Instructions

### Prerequisites
- Python 3.12
- [`uv`](https://docs.astral.sh/uv/) package manager
- Optional for local LLM inference: [Ollama](https://ollama.com/) with a lightweight Apple Silicon friendly model such as `qwen2.5:3b`

### Setup

```bash
uv sync --python 3.12
cp .env.example .env
```

To run completely offline without an LLM server or paid API key, set `PACTPILOT_PROVIDER=mock` in `.env` (or choose `mock` in the dashboard sidebar). To use local Ollama inference:

```bash
ollama pull qwen2.5:3b
# Ensure PACTPILOT_PROVIDER=ollama in .env
```

To optionally use Google Gemini:

```bash
# In .env:
PACTPILOT_PROVIDER=gemini
GEMINI_API_KEY=your_api_key_here
```

---

## Example Execution Commands

### 1. Run the FastAPI Backend

```bash
uv run uvicorn api.app:app --host 127.0.0.1 --port 8000 --reload
```

### 2. Run the Dark-Mode Streamlit Dashboard

```bash
uv run streamlit run dashboard/app.py
```

### 3. Analyze a Contract via CLI / API (`curl`)

```bash
curl -X POST http://127.0.0.1:8000/api/v1/contracts/analyze \
  -F "file=@sample_data/sample_msa.txt" \
  -F "provider=mock"
```

---

## Sample Contract

A complete sample contract is included at [`sample_data/sample_msa.txt`](sample_data/sample_msa.txt), covering phased delivery milestones, onboarding and monthly recurring payments, 48-hour security breach notification, an ambiguous audit remediation clause, and 30-day termination for convenience.

---

## API Documentation

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check returning configured provider and database path |
| `POST` | `/api/v1/contracts/analyze` | Upload `.pdf` or `.txt` contract (`file` + optional `provider`) and execute workflow |
| `GET` | `/api/v1/workflows` | List persisted workflow reports ordered newest-first |
| `GET` | `/api/v1/workflows/{workflow_id}` | Fetch full `WorkflowReport` (obligations, risks, plan, verification, events) |
| `POST` | `/api/v1/workflows/{workflow_id}/approval` | Submit human `approved` or `rejected` decision with reviewer name & comments |
| `GET` | `/api/v1/workflows/{workflow_id}/audit-logs` | Retrieve chronological audit log entries |
| `GET` | `/api/v1/workflows/{workflow_id}/export?format=json\|csv` | Download report as JSON or CSV |

Interactive OpenAPI/Swagger documentation is available at `http://127.0.0.1:8000/docs` when FastAPI is running.

---

### Security & Shared-Use Controls

- Set `PACTPILOT_API_KEY` (or `PACTPILOT_REQUIRE_AUTH=true`) in `.env` to require `X-API-Key` or `Authorization: Bearer <token>` on all `/api/v1/*` endpoints.
- When authentication is enabled, workflows are scoped to the caller's `X-User-Id` (`403 Forbidden` on cross-user access), and human approval audit logs bind `reviewer_name` to the authenticated principal.
- Uploads are read in bounded 64 KB chunks and rejected immediately with `413 Content Too Large` if they exceed `PACTPILOT_MAX_FILE_SIZE_BYTES`.

---

## Testing Instructions

```bash
# Run full unit, integration, and edge-case test suite (54 tests)
uv run pytest -v

# Run Ruff linter and formatter checks
uv run ruff check .
uv run ruff format --check .
```

---

## Evaluation Methodology

The evaluation framework (`evaluation/dataset.py`, `evaluation/runner.py`) benchmarks the pipeline across **22 synthetic contracts** spanning SaaS MSAs, consulting SOWs, conflicting termination clauses, missing deadlines, prompt-injection payloads, multi-currency contracts (`USD`, `EUR`, `GBP`), relative due dates, and security SLAs.

Metrics measured:
- Obligation extraction precision & recall
- Deadline extraction accuracy
- Evidence attribution accuracy & unsupported claim rate
- Workflow completion rate & verification rejection rate
- Mean & p95 execution latency
- Agent retry count

Run the offline deterministic evaluation:

```bash
uv run python -m evaluation.runner --provider mock --output evaluation/mock_results.json
```

Run against a local Ollama model (kept strictly separate from mock results):

```bash
uv run python -m evaluation.runner --provider ollama --output evaluation/ollama_results.json
```

---

## Known Limitations

- The deterministic `mock` provider relies on rule-based sentence, date, and currency heuristics; unusual phrasing without explicit modal verbs (`shall`, `must`, `agrees to`, etc.) may not be extracted in mock mode.
- Real-model (`ollama` / `gemini`) evaluation results are not pre-populated because local Ollama runtime and external API credentials depend on the host environment.
- Scanned image-only PDFs without an embedded text layer cannot be extracted by PyMuPDF alone (OCR is not included to keep dependencies lightweight for Apple Silicon RAM constraints).
- Verification checks rely on deterministic substring/amount/date matching; paraphrased quotes returned by smaller local LLMs will trigger revision loops until verbatim quotes are returned.

## Future Improvements

- Add optional lightweight OCR fallback (e.g., macOS Vision or Tesseract) for scanned PDFs.
- Add semantic LLM-assisted cross-clause verification in `VerificationAgent` alongside deterministic checks.
- Support WebSocket / SSE streaming of agent execution events to the Streamlit UI during long local LLM runs.
- Add role-based authentication and multi-reviewer approval policies for enterprise deployment.
