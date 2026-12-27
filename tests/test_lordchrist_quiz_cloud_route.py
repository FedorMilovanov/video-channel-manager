from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from scripts import lordchrist_cloud_dispatch as cd
from tests.test_lordchrist_cloud_dispatch import FakeGitHubClient, _b64_content, _lane
from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_state import GenericLedgerEntry, GenericPublicationLedger
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import load_target_binding


@pytest.fixture
def future_data(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    # Synthetic future authority is used only by selector tests, never production.
    monkeypatch.setattr(cd, "require_execution_not_held", lambda _: None)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    original = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    items = tuple(
        item.model_copy(
            update={
                "publication_id": f"lordchrist-quiz-s05-test-{i}",
                "scheduled_at": datetime(2026, 12, 23, 10, tzinfo=UTC) + timedelta(days=2 * i),
            }
        )
        for i, item in enumerate(original.items)
    )
    series = original.model_copy(update={"series_id": "lordchrist-quiz-series-05", "items": items})
    monkeypatch.setattr(quiz, "_requires_default_trainer_cta", lambda *_: False)
    candidate = quiz.build_series_candidate(profile, series, binding)
    release = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="test only",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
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
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quiz-activation",
        "schema_version": 1,
        "series_id": series.series_id,
        "release_digest": release.digest,
        "automatic_execution": True,
    }
    return activation, release.model_dump(mode="json"), ledger.model_dump(mode="json")


class QuizClient(FakeGitHubClient):
    def __init__(self, data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]) -> None:
        super().__init__()
        self.activation, self.runtime, self.ledger = data

    def get_json(self, path: str) -> Any:
        if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
            return _b64_content(self.activation)
        if path.startswith(f"contents/{cd.QUIZ_DIRECTORY}/lordchrist-quiz-series-05-runtime.json?"):
            return _b64_content(self.runtime)
        if path.startswith(f"contents/{cd.QUIZ_DIRECTORY}/lordchrist-quiz-series-05-ledger.json?"):
            return _b64_content(self.ledger)
        if path.startswith(f"actions/workflows/{cd.QUIZ_WORKFLOW}/runs?"):
            return {"workflow_runs": [{"status": "completed"}]}
        return super().get_json(path)


def test_future_quiz_due_exact_dispatch_and_local_no_replay(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    dry = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=False)
    assert _lane(dry, "quiz")["publication_id"] == "lordchrist-quiz-s05-test-0"
    assert cd._report_exit_code(dry, expected_mode="dry-run") == 0
    assert client.dispatches == []
    sent = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
    assert cd._report_exit_code(sent, expected_mode="dispatch") == 0
    assert _lane(sent, "quiz")["dispatched"] is True
    assert client.dispatches[0][0] == cd.QUIZ_WORKFLOW
    assert (
        client.dispatches[0][1]["confirm"]
        == "PUBLISH-SLOT:@lordchrist:lordchrist-quiz-series-05:lordchrist-quiz-s05-test-0"
    )
    repeated = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
    assert _lane(repeated, "quiz")["reason"] == "already_dispatched_in_local_journal"
    assert len(client.dispatches) == 1


def test_future_quiz_never_catches_up_or_uses_unbound_release(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    for now, reason in [
        (datetime(2026, 12, 23, 9, 59, tzinfo=UTC), "publication_not_due"),
        (datetime(2026, 12, 23, 16, 0, tzinfo=UTC), "publication_too_stale"),
    ]:
        report = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
        assert _lane(report, "quiz")["reason"] == reason
    client.activation["release_digest"] = "sha256:" + "0" * 64
    report = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 23, 10, 5, tzinfo=UTC), state_dir=tmp_path, execute=True
    )
    assert _lane(report, "quiz")["reason"] == "future_series_release_mismatch"
    assert client.dispatches == []


def test_future_quiz_timeout_is_not_replayed(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    calls: list[str] = []

    def lost(workflow: str, inputs: dict[str, str]) -> int:
        calls.append(workflow)
        raise TimeoutError("simulated lost response")

    client.dispatch_workflow = lost  # type: ignore[method-assign, assignment]
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    assert (
        _lane(cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True), "quiz")["action"]
        == "dispatch_failed_no_retry"
    )
    assert (
        _lane(cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True), "quiz")["reason"]
        == "uncertain_dispatch_intent_requires_reconcile"
    )
    assert calls == [cd.QUIZ_WORKFLOW]


