"""A captured exit status must be re-raised, not swallowed.

Several workflow steps deliberately disable `set -e` around a provider call to inspect its
exit code (3 means "nothing eligible this run"; 5 means "no durable outcome"). The hazard is
that after inspecting it, the step continues with `exit 0` and the job reports success even
though the publisher failed. These tests execute the real shell from the workflow files with
a stub command instead of trying to reason about them.
"""

import re
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"

# Steps that capture a provider exit status and must fail the job for anything but 0.
PROVIDER_STEPS = [
    ("lordchrist-quote-v6-publisher.yml", "Send exactly one v6 message with HTML quote formatting"),
    ("legendary-poet-illustrated-quiz.yml", "Send exactly one native illustrated quiz"),
]


def _step(filename: str, name: str) -> str:
    job = yaml.safe_load((WORKFLOWS / filename).read_text(encoding="utf-8"))
    for job_body in job["jobs"].values():
        for step in job_body.get("steps", []):
            if step.get("name") == name:
                return step["run"]
    raise AssertionError(f"step not found: {filename}: {name}")


def _dummy_env() -> dict[str, str]:
    """Values for every $VAR the provider steps read under `set -u`.

    The provider command is stubbed, so the values are irrelevant; they only stop
    the shell from aborting on an unset variable before reaching the exit-status
    logic under test.
    """
    env = {
        "GH_TOKEN": "x",
        "LEGENDARY_POET_TELEGRAM_BOT_TOKEN": "x",
        "GITHUB_SHA": "0" * 40,
        "GITHUB_RUN_ID": "1",
        "GITHUB_RUN_ATTEMPT": "1",
    }
    for filename, step_name in PROVIDER_STEPS:
        for name in re.findall(r"\$\{?([A-Z][A-Z0-9_]*)", _step(filename, step_name)):
            env.setdefault(name, "x")
    return env


@pytest.mark.parametrize("filename,step_name", PROVIDER_STEPS)
def test_failed_provider_exit_fails_the_job(tmp_path: Path, filename: str, step_name: str) -> None:
    """A status of 1 must propagate, even when the outcome artifact exists.

    Before the fix both steps ended in `exit 0`, so a failed publish was reported as a
    successful workflow run. This executes the real shell with a stub that exits 1.
    """
    script = _step(filename, step_name)
    (tmp_path / ".runtime").mkdir(parents=True, exist_ok=True)
    # The outcome file exists even for failed sends; its presence must not mask the status.
    for candidate in (".runtime/lordchrist-v6-outcome.json", ".runtime/legendary-quiz-outcome.json"):
        (tmp_path / candidate).write_text("{}", encoding="utf-8")
    (tmp_path / "out.txt").touch()

    stub_prefix = (
        "python() { echo 'provider failed' >&2; return \"$STUB_STATUS\"; }\n"
        "python3() { echo 'provider failed' >&2; return \"$STUB_STATUS\"; }\n"
    )
    result = subprocess.run(
        ["bash", "-e", "-c", stub_prefix + script],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "GITHUB_OUTPUT": str(tmp_path / "out.txt"),
            "STUB_STATUS": "1",
            **_dummy_env(),
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1


@pytest.mark.parametrize("filename,step_name", PROVIDER_STEPS)
def test_successful_provider_exit_keeps_the_job_green(tmp_path: Path, filename: str, step_name: str) -> None:
    script = _step(filename, step_name)
    (tmp_path / ".runtime").mkdir(parents=True, exist_ok=True)
    for candidate in (".runtime/lordchrist-v6-outcome.json", ".runtime/legendary-quiz-outcome.json"):
        (tmp_path / candidate).write_text("{}", encoding="utf-8")
    (tmp_path / "out.txt").touch()
    stub_prefix = 'python() { return "$STUB_STATUS"; }\npython3() { return "$STUB_STATUS"; }\n'
    result = subprocess.run(
        ["bash", "-e", "-c", stub_prefix + script],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "GITHUB_OUTPUT": str(tmp_path / "out.txt"),
            "STUB_STATUS": "0",
            **_dummy_env(),
        },
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0


def test_no_provider_step_ends_in_an_unconditional_success() -> None:
    """Static backstop: a step that captures a status must re-raise it.

    Cheap guard so a future edit that removes the re-raise fails here even if the
    executable tests are skipped for environment reasons.
    """
    swallowed = []
    for filename, step_name in PROVIDER_STEPS:
        script = _step(filename, step_name)
        assert "status=$?" in script, f"{filename} no longer captures a status"
        if not re.search(r'\[\[ "\$status" == "0" \]\] \|\| exit', script):
            swallowed.append(f"{filename}: {step_name}")
    assert not swallowed, f"steps swallow a non-zero provider status: {swallowed}"
