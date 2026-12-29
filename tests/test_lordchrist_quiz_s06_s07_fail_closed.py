from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager import telegram_editorial_hold as hold
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import (
    EditorialExecutionHold,
    QuizRolloutExecution,
    require_execution_not_held,
    require_quiz_target_not_held,
)
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    GenericPublicationLedger,
    initialize_ledger,
    prepare_next,
    save_ledger,
    skip_expired_pending,
)
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof, send_poll_once
from video_channel_manager.telegram_publication_freshness import (
    scheduled_writer_admission,
    skip_expired_pending_by_freshness,
)
from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
QUIZ_DIR = ROOT / "content/telegram/lordchrist/quiz"
SERIES_IDS = ("lordchrist-quiz-series-06", "lordchrist-quiz-series-07")
STATE_BRANCH = "state/lordchrist-telegram"


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=20, check=True)
    return result.stdout.strip()


def _commit_state(state: Path, message: str) -> None:
    _git(state, "add", "-A")
    if not _git(state, "status", "--porcelain=v1"):
        return
    _git(state, "commit", "--no-gpg-sign", "-m", message)
    _git(state, "push", "origin", f"HEAD:refs/heads/{STATE_BRANCH}")


def _write_quiz_ledger(root: Path, series_id: str, *, terminal: bool) -> None:
    if series_id == "lordchrist-quiz-city-of-palms":
        release = quiz.load_quiz_release(quiz.runtime_path(series_id))
    else:
        release = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    ledger = GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries={
            item.publication_id: GenericLedgerEntry(
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
                state="skipped" if terminal else "pending",
                provider_effect="impossible",
            )
            for item in release.items
        },
    )
    path = root / quiz.series_ledger_relative_path(series_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    save_ledger(path, ledger)


def _pending_ledger(release: GenericReleaseQueue) -> GenericPublicationLedger:
    return GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries={
            item.publication_id: GenericLedgerEntry(
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
            )
            for item in release.items
        },
    )


@pytest.fixture
def sequential_rollout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    quiz_dir = tmp_path / "quiz"
    shutil.copytree(QUIZ_DIR, quiz_dir)
    monkeypatch.setattr(quiz, "QUIZ_DIR", quiz_dir)
    # Series 04 has a separate durable cutover selector. The fixture uses its
    # committed v1 bundle and does not inspect or mutate protected state.
    monkeypatch.setattr(
        quiz,
        "select_series04_runtime",
        lambda _root: quiz.series_runtime_path("lordchrist-quiz-series-04"),
    )
    state = tmp_path / "state"
    state.mkdir()
    _write_quiz_ledger(state, "lordchrist-quiz-city-of-palms", terminal=True)
    for number in range(1, 6):
        _write_quiz_ledger(state, f"lordchrist-quiz-series-{number:02d}", terminal=True)

    origin = tmp_path / "protected-origin.git"
    origin.mkdir()
    _git(origin, "init", "--bare")
    _git(state, "init")
    _git(state, "config", "user.name", "Offline fixture")
    _git(state, "config", "user.email", "fixture@example.invalid")
    _git(state, "checkout", "-b", STATE_BRANCH)
    _git(state, "add", ".")
    _git(state, "commit", "--no-gpg-sign", "-m", "protected quiz history")
    _git(state, "remote", "add", "origin", str(origin))
    _git(state, "push", "origin", STATE_BRANCH)

    from video_channel_manager import telegram_multichannel_cli as cli

    monkeypatch.setattr(cli, "_require_state_origin", lambda _root: None)

    def remote_head(root: Path, branch: str) -> str:
        fields = _git(root, "ls-remote", "--exit-code", "origin", f"refs/heads/{branch}").split()
        return fields[0]

    monkeypatch.setattr(cli, "_remote_state_head", remote_head)
    return state, quiz_dir


def _activate_quiz(quiz_dir: Path, series_id: str) -> GenericReleaseQueue:
    runtime = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    (quiz_dir / "active-series.json").write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-quiz-activation",
                "schema_version": 1,
                "series_id": series_id,
                "release_digest": runtime.digest,
                "automatic_execution": True,
            }
        ),
        encoding="utf-8",
    )
    return runtime


def _execution(series_id: str, quiz_dir: Path, state: Path) -> QuizRolloutExecution:
    runtime = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    return QuizRolloutExecution(
        series_id=series_id,
        release_digest=runtime.digest,
        activation_path=quiz_dir / "active-series.json",
        state_checkout=state,
    )


def _target(release: GenericReleaseQueue, now: datetime) -> GenericTargetProof:
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    return GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        chat_id=binding.chat_id,
        chat_username=binding.chat_username,
        chat_title=profile.channel_title,
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )


