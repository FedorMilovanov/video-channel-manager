from __future__ import annotations

import pytest
import yaml

from _workflow_actions import (
    MINIMUM_RELEASES,
    WORKFLOW_DIR,
    ActionPinError,
    assert_actions_pinned,
    assert_no_retired_refs,
    iter_action_pins,
    workflow_pins,
)


def test_every_workflow_action_is_pinned_to_a_full_commit_sha() -> None:
    """No workflow may execute a moving tag, branch or short SHA."""

    pins_by_workflow = workflow_pins()

    assert pins_by_workflow, "expected at least one workflow file"
    assert all(pins for pins in pins_by_workflow.values()), "every workflow must pin its actions"


def test_pinned_actions_meet_the_reviewed_minimum_release() -> None:
    """A reviewed minimum blocks downgrades without freezing routine bumps."""

    observed: set[str] = set()

    for workflow, pins in workflow_pins().items():
        for pin in pins:
            minimum = MINIMUM_RELEASES.get(pin.action)
            if minimum is None:
                continue
            observed.add(pin.action)
            assert pin.release >= minimum, (workflow, pin.action, pin.version)

    assert observed == set(MINIMUM_RELEASES)


def test_single_source_of_truth_publication_runtime_is_pinned_consistently() -> None:
    """Every workflow must agree on one release of a shared action."""

    releases_by_action: dict[str, set[str]] = {}

    for pins in workflow_pins().values():
        for pin in pins:
            releases_by_action.setdefault(pin.action, set()).add(pin.version or "")

    assert all(len(releases) == 1 for releases in releases_by_action.values()), releases_by_action


def test_unpinned_action_reference_is_rejected() -> None:
    with pytest.raises(ActionPinError, match="full 40-hex commit SHA"):
        assert_actions_pinned("      - uses: actions/checkout@v4\n", source="fixture.yml")


def test_short_sha_action_reference_is_rejected() -> None:
    with pytest.raises(ActionPinError, match="full 40-hex commit SHA"):
        assert_actions_pinned(
            "      - uses: actions/checkout@3d3c42e # v7.0.1\n",
            source="fixture.yml",
        )


def test_undocumented_release_comment_is_rejected() -> None:
    with pytest.raises(ActionPinError, match="must document its release version"):
        assert_actions_pinned(
            "      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1\n",
            source="fixture.yml",
        )


def test_reviewed_minimum_blocks_a_downgrade() -> None:
    with pytest.raises(ActionPinError, match="below the reviewed minimum"):
        assert_actions_pinned(
            "      - uses: actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a # v7.0.0\n",
            source="fixture.yml",
        )


def test_retired_reference_is_rejected_even_when_well_formed() -> None:
    retired = "actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd"

    with pytest.raises(ActionPinError, match="retired action reference is back"):
        assert_actions_pinned(f"      - uses: {retired} # v7.0.0\n", source="fixture.yml")
    with pytest.raises(ActionPinError, match="retired action reference is present"):
        assert_no_retired_refs(f"      - uses: {retired} # v7.0.0\n", source="fixture.yml")


def test_parser_reads_action_ref_and_release() -> None:
    pins = iter_action_pins("      - uses: actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9 # v7.0.2\n")

    assert len(pins) == 1
    assert pins[0].action == "actions/upload-artifact"
    assert pins[0].version == "v7.0.2"
    assert pins[0].release == (7, 0, 2)
    assert pins[0].reference == "actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9"


def test_every_workflow_declares_permissions_timeouts_concurrency_and_checkout_credential_boundaries() -> None:
    """Every workflow must bound permissions, job runtime, concurrency, and git credentials."""

    worktree_state_writers = {
        "lordchrist-charnock-corrections.yml",
        "lordchrist-charnock-scheduled-reissue.yml",
        "lordchrist-historical-media-regenerate-once.yml",
        "lordchrist-telegraph-poster.yml",
    }

    for wf_path in sorted(WORKFLOW_DIR.glob("*.yml")):
        data = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        assert isinstance(data, dict), wf_path.name
        assert "permissions" in data, f"{wf_path.name} must declare explicit top-level permissions"

        jobs = data.get("jobs")
        assert isinstance(jobs, dict) and jobs, f"{wf_path.name} must define at least one job"

        has_top_concurrency = "concurrency" in data
        for job_id, job in jobs.items():
            assert isinstance(job, dict), (wf_path.name, job_id)
            assert "timeout-minutes" in job, f"{wf_path.name}:{job_id} must set timeout-minutes"
            assert has_top_concurrency or "concurrency" in job, (
                f"{wf_path.name}:{job_id} must define workflow- or job-level concurrency"
            )

            for step in job.get("steps", []):
                if not isinstance(step, dict):
                    continue
                uses = str(step.get("uses") or "")
                if not uses.startswith("actions/checkout@"):
                    continue
                with_cfg = step.get("with") or {}
                persist = with_cfg.get("persist-credentials")
                if persist is False:
                    continue
                ref = str(with_cfg.get("ref") or "")
                path = str(with_cfg.get("path") or "")
                if wf_path.name in worktree_state_writers and not ref and not path:
                    continue
                assert persist is True and ref.startswith("state/") and path.startswith(".state/"), (
                    f"{wf_path.name}:{job_id} checkout persists credentials outside isolated state branch: "
                    f"persist={persist!r}, ref={ref!r}, path={path!r}"
                )

    for quality_wf in ("ci.yml", "milovi-telegram-feed-quality.yml", "svodka-quality.yml"):
        data = yaml.safe_load((WORKFLOW_DIR / quality_wf).read_text(encoding="utf-8"))
        cancel = data.get("concurrency", {}).get("cancel-in-progress")
        assert cancel is not True, (
            f"{quality_wf} gates downstream scheduled publishers on exact main SHA; "
            f"cancel-in-progress must not cancel refs/heads/main runs (got {cancel!r})"
        )

    repo_root = WORKFLOW_DIR.parents[1]
    for candidate in [*sorted(WORKFLOW_DIR.glob("*.yml")), *sorted((repo_root / "scripts").glob("*.sh"))]:
        text = candidate.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if ":refs/remotes/origin/" in line:
                assert "+refs/heads/" in line, (
                    f"{candidate.relative_to(repo_root)}:{lineno} must use forced +refs/heads/... refspec "
                    f"when fetching into refs/remotes/origin/: {line.strip()!r}"
                )


def test_lordchrist_publisher_group_never_cancels_an_in_flight_run() -> None:
    """H14: the shared mutex is intentional; a newer run must not cancel a send.

    `cancel-in-progress: true` on a reconcile/editorial workflow would let a
    newly dispatched recovery cancel an in-flight publisher inside the same
    concurrency group, which can interrupt a provider mutation. The safe
    remediation is the claim-lease diagnosis (`inspect-claim`), not cancellation.
    """

    group = "lordchrist-telegram-publisher"
    members: list[str] = []
    for path in sorted(WORKFLOW_DIR.glob("*.yml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        concurrencies = []
        if isinstance(data.get("concurrency"), dict):
            concurrencies.append(data["concurrency"])
        for job in (data.get("jobs") or {}).values():
            if isinstance(job.get("concurrency"), dict):
                concurrencies.append(job["concurrency"])
        for entry in concurrencies:
            if entry.get("group") == group:
                members.append(path.name)
                assert entry.get("cancel-in-progress") is not True, (
                    f"{path.name} must not cancel an in-flight run in {group}"
                )

    assert len(members) >= 8, members
    assert "lordchrist-reconcile-provider-outcome.yml" in members
    assert "lordchrist-quote-v6-publisher.yml" in members
