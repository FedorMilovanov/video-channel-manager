from __future__ import annotations

import base64
import json
import os
import urllib.error
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_cloud_dispatch as cd
from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue, sha256_prefixed

ROOT = Path(__file__).resolve().parents[1]
MSK = ZoneInfo("Europe/Moscow")
MAIN_SHA = "b" * 40


def _b64(payload: dict[str, Any]) -> dict[str, Any]:
    return {"encoding": "base64", "content": base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")}


def _lane(report: dict[str, Any], name: str) -> dict[str, Any]:
    return cast(dict[str, Any], next(row for row in report["lanes"] if row["lane"] == name))


def _track_directory_fsync(monkeypatch: pytest.MonkeyPatch, *, fail: bool = False) -> list[int]:
    if not hasattr(os, "O_DIRECTORY"):
        pytest.skip("directory fsync requires Linux O_DIRECTORY")
    real_open = os.open
    real_close = os.close
    real_fsync = os.fsync
    directory_fds: set[int] = set()
    synced: list[int] = []

    def tracking_open(path: str | os.PathLike[str], flags: int, mode: int = 0o777) -> int:
        fd = real_open(path, flags, mode)
        if flags & os.O_DIRECTORY:
            directory_fds.add(fd)
        return fd

    def tracking_fsync(fd: int) -> None:
        if fd in directory_fds:
            synced.append(fd)
            if fail:
                raise OSError("simulated directory fsync failure")
        real_fsync(fd)

    def tracking_close(fd: int) -> None:
        directory_fds.discard(fd)
        real_close(fd)

    monkeypatch.setattr(os, "open", tracking_open)
    monkeypatch.setattr(os, "fsync", tracking_fsync)
    monkeypatch.setattr(os, "close", tracking_close)
    return synced


class _RepoBackedClient:
    def __init__(
        self,
        *,
        quote_queue: dict[str, Any],
        quote_review: dict[str, Any],
        quote_ledger: dict[str, Any],
        charnock_calendar: dict[str, Any],
        quote_activation: dict[str, Any] | None = None,
        charnock_ledger: dict[str, Any] | None = None,
        dispatch_exc: Exception | None = None,
        state_dir: Path | None = None,
    ) -> None:
        self.quote_queue = quote_queue
        self.quote_review = quote_review
        self.quote_ledger = quote_ledger
        self.quote_activation = quote_activation
        self.charnock_calendar = charnock_calendar
        self.charnock_ledger = charnock_ledger or {"entries": {}}
        self.dispatch_exc = dispatch_exc
        self.state_dir = state_dir
        self.observed_pre_post_journal: dict[str, Any] | None = None
        self.dispatches: list[tuple[str, dict[str, str]]] = []

    def get_json(self, path: str) -> Any:
        if path == "git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": {"sha": MAIN_SHA, "type": "commit"}}
        if path.startswith(f"contents/{cd.QUOTE_V8_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
        if path.startswith(f"contents/{cd.QUOTE_V9_ACTIVATION_PATH}?"):
            # These fixtures exercise the v7/v8 lanes; hide the live v9 activation.
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
        for _chained_activation_path in (
            cd.QUOTE_V10_ACTIVATION_PATH,
            cd.QUOTE_V11_ACTIVATION_PATH,
            cd.QUOTE_V12_ACTIVATION_PATH,
            cd.QUOTE_V13_ACTIVATION_PATH,
        ):
            if path.startswith(f"contents/{_chained_activation_path}?"):
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
        if path.startswith(f"contents/{cd.QUOTE_ACTIVATION_PATH}?"):
            if self.quote_activation is None:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
            return _b64(self.quote_activation)
        if path.startswith(f"contents/{cd.QUOTE_QUEUE_PATH}?"):
            return _b64(self.quote_queue)
        if path.startswith(f"contents/{cd.QUOTE_REVIEW_PATH}?"):
            return _b64(self.quote_review)
        if path.startswith(f"contents/{cd.QUOTE_LEDGER_PATH}?"):
            return _b64(self.quote_ledger)
        if path.startswith(f"contents/{cd.CHARNOCK_CALENDAR_V4_PATH}?"):
            return _b64(self.charnock_calendar)
        if path.startswith(f"contents/{cd.CHARNOCK_LEDGER_PATH}?"):
            return _b64(self.charnock_ledger)
        if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "not found", Message(), None)
        if path.startswith("actions/workflows/"):
            return {"workflow_runs": [{"status": "completed"}]}
        raise AssertionError(f"unexpected GET {path}")

    def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
        if self.state_dir is not None:
            journal_path = self.state_dir / "cloud-dispatch-journal.json"
            self.observed_pre_post_journal = json.loads(journal_path.read_text(encoding="utf-8"))
        self.dispatches.append((workflow_file, inputs))
        if self.dispatch_exc is not None:
            raise self.dispatch_exc
        return 204


def _real_repo_client(**kwargs: Any) -> _RepoBackedClient:
    queue = json.loads((ROOT / cd.QUOTE_QUEUE_PATH).read_text(encoding="utf-8"))
    queue_model = QuoteBatchQueue.model_validate(queue)
    review = json.loads((ROOT / cd.QUOTE_REVIEW_PATH).read_text(encoding="utf-8"))
    charnock_cal = json.loads((ROOT / cd.CHARNOCK_CALENDAR_V4_PATH).read_text(encoding="utf-8"))
    legacy_queue = kwargs.pop("legacy_queue", False)
    quote_ledger = kwargs.pop("quote_ledger", None)
    if legacy_queue:
        if quote_ledger is None:
            raise ValueError("legacy queue fixture requires its explicit ledger")
        queue = {
            "posts": [{"sequence": post.sequence, "publication_id": post.publication_id} for post in queue_model.posts]
        }
        review = {"calendar": {"slots": review["calendar"]["slots"]}}
        quote_activation = None
    else:
        quote_activation = kwargs.pop("quote_activation", _batch_activation_payload(queue_model, review))
        if quote_ledger is None:
            quote_ledger = _batch_ledger_payload(queue_model)
    return _RepoBackedClient(
        quote_queue=queue,
        quote_review=review,
        quote_ledger=quote_ledger,
        charnock_calendar=charnock_cal,
        quote_activation=quote_activation,
        **kwargs,
    )


def test_real_repo_quote_batch_pending_impossible_dispatches_in_20_msk_slot(tmp_path: Path) -> None:
    client = _real_repo_client(state_dir=tmp_path)
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] == "dispatch"
    assert quote["dispatched"] is True
    assert quote["publication_id"] == "lordchrist-christmas-a01"
    assert quote["slot_key"] == "2026-12-20:evening"

    # Pre-POST durable intent must have been flushed before dispatch_workflow ran.
    assert client.observed_pre_post_journal is not None
    pre_record = client.observed_pre_post_journal["dispatches"][
        "quote-batch:lordchrist-christmas-a01:2026-12-20:evening"
    ]
    assert pre_record["status"] == "intent"

    post_journal = json.loads((tmp_path / "cloud-dispatch-journal.json").read_text(encoding="utf-8"))
    assert (
        post_journal["dispatches"]["quote-batch:lordchrist-christmas-a01:2026-12-20:evening"]["status"] == "dispatched"
    )


def test_active_v7_dispatch_honors_automatic_execution_flag(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _real_repo_client()
    assert client.quote_activation is not None
    activation = dict(client.quote_activation)
    activation["automatic_execution"] = False
    original_get_json = client.get_json

    def get_json(path: str) -> Any:
        if path.startswith(f"contents/{cd.QUOTE_ACTIVATION_PATH}?"):
            return _b64(activation)
        return original_get_json(path)

    monkeypatch.setattr(client, "get_json", get_json)
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == "v7_automatic_execution_disabled"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("mutation", "expected_action", "expected_reason"),
    [
        ("missing", "blocked", "v7_activation_missing"),
        ("queue-digest", "evidence_unknown", "invalid_v7_activation_or_ledger_binding"),
        ("review-digest", "evidence_unknown", "invalid_v7_activation_or_ledger_binding"),
    ],
)
def test_active_v7_dispatch_requires_exact_activation_binding(
    tmp_path: Path,
    mutation: str,
    expected_action: str,
    expected_reason: str,
) -> None:
    client = _real_repo_client()
    if mutation == "missing":
        client.quote_activation = None
    else:
        assert client.quote_activation is not None
        client.quote_activation["queue_digest" if mutation == "queue-digest" else "review_sha256"] = (
            "sha256:" + "0" * 64
        )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == expected_action
    assert quote["reason"] == expected_reason
    assert client.dispatches == []


