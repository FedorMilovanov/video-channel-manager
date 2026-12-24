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
        "INPUT_RECOVER_STALE": "false",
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
    assert "recover_stale_predecessors=false" in (tmp_path / "outputs").read_text()
    # The stale-predecessor opt-in is valid only for the exact manual future
    # publish-exact-slot; schedule events and other operations must refuse it.
    assert run(**{**future, "INPUT_RECOVER_STALE": "true"}).returncode == 0
    assert "recover_stale_predecessors=true" in (tmp_path / "outputs").read_text()
    assert run(**{**future, "INPUT_RECOVER_STALE": "true", "EVENT_NAME": "schedule"}).returncode != 0
    assert run(INPUT_RECOVER_STALE="true").returncode != 0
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


def test_quiz_workflow_scheduled_active_series_gate_routes_due_future_slot(tmp_path: Path) -> None:
    import json
    import os
    import subprocess
    import sys

    import yaml

    from video_channel_manager import lordchrist_quiz as quiz
    from video_channel_manager.telegram_multichannel_state import initialize_ledger

    workflow = yaml.safe_load(QUIZ.read_text(encoding="utf-8"))
    gate = next(s for s in workflow["jobs"]["exact-control-plane"]["steps"] if s.get("id") == "gate")
    runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    state_dir = tmp_path / "state"
    ledger_dir = state_dir / "content/telegram/lordchrist/quiz"
    ledger_dir.mkdir(parents=True)
    ledger_path = ledger_dir / "lordchrist-quiz-series-05-ledger.json"

    out_file = tmp_path / "outputs"
    freshness_file = tmp_path / "freshness.json"
    env = {
        **os.environ,
        "EVENT_NAME": "schedule",
        "INPUT_OPERATION": "validate",
        "CONFIRM": "",
        "SOURCE_RUN_ID": "",
        "SOURCE_RUN_ATTEMPT": "1",
        "PUBLICATION_ID": "",
        "FUTURE_SERIES_ID": "",
        "FUTURE_RELEASE_DIGEST": "",
        "SOURCE_MAIN_SHA": "",
        "GITHUB_SHA": "b" * 40,
        "INPUT_RECOVER_STALE": "false",
        "GITHUB_OUTPUT": str(out_file),
        "FRESHNESS_PATH": str(freshness_file),
        "MAX_PUBLICATION_LAG_MINUTES": "360",
        "SERIES_ID": "lordchrist-quiz-series-04",
        "STATE_DIR": str(state_dir),
        "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
    }

    # A schedule event can never opt into stale-predecessor recovery: the gate
    # refuses the flag before any freshness or provider work.
    res_recover = subprocess.run(
        ["bash", "-e", "-c", gate["run"]],
        env={**env, "INPUT_RECOVER_STALE": "true"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_recover.returncode != 0
    assert "exact manual publish-exact-slot opt-in" in res_recover.stderr

    # 1. Missing future ledger fails closed to noop-scheduled without calling Telegram.
    out_file.write_text("", encoding="utf-8")
    res_missing = subprocess.run(
        ["bash", "-e", "-c", gate["run"]], env=env, capture_output=True, text=True, check=False
    )
    assert res_missing.returncode == 0, res_missing.stderr
    assert "operation=noop-scheduled" in out_file.read_text(encoding="utf-8")

    # 2. Registered future ledger with non-due slot routes to noop-scheduled.
    # The freshness CLI reads the wall clock, so stub the not-due decision to
    # keep this gate test independent of whether slot 1's live window is open.
    ledger_path.write_text(initialize_ledger(runtime).model_dump_json(indent=2), encoding="utf-8")
    not_due_dir = tmp_path / "stub_not_due_bin"
    not_due_dir.mkdir()
    not_due_py = not_due_dir / "python"
    not_due_py.write_text(
        f"""#!{sys.executable}
import json, sys
if len(sys.argv) >= 3 and sys.argv[1] == "-m" and sys.argv[2] == "video_channel_manager.telegram_publication_freshness":
    print(json.dumps({{"eligible": False, "reason": "publication_not_due", "publication_id": None,
                      "scheduled_at_utc": None, "deadline_utc": None}}))
    sys.exit(3)
import os
os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])
""",
        encoding="utf-8",
    )
    not_due_py.chmod(0o755)
    out_file.write_text("", encoding="utf-8")
    res_not_due = subprocess.run(
        ["bash", "-e", "-c", gate["run"]],
        env={**env, "PATH": f"{not_due_dir}:{env['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_not_due.returncode == 0, res_not_due.stderr
    assert "operation=noop-scheduled" in out_file.read_text(encoding="utf-8")

    # 3. Eligible due slot routes strictly into publish-future with exact Series 05 bindings.
    stub_dir = tmp_path / "stub_bin"
    stub_dir.mkdir()
    real_python = sys.executable
    stub_py = stub_dir / "python"
    stub_py.write_text(
        f"""#!{real_python}
import json, sys
if len(sys.argv) >= 3 and sys.argv[1] == "-m" and sys.argv[2] == "video_channel_manager.telegram_publication_freshness":
    print(json.dumps({{"eligible": True, "publication_id": "lordchrist-quiz-s05-matthew1-missing-kings"}}))
    sys.exit(0)
import os
os.execv({real_python!r}, [{real_python!r}, *sys.argv[1:]])
""",
        encoding="utf-8",
    )
    stub_py.chmod(0o755)
    out_file.write_text("", encoding="utf-8")
    res_due = subprocess.run(
        ["bash", "-e", "-c", gate["run"]],
        env={**env, "PATH": f"{stub_dir}:{env['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_due.returncode == 0, res_due.stderr
    outputs = out_file.read_text(encoding="utf-8")
    # The scheduled gate binds the exact active-series digest (the regime v2
    # successor), while runtime above stays the sealed v1 release.
    activation = json.loads(
        (Path(__file__).resolve().parents[1] / "content/telegram/lordchrist/quiz/active-series.json").read_text(
            encoding="utf-8"
        )
    )
    assert (
        activation["release_digest"]
        == quiz.load_quiz_release(quiz.series_v2_runtime_path("lordchrist-quiz-series-05")).digest
    )
    assert activation["release_digest"] != runtime.digest
    assert "operation=publish-future" in outputs
    assert "dispatch_mode=scheduled" in outputs
    assert "future_series_id=lordchrist-quiz-series-05" in outputs
    assert f"future_release_digest={activation['release_digest']}" in outputs
    assert "publication_id=lordchrist-quiz-s05-matthew1-missing-kings" in outputs
    assert (
        "confirm=PUBLISH-SLOT:@lordchrist:lordchrist-quiz-series-05:lordchrist-quiz-s05-matthew1-missing-kings"
        in outputs
    )
    # 4. An expired strict-next slot routes to the provider-free stale-skip
    # writer instead of a silent noop that would wedge every later slot.
    stale_dir = tmp_path / "stub_stale_bin"
    stale_dir.mkdir()
    stale_py = stale_dir / "python"
    stale_py.write_text(
        f"""#!{real_python}
import json, sys
if len(sys.argv) >= 3 and sys.argv[1] == "-m" and sys.argv[2] == "video_channel_manager.telegram_publication_freshness":
    print(json.dumps({{"eligible": False, "reason": "publication_too_stale",
                      "publication_id": "lordchrist-quiz-s05-matthew1-missing-kings",
                      "scheduled_at_utc": None, "deadline_utc": None}}))
    sys.exit(3)
import os
os.execv({real_python!r}, [{real_python!r}, *sys.argv[1:]])
""",
        encoding="utf-8",
    )
    stale_py.chmod(0o755)
    # The durable ledger must be the active v2 release for the skip lane's
    # digest binding (the sealed v1 fixture above serves the publish-future
    # routing case only).
    runtime_v2 = quiz.load_quiz_release(quiz.series_v2_runtime_path("lordchrist-quiz-series-05"))
    ledger_path.write_text(initialize_ledger(runtime_v2).model_dump_json(indent=2), encoding="utf-8")
    out_file.write_text("", encoding="utf-8")
    res_stale = subprocess.run(
        ["bash", "-e", "-c", gate["run"]],
        env={**env, "PATH": f"{stale_dir}:{env['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_stale.returncode == 0, res_stale.stderr
    stale_outputs = out_file.read_text(encoding="utf-8")
    assert "operation=skip-stale" in stale_outputs
    assert "operation=publish-future" not in stale_outputs
    assert "future_series_id=lordchrist-quiz-series-05" in stale_outputs
    assert f"future_release_digest={activation['release_digest']}" in stale_outputs
    assert "publication_id=lordchrist" not in stale_outputs  # exact-slot id stays empty
    assert "publication_id=\n" in stale_outputs

    wf_text = QUIZ.read_text(encoding="utf-8")
    assert "github.event.schedule" in workflow.get("run-name", "")
    assert "timezone: Europe/Moscow" not in wf_text
    for expected_cron in (
        "17 3 * * *",
        "17 5 * * *",
        "43 6 * * *",
        "23 8 * * *",
        "11 10 * * *",
        "5 12 * * *",
        "35 12 * * *",
        "15 13 * * *",
        "45 14 * * *",
    ):
        assert f'cron: "{expected_cron}"' in wf_text


def test_quiz_workflow_skip_stale_operation_is_exact_locked_and_provider_free(tmp_path: Path) -> None:
    import json
    import os
    import subprocess
    import sys

    import yaml

    from video_channel_manager import lordchrist_quiz as quiz
    from video_channel_manager.telegram_multichannel_state import initialize_ledger

    workflow = yaml.safe_load(QUIZ.read_text(encoding="utf-8"))
    gate = next(s for s in workflow["jobs"]["exact-control-plane"]["steps"] if s.get("id") == "gate")
    steps = workflow["jobs"]["exact-control-plane"]["steps"]
    names = [s.get("name") for s in steps]

    # The new state mutation is covered by exact-current-main CI proof and the
    # shared writer lock; it never touches provider secrets.
    quality = steps[names.index("Require exact current-main CI proof before state/provider path")]
    assert "skip-stale" in quality["if"]
    assert workflow["jobs"]["exact-control-plane"]["concurrency"]["group"] == "lordchrist-telegram-publisher"
    read_only = steps[names.index("Check out durable quiz state read-only for release selection")]
    assert "skip-stale" in str(read_only["if"])
    skip_step = steps[names.index("Skip expired future quiz slot in durable ledger")]
    assert skip_step["if"] == "steps.gate.outputs.operation == 'skip-stale'"
    assert "skip-expired" in skip_step["run"]
    assert "review_missed_slot" in skip_step["run"]
    assert "secrets." not in str(skip_step)
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in str(skip_step)
    on_block = workflow.get("on", workflow.get(True))
    assert "skip-stale" in on_block["workflow_dispatch"]["inputs"]["operation"]["options"]

    # Manual dispatch requires the exact active series, its digest, the current
    # main SHA and the exact confirmation; scheduled stale routing is covered
    # by the gate test above.
    out_file = tmp_path / "outputs"
    state_dir = tmp_path / "state"
    (state_dir / "content/telegram/lordchrist/quiz").mkdir(parents=True)
    activation = json.loads(
        (Path(__file__).resolve().parents[1] / "content/telegram/lordchrist/quiz/active-series.json").read_text(
            encoding="utf-8"
        )
    )
    sha = "b" * 40
    env = {
        **os.environ,
        "EVENT_NAME": "workflow_dispatch",
        "INPUT_OPERATION": "skip-stale",
        "CONFIRM": f"SKIP-STALE:@lordchrist:{activation['series_id']}",
        "SOURCE_RUN_ID": "",
        "SOURCE_RUN_ATTEMPT": "1",
        "PUBLICATION_ID": "",
        "FUTURE_SERIES_ID": activation["series_id"],
        "FUTURE_RELEASE_DIGEST": activation["release_digest"],
        "SOURCE_MAIN_SHA": sha,
        "GITHUB_SHA": sha,
        "INPUT_RECOVER_STALE": "false",
        "GITHUB_OUTPUT": str(out_file),
        "FRESHNESS_PATH": str(tmp_path / "freshness.json"),
        "MAX_PUBLICATION_LAG_MINUTES": "360",
        "SERIES_ID": "lordchrist-quiz-series-04",
        "STATE_DIR": str(state_dir),
        "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
    }

    # The durable ledger of the active v2 release is the exact lane skip-stale
    # may touch; a v1-fixture digest must not satisfy the v2 binding.
    runtime_v2 = quiz.load_quiz_release(quiz.series_v2_runtime_path(activation["series_id"]))
    ledger_path = state_dir / "content/telegram/lordchrist/quiz" / f"{activation['series_id']}-ledger.json"
    ledger_path.write_text(initialize_ledger(runtime_v2).model_dump_json(indent=2), encoding="utf-8")

    def run(**updates: str) -> subprocess.CompletedProcess[str]:
        out_file.write_text("", encoding="utf-8")
        return subprocess.run(
            ["bash", "-e", "-c", gate["run"]], env={**env, **updates}, capture_output=True, text=True, check=False
        )

    res_ok = run()
    assert res_ok.returncode == 0, res_ok.stderr
    ok_outputs = out_file.read_text(encoding="utf-8")
    assert "operation=skip-stale" in ok_outputs
    assert f"future_release_digest={activation['release_digest']}" in ok_outputs
    assert "ledger_relative_path=content/telegram/lordchrist/quiz/lordchrist-quiz-series-05-ledger.json" in ok_outputs

    assert run(FUTURE_RELEASE_DIGEST="sha256:" + "0" * 64).returncode != 0
    assert run(CONFIRM="SKIP-STALE:@lordchrist:wrong").returncode != 0
    assert run(SOURCE_MAIN_SHA="c" * 40).returncode != 0
    assert run(FUTURE_SERIES_ID="lordchrist-quiz-series-04").returncode != 0
