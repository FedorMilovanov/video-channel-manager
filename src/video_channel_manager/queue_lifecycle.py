"""Durable queue-lifecycle contract shared by every publication platform.

The backlog report used to reverse-engineer a queue's fate from workflow YAML and
side-car JSON: a retired executor job (``if: false &&``) left its ledger forever
``pending``, so "standing" and "closed" were indistinguishable.  This module makes
the disposition explicit, durable and checkable.

A queue declares its lifecycle in ``docs/operations/queue-lifecycle-registry-v1.json``.
The evaluator compares that declaration with the ledger evidence the report already
reads and reports drift instead of silently trusting either side.  Terminal states
(``retired``, ``archived``, ``replaced``) are first-class: a terminal queue that
still carries pending cards is a defect, not a healthy backlog.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

REGISTRY_PATH = Path("docs/operations/queue-lifecycle-registry-v1.json")
REGISTRY_SCHEMA = "video-channel-manager.queue-lifecycle-registry"

Lifecycle = Literal["active", "blocked", "retired", "archived", "replaced"]
TERMINAL_LIFECYCLES = frozenset({"retired", "archived", "replaced"})
Recovery = Literal["none", "reissue", "catch_up", "new_release"]

CONSISTENT = "consistent"
DRIFT_TERMINAL_WITH_PENDING = "drift_terminal_with_pending"
DRIFT_NO_EXECUTOR = "drift_no_executor"
DRIFT_UNREADABLE = "drift_unreadable_evidence"
DRIFT_UNRESOLVED_EFFECT = "drift_unresolved_provider_effect"
DRIFT_EXPIRED_CALENDAR = "drift_expired_calendar"
DRAINED = "drained"
BLOCKED = "blocked"
UNMONITORED = "unmonitored"
NEAR_DRAIN_THRESHOLD = 7


class QueueLifecycleError(ValueError):
    """The lifecycle registry is malformed or internally inconsistent."""


class QueueDeclaration(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queue_id: str = Field(min_length=3, max_length=160)
    report_key: str | None = Field(default=None, max_length=80)
    channel: str = Field(min_length=2, max_length=80)
    platform: Literal["telegram", "vk", "instagram", "youtube"]
    executor: str | None = Field(default=None, max_length=200)
    state_ref: str | None = Field(default=None, max_length=160)
    ledger_path: str | None = Field(default=None, max_length=240)
    lifecycle: Lifecycle
    terminal_disposition: str | None = Field(default=None, max_length=200)
    recovery: Recovery = "none"
    digest_binding: str | None = Field(default=None, max_length=160)
    owner: str = Field(min_length=2, max_length=80)

    @model_validator(mode="after")
    def _bind_terminal_state(self) -> "QueueDeclaration":
        if self.lifecycle in TERMINAL_LIFECYCLES and not self.terminal_disposition:
            raise QueueLifecycleError(f"terminal queue {self.queue_id} requires a terminal_disposition")
        if self.lifecycle not in TERMINAL_LIFECYCLES and self.terminal_disposition:
            raise QueueLifecycleError(f"non-terminal queue {self.queue_id} cannot declare a terminal_disposition")
        if self.lifecycle == "active" and not self.executor:
            raise QueueLifecycleError(f"active queue {self.queue_id} requires an executor")
        return self


class LifecycleRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_name: str = Field(pattern=rf"^{REGISTRY_SCHEMA}$")
    schema_version: Literal[1]
    as_of_date: str
    queues: tuple[QueueDeclaration, ...]

    @model_validator(mode="after")
    def _unique_identity(self) -> "LifecycleRegistry":
        ids = [queue.queue_id for queue in self.queues]
        if len(ids) != len(set(ids)):
            raise QueueLifecycleError("queue_id values must be unique")
        keys = [queue.report_key for queue in self.queues if queue.report_key]
        if len(keys) != len(set(keys)):
            raise QueueLifecycleError("report_key values must be unique")
        return self

    def by_report_key(self) -> dict[str, QueueDeclaration]:
        return {queue.report_key: queue for queue in self.queues if queue.report_key}


class QueueStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    queue_id: str
    report_key: str | None = None
    channel: str
    platform: str
    executor: str | None = None
    declared_lifecycle: Lifecycle
    terminal: bool
    observed_state: str
    published: int | None = None
    pending: int | None = None
    unknown: int | None = None
    ambiguous: int | None = None
    runtime_status: str | None = None
    pending_window_status: str | None = None
    consistency: str
    reasons: tuple[str, ...] = ()


def load_registry_from_text(text: str) -> LifecycleRegistry:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise QueueLifecycleError(f"invalid lifecycle registry JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise QueueLifecycleError("lifecycle registry must be a JSON object")
    try:
        return LifecycleRegistry.model_validate(payload)
    except Exception as exc:  # pydantic ValidationError
        raise QueueLifecycleError(f"invalid lifecycle registry: {exc}") from exc


def load_registry(root: Path) -> LifecycleRegistry:
    path = root / REGISTRY_PATH
    if not path.is_file():
        raise QueueLifecycleError(f"lifecycle registry is missing: {path}")
    return load_registry_from_text(path.read_text(encoding="utf-8"))


def _observed_int(stats: dict[str, Any], key: str) -> int | None:
    value = stats.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def evaluate_queue(
    declaration: QueueDeclaration,
    observed: dict[str, Any] | None,
    *,
    today: date,
) -> QueueStatus:
    """Combine a durable declaration with observed ledger evidence."""

    if observed is None:
        return QueueStatus(
            queue_id=declaration.queue_id,
            report_key=declaration.report_key,
            channel=declaration.channel,
            platform=declaration.platform,
            executor=declaration.executor,
            declared_lifecycle=declaration.lifecycle,
            terminal=declaration.lifecycle in TERMINAL_LIFECYCLES,
            observed_state="not_reported",
            consistency=UNMONITORED,
            reasons=("no report lane reads this queue; the platform is outside the daily diagnostic",),
        )

    source_status = observed.get("source_status")
    if source_status != "complete":
        unreadable_reasons = [f"evidence unreadable: {source_status}"]
        consistency = DRIFT_UNREADABLE
        if declaration.lifecycle == "blocked":
            consistency = BLOCKED
            unreadable_reasons.append("declared blocked by an editorial or provider gate")
        return QueueStatus(
            queue_id=declaration.queue_id,
            report_key=declaration.report_key,
            channel=declaration.channel,
            platform=declaration.platform,
            executor=declaration.executor,
            declared_lifecycle=declaration.lifecycle,
            terminal=declaration.lifecycle in TERMINAL_LIFECYCLES,
            observed_state=str(source_status),
            consistency=consistency,
            reasons=tuple(unreadable_reasons),
        )

    published = _observed_int(observed, "published")
    pending = _observed_int(observed, "pending")
    unknown = _observed_int(observed, "unknown")
    ambiguous = _observed_int(observed, "ambiguous")
    runtime_status = observed.get("runtime_status")
    runtime_status = runtime_status if isinstance(runtime_status, str) else None
    if published is not None and published < 0:
        published = None
    if pending is not None and pending < 0:
        pending = None
    if unknown is not None and unknown < 0:
        unknown = None
    if ambiguous is not None and ambiguous < 0:
        ambiguous = None
    window = observed.get("pending_window_status")
    window = window if isinstance(window, str) else None
    reasons: list[str] = []
    consistency = CONSISTENT
    if declaration.lifecycle == "blocked":
        consistency = BLOCKED
        reasons.append("declared blocked by an editorial or provider gate")
        if unknown is None:
            reasons.append("unresolved provider-effect count is missing or invalid")
        elif unknown > 0:
            reasons.append(f"{unknown} unresolved provider effect(s) remain")
        if ambiguous is None:
            reasons.append("ambiguous receipt count is missing or invalid")
        elif ambiguous > 0:
            reasons.append(f"{ambiguous} ambiguous receipt(s) remain")
    elif unknown is None:
        consistency = DRIFT_UNREADABLE
        reasons.append("unresolved provider-effect count is missing or invalid")
    elif unknown > 0:
        consistency = DRIFT_UNRESOLVED_EFFECT
        reasons.append(f"{unknown} unresolved provider effect(s) prevent a drained conclusion")
    elif ambiguous is None:
        consistency = DRIFT_UNREADABLE
        reasons.append("ambiguous receipt count is missing or invalid")
    elif ambiguous > 0:
        consistency = DRIFT_UNRESOLVED_EFFECT
        reasons.append(f"{ambiguous} ambiguous receipt(s) prevent a drained conclusion")
    elif published is None or pending is None:
        consistency = DRIFT_UNREADABLE
        reasons.append("published/pending counts are missing or invalid")
    elif (pending == 0 and window not in (None, "none")) or (pending > 0 and window == "none"):
        consistency = DRIFT_UNREADABLE
        reasons.append("pending count contradicts the reported schedule window")
    elif runtime_status is not None and runtime_status != "bound":
        consistency = DRIFT_UNREADABLE
        reasons.append("runtime schedule/ledger binding is unresolved")
    elif declaration.lifecycle in TERMINAL_LIFECYCLES:
        if pending:
            consistency = DRIFT_TERMINAL_WITH_PENDING
            reasons.append(f"terminal queue still carries {pending} pending cards")
        else:
            reasons.append(f"terminal: {declaration.terminal_disposition}")
    elif declaration.lifecycle == "active":
        if not declaration.executor:
            consistency = DRIFT_NO_EXECUTOR
            reasons.append("active queue has no executor")
        elif window == "expired":
            consistency = DRIFT_EXPIRED_CALENDAR
            reasons.append("active queue's calendar window has expired")
        elif pending == 0:
            consistency = DRAINED
            reasons.append("active queue is fully published")
        else:
            reasons.append("active and executable")

    return QueueStatus(
        queue_id=declaration.queue_id,
        report_key=declaration.report_key,
        channel=declaration.channel,
        platform=declaration.platform,
        executor=declaration.executor,
        declared_lifecycle=declaration.lifecycle,
        terminal=declaration.lifecycle in TERMINAL_LIFECYCLES,
        observed_state="complete" if source_status == "complete" else str(source_status),
        published=published,
        pending=pending,
        unknown=unknown,
        ambiguous=ambiguous,
        runtime_status=runtime_status,
        pending_window_status=window,
        consistency=consistency,
        reasons=tuple(reasons),
    )


def evaluate_registry(
    registry: LifecycleRegistry,
    observed: dict[str, dict[str, Any]],
    *,
    today: date,
) -> list[QueueStatus]:
    return [
        evaluate_queue(
            queue,
            observed.get(queue.report_key) if queue.report_key is not None else None,
            today=today,
        )
        for queue in registry.queues
    ]


def drain_state(status: QueueStatus) -> dict[str, Any] | None:
    """Classify remaining occupancy: ``never_again`` vs ``not_yet`` (countdown).

    A terminal queue is out of scope.  A lane with no pending cards will never
    publish again; a lane with a small remaining backlog is on a countdown.
    This is the consequence of ``DRAINED``: the state is named and acted on.
    """

    if (
        status.terminal
        or status.published is None
        or status.pending is None
        or status.unknown != 0
        or status.ambiguous != 0
        or status.runtime_status == "unresolved"
        or status.consistency not in {CONSISTENT, DRAINED, BLOCKED}
        or status.observed_state != "complete"
    ):
        return None
    if status.pending == 0:
        return {
            "queue_id": status.queue_id,
            "report_key": status.report_key,
            "pending": 0,
            "state": "never_again",
        }
    if status.pending <= NEAR_DRAIN_THRESHOLD:
        return {
            "queue_id": status.queue_id,
            "report_key": status.report_key,
            "pending": status.pending,
            "state": "not_yet",
        }
    return None


def render(statuses: list[QueueStatus]) -> list[str]:
    lines: list[str] = []
    for status in statuses:
        counts = (
            f"published={status.published}, pending={status.pending}"
            if status.published is not None or status.pending is not None
            else "counts=not reported"
        )
        window = f", window={status.pending_window_status}" if status.pending_window_status else ""
        reasons = "; ".join(status.reasons)
        lines.append(
            f"  [{status.consistency}] {status.queue_id} ({status.channel}, {status.platform}) "
            f"declared={status.declared_lifecycle} terminal={str(status.terminal).lower()} "
            f"{counts}{window} — {reasons}"
        )
    return lines