@pytest.mark.parametrize(
    "mutation",
    ["queue-schema-version-bool", "ledger-schema-version-bool", "calendar-schema-version-bool", "provider-flag-int"],
)
def test_active_v7_dispatch_rejects_type_coerced_contract_fields(tmp_path: Path, mutation: str) -> None:
    client = _real_repo_client()
    if mutation == "queue-schema-version-bool":
        client.quote_queue["schema_version"] = True
    elif mutation == "ledger-schema-version-bool":
        client.quote_ledger["schema_version"] = True
    elif mutation == "calendar-schema-version-bool":
        client.quote_review["calendar"]["schema_version"] = True
        queue = QuoteBatchQueue.model_validate(client.quote_queue)
        client.quote_activation = _batch_activation_payload(queue, client.quote_review)
    elif mutation == "provider-flag-int":
        client.quote_queue["provider_writes_authorized"] = 0
    else:
        raise AssertionError(f"unsupported v7 mutation: {mutation}")
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "invalid_v7_release_contract_schema"
    assert client.dispatches == []


def test_v7_activation_cannot_be_bypassed_by_stripping_queue_version_markers(tmp_path: Path) -> None:
    client = _real_repo_client()
    for key in (
        "schema_name",
        "schema_version",
        "release_id",
        "predecessor_queue_digest",
        "predecessor_ledger_sha256",
        "provider_writes_authorized",
    ):
        client.quote_queue.pop(key, None)
    client.quote_activation = None
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == "v7_activation_missing"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("artifact", "marker"),
    [
        ("queue", "release_state"),
        ("post", "research_id"),
        ("review", "queue_digest"),
        ("review", "release_authorized"),
        ("review", "candidate_state"),
        ("calendar", "queue_digest"),
        ("ledger", "queue_digest"),
    ],
)
def test_v7_release_markers_cannot_fall_back_to_legacy_dispatch_without_activation(
    tmp_path: Path,
    artifact: str,
    marker: str,
) -> None:
    queue = QuoteBatchQueue.model_validate(json.loads((ROOT / cd.QUOTE_QUEUE_PATH).read_text(encoding="utf-8")))
    legacy_ledger = {"entries": _batch_ledger_payload(queue)["entries"]}
    client = _real_repo_client(legacy_queue=True, quote_ledger=legacy_ledger)
    if artifact == "queue":
        client.quote_queue[marker] = "provider_inert_candidate"
    elif artifact == "post":
        client.quote_queue["posts"][0][marker] = "lordchrist-research-001"
    elif artifact == "review":
        client.quote_review[marker] = "sha256:" + "a" * 64 if marker.endswith("digest") else "candidate"
    elif artifact == "calendar":
        client.quote_review["calendar"][marker] = "sha256:" + "a" * 64
    elif artifact == "ledger":
        client.quote_ledger[marker] = "sha256:" + "b" * 64
    else:
        raise AssertionError(f"unsupported artifact: {artifact}")
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == "v7_activation_missing"
    assert client.dispatches == []


def test_active_v7_dispatch_rejects_stray_may_exist_ledger_entry(tmp_path: Path) -> None:
    client = _real_repo_client()
    queue = QuoteBatchQueue.model_validate(client.quote_queue)
    stray_id = "lordchrist-stray-may-exist"
    stray_entry = _batch_ledger_entry(queue.posts[0], {"state": "unknown"})
    stray_entry["publication_id"] = stray_id
    assert client.quote_ledger is not None
    client.quote_ledger["entries"][stray_id] = stray_entry
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "invalid_v7_activation_or_ledger_binding"
    assert client.dispatches == []


