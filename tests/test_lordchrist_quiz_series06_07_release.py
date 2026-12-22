from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from video_channel_manager import lordchrist_quiz as quiz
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
from video_channel_manager.telegram_publication_freshness import skip_expired_pending_by_freshness

ROOT = Path(__file__).resolve().parents[1]
QUIZ_DIR = ROOT / "content/telegram/lordchrist/quiz"
SERIES = (
    ("lordchrist-quiz-series-06", "sha256:c1118ddae853454eea99a5df3150b8a38a7dbbb5140bb46b87d1eb507cd90673"),
    ("lordchrist-quiz-series-07", "sha256:63292df3bfc456ebac0b8a309e4b5ce4b98ce2d9343d000e54e23249b6870b17"),
)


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
    save_ledger(root / quiz.series_ledger_relative_path(series_id), ledger)


@pytest.fixture
def sequential_rollout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    quiz_dir = tmp_path / "quiz"
    shutil.copytree(QUIZ_DIR, quiz_dir)
    monkeypatch.setattr(quiz, "QUIZ_DIR", quiz_dir)
    state = tmp_path / "state"
    _write_quiz_ledger(state, "lordchrist-quiz-city-of-palms", terminal=True)
    for number in range(1, 6):
        _write_quiz_ledger(state, f"lordchrist-quiz-series-{number:02d}", terminal=True)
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


def _quiz_execution(series_id: str, quiz_dir: Path, state: Path) -> QuizRolloutExecution:
    runtime = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    return QuizRolloutExecution(
        series_id=series_id,
        release_digest=runtime.digest,
        activation_path=quiz_dir / "active-series.json",
        state_checkout=state,
    )


@pytest.mark.parametrize("series_id,candidate_digest", SERIES)
def test_owner_publish_first_s06_s07_runtime_is_exact_but_not_executable_without_context(
    series_id: str, candidate_digest: str
) -> None:
    series = quiz.load_quiz_series(quiz.series_spec_path(series_id))
    signoff = json.loads((QUIZ_DIR / f"{series_id}-editorial-signoff.json").read_text(encoding="utf-8"))
    authorization = quiz.OWNER_FUTURE_PUBLISH_FIRST_AUTHORIZATIONS[series_id]
    assert signoff["independent_human_pre_publication_review_claimed"] is False
    assert signoff["owner_direction_source"] == authorization["direction_source"]
    assert signoff["owner_series_decision_basis"] == quiz.OWNER_FUTURE_NO_GITHUB_DECISION_BASIS
    assert signoff["owner_policy_decision_url"] is None
    assert signoff["owner_policy_comment_id"] is None
    assert signoff["owner_series_decision_url"] is None
    assert signoff["owner_series_decision_pr_number"] is None
    assert signoff["owner_series_decision_merged_commit_sha"] is None
    assert signoff["owner_content_provenance_url"] == authorization["content_provenance_url"]
    assert signoff["owner_content_provenance_commit_sha"] == authorization["content_provenance_commit_sha"]
    assert signoff["owner_preparation_pr_number"] == 1394
    assert signoff["owner_candidate_sha256"] == candidate_digest
    assert signoff["owner_runtime_sha256"] == authorization["runtime_digest"]
    assert tuple((x["publication_id"], x["source_sha256"]) for x in signoff["items"]) == authorization["approved_items"]
    quiz.require_future_series_editorial_signoff(series)
    runtime = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    assert runtime.release_authorized is True
    assert runtime.reviewed_candidate_sha256 == candidate_digest
    assert runtime.release_id == f"{series_id}-v1"
    with pytest.raises(EditorialExecutionHold, match="active-series"):
        require_execution_not_held(runtime)
    with pytest.raises(EditorialExecutionHold, match="active-series"):
        initialize_ledger(runtime)
    validated = quiz.validate_series(series_id, require_release_authorized=True)
    assert validated["items"] == 10
    assert validated["release_authorized"] is True
    with pytest.raises(EditorialExecutionHold, match="active-series"):
        quiz.validate_series(series_id, require_release_authorized=True, require_execution_authorized=True)


