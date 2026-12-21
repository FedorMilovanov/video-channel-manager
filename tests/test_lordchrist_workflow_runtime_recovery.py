"""Regressions for provider-inert LordChrist workflow handoff failures.

These checks test workflow configuration only; they never contact Telegram.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PREFLIGHT = ROOT / ".github/workflows/lordchrist-quote-v4-preflight.yml"
QUIZ = ROOT / ".github/workflows/lordchrist-quiz-series-04-poster.yml"


def test_quote_v4_preflight_exports_digest_to_following_steps() -> None:
    workflow = PREFLIGHT.read_text(encoding="utf-8")
    step = workflow.split("      - name: Bind the exact reviewed queue digest for the read-only preflight", 1)[1].split(
        "      - name: Validate queue and strict ledger (v4)", 1
    )[0]

    assert 'digest = selection["queue_digest"]' in step
    assert 'digest == activation["queue_digest"] == schedule["queue_digest"]' in step
    assert 'with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as handle:' in step
    assert 'handle.write(f"LORDCHRIST_APPROVED_QUEUE_DIGEST={digest}\\n")' in step
    assert 'print(f"LORDCHRIST_APPROVED_QUEUE_DIGEST={digest}")' not in step


def test_quiz_series_creates_freshness_directory_before_redirecting_output() -> None:
    workflow = QUIZ.read_text(encoding="utf-8")
    step = workflow.split("      - name: Resolve the next due series quiz", 1)[1].split(
        "      - name: Nothing due in this run", 1
    )[0]

    mkdir = 'mkdir -p "$(dirname "$FRESHNESS_PATH")"'
    redirect = '> "$FRESHNESS_PATH"'
    assert mkdir in step
    assert step.index(mkdir) < step.index(redirect)
    # The freshness CLI intentionally returns 3 for not-due; the JSON result
    # must still be read so a non-eligible quiz is never dispatched.
    assert "set +e" in step
    assert 'decision.get("eligible") and decision.get("publication_id")' in step


def test_future_quiz_registration_reuses_existing_lock_and_never_exposes_provider_token() -> None:
    import yaml  # type: ignore[import-untyped]

    workflow = yaml.safe_load(QUIZ.read_text(encoding="utf-8"))
    writer = workflow["jobs"]["exact-control-plane"]
    assert writer["concurrency"]["group"] == "lordchrist-telegram-publisher"
    assert writer["concurrency"]["cancel-in-progress"] is False
    steps = writer["steps"]
    names = [step.get("name") for step in steps]
    quality = names.index("Require exact current-main CI proof before state/provider path")
    checkout = names.index("Check out isolated durable lordchrist state")
    registration = names.index("Register exact future quiz series through the existing writer")
    assert quality < checkout < registration
    assert "register-future" in steps[quality]["if"]
    assert steps[checkout]["with"]["ref"] == "state/lordchrist-telegram"
    register = steps[registration]
    assert register["if"] == "steps.gate.outputs.operation == 'register-future'"
    assert "lordchrist_quiz_preflight" in register["run"]
    assert "secrets." not in str(register)
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in str(register)
    assert "send-once" not in register["run"]
    gate = next(step for step in steps if step.get("id") == "gate")
    for required in (
        "register-future)",
        "FUTURE_SERIES_ID",
        "FUTURE_RELEASE_DIGEST",
        "SOURCE_MAIN_SHA",
        "REGISTER:@lordchrist:",
    ):
        assert required in gate["run"]


def test_future_registration_workflow_gate_accepts_only_exact_dispatch(tmp_path: Path) -> None:
    import os
    import subprocess

    import yaml

    workflow = yaml.safe_load(QUIZ.read_text(encoding="utf-8"))
    gate = next(s for s in workflow["jobs"]["exact-control-plane"]["steps"] if s.get("id") == "gate")
    digest = "sha256:" + "a" * 64
    sha = "b" * 40
    series = "lordchrist-quiz-series-05"
    env = {
        **os.environ,
        "EVENT_NAME": "workflow_dispatch",
        "INPUT_OPERATION": "register-future",
        "CONFIRM": f"REGISTER:@lordchrist:{series}:{digest}",
        "SOURCE_RUN_ID": "",
        "SOURCE_RUN_ATTEMPT": "1",
        "PUBLICATION_ID": "",
        "FUTURE_SERIES_ID": series,
        "FUTURE_RELEASE_DIGEST": digest,
        "SOURCE_MAIN_SHA": sha,
        "GITHUB_SHA": sha,
        "GITHUB_OUTPUT": str(tmp_path / "outputs"),
        "SERIES_ID": "lordchrist-quiz-series-04",
        "STATE_DIR": ".state/lordchrist",
    }

    def run(**updates: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["bash", "-e", "-c", gate["run"]], env={**env, **updates}, capture_output=True, text=True, check=False
        )

    assert run().returncode == 0
    assert "operation=register-future" in (tmp_path / "outputs").read_text()
    pid = "lordchrist-quiz-s05-test-0"
    future = {
        "INPUT_OPERATION": "publish-exact-slot",
        "PUBLICATION_ID": pid,
        "CONFIRM": f"PUBLISH-SLOT:@lordchrist:{series}:{pid}",
    }
    assert run(**future).returncode == 0
    assert "operation=publish-future" in (tmp_path / "outputs").read_text()
    assert run(**{**future, "SOURCE_MAIN_SHA": "c" * 40}).returncode != 0
    assert run(**{**future, "CONFIRM": "wrong"}).returncode != 0
    for update in (
        {"FUTURE_SERIES_ID": "lordchrist-quiz-series-04"},
        {"FUTURE_SERIES_ID": "lordchrist-quiz-series-05;echo bad"},
        {"FUTURE_RELEASE_DIGEST": "sha256:wrong"},
        {"SOURCE_MAIN_SHA": "c" * 40},
        {"CONFIRM": "REGISTER:@lordchrist:wrong"},
    ):
        assert run(**update).returncode != 0
