from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.test_lordchrist_quiz_cloud_route import future_data as future_data
from tests.test_lordchrist_quiz_successor_history import historical_state as historical_state
from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.lordchrist_quiz_preflight import preflight_future_quiz
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold, require_execution_not_held
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue


@pytest.fixture
def ready(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> tuple[dict[str, Any], list[str], GenericReleaseQueue]:
    activation, runtime, ledger = future_data
    release = GenericReleaseQueue.model_validate(runtime)
    monkeypatch.setattr(quiz, "QUIZ_DIR", tmp_path)
    activation_path = tmp_path / "active-series.json"
    activation_path.write_text(json.dumps(activation), encoding="utf-8")
    ledger_path = tmp_path / quiz.series_ledger_relative_path(activation["series_id"])
    ledger_path.parent.mkdir(parents=True)
    ledger_path.write_text(json.dumps(ledger), encoding="utf-8")
    calls: list[str] = []
    monkeypatch.setattr(quiz, "validate_series", lambda *a, **kw: calls.append("review"))
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, release))
    monkeypatch.setattr(quiz, "check_future_quiz_history", lambda *a: calls.append("history"))
    args = {
        "series_id": activation["series_id"],
        "publication_id": release.items[0].publication_id,
        "release_digest": release.digest,
        "source_main_sha": "a" * 40,
        "verified_main_sha": "a" * 40,
        "confirm": f"PUBLISH-SLOT:@lordchrist:{activation['series_id']}:{release.items[0].publication_id}",
        "activation_path": activation_path,
        "state_checkout": tmp_path,
        "now": datetime(2026, 12, 23, 10, 5, tzinfo=UTC),
    }
    return args, calls, release


