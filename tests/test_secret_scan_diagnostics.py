"""Run the actual full-history shell step with synthetic, untrusted scanner output."""

import json
import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[1] / ".github/workflows/secret-scan.yml"


@pytest.mark.parametrize("status,valid", [(0, True), (1, True), (2, True), (2, False), (127, False)])
def test_history_scan_preserves_status_and_only_reports_safe_coordinates(
    tmp_path: Path, status: int, valid: bool
) -> None:
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["gitleaks"]
    step = next(step for step in job["steps"] if step["name"] == "Scan the change's own history")
    assert not step.get("continue-on-error")
    script = step["run"]
    # The scan is scoped to the change, never to every ref in the clone: a verdict
    # must not depend on unrelated agent/arena branches.
    assert "--redact" in script and "--exit-code=2" in script
    assert '--log-opts="--all --full-history --sparse"' not in script
    finding = {
        "message": {"text": "private sample"},
        "partialFingerprints": {
            "commitSha": "a" * 40 if valid else "a" * 40 + "\n::notice::private",
            "email": "private",
        },
        "locations": [{"physicalLocation": {"artifactLocation": {"uri": "private"}, "region": {"startLine": 110}}}],
    }
    (tmp_path / "gitleaks-full-history.sarif").write_text(
        json.dumps({"runs": [{"results": [finding] * 12}]}), encoding="utf-8"
    )
    stub = 'gitleaks() { if [[ "$1" == version ]]; then return 0; fi; return "$SCAN_STATUS"; }\n'
    result = subprocess.run(
        ["bash", "-e", "-c", stub + script],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "RUNNER_TEMP": str(tmp_path),
            "SCAN_STATUS": str(status),
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_BASE_REF": "main",
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == status
    assert "private" not in result.stdout + result.stderr
    if status == 2 and valid:
        assert result.stdout.count("a" * 40 + ", line 110") == 8
        assert "12 findings" in result.stdout
    elif status == 2:
        assert "diagnostics unavailable" in result.stdout
    else:
        assert not result.stdout


@pytest.mark.parametrize(
    "event,base_ref,expected",
    [
        ("pull_request", "main", "origin/main..HEAD"),
        ("push", "", "-1"),
        ("schedule", "", "--all"),
        ("workflow_dispatch", "", "--all"),
    ],
)
def test_scan_range_is_scoped_to_the_change_except_for_unattended_audits(
    tmp_path: Path, event: str, base_ref: str, expected: str
) -> None:
    """`--all` may only ever run unattended.

    On push/pull_request the scan must be a function of the change, otherwise the
    verdict depends on which unrelated lanes the clone happens to contain. The
    weekly schedule keeps whole-history coverage because nothing gates on it.
    """
    job = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["gitleaks"]
    step = next(step for step in job["steps"] if step["name"] == "Scan the change's own history")
    script = step["run"]

    recorded = tmp_path / "log-opts.txt"
    stub = (
        "gitleaks() {\n"
        f'  if [[ "$1" == version ]]; then return 0; fi\n'
        f'  for arg in "$@"; do case "$arg" in --log-opts=*) printf "%s" "${{arg#--log-opts=}}" > {recorded} ;; esac; done\n'
        "  return 0\n"
        "}\n"
    )
    result = subprocess.run(
        ["bash", "-e", "-c", stub + script],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_EVENT_NAME": event,
            "GITHUB_BASE_REF": base_ref,
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert recorded.read_text(encoding="utf-8") == expected
