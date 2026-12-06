"""SQLite repository for persistent workflow state, events, and audit logs."""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from schemas.workflow import (
    AgentExecutionEvent,
    ApprovalRequest,
    AuditLogEntry,
    WorkflowReport,
    utc_now_iso,
)


class WorkflowNotFoundError(LookupError):
    """Raised when a workflow ID does not exist in SQLite."""


class WorkflowStateError(ValueError):
    """Raised when a state transition (e.g., approval) is invalid for the current workflow status."""


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workflows (
    workflow_id TEXT PRIMARY KEY,
    owner_id TEXT NOT NULL DEFAULT 'local',
    contract_filename TEXT NOT NULL,
    contract_sha256 TEXT NOT NULL,
    file_type TEXT NOT NULL,
    status TEXT NOT NULL,
    provider_used TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    execution_time_ms REAL NOT NULL,
    revision_count INTEGER NOT NULL,
    max_revisions INTEGER NOT NULL,
    approval_decision TEXT,
    reviewer_name TEXT,
    review_comments TEXT,
    reviewed_at TEXT,
    report_json TEXT NOT NULL,
    error TEXT
);

CREATE TABLE IF NOT EXISTS execution_events (
    event_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    step_number INTEGER NOT NULL,
    agent_name TEXT NOT NULL,
    status TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    revision_round INTEGER NOT NULL,
    message TEXT NOT NULL,
    details_json TEXT NOT NULL,
    FOREIGN KEY (workflow_id) REFERENCES workflows(workflow_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    log_id TEXT PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    details_json TEXT NOT NULL,
    FOREIGN KEY (workflow_id) REFERENCES workflows(workflow_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_events_workflow ON execution_events(workflow_id, step_number);
CREATE INDEX IF NOT EXISTS idx_audit_workflow ON audit_logs(workflow_id, timestamp);
"""


class WorkflowRepository:
    """Thread-safe SQLite persistence layer for PactPilot AI workflows."""

    def __init__(self, db_path: str = "./pactpilot.db") -> None:
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(
            self.db_path,
            timeout=15.0,
            isolation_level=None if immediate else "DEFERRED",
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        if self.db_path != ":memory:":
            conn.execute("PRAGMA journal_mode = WAL;")
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            if immediate:
                conn.execute("COMMIT")
            else:
                conn.commit()
        except Exception:
            if immediate:
                conn.execute("ROLLBACK")
            else:
                conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(workflows)").fetchall()}
            if "owner_id" not in cols:
                conn.execute(
                    "ALTER TABLE workflows ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_workflows_owner ON workflows(owner_id, created_at)"
            )

    def save_report(self, report: WorkflowReport) -> None:
        """Persist or update a complete WorkflowReport along with its events and audit logs."""
        report_json = report.model_dump_json()
        with self._connect(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO workflows (
                    workflow_id, owner_id, contract_filename, contract_sha256, file_type,
                    status, provider_used, created_at, updated_at, execution_time_ms,
                    revision_count, max_revisions, approval_decision, reviewer_name,
                    review_comments, reviewed_at, report_json, error
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(workflow_id) DO UPDATE SET
                    owner_id = excluded.owner_id,
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    execution_time_ms = excluded.execution_time_ms,
                    revision_count = excluded.revision_count,
                    approval_decision = excluded.approval_decision,
                    reviewer_name = excluded.reviewer_name,
                    review_comments = excluded.review_comments,
                    reviewed_at = excluded.reviewed_at,
                    report_json = excluded.report_json,
                    error = excluded.error
                """,
                (
                    report.workflow_id,
                    report.owner_id,
                    report.contract_filename,
                    report.contract_sha256,
                    report.file_type,
                    report.status,
                    report.provider_used,
                    report.created_at,
                    report.updated_at,
                    report.execution_time_ms,
                    report.revision_count,
                    report.max_revisions,
                    report.approval_decision,
                    report.reviewer_name,
                    report.review_comments,
                    report.reviewed_at,
                    report_json,
                    report.error,
                ),
            )

            conn.execute(
                "DELETE FROM execution_events WHERE workflow_id = ?",
                (report.workflow_id,),
            )
            for evt in report.events:
                conn.execute(
                    """
                    INSERT INTO execution_events (
                        event_id, workflow_id, step_number, agent_name, status,
                        timestamp, duration_ms, revision_round, message, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        evt.event_id,
                        evt.workflow_id,
                        evt.step_number,
                        evt.agent_name,
                        evt.status,
                        evt.timestamp,
                        evt.duration_ms,
                        evt.revision_round,
                        evt.message,
                        json.dumps(evt.details),
                    ),
                )

            conn.execute(
                "DELETE FROM audit_logs WHERE workflow_id = ?",
                (report.workflow_id,),
            )
            for entry in report.audit_logs:
                conn.execute(
                    """
                    INSERT INTO audit_logs (
                        log_id, workflow_id, timestamp, actor, action, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.log_id,
                        entry.workflow_id,
                        entry.timestamp,
                        entry.actor,
                        entry.action,
                        json.dumps(entry.details),
                    ),
                )

    def get_report(self, workflow_id: str) -> WorkflowReport | None:
        """Retrieve a WorkflowReport by ID, or None if not found."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT report_json FROM workflows WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
        if row is None:
            return None
        return WorkflowReport.model_validate_json(row["report_json"])

    def list_reports(self, limit: int = 50, owner_id: str | None = None) -> list[WorkflowReport]:
        """List recent workflow reports ordered newest-first, optionally filtered by owner."""
        with self._connect() as conn:
            if owner_id is not None:
                rows = conn.execute(
                    "SELECT report_json FROM workflows WHERE owner_id = ? ORDER BY created_at DESC LIMIT ?",
                    (owner_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT report_json FROM workflows ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [WorkflowReport.model_validate_json(row["report_json"]) for row in rows]

    def get_events(self, workflow_id: str) -> list[AgentExecutionEvent]:
        """Retrieve ordered execution events for a workflow."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT event_id, workflow_id, step_number, agent_name, status,
                       timestamp, duration_ms, revision_round, message, details_json
                FROM execution_events
                WHERE workflow_id = ?
                ORDER BY step_number ASC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            AgentExecutionEvent(
                event_id=row["event_id"],
                workflow_id=row["workflow_id"],
                step_number=row["step_number"],
                agent_name=row["agent_name"],
                status=row["status"],
                timestamp=row["timestamp"],
                duration_ms=row["duration_ms"],
                revision_round=row["revision_round"],
                message=row["message"],
                details=json.loads(row["details_json"]),
            )
            for row in rows
        ]

    def get_audit_logs(self, workflow_id: str) -> list[AuditLogEntry]:
        """Retrieve chronological audit log entries for a workflow."""
        with self._connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM workflows WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            if exists is None:
                raise WorkflowNotFoundError(f"Workflow '{workflow_id}' not found.")

            rows = conn.execute(
                """
                SELECT log_id, workflow_id, timestamp, actor, action, details_json
                FROM audit_logs
                WHERE workflow_id = ?
                ORDER BY timestamp ASC
                """,
                (workflow_id,),
            ).fetchall()
        return [
            AuditLogEntry(
                log_id=row["log_id"],
                workflow_id=row["workflow_id"],
                timestamp=row["timestamp"],
                actor=row["actor"],
                action=row["action"],
                details=json.loads(row["details_json"]),
            )
            for row in rows
        ]

    def record_human_decision(
        self,
        workflow_id: str,
        approval: ApprovalRequest,
        *,
        authenticated_actor: str | None = None,
    ) -> WorkflowReport:
        """Atomically apply human approval or rejection inside a single BEGIN IMMEDIATE transaction."""
        now = utc_now_iso()
        with self._connect(immediate=True) as conn:
            row = conn.execute(
                "SELECT status, report_json FROM workflows WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()
            if row is None:
                raise WorkflowNotFoundError(f"Workflow '{workflow_id}' not found.")
            if row["status"] != "awaiting_approval":
                raise WorkflowStateError(
                    f"Workflow '{workflow_id}' is in status '{row['status']}' and cannot be reviewed."
                )

            report = WorkflowReport.model_validate_json(row["report_json"])
            effective_reviewer = (
                authenticated_actor.strip()
                if authenticated_actor and authenticated_actor.strip()
                else approval.reviewer_name.strip()
            )
            report.status = approval.decision
            report.approval_decision = approval.decision
            report.reviewer_name = effective_reviewer
            report.review_comments = approval.comments.strip()
            report.reviewed_at = now
            report.updated_at = now

            if report.plan:
                for task in report.plan.tasks:
                    task.status = approval.decision

            audit_entry = AuditLogEntry(
                log_id=f"log-{uuid.uuid4().hex[:10]}",
                workflow_id=workflow_id,
                timestamp=now,
                actor=f"HumanReviewer:{effective_reviewer}",
                action=f"human_{approval.decision}",
                details={
                    "decision": approval.decision,
                    "submitted_reviewer_name": approval.reviewer_name.strip(),
                    "authenticated_actor": authenticated_actor,
                    "comments": report.review_comments,
                },
            )
            report.audit_logs.append(audit_entry)

            cursor = conn.execute(
                """
                UPDATE workflows
                SET status = ?,
                    updated_at = ?,
                    approval_decision = ?,
                    reviewer_name = ?,
                    review_comments = ?,
                    reviewed_at = ?,
                    report_json = ?
                WHERE workflow_id = ? AND status = 'awaiting_approval'
                """,
                (
                    report.status,
                    report.updated_at,
                    report.approval_decision,
                    report.reviewer_name,
                    report.review_comments,
                    report.reviewed_at,
                    report.model_dump_json(),
                    workflow_id,
                ),
            )
            if cursor.rowcount != 1:
                raise WorkflowStateError(
                    f"Workflow '{workflow_id}' is no longer awaiting approval."
                )

            conn.execute(
                """
                INSERT INTO audit_logs (
                    log_id, workflow_id, timestamp, actor, action, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_entry.log_id,
                    audit_entry.workflow_id,
                    audit_entry.timestamp,
                    audit_entry.actor,
                    audit_entry.action,
                    json.dumps(audit_entry.details),
                ),
            )

        return report
