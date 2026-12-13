"""Tests for the read-only run funnel measurement."""

from __future__ import annotations

from tools.audit_run_funnel import (
    admission_refused,
    classify_lane,
    classify_refusal,
    RunFunnel,
    build_runs,
    classify_steps,
    delivery_ratio,
    dominant_stage,
    funnel,
    publications_per_successful_run,
    refused_by_design,
    slot_closed_by_design,
)


def test_send_is_the_deepest_stage() -> None:
    assert classify_steps(["Send exactly one v6 message with HTML quote formatting"]) == "send"


def test_intent_without_send_is_not_a_delivery() -> None:
    assert classify_steps(["Persist immutable pre-send intent in shared state"]) == "intent"


def test_prepare_no_op_is_distinct_from_send() -> None:
    assert classify_steps(["Preflight exact Telegram bot and prepare one quote"]) == "prepare"


def test_gate_only_run_reached_no_publication_step() -> None:
    assert classify_steps(["Require verified current-main CI before any new state or send"]) == "gate"


def test_skipped_steps_must_not_be_counted_as_reached() -> None:
    # A skipped send is not a send: callers pass only steps that actually ran.
    assert classify_steps([]) == "gate"


def test_funnel_keeps_zero_stages_visible() -> None:
    runs = [
        RunFunnel(run_id=1, stage="prepare", job_started=True),
        RunFunnel(run_id=2, stage="prepare", job_started=True),
        RunFunnel(run_id=3, stage="send", job_started=True),
        RunFunnel(run_id=4, stage="gate", job_started=False),
    ]
    counts = funnel(runs)
    assert counts["total"] == 4
    assert counts["job_started"] == 3
    assert counts["prepare"] == 2
    assert counts["send"] == 1
    assert counts["intent"] == 0
    assert dominant_stage(counts) == ("prepare", 2)


def test_dominant_stage_on_empty_funnel() -> None:
    assert dominant_stage({}) == ("none", 0)


def test_delivery_ratio_guards_against_zero_runs() -> None:
    assert delivery_ratio(0, 0) == 0.0
    assert delivery_ratio(3, 4) == 0.75


def test_publications_per_successful_run_counts_green_no_ops() -> None:
    # One send costs every green run, including the ones that never sent.
    counts = {"total": 92, "job_started": 92, "gate": 6, "prepare": 75, "intent": 0, "send": 11}
    assert publications_per_successful_run(counts) == 92 / 11


def test_publications_per_successful_run_without_send() -> None:
    assert publications_per_successful_run({"prepare": 5, "send": 0}) == 0.0


def test_slot_closed_by_design_pins_the_boundary() -> None:
    assert slot_closed_by_design(run_hour_msk=8, slot_open_hour_msk=10) is True
    assert slot_closed_by_design(run_hour_msk=10, slot_open_hour_msk=10) is False


def test_build_runs_ignores_missing_steps() -> None:
    runs = build_runs([{"run_id": 7, "ran_steps": [], "job_started": False}])
    assert runs[0].run_id == 7
    assert runs[0].stage == "gate"
    assert runs[0].produced_publication is False


def test_refusal_markers_are_distinct_buckets() -> None:
    assert classify_refusal("scheduled_slot_not_open_yet: opens at 10:00") == "too_early"
    assert classify_refusal("scheduled slot morning is already verified for 2026-12-12") == "slot_done"


def test_unrecognised_annotation_is_other_not_a_known_bucket() -> None:
    # "Process completed with exit code 1." arrives when the CI gate kills the run.
    assert classify_refusal("Process completed with exit code 1.") == "other"


def test_refused_by_design_counts_only_deliberate_refusals() -> None:
    reasons = ["too_early", "slot_done", "other", "too_early"]
    assert refused_by_design(reasons) == 3


def test_two_job_lane_separates_admission_from_writer() -> None:
    assert classify_lane(job_names=["scheduled-admission"]) == "admission_only"
    assert classify_lane(job_names=["quote-v6"]) == "writer"
    assert classify_lane(job_names=["scheduled-admission", "quote-v6"]) == "writer"


def test_run_with_no_jobs_is_its_own_shape() -> None:
    assert classify_lane(job_names=[]) == "no_jobs"


def test_admission_only_refusal_is_not_a_failure() -> None:
    assert admission_refused(shape="admission_only", reason="slot_done") is True
    assert admission_refused(shape="admission_only", reason="too_early") is True


def test_unrecognised_reason_is_never_called_a_refusal() -> None:
    # An unknown reason must surface as a fault, not hide behind a benign label.
    assert admission_refused(shape="admission_only", reason="something_new") is False


def test_writer_shape_is_never_admission_refused() -> None:
    assert admission_refused(shape="writer", reason="slot_done") is False