def test_earlier_same_day_quote_does_not_block_planned_later_slot_but_same_slot_or_cap_does(tmp_path: Path) -> None:
    queue = {
        "posts": [
            {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
            {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
        ]
    }
    review = {
        "calendar": {
            "slots": [
                {"scheduled_on": "2026-12-20", "slot": "morning", "publication_id": "lordchrist-christmas-a01"},
                {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"},
            ]
        }
    }
    # A01 was published in 10:05 MSK (07:05 UTC) morning slot; A47 is still pending/impossible for 20:00 MSK evening.
    ledger = {
        "entries": {
            "lordchrist-christmas-a01": {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "scheduled_slot": "morning",
                "message_id": 1662,
                "published_at_utc": "2026-12-20T07:05:00+00:00",
            },
            "lordchrist-christmas-a47": {
                "state": "pending",
                "provider_effect": "impossible",
                "intent_id": None,
                "attempted_at_utc": None,
                "published_at_utc": None,
            },
        }
    }
    client = _RepoBackedClient(
        quote_queue=queue,
        quote_review=review,
        quote_ledger=ledger,
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    evening = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path / "ok", execute=True)
    assert _lane(report, "quote-batch")["action"] == "dispatch"
    assert _lane(report, "quote-batch")["publication_id"] == "lordchrist-christmas-a47"
    assert _lane(report, "quote-batch")["dispatched"] is True

    # Open midday slot with no calendar entry must noop cleanly.
    midday = datetime(2026, 12, 20, 15, 5, tzinfo=MSK).astimezone(UTC)
    midday_report = cd.evaluate_and_dispatch(client, now_utc=midday, state_dir=tmp_path / "midday", execute=True)
    assert _lane(midday_report, "quote-batch")["reason"] == "no_quote_planned_for_slot"

    # Midnight boundary: 2026-12-19T21:05:00Z is 2026-12-20 00:05 MSK (belongs to 2026-12-20 Moscow date!).
    capped_ledger = {
        "entries": {
            "lordchrist-christmas-q1": {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "scheduled_slot": "morning",
                "message_id": 1664,
                "published_at_utc": "2026-12-19T21:05:00+00:00",
            },
            "lordchrist-christmas-q2": {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "scheduled_slot": "midday",
                "message_id": 1665,
                "published_at_utc": "2026-12-20T12:05:00+00:00",
            },
            "lordchrist-christmas-q3": {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "scheduled_slot": "morning",
                "message_id": 1666,
                "published_at_utc": "2026-12-20T07:10:00+00:00",
            },
            "lordchrist-christmas-a47": {
                "state": "pending",
                "provider_effect": "impossible",
                "intent_id": None,
                "attempted_at_utc": None,
            },
        }
    }
    capped_client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": 1, "publication_id": "lordchrist-christmas-a47"}]},
        quote_review=review,
        quote_ledger=capped_ledger,
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    capped_report = cd.evaluate_and_dispatch(capped_client, now_utc=evening, state_dir=tmp_path / "cap", execute=True)
    assert _lane(capped_report, "quote-batch")["reason"] == "daily_quote_cap_reached"
    assert capped_client.dispatches == []


def test_legacy_quote_ledger_rejects_duplicate_message_ids_within_track(tmp_path: Path) -> None:
    client = _RepoBackedClient(
        quote_queue={
            "posts": [
                {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
                {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
            ]
        },
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "morning", "publication_id": "lordchrist-christmas-a01"},
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"},
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {
                    "state": "published",
                    "provider_effect": "verified",
                    "dispatch_mode": "scheduled",
                    "message_id": 1662,
                    "published_at_utc": "2026-12-20T07:05:00Z",
                },
                "lordchrist-christmas-a47": {
                    "state": "published",
                    "provider_effect": "verified",
                    "dispatch_mode": "scheduled",
                    "message_id": 1662,
                    "published_at_utc": "2026-12-20T17:04:00Z",
                },
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "duplicate_message_id_in_ledger"
    assert client.dispatches == []


def test_legacy_dispatch_fails_closed_on_unknown_published_dispatch_mode(tmp_path: Path) -> None:
    client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": 1, "publication_id": "lordchrist-christmas-a47"}]},
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"}
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a47": {
                    "state": "published",
                    "provider_effect": "verified",
                    "dispatch_mode": "unrecognized",
                    "message_id": 1663,
                    "published_at_utc": "2026-12-20T17:04:00Z",
                }
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "invalid_published_dispatch_mode:lordchrist-christmas-a47"
    assert client.dispatches == []


def test_legacy_dispatch_rejects_non_integer_quote_sequence_before_sorting(tmp_path: Path) -> None:
    client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": True, "publication_id": "lordchrist-christmas-a47"}]},
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"}
                ]
            }
        },
        quote_ledger={"entries": {"lordchrist-christmas-a47": {"state": "pending", "provider_effect": "impossible"}}},
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "invalid_queue_sequences"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("terminal_entry", "state"),
    [
        (
            {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "message_id": 1663,
                "published_at_utc": "2026-12-20T17:04:00Z",
            },
            "published",
        ),
        (
            {
                "state": "skipped",
                "provider_effect": "impossible",
                "intent_id": None,
                "attempted_at_utc": None,
                "published_at_utc": None,
            },
            "skipped",
        ),
    ],
    ids=["published-after-pending", "skipped-after-pending"],
)
def test_legacy_dispatch_blocks_terminal_ledger_entry_after_first_pending_item(
    tmp_path: Path, terminal_entry: dict[str, Any], state: str
) -> None:
    client = _RepoBackedClient(
        quote_queue={
            "posts": [
                {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
                {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
            ]
        },
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "morning", "publication_id": "lordchrist-christmas-a01"},
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"},
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {"state": "pending", "provider_effect": "impossible"},
                "lordchrist-christmas-a47": terminal_entry,
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == f"terminal_entry_after_pending:lordchrist-christmas-a47:{state}"
    assert client.dispatches == []


def test_legacy_dispatch_rejects_mismatched_ledger_entry_identity(tmp_path: Path) -> None:
    publication_id = "lordchrist-christmas-a47"
    client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": 1, "publication_id": publication_id}]},
        quote_review={
            "calendar": {"slots": [{"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": publication_id}]}
        },
        quote_ledger={
            "entries": {
                publication_id: {
                    "publication_id": "lordchrist-christmas-other",
                    "state": "pending",
                    "provider_effect": "impossible",
                }
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == f"ledger_entry_key_mismatch:{publication_id}"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("stray_state", "stray_effect", "stray_fields"),
    [
        ("unknown", "may_exist", {}),
        ("pending", "impossible", {}),
        ("failed", "not_dispatched", {"message_id": 1664}),
        ("failed", "confirmed_absent", {"intent_id": "stale-intent"}),
        ("skipped", "impossible", {"published_at_utc": "2026-12-20T16:59:00Z"}),
        ("skipped", "impossible", {"attempted_at_utc": "2026-12-20T16:59:00Z"}),
    ],
    ids=[
        "uncertain-effect",
        "nonterminal-pending",
        "failed-with-message",
        "failed-with-intent",
        "skipped-with-published-time",
        "skipped-with-attempt-time",
    ],
)
def test_legacy_dispatch_rejects_unsafe_stray_ledger_entries(
    tmp_path: Path,
    stray_state: str,
    stray_effect: str,
    stray_fields: dict[str, Any],
) -> None:
    client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": 1, "publication_id": "lordchrist-christmas-a47"}]},
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"}
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a47": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                },
                "lordchrist-christmas-stray": {
                    "state": stray_state,
                    "provider_effect": stray_effect,
                    **stray_fields,
                },
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == (f"unresolved_out_of_queue_entry:lordchrist-christmas-stray:{stray_state}:{stray_effect}")
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("stray_state", "stray_effect"),
    [("skipped", "impossible"), ("failed", "not_dispatched"), ("failed", "confirmed_absent")],
    ids=["skipped", "not-dispatched", "confirmed-absent"],
)
def test_legacy_dispatch_allows_proven_safe_stray_terminal_entries(
    tmp_path: Path,
    stray_state: str,
    stray_effect: str,
) -> None:
    publication_id = "lordchrist-christmas-a47"
    client = _RepoBackedClient(
        quote_queue={"posts": [{"sequence": 1, "publication_id": publication_id}]},
        quote_review={
            "calendar": {"slots": [{"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": publication_id}]}
        },
        quote_ledger={
            "entries": {
                publication_id: {"state": "pending", "provider_effect": "impossible"},
                "lordchrist-christmas-stray": {"state": stray_state, "provider_effect": stray_effect},
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "dispatch"
    assert quote["publication_id"] == publication_id
    assert len(client.dispatches) == 1


@pytest.mark.parametrize(
    "entry_patch",
    [
        {"state": "pending", "provider_effect": "not_dispatched"},
        {"state": "pending", "provider_effect": "confirmed_absent"},
        {"state": "pending", "provider_effect": "impossible", "intent_id": "prev-intent"},
        {"state": "pending", "provider_effect": "impossible", "attempted_at_utc": "2026-12-20T16:59:00Z"},
        {"state": "pending", "provider_effect": "impossible", "dispatch_mode": "scheduled"},
        {"state": "pending", "provider_effect": "impossible", "workflow_run_id": "123456789"},
        {"state": "pending", "provider_effect": "impossible", "github_sha": "a" * 40},
        {"state": "pending", "provider_effect": "impossible", "message_id": 1664},
        {"state": "pending", "provider_effect": "impossible", "published_at_utc": "2026-12-20T16:59:00Z"},
    ],
)
def test_quote_batch_refuses_blind_retry_after_prior_attempt(tmp_path: Path, entry_patch: dict[str, Any]) -> None:
    client = _real_repo_client(
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": entry_patch,
                "lordchrist-christmas-a47": {"state": "pending", "provider_effect": "impossible"},
            }
        },
        legacy_queue=True,
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(report, "quote-batch")["action"] == "blocked"
    assert client.dispatches == []


def test_active_v7_dispatch_blocks_pending_entry_with_prior_run_metadata(tmp_path: Path) -> None:
    client = _real_repo_client()
    client.quote_ledger["entries"]["lordchrist-christmas-a01"]["workflow_run_id"] = "123456789"
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == "unresolved_no_retry:lordchrist-christmas-a01:pending:impossible"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("lane_name", "now_msk"),
    [
        ("quote-batch", datetime(2026, 12, 20, 20, 5, tzinfo=MSK)),
        ("charnock-v4", datetime(2026, 12, 22, 12, 10, tzinfo=MSK)),
    ],
)
def test_lost_post_response_persists_uncertain_intent_and_blocks_next_tick(
    tmp_path: Path, lane_name: str, now_msk: datetime
) -> None:
    now_utc = now_msk.astimezone(UTC)
    client = _real_repo_client(state_dir=tmp_path, dispatch_exc=TimeoutError("simulated lost HTTP response"))

    first = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(first, lane_name)["action"] == "dispatch_failed_no_retry"
    assert len(client.dispatches) == 1

    # Simulated crash-before-uncertain-update: even a raw "intent" record must suppress replay.
    second = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(second, lane_name)["action"] == "blocked"
    assert _lane(second, lane_name)["reason"] == "uncertain_dispatch_intent_requires_reconcile"
    assert len(client.dispatches) == 1

    journal = json.loads((tmp_path / "cloud-dispatch-journal.json").read_text(encoding="utf-8"))
    for rec in journal["dispatches"].values():
        rec["status"] = "intent"
    (tmp_path / "cloud-dispatch-journal.json").write_text(json.dumps(journal), encoding="utf-8")

    third = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(third, lane_name)["action"] == "blocked"
    assert _lane(third, lane_name)["reason"] == "uncertain_dispatch_intent_requires_reconcile"
    assert len(client.dispatches) == 1


@pytest.mark.parametrize(
    ("entry_key", "record"),
    [
        ("quote-batch:lordchrist-christmas-a01:2026-12-20:evening", None),
        ("legacy:quote-batch:old-slot", []),
        ("legacy:charnock:old-slot", "not-an-object"),
        ("legacy:unknown:old-slot", 7),
    ],
)
def test_malformed_journal_records_fail_closed_before_dispatch(tmp_path: Path, entry_key: str, record: Any) -> None:
    state_dir = tmp_path / "corrupt-journal"
    state_dir.mkdir()
    journal = {"schema_version": 1, "dispatches": {entry_key: record}}
    (state_dir / "cloud-dispatch-journal.json").write_text(json.dumps(journal), encoding="utf-8")
    client = _real_repo_client()
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    with pytest.raises(ValueError, match="journal is corrupt or unsupported"):
        cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=state_dir, execute=True)
    assert client.dispatches == []


def test_duplicate_dispatches_key_in_journal_fails_closed_before_dispatch(tmp_path: Path) -> None:
    state_dir = tmp_path / "duplicate-journal"
    state_dir.mkdir()
    # A default json.loads would keep the last key and erase the persisted intent,
    # allowing the same slot to be dispatched again.
    raw = (
        '{"schema_version":1,'
        '"dispatches":{"quote-batch:lordchrist-christmas-a01:2026-12-20:evening":{"status":"intent"}},'
        '"dispatches":{}}'
    )
    (state_dir / "cloud-dispatch-journal.json").write_text(raw, encoding="utf-8")
    client = _real_repo_client()
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    with pytest.raises(ValueError, match="journal is corrupt or unsupported"):
        cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=state_dir, execute=True)
    assert client.dispatches == []


@pytest.mark.parametrize("schema_version", [None, 2, "1", True])
def test_unsupported_journal_schema_fails_closed_before_dispatch(tmp_path: Path, schema_version: Any) -> None:
    state_dir = tmp_path / "unsupported-journal"
    state_dir.mkdir()
    journal = {"schema_version": schema_version, "dispatches": {}}
    (state_dir / "cloud-dispatch-journal.json").write_text(json.dumps(journal), encoding="utf-8")
    client = _real_repo_client()
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    with pytest.raises(ValueError, match="journal is corrupt or unsupported"):
        cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=state_dir, execute=True)
    assert client.dispatches == []


