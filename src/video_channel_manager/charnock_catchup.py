"""Safe catch-up planning for Charnock slots whose reviewed date has passed.

The V3 recovery calendar gave every deleted Charnock message a new Tuesday or
Friday date.  When a scheduled run is lost -- a delayed cron, a main-line race, a
blocked approval -- the slot's date passes and the writer's ``due today`` check
can never select it again: the stall is irreversible by design.

This module makes the stall reversible without weakening anything:

* ``plan_catchup`` is read-only.  It proves from the durable ledger that a slot
  was never reissued (the original message is still the live verified receipt and
  no ``scheduled_reissue`` exists), and proposes the next free Tuesday/Friday.
* ``CatchupApproval`` is a separate, digest-bound artifact naming the exact slots
  and their new dates.  It is worthless if the calendar changes, if a slot was
  already reissued, or if the new date conflicts with another reservation.
* ``apply_catchup`` refuses to write anything without a valid approval, and never
  writes inside the repository unless the caller names an output path.

Nothing here sends a message.  The existing writer still owns the exact-once
send, the editorial release approval and the public readback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from video_channel_manager.lordchrist_charnock_reschedule import (
    CHARNOCK_EDITORIAL_HOLDS,
    V3_CALENDAR,
    V3_CALENDAR_IDS,
    load_recovery_calendar_v3,
)

CATCHUP_SCHEMA = "video-channel-manager.lordchrist-charnock-catchup"
CATCHUP_REGISTRY_PATH = Path("content/telegram/lordchrist/telegraph-v1/charnock/charnock-catchup-v1.json")
ALLOWED_WEEKDAYS = (1, 4)  # Tuesday, Friday -- the reviewed Charnock calendar
TERMINAL_RECEIPT_STATES = {("verified", "verified"), ("sent", "verified_by_api")}
CANONICAL_CHANNEL_ID = -1001295216957


class CharnockCatchupError(ValueError):
    """A catch-up plan or approval is unsafe, stale or malformed."""


class CatchupSlot(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    publication_id: str = Field(min_length=3, max_length=80)
    new_scheduled_on_moscow: date
    reason: Literal["missed_slot"] = "missed_slot"

    @field_validator("new_scheduled_on_moscow", mode="before")
    @classmethod
    def _iso_date(cls, value: Any) -> Any:
        return value

    @model_validator(mode="after")
    def _reviewed_calendar_day(self) -> "CatchupSlot":
        if self.publication_id not in V3_CALENDAR_IDS:
            raise CharnockCatchupError("catch-up names a slot outside the V3 calendar")
        if self.publication_id in CHARNOCK_EDITORIAL_HOLDS:
            raise CharnockCatchupError("the editorial send hold cannot be cleared by a catch-up")
        if self.new_scheduled_on_moscow.weekday() not in ALLOWED_WEEKDAYS:
            raise CharnockCatchupError("catch-up must keep the Tuesday/Friday Charnock calendar")
        return self


class CatchupApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-charnock-catchup"]
    schema_version: Literal[1]
    project_key: Literal["lord-god-strength"]
    channel: Literal["@lordchrist"]
    calendar_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    slots: tuple[CatchupSlot, ...]
    approved_by: str = Field(min_length=3, max_length=120)
    approved_at_utc: datetime
    owning_issue: int = Field(ge=1)

    @model_validator(mode="after")
    def _unique_slots(self) -> "CatchupApproval":
        ids = [slot.publication_id for slot in self.slots]
        if not ids or len(ids) != len(set(ids)):
            raise CharnockCatchupError("catch-up must name at least one slot, each at most once")
        return self


def calendar_digest(root: Path) -> str:
    try:
        raw = (root / V3_CALENDAR).read_bytes()
    except OSError as exc:
        raise CharnockCatchupError(f"cannot read the pinned V3 calendar: {exc}") from exc
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def _as_ledger_document(ledger: dict[str, Any]) -> dict[str, Any]:
    """Accept either the durable ledger document or its bare entries mapping."""

    if not isinstance(ledger, dict):
        raise CharnockCatchupError("ledger evidence must be an object")
    if isinstance(ledger.get("entries"), dict):
        return ledger
    if all(isinstance(value, dict) for value in ledger.values()):
        return {"entries": ledger}
    raise CharnockCatchupError("ledger evidence lacks an entries mapping")


def _entry(ledger: dict[str, Any], publication_id: str) -> dict[str, Any] | None:
    entry = _as_ledger_document(ledger).get("entries", {}).get(publication_id)
    return entry if isinstance(entry, dict) else None


def _binding_mismatches(calendar_entry: dict[str, Any], original: dict[str, Any]) -> tuple[str, ...]:
    """Every way a ledger receipt fails to bind to the exact calendar slot.

    A receipt is evidence about *this* slot only when its identity fields match
    the reviewed calendar entry.  A missing field, a wrong type or a wrong value
    is a mismatch -- never an absence that can be read as "no reissue".
    """

    mismatches: list[str] = []
    if original.get("publication_id") != calendar_entry["publication_id"]:
        mismatches.append("publication_id")
    message_id = original.get("telegram_message_id")
    if type(message_id) is not int or message_id != calendar_entry["original_deleted_telegram_message_id"]:
        mismatches.append("telegram_message_id")
    chat_id = original.get("telegram_chat_id")
    if type(chat_id) is not int or chat_id != CANONICAL_CHANNEL_ID:
        mismatches.append("telegram_chat_id")
    # Absence keeps the historical default; any other recorded effect is a
    # mismatch, because "may_exist" is an unresolved effect, not a verified one.
    if original.get("telegram_provider_effect", "verified") != "verified":
        mismatches.append("telegram_provider_effect")
    if original.get("state") != "published":
        mismatches.append("state")
    if original.get("provider_effect") != "verified":
        mismatches.append("provider_effect")
    return tuple(mismatches)


def slot_evidence(calendar_entry: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
    """Prove whether a slot was never reissued, or why that cannot be proven.

    The proof is bound to the exact calendar slot and to the canonical channel.
    A malformed or misbound receipt is ``unprovable``; it is never read as
    "never reissued".  ``never_reissued`` also never claims the original message
    is still live: the calendar records it as deleted.
    """

    publication_id = calendar_entry["publication_id"]
    original = _entry(ledger, publication_id)
    if not isinstance(original, dict):
        return {"publication_id": publication_id, "status": "unprovable", "reason": "original_receipt_missing"}

    receipt_present = "scheduled_reissue" in original
    receipt = original.get("scheduled_reissue")
    if receipt_present and not isinstance(receipt, dict):
        # A non-dict reissue receipt is malformed evidence, not an absent one.
        return {
            "publication_id": publication_id,
            "status": "unprovable",
            "reason": "malformed_reissue_receipt",
        }

    mismatches = _binding_mismatches(calendar_entry, original)
    if mismatches:
        return {
            "publication_id": publication_id,
            "status": "unprovable",
            "reason": "original_receipt_unbound",
            "binding_mismatches": list(mismatches),
        }

    if not isinstance(receipt, dict):
        # No reissue intent at all, and the receipt is bound to this slot.  The
        # original message is the calendar's deleted message, so this proves
        # "never reissued", not that a message is currently live.
        return {
            "publication_id": publication_id,
            "status": "never_reissued",
            "original_message_id": original["telegram_message_id"],
            "original_message_state": "deleted_per_calendar",
            "liveness_proven": False,
        }
    state = (receipt.get("state"), receipt.get("provider_effect"))
    if state in TERMINAL_RECEIPT_STATES and type(receipt.get("new_message_id")) is int:
        return {
            "publication_id": publication_id,
            "status": "already_reissued",
            "receipt_state": receipt.get("state"),
            "new_message_id": receipt["new_message_id"],
        }
    return {"publication_id": publication_id, "status": "ambiguous", "reason": "partial_or_unknown_reissue"}


def missed_slots(
    calendar_entries: list[dict[str, Any]],
    ledger: dict[str, Any],
    *,
    today: date,
) -> list[dict[str, Any]]:
    """Slots whose reviewed date passed with no reissue; ambiguous cases excluded."""

    missed: list[dict[str, Any]] = []
    for entry in calendar_entries:
        if entry["publication_id"] in CHARNOCK_EDITORIAL_HOLDS:
            # An editorial HOLD is an independent disposition, not a missed slot.
            continue
        evidence = slot_evidence(entry, ledger)
        if evidence["status"] == "never_reissued" and date.fromisoformat(entry["scheduled_on_moscow"]) < today:
            missed.append({**entry, "evidence": evidence})
    return missed


def _next_free_day(
    *,
    start: date,
    reserved: set[date],
) -> date:
    day = start
    while True:
        if day.weekday() in ALLOWED_WEEKDAYS and day not in reserved:
            return day
        day += timedelta(days=1)


def propose_catchup_dates(
    calendar_entries: list[dict[str, Any]],
    missed: list[dict[str, Any]],
    *,
    today: date,
) -> dict[str, date]:
    """Earliest free Tuesday/Friday per missed slot, keeping existing reservations."""

    reserved = {
        date.fromisoformat(entry["scheduled_on_moscow"])
        for entry in calendar_entries
        if date.fromisoformat(entry["scheduled_on_moscow"]) >= today
    }
    reserved |= {date.fromisoformat(entry["scheduled_on_moscow"]) for entry in missed}
    proposal: dict[str, date] = {}
    # Keep the original slot order so a re-plan never silently resequences edits.
    for entry in sorted(missed, key=lambda row: row["scheduled_on_moscow"]):
        day = _next_free_day(start=today + timedelta(days=1), reserved=reserved)
        proposal[entry["publication_id"]] = day
        reserved.add(day)
    return proposal


def plan_catchup(
    *,
    repo_root: Path,
    ledger: dict[str, Any],
    today: date,
    occupancy_complete: bool = False,
) -> dict[str, Any]:
    """Read-only catch-up plan; never authorizes a send and never writes.

    Date proposals are suppressed unless the caller proves the surrounding
    calendar occupancy is fully resolved.  A plan is a diagnostic of missed
    slots, not a resolution path: the only way to move a date is the separate
    digest-bound :class:`CatchupApproval`.
    """

    calendar = load_recovery_calendar_v3(repo_root)
    missed = missed_slots(calendar, ledger, today=today)
    suppressed_by: list[str] = []
    if not occupancy_complete:
        suppressed_by.append("reported_occupancy_unproven")
    proposals = propose_catchup_dates(calendar, missed, today=today) if not suppressed_by else {}
    held = sorted(CHARNOCK_EDITORIAL_HOLDS)
    return {
        "schema_name": "video-channel-manager.lordchrist-charnock-catchup-plan",
        "schema_version": 1,
        "read_only": True,
        "as_of_date": today.isoformat(),
        "calendar_digest": calendar_digest(repo_root),
        "missed_count": len(missed),
        "proposals_suppressed_by": suppressed_by,
        "missed": [
            {
                "publication_id": entry["publication_id"],
                "previous_scheduled_on_moscow": entry["scheduled_on_moscow"],
                "proposed_scheduled_on_moscow": (
                    proposals[entry["publication_id"]].isoformat() if entry["publication_id"] in proposals else None
                ),
                "evidence": entry["evidence"],
            }
            for entry in missed
        ],
        "held_slots_excluded": held,
        "approval_artifact": str(CATCHUP_REGISTRY_PATH),
        "sends_authorized": False,
    }


def require_catchup_approval(
    approval: CatchupApproval,
    *,
    repo_root: Path,
    ledger: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Validate a signed catch-up against the exact calendar and ledger evidence."""

    if approval.calendar_digest != calendar_digest(repo_root):
        raise CharnockCatchupError("catch-up approval is bound to a different V3 calendar digest")
    calendar = load_recovery_calendar_v3(repo_root)
    by_id = {entry["publication_id"]: entry for entry in calendar}
    missed = {entry["publication_id"]: entry for entry in missed_slots(calendar, ledger, today=today)}
    reserved = {
        date.fromisoformat(entry["scheduled_on_moscow"])
        for entry in calendar
        if date.fromisoformat(entry["scheduled_on_moscow"]) >= today
    }
    for slot in approval.slots:
        entry = missed.get(slot.publication_id)
        if entry is None:
            raise CharnockCatchupError(
                f"catch-up slot {slot.publication_id} is not a provably missed slot; reconcile first"
            )
        if slot.new_scheduled_on_moscow <= today:
            raise CharnockCatchupError("catch-up date must be in the future")
        if slot.new_scheduled_on_moscow in reserved:
            raise CharnockCatchupError(f"catch-up date conflicts with an existing reservation: {slot.publication_id}")
        reserved.add(slot.new_scheduled_on_moscow)
        by_id.pop(slot.publication_id, None)
    return {
        "calendar_digest": approval.calendar_digest,
        "slots": [
            {
                "publication_id": slot.publication_id,
                "previous_scheduled_on_moscow": missed[slot.publication_id]["scheduled_on_moscow"],
                "new_scheduled_on_moscow": slot.new_scheduled_on_moscow.isoformat(),
            }
            for slot in approval.slots
        ],
    }


