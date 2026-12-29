"""A captured exit status must be re-raised, not swallowed.

Several workflow steps deliberately disable `set -e` around a provider call to inspect its
exit code (3 means "nothing eligible this run"; 5 means "no durable outcome"). The hazard is
that after inspecting it, the step continues with `exit 0` and the job reports success even
though the publisher failed. These tests execute the real shell from the workflow files with
a stub command instead of trying to reason about them.
"""

import ast
import re
import subprocess
import sys
import textwrap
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


def _job_step(filename: str, job_name: str, name: str) -> str:
    workflow = yaml.safe_load((WORKFLOWS / filename).read_text(encoding="utf-8"))
    for step in workflow["jobs"][job_name].get("steps", []):
        if step.get("name") == name:
            return step["run"]
    raise AssertionError(f"step not found: {filename}:{job_name}: {name}")


@pytest.mark.parametrize("job_name", ["scheduled-publish", "manual-control"])
@pytest.mark.parametrize("stub_status", ["1", "6"])
def test_hymnsforgod_send_preserves_nonzero_exit_and_parses_inline_python(
    tmp_path: Path, job_name: str, stub_status: str
) -> None:
    """Both HymnsForGod send steps must preserve exact exit status and run valid python3."""
    script = _job_step("hymnsforgod-scheduled-poster.yml", job_name, "Send exactly one hymn study")
    (tmp_path / ".runtime").mkdir(parents=True, exist_ok=True)
    out = tmp_path / "out.txt"
    out.touch()

    env = {
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "GITHUB_OUTPUT": str(out),
        "STUB_STATUS": stub_status,
        "GH_TOKEN": "x",
        "LORDCHRIST_TELEGRAM_BOT_TOKEN": "x",
    }
    for name in re.findall(r"\$\{?([A-Z][A-Z0-9_]*)", script):
        env.setdefault(name, "x")

    stub_prefix = 'python() { printf \'{"provider_effect": "may_exist"}\\n\'; echo "provider failed" >&2; return "$STUB_STATUS"; }\n'
    result = subprocess.run(
        ["bash", "-e", "-c", stub_prefix + script],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == int(stub_status), result.stderr
    assert f"exit_code={stub_status}" in out.read_text(encoding="utf-8")
    assert "provider_effect=may_exist" in result.stdout


@pytest.mark.parametrize(
    ("workflow_name", "job_name", "step_name", "send_step_id", "output_key"),
    [
        (
            "hymnsforgod-scheduled-poster.yml",
            "scheduled-publish",
            "Archive provider outcome before state transition",
            "send",
            "exit_code",
        ),
        (
            "hymnsforgod-scheduled-poster.yml",
            "scheduled-publish",
            "Apply exact outcome and verify protected state",
            "send",
            "exit_code",
        ),
        (
            "hymnsforgod-scheduled-poster.yml",
            "manual-control",
            "Archive provider outcome before state transition",
            "send",
            "exit_code",
        ),
        (
            "hymnsforgod-scheduled-poster.yml",
            "manual-control",
            "Apply exact outcome and verify protected state",
            "send",
            "exit_code",
        ),
        (
            "lordchrist-quiz-series-04-poster.yml",
            "exact-control-plane",
            "Archive exact provider outcome before state mutation",
            "send",
            "status",
        ),
        (
            "lordchrist-quiz-series-04-poster.yml",
            "exact-control-plane",
            "Apply exact outcome and persist terminal or blocking state",
            "send",
            "status",
        ),
        (
            "milovi-telegram-feed-publisher.yml",
            "exact-control-plane",
            "Archive exact provider outcome before state mutation",
            "send",
            "status",
        ),
        (
            "milovi-telegram-feed-publisher.yml",
            "exact-control-plane",
            "Apply exact outcome and persist terminal or blocking state",
            "send",
            "status",
        ),
        (
            "lordchrist-shorts4-publisher.yml",
            "four-video-single-writer",
            "Archive exact provider outcome to allow safe reconciliation",
            "send",
            "status",
        ),
        (
            "lordchrist-shorts4-publisher.yml",
            "four-video-single-writer",
            "Apply receipt or conservative uncertain-effect blocker",
            "send",
            "status",
        ),
        (
            "lordchrist-historical-christmas-poster.yml",
            "historical-christmas",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-christmas-poster.yml",
            "historical-christmas",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-archival-successor-poster.yml",
            "historical-archival-successor",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-archival-successor-poster.yml",
            "historical-archival-successor",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-archival-successor-2-poster.yml",
            "historical-archival-successor-2",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-archival-successor-2-poster.yml",
            "historical-archival-successor-2",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-christmas-successor-poster.yml",
            "historical-christmas-successor",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-christmas-successor-poster.yml",
            "historical-christmas-successor",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-christmas-successor-2-poster.yml",
            "historical-christmas-successor-2",
            "Archive exact historical provider outcome before durable result mutation",
            "historical_send",
            "exit_code",
        ),
        (
            "lordchrist-historical-christmas-successor-2-poster.yml",
            "historical-christmas-successor-2",
            "Apply archived historical outcome",
            "historical_send",
            "exit_code",
        ),
    ],
)
def test_multichannel_and_historical_downstream_steps_run_when_send_exits_nonzero(
    workflow_name: str, job_name: str, step_name: str, send_step_id: str, output_key: str
) -> None:
    """All multichannel and historical archive/apply steps must run on non-zero send exit."""
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    for step in workflow["jobs"][job_name].get("steps", []):
        if step.get("name") == step_name:
            cond = str(step.get("if") or "")
            assert f"steps.{send_step_id}.outcome == 'success'" not in cond
            assert f"steps.{send_step_id}.outputs.{output_key} != ''" in cond
            assert "!cancelled()" in cond or "always()" in cond
            return
    raise AssertionError(f"{step_name!r} not found in {workflow_name}:{job_name}")


@pytest.mark.parametrize(
    ("workflow_name", "job_name", "step_name"),
    [
        ("svodka-canary.yml", "canary", "Archive exact provider outcome before state mutation"),
        ("svodka-canary.yml", "canary", "Apply and persist exact provider outcome"),
        ("svodka-scheduled-publisher.yml", "publish-next", "Archive exact provider outcome before state mutation"),
        ("svodka-scheduled-publisher.yml", "publish-next", "Apply and persist exact scheduled provider outcome"),
    ],
)
def test_svodka_downstream_steps_run_when_send_is_not_skipped(
    workflow_name: str, job_name: str, step_name: str
) -> None:
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    for step in workflow["jobs"][job_name].get("steps", []):
        if step.get("name") == step_name:
            cond = str(step.get("if") or "")
            assert "steps.send.outcome == 'success'" not in cond
            assert "steps.send.outcome != 'skipped'" in cond
            assert "!cancelled()" in cond
            return
    raise AssertionError(f"{step_name!r} not found in {workflow_name}:{job_name}")


def test_all_workflow_inline_python_heredocs_parse_cleanly() -> None:
    """Every inline Python heredoc in .github/workflows/*.yml must be syntactically valid."""
    heredoc_re = re.compile(r"python3?\b[^\n]*<<\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
    failures: list[str] = []
    parsed_count = 0

    for workflow_path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        for job_name, job in (workflow.get("jobs") or {}).items():
            for step in job.get("steps", []):
                run = step.get("run")
                if not isinstance(run, str):
                    continue
                lines = run.splitlines()
                idx = 0
                while idx < len(lines):
                    match = heredoc_re.search(lines[idx])
                    if not match:
                        idx += 1
                        continue
                    delimiter = match.group(1)
                    idx += 1
                    body_lines: list[str] = []
                    while idx < len(lines) and lines[idx].strip() != delimiter:
                        body_lines.append(lines[idx])
                        idx += 1
                    if idx >= len(lines):
                        failures.append(
                            f"{workflow_path.name}:{job_name}:{step.get('name')}: unterminated heredoc {delimiter!r}"
                        )
                        break
                    code = textwrap.dedent("\n".join(body_lines))
                    try:
                        ast.parse(code, filename=f"{workflow_path.name}:{job_name}")
                        parsed_count += 1
                    except SyntaxError as exc:
                        failures.append(
                            f"{workflow_path.name}:{job_name}:{step.get('name')}: {exc.msg} (line {exc.lineno})"
                        )
                    idx += 1

    assert parsed_count > 0
    assert not failures, "\n".join(failures)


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


@pytest.mark.parametrize(
    ("workflow_name", "job_name", "gate_step_id", "resolver_token"),
    [
        ("hymnsforgod-scheduled-poster.yml", "scheduled-publish", "reprove", "resolve-pre-send-absent"),
        ("hymnsforgod-scheduled-poster.yml", "manual-control", "reprove", "resolve-pre-send-absent"),
        (
            "hymnsforgod-silent-night-articles-poster.yml",
            "silent-night-articles-control",
            "reprove",
            "resolve-pre-send-absent",
        ),
        ("lordchrist-shorts4-publisher.yml", "four-video-single-writer", "reprove", "resolve-pre-send-absent"),
        ("milovi-telegram-feed-publisher.yml", "exact-control-plane", "reprove", "resolve-pre-send-absent"),
        ("legendary-poet-illustrated-quiz.yml", "exact-quiz", "reprove", "resolve-pre-send-absent"),
        ("lordchrist-quiz-series-04-poster.yml", "exact-control-plane", "reprove", "resolve-pre-send-absent"),
        ("lordchrist-quote-v6-publisher.yml", "quote-v6", "final_quality", "verify_unclaimed_pre_send_intent"),
        ("svodka-canary.yml", "canary", "reprove", "resolve-pre-send-absent"),
        ("svodka-scheduled-publisher.yml", "publish-next", "reprove", "resolve-pre-send-absent"),
    ],
)
def test_pre_send_reprove_failures_resolve_unclaimed_intents_as_confirmed_absent(
    workflow_name: str,
    job_name: str,
    gate_step_id: str,
    resolver_token: str,
) -> None:
    """Every protected pre-send workflow must resolve failed pre-send gates as confirmed_absent without always()."""
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    steps = workflow["jobs"][job_name]["steps"]

    gate_idx = next(i for i, step in enumerate(steps) if step.get("id") == gate_step_id)
    assert steps[gate_idx].get("continue-on-error") is True

    resolve_idx = next(
        i for i, step in enumerate(steps) if step.get("name") == "Resolve blocked pre-send intent as confirmed absent"
    )
    resolve_step = steps[resolve_idx]
    resolve_if = str(resolve_step.get("if", ""))
    assert "!cancelled()" in resolve_if
    assert "always()" not in resolve_if
    assert f"steps.{gate_step_id}.outcome != 'success'" in resolve_if
    assert resolver_token in resolve_step["run"]
    assert "exit 3" in resolve_step["run"]

    send_idx = next(i for i, step in enumerate(steps) if step.get("id") == "send")
    send_if = str(steps[send_idx].get("if", ""))
    assert f"steps.{gate_step_id}.outcome == 'success'" in send_if
    assert gate_idx < resolve_idx < send_idx

    if workflow_name == "milovi-telegram-feed-publisher.yml":
        assert "milovi_telegram_feed sync-index" in resolve_step["run"]

    for step in steps[send_idx + 1 :]:
        assert "always()" not in str(step.get("if", ""))


def test_lordchrist_telegram_poster_pre_send_resolution_uses_unclaimed_verifier_and_no_always_on_persist() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "lordchrist-telegram-poster.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["publish-next"]["steps"]

    gate_idx = next(i for i, s in enumerate(steps) if s.get("id") == "pre_send_quality")
    assert steps[gate_idx].get("continue-on-error") is True

    resolve_idx = next(
        i for i, s in enumerate(steps) if s.get("name") == "Resolve blocked pre-send intent as confirmed absent"
    )
    resolve_step = steps[resolve_idx]
    assert "!cancelled()" in str(resolve_step.get("if", ""))
    assert "always()" not in str(resolve_step.get("if", ""))
    assert "verify_unclaimed_pre_send_intent" in resolve_step["run"]
    assert "confirmed_absent" in resolve_step["run"]

    send_idx = next(i for i, s in enumerate(steps) if s.get("id") == "send")
    assert "steps.pre_send_quality.outcome == 'success'" in str(steps[send_idx].get("if", ""))
    assert gate_idx < resolve_idx < send_idx

    persist_step = next(s for s in steps if s.get("id") == "persist_result")
    assert "!cancelled()" in str(persist_step.get("if", ""))
    assert "always()" not in str(persist_step.get("if", ""))


@pytest.mark.parametrize(
    ("workflow_name", "job_name"),
    [
        ("lordchrist-telegram-poster.yml", "historical-rich"),
        ("lordchrist-telegram-poster.yml", "historical-archival"),
        ("lordchrist-historical-christmas-poster.yml", "historical-christmas"),
        ("lordchrist-historical-archival-successor-poster.yml", "historical-archival-successor"),
        ("lordchrist-historical-archival-successor-2-poster.yml", "historical-archival-successor-2"),
        ("lordchrist-historical-christmas-successor-poster.yml", "historical-christmas-successor"),
        ("lordchrist-historical-christmas-successor-2-poster.yml", "historical-christmas-successor-2"),
    ],
)
def test_historical_persist_result_uses_not_cancelled_instead_of_always(workflow_name: str, job_name: str) -> None:
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    steps = workflow["jobs"][job_name]["steps"]
    persist_step = next(s for s in steps if s.get("name") == "Persist exact historical Telegram result")
    cond = str(persist_step.get("if", ""))
    assert "!cancelled()" in cond
    assert "always()" not in cond


def test_svodka_new_year_publisher_resolves_blocked_pre_send_intent_and_uses_not_cancelled() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "svodka-new-year-publisher.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["control"]["steps"]

    reprove_idx = next(i for i, s in enumerate(steps) if s.get("id") == "reprove")
    recheck_idx = next(i for i, s in enumerate(steps) if s.get("id") == "recheck_media")
    assert steps[reprove_idx].get("continue-on-error") is True
    assert steps[recheck_idx].get("continue-on-error") is True
    assert "steps.reprove.outcome == 'success'" in str(steps[recheck_idx].get("if", ""))

    resolve_idx = next(
        i for i, s in enumerate(steps) if s.get("name") == "Resolve blocked pre-send intent as not dispatched"
    )
    resolve_step = steps[resolve_idx]
    resolve_if = str(resolve_step.get("if", ""))
    assert "!cancelled()" in resolve_if
    assert "always()" not in resolve_if
    assert "steps.reprove.outcome != 'success'" in resolve_if
    assert "steps.recheck_media.outcome != 'success'" in resolve_if
    assert "svodka_new_year resolve-pre-send-absent" in resolve_step["run"]

    send_idx = next(i for i, s in enumerate(steps) if s.get("id") == "send")
    send_if = str(steps[send_idx].get("if", ""))
    assert "steps.reprove.outcome == 'success'" in send_if
    assert "steps.recheck_media.outcome == 'success'" in send_if
    assert reprove_idx < recheck_idx < resolve_idx < send_idx

    archive_step = next(s for s in steps if s.get("name") == "Archive outcome and apply terminal ledger state")
    archive_if = str(archive_step.get("if", ""))
    assert "!cancelled()" in archive_if
    assert "always()" not in archive_if


@pytest.mark.parametrize(
    ("workflow_name", "job_name"),
    [
        ("lordchrist-telegram-poster.yml", "historical-rich"),
        ("lordchrist-telegram-poster.yml", "historical-archival"),
        ("lordchrist-historical-christmas-poster.yml", "historical-christmas"),
        ("lordchrist-historical-archival-successor-poster.yml", "historical-archival-successor"),
        ("lordchrist-historical-archival-successor-2-poster.yml", "historical-archival-successor-2"),
        ("lordchrist-historical-christmas-successor-poster.yml", "historical-christmas-successor"),
        ("lordchrist-historical-christmas-successor-2-poster.yml", "historical-christmas-successor-2"),
    ],
)
def test_historical_telegram_jobs_reprove_and_resolve_pre_send_absent(workflow_name: str, job_name: str) -> None:
    workflow = yaml.safe_load((WORKFLOWS / workflow_name).read_text(encoding="utf-8"))
    steps = workflow["jobs"][job_name]["steps"]

    persist_idx = next(i for i, s in enumerate(steps) if s.get("id") == "historical_persist_intent")
    reprove_idx = next(i for i, s in enumerate(steps) if s.get("id") == "historical_reprove")
    resolve_idx = next(
        i
        for i, s in enumerate(steps)
        if s.get("name") == "Resolve blocked pre-send historical intent as not dispatched"
    )
    send_idx = next(i for i, s in enumerate(steps) if s.get("id") == "historical_send")
    persist_result_idx = next(
        i for i, s in enumerate(steps) if s.get("name") == "Persist exact historical Telegram result"
    )
    assert persist_idx < reprove_idx < resolve_idx < send_idx < persist_result_idx

    assert steps[reprove_idx].get("continue-on-error") is True
    assert "telegram_github_quality_gate" in steps[reprove_idx]["run"]
    assert "intent_sha" in steps[persist_idx]["run"]
    assert "evidence_rel_dir" in steps[persist_idx]["run"]

    resolve_if = str(steps[resolve_idx].get("if", ""))
    assert "!cancelled()" in resolve_if
    assert "always()" not in resolve_if
    assert "steps.historical_reprove.outcome != 'success'" in resolve_if
    assert "resolve-pre-send-absent" in steps[resolve_idx]["run"]
    assert "push --no-force" in steps[resolve_idx]["run"]

    send_if = str(steps[send_idx].get("if", ""))
    assert "steps.historical_reprove.outcome == 'success'" in send_if

    result_if = str(steps[persist_result_idx].get("if", ""))
    assert "!cancelled()" in result_if
    assert "always()" not in result_if
    assert "steps.historical_reprove.outcome == 'success'" in result_if


def test_lordchrist_telegraph_poster_aborts_blocked_pre_send_claims_and_uses_not_cancelled() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "lordchrist-telegraph-poster.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["telegraph-publish"]["steps"]

    reprove_page = next(s for s in steps if s.get("id") == "reprove_page")
    abort_page = next(s for s in steps if s.get("name") == "Resolve blocked Telegraph pre-send claim")
    send_page = next(s for s in steps if s.get("id") == "send_page")
    reprove_tg = next(s for s in steps if s.get("id") == "reprove_telegram")
    abort_tg = next(s for s in steps if s.get("name") == "Resolve blocked Telegram pre-send claim")
    send_tg = next(s for s in steps if s.get("id") == "send_telegram")
    persist_tg = next(s for s in steps if s.get("name") == "Persist verified terminal Telegram receipt")
    upload_step = next(s for s in steps if s.get("name") == "Upload preview / receipt artifacts")

    assert reprove_page.get("continue-on-error") is True
    assert reprove_tg.get("continue-on-error") is True
    assert "!cancelled()" in str(abort_page.get("if", ""))
    assert "abort-page" in abort_page["run"]
    assert "push --no-force" in abort_page["run"]
    assert "steps.reprove_page.outcome == 'success'" in str(send_page.get("if", ""))
    assert "exit_code=" in send_page["run"]
    assert "!cancelled()" in str(abort_tg.get("if", ""))
    assert "abort-telegram" in abort_tg["run"]
    assert "push --no-force" in abort_tg["run"]
    assert "steps.reprove_telegram.outcome == 'success'" in str(send_tg.get("if", ""))
    assert "exit_code=" in send_tg["run"]
    assert "!cancelled()" in str(persist_tg.get("if", ""))
    assert "always()" not in str(persist_tg.get("if", ""))
    assert "!cancelled()" in str(upload_step.get("if", ""))
    assert "always()" not in str(upload_step.get("if", ""))


def test_lordchrist_charnock_rich_archives_outcome_with_not_cancelled() -> None:
    workflow = yaml.safe_load((WORKFLOWS / "lordchrist-telegram-poster.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["charnock-rich"]["steps"]
    send_step = next(s for s in steps if s.get("id") == "rich_send")
    archive_step = next(s for s in steps if s.get("name") == "Archive rich-article outcome before job exit")

    assert "exit_code=" in send_step["run"]
    assert "!cancelled()" in str(archive_step.get("if", ""))
    assert "always()" not in str(archive_step.get("if", ""))
    assert "steps.rich_send.outputs.exit_code != ''" in str(archive_step.get("if", ""))
