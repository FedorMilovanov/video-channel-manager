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
    step = next(step for step in job["steps"] if step["name"] == "Scan all reachable Git history")
    assert not step.get("continue-on-error")
    script = step["run"]
    assert "--redact" in script and "--exit-code=2" in script and '--log-opts="--all --full-history --sparse"' in script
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
        env={"PATH": os.environ["PATH"], "RUNNER_TEMP": str(tmp_path), "SCAN_STATUS": str(status)},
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