def test_future_quiz_ambiguous_effect_blocks_all_dispatch(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    key = next(iter(client.ledger["entries"]))
    entry = client.ledger["entries"][key]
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
            "actual_chat_id": client.runtime["chat_id"],
            "actual_chat_username": client.runtime["channel_username"].removeprefix("@"),
            "bot_id": client.runtime["bot_id"],
            "bot_username": client.runtime["bot_username"],
        }
    )
    report = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 23, 10, 5, tzinfo=UTC), state_dir=tmp_path, execute=True
    )
    assert _lane(report, "quiz")["reason"] == "unresolved_quiz_effect_requires_reconcile"
    assert client.dispatches == []


def test_future_quiz_rejects_unauthorized_or_changed_activation(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    for key, value in (
        ("automatic_execution", False),
        ("series_id", "lordchrist-quiz-series-04"),
        ("schema_version", True),
    ):
        original = client.activation[key]
        client.activation[key] = value
        assert (
            _lane(cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True), "quiz")["action"]
            == "blocked"
        )
        client.activation[key] = original
    assert client.dispatches == []


def test_future_quiz_dispatch_is_bound_to_reviewed_snapshot(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    report = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 23, 10, 5, tzinfo=UTC), state_dir=tmp_path, execute=False
    )
    inputs = _lane(report, "quiz")["inputs"]
    assert inputs["source_main_sha"] == client.main_sha
    assert inputs["release_digest"] == client.activation["release_digest"]
    assert client.dispatches == []


def test_future_quiz_missing_writer_or_forbidden_activation_never_dispatches(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    import urllib.error
    from email.message import Message

    client = QuizClient(future_data)
    previous = client.get_json

    def missing_writer(path: str) -> Any:
        if path.startswith(f"actions/workflows/{cd.QUIZ_WORKFLOW}/runs?"):
            raise urllib.error.HTTPError(path, 404, "not found", Message(), None)
        return previous(path)

    client.get_json = missing_writer  # type: ignore[method-assign]
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
    assert _lane(report, "quiz")["action"] == "evidence_unknown"
    assert client.dispatches == []

    def forbidden(path: str) -> Any:
        if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 403, "forbidden", Message(), None)
        return previous(path)

    client.get_json = forbidden  # type: ignore[method-assign]
    report = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
    assert _lane(report, "quiz")["action"] == "evidence_unknown"
    assert client.dispatches == []


def test_future_quiz_active_shared_workflow_is_not_dispatched_again(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    client = QuizClient(future_data)
    previous = client.get_json

    def active(path: str) -> Any:
        if path.startswith(f"actions/workflows/{cd.QUIZ_WORKFLOW}/runs?"):
            return {"workflow_runs": [{"status": "in_progress"}]}
        return previous(path)

    client.get_json = active  # type: ignore[method-assign]
    report = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 23, 10, 5, tzinfo=UTC), state_dir=tmp_path, execute=True
    )
    assert _lane(report, "quiz")["reason"] == "workflow_run_active"
    assert cd._report_exit_code(report, expected_mode="dispatch") == 0
    assert client.dispatches == []


def test_real_future_hold_prevents_cloud_dispatch_and_journal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    from video_channel_manager.telegram_editorial_hold import require_execution_not_held

    monkeypatch.setattr(cd, "require_execution_not_held", require_execution_not_held)
    client = QuizClient(future_data)
    result = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 23, 10, 5, tzinfo=UTC), state_dir=tmp_path, execute=True
    )
    assert _lane(result, "quiz")["reason"] == "quiz_execution_held"
    assert client.dispatches == []


