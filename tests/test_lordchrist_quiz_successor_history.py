from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_quiz as q
from video_channel_manager.telegram_multichannel_state import GenericLedgerEntry, GenericPublicationLedger, save_ledger


@pytest.fixture
def historical_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, object]:
    ids = ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5)]
    s04 = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-04"))
    monkeypatch.setattr(q, "select_series04_runtime", lambda _: q.series_runtime_path("lordchrist-quiz-series-04"))
    for old_id in ids:
        path = q.runtime_path(old_id) if old_id.endswith("city-of-palms") else q.series_runtime_path(old_id)
        old = q.load_quiz_release(path)
        entries = {}
        for i, item in enumerate(old.items):
            state = "skipped" if old_id.endswith("04") else "pending"
            entry = GenericLedgerEntry(
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
                state=state,
            )
            if old_id.endswith("04") and i == 0:
                now = datetime(2026, 12, 1, tzinfo=UTC)
                entry = GenericLedgerEntry(
                    publication_id=item.publication_id,
                    provider_payload_sha256=item.payload.provider_payload_sha256,
                    state="published",
                    provider_effect="verified",
                    intent_id="i" * 20,
                    dispatch_mode="scheduled",
                    workflow_run_id="1",
                    workflow_run_attempt="1",
                    github_sha="a" * 40,
                    github_workflow_sha="b" * 40,
                    attempted_at_utc=now,
                    published_at_utc=now,
                    message_id=123,
                    message_url=f"https://t.me/{old.channel_username.removeprefix('@')}/123",
                    actual_chat_id=old.chat_id,
                    actual_chat_username=old.channel_username.removeprefix("@"),
                    bot_id=old.bot_id,
                    bot_username=old.bot_username,
                )
            entries[item.publication_id] = entry
        ledger = GenericPublicationLedger(
            schema_name="video-channel-manager.telegram-generic-publication-ledger",
            schema_version=1,
            release_digest=old.digest,
            release_id=old.release_id,
            project_key=old.project_key,
            channel_username=old.channel_username,
            profile_sha256=old.profile_sha256,
            entries=entries,
        )
        dest = tmp_path / f"{q.STATE_LEDGER_PREFIX}/{old_id}-ledger.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        save_ledger(dest, ledger)
    items = []
    for i, item in enumerate(s04.items):
        pid = f"lordchrist-quiz-s05-test-{i}"
        payload = item.payload.model_copy(
            update={"publication_id": pid, "question": f"Какой новый тестовый вопрос номер {i}?"}
        )
        items.append(item.model_copy(update={"publication_id": pid, "payload": payload}))
    successor = s04.model_copy(update={"release_id": "lordchrist-quiz-series-05-v1", "items": tuple(items)})
    return tmp_path, successor


def test_history_accepts_fresh_questions_without_terminalizing_retired_holds(
    historical_state: tuple[Path, object],
) -> None:
    state, successor = historical_state
    q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


