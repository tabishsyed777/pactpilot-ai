"""Unit tests verifying dashboard backend client keeps reads and writes on the same backend."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from config import Settings
from dashboard.client import DashboardBackendClient
from database.repository import WorkflowRepository


def test_dashboard_api_mode_reads_from_remote_backend_not_local_sqlite(
    tmp_path: Path, standard_contract_text: str
) -> None:
    remote_db = tmp_path / "remote_api.db"
    local_db = tmp_path / "local_dashboard.db"

    api_settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(remote_db),
        pactpilot_api_key="dash-key",
    )
    fastapi_app = create_app(settings=api_settings)
    test_http = TestClient(fastapi_app)

    local_repo = WorkflowRepository(str(local_db))
    client = DashboardBackendClient(
        settings=api_settings,
        repo=local_repo,
        use_api=True,
        api_key="dash-key",
        user_id="reviewer-1",
        http_client=test_http,  # type: ignore[arg-type]
    )

    created = client.analyze_contract(
        filename="msa.txt",
        content=standard_contract_text.encode("utf-8"),
        provider_name="mock",
    )
    assert created.owner_id == "shared-api-key"

    # Local SQLite must remain empty because API mode handled the request remotely
    assert local_repo.list_reports() == []

    # Reads in API mode must return the remotely persisted report
    fetched_list = client.list_reports()
    assert len(fetched_list) == 1
    assert fetched_list[0].workflow_id == created.workflow_id

    fetched_one = client.get_report(created.workflow_id)
    assert fetched_one is not None
    assert fetched_one.workflow_id == created.workflow_id

    approved = client.submit_decision(
        created.workflow_id, "approved", "IgnoredName", "Verified via API mode"
    )
    assert approved.status == "approved"
    assert approved.reviewer_name == "shared-api-key"


def test_dashboard_client_refuses_unverified_trusted_proxy_identity(tmp_path: Path) -> None:
    settings = Settings(
        pactpilot_provider="mock",
        pactpilot_db_path=str(tmp_path / "trusted_proxy_dashboard.db"),
        pactpilot_api_key="dash-key",
        pactpilot_trust_user_header=True,
    )
    client = DashboardBackendClient(
        settings=settings,
        repo=WorkflowRepository(str(tmp_path / "local.db")),
        use_api=True,
        api_key="dash-key",
        user_id="operator-entered-text",
    )

    with pytest.raises(RuntimeError, match="no verified user identity"):
        client.list_reports()