@pytest.mark.parametrize("series_id", SERIES_IDS)
def test_bare_s06_s07_execution_and_payload_guards_fail_closed(series_id: str) -> None:
    release = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    assert quiz.validate_series(series_id, require_release_authorized=True)["release_authorized"] is True
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(release)
    with pytest.raises(EditorialExecutionHold):
        initialize_ledger(release)
    with pytest.raises(EditorialExecutionHold):
        quiz.validate_series(series_id, require_execution_authorized=True)
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=release.channel_username,
            chat_id=release.chat_id,
            poll_type="quiz",
            payload=release.items[0].payload,
        )


@pytest.mark.parametrize("series_id", SERIES_IDS)
def test_bare_state_admission_prepare_and_direct_transport_fail_closed(
    series_id: str, sequential_rollout: tuple[Path, Path]
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, series_id)
    if series_id.endswith("07"):
        _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=True)
    ledger = _pending_ledger(runtime)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    now = runtime.items[0].scheduled_at
    target = _target(runtime, now)

    with pytest.raises(EditorialExecutionHold):
        scheduled_writer_admission(runtime, ledger, now=now, quiz_execution=None)
    with pytest.raises(EditorialExecutionHold):
        skip_expired_pending(runtime, ledger, now=now)
    with pytest.raises(EditorialExecutionHold):
        skip_expired_pending_by_freshness(runtime, ledger, now=now)
    with pytest.raises(EditorialExecutionHold):
        prepare_next(
            profile,
            runtime,
            ledger,
            run_id="1",
            run_attempt="1",
            github_sha="a" * 40,
            github_workflow_sha="b" * 40,
            mode="manual",
            target=target,
            expected_publication_id=runtime.items[0].publication_id,
            now=now,
        )

    calls: list[httpx.Request] = []

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(unexpected_http)) as client:
        with pytest.raises(EditorialExecutionHold):
            send_poll_once(
                profile,
                target,
                runtime.items[0].payload,
                token="test-only",
                client=client,
                now=now,
            )
    assert calls == []


def test_fake_state_directory_cannot_authorize_direct_transport(
    sequential_rollout: tuple[Path, Path], tmp_path: Path
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    fake_state = tmp_path / "forged-state-without-git"
    shutil.copytree(state, fake_state, ignore=shutil.ignore_patterns(".git"))
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, fake_state)
    now = runtime.items[0].scheduled_at
    target = _target(runtime, now)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    calls: list[httpx.Request] = []

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(unexpected_http)) as client:
        with pytest.raises(EditorialExecutionHold, match="protected state"):
            send_poll_once(
                profile,
                target,
                runtime.items[0].payload,
                token="test-only",
                client=client,
                now=now,
                quiz_execution=execution,
            )
    assert calls == []


def test_valid_context_allows_sequential_ledger_admission_and_prepare(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    execution.require(runtime)
    ledger = initialize_ledger(runtime, quiz_execution=execution)
    assert len(ledger.entries) == len(runtime.items)
    require_quiz_target_not_held(
        channel_username=runtime.channel_username,
        chat_id=runtime.chat_id,
        poll_type="quiz",
        payload=runtime.items[0].payload,
        quiz_execution=execution,
    )
    now = runtime.items[0].scheduled_at
    requires_writer, _decision = scheduled_writer_admission(runtime, ledger, now=now, quiz_execution=execution)
    assert requires_writer is True
    profile = load_channel_profile(quiz.PROFILE_PATH)
    prepared = prepare_next(
        profile,
        runtime,
        ledger,
        run_id="1",
        run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=_target(runtime, now),
        expected_publication_id=runtime.items[0].publication_id,
        now=now,
        quiz_execution=execution,
    )
    assert prepared.envelope is not None
    assert prepared.envelope.publication_id == runtime.items[0].publication_id


def test_all_predecessors_must_be_terminal_even_when_immediate_s06_is_terminal(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-07")
    _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=True)
    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=False)
    _commit_state(state, "fixture S06 terminal with S05 pending")
    execution = _execution("lordchrist-quiz-series-07", quiz_dir, state)
    with pytest.raises(EditorialExecutionHold, match="predecessor chain is not terminal"):
        execution.require(runtime)
    with pytest.raises(EditorialExecutionHold):
        initialize_ledger(runtime, quiz_execution=execution)

    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=True)
    _commit_state(state, "fixture S05 terminal")
    execution.require(runtime)


def test_context_cannot_authorize_another_series_or_bare_payload(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    other = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(other, quiz_execution=execution)
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=other.channel_username,
            chat_id=other.chat_id,
            poll_type="quiz",
            payload=other.items[0].payload,
            quiz_execution=execution,
        )
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
        )


