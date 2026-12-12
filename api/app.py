"""FastAPI backend exposing contract upload, orchestration, approval, audit, and export APIs."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from typing import Literal

from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from starlette.concurrency import run_in_threadpool

from config import Settings, get_settings
from database.repository import (
    WorkflowNotFoundError,
    WorkflowRepository,
    WorkflowStateError,
)
from providers.base import ProviderError
from providers.factory import create_provider
from schemas.workflow import ApprovalRequest, AuditLogEntry, WorkflowReport
from tools.document_processor import DocumentProcessingError, process_contract_bytes
from tools.logging_utils import get_logger
from tools.reporting import export_report_csv, export_report_json
from workflows.contract_workflow import run_contract_workflow

logger = get_logger("pactpilot.api")

UPLOAD_CHUNK_SIZE = 65536


@dataclass(frozen=True)
class CallerIdentity:
    """Authenticated caller identity and authorization mode."""

    user_id: str
    is_authenticated: bool


async def _read_upload_bounded(file: UploadFile, max_size_bytes: int) -> bytes:
    """Read an uploaded file in bounded chunks, rejecting oversized payloads before full buffering."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_size_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File size exceeds maximum limit ({max_size_bytes} bytes).",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _extract_bearer_token(request: Request) -> str | None:
    api_key_header = request.headers.get("X-API-Key")
    if api_key_header:
        return api_key_header.strip()
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    cfg = settings or get_settings()
    if cfg.pactpilot_trust_user_header and not (cfg.pactpilot_api_key or "").strip():
        raise ValueError(
            "PACTPILOT_TRUST_USER_HEADER requires PACTPILOT_API_KEY authentication."
        )
    repo = WorkflowRepository(cfg.pactpilot_db_path)

    application = FastAPI(
        title="PactPilot AI API",
        version="1.0.0",
        description="Autonomous Multi-Agent Contract Obligation Manager API",
    )
    application.state.settings = cfg
    application.state.repo = repo

    def get_caller(request: Request) -> CallerIdentity:
        auth_enabled = bool(cfg.pactpilot_api_key) or cfg.pactpilot_require_auth
        raw_user = (request.headers.get("X-User-Id") or "").strip()

        if not auth_enabled:
            # Local development has one non-isolated principal. Never derive identity
            # from a caller-controlled header when authentication is disabled.
            return CallerIdentity(user_id="local", is_authenticated=False)

        expected = (cfg.pactpilot_api_key or "").strip()
        supplied = _extract_bearer_token(request) or ""
        if not expected or not supplied or not secrets.compare_digest(supplied, expected):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Valid API key or Bearer token required.",
                headers={"WWW-Authenticate": "Bearer"},
            )

        if cfg.pactpilot_trust_user_header:
            if not raw_user:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="X-User-Id is required when trusted user-header mode is enabled.",
                )
            return CallerIdentity(user_id=raw_user, is_authenticated=True)

        if raw_user:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    "X-User-Id is not accepted with shared API-key authentication. "
                    "Enable trusted user-header mode only behind an authenticated reverse proxy."
                ),
            )

        # A shared API key represents one service principal, not separate end users.
        return CallerIdentity(user_id="shared-api-key", is_authenticated=True)

    def assert_ownership(report: WorkflowReport, caller: CallerIdentity) -> None:
        if caller.is_authenticated and report.owner_id != caller.user_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to access this workflow.",
            )

    @application.get("/health")
    def health_check() -> dict[str, str | bool]:
        return {
            "status": "ok",
            "default_provider": cfg.pactpilot_provider,
            "db_path": cfg.pactpilot_db_path,
            "auth_enabled": bool(cfg.pactpilot_api_key) or cfg.pactpilot_require_auth,
            "identity_mode": (
                "trusted_proxy_header"
                if (bool(cfg.pactpilot_api_key) or cfg.pactpilot_require_auth)
                and cfg.pactpilot_trust_user_header
                else "shared_api_key"
                if (bool(cfg.pactpilot_api_key) or cfg.pactpilot_require_auth)
                else "local"
            ),
        }

    @application.post(
        "/api/v1/contracts/analyze",
        response_model=WorkflowReport,
        status_code=status.HTTP_201_CREATED,
    )
    async def analyze_contract(
        file: UploadFile = File(...),
        provider: str | None = Form(default=None),
        caller: CallerIdentity = Depends(get_caller),
    ) -> WorkflowReport:
        content = await _read_upload_bounded(file, cfg.pactpilot_max_file_size_bytes)
        filename = file.filename or "uploaded_contract.txt"

        try:
            document = process_contract_bytes(
                filename=filename,
                content=content,
                max_size_bytes=cfg.pactpilot_max_file_size_bytes,
            )
        except DocumentProcessingError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        try:
            active_provider = create_provider(cfg, provider_override=provider)
        except ProviderError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc

        logger.info(
            "Starting contract workflow",
            extra={
                "extra_fields": {
                    "filename": document.filename,
                    "provider": active_provider.provider_name,
                    "owner_id": caller.user_id,
                }
            },
        )
        report = await run_in_threadpool(
            run_contract_workflow,
            document=document,
            provider=active_provider,
            settings=cfg,
            owner_id=caller.user_id,
        )
        await run_in_threadpool(repo.save_report, report)
        return report

    @application.get("/api/v1/workflows", response_model=list[WorkflowReport])
    def list_workflows(
        limit: int = Query(default=50, ge=1, le=200),
        caller: CallerIdentity = Depends(get_caller),
    ) -> list[WorkflowReport]:
        owner_filter = caller.user_id if caller.is_authenticated else None
        return repo.list_reports(limit=limit, owner_id=owner_filter)

    @application.get("/api/v1/workflows/{workflow_id}", response_model=WorkflowReport)
    def get_workflow(
        workflow_id: str,
        caller: CallerIdentity = Depends(get_caller),
    ) -> WorkflowReport:
        report = repo.get_report(workflow_id)
        if report is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow '{workflow_id}' not found.",
            )
        assert_ownership(report, caller)
        return report

    @application.post(
        "/api/v1/workflows/{workflow_id}/approval",
        response_model=WorkflowReport,
    )
    def submit_approval(
        workflow_id: str,
        payload: ApprovalRequest,
        caller: CallerIdentity = Depends(get_caller),
    ) -> WorkflowReport:
        existing = repo.get_report(workflow_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow '{workflow_id}' not found.",
            )
        assert_ownership(existing, caller)

        try:
            return repo.record_human_decision(
                workflow_id,
                payload,
                authenticated_actor=caller.user_id if caller.is_authenticated else None,
            )
        except WorkflowNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        except WorkflowStateError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    @application.get(
        "/api/v1/workflows/{workflow_id}/audit-logs",
        response_model=list[AuditLogEntry],
    )
    def get_audit_logs(
        workflow_id: str,
        caller: CallerIdentity = Depends(get_caller),
    ) -> list[AuditLogEntry]:
        existing = repo.get_report(workflow_id)
        if existing is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow '{workflow_id}' not found.",
            )
        assert_ownership(existing, caller)
        try:
            return repo.get_audit_logs(workflow_id)
        except WorkflowNotFoundError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    @application.get("/api/v1/workflows/{workflow_id}/export")
    def export_workflow(
        workflow_id: str,
        format: Literal["json", "csv"] = Query(default="json"),
        caller: CallerIdentity = Depends(get_caller),
    ) -> Response:
        report = repo.get_report(workflow_id)
        if report is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Workflow '{workflow_id}' not found.",
            )
        assert_ownership(report, caller)
        if format == "csv":
            csv_body = export_report_csv(report)
            return Response(
                content=csv_body,
                media_type="text/csv",
                headers={"Content-Disposition": f'attachment; filename="{workflow_id}_report.csv"'},
            )
        json_body = export_report_json(report)
        return Response(
            content=json_body,
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{workflow_id}_report.json"'},
        )

    return application


app = create_app()