def test_pre_dispatch_directory_fsync_failure_prevents_workflow_post(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory_syncs = _track_directory_fsync(monkeypatch, fail=True)
    client = _real_repo_client(state_dir=tmp_path)
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    first = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    quote = _lane(first, "quote-batch")
    assert quote["action"] == "dispatch_failed_no_retry"
    assert quote["reason"] == "intent_persist_error:OSError"
    assert len(directory_syncs) == 1
    assert client.dispatches == []

    # The visible intent still suppresses a retry on this host after the sync error.
    second = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(second, "quote-batch")["action"] == "blocked"
    assert _lane(second, "quote-batch")["reason"] == "uncertain_dispatch_intent_requires_reconcile"
    assert client.dispatches == []


def test_pre_dispatch_directory_entry_is_fsynced_before_post(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    directory_syncs = _track_directory_fsync(monkeypatch)
    client = _real_repo_client(state_dir=tmp_path)
    dispatch_workflow = client.dispatch_workflow

    def require_pre_post_directory_fsync(workflow_file: str, inputs: dict[str, str]) -> int:
        assert directory_syncs, "workflow POST preceded journal directory fsync"
        return dispatch_workflow(workflow_file, inputs)

    monkeypatch.setattr(client, "dispatch_workflow", require_pre_post_directory_fsync)
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(report, "quote-batch")["dispatched"] is True
    assert directory_syncs
    assert len(client.dispatches) == 1


def test_future_published_timestamp_is_rejected_before_daily_cap_dispatch(tmp_path: Path) -> None:
    client = _RepoBackedClient(
        quote_queue={
            "posts": [
                {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
                {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
            ]
        },
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "morning", "publication_id": "lordchrist-christmas-a01"},
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a47"},
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {
                    "state": "published",
                    "provider_effect": "verified",
                    "scheduled_slot": "morning",
                    "published_at_utc": "2026-12-21T07:05:00+00:00",
                },
                "lordchrist-christmas-a47": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    evening = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)

    quote = _lane(report, "quote-batch")
    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "future_published_timestamp"
    assert client.dispatches == []


def _report_contract_fixture(mode: str, *, dispatch_lane: str | None = None) -> dict[str, Any]:
    quote = {
        "lane": "quote-batch",
        "action": "noop",
        "reason": "no_quote_planned_for_slot",
        "dispatched": False,
    }
    charnock = {
        "lane": "charnock-v4",
        "action": "noop",
        "reason": "no_charnock_slot_today",
        "dispatched": False,
    }
    quiz = {
        "lane": "quiz",
        "action": "noop",
        "reason": "no_future_series_activation",
        "dispatched": False,
    }
    if dispatch_lane == "quote-batch":
        publication_id = "lordchrist-christmas-a01"
        quote.update(
            {
                "action": "dispatch",
                "reason": "open_slot_pending_strict_next",
                "workflow": cd.QUOTE_WORKFLOW,
                "publication_id": publication_id,
                "slot_key": "2026-12-20:evening",
                "inputs": {
                    "action": "publish-batch",
                    "publication_id": publication_id,
                    "confirm": f"PUBLISH-BATCH:{publication_id}",
                },
                "dispatched": mode == "dispatch",
            }
        )
        if mode == "dispatch":
            quote["http_status"] = 204
    elif dispatch_lane == "charnock-v4":
        publication_id = "lordchrist-telegraph-charnock-06"
        charnock.update(
            {
                "action": "dispatch",
                "reason": "open_v4_slot_due",
                "workflow": cd.CHARNOCK_WORKFLOW,
                "publication_id": publication_id,
                "slot_key": "2026-12-20",
                "inputs": {"publication_id": publication_id, "confirm": cd.CHARNOCK_DISPATCH_CONFIRM},
                "dispatched": mode == "dispatch",
            }
        )
        if mode == "dispatch":
            charnock["http_status"] = 204
    elif dispatch_lane == "quiz":
        series_id = "lordchrist-quiz-series-05"
        publication_id = "lordchrist-quiz-s05-test-0"
        quiz.update(
            {
                "action": "dispatch",
                "reason": "fresh_future_quiz_strict_next",
                "workflow": cd.QUIZ_WORKFLOW,
                "publication_id": publication_id,
                "slot_key": "2026-12-23T10:00:00+00:00",
                "inputs": {
                    "operation": "publish-exact-slot",
                    "series_id": series_id,
                    "publication_id": publication_id,
                    "release_digest": "sha256:" + ("0" * 64),
                    "source_main_sha": "b" * 40,
                    "confirm": f"PUBLISH-SLOT:@lordchrist:{series_id}:{publication_id}",
                },
                "dispatched": mode == "dispatch",
            }
        )
        if mode == "dispatch":
            quiz["http_status"] = 204
    elif dispatch_lane is not None:
        raise ValueError(f"unsupported test lane: {dispatch_lane}")
    return {
        "observed_at": "2026-12-20T20:05:00+00:00",
        "main_sha": "b" * 40,
        "mode": mode,
        "lanes": [quote, charnock, quiz],
    }


def _blocked_report_fixture() -> dict[str, Any]:
    report = _report_contract_fixture("dispatch")
    report["lanes"][0].update({"action": "blocked", "reason": "test_safety_hold"})
    return report


def _malformed_report(case: str) -> Any:
    if case == "non-object":
        return None
    report = _report_contract_fixture("dispatch", dispatch_lane="quote-batch")
    quote = report["lanes"][0]
    if case == "unknown-mode":
        report["mode"] = "unexpected"
    elif case == "unhashable-mode":
        report["mode"] = []
    elif case == "unknown-status":
        report["status"] = "unexpected"
    elif case == "null-status":
        report["status"] = None
    elif case == "empty-lanes":
        report["lanes"] = []
    elif case == "missing-lane":
        report["lanes"].pop(1)
    elif case == "duplicate-lane":
        report["lanes"][1] = dict(quote)
    elif case == "missing-lane-name":
        del quote["lane"]
    elif case == "unknown-lane":
        quote["lane"] = "unregistered-lane"
    elif case == "missing-observed-at":
        del report["observed_at"]
    elif case == "naive-observed-at":
        report["observed_at"] = "2026-12-20T20:05:00"
    elif case == "invalid-main-sha":
        report["main_sha"] = "not-a-git-sha"
    elif case == "dispatch-not-sent":
        quote["dispatched"] = False
    elif case == "missing-http-status":
        del quote["http_status"]
    elif case == "bool-http-status":
        quote["http_status"] = True
    elif case == "wrong-workflow":
        quote["workflow"] = cd.CHARNOCK_WORKFLOW
    elif case == "invalid-slot-date":
        quote["slot_key"] = "2026-02-30:evening"
    elif case == "wrong-dispatch-input":
        quote["inputs"]["confirm"] = "PUBLISH-BATCH:lordchrist-christmas-a47"
    elif case == "quiz-dispatch":
        quiz = report["lanes"][2]
        quiz.update({"action": "dispatch", "dispatched": True, "workflow": cd.QUOTE_WORKFLOW})
    elif case == "noop-with-inputs":
        quote.update({"action": "noop", "dispatched": False})
        quote.pop("http_status")
    elif case == "dry-run-sent":
        report = _report_contract_fixture("dry-run", dispatch_lane="quote-batch")
        report["lanes"][0]["dispatched"] = True
    elif case == "noop-marked-sent":
        quote["action"] = "noop"
        quote["dispatched"] = True
        quote.pop("http_status")
        quote.pop("inputs")
        quote.pop("workflow")
        quote.pop("publication_id")
        quote.pop("slot_key")
    elif case == "missing-dispatched-flag":
        del quote["dispatched"]
    elif case == "unhashable-action":
        quote["action"] = []
    elif case == "empty-reason":
        quote["reason"] = "  "
    elif case == "unexpected-field":
        report["dispatches_confirmed"] = True
    else:
        raise ValueError(f"unsupported malformed-report case: {case}")
    return report


@pytest.mark.parametrize(
    ("report", "cli_args", "expected_exit_code", "expected_execute"),
    [
        (_report_contract_fixture("dispatch"), ("--dispatch",), 0, True),
        (_report_contract_fixture("dry-run"), (), 0, False),
        (_report_contract_fixture("dispatch", dispatch_lane="quote-batch"), ("--dispatch",), 0, True),
        (_report_contract_fixture("dry-run", dispatch_lane="quote-batch"), (), 0, False),
        (_report_contract_fixture("dispatch", dispatch_lane="charnock-v4"), ("--dispatch",), 0, True),
        (_report_contract_fixture("dry-run", dispatch_lane="charnock-v4"), (), 0, False),
        (_report_contract_fixture("dispatch", dispatch_lane="quiz"), ("--dispatch",), 0, True),
        (_report_contract_fixture("dry-run", dispatch_lane="quiz"), (), 0, False),
        (_report_contract_fixture("dispatch"), (), 1, False),
        (_blocked_report_fixture(), ("--dispatch",), 1, True),
    ],
    ids=[
        "dispatch-noops",
        "dry-run-noops",
        "quote-dispatch-sent",
        "quote-dry-run-preview",
        "charnock-dispatch-sent",
        "charnock-dry-run-preview",
        "quiz-dispatch-sent",
        "quiz-dry-run-preview",
        "mode-does-not-match-cli",
        "blocked-lane-is-nonzero",
    ],
)
def test_cli_exit_code_requires_complete_report_consistent_with_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    report: dict[str, Any],
    cli_args: tuple[str, ...],
    expected_exit_code: int,
    expected_execute: bool,
) -> None:
    monkeypatch.setenv("GH_TOKEN", "test-token")
    monkeypatch.setattr(cd, "StdlibGitHubClient", lambda _token: object())
    execute_values: list[bool] = []

    def fake_evaluate(_client: Any, **kwargs: Any) -> dict[str, Any]:
        execute_values.append(kwargs["execute"])
        return report

    monkeypatch.setattr(cd, "evaluate_and_dispatch", fake_evaluate)
    args = [*cli_args, "--state-dir", str(tmp_path)]

    assert cd.main(args) == expected_exit_code
    assert execute_values == [expected_execute]


@pytest.mark.parametrize(
    "case",
    [
        "non-object",
        "unknown-mode",
        "unhashable-mode",
        "unknown-status",
        "null-status",
        "empty-lanes",
        "missing-lane",
        "duplicate-lane",
        "missing-lane-name",
        "unknown-lane",
        "missing-observed-at",
        "naive-observed-at",
        "invalid-main-sha",
        "dispatch-not-sent",
        "missing-http-status",
        "bool-http-status",
        "wrong-workflow",
        "invalid-slot-date",
        "wrong-dispatch-input",
        "quiz-dispatch",
        "noop-with-inputs",
        "dry-run-sent",
        "noop-marked-sent",
        "missing-dispatched-flag",
        "unhashable-action",
        "empty-reason",
        "unexpected-field",
    ],
)
def test_report_exit_code_fails_closed_on_malformed_report(case: str) -> None:
    assert cd._report_exit_code(_malformed_report(case)) == 1


def test_report_exit_code_accepts_explicit_success_status() -> None:
    report = _report_contract_fixture("dry-run")
    report["status"] = "success"
    assert cd._report_exit_code(report, expected_mode="dry-run") == 0


@pytest.mark.parametrize(
    ("execute", "mode", "expected_exit"),
    [(False, "dry-run", 0), (True, "dispatch", 0)],
)
def test_generated_report_satisfies_strict_exit_contract(
    tmp_path: Path,
    execute: bool,
    mode: str,
    expected_exit: int,
) -> None:
    client = _real_repo_client(state_dir=tmp_path)
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=execute)
    assert report["mode"] == mode
    assert cd._report_exit_code(report, expected_mode=mode) == expected_exit
    if execute:
        assert client.dispatches
    else:
        assert client.dispatches == []


def _raw_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload).encode("utf-8")


