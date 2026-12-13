"""Read-only check that a failing gate leaves evidence behind.

Why this exists
---------------
A security scan that writes its report to the runner workspace and then exits
non-zero destroys the only thing that could explain the failure: the report is
created inside the failing job and the job's filesystem disappears with the
runner. The run is then red and unreadable, and "a secret was found" is
indistinguishable from "the scanner broke".

The rule this module encodes is narrow and mechanical: a step that writes a
report to a path should have a way for that path to outlive the job. It works on
parsed workflow text, so it needs no runner, no network, and no credentials.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

# Flags that write a file the operator is expected to read afterwards.
ARTIFACT_FLAGS = ("--report-path", "--output", "-o")

# Any of these means the file has a chance to survive the job.
PERSISTENCE_MARKERS = (
    "upload-artifact",
    "GITHUB_STEP_SUMMARY",
    "GITHUB_OUTPUT",
    "actions/upload",
    "artifact",
)

_REPORT_PATH = re.compile(r"--report-path(?:=|\s+)\"?([^\s\"']+)\"?")


@dataclass(frozen=True)
class ArtifactRisk:
    """One step that writes a report and may lose it."""

    step_name: str
    report_path: str
    persists: bool

    @property
    def is_risk(self) -> bool:
        return not self.persists


def report_paths(script: str) -> list[str]:
    """Every report file a shell script writes.

    Only explicit report flags are returned. A redirection like `> out.txt` is
    deliberately ignored: it is usually incidental log capture, and treating it
    as an artefact would make the check noisy enough to be ignored.
    """
    return list(_REPORT_PATH.findall(script))


def step_persists(block: str) -> bool:
    """Whether a step has any mechanism for its output to outlive the job."""
    lowered = block.lower()
    return any(marker.lower() in lowered for marker in PERSISTENCE_MARKERS)


def audit_steps(steps: Iterable[Mapping[str, Any]]) -> list[ArtifactRisk]:
    """Flag steps that write a report without any way to keep it.

    Persistence is a **job-level** property: an `upload-artifact` step in a later
    step of the same job can save a file an earlier step wrote. Judging each step
    in isolation would flag every correct pipeline, so the whole job is inspected
    before any step is accused.
    """
    steps = list(steps)
    job_persists = any(step_persists(str(s.get("run") or "") + str(s.get("uses") or "")) for s in steps)
    risks: list[ArtifactRisk] = []
    for step in steps:
        script = str(step.get("run") or "")
        paths = report_paths(script)
        if not paths:
            continue
        persists = job_persists or step_persists(script + str(step.get("uses") or ""))
        for path in paths:
            risks.append(
                ArtifactRisk(
                    step_name=str(step.get("name") or "<unnamed>"),
                    report_path=path,
                    persists=persists,
                )
            )
    return risks


def missing_evidence_steps(steps: Iterable[Mapping[str, Any]]) -> list[str]:
    """Names of steps whose report would be lost on failure.

    Returned as names rather than risks so a caller can assert on them directly
    in a regression test.
    """
    return [risk.step_name for risk in audit_steps(steps) if risk.is_risk]


def failing_gate_is_readable(steps: Iterable[Mapping[str, Any]]) -> bool:
    """True when a red run of this job would still leave evidence behind.

    Reads as a question because that is what it is: the answer for a security
    gate should be yes, and today it is no.
    """
    return not missing_evidence_steps(steps)


def job_saves_evidence(steps: Iterable[Mapping[str, Any]]) -> bool:
    """Whether the job as a whole can keep a report an earlier step wrote.

    Separate from `failing_gate_is_readable` because the two questions are
    different: one asks "is this step accused", the other "can this job ever
    produce a reviewable failure".
    """
    steps = list(steps)
    return any(step_persists(str(s.get("run") or "") + str(s.get("uses") or "")) for s in steps)
