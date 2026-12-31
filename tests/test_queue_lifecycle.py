from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from video_channel_manager.queue_lifecycle import (
    BLOCKED,
    CONSISTENT,
    DRAINED,
    RECOVERY_OPEN,
    DRIFT_EXPIRED_CALENDAR,
    DRIFT_TERMINAL_WITH_PENDING,
    DRIFT_UNREADABLE,
    DRIFT_UNRESOLVED_EFFECT,
    NEAR_DRAIN_THRESHOLD,
    UNMONITORED,
    LifecycleRegistry,
    QueueDeclaration,
    QueueLifecycleError,
    drain_state,
    evaluate_queue,
    evaluate_registry,
    load_registry,
    load_registry_from_text,
    render,
)

ROOT = Path(__file__).resolve().parents[1]
TODAY = date(2026, 12, 12)


def _declaration(**overrides) -> QueueDeclaration:
    payload = {
        "queue_id": "test-queue",
        "report_key": "test_lane",
        "channel": "@test",
        "platform": "telegram",
        "executor": ".github/workflows/test-poster.yml",
        "lifecycle": "active",
        "owner": "FedorMilovanov",
    }
    payload.update(overrides)
    return QueueDeclaration.model_validate(payload)


def test_real_registry_is_valid_and_covers_every_platform() -> None:
    registry = load_registry(ROOT)
    assert len(registry.queues) == 40
    platforms = {queue.platform for queue in registry.queues}
    assert {"telegram", "vk", "instagram", "youtube"} <= platforms
    assert len(registry.queues) == len({queue.queue_id for queue in registry.queues})
    assert all(queue.executor for queue in registry.queues if queue.lifecycle == "active")


def test_terminal_queue_requires_disposition_and_pending_cards_are_drift() -> None:
    declaration = _declaration(lifecycle="retired", executor=None, terminal_disposition="executor retired")
    status = evaluate_queue(
        declaration,
        {
            "source_status": "complete",
            "published": 30,
            "pending": 30,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "undated",
        },
        today=TODAY,
    )
    assert status.terminal is True
    assert status.consistency == DRIFT_TERMINAL_WITH_PENDING
    assert "30 pending cards" in status.reasons[0]


def test_terminal_queue_without_pending_is_consistent() -> None:
    declaration = _declaration(lifecycle="archived", executor=None, terminal_disposition="superseded")
    status = evaluate_queue(
        declaration,
        {
            "source_status": "complete",
            "published": 12,
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert status.consistency == CONSISTENT
    assert status.reasons == ("terminal: superseded",)


def test_active_queue_with_expired_calendar_is_drift() -> None:
    status = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": 0,
            "pending": 12,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "expired",
        },
        today=TODAY,
    )
    assert status.consistency == DRIFT_EXPIRED_CALENDAR


def test_active_queue_fully_published_is_drained() -> None:
    status = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": 8,
            "entry_count": 8 + 0,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert status.consistency == DRAINED


