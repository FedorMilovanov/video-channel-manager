"""Contract: ancestry is diagnostic; a live guarded path keeps the exact-main proof.

A scheduled GitHub Actions run checks out the commit that was ``main`` when the
schedule fired, but the safety property a live write needs is the exact main tip
at execution time, not a looser "this commit is somewhere in main's history".
``github_main_lineage`` exists as a read-only diagnostic and as the API the
quality gate calls for that diagnostic.  It is not a second admission path and
it must not appear in a live gate.

A manual ``workflow_dispatch`` keeps the same exact-main rule: the operator chose
a branch head, and live equality is meaningful and race-free to require.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
LIVE_SHELLS = (
    ROOT / "scripts" / "lordchrist_charnock_reschedule.sh",
    ROOT / "scripts" / "charnock-corrective-release.sh",
)
RAW_EQUALITY = 'gh api "repos/$GITHUB_REPOSITORY/commits/main" --jq .sha'


def test_no_live_workflow_substitutes_ancestry_for_exact_main() -> None:
    offenders = {
        path.name: path.read_text(encoding="utf-8").count("github_main_lineage")
        for path in sorted(WORKFLOWS.glob("*.yml"))
        if "github_main_lineage" in path.read_text(encoding="utf-8")
    }
    assert not offenders, offenders


def test_live_guarded_paths_keep_the_exact_main_equality() -> None:
    """Every gated writer still proves the exact main tip, not an ancestor."""

    for path in sorted(WORKFLOWS.glob("*.yml")):
        text = path.read_text(encoding="utf-8")
        if "github_main_lineage" in text:
            assert RAW_EQUALITY not in text, path.name
        assert "github_main_lineage" not in text, path.name
    for path in LIVE_SHELLS:
        assert RAW_EQUALITY in path.read_text(encoding="utf-8"), path.name


def test_ancestry_remains_a_diagnostic_not_an_admission_path() -> None:
    """The compare classifier is still exercised, but only as context."""

    import video_channel_manager.github_main_lineage as lineage

    sha = "b" * 40
    ancestor = {"status": "ahead", "ahead_by": 12, "behind_by": 0}
    assert lineage.classify_main_lineage(ancestor) == "ancestor"
    with pytest.raises(lineage.MainLineageError, match="no longer the current main commit"):
        lineage.require_main_lineage(ancestor, head_sha=sha, ref="refs/heads/main", allow_advanced_main=False)
    with pytest.raises(lineage.MainLineageError, match="diverged"):
        lineage.require_main_lineage(
            {"status": "diverged", "ahead_by": 2, "behind_by": 3},
            head_sha=sha,
            ref="refs/heads/main",
            allow_advanced_main=True,
        )