def test_preflight_runs_before_intent_and_does_not_open_hold(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    args, calls, release = ready
    before = {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")}
    result = preflight_future_quiz(**args)
    assert result.publication_id == args["publication_id"]
    assert calls == ["review", "history"]
    assert {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")} == before
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(release)


@pytest.mark.parametrize(
    "field,value",
    [
        ("verified_main_sha", "b" * 40),
        ("confirm", "wrong"),
        ("release_digest", "sha256:" + "0" * 64),
        ("publication_id", "lordchrist-quiz-s05-test-1"),
    ],
)
def test_preflight_rejects_mismatched_dispatch(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue], field: str, value: str
) -> None:
    args, _, _ = ready
    args[field] = value
    with pytest.raises(ValueError):
        preflight_future_quiz(**args)


def test_preflight_rejects_stale_and_unresolved(ready: tuple[dict[str, Any], list[str], GenericReleaseQueue]) -> None:
    args, _, release = ready
    args["now"] = datetime(2026, 12, 23, 16, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="not fresh strict-next"):
        preflight_future_quiz(**args)
    args["now"] = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    path = args["state_checkout"] / quiz.series_ledger_relative_path(args["series_id"])
    ledger = json.loads(path.read_text())
    entry = ledger["entries"][args["publication_id"]]
    entry.update(
        {
            "state": "unknown",
            "provider_effect": "may_exist",
            "intent_id": "i" * 20,
            "dispatch_mode": "scheduled",
            "workflow_run_id": "1",
            "workflow_run_attempt": "1",
            "github_sha": "a" * 40,
            "github_workflow_sha": "b" * 40,
            "attempted_at_utc": "2026-12-23T10:00:00Z",
            "actual_chat_id": -1001295216957,
            "actual_chat_username": "lordchrist",
            "bot_id": release.bot_id,
            "bot_username": release.bot_username,
        }
    )
    path.write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match="unresolved provider effect"):
        preflight_future_quiz(**args)


def test_preflight_rejects_wrong_but_confirmed_slot(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    args, _, release = ready
    args["publication_id"] = release.items[1].publication_id
    args["confirm"] = f"PUBLISH-SLOT:@lordchrist:{args['series_id']}:{args['publication_id']}"
    with pytest.raises(ValueError, match="not fresh strict-next"):
        preflight_future_quiz(**args)


@pytest.mark.parametrize("gate", ["review", "history"])
def test_preflight_propagates_unavailable_evidence_before_state_change(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue], monkeypatch: pytest.MonkeyPatch, gate: str
) -> None:
    args, _, _ = ready
    before = {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")}

    def reject(*args: Any, **kwargs: Any) -> None:
        raise ValueError("evidence unavailable")

    monkeypatch.setattr(quiz, "validate_series" if gate == "review" else "check_future_quiz_history", reject)
    with pytest.raises(ValueError, match="evidence unavailable"):
        preflight_future_quiz(**args)
    assert {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")} == before


def test_preflight_never_replays_verified_receipt(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    args, _, release = ready
    path = args["state_checkout"] / quiz.series_ledger_relative_path(args["series_id"])
    ledger = json.loads(path.read_text())
    entry = ledger["entries"][args["publication_id"]]
    entry.update(
        state="published",
        provider_effect="verified",
        intent_id="i" * 20,
        dispatch_mode="scheduled",
        workflow_run_id="1",
        workflow_run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        attempted_at_utc="2026-12-23T10:00:00Z",
        published_at_utc="2026-12-23T10:01:00Z",
        actual_chat_id=release.chat_id,
        actual_chat_username="lordchrist",
        bot_id=release.bot_id,
        bot_username=release.bot_username,
        message_id=123,
        message_url="https://t.me/lordchrist/123",
    )
    path.write_text(json.dumps(ledger))
    with pytest.raises(ValueError, match="not fresh strict-next"):
        preflight_future_quiz(**args)


@pytest.mark.parametrize(
    "bad",
    [
        '{"schema_name":"x","schema_name":"y"}',
        "[]",
        "null",
    ],
)
def test_preflight_rejects_ambiguous_activation(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue], bad: str
) -> None:
    args, calls, _ = ready
    args["activation_path"].write_text(bad, encoding="utf-8")
    with pytest.raises(ValueError):
        preflight_future_quiz(**args)
    assert not calls


def test_preflight_rejects_symlinked_activation_and_ledger(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue], tmp_path: Path
) -> None:
    args, _, _ = ready
    activation = args["activation_path"]
    original = tmp_path / "real-activation.json"
    original.write_bytes(activation.read_bytes())
    activation.unlink()
    activation.symlink_to(original)
    with pytest.raises(ValueError, match="activation may not be a symlink"):
        preflight_future_quiz(**args)
    activation.unlink()
    activation.write_bytes(original.read_bytes())
    ledger = args["state_checkout"] / quiz.series_ledger_relative_path(args["series_id"])
    saved = tmp_path / "real-ledger.json"
    saved.write_bytes(ledger.read_bytes())
    ledger.unlink()
    ledger.symlink_to(saved)
    with pytest.raises(ValueError, match="ledger may not be a symlink"):
        preflight_future_quiz(**args)


def test_preflight_composes_actual_review_and_five_historical_ledgers(
    historical_state: tuple[Path, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only GitHub's external review witness is faked; no provider or state write occurs."""
    from datetime import timedelta

    from video_channel_manager.telegram_channel_profile import load_channel_profile
    from video_channel_manager.telegram_multichannel_state import (
        GenericLedgerEntry,
        GenericPublicationLedger,
        save_ledger,
    )
    from video_channel_manager.telegram_release_review import authorize_release_candidate
    from video_channel_manager.telegram_target_binding import load_target_binding

    state, _ = historical_state
    original = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    old_paths = {
        f"lordchrist-quiz-series-{n:02d}": quiz.series_runtime_path(f"lordchrist-quiz-series-{n:02d}")
        for n in range(1, 5)
    }
    series_id = "lordchrist-quiz-series-05"
    items = tuple(
        quiz.LordchristQuizSpec.model_validate(
            {
                **item.model_dump(mode="json"),
                "publication_id": f"lordchrist-quiz-s05-fresh-{n}",
                "question": f"Какой новый тестовый вопрос номер {n}?",
                "explanation": f"Пояснение теста.\n\n{item.scripture_references[0]}",
                "scheduled_at": (datetime(2026, 12, 23, 10, tzinfo=UTC) + timedelta(days=2 * n)).isoformat(),
                "trainer_cta": True,
            }
        )
        for n, item in enumerate(original.items)
    )
    series = quiz.LordchristQuizSeriesSpec.model_validate(
        {**original.model_dump(mode="json"), "series_id": series_id, "items": items}
    )
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    candidate = quiz.build_series_candidate(profile, series, binding)
    release = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="test reviewer",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
    bundle = state / "fixture-source"
    bundle.mkdir()
    spec_path = bundle / f"{series_id}.json"
    spec_path.write_text(series.model_dump_json(indent=2), encoding="utf-8")
    runtime_path = bundle / f"{series_id}-runtime.json"
    runtime_path.write_text(release.model_dump_json(indent=2), encoding="utf-8")
    reviews = [
        {
            "publication_id": item.publication_id,
            "source_sha256": quiz.spec_source_sha256(item),
            "status": "approved",
            "reviewer_type": "human",
            "prepared_by": "preparer",
            "reviewed_by": "reviewer",
            "review_url": "https://github.com/FedorMilovanov/video-channel-manager/pull/123#pullrequestreview-456",
            "scripture_context_checked": True,
            "russian_reader_checked": True,
            "single_correct_answer_checked": True,
            "three_distractors_checked": True,
            "post_vote_explanation_checked": True,
        }
        for item in series.items
    ]
    (bundle / f"{series_id}-editorial-signoff.json").write_text(
        json.dumps(
            {
                "series_id": series_id,
                "approval_state": "independent_human_approved",
                "items": reviews,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(quiz, "QUIZ_DIR", bundle)
    monkeypatch.setattr(quiz, "series_spec_path", lambda sid: spec_path if sid == series_id else Path("unavailable"))
    monkeypatch.setattr(quiz, "series_runtime_path", lambda sid: runtime_path if sid == series_id else old_paths[sid])
    # Exercise the real GitHub provenance verifier using only a mock API boundary.
    import base64

    from tests.test_lordchrist_quiz_review_provenance import SHA, evidence
    from video_channel_manager.lordchrist_quiz_review_provenance import verify_quiz_review_provenance

    responses = evidence()
    content_path = f"/contents/content/telegram/lordchrist/quiz/{series_id}.json?ref={SHA}"
    content = responses[content_path]
    assert isinstance(content, dict)
    content["content"] = base64.b64encode(spec_path.read_bytes()).decode()
    witness: list[str] = []

    def mock_github(path: str, token: str) -> Any:
        assert token == "test-only"
        witness.append(path)
        return responses[path]

    def verify_fixture(**kwargs: Any) -> None:
        verify_quiz_review_provenance(**kwargs, github_get=mock_github)

    monkeypatch.setattr(quiz, "verify_quiz_review_provenance", verify_fixture)
    monkeypatch.setenv("GITHUB_TOKEN", "test-only")
    ledger_path = state / quiz.series_ledger_relative_path(series_id)
    # Fixture only: construct a pristine ledger without opening the real execution HOLD.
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
                publication_id=item.publication_id, provider_payload_sha256=item.payload.provider_payload_sha256
            )
            for item in release.items
        },
    )
    save_ledger(ledger_path, ledger)
    activation_path = bundle / "active-series.json"
    activation_path.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-quiz-activation",
                "schema_version": 1,
                "series_id": series_id,
                "release_digest": release.digest,
                "automatic_execution": True,
            }
        ),
        encoding="utf-8",
    )
    args: dict[str, Any] = dict(
        series_id=series_id,
        publication_id=items[0].publication_id,
        release_digest=release.digest,
        source_main_sha="a" * 40,
        verified_main_sha="a" * 40,
        confirm=f"PUBLISH-SLOT:@lordchrist:{series_id}:{items[0].publication_id}",
        activation_path=activation_path,
        state_checkout=state,
        now=datetime(2026, 12, 23, 10, 5, tzinfo=UTC),
    )
    before = {p: p.read_bytes() for p in state.rglob("*.json")}
    assert preflight_future_quiz(**args).release_digest == release.digest
    assert len(witness) == 4
    assert {p: p.read_bytes() for p in state.rglob("*.json")} == before
    api_reviews = responses["/pulls/123/reviews?per_page=100"]
    assert isinstance(api_reviews, list)
    api_reviews[0]["state"] = "CHANGES_REQUESTED"
    with pytest.raises(ValueError, match="provenance is not independently verified"):
        preflight_future_quiz(**args)
    assert {p: p.read_bytes() for p in state.rglob("*.json")} == before
    api_reviews[0]["state"] = "APPROVED"
    (state / f"{quiz.STATE_LEDGER_PREFIX}/lordchrist-quiz-series-02-ledger.json").unlink()
    with pytest.raises(ValueError, match="historical ledger unavailable"):
        preflight_future_quiz(**args)


def test_registration_preview_is_read_only_and_rejects_overwrite_and_stale(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import preview_future_quiz_registration

    args, calls, release = ready
    ledger = args["state_checkout"] / quiz.series_ledger_relative_path(args["series_id"])
    reg: dict[str, Any] = {
        key: args[key]
        for key in (
            "series_id",
            "release_digest",
            "source_main_sha",
            "verified_main_sha",
            "activation_path",
            "state_checkout",
        )
    }
    reg["now"] = datetime(2026, 12, 20, 12, tzinfo=UTC)
    before = ledger.read_bytes()
    with pytest.raises(ValueError, match="cannot overwrite"):
        preview_future_quiz_registration(**reg)
    assert ledger.read_bytes() == before
    ledger.unlink()
    state_before = {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")}
    result = preview_future_quiz_registration(**reg)
    assert result.first_scheduled_at == release.items[0].scheduled_at
    assert calls == ["review", "history", "review", "history"]
    assert {p: p.read_bytes() for p in args["state_checkout"].rglob("*.json")} == state_before
    reg["now"] = release.items[0].scheduled_at
    with pytest.raises(ValueError, match="fully future schedule"):
        preview_future_quiz_registration(**reg)
    reg["now"] = datetime(2026, 12, 20, 12)
    with pytest.raises(ValueError, match="timezone-aware"):
        preview_future_quiz_registration(**reg)
    ledger.symlink_to(args["state_checkout"] / "nonexistent")
    reg["now"] = datetime(2026, 12, 20, 12, tzinfo=UTC)
    with pytest.raises(ValueError, match="cannot overwrite"):
        preview_future_quiz_registration(**reg)


def test_registration_preview_fails_closed_without_history(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue], monkeypatch: pytest.MonkeyPatch
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import preview_future_quiz_registration

    args, _, _ = ready
    ledger = args["state_checkout"] / quiz.series_ledger_relative_path(args["series_id"])
    ledger.unlink()
    reg: dict[str, Any] = {
        key: args[key]
        for key in (
            "series_id",
            "release_digest",
            "source_main_sha",
            "verified_main_sha",
            "activation_path",
            "state_checkout",
        )
    }
    reg["now"] = datetime(2026, 12, 20, tzinfo=UTC)

    def reject(*args: Any) -> None:
        raise ValueError("history unavailable")

    monkeypatch.setattr(quiz, "check_future_quiz_history", reject)
    with pytest.raises(ValueError, match="history unavailable"):
        preview_future_quiz_registration(**reg)
    assert not ledger.exists()


def test_preflight_rejects_noncanonical_activation_even_if_bytes_match(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    args, calls, _ = ready
    other = args["state_checkout"] / "alternate.json"
    other.write_bytes(args["activation_path"].read_bytes())
    args["activation_path"] = other
    with pytest.raises(ValueError, match="canonical active-series path"):
        preflight_future_quiz(**args)
    assert calls == []


def test_future_claim_path_routing_does_not_grant_execution(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths

    args, _, release = ready
    ledger, evidence = dispatch_state_paths(
        release.project_key, "state/lordchrist-telegram", release.release_id, args["publication_id"], "123", "1"
    )
    assert ledger.as_posix() == quiz.series_ledger_relative_path(args["series_id"])
    assert evidence.as_posix() == "content/telegram/lordchrist/quiz-series-dispatches/123-1"
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(release)


@pytest.mark.parametrize("effect", ["verified", "unknown", "crash"])
def test_future_series_mock_sender_with_protected_claim_across_real_local_git_clones(
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    effect: str,
) -> None:
    """Simulate missing future authority and provider; never enables the real sender."""
    from tests.test_telegram_multichannel_cli import _protected_runtime_checkout
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.telegram_channel_profile import load_channel_profile
    from video_channel_manager.telegram_multichannel_state import (
        GenericDispatchEnvelope,
        GenericPublicationLedger,
        load_ledger,
    )
    from video_channel_manager.telegram_multichannel_transport import GenericTargetProof

    _, runtime, ledger_data = future_data
    release = GenericReleaseQueue.model_validate(runtime)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    ledger = GenericPublicationLedger.model_validate(ledger_data)
    item = release.items[0]
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    assert release.bot_id is not None and release.bot_username is not None and release.chat_id is not None
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=release.bot_id,
        bot_username=release.bot_username,
        chat_id=release.chat_id,
        chat_username="lordchrist",
        chat_title="Offline fixture",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    intent = "protected-git-v1-" + "a" * 32
    envelope = GenericDispatchEnvelope(
        schema_name="video-channel-manager.telegram-generic-dispatch",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        publication_id=item.publication_id,
        sequence=item.sequence,
        provider_payload_sha256=item.payload.provider_payload_sha256,
        intent_id=intent,
        dispatch_mode="manual",
        workflow_run_id="777",
        workflow_run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        target=target,
        prepared_at_utc=now,
    )
    entry = ledger.entries[item.publication_id]
    ledger.entries[item.publication_id] = entry.model_copy(
        update={
            "state": "dispatching",
            "provider_effect": "may_exist",
            "intent_id": intent,
            "dispatch_mode": "manual",
            "workflow_run_id": "777",
            "workflow_run_attempt": "1",
            "github_sha": "a" * 40,
            "github_workflow_sha": "b" * 40,
            "attempted_at_utc": now,
            "actual_chat_id": target.chat_id,
            "actual_chat_username": target.chat_username,
            "bot_id": target.bot_id,
            "bot_username": target.bot_username,
        }
    )
    # Local-only post-intent integrity comparison: no GitHub review, history or
    # provider lookup can happen here. A synthetic preflight is not authority.
    from dataclasses import replace
    from video_channel_manager.lordchrist_quiz_preflight import QuizPreflight, verify_preflight_intent_binding

    proof = QuizPreflight("lordchrist-quiz-series-05", release.digest, item.publication_id, "a" * 40)

    def no_remote(*args: Any, **kwargs: Any) -> None:
        pytest.fail("post-intent binding must not re-query provenance or history")

    monkeypatch.setattr(quiz, "validate_series", no_remote)
    monkeypatch.setattr(quiz, "check_future_quiz_history", no_remote)
    verify_preflight_intent_binding(proof, release, ledger, envelope)
    for bad in (
        replace(proof, source_main_sha="c" * 40),
        replace(proof, publication_id="wrong-slot"),
        replace(proof, release_digest="sha256:" + "0" * 64),
    ):
        with pytest.raises(ValueError, match="differs from preflight"):
            verify_preflight_intent_binding(bad, release, ledger, envelope)
    wrong_target = target.model_copy(update={"chat_id": -1009999999999})
    with pytest.raises(ValueError, match="differs from preflight"):
        verify_preflight_intent_binding(proof, release, ledger, envelope.model_copy(update={"target": wrong_target}))
    bad_ledger = ledger.model_copy(deep=True)
    bad_ledger.entries[item.publication_id].intent_id = "different-intent-000000"
    with pytest.raises(ValueError, match="persisted ledger intent differs"):
        verify_preflight_intent_binding(proof, release, bad_ledger, envelope)

    root, origin, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)  # type: ignore[no-untyped-call]
    # Actual public send path must remain quarantined, even for an exact synthetic intent.
    with pytest.raises(EditorialExecutionHold):
        cli._send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "outcome.json")
    # Only this offline test substitutes the as-yet-unimplemented future
    # authorization and provider; real production HOLD is never changed.
    from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
    from video_channel_manager.telegram_multichannel_state import save_ledger
    from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt

    monkeypatch.setattr(cli, "require_execution_not_held", lambda _: None)
    calls: list[str] = []

    def mock_sender(*args: Any) -> GenericProviderOutcome:
        calls.append(effect)
        if effect == "crash":
            raise RuntimeError("offline crash after possible dispatch")
        receipt = None
        if effect == "verified":
            receipt = GenericSendReceipt(
                schema_name="video-channel-manager.telegram-generic-send-receipt",
                schema_version=1,
                project_key=profile.project_key,
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
                chat_id=target.chat_id,
                chat_username=target.chat_username,
                message_id=999,
                message_url="https://t.me/lordchrist/999",
                verified_at_utc=now,
            )
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            intent_id=intent,
            provider_effect="verified" if receipt else "may_exist",
            receipt=receipt,
            error=None if receipt else "offline ambiguous provider effect",
        )

    monkeypatch.setattr(cli, "_send_exact_payload", mock_sender)
    output = tmp_path / "outcome.json"
    if effect == "crash":
        with pytest.raises(RuntimeError, match="offline crash"):
            cli._send_persisted_once(profile, release, ledger_path, envelope, output)
        assert not output.exists()
    else:
        outcome = cli._send_persisted_once(profile, release, ledger_path, envelope, output)
        assert GenericProviderOutcome.model_validate_json(output.read_text(encoding="utf-8")) == outcome
        applied = load_ledger(ledger_path, release)
        apply_provider_outcome(applied, envelope, outcome)
        save_ledger(ledger_path, applied)
        evidence = root / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json"
        evidence.write_bytes(output.read_bytes())
        cli._state_git(
            root, "add", "--", ledger_path.relative_to(root).as_posix(), evidence.relative_to(root).as_posix()
        )
        cli._state_git(root, "commit", "--no-gpg-sign", "-m", "Offline outcome")
        cli._state_git(root, "push", "origin", profile.state_branch)
    fresh = tmp_path / "fresh-claim-state"
    cli._state_git(tmp_path, "clone", "--branch", profile.state_branch, str(origin), str(fresh))
    fresh_ledger = fresh / ledger_path.relative_to(root)
    reloaded = load_ledger(fresh_ledger, release).entries[item.publication_id]
    assert reloaded.state == {"verified": "published", "unknown": "unknown", "crash": "dispatching"}[effect]
    assert reloaded.provider_effect == ("verified" if effect == "verified" else "may_exist")
    expected_error = (
        "already claimed" if effect == "crash" else "persisted ledger is not in conservative dispatching state"
    )
    with pytest.raises(ValueError, match=expected_error):
        cli._send_persisted_once(profile, release, fresh_ledger, envelope, tmp_path / "second-outcome.json")
    assert calls == [effect]
    assert not (tmp_path / "second-outcome.json").exists()


def test_quiz_state_witness_uses_clean_current_tracked_git_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.lordchrist_quiz_preflight import verify_quiz_state_checkout

    def git(root: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, timeout=15
        ).stdout.strip()

    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare")
    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init")
    git(seed, "config", "user.email", "test@example.invalid")
    git(seed, "config", "user.name", "Test")
    git(seed, "checkout", "-b", "state/lordchrist-telegram")
    ids = ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{n:02d}" for n in range(1, 5)]
    for old_id in ids:
        path = seed / quiz.series_ledger_relative_path(old_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "historical ledgers")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "origin", "state/lordchrist-telegram")
    root = tmp_path / "checkout"
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(root))
    # Only the origin URL constraint is substituted for the local bare Git
    # fixture; actual remote tip and Git index checks remain exercised.
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)
    head = git(root, "rev-parse", "HEAD")
    assert verify_quiz_state_checkout(root, "lordchrist-quiz-series-05") == head
    with pytest.raises(ValueError, match="exact future series"):
        verify_quiz_state_checkout(root, "lordchrist-quiz-series-04")
    with pytest.raises(ValueError, match="Git root"):
        verify_quiz_state_checkout(root / "content", "lordchrist-quiz-series-05")
    with pytest.raises(ValueError, match="canonical directory"):
        verify_quiz_state_checkout(tmp_path / "missing", "lordchrist-quiz-series-05")
    path = root / quiz.series_ledger_relative_path(ids[0])
    path.write_text("changed\n")
    with pytest.raises(ValueError, match="must be clean"):
        verify_quiz_state_checkout(root, "lordchrist-quiz-series-05")
    git(root, "checkout", "--", str(path.relative_to(root)))
    git(root, "update-index", "--skip-worktree", str(path.relative_to(root)))
    with pytest.raises(ValueError, match="not tracked normally"):
        verify_quiz_state_checkout(root, "lordchrist-quiz-series-05")
    path.unlink()
    with pytest.raises(ValueError, match="unavailable or redirected"):
        verify_quiz_state_checkout(root, "lordchrist-quiz-series-05")
    git(root, "update-index", "--no-skip-worktree", str(path.relative_to(root)))
    git(root, "checkout", "--", str(path.relative_to(root)))
    (seed / "other").write_text("remote advanced\n")
    git(seed, "add", "other")
    git(seed, "commit", "-m", "advance")
    git(seed, "push", "origin", "state/lordchrist-telegram")
    with pytest.raises(ValueError, match="not the current protected state"):
        verify_quiz_state_checkout(root, "lordchrist-quiz-series-05")