@pytest.mark.parametrize("source_status", ["unavailable", "failed", "unknown"])
def test_unreadable_zero_counts_never_prove_a_drained_lane(source_status: str) -> None:
    status = evaluate_queue(
        _declaration(),
        {
            "source_status": source_status,
            "published": 0,
            "pending": 0,
            "unknown": 1,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert status.consistency == DRIFT_UNREADABLE
    assert status.pending is None
    assert status.published is None
    assert drain_state(status) is None


@pytest.mark.parametrize(
    ("unknown", "expected_consistency"),
    [(1, DRIFT_UNRESOLVED_EFFECT), (None, DRIFT_UNREADABLE), (True, DRIFT_UNREADABLE), (-1, DRIFT_UNREADABLE)],
)
def test_unknown_or_unproven_effect_inventory_never_proves_drained(unknown, expected_consistency) -> None:
    observed = {
        "source_status": "complete",
        "published": 24,
        "pending": 0,
        "ambiguous": 0,
        "pending_window_status": "none",
    }
    if unknown is not None:
        observed["unknown"] = unknown
    status = evaluate_queue(_declaration(), observed, today=TODAY)
    assert status.consistency == expected_consistency
    assert drain_state(status) is None


@pytest.mark.parametrize(
    ("ambiguous", "expected_consistency"),
    [(None, DRIFT_UNREADABLE), (True, DRIFT_UNREADABLE), (-1, DRIFT_UNREADABLE), (1, DRIFT_UNRESOLVED_EFFECT)],
)
def test_ambiguous_inventory_never_proves_drained(ambiguous, expected_consistency) -> None:
    observed = {
        "source_status": "complete",
        "published": 24,
        "pending": 0,
        "unknown": 0,
        "pending_window_status": "none",
    }
    if ambiguous is not None:
        observed["ambiguous"] = ambiguous
    status = evaluate_queue(_declaration(), observed, today=TODAY)
    assert status.consistency == expected_consistency
    assert drain_state(status) is None


@pytest.mark.parametrize(
    ("published", "pending", "window"),
    [(-1, 0, "none"), (8, -1, "none"), (8, 0, "expired"), (8, 1, "none")],
)
def test_invalid_counts_or_contradictory_schedule_never_prove_drained(published, pending, window) -> None:
    status = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": published,
            "pending": pending,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": window,
        },
        today=TODAY,
    )
    assert status.consistency == DRIFT_UNREADABLE
    assert drain_state(status) is None


def test_incomplete_counts_and_unresolved_runtime_binding_never_prove_drained() -> None:
    missing_published = evaluate_queue(
        _declaration(),
        {"source_status": "complete", "pending": 0, "unknown": 0, "ambiguous": 0},
        today=TODAY,
    )
    assert missing_published.consistency == DRIFT_UNREADABLE
    assert drain_state(missing_published) is None

    unresolved_runtime = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": 24,
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "runtime_status": "unresolved",
        },
        today=TODAY,
    )
    assert unresolved_runtime.consistency == DRIFT_UNREADABLE
    assert drain_state(unresolved_runtime) is None


