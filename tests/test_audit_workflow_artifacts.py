"""Tests for the read-only workflow artefact check."""

from __future__ import annotations

from tools.audit_workflow_artifacts import (
    audit_steps,
    failing_gate_is_readable,
    job_saves_evidence,
    missing_evidence_steps,
    report_paths,
    step_persists,
)

SECRET_SCAN_STEP = {
    "name": "Scan all reachable Git history",
    "run": (
        "gitleaks detect --redact --exit-code=2 "
        "--report-format=sarif --report-path=gitleaks-full-history.sarif "
        '--log-opts="--all --full-history --sparse"'
    ),
}


def test_report_path_is_extracted() -> None:
    assert report_paths(SECRET_SCAN_STEP["run"]) == ["gitleaks-full-history.sarif"]


def test_report_path_accepts_equals_form() -> None:
    assert report_paths("tool --report-path=out.json") == ["out.json"]


def test_plain_redirection_is_not_treated_as_an_artifact() -> None:
    # Incidental log capture must not make the check noisy.
    assert report_paths("echo hello > notes.txt") == []


def test_real_step_is_flagged_as_unreadable_on_failure() -> None:
    assert missing_evidence_steps([SECRET_SCAN_STEP]) == ["Scan all reachable Git history"]
    assert failing_gate_is_readable([SECRET_SCAN_STEP]) is False


def test_upload_step_makes_the_gate_readable() -> None:
    steps = [
        SECRET_SCAN_STEP,
        {"name": "Publish report", "uses": "actions/upload-artifact@v7"},
    ]
    assert missing_evidence_steps(steps) == []


def test_step_summary_counts_as_persistence() -> None:
    assert step_persists('echo "$x" >> "$GITHUB_STEP_SUMMARY"')


def test_artifact_word_in_the_same_step_counts_as_persistence() -> None:
    assert step_persists("--report-path=r.json  # artifact written for download")


def test_step_without_report_flag_is_ignored() -> None:
    assert audit_steps([{"name": "Set up job", "run": "echo ready"}]) == []


def test_risk_exposes_both_fields() -> None:
    (risk,) = audit_steps([SECRET_SCAN_STEP])
    assert risk.step_name == "Scan all reachable Git history"
    assert risk.report_path == "gitleaks-full-history.sarif"
    assert risk.is_risk is True


def test_multiple_report_flags_all_reported() -> None:
    step = {"name": "multi", "run": "a --report-path=one.json --report-path two.json"}
    assert sorted(report_paths(step["run"])) == ["one.json", "two.json"]


def test_persistence_is_job_level_not_step_level() -> None:
    # An upload step later in the same job saves a file an earlier step wrote;
    # judging each step alone would flag every correct pipeline.
    steps = [
        SECRET_SCAN_STEP,
        {"name": "Upload", "uses": "actions/upload-artifact@cf430e03"},
    ]
    assert job_saves_evidence(steps) is True


def test_job_with_no_upload_anywhere_loses_the_report() -> None:
    assert job_saves_evidence([SECRET_SCAN_STEP]) is False


def test_repository_has_exactly_one_unreadable_gate() -> None:
    """Pin the real finding: an inventory test over the repo's own workflows.

    If someone adds a second report-writing step without a way to keep the
    report, this fails — which is the point. If the secret scan is fixed, the
    expected list becomes empty and the assertion should be updated with it.
    """
    import glob
    from pathlib import Path

    import yaml

    risks: list[str] = []
    for path in sorted(glob.glob(".github/workflows/*.yml")):
        workflow = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        for step_risks in (audit_steps(job.get("steps") or []) for job in (workflow.get("jobs") or {}).values()):
            risks.extend(f"{Path(path).name}:{risk.step_name}" for risk in step_risks if risk.is_risk)
    assert risks == ["secret-scan.yml:Scan all reachable Git history"]