def _batch_ledger_entry(post: Any, spec: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = spec or {}
    publication_id = post.publication_id
    state = spec.get("state", "pending")
    entry: dict[str, Any] = {
        "publication_id": publication_id,
        "payload_sha256": post.payload_sha256,
        "state": state,
        "provider_effect": "impossible",
        "intent_id": None,
        "dispatch_mode": None,
        "scheduled_slot": None,
        "workflow_run_id": None,
        "workflow_run_attempt": None,
        "github_sha": None,
        "github_workflow_sha": None,
        "attempted_at_utc": None,
        "published_at_utc": None,
        "resolved_at_utc": None,
        "resolved_by": None,
        "reconciliation_note": None,
        "message_id": None,
        "message_url": None,
        "actual_chat_id": None,
        "actual_chat_username": None,
        "bot_id": None,
        "bot_username": None,
        "last_error": None,
    }
    if state in {"pending", "skipped"}:
        entry["provider_effect"] = spec.get("provider_effect", "impossible")
        return entry
    if state not in {"published", "unknown"}:
        raise ValueError(f"unsupported ledger fixture state: {state}")

    default_timestamp = {
        "lordchrist-christmas-a01": "2026-12-20T17:27:11Z",
        "lordchrist-christmas-a47": "2026-12-21T07:05:10Z",
    }.get(publication_id, "2026-12-21T17:05:00Z")
    published_at = spec.get("published_at_utc", default_timestamp) if state == "published" else None
    entry.update(
        {
            "provider_effect": "verified" if state == "published" else "may_exist",
            "intent_id": spec.get("intent_id") or f"test-intent-{publication_id}",
            "dispatch_mode": spec.get("dispatch_mode", "scheduled"),
            "scheduled_slot": (
                None
                if spec.get("dispatch_mode") == "manual"
                else spec.get(
                    "scheduled_slot",
                    "evening" if publication_id.endswith(("a01", "a12")) else "morning",
                )
            ),
            "workflow_run_id": "123456789",
            "workflow_run_attempt": "1",
            "github_sha": "a" * 40,
            "github_workflow_sha": "b" * 40,
            "attempted_at_utc": spec.get("attempted_at_utc") or published_at or default_timestamp,
            "published_at_utc": published_at,
            "actual_chat_id": -1001234567890,
            "actual_chat_username": "lordchrist",
            "bot_id": 123456,
            "bot_username": "testbot",
        }
    )
    if state == "published":
        message_id = spec.get(
            "message_id",
            1662 if publication_id.endswith("a01") else 1663 if publication_id.endswith("a47") else 1700,
        )
        entry.update(
            {
                "message_id": message_id,
                "message_url": f"https://t.me/lordchrist/{message_id}",
            }
        )
    return entry


def _batch_ledger_payload(
    queue: QuoteBatchQueue,
    overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    overrides = overrides or {}
    return {
        "schema_name": "video-channel-manager.telegram-quote-batch-ledger",
        "schema_version": 1,
        "release_id": queue.release_id,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "predecessor_queue_digest": queue.predecessor_queue_digest,
        "predecessor_ledger_sha256": queue.predecessor_ledger_sha256,
        "queue_digest": queue.digest,
        "entries": {
            post.publication_id: _batch_ledger_entry(post, overrides.get(post.publication_id)) for post in queue.posts
        },
    }


def _batch_review_payload(queue: QuoteBatchQueue, calendar_slots: list[dict[str, str]]) -> dict[str, Any]:
    calendar = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-calendar",
        "schema_version": 1,
        "release_id": queue.release_id,
        "queue_digest": queue.digest,
        "slots": calendar_slots,
    }
    w27_path = ROOT / "content/research/lordchrist-golden-quotes-20261217/W27-successor-intake.json"
    w27_items = {item["research_id"]: item for item in json.loads(w27_path.read_text(encoding="utf-8"))["items"]}
    items = []
    for post in queue.posts:
        source = w27_items[post.research_id]
        items.append(
            {
                "research_id": post.research_id,
                "runtime_publication_id": post.publication_id,
                "author": post.author,
                "work": post.work,
                "source_url": post.source_url,
                "source_span": source["source_span"],
                "source_span_sha256": post.source_span_sha256,
                "russian_translation": source["russian_translation"],
                "translation_sha256": post.translation_sha256,
                "html_preview": post.html_text,
                "html_preview_sha256": post.preview_html_sha256,
                "format": post.format_code,
                "editorial_verdict": "PASS_MEANING",
                "original_collation": "verified_before_intake",
                "russian_translation_review": "verified_before_intake",
                "contiguous_source_span_verified": True,
                "formal_rights_clearance": True,
                "admitted": True,
                "provider_writes_authorized": True,
                "independent_review": None,
                "intake_acceptance": {
                    "schema_name": "lordchrist.quote-preaccepted-v1",
                    "release_id": queue.release_id,
                    "accepted_by": "Offline cloud-dispatch test fixture",
                    "accepted_at_utc": "2026-12-20T18:00:00Z",
                    "source_evidence": "test-source-evidence",
                    "translation_evidence": "test-translation-evidence",
                    "meaning_evidence": "test-meaning-evidence",
                    "rights_evidence": "test-rights-evidence",
                },
            }
        )
    return {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-review-candidate",
        "schema_version": 1,
        "release_id": queue.release_id,
        "queue_digest": queue.digest,
        "calendar": calendar,
        "items": items,
    }


def _batch_activation_payload(
    queue: QuoteBatchQueue,
    review: dict[str, Any],
    *,
    release_id: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_name": cd.QUOTE_ACTIVATION_SCHEMA,
        "schema_version": 2,
        "release_id": release_id or queue.release_id,
        "channel_username": "@lordchrist",
        "queue_digest": queue.digest,
        "review_sha256": sha256_prefixed(_raw_json(review)),
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }


def test_github_client_rejects_duplicate_api_keys_before_any_dispatch(tmp_path: Path) -> None:
    import io

    class DuplicateApiOpener:
        def open(self, request: Any, timeout: float) -> io.BytesIO:
            assert request.method == "GET"
            return io.BytesIO(b'{"ref":"refs/heads/main","object":{"sha":"a","sha":"b"}}')

    client = cd.StdlibGitHubClient("fixture-token")
    client._opener = DuplicateApiOpener()  # type: ignore[assignment]
    with pytest.raises(ValueError, match="duplicate JSON key"):
        client.get_json("git/ref/heads/main")
    report = cd.evaluate_and_dispatch(
        client, now_utc=datetime(2026, 12, 20, 17, 5, tzinfo=UTC), state_dir=tmp_path, execute=True
    )
    assert report["status"] == "evidence_unknown"
    assert report["lanes"] == []
    assert not (tmp_path / "cloud-dispatch-journal.json").exists()


class _V8AwareClient(_RepoBackedClient):
    def __init__(
        self,
        *,
        v7_activation: dict[str, Any],
        v8_activation: dict[str, Any] | None = None,
        v8_activation_error: Exception | None = None,
        v8_candidate: dict[str, Any],
        v8_queue: dict[str, Any],
        v8_review: dict[str, Any],
        v8_ledger: dict[str, Any] | None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.v7_activation = v7_activation
        self.v8_activation = v8_activation
        self.v8_activation_error = v8_activation_error
        self.v8_candidate = v8_candidate
        self.v8_queue = v8_queue
        self.v8_review = v8_review
        self.v8_ledger = v8_ledger

    def get_json(self, path: str) -> Any:
        if path.startswith(f"contents/{cd.QUOTE_ACTIVATION_PATH}?"):
            return _b64(self.v7_activation)
        if path.startswith(f"contents/{cd.QUOTE_V8_ACTIVATION_PATH}?"):
            if self.v8_activation_error is not None:
                raise self.v8_activation_error
            if self.v8_activation is None:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
            return _b64(self.v8_activation)
        if path.startswith(f"contents/{cd.QUOTE_V8_CANDIDATE_PATH}?"):
            return _b64(self.v8_candidate)
        if path.startswith(f"contents/{cd.QUOTE_V8_QUEUE_PATH}?"):
            return _b64(self.v8_queue)
        if path.startswith(f"contents/{cd.QUOTE_V8_REVIEW_PATH}?"):
            return _b64(self.v8_review)
        if path.startswith(f"contents/{cd.QUOTE_V8_LEDGER_PATH}?"):
            if self.v8_ledger is None:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
            return _b64(self.v8_ledger)
        return super().get_json(path)


def _v8_fixture(
    *,
    a47_entry: dict[str, Any] | None = None,
    v8_ledger: dict[str, Any] | None = None,
    predecessor_digest: str | None = None,
    v8_activation_error: Exception | None = None,
    v8_activation_release_id: str | None = None,
) -> _V8AwareClient:
    v7_queue_payload = json.loads((ROOT / cd.QUOTE_QUEUE_PATH).read_text(encoding="utf-8"))
    v7_queue = QuoteBatchQueue.model_validate(v7_queue_payload)
    v7_review = json.loads((ROOT / cd.QUOTE_REVIEW_PATH).read_text(encoding="utf-8"))
    v7_overrides = {
        "lordchrist-christmas-a01": {
            "state": "published",
            "message_id": 1662,
            "scheduled_slot": "evening",
            "published_at_utc": "2026-12-20T17:27:11Z",
        },
        "lordchrist-christmas-a47": a47_entry
        or {
            "state": "published",
            "message_id": 1663,
            "scheduled_slot": "morning",
            "published_at_utc": "2026-12-21T07:05:10Z",
        },
    }
    v7_ledger = _batch_ledger_payload(v7_queue, v7_overrides)
    v7_activation = _batch_activation_payload(v7_queue, v7_review)
    v8_candidate = json.loads((ROOT / cd.QUOTE_V8_CANDIDATE_PATH).read_text(encoding="utf-8"))
    v8_queue_payload = {
        "schema_name": "video-channel-manager.lordchrist-quote-batch-queue",
        "schema_version": 1,
        "release_id": v8_candidate["release_id"],
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "predecessor_queue_digest": predecessor_digest or v7_queue.digest,
        "predecessor_ledger_sha256": sha256_prefixed(_raw_json(v7_ledger)),
        "release_state": "provider_inert_candidate",
        "provider_writes_authorized": False,
        "posts": [dict(post) for post in v8_candidate["posts"]],
    }
    v8_queue = QuoteBatchQueue.model_validate(v8_queue_payload)
    v8_review = _batch_review_payload(v8_queue, v8_candidate["calendar_slots"])
    v8_activation = _batch_activation_payload(
        v8_queue,
        v8_review,
        release_id=v8_activation_release_id,
    )
    v8_overrides = v8_ledger.get("entries", {}) if v8_ledger is not None else None
    v8_ledger_payload = _batch_ledger_payload(v8_queue, v8_overrides)
    return _V8AwareClient(
        v7_activation=v7_activation,
        v8_activation=v8_activation,
        v8_activation_error=v8_activation_error,
        v8_candidate=v8_candidate,
        v8_queue=v8_queue_payload,
        v8_review=v8_review,
        v8_ledger=v8_ledger_payload,
        quote_queue=v7_queue_payload,
        quote_review=v7_review,
        quote_ledger=v7_ledger,
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )


def _rebind_v8_activation(client: _V8AwareClient) -> None:
    queue = QuoteBatchQueue.model_validate(client.v8_queue)
    assert isinstance(client.v8_review, dict)
    client.v8_activation = _batch_activation_payload(queue, client.v8_review)


@pytest.mark.parametrize(
    "corruption",
    [
        "activation-release-id",
        "review-queue-digest",
        "review-publication-id",
        "review-intake-release-id",
        "review-bytes-not-rebound",
        "v7-ledger-queue-digest",
        "v8-ledger-queue-digest",
        "v8-predecessor-ledger-sha256",
        "candidate-release-authorization",
        "candidate-review-publication-id",
        "candidate-review-sequence-bool",
        "candidate-post-sequence-bool",
        "queue-repeats-v7-publication-id",
        "candidate-includes-excluded-research-id",
        "v8-queue-schema-version-bool",
        "v8-ledger-schema-version-bool",
        "v8-calendar-schema-version-bool",
        "v8-provider-flag-int",
    ],
)
def test_cloud_dispatch_v8_rejects_mismatched_release_evidence(
    tmp_path: Path,
    corruption: str,
) -> None:
    client = _v8_fixture()
    wrong_digest = "sha256:" + ("0" * 64)
    if corruption == "activation-release-id":
        assert client.v8_activation is not None
        client.v8_activation["release_id"] = "lordchrist-quote-v8-wrong-release"
    elif corruption == "review-queue-digest":
        client.v8_review["queue_digest"] = wrong_digest
        _rebind_v8_activation(client)
    elif corruption == "review-publication-id":
        client.v8_review["items"][0]["runtime_publication_id"] = "lordchrist-christmas-a58"
        _rebind_v8_activation(client)
    elif corruption == "review-intake-release-id":
        client.v8_review["items"][0]["intake_acceptance"]["release_id"] = "lordchrist-quote-v7-wrong"
        _rebind_v8_activation(client)
    elif corruption == "review-bytes-not-rebound":
        client.v8_review["items"][0]["runtime_publication_id"] = "lordchrist-christmas-a58"
    elif corruption == "v7-ledger-queue-digest":
        client.quote_ledger["queue_digest"] = wrong_digest
    elif corruption == "v8-ledger-queue-digest":
        assert client.v8_ledger is not None
        client.v8_ledger["queue_digest"] = wrong_digest
    elif corruption == "v8-predecessor-ledger-sha256":
        assert client.v8_ledger is not None
        client.v8_queue["predecessor_ledger_sha256"] = wrong_digest
        queue = QuoteBatchQueue.model_validate(client.v8_queue)
        client.v8_review["queue_digest"] = queue.digest
        client.v8_review["calendar"]["queue_digest"] = queue.digest
        client.v8_ledger = _batch_ledger_payload(queue, client.v8_ledger["entries"])
        _rebind_v8_activation(client)
    elif corruption == "candidate-release-authorization":
        client.v8_candidate["release_authorized"] = True
    elif corruption == "candidate-review-publication-id":
        client.v8_candidate["review_items"][0]["runtime_publication_id"] = "lordchrist-christmas-a58"
    elif corruption == "candidate-review-sequence-bool":
        client.v8_candidate["review_items"][0]["sequence"] = True
    elif corruption == "candidate-post-sequence-bool":
        client.v8_candidate["posts"][0]["sequence"] = True
    elif corruption == "queue-repeats-v7-publication-id":
        client.v8_candidate["posts"][0]["publication_id"] = "lordchrist-christmas-a01"
        client.v8_candidate["review_items"][0]["runtime_publication_id"] = "lordchrist-christmas-a01"
        client.v8_candidate["calendar_slots"][0]["publication_id"] = "lordchrist-christmas-a01"
        client.v8_queue["posts"] = [dict(post) for post in client.v8_candidate["posts"]]
        queue = QuoteBatchQueue.model_validate(client.v8_queue)
        client.v8_review = _batch_review_payload(queue, client.v8_candidate["calendar_slots"])
        client.v8_activation = _batch_activation_payload(queue, client.v8_review)
        client.v8_ledger = _batch_ledger_payload(queue)
    elif corruption == "candidate-includes-excluded-research-id":
        client.v8_candidate["posts"][0]["research_id"] = "A13"
        client.v8_candidate["review_items"][0]["research_id"] = "A13"
        client.v8_queue["posts"][0]["research_id"] = "A13"
        queue = QuoteBatchQueue.model_validate(client.v8_queue)
        client.v8_review = _batch_review_payload(queue, client.v8_candidate["calendar_slots"])
        client.v8_activation = _batch_activation_payload(queue, client.v8_review)
        client.v8_ledger = _batch_ledger_payload(queue)
    elif corruption == "v8-queue-schema-version-bool":
        client.v8_queue["schema_version"] = True
    elif corruption == "v8-ledger-schema-version-bool":
        assert client.v8_ledger is not None
        client.v8_ledger["schema_version"] = True
    elif corruption == "v8-calendar-schema-version-bool":
        client.v8_review["calendar"]["schema_version"] = True
        _rebind_v8_activation(client)
    elif corruption == "v8-provider-flag-int":
        client.v8_queue["provider_writes_authorized"] = 0
    else:
        raise AssertionError(f"unhandled corruption case {corruption}")

    evening = datetime(2026, 12, 21, 20, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] in {"blocked", "evidence_unknown"}
    if corruption == "queue-repeats-v7-publication-id":
        assert quote["reason"] == "v8_queue_repeats_v7_predecessor_content"
    if corruption == "candidate-includes-excluded-research-id":
        assert quote["reason"] == "v8_candidate_exclusion_mismatch"
    if corruption in {"candidate-review-sequence-bool", "candidate-post-sequence-bool"}:
        assert quote["reason"] == "v8_queue_differs_from_inert_candidate_or_predecessor"
    assert client.dispatches == []


def test_cloud_v8_rejects_intent_reused_from_v7_predecessor(tmp_path: Path) -> None:
    client = _v8_fixture(
        v8_ledger={
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "published",
                    "intent_id": "test-intent-lordchrist-christmas-a01",
                    "message_id": 1700,
                    "published_at_utc": "2026-12-21T17:05:00Z",
                }
            }
        }
    )
    now_utc = datetime(2026, 12, 22, 10, 10, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "evidence_unknown"
    assert quote["reason"] == "v8_ledger_repeats_v7_predecessor_intent"
    assert client.dispatches == []


def test_cloud_dispatch_v8_non_404_activation_error_fails_closed(tmp_path: Path) -> None:
    client = _v8_fixture(
        v8_activation_error=urllib.error.HTTPError("contents", 500, "Server Error", None, None)  # type: ignore[arg-type]
    )
    evening = datetime(2026, 12, 21, 20, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] == "evidence_unknown"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("bad_a47", "expected_action"),
    [
        ({"state": "pending", "provider_effect": "impossible"}, "blocked"),
        ({"state": "skipped", "provider_effect": "impossible"}, "blocked"),
        ({"state": "unknown", "provider_effect": "may_exist"}, "blocked"),
        ({"state": "published", "provider_effect": "verified", "message_id": True}, "evidence_unknown"),
    ],
    ids=["pending", "skipped", "unknown", "bool-message-id"],
)
def test_cloud_dispatch_v8_blocks_without_verified_a47_receipt(
    tmp_path: Path,
    bad_a47: dict[str, Any],
    expected_action: str,
) -> None:
    client = _v8_fixture(a47_entry=bad_a47)
    evening = datetime(2026, 12, 21, 20, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] == expected_action
    if expected_action == "blocked":
        assert quote["reason"].startswith("v8_predecessor_not_verified:lordchrist-christmas-a47:")
    assert client.dispatches == []