def test_drain_state_separates_drained_from_the_countdown() -> None:
    empty = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": 8,
            "entry_count": 8 + 0,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert drain_state(empty) == {
        "queue_id": "test-queue",
        "report_key": "test_lane",
        "pending": 0,
        "state": "drained",
    }

    countdown = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "ambiguous": 0,
            "published": 20,
            "entry_count": 20 + NEAR_DRAIN_THRESHOLD,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "unknown": 0,
            "pending": NEAR_DRAIN_THRESHOLD,
            "pending_window_status": "open",
        },
        today=TODAY,
    )
    assert drain_state(countdown) == {
        "queue_id": "test-queue",
        "report_key": "test_lane",
        "pending": NEAR_DRAIN_THRESHOLD,
        "state": "near_drain",
    }

    healthy = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "ambiguous": 0,
            "published": 2,
            "entry_count": 2 + NEAR_DRAIN_THRESHOLD + 1,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "unknown": 0,
            "pending": NEAR_DRAIN_THRESHOLD + 1,
            "pending_window_status": "open",
        },
        today=TODAY,
    )
    assert drain_state(healthy) is None

    # Blocked is not proof of drain.
    blocked_empty = evaluate_queue(
        _declaration(lifecycle="blocked", executor=None),
        {
            "source_status": "complete",
            "published": 8,
            "entry_count": 8 + 0,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert drain_state(blocked_empty) is None

    # A terminal queue is out of scope for the drain countdown.
    terminal = evaluate_queue(
        _declaration(lifecycle="retired", executor=None, terminal_disposition="retired"),
        {
            "source_status": "complete",
            "published": 8,
            "entry_count": 8 + 0,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "pending": 0,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "none",
        },
        today=TODAY,
    )
    assert drain_state(terminal) is None


def test_unreadable_evidence_is_drift() -> None:
    status = evaluate_queue(
        _declaration(),
        {
            "source_status": "invalid_schema_or_binding",
            "published": 1,
            "pending": 1,
            "pending_window_status": "undated",
        },
        today=TODAY,
    )
    assert status.consistency == DRIFT_UNREADABLE


def test_blocked_and_unmonitored_states() -> None:
    blocked = evaluate_queue(
        _declaration(lifecycle="blocked", executor=None),
        {
            "source_status": "complete",
            "published": 2,
            "entry_count": 2 + NEAR_DRAIN_THRESHOLD + 1,
            "skipped": 0,
            "blocked": 0,
            "runtime_status": "bound",
            "pending": 8,
            "unknown": 0,
            "ambiguous": 0,
            "pending_window_status": "undated",
        },
        today=TODAY,
    )
    assert blocked.consistency == BLOCKED
    unmonitored = evaluate_queue(_declaration(report_key=None), None, today=TODAY)
    assert unmonitored.consistency == UNMONITORED
    assert unmonitored.observed_state == "not_reported"


def test_active_queue_requires_executor() -> None:
    with pytest.raises(ValidationError, match="requires an executor"):
        _declaration(executor=None)


def test_terminal_disposition_only_on_terminal_queues() -> None:
    with pytest.raises(ValidationError, match="requires a terminal_disposition"):
        _declaration(lifecycle="retired", executor=None)
    with pytest.raises(ValidationError, match="cannot declare a terminal_disposition"):
        _declaration(terminal_disposition="unexpected")


def test_registry_rejects_duplicate_identity() -> None:
    payload = {
        "schema_name": "video-channel-manager.queue-lifecycle-registry",
        "schema_version": 1,
        "as_of_date": "2026-12-12",
        "queues": [
            {
                "queue_id": "same",
                "report_key": "same",
                "channel": "@a",
                "platform": "telegram",
                "executor": ".github/workflows/a.yml",
                "lifecycle": "active",
                "owner": "FedorMilovanov",
            },
            {
                "queue_id": "same",
                "report_key": "same",
                "channel": "@b",
                "platform": "telegram",
                "executor": ".github/workflows/b.yml",
                "lifecycle": "active",
                "owner": "FedorMilovanov",
            },
        ],
    }
    with pytest.raises(QueueLifecycleError, match="unique"):
        load_registry_from_text(json.dumps(payload))


def test_registry_rejects_unknown_schema_and_malformed_json() -> None:
    with pytest.raises(QueueLifecycleError, match="invalid lifecycle registry JSON"):
        load_registry_from_text("{")
    with pytest.raises(QueueLifecycleError, match="invalid lifecycle registry"):
        load_registry_from_text(json.dumps({"schema_name": "other", "schema_version": 1, "queues": []}))


def test_missing_registry_is_fail_closed(tmp_path: Path) -> None:
    with pytest.raises(QueueLifecycleError, match="missing"):
        load_registry(tmp_path)


def test_evaluate_registry_keeps_declaration_order_and_renders() -> None:
    registry = LifecycleRegistry.model_validate(
        {
            "schema_name": "video-channel-manager.queue-lifecycle-registry",
            "schema_version": 1,
            "as_of_date": "2026-12-12",
            "queues": [
                {
                    "queue_id": "alpha",
                    "report_key": "alpha_lane",
                    "channel": "@a",
                    "platform": "telegram",
                    "executor": ".github/workflows/a.yml",
                    "lifecycle": "active",
                    "owner": "FedorMilovanov",
                },
                {
                    "queue_id": "beta",
                    "report_key": None,
                    "channel": "@b",
                    "platform": "vk",
                    "executor": None,
                    "lifecycle": "blocked",
                    "owner": "FedorMilovanov",
                },
            ],
        }
    )
    statuses = evaluate_registry(
        registry,
        {
            "alpha_lane": {
                "source_status": "complete",
                "ambiguous": 0,
                "published": 3,
                "entry_count": 3 + 4,
                "skipped": 0,
                "blocked": 0,
                "runtime_status": "bound",
                "pending": 4,
                "unknown": 0,
                "pending_window_status": "undated",
            }
        },
        today=TODAY,
    )
    assert [status.queue_id for status in statuses] == ["alpha", "beta"]
    assert statuses[0].consistency == CONSISTENT
    assert statuses[1].consistency == UNMONITORED
    lines = render(statuses)
    assert lines[0].startswith("  [consistent] alpha")
    assert "[unmonitored] beta" in lines[1]


def _series(**overrides):
    row = dict(
        source_status="complete",
        entry_count=8,
        published=6,
        pending=0,
        skipped=2,
        blocked=0,
        expired_skips=["melchizedek", "one-sacrifice"],
        unknown=0,
        ambiguous=0,
        runtime_status="bound",
        pending_window_status="none",
    )
    row.update(overrides)
    return evaluate_queue(load_registry(ROOT).by_report_key()["quiz_s04"], row, today=TODAY)


@pytest.mark.parametrize(
    "change",
    [
        {},
        dict(published=5, pending=1, pending_window_status="future"),
        dict(skipped=0, blocked=2, expired_skips=[]),
        dict(skipped=0, published=8),
    ],
)
def test_calendar_completion_does_not_close_content(change):
    status = _series(**change)
    assert status.consistency == RECOVERY_OPEN
    assert drain_state(status) is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("runtime_status", None),
        ("pending_window_status", None),
        ("entry_count", 7),
        ("entry_count", True),
        ("blocked", None),
        ("skipped", False),
        ("execution_status", "editorial_hold"),
        ("unknown", 1),
    ],
)
def test_no_false_drain_when_evidence_is_incomplete(field, value):
    complete = dict(skipped=0, expired_skips=[], published=8)
    assert _series(**complete).consistency == DRAINED
    complete[field] = value
    assert drain_state(_series(**complete)) is None