def test_protected_quiz_registration_local_git_and_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    import subprocess

    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager import telegram_multichannel_state as state
    from video_channel_manager.lordchrist_quiz_preflight import register_future_quiz_protected

    def git(root: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, timeout=15
        ).stdout.strip()

    activation, runtime, _ = future_data
    release = GenericReleaseQueue.model_validate(runtime)
    remote = tmp_path / "remote.git"
    remote.mkdir()
    git(remote, "init", "--bare")
    source = tmp_path / "source"
    source.mkdir()
    git(source, "init")
    git(source, "config", "user.name", "Test")
    git(source, "config", "user.email", "test@example.invalid")
    git(source, "checkout", "-b", "main")
    activation_dir = source / "content/telegram/lordchrist/quiz"
    activation_dir.mkdir(parents=True)
    activation_path = activation_dir / "active-series.json"
    activation_path.write_text(json.dumps(activation))
    for name in (
        f"{activation['series_id']}.json",
        f"{activation['series_id']}-runtime.json",
        f"{activation['series_id']}-editorial-signoff.json",
        "profile.json",
        "binding.json",
    ):
        (activation_dir / name).write_text("{}\n")
    archived = activation_dir / "archived-old-queues"
    archived.mkdir()
    (archived / "lordchrist-quiz-book-without-gods-name.json").write_text("{}\n")
    git(source, "add", ".")
    git(source, "commit", "-m", "main fixture")
    git(source, "remote", "add", "origin", str(remote))
    git(source, "push", "origin", "main")
    main_sha = git(source, "rev-parse", "HEAD")

    seed = tmp_path / "seed"
    seed.mkdir()
    git(seed, "init")
    git(seed, "config", "user.name", "Test")
    git(seed, "config", "user.email", "test@example.invalid")
    git(seed, "checkout", "-b", "state/lordchrist-telegram")
    for old_id in ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5)]:
        path = seed / quiz.series_ledger_relative_path(old_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    git(seed, "add", ".")
    git(seed, "commit", "-m", "historical fixtures")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "push", "origin", "state/lordchrist-telegram")
    checkout = tmp_path / "state"
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(checkout))
    stale = tmp_path / "stale"
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(stale))
    monkeypatch.chdir(source)
    monkeypatch.setattr(quiz, "QUIZ_DIR", activation_dir)
    monkeypatch.setattr(quiz, "ARCHIVED_QUIZ_DIR", archived)
    monkeypatch.setattr(quiz, "PROFILE_PATH", activation_dir / "profile.json")
    monkeypatch.setattr(quiz, "BINDING_PATH", activation_dir / "binding.json")
    # The local test only replaces external GitHub identity/review and history;
    # both refs, normal tracking, commits and non-forced pushes remain real Git.
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)
    monkeypatch.setattr(quiz, "validate_series", lambda *args, **kwargs: None)
    monkeypatch.setattr(quiz, "check_future_quiz_history", lambda *args: None)
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, release))
    args = dict(
        series_id=activation["series_id"],
        release_digest=release.digest,
        source_main_sha=main_sha,
        activation_path=activation_path,
        state_checkout=checkout,
        now=datetime(2026, 12, 20, tzinfo=UTC),
    )
    target = checkout / quiz.series_ledger_relative_path(activation["series_id"])
    from video_channel_manager.lordchrist_quiz_preflight import require_tracked_future_source

    require_tracked_future_source(source, activation["series_id"], activation_path)
    spec = quiz.series_spec_path(activation["series_id"])
    rel = str(spec.relative_to(source))
    git(source, "rm", "--cached", rel)
    with pytest.raises(ValueError, match="not normally tracked"):
        require_tracked_future_source(source, activation["series_id"], activation_path)
    git(source, "reset", "HEAD", "--", rel)
    git(source, "update-index", "--skip-worktree", rel)
    with pytest.raises(ValueError, match="not normally tracked"):
        require_tracked_future_source(source, activation["series_id"], activation_path)
    git(source, "update-index", "--no-skip-worktree", rel)
    spec.unlink()
    spec.symlink_to(activation_path)
    with pytest.raises(ValueError, match="redirected"):
        require_tracked_future_source(source, activation["series_id"], activation_path)
    spec.unlink()
    git(source, "checkout", "--", rel)
    retired = quiz.spec_path("lordchrist-quiz-book-without-gods-name")
    retired_rel = str(retired.relative_to(source))
    git(source, "update-index", "--skip-worktree", retired_rel)
    retired.write_text('{"question":"changed history"}')
    assert not git(source, "status", "--porcelain=v1", "--untracked-files=no")
    with pytest.raises(ValueError, match="not normally tracked"):
        require_tracked_future_source(source, activation["series_id"], activation_path)
    git(source, "update-index", "--no-skip-worktree", retired_rel)
    git(source, "checkout", "--", retired_rel)
    with pytest.raises(ValueError, match="outside the exact runtime"):
        require_tracked_future_source(source, activation["series_id"], tmp_path / "outside.json")
    with pytest.raises(EditorialExecutionHold):
        register_future_quiz_protected(**args)
    assert not target.exists()  # real HOLD rejects synthetic review before any state write
    monkeypatch.setattr(state, "require_execution_not_held", lambda _: None)
    commit = register_future_quiz_protected(**args)
    fresh = tmp_path / "fresh"
    git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(fresh))
    assert git(fresh, "rev-parse", "HEAD") == commit
    assert (
        state.load_ledger(fresh / quiz.series_ledger_relative_path(activation["series_id"]), release).release_digest
        == release.digest
    )
    with pytest.raises(ValueError, match="cannot overwrite"):
        register_future_quiz_protected(**args)
    args["state_checkout"] = stale
    with pytest.raises(ValueError, match="not the current protected state"):
        register_future_quiz_protected(**args)

    # Deleting an initialized ledger must not make the same series pristine.
    git(fresh, "config", "user.name", "Test")
    git(fresh, "config", "user.email", "test@example.invalid")
    relative = quiz.series_ledger_relative_path(activation["series_id"])
    git(fresh, "rm", relative)
    git(fresh, "commit", "-m", "delete old ledger fixture")
    git(fresh, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    deleted_tip = git(fresh, "rev-parse", "HEAD")
    args["state_checkout"] = fresh
    with pytest.raises(ValueError, match="existed in protected history"):
        register_future_quiz_protected(**args)
    assert git(fresh, "rev-parse", "HEAD") == deleted_tip
    assert not (fresh / relative).exists()

    # A clone whose history was truncated cannot prove non-existence either.
    shallow = tmp_path / "shallow"
    git(tmp_path, "clone", "--depth", "1", "--branch", "state/lordchrist-telegram", remote.as_uri(), str(shallow))
    assert git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    args["state_checkout"] = shallow
    with pytest.raises(ValueError, match="complete protected history"):
        register_future_quiz_protected(**args)
    assert not (shallow / relative).exists()


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("root", "runtime must be the Git root"),
        ("dirty", "runtime has tracked changes"),
        ("wrong-main", "runtime is not exact current main"),
        ("changed-release", "release changed after preview"),
        ("main-advanced", "main advanced after review"),
        ("state-advanced", "protected state advanced after review"),
        ("redirected", "ledger path is redirected or unavailable"),
        ("exists-race", "cannot overwrite an existing ledger"),
        ("exclusive-race", "cannot overwrite an existing ledger"),
        ("parent", "unexpected parent"),
        ("witness", "push witness differs"),
    ],
)
def test_registration_rejects_boundary_races(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    fault: str,
    message: str,
) -> None:
    from video_channel_manager import lordchrist_quiz_preflight as pre
    from video_channel_manager import telegram_multichannel_cli as cli
    from video_channel_manager.telegram_multichannel_state import GenericPublicationLedger

    activation, raw_release, raw_ledger = future_data
    release = GenericReleaseQueue.model_validate(raw_release)
    ledger = GenericPublicationLedger.model_validate(raw_ledger)
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    target = state_dir / quiz.series_ledger_relative_path(activation["series_id"])
    target.parent.mkdir(parents=True)
    if fault == "redirected":
        target.parent.rmdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)
    calls = {"main": 0, "state": 0, "committed": False}
    main = "a" * 40
    base = "b" * 40
    new_head = "c" * 40

    def fake_git(root: Path, *args: str) -> str:
        if args[:2] == ("rev-parse", "--show-toplevel"):
            return str(tmp_path / "wrong") if fault == "root" else str(tmp_path)
        if args[0] == "status":
            return "modified" if fault == "dirty" else ""
        if args[:2] == ("rev-parse", "HEAD"):
            return new_head if calls["committed"] else main
        if args[:2] == ("rev-parse", "--is-shallow-repository"):
            return "false"
        if args[:2] == ("rev-parse", "HEAD^"):
            return main if fault == "parent" else base
        if args[0] == "-c":
            calls["committed"] = True
        return ""

    def fake_remote(root: Path, branch: str) -> str:
        if branch == "main":
            calls["main"] += 1
            return "f" * 40 if fault == "wrong-main" or (fault == "main-advanced" and calls["main"] > 1) else main
        return "f" * 40 if fault == "witness" else new_head

    def fake_state(root: Path, series: str) -> str:
        calls["state"] += 1
        return "f" * 40 if fault == "state-advanced" and calls["state"] > 1 else base

    def fake_initialize(_: GenericReleaseQueue) -> GenericPublicationLedger:
        if fault == "exists-race":
            target.write_text("preexisting")
        return ledger

    monkeypatch.setattr(cli, "_state_git", fake_git)
    monkeypatch.setattr(cli, "_remote_state_head", fake_remote)
    monkeypatch.setattr(pre, "require_tracked_future_source", lambda *a: None)
    monkeypatch.setattr(pre, "verify_quiz_state_checkout", fake_state)
    monkeypatch.setattr(pre, "initialize_ledger", fake_initialize)
    if fault == "exclusive-race":
        original_open = Path.open

        def competing_open(path: Path, *args: Any, **kwargs: Any) -> Any:
            if path == target and args and args[0] == "x":
                path.write_text("competing writer", encoding="utf-8")
                raise FileExistsError(str(path))
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", competing_open)
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, release))
    preview = pre.QuizRegistrationPreview(
        activation["series_id"],
        "sha256:" + "0" * 64 if fault == "changed-release" else release.digest,
        main,
        release.items[0].scheduled_at,
    )
    monkeypatch.setattr(pre, "preview_future_quiz_registration", lambda **_: preview)
    with pytest.raises(ValueError, match=message):
        pre.register_future_quiz_protected(
            series_id=activation["series_id"],
            release_digest=release.digest,
            source_main_sha=main,
            activation_path=tmp_path / "active-series.json",
            state_checkout=state_dir,
            now=datetime(2026, 12, 20, tzinfo=UTC),
        )
    if fault == "exists-race":
        assert target.read_text() == "preexisting"
    if fault == "exclusive-race":
        assert target.read_text() == "competing writer"
        assert not calls["committed"]


