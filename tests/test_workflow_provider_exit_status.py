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
    ("lordchrist-telegram-poster.yml", "Send exactly one historical rich message"),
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


@pytest.mark.parametrize(
    ("workflow_name", "step_name", "send_step_id", "output_key"),
    [
        (
            "lordchrist-quote-v6-publisher.yml",
            "Archive Telegram outcome for recovery without retries",
            "send",
            "result",
        ),
        (
            "lordchrist-quote-v6-publisher.yml",
            "Persist verified publication or uncertain-effect blocker",
            "send",
            "result",
        ),
        (
            "legendary-poet-illustrated-quiz.yml",
            "Archive provider outcome before state transition",
            "send",
            "exit_code",
        ),
        ("legendary-poet-illustrated-quiz.yml", "Apply exact outcome and verify protected state", "send", "exit_code"),
        (
            "lordchrist-telegram-poster.yml",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-telegram-poster.yml",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-telegram-poster.yml",
            "Capture exact Lordchrist provider outcome",
            "send",
            "exit_code",
        ),
    ],
)
def test_downstream_outcome_steps_run_when_send_exits_nonzero(
    workflow_name: str, step_name: str, send_step_id: str, output_key: str
) -> None:
    """Archive/persist/apply must run whenever send produced an exit code, even non-zero."""
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == step_name:
                cond = str(step.get("if") or "")
                assert f"steps.{send_step_id}.outcome == 'success'" not in cond
                assert f"steps.{send_step_id}.outputs.{output_key} != ''" in cond
                assert "!cancelled()" in cond
                return
    raise AssertionError(f"{step_name!r} not found in {workflow_name}")


def test_legendary_poet_max_publication_lag_within_runtime_cap() -> None:
    """Workflow MAX_PUBLICATION_LAG_MINUTES must satisfy publication_freshness (1..360)."""
    from datetime import UTC, datetime
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_publication_freshness import publication_freshness

    workflow = yaml.safe_load((WORKFLOWS / "legendary-poet-illustrated-quiz.yml").read_text(encoding="utf-8"))
    lag = int(workflow["jobs"]["exact-quiz"]["env"]["MAX_PUBLICATION_LAG_MINUTES"])
    assert 1 <= lag <= 360
    release_path = Path(__file__).resolve().parents[1] / workflow["jobs"]["exact-quiz"]["env"]["RELEASE_PATH"]
    release = load_release(release_path)
    publication_freshness(
        release,
        release.items[0].publication_id,
        now=datetime.now(tz=UTC),
        max_lag_minutes=lag,
    )
