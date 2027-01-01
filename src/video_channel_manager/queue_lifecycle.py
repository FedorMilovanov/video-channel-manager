"""Read-only comparison of declared queue lifecycle and observed report evidence.

Executor disposition never grants publication rights or cancels a content task.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .telegram_evidence import parse_evidence

REGISTRY_PATH = Path("docs/operations/queue-lifecycle-registry-v1.json")

Lifecycle = Literal["active", "blocked", "retired", "archived", "replaced"]
TERMINAL_LIFECYCLES = frozenset({"retired", "archived", "replaced"})
Recovery = Literal["none", "reissue", "catch_up", "new_release"]

CONSISTENT = "consistent"
DRIFT_TERMINAL_WITH_PENDING = "drift_terminal_with_pending"
RECOVERY_OPEN = "recovery_open"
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
    report_key: str | None = Field(default=None, min_length=1, max_length=80)
    channel: str = Field(min_length=2, max_length=80)
    platform: Literal["telegram", "vk", "instagram", "youtube"]
    executor: str | None = Field(default=None, max_length=200)
    state_ref: str | None = Field(default=None, max_length=160)
    ledger_path: str | None = Field(default=None, max_length=240)
    activation_path: str | None = Field(default=None, max_length=240)
    release_id: str | None = Field(default=None, max_length=160)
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

    schema_name: Literal["video-channel-manager.queue-lifecycle-registry"]
    schema_version: Literal[1]
    as_of_date: date
    queues: tuple[QueueDeclaration, ...] = Field(min_length=1)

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
    skipped: int | None = None
    blocked: int | None = None
    unknown: int | None = None
    ambiguous: int | None = None
    runtime_status: str | None = None
    pending_window_status: str | None = None
    consistency: str
    reasons: tuple[str, ...] = ()


def load_registry_from_text(text: str) -> LifecycleRegistry:
    try:
        payload = parse_evidence(text)
    except ValueError as exc:
        raise QueueLifecycleError(f"invalid lifecycle registry JSON: {exc}") from exc
    if not isinstance(payload, dict) or type(payload.get("schema_version")) is not int:
        raise QueueLifecycleError("invalid lifecycle registry object or version")
    try:
        return LifecycleRegistry.model_validate(payload)
    except ValueError as exc:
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

    stats = observed or {}
    source = str(stats.get("source_status", "not_reported"))
    terminal = declaration.lifecycle in TERMINAL_LIFECYCLES
    runtime = stats.get("runtime_status")
    window = stats.get("pending_window_status")

    def count(key: str) -> int | None:
        value = _observed_int(stats, key)
        return value if source == "complete" and value is not None and value >= 0 else None

    published, pending, skipped, blocked, unknown, ambiguous = map(
        count, ("published", "pending", "skipped", "blocked", "unknown", "ambiguous")
    )
    # A mixed window can start today (no missed date yet) or in the past.
    # Only classify it when the dated range actually straddles the report day.
    if window == "mixed" and pending:
        schedule = stats.get("pending_schedule")
        if isinstance(schedule, dict):
            try:
                first = date.fromisoformat(schedule["earliest"])
                last = date.fromisoformat(schedule["latest"])
            except (KeyError, TypeError, ValueError):
                pass
            else:
                if first <= today <= last and first < last:
                    window = "expired" if first < today else "today"
    consistency = DRIFT_UNREADABLE
    if observed is None:
        consistency, reason = UNMONITORED, "no observation for this queue"
    elif declaration.activation_path and source == "not_activated":
        consistency, reason = "inventory_only", "no activation in the inspected trees"
    elif declaration.activation_path and source == "activation_without_ledger":
        consistency, reason = "inventory_only", "activation present, awaiting first ledger, receipts unknown"
    elif source != "complete":
        reason = "incomplete evidence; reconcile first"
    elif unknown or ambiguous:
        consistency, reason = DRIFT_UNRESOLVED_EFFECT, "unresolved effects or receipts; reconcile first"
    elif unknown is None or ambiguous is None or pending is None or published is None:
        reason = "incomplete count evidence"
    elif terminal:
        consistency = DRIFT_TERMINAL_WITH_PENDING if pending else CONSISTENT
        reason = f"{pending} pending cards; no replay" if pending else f"terminal: {declaration.terminal_disposition}"
    elif declaration.lifecycle == "blocked" or stats.get("execution_status"):
        consistency, reason = BLOCKED, "executor on hold; review evidence without replay"
    elif (stats.get("review_ids") and not (blocked or skipped)) or stats.get("unknown_ids"):
        reason = "review IDs contradict receipt counts; reconcile first"
    elif runtime == "unresolved":
        reason = "release binding unresolved; reconcile first"
    elif skipped or blocked or stats.get("expired_skips"):
        consistency, reason = RECOVERY_OPEN, "review skipped or blocked cards; calendar exhaustion does not close them"
    elif (window == "expired" and pending) or stats.get("review_days"):
        consistency, reason = DRIFT_EXPIRED_CALENDAR, "review elapsed slots without replay"
    elif skipped is None or blocked is None or count("entry_count") != published + pending or published + pending == 0:
        reason = "missing or inconsistent publication inventory"
    elif runtime == "ledger_only":
        consistency, reason = "inventory_only", "ledger counts only; verify full release before inferring completion"
    elif runtime in ("historical_receipts", "calendar_owned"):
        consistency, reason = "inventory_only", "check article receipts and calendar separately"
    elif runtime != "bound":
        reason = "release coverage not proven"
    elif (pending == 0 and window != "none") or (pending and window not in ("future", "today", "open", "undated")):
        reason = "missing or inconsistent schedule evidence"
    elif pending:
        consistency, reason = CONSISTENT, "pending inventory; not dispatch authority"
    else:
        consistency, reason = DRAINED, "all cards in this bound release have verified receipts"

    return QueueStatus(
        queue_id=declaration.queue_id,
        report_key=declaration.report_key,
        channel=declaration.channel,
        platform=declaration.platform,
        executor=declaration.executor,
        declared_lifecycle=declaration.lifecycle,
        terminal=terminal,
        observed_state=source,
        published=published,
        pending=pending,
        skipped=skipped,
        blocked=blocked,
        unknown=unknown,
        ambiguous=ambiguous,
        runtime_status=runtime if isinstance(runtime, str) else None,
        # Report the window this evaluation actually classified. The producer emits
        # `mixed` and only here is it resolved against `today`; re-emitting the raw
        # input would show `window=mixed` on a lane already drift_expired_calendar.
        pending_window_status=window if isinstance(window, str) else None,
        consistency=consistency,
        reasons=(reason,),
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
    """Describe only the bound release, never the future of a channel."""
    if (
        status.consistency not in (CONSISTENT, DRAINED)
        or status.terminal
        or status.pending is None
        or status.pending > NEAR_DRAIN_THRESHOLD
    ):
        return None
    return {
        "queue_id": status.queue_id,
        "report_key": status.report_key,
        "pending": status.pending,
        "state": "near_drain" if status.pending else DRAINED,
    }


def render(statuses: list[QueueStatus]) -> list[str]:
    lines: list[str] = []
    for status in statuses:
        counts = (
            f"published={status.published}, pending={status.pending}, skipped={status.skipped}, blocked={status.blocked}, unknown={status.unknown}, ambiguous={status.ambiguous}"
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
