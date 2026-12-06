from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from streamlit.testing.v1 import AppTest

from database.repository import WorkflowRepository


def test_dashboard_analyzes_sample_and_persists_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "review.db"
    monkeypatch.setenv("PACTPILOT_DB_PATH", str(database))
    monkeypatch.setenv("PACTPILOT_PROVIDER", "mock")
    dashboard = Path(__file__).resolve().parents[2] / "dashboard" / "app.py"
    with patch("httpx.get", side_effect=httpx.ConnectError("offline fixture")):
        app = AppTest.from_file(str(dashboard), default_timeout=30).run()
        assert not app.exception
        next(button for button in app.button if button.label == "Analyze Sample MSA").click().run()
        assert not app.exception
        assert not app.error
        workflow_id = app.session_state["active_workflow_id"]
        report = WorkflowRepository(str(database)).get_report(workflow_id)
        assert report is not None
        assert report.status == "awaiting_approval"
        assert report.verification and report.verification.passed
        assert report.extraction and report.extraction.payments