def test_registration_cli_requires_exact_confirmation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from video_channel_manager import lordchrist_quiz_preflight as pre

    series = "lordchrist-quiz-series-05"
    digest = "sha256:" + "a" * 64
    args = [
        "--series-id",
        series,
        "--release-digest",
        digest,
        "--source-main-sha",
        "b" * 40,
        "--state-checkout",
        "/tmp/state",
        "--confirm",
    ]
    with pytest.raises(ValueError, match="confirmation differs"):
        pre.main([*args, "incorrect"])
    captured: list[dict[str, Any]] = []

    def fake_register(**kwargs: Any) -> str:
        captured.append(kwargs)
        return "c" * 40

    monkeypatch.setattr(pre, "register_future_quiz_protected", fake_register)
    assert pre.main([*args, f"REGISTER:@lordchrist:{series}:{digest}"]) == 0
    assert captured[0]["series_id"] == series
    assert captured[0]["release_digest"] == digest
    assert captured[0]["source_main_sha"] == "b" * 40
    assert captured[0]["activation_path"] == quiz.QUIZ_DIR / "active-series.json"
    assert captured[0]["state_checkout"] == Path("/tmp/state")
    assert captured[0]["now"].utcoffset().total_seconds() == 0
    assert json.loads(capsys.readouterr().out)["protected_state_sha"] == "c" * 40