def test_state_pointer_is_accepted_only_with_exact_activation(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    pointer = state / quiz.STATE_LEDGER_PREFIX / "active-series.json"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    pointer.write_bytes((quiz_dir / "active-series.json").read_bytes())
    _commit_state(state, "fixture writer-prepared activation")
    execution = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-06",
        release_digest=runtime.digest,
        activation_path=pointer,
        state_checkout=state,
    )
    execution.require(runtime)
    pointer.write_text("not json", encoding="utf-8")
    _commit_state(state, "fixture invalid activation")
    with pytest.raises(EditorialExecutionHold, match="activation is unavailable or invalid"):
        execution.require(runtime)


def test_context_rejects_mismatched_release_activation_and_committed_bundle(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    wrong_digest = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-06",
        release_digest="sha256:" + "0" * 64,
        activation_path=quiz_dir / "active-series.json",
        state_checkout=state,
    )
    with pytest.raises(EditorialExecutionHold, match="exact authorized release"):
        wrong_digest.require(runtime)

    wrong_path = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-06",
        release_digest=runtime.digest,
        activation_path=quiz_dir.parent / "not-canonical.json",
        state_checkout=state,
    )
    with pytest.raises(EditorialExecutionHold, match="canonical activation"):
        wrong_path.require(runtime)

    activation = quiz_dir / "active-series.json"
    activation.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-quiz-activation",
                "schema_version": 1,
                "series_id": "lordchrist-quiz-series-05",
                "release_digest": runtime.digest,
                "automatic_execution": True,
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EditorialExecutionHold, match="not the exact active series"):
        execution.require(runtime)
    _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")

    monkeypatch.setattr(quiz, "validate_series", lambda *args, **kwargs: {})
    monkeypatch.setattr(
        quiz,
        "_load_series_bundle",
        lambda _series_id: (None, runtime.model_copy(update={"release_id": "lordchrist-quiz-series-06-v2"})),
    )
    with pytest.raises(EditorialExecutionHold, match="sequentially activated"):
        execution.require(runtime)


def test_payload_context_rejects_nonsequential_context_and_missing_committed_release(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    other = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    wrong_context = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-05",
        release_digest=other.digest,
        activation_path=quiz_dir / "active-series.json",
        state_checkout=state,
    )
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=other.channel_username,
            chat_id=other.chat_id,
            poll_type="quiz",
            payload=other.items[0].payload,
            quiz_execution=wrong_context,
        )

    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    monkeypatch.setattr(hold, "_load_authorized_rollout_release", lambda _series_id: None)
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
            quiz_execution=execution,
        )