def test_s06_s07_cannot_reuse_the_s05_policy_comment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    series = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-06"))
    signoff = json.loads((QUIZ_DIR / "lordchrist-quiz-series-06-editorial-signoff.json").read_text(encoding="utf-8"))
    signoff["owner_policy_decision_url"] = quiz.OWNER_SERIES05_POLICY_URL
    signoff["owner_policy_comment_id"] = quiz.OWNER_SERIES05_POLICY_COMMENT_ID
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    (tmp_path / "lordchrist-quiz-series-06-editorial-signoff.json").write_text(
        json.dumps(signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series)


@pytest.mark.parametrize("series_id,_candidate_digest", SERIES)
def test_s06_s07_item_authorization_cannot_be_extended_by_editing_spec_and_signoff_together(
    series_id: str, _candidate_digest: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    series = quiz.load_quiz_series(quiz.series_spec_path(series_id))
    signoff = json.loads((QUIZ_DIR / f"{series_id}-editorial-signoff.json").read_text(encoding="utf-8"))
    changed_first = series.items[0].model_copy(update={"question": series.items[0].question + "!"})
    changed_series = series.model_copy(update={"items": (changed_first, *series.items[1:])})
    signoff["items"][0]["source_sha256"] = quiz.spec_source_sha256(changed_first)
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    (tmp_path / f"{series_id}-editorial-signoff.json").write_text(
        json.dumps(signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match=f"exact Series {series_id[-2:]} item set authorized by PR #1394"):
        quiz.require_future_series_editorial_signoff(changed_series)


def test_s06_signoff_cannot_be_reused_for_s07(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    series07 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-07"))
    signoff = json.loads((QUIZ_DIR / "lordchrist-quiz-series-06-editorial-signoff.json").read_text(encoding="utf-8"))
    signoff["series_id"] = series07.series_id
    signoff["items"] = [
        {**review, "publication_id": spec.publication_id, "source_sha256": quiz.spec_source_sha256(spec)}
        for review, spec in zip(signoff["items"], series07.items, strict=True)
    ]
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    (tmp_path / "lordchrist-quiz-series-07-editorial-signoff.json").write_text(
        json.dumps(signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="missing exact policy and series authorization provenance"):
        quiz.require_future_series_editorial_signoff(series07)


def test_later_releases_remain_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    series08 = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-06")).model_copy(
        update={"series_id": "lordchrist-quiz-series-08"}
    )
    signoff = json.loads((QUIZ_DIR / "lordchrist-quiz-series-06-editorial-signoff.json").read_text(encoding="utf-8"))
    signoff["series_id"] = series08.series_id
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    (tmp_path / "lordchrist-quiz-series-08-editorial-signoff.json").write_text(
        json.dumps(signoff, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="restricted to"):
        quiz.require_future_series_editorial_signoff(series08)


def test_sequential_context_blocks_s06_until_s05_is_terminal(sequential_rollout: tuple[Path, Path]) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=False)
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    with pytest.raises(EditorialExecutionHold, match="predecessor is not terminal"):
        execution.require(runtime)

    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=True)
    execution.require(runtime)
    ledger = initialize_ledger(runtime, quiz_execution=execution)
    assert len(ledger.entries) == 10
    require_quiz_target_not_held(
        channel_username=runtime.channel_username,
        chat_id=runtime.chat_id,
        poll_type="quiz",
        payload=runtime.items[0].payload,
        quiz_execution=execution,
    )


def test_sequential_context_blocks_s07_until_s06_is_terminal(sequential_rollout: tuple[Path, Path]) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-07")
    _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=False)
    execution = _quiz_execution("lordchrist-quiz-series-07", quiz_dir, state)
    with pytest.raises(EditorialExecutionHold, match="predecessor is not terminal"):
        execution.require(runtime)

    _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=True)
    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=False)
    with pytest.raises(EditorialExecutionHold, match="predecessor chain is not terminal"):
        execution.require(runtime)

    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=True)
    execution.require(runtime)


def test_sequential_context_cannot_authorize_another_series_payload(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=True)
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    other = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=other.channel_username,
            chat_id=other.chat_id,
            poll_type="quiz",
            payload=other.items[0].payload,
            quiz_execution=execution,
        )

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

    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username="other-channel",
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
            quiz_execution=execution,
        )
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=-1,
            poll_type="quiz",
            payload=runtime.items[0].payload,
            quiz_execution=execution,
        )


