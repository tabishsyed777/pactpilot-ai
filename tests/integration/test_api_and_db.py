"""Integration tests for SQLite persistence, FastAPI endpoints, human approval, and exports."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from fastapi.testclient import TestClient

from api.app import create_app
from config import Settings
from database.repository import WorkflowRepository, WorkflowStateError
from providers.mock import MockLLMProvider
from schemas.workflow import ApprovalRequest
from tools.document_processor import process_contract_bytes
from workflows.contract_workflow import run_contract_workflow


def _make_test_client(tmp_path: Path) -> TestClient:
    db_file = tmp_path / "test_pactpilot.db"
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(db_file),
    )
    app = create_app(settings=settings)
    return TestClient(app)


def test_api_analyze_txt_persist_approve_and_export(
    tmp_path: Path, standard_contract_text: str
) -> None:
    client = _make_test_client(tmp_path)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.post(
        "/api/v1/contracts/analyze",
        files={"file": ("msa.txt", standard_contract_text.encode("utf-8"), "text/plain")},
        data={"provider": "mock"},
    )
    assert resp.status_code == 201
    report = resp.json()
    wf_id = report["workflow_id"]
    assert report["status"] == "awaiting_approval"
    assert len(report["extraction"]["obligations"]) >= 2
    assert len(report["plan"]["tasks"]) >= 2

    # Verify persistence across fresh repository instance
    repo = WorkflowRepository(str(tmp_path / "test_pactpilot.db"))
    persisted = repo.get_report(wf_id)
    assert persisted is not None
    assert persisted.contract_filename == "msa.txt"

    # Human approval
    approve_resp = client.post(
        f"/api/v1/workflows/{wf_id}/approval",
        json={
            "decision": "approved",
            "reviewer_name": "Alice Counsel",
            "comments": "Verified obligations and payment schedule.",
        },
    )
    assert approve_resp.status_code == 200
    approved = approve_resp.json()
    assert approved["status"] == "approved"
    assert approved["approval_decision"] == "approved"
    assert all(t["status"] == "approved" for t in approved["plan"]["tasks"])

    # Cannot approve twice
    second_resp = client.post(
        f"/api/v1/workflows/{wf_id}/approval",
        json={"decision": "rejected", "reviewer_name": "Bob", "comments": "Late"},
    )
    assert second_resp.status_code == 409

    # Audit logs include ingestion, completion, and human decision
    logs_resp = client.get(f"/api/v1/workflows/{wf_id}/audit-logs")
    assert logs_resp.status_code == 200
    actions = [entry["action"] for entry in logs_resp.json()]
    assert "contract_ingested" in actions
    assert "human_approved" in actions

    # Export JSON and CSV
    json_export = client.get(f"/api/v1/workflows/{wf_id}/export?format=json")
    assert json_export.status_code == 200
    assert "attachment" in json_export.headers["content-disposition"]

    csv_export = client.get(f"/api/v1/workflows/{wf_id}/export?format=csv")
    assert csv_export.status_code == 200
    assert "section,item_id" in csv_export.text


def test_api_analyze_pdf_and_human_rejection(tmp_path: Path, standard_contract_pdf: bytes) -> None:
    client = _make_test_client(tmp_path)
    resp = client.post(
        "/api/v1/contracts/analyze",
        files={"file": ("msa.pdf", standard_contract_pdf, "application/pdf")},
        data={"provider": "mock"},
    )
    assert resp.status_code == 201
    wf_id = resp.json()["workflow_id"]

    reject_resp = client.post(
        f"/api/v1/workflows/{wf_id}/approval",
        json=ApprovalRequest(
            decision="rejected",
            reviewer_name="Compliance Officer",
            comments="Needs renegotiation on notice period.",
        ).model_dump(),
    )
    assert reject_resp.status_code == 200
    assert reject_resp.json()["status"] == "rejected"


def test_api_rejects_empty_and_corrupted_uploads(tmp_path: Path) -> None:
    client = _make_test_client(tmp_path)

    empty_resp = client.post(
        "/api/v1/contracts/analyze",
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_resp.status_code == 400

    bad_pdf_resp = client.post(
        "/api/v1/contracts/analyze",
        files={"file": ("corrupt.pdf", b"%PDF-1.4\nbad", "application/pdf")},
    )
    assert bad_pdf_resp.status_code == 400


def test_api_rejects_oversized_upload_via_streaming_limit(
    tmp_path: Path, standard_contract_text: str
) -> None:
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(tmp_path / "size_limit.db"),
        pactpilot_max_file_size_bytes=128,
    )
    client = TestClient(create_app(settings=settings))
    resp = client.post(
        "/api/v1/contracts/analyze",
        files={"file": ("large.txt", standard_contract_text.encode("utf-8"), "text/plain")},
    )
    assert resp.status_code == 413


def test_api_shared_key_uses_one_identity_and_rejects_untrusted_user_header(
    tmp_path: Path, standard_contract_text: str
) -> None:
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(tmp_path / "shared_auth.db"),
        pactpilot_api_key="secret-test-key",
    )
    client = TestClient(create_app(settings=settings))

    # Missing or wrong API key -> 401.
    assert client.get("/api/v1/workflows").status_code == 401
    assert (
        client.get("/api/v1/workflows", headers={"X-API-Key": "wrong"}).status_code
        == 401
    )

    # A shared key is one service principal. It cannot be combined with an
    # arbitrary caller-supplied identity header to impersonate another owner.
    alice_headers = {"X-API-Key": "secret-test-key", "X-User-Id": "alice"}
    assert client.get("/api/v1/workflows", headers=alice_headers).status_code == 400

    service_headers = {"X-API-Key": "secret-test-key"}
    create_resp = client.post(
        "/api/v1/contracts/analyze",
        headers=service_headers,
        files={"file": ("msa.txt", standard_contract_text.encode("utf-8"), "text/plain")},
        data={"provider": "mock"},
    )
    assert create_resp.status_code == 201
    wf_id = create_resp.json()["workflow_id"]
    assert create_resp.json()["owner_id"] == "shared-api-key"

    # Changing X-User-Id is rejected rather than changing the authenticated principal.
    bob_headers = {"X-API-Key": "secret-test-key", "X-User-Id": "bob"}
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=bob_headers).status_code == 400
    assert (
        client.get(
            f"/api/v1/workflows/{wf_id}/export?format=json", headers=bob_headers
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/v1/workflows/{wf_id}/approval",
            headers=bob_headers,
            json={"decision": "approved", "reviewer_name": "Bob", "comments": "Spoof"},
        ).status_code
        == 400
    )

    # The shared service principal can access its workflow, and audit identity
    # is derived from the authenticated principal rather than the review payload.
    assert len(client.get("/api/v1/workflows", headers=service_headers).json()) == 1
    ok_approve = client.post(
        f"/api/v1/workflows/{wf_id}/approval",
        headers=service_headers,
        json={"decision": "approved", "reviewer_name": "SpoofedName", "comments": "OK"},
    )
    assert ok_approve.status_code == 200
    body = ok_approve.json()
    assert body["reviewer_name"] == "shared-api-key"
    assert any(log["actor"] == "HumanReviewer:shared-api-key" for log in body["audit_logs"])


def test_api_trusted_proxy_identity_enforces_workflow_ownership(
    tmp_path: Path, standard_contract_text: str
) -> None:
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(tmp_path / "trusted_proxy_auth.db"),
        pactpilot_api_key="secret-test-key",
        pactpilot_trust_user_header=True,
    )
    client = TestClient(create_app(settings=settings))

    service_headers = {"X-API-Key": "secret-test-key"}
    assert client.get("/api/v1/workflows", headers=service_headers).status_code == 400

    alice_headers = {**service_headers, "X-User-Id": "alice"}
    create_resp = client.post(
        "/api/v1/contracts/analyze",
        headers=alice_headers,
        files={"file": ("msa.txt", standard_contract_text.encode("utf-8"), "text/plain")},
        data={"provider": "mock"},
    )
    assert create_resp.status_code == 201
    wf_id = create_resp.json()["workflow_id"]
    assert create_resp.json()["owner_id"] == "alice"

    # Another verified proxy identity cannot read, export, approve, or list Alice's workflow.
    bob_headers = {**service_headers, "X-User-Id": "bob"}
    assert client.get(f"/api/v1/workflows/{wf_id}", headers=bob_headers).status_code == 403
    assert (
        client.get(
            f"/api/v1/workflows/{wf_id}/export?format=json", headers=bob_headers
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/workflows/{wf_id}/approval",
            headers=bob_headers,
            json={"decision": "approved", "reviewer_name": "Bob", "comments": "Hijack"},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/workflows", headers=bob_headers).json() == []

    # Authenticated identity, not a client-provided reviewer name, is audited.
    ok_approve = client.post(
        f"/api/v1/workflows/{wf_id}/approval",
        headers=alice_headers,
        json={"decision": "approved", "reviewer_name": "SpoofedName", "comments": "OK"},
    )
    assert ok_approve.status_code == 200
    body = ok_approve.json()
    assert body["reviewer_name"] == "alice"
    assert any(log["actor"] == "HumanReviewer:alice" for log in body["audit_logs"])


def test_trusted_user_header_requires_api_key(tmp_path: Path) -> None:
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(tmp_path / "invalid_trusted_header.db"),
        pactpilot_trust_user_header=True,
    )
    with pytest.raises(ValueError, match="requires PACTPILOT_API_KEY"):
        create_app(settings=settings)


def test_concurrent_human_decisions_are_atomic(tmp_path: Path, standard_contract_text: str) -> None:
    repo = WorkflowRepository(str(tmp_path / "concurrent.db"))
    doc = process_contract_bytes("msa.txt", standard_contract_text.encode("utf-8"))
    report = run_contract_workflow(document=doc, provider=MockLLMProvider())
    repo.save_report(report)

    def submit(name: str, decision: str) -> str:
        try:
            repo.record_human_decision(
                report.workflow_id,
                ApprovalRequest(
                    decision=decision,  # type: ignore[arg-type]
                    reviewer_name=name,
                    comments="concurrent test",
                ),
            )
            return "ok"
        except WorkflowStateError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(submit, "ReviewerA", "approved")
        f2 = pool.submit(submit, "ReviewerB", "rejected")
        outcomes = sorted([f1.result(), f2.result()])

    assert outcomes == ["conflict", "ok"]