@pytest.mark.parametrize("publication_id", ["lordchrist-quiz-s06-foreign", "lordchrist-quiz-s05-"])
def test_preflight_rejects_series_ids_that_cannot_be_recovered(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
    monkeypatch: pytest.MonkeyPatch,
    publication_id: str,
) -> None:
    args, _, release = ready
    altered = release.model_copy(
        update={"items": (release.items[0].model_copy(update={"publication_id": publication_id}), *release.items[1:])}
    )
    activation = json.loads(args["activation_path"].read_text())
    activation["release_digest"] = altered.digest
    args["activation_path"].write_text(json.dumps(activation))
    args["release_digest"] = altered.digest
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, altered))
    with pytest.raises(ValueError, match="release or target differs"):
        preflight_future_quiz(**args)


def _terminalize_ledger(path: Path) -> None:
    ledger = json.loads(path.read_text(encoding="utf-8"))
    for entry in ledger["entries"].values():
        entry["state"] = "skipped"
        entry["provider_effect"] = "impossible"
        entry["message_id"] = None
        entry["message_url"] = None
    path.write_text(json.dumps(ledger), encoding="utf-8")


def test_preflight_accepts_writer_prepared_state_pointer(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
) -> None:
    args, calls, _release = ready
    state_pointer = args["state_checkout"] / quiz.STATE_LEDGER_PREFIX / "active-series.json"
    state_pointer.parent.mkdir(parents=True, exist_ok=True)
    state_pointer.write_bytes(args["activation_path"].read_bytes())
    args["activation_path"] = state_pointer
    result = preflight_future_quiz(**args)
    assert result.series_id == args["series_id"]
    assert calls == ["review", "history"]


