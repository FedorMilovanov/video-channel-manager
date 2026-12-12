"""Digest-bound release approval for the Charnock V3 recovery calendar.

The V3 calendar is an immutable, SHA-pinned artifact: editing ``release_approval``
inside it invalidates ``APPROVED_CALENDAR_V3_SHA256`` and nothing in the repository
can write the field, so the only approval gate was unreachable by any supported
tool path.  This module keeps the evidence in a separate, equally strict artifact
bound to the exact calendar digest:

* the calendar stays byte-immutable and its SHA pin remains meaningful;
* every approval names one calendar slot, the rights receipt and the editorial
  receipt, the approving owner, an exact timestamp and the owning issue;
* a calendar edit invalidates every approval because the digest no longer matches.

The in-calendar ``release_approval`` field stays accepted as an equivalent, so no
existing authorization path is removed.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from video_channel_manager.lordchrist_charnock_reschedule import (
    CHARNOCK_EDITORIAL_HOLDS,
    V3_CALENDAR,
    V3_CALENDAR_IDS,
)

APPROVAL_REGISTRY_PATH = Path("content/telegram/lordchrist/telegraph-v1/charnock/charnock-recovery-approvals-v1.json")
APPROVAL_SCHEMA = "video-channel-manager.lordchrist-charnock-recovery-approvals"


class CharnockReleaseApprovalError(ValueError):
    """The Charnock release-approval artifact is malformed or stale."""


class CharnockReleaseApproval(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    publication_id: str = Field(min_length=3, max_length=80)
    rights_receipt: str = Field(min_length=3, max_length=200)
    editorial_receipt: str = Field(min_length=3, max_length=200)
    approved_by: str = Field(min_length=3, max_length=120)
    approved_at_utc: datetime
    owning_issue: int = Field(ge=1)

    @field_validator("approved_at_utc")
    @classmethod
    def _aware(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise CharnockReleaseApprovalError("approved_at_utc must be timezone-aware")
        return value

    @model_validator(mode="after")
    def _known_slot(self) -> "CharnockReleaseApproval":
        if self.publication_id not in V3_CALENDAR_IDS:
            raise CharnockReleaseApprovalError("approval names a slot outside the V3 calendar")
        if self.publication_id in CHARNOCK_EDITORIAL_HOLDS:
            raise CharnockReleaseApprovalError("the editorial send hold cannot be cleared by a release approval")
        return self


class CharnockReleaseApprovalRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.lordchrist-charnock-recovery-approvals"]
    schema_version: Literal[1]
    project_key: Literal["lord-god-strength"]
    channel: Literal["@lordchrist"]
    calendar_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    approvals: tuple[CharnockReleaseApproval, ...]

    @model_validator(mode="after")
    def _unique_slots(self) -> "CharnockReleaseApprovalRegistry":
        ids = [approval.publication_id for approval in self.approvals]
        if len(ids) != len(set(ids)):
            raise CharnockReleaseApprovalError("each calendar slot may be approved at most once")
        return self

    def for_slot(self, publication_id: str) -> CharnockReleaseApproval | None:
        return next((approval for approval in self.approvals if approval.publication_id == publication_id), None)


def v3_calendar_digest(root: Path) -> str:
    """SHA-256 of the exact V3 calendar bytes, matching the workflow pin."""

    try:
        raw = (root / V3_CALENDAR).read_bytes()
    except OSError as exc:
        raise CharnockReleaseApprovalError(f"cannot read the pinned V3 calendar: {exc}") from exc
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def load_release_approval_registry(root: Path) -> CharnockReleaseApprovalRegistry | None:
    """Load the registry; ``None`` means no tool-supported approval exists yet."""

    path = root / APPROVAL_REGISTRY_PATH
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        registry = CharnockReleaseApprovalRegistry.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        raise CharnockReleaseApprovalError(f"invalid Charnock release approval registry {path}: {exc}") from exc
    if registry.calendar_digest != v3_calendar_digest(root):
        raise CharnockReleaseApprovalError(
            "Charnock release approvals are bound to a different V3 calendar digest; re-review after the calendar change"
        )
    return registry


def require_v3_release_approval(
    entry: dict[str, Any],
    registry: CharnockReleaseApprovalRegistry | None,
) -> None:
    """Accept the in-calendar evidence or an exact digest-bound external approval."""

    publication_id = entry["publication_id"]
    if publication_id in CHARNOCK_EDITORIAL_HOLDS:
        raise RuntimeError("Charnock 13 TELEGRAM SEND HOLD remains independent of the calendar")
    approval = entry.get("release_approval")
    if isinstance(approval, dict) and all(
        isinstance(approval.get(field), str) and approval[field].strip()
        for field in ("rights_receipt", "editorial_receipt")
    ):
        return
    if registry is not None and registry.for_slot(publication_id) is not None:
        return
    raise RuntimeError("V3 recovery awaits separate rights and editorial release evidence")
