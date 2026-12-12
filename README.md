# PactPilot AI

[![CI](https://github.com/tabishsyed777/pactpilot-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/tabishsyed777/pactpilot-ai/actions/workflows/ci.yml) [![Coverage target 85%](https://img.shields.io/badge/coverage_target-85%25-blue)](.github/workflows/ci.yml) [![MIT license](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Turn a PDF or text contract into a reviewable plan of who owes what, by when, and which clause supports it. PactPilot extracts obligations and payments, flags risks, proposes tasks, and records a reviewer’s decision alongside the evidence in SQLite.

In the [sample agreement](sample_data/sample_msa.txt), the client owes a $35,000 onboarding fee within 15 days of January 15, 2026. The mock workflow resolves the due date to January 30. It also extracts the $6,200 recurring fee and leaves its single due-date field empty. The two payment records illustrate why a reviewer needs both the normalized fields and the original wording.

## Run the sample locally

Use Python 3.12 and `uv`. From the repository root, install the locked dependencies and launch the dashboard with the deterministic mock provider:

```sh
uv sync --locked --python 3.12
PACTPILOT_PROVIDER=mock uv run streamlit run dashboard/app.py
```

Open the local URL printed by Streamlit and click **Analyze Sample MSA**. The dashboard can run the workflow directly against SQLite. This sample produces **8 obligations, 4 risk findings and 9 proposed tasks** with the mock provider. Open **Verification Results**, inspect the clause references, then enter a reviewer name to approve or reject the plan. The dashboard offers a full JSON report and a CSV of obligations, payments, risks and tasks.

## How a contract becomes a plan

| Stage | What it contributes |
| --- | --- |
| Ingest | Reads text from a TXT file or PDF text layer, divides the document into clauses and records a content hash. The default upload limit is 5 MiB. Image-only scans need OCR before upload. |
| Extract and assess | The extraction agent identifies parties, obligations and payments. The risk agent attaches findings to quoted evidence. |
| Plan and verify | The planner assigns suggested roles, deadlines and dependencies. The verifier checks quotes, dates, amounts and task references against the source and structured outputs. |
| Revise and review | A LangGraph supervisor routes issues back to extraction, risk analysis or planning. The default revision limit is three. A run can reach `awaiting_approval` after exhausting that limit with issues still open. Check `verification.passed` and the issue list before deciding. |

The [workflow implementation](workflows/contract_workflow.py) defines the graph and its terminal states. The [architecture notes](docs/architecture.md) describe routing, persistence and audit events.

## Choose a provider

| Provider | Configuration | Use |
| --- | --- | --- |
| `mock` | Select it in the dashboard or set `PACTPILOT_PROVIDER=mock`. | Repeatable, rule-based demos and tests after dependency installation. |
| `ollama` (default) | Start Ollama locally and run `ollama pull qwen2.5:3b`. Override `OLLAMA_MODEL` or `OLLAMA_BASE_URL` as needed. | Local model inference. |
| `gemini` | Set `GEMINI_API_KEY` and select `gemini`. | Sends prompts containing contract information to the hosted provider. |

For persistent configuration, copy [.env.example](.env.example) to `.env` and edit the settings. Workflow history defaults to `./pactpilot.db`.

## Use the API

Start FastAPI from the repository root:

```sh
uv run uvicorn api.app:app --host 127.0.0.1 --port 8000
```

In a second terminal in the same directory, submit the sample:

```sh
curl --fail-with-body http://127.0.0.1:8000/api/v1/contracts/analyze \
  -F 'file=@sample_data/sample_msa.txt' \
  -F 'provider=mock'
```

The API returns HTTP 201 with the report. Use its `workflow_id` for subsequent requests. The interactive API reference is available at `http://127.0.0.1:8000/docs`.

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/health` | Check service status and configuration. |
| GET | `/api/v1/workflows` | List saved reports. |
| GET | `/api/v1/workflows/{id}` | Read a report, including verification issues. |
| POST | `/api/v1/workflows/{id}/approval` | Submit `decision` (`approved` or `rejected`), `reviewer_name` and optional `comments` as JSON. |
| GET | `/api/v1/workflows/{id}/audit-logs` | Inspect recorded workflow and review events. |
| GET | `/api/v1/workflows/{id}/export?format=csv` | Export a CSV. Use `format=json` for the full report. |

The local API starts with authentication disabled and treats local requests as one `local` principal; do not expose this mode to untrusted networks. Setting `PACTPILOT_API_KEY` enables a shared key on the versioned routes, supplied via `X-API-Key` or a bearer token. Shared-key mode represents one service identity (`shared-api-key`), **not separate end users**. All holders of that key share access to workflows created under that identity. Requests containing `X-User-Id` are rejected in this mode so a key holder cannot choose or impersonate a different owner.

Per-user ownership through `X-User-Id` is available only when `PACTPILOT_TRUST_USER_HEADER=true` is explicitly enabled alongside `PACTPILOT_API_KEY`. This mode is safe only behind an authenticated reverse proxy that strips any client-supplied `X-User-Id`, injects the verified user identity itself, and prevents clients from reaching the application directly. Never expose trusted-header mode directly to the public internet. A signed-token or identity-provider integration is not currently implemented; do not treat the shared API key as per-user authentication. The built-in Streamlit dashboard uses the shared service identity and does not forward an operator-entered ID as an authenticated identity; its Operator ID field applies only to local-engine mode. It deliberately refuses trusted-header mode because it has no verified user principal to forward. The `/health` response reports the active `identity_mode`.

## Tests and evaluation

```sh
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python -m evaluation.runner --provider mock --output evaluation/results/mock.json
```

The [tests](tests) cover parsing, verification, provider handling, workflow routing, API calls, SQLite persistence and review decisions. The [evaluation runner](evaluation/runner.py) measures extraction, evidence attribution, retries and latency across 22 synthetic contracts. The [published results](evaluation/mock_results.json) use the deterministic mock provider. To measure a configured local model, rerun with `--provider ollama` and a separate output file.

[MIT license](LICENSE)

## Architecture

```mermaid
flowchart TD
    A[Document] --> B[Extract obligations]
    B --> C[Assess risks and plan tasks]
    C --> D[Verify evidence]
    D -->|Revise| B
    D -->|Pass| E[Human review]
    E --> F[SQLite decision record]
```

## Configuration and development

| Variable | Default | Purpose |
| --- | --- | --- |
| PACTPILOT_PROVIDER | ollama | Choose mock, ollama or gemini |
| OLLAMA_MODEL | qwen2.5:3b | Local model name |
| GEMINI_API_KEY | unset | Enable the cloud provider and optional live test |
| PACTPILOT_MAX_REVISIONS | 3 | Bound verification reroutes |
| PACTPILOT_DB_PATH | ./pactpilot.db | Store workflow reports and reviewer decisions |
| PACTPILOT_API_KEY | unset | Shared service authentication; all holders share one identity |
| PACTPILOT_TRUST_USER_HEADER | false | Trust proxy-injected `X-User-Id` only behind a secured reverse proxy |

The supervisor, parsing tools, SQLite memory and typed configuration live in `src/pactpilot/`. Existing import paths continue to work. Provider adapters live in `providers/`, agent prompts in `agents/`, graph routing in `workflows/`, and persistence in `database/`. The API and dashboard have separate entry points. Run `sh examples/offline.sh` for the mock evaluation. Run `uv run pytest tests/unit` and `uv run pytest tests/integration` for the two suites. The Gemini live test reads its key from the environment.

Contributions should include a synthetic contract fixture and a regression test for any changed extraction or review behavior. A source citation can identify a clause while its interpretation is still wrong. Human review remains part of the workflow. Roadmap priorities include wider fixture coverage for ambiguous dates and replay tests across provider versions. See the [architecture notes](docs/architecture.md), [changelog](CHANGELOG.md), and [MIT license](LICENSE).