def apply_catchup(
    approval: CatchupApproval,
    *,
    repo_root: Path,
    ledger: dict[str, Any],
    today: date,
) -> dict[str, Any]:
    """Return the amended calendar; the caller decides where it goes.

    The pinned calendar is never overwritten.  The amended copy is returned as a
    JSON-serializable payload so an owner can review and apply it explicitly.
    """

    require_catchup_approval(approval, repo_root=repo_root, ledger=ledger, today=today)
    raw = (repo_root / V3_CALENDAR).read_text(encoding="utf-8")
    data = json.loads(raw)
    by_id = {slot.publication_id: slot for slot in approval.slots}
    for slot in data["slots"]:
        if slot["publication_id"] in by_id:
            slot["previous_scheduled_on_moscow"] = slot["scheduled_on_moscow"]
            slot["scheduled_on_moscow"] = by_id[slot["publication_id"]].new_scheduled_on_moscow.isoformat()
    return {
        "schema_name": data["schema_name"],
        "schema_version": data["schema_version"],
        "calendar_digest_before": approval.calendar_digest,
        "calendar_digest_after": "sha256:"
        + hashlib.sha256(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False).encode("utf-8")).hexdigest(),
        "amended_calendar": data,
        "applied_by": approval.approved_by,
        "owning_issue": approval.owning_issue,
    }