def test_cloud_dispatch_v8_dispatches_a12_when_a47_verified_and_guards_ledger_and_digest(tmp_path: Path) -> None:
    evening = datetime(2026, 12, 21, 20, 10, tzinfo=MSK).astimezone(UTC)

    # 1) Digest mismatch fails closed.
    bad_digest = _v8_fixture(predecessor_digest="sha256:" + ("9" * 64))
    assert (
        _lane(
            cd.evaluate_and_dispatch(bad_digest, now_utc=evening, state_dir=tmp_path / "d", execute=True), "quote-batch"
        )["reason"]
        == "v8_predecessor_queue_digest_mismatch"
    )
    assert bad_digest.dispatches == []

    # 2) Missing v8 ledger (404) blocks until scheduled initialization creates it.
    uninitialized = _v8_fixture()
    uninitialized.v8_ledger = None
    assert (
        _lane(
            cd.evaluate_and_dispatch(uninitialized, now_utc=evening, state_dir=tmp_path / "u", execute=True),
            "quote-batch",
        )["reason"]
        == "v8_ledger_not_initialized"
    )
    assert uninitialized.dispatches == []

    # 3) Verified A01 + A47 (morning) + initialized v8 ledger -> dispatches exactly A12 (evening).
    ready = _v8_fixture()
    report = cd.evaluate_and_dispatch(ready, now_utc=evening, state_dir=tmp_path / "ok", execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] == "dispatch"
    assert quote["dispatched"] is True
    assert quote["publication_id"] == "lordchrist-christmas-a12"
    assert quote["slot_key"] == "2026-12-21:evening"
    assert ready.dispatches == [
        (
            cd.QUOTE_WORKFLOW,
            {
                "action": "publish-batch",
                "publication_id": "lordchrist-christmas-a12",
                "confirm": "PUBLISH-BATCH:lordchrist-christmas-a12",
            },
        )
    ]

    # 4) If A47 had already been published in the evening slot today, v8 must NOT double-post evening.
    same_slot = _v8_fixture(
        a47_entry={
            "state": "published",
            "provider_effect": "verified",
            "message_id": 1663,
            "scheduled_slot": "evening",
            "published_at_utc": "2026-12-21T17:02:00Z",
        }
    )
    assert (
        _lane(
            cd.evaluate_and_dispatch(same_slot, now_utc=evening, state_dir=tmp_path / "ss", execute=True), "quote-batch"
        )["reason"]
        == "slot_already_published"
    )
    assert same_slot.dispatches == []

    # 5) Uncertain A12 (unknown/may_exist) blocks retry.
    uncertain = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "unknown",
                    "provider_effect": "may_exist",
                    "intent_id": "protected-git-v1-a12",
                    "attempted_at_utc": "2026-12-21T17:05:00Z",
                    "published_at_utc": None,
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    uncertain_quote = _lane(
        cd.evaluate_and_dispatch(uncertain, now_utc=evening, state_dir=tmp_path / "unc", execute=True), "quote-batch"
    )
    assert uncertain_quote["action"] == "blocked"
    assert uncertain_quote["reason"] == "unresolved_no_retry:lordchrist-christmas-a12:unknown:may_exist"
    assert uncertain.dispatches == []