def test_resolve_activation_path_state_pointer_only_after_terminal(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import resolve_activation_path

    _args, _calls, _release = ready
    _activation, runtime, _ledger = future_data
    runtime_path = tmp_path / "series-05-runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    monkeypatch.setattr(quiz, "_select_future_series_runtime_path", lambda *_a: runtime_path)
    state_root = tmp_path / "state"
    ledger_path = state_root / quiz.series_ledger_relative_path("lordchrist-quiz-series-05")
    ledger_path.parent.mkdir(parents=True)
    ledger_path.write_text(json.dumps(_ledger), encoding="utf-8")
    state_pointer = state_root / quiz.STATE_LEDGER_PREFIX / "active-series.json"
    state_pointer.parent.mkdir(parents=True, exist_ok=True)
    state_pointer.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-quiz-activation",
                "schema_version": 1,
                "series_id": "lordchrist-quiz-series-06",
                "release_digest": "sha256:" + "b" * 64,
                "automatic_execution": True,
            }
        ),
        encoding="utf-8",
    )
    main_path = tmp_path / "active-series.json"
    assert resolve_activation_path(runtime=tmp_path, state_checkout=state_root) == main_path
    _terminalize_ledger(ledger_path)
    assert resolve_activation_path(runtime=tmp_path, state_checkout=state_root) == state_pointer
    state_pointer.unlink()
    assert resolve_activation_path(runtime=tmp_path, state_checkout=state_root) == main_path


