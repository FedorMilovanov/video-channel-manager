from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/svodka-rich-reconcile-message-28.yml"


def test_completed_message_28_reconciliation_workflow_is_retired() -> None:
    assert not WORKFLOW_PATH.exists()