def test_duplicate_keys_and_boolean_version_rejected():
    text = (ROOT / "docs/operations/queue-lifecycle-registry-v1.json").read_text()
    for version in ["true", '1,"schema_version":1']:
        with pytest.raises(QueueLifecycleError):
            load_registry_from_text(text.replace('"schema_version": 1', '"schema_version": ' + version))


def test_registry_cannot_redirect_or_duplicate_a_report_key():
    registry = load_registry(ROOT)
    values = registry.model_dump()
    values["queues"][0]["report_key"] = "quiz_s04"
    with pytest.raises(ValidationError, match="report_key"):
        LifecycleRegistry.model_validate(values)


@pytest.mark.parametrize(
    "patch",
    [
        {"review_ids": ["miss"]},
        {"unknown_ids": ["maybe"]},
        {"review_days": {"miss": 2}},
        {"runtime_status": "ledger_only"},
    ],
)
def test_contradictory_ids_or_unbound_coverage_never_imply_drain(patch):
    assert drain_state(_series(published=8, skipped=0, expired_skips=[], **patch)) is None


@pytest.mark.parametrize(
    "first,expected",
    [
        ("2026-12-12", CONSISTENT),
        ("2026-12-11", DRIFT_EXPIRED_CALENDAR),
        (None, DRIFT_UNREADABLE),
        ("2026-12-13", DRIFT_UNREADABLE),
    ],
)
def test_mixed_calendar_distinguishes_today_from_past_slots(first, expected):
    status = _series(
        published=0,
        pending=8,
        skipped=0,
        expired_skips=[],
        pending_window_status="mixed",
        pending_schedule={"earliest": first, "latest": "2026-12-15"},
    )
    assert status.consistency == expected
    assert drain_state(status) is None