def load_catchup_approval(path: Path) -> CatchupApproval:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return CatchupApproval.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise CharnockCatchupError(f"invalid Charnock catch-up approval {path}: {exc}") from exc


def render(plan: dict[str, Any]) -> str:
    lines = [
        f"ПРОПУЩЕННЫЕ СЛОТЫ ЧАРНОКА: {plan['missed_count']} "
        f"(календарь {plan['calendar_digest']}, только чтение, отправка не разрешена)"
    ]
    suppressed_by = plan.get("proposals_suppressed_by") or []
    for row in plan["missed"]:
        proposed = row.get("proposed_scheduled_on_moscow")
        target = proposed if proposed else "дата не предлагается"
        lines.append(
            f"  {row['publication_id']}: {row['previous_scheduled_on_moscow']} -> "
            f"{target} ({row['evidence']['status']})"
        )
    if suppressed_by:
        lines.append(f"  предложения дат подавлены: {', '.join(suppressed_by)}")
    if plan["held_slots_excluded"]:
        lines.append(f"  исключены редакционные HOLD: {', '.join(plan['held_slots_excluded'])}")
    lines.append(f"  артефакт разрешения: {plan['approval_artifact']}")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Plan a safe Charnock catch-up without sending anything.")
    parser.add_argument("--calendar-root", type=Path, default=Path("."))
    parser.add_argument("--ledger", type=Path, required=True)
    parser.add_argument("--today", type=date.fromisoformat, required=True)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--apply", action="store_true", help="emit the amended calendar payload")
    args = parser.parse_args(argv)
    try:
        ledger = json.loads(args.ledger.read_text(encoding="utf-8"))
        plan = plan_catchup(repo_root=args.calendar_root, ledger=ledger, today=args.today)
        if args.approval:
            approval = load_catchup_approval(args.approval)
            if args.apply:
                payload = apply_catchup(approval, repo_root=args.calendar_root, ledger=ledger, today=args.today)
                print(json.dumps(payload, ensure_ascii=False, indent=2))
                return 0
            print(
                json.dumps(
                    require_catchup_approval(approval, repo_root=args.calendar_root, ledger=ledger, today=args.today),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        print(render(plan))
        return 0
    except CharnockCatchupError as exc:
        print(f"charnock catch-up refused: {exc}")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