def test_payload_context_rejects_wrong_channel_and_chat(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    for channel, chat_id in (("other-channel", runtime.chat_id), (runtime.channel_username, -1)):
        with pytest.raises(EditorialExecutionHold):
            require_quiz_target_not_held(
                channel_username=channel,
                chat_id=chat_id,
                poll_type="quiz",
                payload=runtime.items[0].payload,
                quiz_execution=execution,
            )


def test_bare_payload_cannot_use_sequential_v2_digest_entry(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    monkeypatch.setattr(
        hold,
        "AUTHORIZED_FUTURE_V2_DIGESTS",
        {"lordchrist-quiz-series-06": "sha256:" + "0" * 64},
    )
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
        )


def test_read_only_selection_and_state_init_thread_explicit_context(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    ledger_path = state / quiz.series_ledger_relative_path("lordchrist-quiz-series-06")
    _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=False)
    _commit_state(state, "fixture pending S06 ledger")
    assert quiz.select_future_series_runtime("lordchrist-quiz-series-06", state) == quiz.series_runtime_path(
        "lordchrist-quiz-series-06"
    )

    ledger_path.unlink()
    _commit_state(state, "fixture remove S06 ledger")
    assert quiz.series_state_init("lordchrist-quiz-series-06", state, quiz_execution=execution) == ledger_path
    assert ledger_path.is_file()
    _commit_state(state, "fixture initialize S06 ledger")
    validated = quiz.validate_series(
        "lordchrist-quiz-series-06",
        require_execution_authorized=True,
        quiz_execution=execution,
    )
    assert validated["release_authorized"] is True
    assert runtime.release_id == "lordchrist-quiz-series-06-v1"


def test_workflow_supplies_sequential_context_only_at_existing_boundaries() -> None:
    workflow = (ROOT / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    assert "admission_context=()" in workflow
    assert "--quiz-state-checkout .state/lordchrist" in workflow
    assert '--quiz-activation-path "$activation_path"' in workflow
    assert "Admission is read-only" in workflow
    assert "The receiver performs the sequential execution check" in workflow


def test_registration_threads_exact_sequential_context_without_writing_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import lordchrist_quiz_preflight as pre
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.lordchrist_quiz_preflight import QuizRegistrationPreview

    runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-06"))
    main = "a" * 40
    base = "b" * 40
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)

    def fake_git(root: Path, *args: str) -> str:
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return str(tmp_path)
        if args[0] == "status":
            return ""
        if args[:2] == ("rev-parse", "HEAD"):
            return main
        raise AssertionError(f"unexpected git call: {args}")

    monkeypatch.setattr(cli, "_state_git", fake_git)
    monkeypatch.setattr(cli, "_remote_state_head", lambda _root, _branch: main)
    monkeypatch.setattr(pre, "require_tracked_future_source", lambda *args: None)
    monkeypatch.setattr(pre, "verify_quiz_state_checkout", lambda *args: base)
    monkeypatch.setattr(pre, "_require_pristine_future_registration", lambda *args: None)
    preview = QuizRegistrationPreview(
        series_id="lordchrist-quiz-series-06",
        release_digest=runtime.digest,
        source_main_sha=main,
        first_scheduled_at=runtime.items[0].scheduled_at,
    )
    monkeypatch.setattr(pre, "preview_future_quiz_registration", lambda **kwargs: preview)
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, runtime))
    captured: dict[str, object] = {}

    class StopRegistration(Exception):
        pass

    def fake_initialize(release: GenericReleaseQueue, *, quiz_execution: QuizRolloutExecution | None = None):
        captured["release"] = release
        captured["execution"] = quiz_execution
        raise StopRegistration

    monkeypatch.setattr(pre, "initialize_ledger", fake_initialize)
    with pytest.raises(StopRegistration):
        pre.register_future_quiz_protected(
            series_id="lordchrist-quiz-series-06",
            release_digest=runtime.digest,
            source_main_sha=main,
            activation_path=quiz.QUIZ_DIR / "active-series.json",
            state_checkout=tmp_path / "state",
            now=datetime(2027, 1, 9, 12, tzinfo=UTC),
        )

    assert captured["release"] is runtime
    execution = captured["execution"]
    assert isinstance(execution, QuizRolloutExecution)
    assert execution.series_id == "lordchrist-quiz-series-06"
    assert execution.release_digest == runtime.digest
    assert execution.activation_path == quiz.QUIZ_DIR / "active-series.json"
    assert execution.state_checkout == tmp_path / "state"


def test_cli_stale_skip_threads_explicit_context(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_multichannel_cli as cli

    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    release_path = tmp_path / "release.json"
    release_path.write_text(runtime.model_dump_json(indent=2) + "\n", encoding="utf-8")
    ledger_path = tmp_path / "ledger.json"
    save_ledger(ledger_path, _pending_ledger(runtime))
    captured: dict[str, object] = {}

    def fake_skip(
        release: GenericReleaseQueue,
        ledger: GenericPublicationLedger,
        *,
        max_lag_minutes: int,
        quiz_execution: QuizRolloutExecution | None = None,
    ) -> tuple[str, ...]:
        captured["release"] = release
        captured["ledger"] = ledger
        captured["max_lag_minutes"] = max_lag_minutes
        captured["execution"] = quiz_execution
        return ()

    monkeypatch.setattr(cli, "skip_expired_pending_by_freshness", fake_skip)
    monkeypatch.setenv("MAX_PUBLICATION_LAG_MINUTES", "360")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "skip-expired",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--quiz-state-checkout",
            str(state),
            "--quiz-activation-path",
            str(quiz_dir / "active-series.json"),
        ],
    )
    assert cli.main() == 0
    assert captured["release"] == runtime
    assert captured["max_lag_minutes"] == 360
    execution = captured["execution"]
    assert isinstance(execution, QuizRolloutExecution)
    assert execution.series_id == "lordchrist-quiz-series-06"
    assert execution.release_digest == runtime.digest


