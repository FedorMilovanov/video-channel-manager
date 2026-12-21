from __future__ import annotations

import base64
import json
import urllib.error
from email.message import Message
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_cloud_dispatch as cd
from video_channel_manager.lordchrist_quote_batch import (
    QuoteBatchLedger,
    QuoteBatchPost,
    QuoteBatchQueue,
    sha256_prefixed,
    validate_format_a_html,
)
from video_channel_manager.telegram_models import SHA256_PATTERN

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
        charnock_ledger: dict[str, Any] | None = None,
        dispatch_exc: Exception | None = None,
        state_dir: Path | None = None,
    ) -> None:
        self.quote_queue = quote_queue
        self.quote_review = quote_review
        self.quote_ledger = quote_ledger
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
        if path.startswith("actions/workflows/"):
            return {"workflow_runs": [{"status": "completed"}]}
        if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "not found", Message(), None)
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
    review = json.loads((ROOT / cd.QUOTE_REVIEW_PATH).read_text(encoding="utf-8"))
    charnock_cal = json.loads((ROOT / cd.CHARNOCK_CALENDAR_V4_PATH).read_text(encoding="utf-8"))
    # Construct a real QuoteBatchLedger schema with untouched pending/impossible entries.
    real_entries = {
        post["publication_id"]: {
            "publication_id": post["publication_id"],
            "payload_sha256": "sha256:" + ("0" * 64),
            "state": "pending",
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
        for post in queue["posts"]
    }
    ledger = QuoteBatchLedger.model_validate(
        {
            "schema_name": "video-channel-manager.telegram-quote-batch-ledger",
            "schema_version": 1,
            "release_id": queue["release_id"],
            "project_key": "lord-god-strength",
            "channel_username": "@lordchrist",
            "predecessor_queue_digest": queue["predecessor_queue_digest"],
            "predecessor_ledger_sha256": queue["predecessor_ledger_sha256"],
            "queue_digest": "sha256:" + ("1" * 64),
            "entries": real_entries,
        }
    ).model_dump(mode="json")
    assert SHA256_PATTERN
    quote_ledger = kwargs.pop("quote_ledger", ledger)
    return _RepoBackedClient(
        quote_queue=queue,
        quote_review=review,
        quote_ledger=quote_ledger,
        charnock_calendar=charnock_cal,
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
    assert quote["action"] == "blocked"
    assert quote["reason"] == "unresolved_ledger_entry_not_in_queue:lordchrist-christmas-stray:unknown:may_exist"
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
                "message_id": 1662,
                "scheduled_slot": "morning",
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
                "message_id": 1659,
                "scheduled_slot": "morning",
                "published_at_utc": "2026-12-19T21:05:00+00:00",
            },
            "lordchrist-christmas-q2": {
                "state": "published",
                "provider_effect": "verified",
                "message_id": 1660,
                "scheduled_slot": "midday",
                "published_at_utc": "2026-12-20T12:05:00+00:00",
            },
            "lordchrist-christmas-q3": {
                "state": "published",
                "provider_effect": "verified",
                "message_id": 1661,
                "scheduled_slot": "morning",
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


@pytest.mark.parametrize(
    "entry_patch",
    [
        {"state": "pending", "provider_effect": "not_dispatched"},
        {"state": "pending", "provider_effect": "confirmed_absent"},
        {"state": "pending", "provider_effect": "impossible", "intent_id": "prev-intent"},
        {"state": "pending", "provider_effect": "impossible", "attempted_at_utc": "2026-12-20T16:59:00Z"},
    ],
)
def test_quote_batch_refuses_blind_retry_after_prior_attempt(tmp_path: Path, entry_patch: dict[str, Any]) -> None:
    client = _real_repo_client(
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": entry_patch,
                "lordchrist-christmas-a47": {"state": "pending", "provider_effect": "impossible"},
            }
        }
    )
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(report, "quote-batch")["action"] == "blocked"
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
                    "message_id": 1662,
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