def test_history_rejects_replayed_question_under_new_id(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    old = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-04"))
    first = successor.items[0]  # type: ignore[attr-defined]
    repeat = first.model_copy(
        update={"payload": first.payload.model_copy(update={"question": old.items[0].payload.question.upper()})}
    )
    candidate = successor.model_copy(update={"items": (repeat, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="repeats a published question"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", candidate, state)


def test_history_missing_ledger_fails_closed(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    (state / f"{q.STATE_LEDGER_PREFIX}/lordchrist-quiz-series-02-ledger.json").unlink()
    with pytest.raises(ValueError, match="historical ledger unavailable"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


def test_history_requires_terminal_immediate_predecessor(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    path = state / f"{q.STATE_LEDGER_PREFIX}/lordchrist-quiz-series-04-ledger.json"
    release = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-04"))
    ledger = q.load_ledger(path, release)
    item = release.items[1]
    ledger.entries[item.publication_id] = GenericLedgerEntry(
        publication_id=item.publication_id, provider_payload_sha256=item.payload.provider_payload_sha256
    )
    save_ledger(path, ledger)
    with pytest.raises(ValueError, match="predecessor is not terminal"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


def test_history_blocks_unknown_effect(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    path = state / f"{q.STATE_LEDGER_PREFIX}/lordchrist-quiz-series-03-ledger.json"
    release = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-03"))
    ledger = q.load_ledger(path, release)
    item = release.items[0]
    now = datetime(2026, 12, 1, tzinfo=UTC)
    ledger.entries[item.publication_id] = GenericLedgerEntry(
        publication_id=item.publication_id,
        provider_payload_sha256=item.payload.provider_payload_sha256,
        state="unknown",
        provider_effect="may_exist",
        intent_id="i" * 20,
        dispatch_mode="scheduled",
        workflow_run_id="1",
        workflow_run_attempt="1",
        github_sha="a" * 40,
        github_workflow_sha="b" * 40,
        attempted_at_utc=now,
        actual_chat_id=release.chat_id,
        actual_chat_username=release.channel_username.removeprefix("@"),
        bot_id=release.bot_id,
        bot_username=release.bot_username,
    )
    save_ledger(path, ledger)
    with pytest.raises(ValueError, match="unresolved provider effect"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


def test_future_history_utility_does_not_open_execution_hold(historical_state: tuple[Path, object]) -> None:
    from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold, require_execution_not_held

    _, successor = historical_state
    with pytest.raises(EditorialExecutionHold):
        require_execution_not_held(successor)  # type: ignore[arg-type]


def test_history_check_cli_is_read_only_and_grants_no_authority(
    historical_state: tuple[Path, object], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    state, successor = historical_state

    def fake_bundle(series_id: str, release_version: int = 1):
        spec = q.load_quiz_series(q.series_spec_path(series_id))
        if series_id == "lordchrist-quiz-series-05":
            return spec, successor
        return spec, q.load_quiz_release(q.series_runtime_path(series_id))

    monkeypatch.setattr(q, "_load_series_bundle", fake_bundle)
    before = {path: path.read_bytes() for path in state.rglob("*.json")}
    q.main(["check-series-history", "--series-id", "lordchrist-quiz-series-05", "--state-checkout", str(state)])
    assert "does not authorize publication" in capsys.readouterr().out
    assert {path: path.read_bytes() for path in state.rglob("*.json")} == before


def test_history_rejects_invalid_series_and_unbound_target(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    with pytest.raises(ValueError, match="exact future series"):
        q.check_future_quiz_history("lordchrist-quiz-series-04", successor, state)  # type: ignore[arg-type]
    unbound = successor.model_copy(update={"chat_id": None})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="exact target binding"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", unbound, state)


def test_history_rejects_duplicate_questions_and_old_publication_id(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    first, second, *tail = successor.items  # type: ignore[attr-defined]
    second = second.model_copy(
        update={"payload": second.payload.model_copy(update={"question": first.payload.question.upper()})}
    )
    repeated = successor.model_copy(update={"items": (first, second, *tail)})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="repeats a question"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", repeated, state)
    old = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-04"))
    first = first.model_copy(update={"publication_id": old.items[0].publication_id})
    repeated = successor.model_copy(update={"items": (first, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="historical publication identity"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", repeated, state)


def test_history_rejects_wrong_target_and_non_quiz(historical_state: tuple[Path, object]) -> None:
    state, successor = historical_state
    foreign = successor.model_copy(update={"chat_id": -99999999})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="differs from the exact channel"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", foreign, state)
    first = successor.items[0]  # type: ignore[attr-defined]
    first = first.model_copy(update={"payload": first.payload.model_copy(update={"poll_type": "regular"})})
    invalid = successor.model_copy(update={"items": (first, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="native quiz payloads"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", invalid, state)


def test_history_rejects_another_release_masquerading_as_historical_slot(
    historical_state: tuple[Path, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, successor = historical_state
    original = q.load_quiz_release
    displaced = q.series_runtime_path("lordchrist-quiz-series-02")
    swapped = original(q.series_runtime_path("lordchrist-quiz-series-01"))
    monkeypatch.setattr(q, "load_quiz_release", lambda path: swapped if path == displaced else original(path))
    with pytest.raises(ValueError, match="differs from the exact channel"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


@pytest.mark.parametrize("series", ["01", "02", "03", "04"])
def test_history_rejects_held_or_skipped_question_repackaged_as_new(
    historical_state: tuple[Path, object], series: str
) -> None:
    state, successor = historical_state
    old = q.load_quiz_release(q.series_runtime_path(f"lordchrist-quiz-series-{series}"))
    # In the fixture S01–S03 are pending/HOLD; S04 index 1 is skipped.
    # S01 index 0 duplicates the retired one-off and is tested separately.
    item = old.items[1 if series in {"01", "04"} else 0]
    assert isinstance(item.payload, q.GenericPollPayload)
    first = successor.items[0]  # type: ignore[attr-defined]
    repeated = first.model_copy(
        update={"payload": first.payload.model_copy(update={"question": item.payload.question.upper()})}
    )
    candidate = successor.model_copy(update={"items": (repeated, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="held or skipped historical question"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", candidate, state)


def test_history_rejects_retired_one_off_without_inventing_ledger(
    historical_state: tuple[Path, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, successor = historical_state
    retired_id = "lordchrist-quiz-book-without-gods-name"
    retired = q.load_quiz_spec(q.spec_path(retired_id))
    first = successor.items[0]  # type: ignore[attr-defined]
    repeated = first.model_copy(
        update={"payload": first.payload.model_copy(update={"question": retired.question.upper()})}
    )
    candidate = successor.model_copy(update={"items": (repeated, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="retired one-off"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", candidate, state)
    assert not (state / f"{q.STATE_LEDGER_PREFIX}/{retired_id}-ledger.json").exists()
    reused_id = first.model_copy(update={"publication_id": retired_id})
    candidate = successor.model_copy(update={"items": (reused_id, *successor.items[1:])})  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match="retired one-off"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", candidate, state)
    original_path = q.spec_path(retired_id)
    link = state / "redirected.json"
    link.symlink_to(original_path)
    monkeypatch.setattr(q, "spec_path", lambda _: link)
    with pytest.raises(ValueError, match="retired quiz source unavailable"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]
    monkeypatch.setattr(q, "spec_path", lambda _: state / "missing.json")
    with pytest.raises(ValueError, match="retired quiz source unavailable"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]
    monkeypatch.setattr(q, "spec_path", lambda _: original_path)
    monkeypatch.setattr(q, "load_quiz_spec", lambda _: retired.model_copy(update={"publication_id": "other"}))
    with pytest.raises(ValueError, match="retired quiz source identity differs"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]


def test_history_rejects_non_native_historical_item(
    historical_state: tuple[Path, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    state, successor = historical_state
    original = q.load_quiz_release
    replaced_path = q.series_runtime_path("lordchrist-quiz-series-01")
    old = original(replaced_path)
    first = old.items[0].model_copy(
        update={"payload": old.items[0].payload.model_copy(update={"poll_type": "regular"})}
    )
    changed = old.model_copy(update={"items": (first, *old.items[1:])})
    monkeypatch.setattr(q, "load_quiz_release", lambda path: changed if path == replaced_path else original(path))
    # Avoid recalculating the frozen historical digest in this synthetic fixture.
    from video_channel_manager.telegram_multichannel_state import load_ledger as old_load

    monkeypatch.setattr(
        q,
        "load_ledger",
        lambda path, release: (
            old_load(path, old) if path.name.endswith("series-01-ledger.json") else old_load(path, release)
        ),
    )
    with pytest.raises(ValueError, match="historical item is not a native quiz"):
        q.check_future_quiz_history("lordchrist-quiz-series-05", successor, state)  # type: ignore[arg-type]