def test_reported_window_matches_the_classification_it_drives() -> None:
    """A resolved window must be reported, not the raw `mixed` the producer emits.

    `mixed` means "starts before today, ends after". It is only resolvable with `today`,
    and `evaluate_queue` resolves it to `expired`/`today` to pick a drift. Reporting the
    untouched input contradicted both the reason and the `drift_` consistency.
    """

    def status(today, earliest, latest):
        return evaluate_queue(
            _declaration(),
            {
                "source_status": "complete",
                "runtime_status": "bound",
                "published": 0,
                "pending": 3,
                "skipped": 0,
                "blocked": 0,
                "unknown": 0,
                "ambiguous": 0,
                "entry_count": 3,
                "pending_window_status": "mixed",
                "pending_schedule": {"earliest": earliest, "latest": latest},
            },
            today=today,
        )

    past, present = date(2026, 12, 1), date(2026, 12, 10)
    stale = status(present, past.isoformat(), "2026-12-20")
    assert stale.consistency == DRIFT_EXPIRED_CALENDAR
    assert stale.pending_window_status == "expired"

    # Same raw input, different day: the lane opens today, so nothing was missed yet.
    opening = status(past, past.isoformat(), "2026-12-20")
    assert opening.pending_window_status == "today"

    # Outside the dated range the raw value is authoritative and must not be rewritten.
    future = evaluate_queue(
        _declaration(),
        {
            "source_status": "complete",
            "published": 0,
            "pending": 1,
            "skipped": 0,
            "blocked": 0,
            "unknown": 0,
            "ambiguous": 0,
            "entry_count": 1,
            "pending_window_status": "future",
        },
        today=present,
    )
    assert future.pending_window_status == "future"


def test_every_declared_executor_is_a_workflow_that_exists() -> None:
    """`executor` is a free string and nothing resolves it, so a typo is invisible.

    The lifecycle report shows the executor path beside a queue, which reads as "this
    workflow is what drains it". If that file does not exist there is no executor at
    all, and nothing currently notices. Every declared path resolves today; pin it.
    """
    registry = load_registry(ROOT)
    declared = [queue.executor for queue in registry.queues if queue.executor]
    assert declared, "registry declares no executors; the check would be vacuous"
    missing = [path for path in declared if not (ROOT / path).is_file()]
    assert missing == []
    assert all(path.startswith(".github/workflows/") and path.endswith(".yml") for path in declared)


@pytest.mark.parametrize(
    ("source", "expected_reason"),
    [
        ("not_activated", "no activation in the inspected trees"),
        ("activation_without_ledger", "activation present, awaiting first ledger, receipts unknown"),
    ],
)
def test_quote_before_first_ledger_cannot_imply_receipts_or_drain(source, expected_reason):
    registry = load_registry(ROOT)
    quote = next(queue for queue in registry.queues if queue.report_key == "quote_v10")
    assert quote.activation_path and quote.release_id
    observation = {"source_status": source, "planned_count": 2, "published": 2, "pending": 0}
    status = evaluate_queue(quote, observation, today=TODAY)
    assert status.consistency == "inventory_only"
    assert status.reasons == (expected_reason,)
    assert status.published is None and status.pending is None and status.unknown is None
    assert status.observed_state == source
    # The same incomplete source on a lane without an activation contract stays unreadable.
    assert evaluate_queue(_declaration(), observation, today=TODAY).consistency == DRIFT_UNREADABLE


def test_calendar_receipts_alone_do_not_close_a_reissue_queue():
    status = evaluate_queue(
        _declaration(),
        dict.fromkeys(("pending", "skipped", "blocked", "unknown", "ambiguous"), 0)
        | {"source_status": "complete", "runtime_status": "calendar_owned", "entry_count": 1, "published": 1},
        today=TODAY,
    )
    assert status.consistency == "inventory_only"
    assert status.published == 1 and status.pending == 0
    assert "calendar" in status.reasons[0]