def test_future_quiz_supports_v2_runtime_when_ledger_activated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cd, "require_execution_not_held", lambda _: None)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    original = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    items = tuple(
        item.model_copy(
            update={
                "publication_id": f"lordchrist-quiz-s05-test-{i}",
                "scheduled_at": datetime(2026, 12, 23, 10, tzinfo=UTC) + timedelta(days=2 * i),
            }
        )
        for i, item in enumerate(original.items)
    )
    series = original.model_copy(update={"series_id": "lordchrist-quiz-series-05", "items": items})
    monkeypatch.setattr(quiz, "_requires_default_trainer_cta", lambda *_: False)
    candidate = quiz.build_series_candidate(profile, series, binding, release_version=2)
    release = authorize_release_candidate(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="test only",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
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
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quiz-activation",
        "schema_version": 1,
        "series_id": series.series_id,
        "release_digest": release.digest,
        "automatic_execution": True,
    }

    class V2Client(QuizClient):
        def get_json(self, path: str) -> Any:
            if path.startswith(f"contents/{cd.QUIZ_DIRECTORY}/lordchrist-quiz-series-05-v2-runtime.json?"):
                return _b64_content(self.runtime)
            return super().get_json(path)

    client = V2Client((activation, release.model_dump(mode="json"), ledger.model_dump(mode="json")))
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=False)
    assert _lane(report, "quiz")["action"] == "dispatch"
    assert _lane(report, "quiz")["publication_id"] == "lordchrist-quiz-s05-test-0"

    # Unknown release_id in ledger still fails closed.
    bad_ledger = {**ledger.model_dump(mode="json"), "release_id": "lordchrist-quiz-series-05-v3"}
    bad_client = V2Client((activation, release.model_dump(mode="json"), bad_ledger))
    bad_report = cd.evaluate_and_dispatch(bad_client, now_utc=now, state_dir=tmp_path, execute=False)
    assert _lane(bad_report, "quiz")["reason"] == "future_series_release_mismatch"


def test_future_quiz_state_successor_pointer_selected_after_terminal(
    tmp_path: Path, future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]]
) -> None:
    activation, runtime, ledger = future_data
    terminal_ledger = copy.deepcopy(ledger)
    for entry in terminal_ledger["entries"].values():
        entry["state"] = "skipped"
        entry["provider_effect"] = "impossible"
    profile = load_channel_profile(quiz.PROFILE_PATH)
    binding = load_target_binding(quiz.BINDING_PATH, profile)
    original = quiz.load_quiz_series(quiz.series_spec_path("lordchrist-quiz-series-04"))
    items06 = tuple(
        item.model_copy(
            update={
                "publication_id": f"lordchrist-quiz-s06-test-{i}",
                "scheduled_at": datetime(2026, 12, 23, 10, tzinfo=UTC) + timedelta(days=2 * i),
            }
        )
        for i, item in enumerate(original.items)
    )
    series06 = original.model_copy(update={"series_id": "lordchrist-quiz-series-06", "items": items06})
    candidate06 = quiz.build_series_candidate(profile, series06, binding)
    release06 = authorize_release_candidate(
        candidate06,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate06.candidate_digest(),
        reviewed_by="test only",
        reviewed_at=datetime(2026, 12, 20, tzinfo=UTC),
    )
    runtime06 = release06.model_dump(mode="json")
    ledger06 = GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release06.digest,
        release_id=release06.release_id,
        project_key=release06.project_key,
        channel_username=release06.channel_username,
        profile_sha256=release06.profile_sha256,
        entries={
            item.publication_id: GenericLedgerEntry(
                publication_id=item.publication_id, provider_payload_sha256=item.payload.provider_payload_sha256
            )
            for item in release06.items
        },
    ).model_dump(mode="json")
    activation06 = {**activation, "series_id": "lordchrist-quiz-series-06", "release_digest": release06.digest}

    class SuccessorQuizClient(QuizClient):
        def get_json(self, path: str) -> Any:
            if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
                if f"ref={cd.STATE_BRANCH}" in path:
                    return _b64_content(activation06)
                return _b64_content(self.activation)
            if path.startswith(f"contents/{cd.QUIZ_DIRECTORY}/lordchrist-quiz-series-06-runtime.json?"):
                return _b64_content(runtime06)
            if path.startswith(f"contents/{cd.QUIZ_DIRECTORY}/lordchrist-quiz-series-06-ledger.json?"):
                return _b64_content(ledger06)
            return super().get_json(path)

    client = SuccessorQuizClient((activation, runtime, terminal_ledger))
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
    sent = cd.evaluate_and_dispatch(client, now_utc=now, state_dir=tmp_path, execute=True)
    assert cd._report_exit_code(sent, expected_mode="dispatch") == 0
    assert _lane(sent, "quiz")["publication_id"] == "lordchrist-quiz-s06-test-0"
    assert client.dispatches[0][1]["series_id"] == "lordchrist-quiz-series-06"
    assert client.dispatches[0][1]["release_digest"] == release06.digest