def test_sequential_payload_guard_fails_closed_without_committed_release(
    sequential_rollout: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    _write_quiz_ledger(state, "lordchrist-quiz-series-05", terminal=True)
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    monkeypatch.setattr(
        "video_channel_manager.telegram_editorial_hold._load_authorized_rollout_release", lambda _: None
    )
    with pytest.raises(EditorialExecutionHold):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
            quiz_execution=execution,
        )


def test_rollout_context_rejects_nonsequential_release(sequential_rollout: tuple[Path, Path]) -> None:
    state, quiz_dir = sequential_rollout
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    other = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-05"))
    with pytest.raises(EditorialExecutionHold, match="only valid for exact S06/S07"):
        require_execution_not_held(other, quiz_execution=execution)


def test_sequential_context_rejects_wrong_active_series_and_bare_payload(
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    _activate_quiz(quiz_dir, "lordchrist-quiz-series-05")
    runtime = quiz.load_quiz_release(quiz.series_runtime_path("lordchrist-quiz-series-06"))
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    with pytest.raises(EditorialExecutionHold, match="not the exact active series"):
        execution.require(runtime)
    with pytest.raises(EditorialExecutionHold, match="QUIZ requires"):
        require_quiz_target_not_held(
            channel_username=runtime.channel_username,
            chat_id=runtime.chat_id,
            poll_type="quiz",
            payload=runtime.items[0].payload,
        )


def test_workflow_supplies_sequential_context_only_for_read_only_admission() -> None:
    workflow = (ROOT / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(encoding="utf-8")
    assert "admission_context=()" in workflow
    assert "--quiz-state-checkout .state/lordchrist" in workflow
    assert '--quiz-activation-path "$activation_path"' in workflow
    assert "Admission is read-only" in workflow
    assert "The receiver performs the sequential execution check" in workflow


def test_sequential_context_rejects_invalid_context_and_committed_release_mismatch(
    sequential_rollout: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")
    execution = _quiz_execution("lordchrist-quiz-series-06", quiz_dir, state)
    wrong_series = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-05",
        release_digest=runtime.digest,
        activation_path=quiz_dir / "active-series.json",
        state_checkout=state,
    )
    with pytest.raises(EditorialExecutionHold, match="exact authorized release"):
        wrong_series.require(runtime)
    wrong_path = QuizRolloutExecution(
        series_id="lordchrist-quiz-series-06",
        release_digest=runtime.digest,
        activation_path=tmp_path / "not-canonical.json",
        state_checkout=state,
    )
    with pytest.raises(EditorialExecutionHold, match="canonical activation"):
        wrong_path.require(runtime)

    activation = quiz_dir / "active-series.json"
    activation.write_text("not json", encoding="utf-8")
    with pytest.raises(EditorialExecutionHold, match="unavailable or invalid"):
        execution.require(runtime)
    _activate_quiz(quiz_dir, "lordchrist-quiz-series-06")

    original_bundle_loader = quiz._load_series_bundle

    def mismatched_bundle(series_id: str):
        spec, committed = original_bundle_loader(series_id)
        return spec, committed.model_copy(update={"release_id": "lordchrist-quiz-series-06-v2"})

    monkeypatch.setattr(quiz, "validate_series", lambda *args, **kwargs: {})
    monkeypatch.setattr(quiz, "_load_series_bundle", mismatched_bundle)
    with pytest.raises(EditorialExecutionHold, match="sequentially activated"):
        execution.require(runtime)


@pytest.mark.parametrize("series_id,_candidate_digest", SERIES)
def test_no_context_remains_held_at_every_state_and_transport_boundary(
    series_id: str,
    _candidate_digest: str,
    sequential_rollout: tuple[Path, Path],
) -> None:
    state, quiz_dir = sequential_rollout
    runtime = _activate_quiz(quiz_dir, series_id)
    if series_id == "lordchrist-quiz-series-07":
        _write_quiz_ledger(state, "lordchrist-quiz-series-06", terminal=True)
    execution = _quiz_execution(series_id, quiz_dir, state)
    ledger = initialize_ledger(runtime, quiz_execution=execution)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    now = datetime.now(UTC)
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=runtime.bot_id,
        bot_username=runtime.bot_username,
        chat_id=runtime.chat_id,
        chat_username="lordchrist",
        chat_title="Offline test",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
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

    def unexpected_http(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"provider call must not happen: {request.url}")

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