def _prepare_s06_offline_intent(
    sequential_rollout: tuple[Path, Path],
) -> tuple[Path, Path, GenericReleaseQueue, QuizRolloutExecution, Path, object, object, object]:
    """Build a real protected intent in the isolated offline Git fixture."""
    from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths

    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    now = runtime.items[0].scheduled_at
    target = _target(runtime, now)
    ledger = _pending_ledger(runtime)
    prepared = prepare_next(
        profile,
        runtime,
        ledger,
        run_id="12345",
        run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=target,
        expected_publication_id=runtime.items[0].publication_id,
        now=now,
        quiz_execution=execution,
    )
    assert prepared.envelope is not None
    envelope = prepared.envelope
    ledger_path = state / quiz.series_ledger_relative_path("lordchrist-quiz-series-06")
    save_ledger(ledger_path, ledger)
    _ledger_rel, evidence_rel = dispatch_state_paths(
        profile.project_key,
        profile.state_branch,
        runtime.release_id,
        envelope.publication_id,
        envelope.workflow_run_id,
        envelope.workflow_run_attempt,
    )
    dispatch_path = state / evidence_rel / "dispatch.json"
    dispatch_path.parent.mkdir(parents=True, exist_ok=True)
    dispatch_path.write_text(envelope.model_dump_json(indent=2) + "\n", encoding="utf-8")
    _git(state, "add", "-A")
    _git(state, "commit", "--no-gpg-sign", "-m", "offline S06 intent")
    _git(state, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    return state, quiz_dir, runtime, execution, ledger_path, envelope, target, profile


def test_sequential_persisted_send_allows_local_cache_and_blocks_replay(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager import telegram_multichannel_transport as transport

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, _target, profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.setattr(cli, "_token", lambda _profile: "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    requests: list[httpx.Request] = []

    def provider_error(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500, request=request)

    client = httpx.Client(transport=httpx.MockTransport(provider_error))
    real_send = transport.send_poll_once

    def mock_send(*args: object, **kwargs: object) -> object:
        return real_send(*args, client=client, **kwargs)

    monkeypatch.setattr(cli, "send_poll_once", mock_send)
    real_exact = cli._send_exact_payload

    def exact_at_envelope_time(*args: object, **kwargs: object) -> object:
        return real_exact(*args, now=envelope.target.checked_at_utc, **kwargs)

    monkeypatch.setattr(cli, "_send_exact_payload", exact_at_envelope_time)
    try:
        outcome = cli._send_persisted_once(
            profile, runtime, ledger_path, envelope, tmp_path / "outcome.json", quiz_execution=execution
        )
    finally:
        client.close()
    assert outcome.provider_effect == "may_exist"
    assert len(requests) == 1, outcome.error
    local_claim, local_result = cli._local_dispatch_paths(ledger_path, envelope)
    assert local_claim.is_file() and local_result.is_file()

    # The canonical local result is recovery evidence, never a new send grant.
    with pytest.raises(ValueError, match=r"outcome already exists|intent already claimed"):
        cli._send_persisted_once(
            profile, runtime, ledger_path, envelope, tmp_path / "second-outcome.json", quiz_execution=execution
        )
    assert len(requests) == 1


def test_sequential_state_witness_rejects_unrelated_untracked_file(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_multichannel_cli as cli

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, _target, profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    (Path(execution.state_checkout) / "unrelated-untracked.txt").write_text(
        "not protected evidence\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli, "_send_exact_payload", lambda *args, **kwargs: pytest.fail("provider must not be reached"))
    with pytest.raises(EditorialExecutionHold, match="protected state"):
        cli._send_persisted_once(
            profile, runtime, ledger_path, envelope, tmp_path / "outcome.json", quiz_execution=execution
        )


def test_sequential_direct_transport_requires_persisted_envelope(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _execution("lordchrist-quiz-series-06", quiz_dir, state)
    now = runtime.items[0].scheduled_at
    target = _target(runtime, now)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    calls: list[httpx.Request] = []

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(unexpected_http)) as client:
        with pytest.raises(EditorialExecutionHold, match="persisted dispatch envelope"):
            send_poll_once(
                profile,
                target,
                runtime.items[0].payload,
                token="test-only",
                client=client,
                now=now,
                quiz_execution=execution,
            )
    assert calls == []


def test_sequential_claimed_direct_transport_cannot_replay_without_admission(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.telegram_multichannel_state import load_ledger

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, target, profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.setattr(cli, "_token", lambda _profile: "offline-test-token")
    cli._consume_protected_generic_intent(profile, runtime, ledger_path, load_ledger(ledger_path, runtime), envelope)
    local_claim, local_result = cli._local_dispatch_paths(ledger_path, envelope)
    local_claim.parent.mkdir(parents=True, exist_ok=True)
    local_claim.write_text(envelope.model_dump_json() + "\n", encoding="utf-8")
    calls: list[httpx.Request] = []

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, request=request)

    with httpx.Client(transport=httpx.MockTransport(unexpected_http)) as client:
        for _attempt in range(2):
            with pytest.raises(EditorialExecutionHold, match="single-use dispatch admission"):
                send_poll_once(
                    profile,
                    target,
                    runtime.items[0].payload,
                    token="test-only",
                    client=client,
                    now=target.checked_at_utc,
                    quiz_execution=execution,
                    dispatch_envelope=envelope,
                )
    with pytest.raises(EditorialExecutionHold, match="requires its exact execution context"):
        send_poll_once(
            profile,
            target,
            runtime.items[0].payload,
            token="test-only",
            client=client,
            now=target.checked_at_utc,
            dispatch_envelope=envelope,
        )
    assert calls == []
    assert not local_result.exists()


def test_sequential_claimed_direct_transport_cannot_mint_replay_admission(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_dispatch_claim as claims
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager import telegram_multichannel_transport as transport
    from video_channel_manager.telegram_multichannel_state import load_ledger

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, target, profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.setattr(cli, "_token", lambda _profile: "offline-test-token")
    cli._consume_protected_generic_intent(profile, runtime, ledger_path, load_ledger(ledger_path, runtime), envelope)
    local_claim, local_result = cli._local_dispatch_paths(ledger_path, envelope)
    local_claim.parent.mkdir(parents=True, exist_ok=True)
    local_claim.write_text(envelope.model_dump_json() + "\n", encoding="utf-8")

    # This is a read-only witness of an already existing claim, not a new
    # claim-creation transaction.  It must never be sufficient to mint a send.
    claim_commit = execution.require_dispatch(envelope=envelope, payload=runtime.items[0].payload, target=target)
    calls: list[httpx.Request] = []

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500, request=request)

    def send_with_admission(client: httpx.Client, admission: str) -> None:
        send_poll_once(
            profile,
            target,
            runtime.items[0].payload,
            token="test-only",
            client=client,
            now=target.checked_at_utc,
            quiz_execution=execution,
            dispatch_envelope=envelope,
            dispatch_admission=admission,
        )

    def attempt_public_replay(client: httpx.Client) -> None:
        admission = transport.issue_quiz_dispatch_admission(
            quiz_execution=execution, envelope=envelope, claim_commit=claim_commit
        )
        send_with_admission(client, admission)

    def attempt_private_replay(client: httpx.Client) -> None:
        # On the vulnerable head this direct registration accepts the durable
        # commit and reaches sendPoll.  On the fixed head it is absent, so a
        # forged object is used and the private issuer must reject it too.
        register = getattr(claims, "_register_dispatch_claim_creation", None)
        if register is None:
            creation = claims._DispatchClaimCreation(
                commit=claim_commit,
                envelope_sha256=hashlib.sha256(envelope.model_dump_json().encode("utf-8")).hexdigest(),
                _token="forged-existing-claim-witness",
            )
        else:
            try:
                creation = register(claim_commit, envelope.model_dump_json())
            except ValueError as exc:
                raise EditorialExecutionHold("standalone claim registration is disabled") from exc
        admission = transport._issue_quiz_dispatch_admission(
            quiz_execution=execution,
            envelope=envelope,
            claim_creation=creation,
        )
        send_with_admission(client, admission)

    with httpx.Client(transport=httpx.MockTransport(unexpected_http)) as client:
        with pytest.raises(EditorialExecutionHold):
            attempt_public_replay(client)
        with pytest.raises(EditorialExecutionHold):
            attempt_private_replay(client)
    assert calls == []
    assert not local_result.exists()


def test_sequential_dispatch_rejects_unavailable_release_and_mismatched_envelope(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    _state, _quiz_dir, runtime, execution, _ledger_path, envelope, target, _profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    original_loader = hold._load_authorized_rollout_release
    monkeypatch.setattr(hold, "_load_authorized_rollout_release", lambda _series_id: None)
    with pytest.raises(EditorialExecutionHold, match="committed release is unavailable"):
        execution.require_dispatch(envelope=None, payload=runtime.items[0].payload, target=target)

    monkeypatch.setattr(hold, "_load_authorized_rollout_release", original_loader)
    wrong_envelope = envelope.model_copy(update={"release_digest": "sha256:" + "0" * 64})
    with pytest.raises(EditorialExecutionHold, match="differs from the exact persisted dispatch"):
        execution.require_dispatch(envelope=wrong_envelope, payload=runtime.items[0].payload, target=target)


def test_sequential_dispatch_claim_fail_closed_branches(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager import telegram_multichannel_cli as cli

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, target, _profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    local_claim, local_result = cli._local_dispatch_paths(ledger_path, envelope)
    local_claim.parent.mkdir(parents=True, exist_ok=True)
    local_result.write_text("{}\n", encoding="utf-8")
    with pytest.raises(EditorialExecutionHold, match="outcome already exists"):
        execution.require_dispatch(envelope=envelope, payload=runtime.items[0].payload, target=target)

    local_result.unlink()
    with pytest.raises(EditorialExecutionHold, match="local claim is missing"):
        execution.require_dispatch(envelope=envelope, payload=runtime.items[0].payload, target=target)

    local_claim.write_text(envelope.model_dump_json() + "\n", encoding="utf-8")

    def broken_verify(**_kwargs: object) -> tuple[str, str]:
        raise ValueError("offline claim failure")

    monkeypatch.setattr(
        "video_channel_manager.lordchrist_quiz_future_recovery.verify_protected_future_claim", broken_verify
    )
    with pytest.raises(EditorialExecutionHold, match="claim is not verified"):
        execution.require_dispatch(envelope=envelope, payload=runtime.items[0].payload, target=target)


def _consume_s06_creation(
    sequential_rollout: tuple[Path, Path],
) -> tuple[GenericReleaseQueue, QuizRolloutExecution, Path, object, object, object, object]:
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.telegram_dispatch_claim import _DispatchClaimCreation
    from video_channel_manager.telegram_multichannel_state import load_ledger

    _state, _quiz_dir, runtime, execution, ledger_path, envelope, target, profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    creation = cli._consume_protected_generic_intent(
        profile,
        runtime,
        ledger_path,
        load_ledger(ledger_path, runtime),
        envelope,
        with_creation=True,
    )
    assert isinstance(creation, _DispatchClaimCreation)
    return runtime, execution, ledger_path, envelope, target, profile, creation


def test_quiz_dispatch_admission_is_single_use_and_exactly_bound(
    sequential_rollout: tuple[Path, Path],
) -> None:
    from video_channel_manager import telegram_multichannel_transport as transport

    _runtime, execution, _ledger_path, envelope, _target, _profile, creation = _consume_s06_creation(sequential_rollout)
    claim_commit = creation.commit
    token = transport._issue_quiz_dispatch_admission(
        quiz_execution=execution,
        envelope=envelope,
        claim_creation=creation,
    )
    transport._consume_quiz_dispatch_admission(
        token=token, quiz_execution=execution, envelope=envelope, claim_commit=claim_commit
    )
    with pytest.raises(EditorialExecutionHold, match="does not match the verified claim"):
        transport._consume_quiz_dispatch_admission(
            token=token, quiz_execution=execution, envelope=envelope, claim_commit=claim_commit
        )

    # The public compatibility entry point never mints, even if handed an
    # object that looks like a creation capability.
    with pytest.raises(EditorialExecutionHold, match="public admission issuance is disabled"):
        transport.issue_quiz_dispatch_admission(quiz_execution=execution, envelope=envelope, claim_commit=claim_commit)
    with pytest.raises(EditorialExecutionHold, match="public admission issuance is disabled"):
        transport.issue_quiz_dispatch_admission(quiz_execution=execution, envelope=envelope, claim_creation=object())
    with pytest.raises(EditorialExecutionHold, match="claim-creation capability does not match"):
        transport._issue_quiz_dispatch_admission(
            quiz_execution=execution,
            envelope=envelope,
            claim_creation=creation,
        )


def test_quiz_dispatch_admission_can_be_revoked_without_provider_use(
    sequential_rollout: tuple[Path, Path],
) -> None:
    from video_channel_manager import telegram_multichannel_transport as transport

    _runtime, execution, _ledger_path, envelope, _target, _profile, creation = _consume_s06_creation(sequential_rollout)
    token = transport._issue_quiz_dispatch_admission(
        quiz_execution=execution,
        envelope=envelope,
        claim_creation=creation,
    )
    transport.discard_quiz_dispatch_admission(token)
    with pytest.raises(EditorialExecutionHold, match="does not match the verified claim"):
        transport._consume_quiz_dispatch_admission(
            token=token,
            quiz_execution=execution,
            envelope=envelope,
            claim_commit=creation.commit,
        )


@pytest.mark.parametrize("binding", ["execution", "release", "envelope", "commit"])
def test_quiz_dispatch_admission_rejects_wrong_binding(sequential_rollout: tuple[Path, Path], binding: str) -> None:
    from dataclasses import replace

    from video_channel_manager import telegram_multichannel_transport as transport

    _runtime, execution, _ledger_path, envelope, _target, _profile, creation = _consume_s06_creation(sequential_rollout)
    token = transport._issue_quiz_dispatch_admission(
        quiz_execution=execution,
        envelope=envelope,
        claim_creation=creation,
    )
    candidate_execution = execution
    candidate_envelope = envelope
    candidate_commit = creation.commit
    if binding == "execution":
        candidate_execution = replace(execution, series_id="lordchrist-quiz-series-07")
    elif binding == "release":
        candidate_execution = replace(execution, release_digest="sha256:" + "1" * 64)
    elif binding == "envelope":
        candidate_envelope = envelope.model_copy(update={"release_digest": "sha256:" + "2" * 64})
    else:
        candidate_commit = "b" * 40
    with pytest.raises(EditorialExecutionHold, match="does not match the verified claim"):
        transport._consume_quiz_dispatch_admission(
            token=token,
            quiz_execution=candidate_execution,
            envelope=candidate_envelope,
            claim_commit=candidate_commit,
        )


@pytest.mark.parametrize("mismatch", ["execution", "release", "envelope"])
def test_quiz_dispatch_admission_issuer_rejects_mismatch(sequential_rollout: tuple[Path, Path], mismatch: str) -> None:
    from dataclasses import replace

    from video_channel_manager import telegram_multichannel_transport as transport

    _runtime, execution, _ledger_path, envelope, _target, _profile, creation = _consume_s06_creation(sequential_rollout)
    candidate_execution = execution
    candidate_envelope = envelope
    if mismatch == "execution":
        candidate_execution = replace(execution, series_id="lordchrist-quiz-series-07")
    elif mismatch == "release":
        candidate_execution = replace(execution, release_digest="sha256:" + "1" * 64)
    else:
        candidate_envelope = envelope.model_copy(update={"release_digest": "sha256:" + "2" * 64})
    with pytest.raises(EditorialExecutionHold, match="claim-creation capability does not match"):
        transport._issue_quiz_dispatch_admission(
            quiz_execution=candidate_execution,
            envelope=candidate_envelope,
            claim_creation=creation,
        )


def test_private_admission_rejects_forged_creation(
    sequential_rollout: tuple[Path, Path],
) -> None:
    from video_channel_manager import telegram_multichannel_transport as transport
    from video_channel_manager.telegram_dispatch_claim import _DispatchClaimCreation

    _state, _quiz_dir, _runtime, execution, _ledger_path, envelope, _target, _profile = _prepare_s06_offline_intent(
        sequential_rollout
    )
    forged = _DispatchClaimCreation(
        commit="a" * 40,
        envelope_sha256=hashlib.sha256(envelope.model_dump_json().encode("utf-8")).hexdigest(),
        _token="forged-not-registered",
    )
    with pytest.raises(EditorialExecutionHold, match="claim-creation capability does not match"):
        transport._issue_quiz_dispatch_admission(
            quiz_execution=execution,
            envelope=envelope,
            claim_creation=forged,
        )


def test_v2_preview_and_activation_authorization_boundaries(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    series_id = "lordchrist-quiz-series-06"
    runtime = _activate_quiz(quiz_dir, series_id)
    ledger = _pending_ledger(runtime)
    snapshot = (ledger.model_dump_json(indent=2) + "\n").encode("utf-8")
    snapshot_sha = "sha256:" + hashlib.sha256(snapshot).hexdigest()
    v2_series = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-06"))

    candidate, projected = quiz.preview_future_series_v2_cutover(
        "lordchrist-quiz-series-06",
        snapshot,
        expected_ledger_sha256=snapshot_sha,
        v2_series=v2_series,
        as_of=runtime.items[0].scheduled_at - timedelta(days=1),
    )

    assert candidate.release_id == "lordchrist-quiz-series-06-v2"
    assert projected.release_id == "lordchrist-quiz-series-06-v2"
    assert all(entry.state == "pending" for entry in projected.entries.values())

    # Activation retains the v1 execution gate even though standalone preview does not.
    _write_quiz_ledger(state, series_id, terminal=False)
    ledger_path = state / quiz.series_ledger_relative_path(series_id)
    protected_snapshot = ledger_path.read_bytes()
    protected_sha = "sha256:" + hashlib.sha256(protected_snapshot).hexdigest()
    shutil.copy2(quiz.series_spec_path(series_id), quiz.series_v2_spec_path(series_id))
    shutil.copy2(quiz.series_runtime_path(series_id), quiz.series_v2_runtime_path(series_id))
    confirm = f"ACTIVATE-QUIZ-V2:@lordchrist:{series_id}:sha256:{'0' * 64}:{protected_sha}"
    with pytest.raises(EditorialExecutionHold, match="exact active-series"):
        quiz.activate_future_series_v2_cutover(
            series_id,
            state,
            confirm=confirm,
            as_of=runtime.items[0].scheduled_at - timedelta(days=1),
        )
    assert ledger_path.read_bytes() == protected_snapshot

    runtime_path = quiz.series_runtime_path(series_id)
    unauthorized = json.loads(runtime_path.read_text(encoding="utf-8"))
    unauthorized["release_authorized"] = False
    for field in ("reviewed_candidate_sha256", "reviewed_publication_id", "reviewed_by", "reviewed_at"):
        unauthorized[field] = None
    runtime_path.write_text(json.dumps(unauthorized), encoding="utf-8")
    with pytest.raises(ValueError, match="not authorized for the exact reviewed candidate"):
        quiz.preview_future_series_v2_cutover(
            "lordchrist-quiz-series-06",
            snapshot,
            expected_ledger_sha256=snapshot_sha,
            v2_series=v2_series,
            as_of=runtime.items[0].scheduled_at - timedelta(days=1),
        )