@pytest.mark.parametrize(
    ("report", "cli_args", "expected_exit_code", "expected_execute"),
    [
        (
            {"mode": "dispatch", "lanes": [{"action": "noop", "dispatched": False}]},
            ("--dispatch",),
            0,
            True,
        ),
        (
            {"mode": "dry-run", "lanes": [{"action": "dispatch", "dispatched": False}]},
            (),
            0,
            False,
        ),
        (
            {"mode": "dispatch", "lanes": [{"action": "dispatch", "dispatched": True}]},
            ("--dispatch",),
            0,
            True,
        ),
        (
            {"mode": "dispatch", "lanes": [{"action": "dispatch_failed_no_retry", "dispatched": False}]},
            ("--dispatch",),
            1,
            True,
        ),
        (
            {"status": "evidence_unknown", "mode": "dry-run", "lanes": []},
            (),
            1,
            False,
        ),
        (
            {"mode": "dispatch", "lanes": [{"action": "blocked", "dispatched": False}]},
            ("--dispatch",),
            1,
            True,
        ),
    ],
)
def test_cli_exit_code_keeps_noop_and_dry_run_successful(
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
        v8_activation: dict[str, Any] | None = None,
        v8_activation_error: Exception | None = None,
        v8_queue: dict[str, Any] | None = None,
        v8_review: dict[str, Any] | None = None,
        v8_ledger: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.v8_activation = v8_activation
        self.v8_activation_error = v8_activation_error
        self.v8_queue = v8_queue
        self.v8_review = v8_review
        self.v8_ledger = v8_ledger

    def get_json(self, path: str) -> Any:
        if path.startswith(f"contents/{cd.QUOTE_V8_ACTIVATION_PATH}?"):
            if self.v8_activation_error is not None:
                raise self.v8_activation_error
            if self.v8_activation is None:
                raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
            return _b64(self.v8_activation)
        if path.startswith(f"contents/{cd.QUOTE_V8_QUEUE_PATH}?"):
            assert self.v8_queue is not None
            return _b64(self.v8_queue)
        if path.startswith(f"contents/{cd.QUOTE_V8_REVIEW_PATH}?"):
            assert self.v8_review is not None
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
    predecessor_digest: str = "sha256:" + ("7" * 64),
    v8_activation_error: Exception | None = None,
    v8_activation_release_id: str = "lordchrist-quote-v8-christmas-2026",
) -> _V8AwareClient:
    v7_queue = {
        "posts": [
            {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
            {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
        ]
    }
    v7_ledger = {
        "queue_digest": "sha256:" + ("7" * 64),
        "entries": {
            "lordchrist-christmas-a01": {
                "state": "published",
                "provider_effect": "verified",
                "message_id": 1662,
                "scheduled_slot": "evening",
                "published_at_utc": "2026-12-20T17:27:11Z",
            },
            "lordchrist-christmas-a47": a47_entry
            if a47_entry is not None
            else {
                "state": "published",
                "provider_effect": "verified",
                "message_id": 1663,
                "scheduled_slot": "morning",
                "published_at_utc": "2026-12-21T07:05:10Z",
            },
        },
    }

    def v8_post(sequence: int, publication_id: str, research_id: str) -> QuoteBatchPost:
        html_text = (
            f"Христос хранит Свой народ в испытаниях ({sequence}).\n\n"
            f"<i>— Автор {sequence}, «Работа {sequence}».</i>\n\n"
            f"#Цитата{sequence}"
        )
        return QuoteBatchPost(
            publication_id=publication_id,
            research_id=research_id,
            sequence=sequence,
            author=f"Автор {sequence}",
            work=f"Работа {sequence}",
            source_url=f"https://example.org/source/{sequence}",
            source_span_sha256=sha256_prefixed(f"source span {sequence}"),
            translation_sha256=sha256_prefixed(validate_format_a_html(html_text).body_text),
            html_text=html_text,
            preview_html_sha256=sha256_prefixed(html_text),
        )

    v8_queue_model = QuoteBatchQueue(
        schema_name="video-channel-manager.lordchrist-quote-batch-queue",
        schema_version=1,
        release_id="lordchrist-quote-v8-christmas-2026",
        predecessor_queue_digest=predecessor_digest,
        predecessor_ledger_sha256=sha256_prefixed("v7 predecessor ledger"),
        posts=(
            v8_post(1, "lordchrist-christmas-a12", "A12"),
            v8_post(2, "lordchrist-christmas-a58", "A58"),
        ),
    )
    v8_queue = v8_queue_model.model_dump(mode="json")
    v8_review = {
        "calendar": {
            "slots": [
                {"scheduled_on": "2026-12-21", "slot": "evening", "publication_id": "lordchrist-christmas-a12"},
                {"scheduled_on": "2026-12-22", "slot": "morning", "publication_id": "lordchrist-christmas-a58"},
            ]
        }
    }
    v8_activation = {
        "schema_name": cd.QUOTE_ACTIVATION_SCHEMA,
        "schema_version": 2,
        "release_id": v8_activation_release_id,
        "channel_username": "@lordchrist",
        "queue_digest": v8_queue_model.digest,
        "review_sha256": sha256_prefixed(json.dumps(v8_review).encode("utf-8")),
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }
    default_v8_ledger = {
        "release_id": "lordchrist-quote-v8-christmas-2026",
        "entries": {
            "lordchrist-christmas-a12": {
                "state": "pending",
                "provider_effect": "impossible",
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
    return _V8AwareClient(
        quote_queue=v7_queue,
        quote_review={"calendar": {"slots": []}},
        quote_ledger=v7_ledger,
        charnock_calendar={"schema_version": 4, "calendar_status": "scheduled", "slots": []},
        v8_activation=v8_activation,
        v8_activation_error=v8_activation_error,
        v8_queue=v8_queue,
        v8_review=v8_review,
        v8_ledger=default_v8_ledger if v8_ledger is None else v8_ledger,
    )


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
    "bad_a47",
    [
        {"state": "pending", "provider_effect": "impossible", "message_id": None, "published_at_utc": None},
        {
            "state": "skipped",
            "provider_effect": "impossible",
            "message_id": None,
            "published_at_utc": "2026-12-21T07:05:10Z",
        },
        {"state": "unknown", "provider_effect": "may_exist", "message_id": None, "published_at_utc": None},
        {
            "state": "published",
            "provider_effect": "verified",
            "message_id": True,
            "published_at_utc": "2026-12-21T07:05:10Z",
        },
    ],
    ids=["pending", "skipped", "unknown", "bool-message-id"],
)
def test_cloud_dispatch_v8_blocks_without_verified_a47_receipt(tmp_path: Path, bad_a47: dict[str, Any]) -> None:
    client = _v8_fixture(a47_entry=bad_a47)
    evening = datetime(2026, 12, 21, 20, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True)
    quote = _lane(report, "quote-batch")
    assert quote["action"] == "blocked"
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

    assert decision["action"] == "blocked"
    assert decision["reason"] == "unresolved_ledger_entry_not_in_queue:lordchrist-christmas-stray:unknown:may_exist"
    assert client.dispatches == []


def test_cloud_v8_blocks_later_unresolved_queue_entry_before_workflow_dispatch(tmp_path: Path) -> None:
    client = _v8_fixture()
    assert client.v8_ledger is not None
    client.v8_ledger["entries"]["lordchrist-christmas-a58"] = {
        "state": "unknown",
        "provider_effect": "may_exist",
        "intent_id": "later-intent",
        "attempted_at_utc": "2026-12-21T17:00:00Z",
    }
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

    assert decision["action"] == "blocked"
    assert decision["reason"] == "unresolved_no_retry:lordchrist-christmas-a58:pending:impossible"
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
    assert decision["reason"] == "invalid_v8_activation_schema"
    assert client.dispatches == []


@pytest.mark.parametrize("field", ["queue_digest", "review_sha256"])
def test_cloud_v8_activation_binds_exact_queue_and_review_digests(tmp_path: Path, field: str) -> None:
    client = _v8_fixture()
    assert client.v8_activation is not None
    client.v8_activation[field] = "sha256:" + ("9" * 64)
    evening = datetime(2026, 12, 21, 17, 15, tzinfo=UTC)
    decision = _lane(cd.evaluate_and_dispatch(client, now_utc=evening, state_dir=tmp_path, execute=True), "quote-batch")
    assert decision["action"] == "evidence_unknown"
    assert decision["reason"] == "v8_activation_digest_mismatch"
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
    assert decision["action"] == "blocked"
    assert decision["reason"] == "corrupt_terminal_entry:lordchrist-christmas-a12:published:verified"
    assert client.dispatches == []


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
