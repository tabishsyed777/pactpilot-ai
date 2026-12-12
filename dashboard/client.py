"""Unified client layer ensuring dashboard reads and writes target the same backend."""

from __future__ import annotations

import httpx

from config import Settings
from database.repository import WorkflowRepository
from providers.factory import create_provider
from schemas.workflow import ApprovalRequest, WorkflowReport
from tools.document_processor import DocumentProcessingError, process_contract_bytes
from workflows.contract_workflow import run_contract_workflow


class DashboardBackendClient:
    """Routes both reads and writes consistently to either FastAPI or local SQLite."""

    def __init__(
        self,
        *,
        settings: Settings,
        repo: WorkflowRepository,
        use_api: bool,
        api_key: str | None = None,
        user_id: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.use_api = use_api
        self.api_url = settings.pactpilot_api_url.rstrip("/")
        self.api_key = (api_key if api_key is not None else settings.pactpilot_api_key) or ""
        self.user_id = (user_id or "local").strip() or "local"
        self._http_client = http_client

    def _headers(self) -> dict[str, str]:
        if self.settings.pactpilot_trust_user_header:
            raise RuntimeError(
                "The built-in dashboard client has no verified user identity and cannot "
                "use trusted X-User-Id mode. Connect it to an authenticated identity proxy "
                "or use the API through a proxy-aware client."
            )
        headers: dict[str, str] = {}
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        return headers

    def _client(self, timeout: float) -> httpx.Client:
        if self._http_client is not None:
            return self._http_client
        return httpx.Client(base_url=self.api_url, timeout=timeout)

    def _close_if_owned(self, client: httpx.Client) -> None:
        if self._http_client is None:
            client.close()

    def analyze_contract(self, filename: str, content: bytes, provider_name: str) -> WorkflowReport:
        if self.use_api:
            client = self._client(self.settings.pactpilot_workflow_timeout_seconds)
            try:
                resp = client.post(
                    "/api/v1/contracts/analyze",
                    headers=self._headers(),
                    files={"file": (filename, content)},
                    data={"provider": provider_name},
                )
                if resp.status_code >= 400:
                    try:
                        detail = resp.json().get("detail", resp.text)
                    except ValueError:
                        detail = resp.text
                    raise DocumentProcessingError(detail)
                return WorkflowReport.model_validate(resp.json())
            finally:
                self._close_if_owned(client)

        doc = process_contract_bytes(
            filename=filename,
            content=content,
            max_size_bytes=self.settings.pactpilot_max_file_size_bytes,
        )
        provider = create_provider(self.settings, provider_override=provider_name)
        report = run_contract_workflow(
            document=doc,
            provider=provider,
            settings=self.settings,
            owner_id=self.user_id,
        )
        self.repo.save_report(report)
        return report

    def list_reports(self, limit: int = 25) -> list[WorkflowReport]:
        if self.use_api:
            client = self._client(15.0)
            try:
                resp = client.get(
                    "/api/v1/workflows",
                    params={"limit": limit},
                    headers=self._headers(),
                )
                resp.raise_for_status()
                return [WorkflowReport.model_validate(item) for item in resp.json()]
            finally:
                self._close_if_owned(client)

        return self.repo.list_reports(limit=limit)

    def get_report(self, workflow_id: str) -> WorkflowReport | None:
        if self.use_api:
            client = self._client(15.0)
            try:
                resp = client.get(
                    f"/api/v1/workflows/{workflow_id}",
                    headers=self._headers(),
                )
                if resp.status_code == 404:
                    return None
                resp.raise_for_status()
                return WorkflowReport.model_validate(resp.json())
            finally:
                self._close_if_owned(client)

        return self.repo.get_report(workflow_id)

    def submit_decision(
        self,
        workflow_id: str,
        decision: str,
        reviewer_name: str,
        comments: str,
    ) -> WorkflowReport:
        payload = ApprovalRequest(
            decision=decision,  # type: ignore[arg-type]
            reviewer_name=reviewer_name,
            comments=comments,
        )
        if self.use_api:
            client = self._client(15.0)
            try:
                resp = client.post(
                    f"/api/v1/workflows/{workflow_id}/approval",
                    headers=self._headers(),
                    json=payload.model_dump(),
                )
                resp.raise_for_status()
                return WorkflowReport.model_validate(resp.json())
            finally:
                self._close_if_owned(client)

        return self.repo.record_human_decision(workflow_id, payload)
