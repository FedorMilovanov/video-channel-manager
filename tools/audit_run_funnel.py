"""Read-only funnel measurement for a scheduled publication lane.

Why this exists
---------------
Counting "how late was the publication" hides *which* stage stopped it. A run
that returns `scheduled_slot_not_open_yet` and a run that silently declines
because the slot is already closed are both "success" in the Actions UI, so a
green tick is mistaken for a delivery.

This module turns the observed run history into an explicit funnel, so each
stage is measured separately and each drop-off is named:

    run created -> job started -> gate reached -> prepared -> sent

It only classifies data that is already there. It never dispatches, never
writes state, and never calls a provider.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# The steps that mark each stage, in funnel order. Matching is by prefix
# because the workflow step names carry long human-readable tails.
STAGE_MARKERS: tuple[tuple[str, str], ...] = (
    ("Send exactly one", "send"),
    ("Persist immutable pre-send intent", "intent"),
    ("Preflight exact Telegram bot", "prepare"),
)


@dataclass(frozen=True)
class RunFunnel:
    """The deepest stage a single scheduled run reached."""

    run_id: int
    stage: str
    job_started: bool

    @property
    def produced_publication(self) -> bool:
        return self.stage == "send"


def classify_steps(step_names: Iterable[str]) -> str:
    """Classify a run by the deepest stage that actually ran.

    `skipped` steps must not be passed here: a step that never executed proves
    nothing about how far the run got, and counting it would report a funnel
    that never happened.
    """
    ran = list(step_names)
    for marker, stage in STAGE_MARKERS:
        if any(name.startswith(marker) for name in ran):
            return stage
    return "gate"


# Refusal reasons are emitted as check-run annotations and are the only place the
# publisher's own words survive a completed run. Matching is deliberately narrow:
# an unrecognised message is `other`, never silently folded into a known bucket.
REFUSAL_MARKERS: tuple[tuple[str, str], ...] = (
    ("scheduled_slot_not_open_yet", "too_early"),
    ("is already verified for", "slot_done"),
)


def classify_refusal(message: str) -> str:
    """Classify a single check-run annotation into a funnel bucket.

    A run killed by the CI gate emits an unrelated message and lands in `other`;
    a run that completed with no annotation at all is *not* passed here, because
    "no reason given" and "reason we do not recognise" are different facts.
    """
    for marker, bucket in REFUSAL_MARKERS:
        if marker in message:
            return bucket
    return "other"


def refused_by_design(reasons: Iterable[str]) -> int:
    """Runs the publisher refused on purpose, which is not the same as failure.

    These are the runs that make a green tick meaningless: they cost a runner,
    they are counted as attempts, and they cannot publish by construction.
    """
    return sum(1 for reason in reasons if reason in {"too_early", "slot_done"})


def funnel(runs: Iterable[RunFunnel]) -> dict[str, int]:
    """Count runs by deepest stage reached, keeping zeroes visible."""
    counts = {"total": 0, "job_started": 0, "gate": 0, "prepare": 0, "intent": 0, "send": 0}
    for run in runs:
        counts["total"] += 1
        if run.job_started:
            counts["job_started"] += 1
        if run.stage in counts:
            counts[run.stage] += 1
    return counts


def delivery_ratio(publications: int, runs: int) -> float:
    """Runs spent per delivered publication, guarded against divide-by-zero."""
    if runs <= 0:
        return 0.0
    return publications / runs


def slot_closed_by_design(
    *,
    run_hour_msk: int,
    slot_open_hour_msk: int,
) -> bool:
    """True when the run cannot publish because it arrived before the slot opens.

    The publisher refuses these explicitly (exit 3), which is correct and
    cheap, but they still consume a full runner allocation and must be counted
    as structural waste rather than as attempts to publish.
    """
    return run_hour_msk < slot_open_hour_msk


def publications_per_successful_run(
    stages: Mapping[str, int],
) -> float:
    """How many green runs a single provider send cost.

    A green run that never sends is not a delivery, so it must sit in the
    denominator; that number is the honest cost of one publication.
    """
    sends = stages.get("send", 0)
    green = sum(v for k, v in stages.items() if k not in {"total", "job_started"})
    if sends <= 0:
        return 0.0
    return green / sends


def dominant_stage(stages: Mapping[str, int]) -> tuple[str, int]:
    """The stage that absorbed the most runs, and how many.

    Reported explicitly so the report cannot claim a cause without saying how
    many runs that cause actually accounts for.
    """
    candidates = [(k, v) for k, v in stages.items() if k not in {"total", "job_started"}]
    if not candidates:
        return ("none", 0)
    name, count = max(candidates, key=lambda kv: kv[1])
    return (name, count)


def build_runs(payload: Sequence[Mapping[str, Any]]) -> list[RunFunnel]:
    """Build funnel records from pre-extracted run dictionaries.

    Each input must already carry the steps that ran; this module performs no
    network access so that the measurement stays reproducible offline.
    """
    out: list[RunFunnel] = []
    for raw in payload:
        steps = [str(s) for s in raw.get("ran_steps", [])]
        out.append(
            RunFunnel(
                run_id=int(raw.get("run_id", 0)),
                stage=classify_steps(steps),
                job_started=bool(raw.get("job_started", False)),
            )
        )
    return out


@dataclass(frozen=True)
class LaneShape:
    """The job topology a lane's runs can take, and the stage each job covers.

    The quote-v6 lane gained an admission job that runs *before* the writer and
    may legitimately skip the writer entirely. A funnel that assumes one job per
    run reports a closed day as a broken pipeline, so the topology is declared
    rather than inferred.
    """

    writes: frozenset[str]
    admission_only: frozenset[str]


def classify_lane(
    *,
    job_names: Iterable[str],
    write_job_names: Iterable[str] = ("quote-v6",),
    admission_job_names: Iterable[str] = ("scheduled-admission",),
) -> str:
    """Name the shape of a run from the jobs that actually executed.

    `admission_only` is the closed-day / too-early path: the admission job ran and
    correctly decided the shared writer was not needed. It is a *successful* shape
    and must not be counted as a run that reached the publisher.
    """
    ran = set(job_names)
    if ran & set(write_job_names):
        return "writer"
    if ran & set(admission_job_names):
        return "admission_only"
    return "no_jobs"


def admission_refused(
    *,
    shape: str,
    reason: str,
) -> bool:
    """Whether an admission-only run was a deliberate refusal rather than a fault.

    Only reasons the publisher produces on purpose count. An unrecognised reason
    is not a refusal: calling it one would hide a real failure behind a benign
    label, which is the mistake this whole measurement exists to avoid.
    """
    if shape != "admission_only":
        return False
    return reason in {"too_early", "slot_done", "queue complete"}