def test_future_series_preparation_lifecycle(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import future_series_preparation

    args, _calls, release = ready
    _activation, runtime, _ledger = future_data
    runtime_path = tmp_path / "series-05-runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    monkeypatch.setattr(quiz, "_select_future_series_runtime_path", lambda *_a: runtime_path)
    state_root = args["state_checkout"]
    before = datetime(2026, 12, 20, tzinfo=UTC)
    assert future_series_preparation(state_checkout=state_root, now=before) is None
    ledger_path = state_root / quiz.series_ledger_relative_path("lordchrist-quiz-series-05")
    _terminalize_ledger(ledger_path)
    prep = future_series_preparation(state_checkout=state_root, now=before)
    assert prep is not None and prep["status"] == "prepare"
    assert prep["series_id"] == "lordchrist-quiz-series-06"
    assert prep["release_digest"] == release.digest
    assert prep["confirm"] == f"REGISTER:@lordchrist:lordchrist-quiz-series-06:{release.digest}"
    blocked = future_series_preparation(state_checkout=state_root, now=release.items[0].scheduled_at)
    assert blocked is not None and blocked["status"] == "blocked"
    successor_ledger = state_root / quiz.series_ledger_relative_path("lordchrist-quiz-series-06")
    successor_ledger.parent.mkdir(parents=True, exist_ok=True)
    successor_ledger.write_text("{}", encoding="utf-8")
    assert future_series_preparation(state_checkout=state_root, now=before) is None


def test_quiz_workflow_prepares_successor_under_writer_lock() -> None:
    text = (Path(__file__).resolve().parents[1] / ".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text(
        encoding="utf-8"
    )
    assert text.count("resolve_activation_path") >= 2
    assert 'future_series_preparation(state_checkout=Path(".state/lordchrist")' in text
    assert "Prepare exact future quiz successor after predecessor terminal (no poll)" in text
    assert "python -m video_channel_manager.lordchrist_quiz_preflight" in text
    assert "group: lordchrist-telegram-publisher" in text


def test_successor_preparation_edge_branches(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import (
        activation_pointer_bytes,
        future_series_preparation,
        resolve_activation_path,
    )

    payload = json.loads(activation_pointer_bytes("lordchrist-quiz-series-06", "sha256:" + "c" * 64))
    assert payload["series_id"] == "lordchrist-quiz-series-06" and payload["automatic_execution"] is True
    args, _calls, release = ready
    _activation, runtime, _ledger = future_data
    runtime_path = tmp_path / "series-05-runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    state_root = args["state_checkout"]
    before = datetime(2026, 12, 20, tzinfo=UTC)
    ledger_path = state_root / quiz.series_ledger_relative_path("lordchrist-quiz-series-05")
    _terminalize_ledger(ledger_path)

    def broken_select(*_a: Any) -> Path:
        raise RuntimeError("runtime selection unavailable")

    monkeypatch.setattr(quiz, "_select_future_series_runtime_path", broken_select)
    assert future_series_preparation(state_checkout=state_root, now=before) is None
    monkeypatch.setattr(quiz, "_select_future_series_runtime_path", lambda *_a: runtime_path)
    with pytest.raises(ValueError, match="timezone-aware"):
        future_series_preparation(state_checkout=state_root, now=datetime(2026, 12, 20))

    def broken_bundle(_series: Any) -> None:
        raise ValueError("no bundle")

    monkeypatch.setattr(quiz, "_load_series_bundle", broken_bundle)
    prep = future_series_preparation(state_checkout=state_root, now=before)
    assert prep is not None and prep["status"] == "blocked" and "bundle unavailable" in prep["reason"]
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _s: (None, release))

    def reject_history(*_a: Any) -> None:
        raise ValueError("history nope")

    monkeypatch.setattr(quiz, "check_future_quiz_history", reject_history)
    prep = future_series_preparation(state_checkout=state_root, now=before)
    assert prep is not None and prep["status"] == "blocked" and "history check failed" in prep["reason"]
    args["activation_path"].write_text("not json", encoding="utf-8")
    assert future_series_preparation(state_checkout=state_root, now=before) is None
    assert resolve_activation_path(runtime=tmp_path, state_checkout=state_root) == args["activation_path"]


def test_future_series_preparation_series_99_blocked(
    ready: tuple[dict[str, Any], list[str], GenericReleaseQueue],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import future_series_preparation

    args, _calls, _release = ready
    _activation, runtime, ledger = future_data
    runtime_path = tmp_path / "series-05-runtime.json"
    runtime_path.write_text(json.dumps(runtime), encoding="utf-8")
    monkeypatch.setattr(quiz, "_select_future_series_runtime_path", lambda *_a: runtime_path)
    pointer = json.loads(args["activation_path"].read_text(encoding="utf-8"))
    pointer["series_id"] = "lordchrist-quiz-series-99"
    args["activation_path"].write_text(json.dumps(pointer), encoding="utf-8")
    ledger99 = args["state_checkout"] / quiz.series_ledger_relative_path("lordchrist-quiz-series-99")
    ledger99.parent.mkdir(parents=True, exist_ok=True)
    ledger99.write_text(json.dumps(ledger), encoding="utf-8")
    _terminalize_ledger(ledger99)
    prep = future_series_preparation(state_checkout=args["state_checkout"], now=datetime(2026, 12, 20, tzinfo=UTC))
    assert prep is not None and prep["status"] == "blocked" and "series 99" in prep["reason"]


def test_require_tracked_future_source_state_pointer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from video_channel_manager import telegram_multichannel_cli as multichannel_cli
    from video_channel_manager.lordchrist_quiz_preflight import (
        _state_activation_path,
        require_tracked_future_source,
    )

    runtime = tmp_path / "runtime"
    state_root = tmp_path / "state"
    monkeypatch.setattr(quiz, "QUIZ_DIR", runtime)
    monkeypatch.setattr(quiz, "ARCHIVED_QUIZ_DIR", runtime / "archived-old-queues")
    profile_path = runtime / "profile.json"
    binding_path = runtime / "binding.json"
    monkeypatch.setattr(quiz, "PROFILE_PATH", profile_path)
    monkeypatch.setattr(quiz, "BINDING_PATH", binding_path)
    series_id = "lordchrist-quiz-series-06"
    for path in (
        runtime / "active-series.json",
        quiz.series_spec_path(series_id),
        quiz.series_runtime_path(series_id),
        runtime / f"{series_id}-editorial-signoff.json",
        profile_path,
        binding_path,
        quiz.spec_path("lordchrist-quiz-book-without-gods-name"),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}", encoding="utf-8")
    state_pointer = _state_activation_path(state_root)
    state_pointer.parent.mkdir(parents=True, exist_ok=True)
    state_pointer.write_text("{}", encoding="utf-8")
    tracked: set[str] = set()

    def fake_state_git(root: Path, *args: str) -> str:
        relative = args[-1]
        return f"H {relative}" if relative in tracked else ""

    monkeypatch.setattr(multichannel_cli, "_state_git", fake_state_git)
    relative = quiz.STATE_LEDGER_PREFIX + "/active-series.json"
    tracked.add(relative)
    for path in (
        runtime / "active-series.json",
        quiz.series_spec_path(series_id),
        quiz.series_runtime_path(series_id),
        runtime / f"{series_id}-editorial-signoff.json",
        profile_path,
        binding_path,
        quiz.spec_path("lordchrist-quiz-book-without-gods-name"),
    ):
        tracked.add(path.absolute().relative_to(runtime.absolute()).as_posix())
    require_tracked_future_source(runtime, series_id, state_pointer, state_root)
    tracked.discard(relative)
    with pytest.raises(ValueError, match="quiz state activation pointer"):
        require_tracked_future_source(runtime, series_id, state_pointer, state_root)


def test_registration_helpers_reject_non_future_series(tmp_path: Path) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import (
        _require_pristine_future_registration,
        require_tracked_future_source,
    )

    with pytest.raises(ValueError, match="exact future series"):
        require_tracked_future_source(tmp_path, "lordchrist-quiz-series-04", tmp_path / "active.json")
    with pytest.raises(ValueError, match="exact future series"):
        _require_pristine_future_registration(tmp_path, "lordchrist-quiz-series-04")


def test_local_quiz_dispatch_cache_path_is_narrow(tmp_path: Path) -> None:
    from video_channel_manager.lordchrist_quiz_preflight import _is_local_quiz_dispatch_cache_file

    directory = "content/telegram/lordchrist/quiz/.lordchrist-quiz-series-06-ledger.json.dispatch-claims"
    claim = f"{directory}/{'a' * 64}.json"
    outcome = f"{directory}/{'b' * 64}.outcome.json"
    assert _is_local_quiz_dispatch_cache_file(tmp_path, claim)
    assert _is_local_quiz_dispatch_cache_file(tmp_path, outcome)
    assert not _is_local_quiz_dispatch_cache_file(tmp_path, f"/tmp/{claim}")
    assert not _is_local_quiz_dispatch_cache_file(tmp_path, f"../{claim}")
    assert not _is_local_quiz_dispatch_cache_file(tmp_path, "content/telegram/lordchrist/quiz/other.json")
    assert not _is_local_quiz_dispatch_cache_file(tmp_path, f"{directory}/not-a-claim.json")
    assert not _is_local_quiz_dispatch_cache_file(tmp_path, f"{directory}/extra/{'a' * 64}.json")
