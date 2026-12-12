"""Contract: no live guarded path may require live equality with the moving main tip.

A scheduled GitHub Actions run checks out the commit that was ``main`` when the
schedule fired.  Requiring equality with the *current* tip at step time is a race
that silently kills valid runs (``exit 3`` renders as ``success``).  The invariant
is exact main history instead: the executing commit is ``main``'s tip or one of
its ancestors, and CI proved that exact commit.

``github_main_lineage`` encodes that invariant and keeps strict equality for a
manual ``workflow_dispatch``, where the operator just chose a branch head.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
LIVE_SHELLS = (
    ROOT / "scripts" / "lordchrist_charnock_reschedule.sh",
    ROOT / "scripts" / "charnock-corrective-release.sh",
)
RAW_EQUALITY = 'gh api "repos/$GITHUB_REPOSITORY/commits/main" --jq .sha'
LINEAGE_CALL = re.compile(
    r"python -m video_channel_manager\.github_main_lineage \\\n"
    r'\s*--sha "\$GITHUB_SHA" --ref "\$GITHUB_REF" --event "\$GITHUB_EVENT_NAME"'
)


def test_no_live_workflow_requires_live_main_equality() -> None:
    offenders = {
        path.name: path.read_text(encoding="utf-8").count(RAW_EQUALITY)
        for path in sorted(WORKFLOWS.glob("*.yml"))
        if RAW_EQUALITY in path.read_text(encoding="utf-8")
    }
    assert not offenders, offenders


def test_every_lineage_gate_passes_the_event_so_dispatch_stays_strict() -> None:
    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        calls = text.count("video_channel_manager.github_main_lineage")
        if calls == 0:
            continue
        assert len(LINEAGE_CALL.findall(text)) == calls, path.name


def test_scheduled_writers_do_not_reintroduce_the_race_in_shell() -> None:
    """The Charnock writer's shell is a second gate; it must use the same proof."""

    for path in LIVE_SHELLS:
        text = path.read_text(encoding="utf-8")
        assert RAW_EQUALITY not in text, path.name
        assert "video_channel_manager.github_main_lineage" in text, path.name
        assert len(LINEAGE_CALL.findall(text)) == 1, path.name


def test_dispatch_still_requires_the_exact_current_main() -> None:
    """The event-aware proof is what keeps a manual dispatch strict."""

    import video_channel_manager.github_main_lineage as lineage

    sha = "b" * 40
    ancestor = {"status": "ahead", "ahead_by": 12, "behind_by": 0}
    assert (
        lineage.require_main_lineage(ancestor, head_sha=sha, ref="refs/heads/main", allow_advanced_main=True)
        == "ancestor"
    )
    with pytest.raises(lineage.MainLineageError, match="no longer the current main commit"):
        lineage.require_main_lineage(ancestor, head_sha=sha, ref="refs/heads/main", allow_advanced_main=False)