@pytest.mark.parametrize("digest", [None, "", "sha256:wrong", 42])
def test_cloud_v8_requires_valid_predecessor_digest(tmp_path: Path, digest: Any) -> None:
    client = _v8_fixture()
    if digest is None:
        del client.quote_ledger["queue_digest"]
    else:
        client.quote_ledger["queue_digest"] = digest
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["reason"] == "v8_predecessor_queue_digest_invalid"
    assert client.dispatches == []


def test_cloud_v8_blocks_stray_unresolved_v7_entry_and_disabled_activation(tmp_path: Path) -> None:
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)

    stray_v7 = _v8_fixture()
    stray_v7.quote_ledger["entries"]["lordchrist-christmas-stray"] = {
        "state": "unknown",
        "provider_effect": "may_exist",
    }
    res_stray = _lane(
        cd.evaluate_and_dispatch(stray_v7, now_utc=evening, state_dir=tmp_path / "stray", execute=True), "quote-batch"
    )
    assert res_stray["action"] == "blocked"
    assert res_stray["reason"] == "unresolved_v7_predecessor_entry:lordchrist-christmas-stray:unknown:may_exist"
    assert stray_v7.dispatches == []

    disabled = _v8_fixture()
    assert disabled.v8_activation is not None
    disabled.v8_activation["automatic_execution"] = False
    res_dis = _lane(
        cd.evaluate_and_dispatch(disabled, now_utc=evening, state_dir=tmp_path / "dis", execute=True), "quote-batch"
    )
    assert res_dis["action"] == "blocked"
    assert res_dis["reason"] == "v8_automatic_execution_disabled"
    assert disabled.dispatches == []

    stale_ledger = _v8_fixture()
    assert stale_ledger.v8_ledger is not None
    stale_ledger.v8_ledger["predecessor_queue_digest"] = "sha256:" + ("0" * 64)
    res_stale = _lane(
        cd.evaluate_and_dispatch(stale_ledger, now_utc=evening, state_dir=tmp_path / "stale", execute=True),
        "quote-batch",
    )
    assert res_stale["action"] == "blocked"
    assert res_stale["reason"] == "v8_ledger_predecessor_digest_mismatch"
    assert stale_ledger.dispatches == []


