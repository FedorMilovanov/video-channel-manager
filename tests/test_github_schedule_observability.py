from __future__ import annotations

from pathlib import Path

import yaml
import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


@pytest.mark.parametrize(
    ("workflow_name", "expected_identity_expression"),
    [
        (
            "lordchrist-charnock-scheduled-reissue.yml",
            "${{ inputs.publication_id || github.event.schedule || 'no-slot' }}",
        ),
        (
            "lordchrist-quote-v6-publisher.yml",
            "${{ github.event.schedule || inputs.action || 'no-slot' }}",
        ),
    ],
)
def test_scheduled_writer_run_name_preserves_trigger_identity(
    workflow_name: str,
    expected_identity_expression: str,
) -> None:
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))

    run_name = workflow.get("run-name")
    assert isinstance(run_name, str)
    assert "github.event_name" in run_name
    assert expected_identity_expression in run_name
