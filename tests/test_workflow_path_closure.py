"""The `paths:` filter of a workflow must cover the import closure of what it runs.

Issue #1291: the slot acceptance filter watched `scripts/lordchrist_slot_*.py` while the
observer imported `src/` modules, so `3ebe0aa` changed `telegram_evidence.parse_evidence`
and the workflow never ran. Fixed in #1296. Issue #1297 reported five more workflows with
the same shape; this test is the shared guard for all of them.

No external services, no live GitHub access.
"""

from __future__ import annotations

import pytest

from workflow_path_closure import uncovered

WORKFLOWS = [
    "lordchrist-historical-media-materialize.yml",
    "lordchrist-shorts-quality.yml",
    "milovi-telegram-video-artifacts.yml",
    "milovi-telegram-video-source-probe.yml",
    "slot-watch-acceptance.yml",
    "svodka-custom-emoji-harvest.yml",
    "svodka-rollout-candidate.yml",
]


@pytest.mark.parametrize("workflow", WORKFLOWS)
def test_workflow_path_filter_covers_its_entry_import_closure(workflow: str) -> None:
    missing = uncovered(workflow)
    assert missing == [], (
        f"{workflow}: its paths filter does not watch these modules the workflow imports: "
        f"{missing}. A change to them skips the workflow that proves this behaviour."
    )
