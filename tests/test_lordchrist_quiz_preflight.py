from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.test_lordchrist_quiz_cloud_route import future_data as future_data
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
    activation_path = tmp_path / "activation.json"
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