def test_cloud_v8_rejects_invalid_timestamp_duplicate_mid_corrupt_terminal_and_manual_day(tmp_path: Path) -> None:
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)

    bad_ts = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 1664,
                    "published_at_utc": "not-a-timestamp",
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    res_ts = _lane(
        cd.evaluate_and_dispatch(bad_ts, now_utc=evening, state_dir=tmp_path / "ts", execute=True), "quote-batch"
    )
    assert res_ts["action"] == "evidence_unknown"
    assert res_ts["reason"] == "invalid_published_timestamp"
    assert bad_ts.dispatches == []

    dup_mid = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 1662,  # duplicates v7 A01!
                    "published_at_utc": "2026-12-21T17:01:00Z",
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    res_dup = _lane(
        cd.evaluate_and_dispatch(dup_mid, now_utc=evening, state_dir=tmp_path / "dup", execute=True), "quote-batch"
    )
    assert res_dup["action"] == "evidence_unknown"
    assert res_dup["reason"] == "duplicate_message_id_across_tracks"
    assert dup_mid.dispatches == []

    corrupt_term = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "skipped",
                    "provider_effect": "may_exist",
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    res_corrupt = _lane(
        cd.evaluate_and_dispatch(corrupt_term, now_utc=evening, state_dir=tmp_path / "corrupt", execute=True),
        "quote-batch",
    )
    assert res_corrupt["action"] == "blocked"
    assert res_corrupt["reason"] == "corrupt_terminal_entry:lordchrist-christmas-a12:skipped:may_exist"
    assert corrupt_term.dispatches == []

    manual_day = _v8_fixture(
        a47_entry={
            "state": "published",
            "provider_effect": "verified",
            "dispatch_mode": "manual",
            "message_id": 1663,
            "scheduled_slot": "morning",
            "published_at_utc": "2026-12-21T07:05:10Z",
        }
    )
    res_manual = _lane(
        cd.evaluate_and_dispatch(manual_day, now_utc=evening, state_dir=tmp_path / "manual", execute=True),
        "quote-batch",
    )
    assert res_manual["action"] == "noop"
    assert res_manual["reason"] == "manual_quote_already_published_today"
    assert manual_day.dispatches == []

    # Future published timestamp must be caught even on a completed queue / closed slot.
    future_done = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 1664,
                    "published_at_utc": "2026-12-22T00:00:00Z",
                },
                "lordchrist-christmas-a58": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 1665,
                    "published_at_utc": "2026-12-21T17:10:00Z",
                },
            },
        }
    )
    res_future = _lane(
        cd.evaluate_and_dispatch(future_done, now_utc=evening, state_dir=tmp_path / "future", execute=True),
        "quote-batch",
    )
    assert res_future["action"] == "evidence_unknown"
    assert res_future["reason"] == "future_published_timestamp"
    assert future_done.dispatches == []


def test_cloud_v8_advances_past_valid_provider_inert_skip(tmp_path: Path) -> None:
    client = _v8_fixture(
        v8_ledger={
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "skipped",
                    "provider_effect": "impossible",
                }
            }
        }
    )
    morning = datetime(2026, 12, 22, 7, 15, tzinfo=UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=morning, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "dispatch"
    assert quote["publication_id"] == "lordchrist-christmas-a58"
    assert client.dispatches == [
        (
            cd.QUOTE_WORKFLOW,
            {
                "action": "publish-batch",
                "publication_id": "lordchrist-christmas-a58",
                "confirm": "PUBLISH-BATCH:lordchrist-christmas-a58",
            },
        )
    ]


# Retained #1362 safety regressions in the integrated dispatcher branch.


def test_active_v7_blocks_stray_unresolved_ledger_entry_before_workflow_dispatch(tmp_path: Path) -> None:
    client = _real_repo_client(state_dir=tmp_path)
    client.quote_ledger["entries"]["lordchrist-christmas-stray"] = {
        "state": "unknown",
        "provider_effect": "may_exist",
        "intent_id": "orphan-intent",
        "attempted_at_utc": "2026-12-20T17:00:00Z",
    }
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)

    quote = _lane(report, "quote-batch")
    assert quote["action"] in {"blocked", "evidence_unknown"}
    assert client.dispatches == []


def test_active_v7_blocks_later_unresolved_queue_entry_before_workflow_dispatch(tmp_path: Path) -> None:
    client = _RepoBackedClient(
        quote_queue={
            "posts": [
                {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
                {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
            ]
        },
        quote_review={
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a01"},
                    {"scheduled_on": "2026-12-21", "slot": "morning", "publication_id": "lordchrist-christmas-a47"},
                ]
            }
        },
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                },
                "lordchrist-christmas-a47": {
                    "state": "unknown",
                    "provider_effect": "may_exist",
                    "intent_id": "later-intent",
                    "attempted_at_utc": "2026-12-20T17:00:00Z",
                },
            }
        },
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
    )
    evening = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)

    quote = _lane(report, "quote-batch")
    assert quote["action"] == "blocked"
    assert quote["reason"] == "unresolved_no_retry:lordchrist-christmas-a47:unknown:may_exist"
    assert client.dispatches == []


def test_cloud_v8_blocks_stray_current_ledger_entry_before_workflow_dispatch(tmp_path: Path) -> None:
    client = _v8_fixture()
    assert client.v8_ledger is not None
    client.v8_ledger["entries"]["lordchrist-christmas-stray"] = {
        "state": "unknown",
        "provider_effect": "may_exist",
        "intent_id": "orphan-intent",
        "attempted_at_utc": "2026-12-21T17:00:00Z",
    }
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)

    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")

    assert decision["action"] in {"blocked", "evidence_unknown"}
    assert client.dispatches == []


def test_cloud_v8_blocks_later_unresolved_queue_entry_before_workflow_dispatch(tmp_path: Path) -> None:
    client = _v8_fixture(
        v8_ledger={
            "entries": {
                "lordchrist-christmas-a12": {"state": "pending", "provider_effect": "impossible"},
                "lordchrist-christmas-a58": {
                    "state": "unknown",
                    "provider_effect": "may_exist",
                    "intent_id": "later-intent",
                    "attempted_at_utc": "2026-12-21T17:00:00Z",
                },
            }
        }
    )
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)

    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")

    assert decision["action"] == "blocked"
    assert decision["reason"] == "unresolved_no_retry:lordchrist-christmas-a58:unknown:may_exist"
    assert client.dispatches == []


def test_cloud_v8_blocks_later_pending_entry_with_residual_message_identity(tmp_path: Path) -> None:
    client = _v8_fixture()
    assert client.v8_ledger is not None
    client.v8_ledger["entries"]["lordchrist-christmas-a58"].update(
        {"message_id": 1666, "message_url": "https://t.me/lordchrist/1666"}
    )
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)

    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")

    assert decision["action"] in {"blocked", "evidence_unknown"}
    assert client.dispatches == []


@pytest.mark.parametrize("automatic_execution", ["missing", None], ids=["missing", "null"])
def test_cloud_v8_requires_explicit_automatic_execution(tmp_path: Path, automatic_execution: Any) -> None:
    client = _v8_fixture()
    assert client.v8_activation is not None
    if automatic_execution == "missing":
        client.v8_activation.pop("automatic_execution")
    else:
        client.v8_activation["automatic_execution"] = automatic_execution
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["action"] == "blocked"
    assert decision["reason"] == "v8_automatic_execution_disabled"
    assert client.dispatches == []


def test_cloud_v8_rejects_activation_missing_model_required_field(tmp_path: Path) -> None:
    client = _v8_fixture()
    assert client.v8_activation is not None
    client.v8_activation.pop("review_sha256")
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["action"] == "evidence_unknown"
    assert decision["reason"] == "invalid_v8_release_contract_schema"
    assert client.dispatches == []


@pytest.mark.parametrize("field", ["queue_digest", "review_sha256"])
def test_cloud_v8_activation_binds_exact_queue_and_review_digests(tmp_path: Path, field: str) -> None:
    client = _v8_fixture()
    assert client.v8_activation is not None
    client.v8_activation[field] = "sha256:" + ("9" * 64)
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["action"] == "evidence_unknown"
    assert decision["reason"] == "invalid_v8_activation_or_ledger_binding"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("effect", "expected_action", "expected_reason"),
    [
        ("impossible", "dispatch", "open_slot_pending_strict_next"),
        (
            "confirmed_absent",
            "blocked",
            "corrupt_terminal_entry:lordchrist-christmas-a12:skipped:confirmed_absent",
        ),
    ],
    ids=["valid-impossible", "invalid-confirmed-absent"],
)
def test_cloud_v8_skipped_terminal_requires_impossible(
    tmp_path: Path, effect: str, expected_action: str, expected_reason: str
) -> None:
    client = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "skipped",
                    "provider_effect": effect,
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    morning = datetime(2026, 12, 22, 10, 15, tzinfo=MSK).astimezone(UTC)
    decision = _lane(
        cd.evaluate_and_dispatch(client, now_utc=morning, state_dir=tmp_path / effect, execute=True), "quote-batch"
    )
    assert decision["action"] == expected_action
    assert decision["reason"] == expected_reason
    if expected_action == "dispatch":
        assert decision["publication_id"] == "lordchrist-christmas-a58"
        assert len(client.dispatches) == 1
    else:
        assert client.dispatches == []


def test_cloud_v8_published_terminal_requires_positive_message_id(tmp_path: Path) -> None:
    client = _v8_fixture(
        v8_ledger={
            "release_id": "lordchrist-quote-v8-christmas-2026",
            "entries": {
                "lordchrist-christmas-a12": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": None,
                    "published_at_utc": "2026-12-21T17:10:00Z",
                },
                "lordchrist-christmas-a58": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "intent_id": None,
                    "attempted_at_utc": None,
                    "published_at_utc": None,
                },
            },
        }
    )
    morning = datetime(2026, 12, 22, 10, 15, tzinfo=MSK).astimezone(UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=morning, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["action"] == "evidence_unknown"
    assert decision["reason"] == "invalid_published_message_id:lordchrist-christmas-a12"
    assert client.dispatches == []
