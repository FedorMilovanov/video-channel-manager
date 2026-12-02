"""Conservative local retention diagnostics for owner YouTube AuditPackage exports."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from video_channel_manager.domain.enums import PlatformName
from video_channel_manager.exchange.audit_package import AuditPackage


@dataclass(frozen=True)
class ExportRetentionEvidence:
    status: Literal["within_recorded_window", "refresh_or_delete_due", "collection_start_unknown"]
    deadline: datetime | None


def _utc_timestamp(value: object, *, now: datetime) -> datetime:
    if not isinstance(value, str):
        raise ValueError("Explicit timestamp is required")
    timestamp = datetime.fromisoformat(value)
    if timestamp.utcoffset() is None or timestamp > now:
        raise ValueError("Timestamp must be timezone-aware and not in the future")
    return timestamp.astimezone(UTC)


def inspect_owner_audit_export(
    path: Path, *, account: str, channel: str, now: datetime
) -> ExportRetentionEvidence:
    """Check declared capture provenance; never infer refresh from file mtime.

    Applies the conservative 30-day window to mixed metadata exports, without
    asserting that the current token or upstream records are still valid.
    This is not a storage inventory, automatic purge or provider read.
    """
    if now.utcoffset() is None:
        raise ValueError("Current time must be timezone-aware")
    if not path.is_file() or path.suffix.lower() != ".json":
        raise ValueError("An exact existing JSON file is required")
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict) or (
        payload.get("schema_name") != "video-manager.audit-package"
        or payload.get("schema_version") != "1.0"
    ):
        raise ValueError("Expected explicit AuditPackage schema")
    # AuditPackage defaults generated_at to now, so check the raw field first.
    generated = _utc_timestamp(payload.get("generated_at"), now=now)
    package = AuditPackage.model_validate(payload)
    ref = package.channel.ref
    if (
        ref.platform != PlatformName.YOUTUBE
        or ref.channel_id != channel
        or ref.remote_id != channel
        or package.metadata.get("source") != "youtube-data-api-v3"
        or package.metadata.get("account_alias") != account
        or package.metadata.get("read_only") is not True
    ):
        raise ValueError("Export is not bound to the exact owner account and channel")
    started_value = package.metadata.get("collection_started_at")
    if started_value is None:
        # A recent legacy export cannot prove the age of its oldest data.
        deadline = generated + timedelta(days=30)
        if now >= deadline:
            return ExportRetentionEvidence("refresh_or_delete_due", deadline)
        return ExportRetentionEvidence("collection_start_unknown", None)
    started = _utc_timestamp(started_value, now=now)
    if started > generated:
        raise ValueError("Collection started after the export was generated")
    deadline = started + timedelta(days=30)
    if now >= deadline:
        return ExportRetentionEvidence("refresh_or_delete_due", deadline)
    return ExportRetentionEvidence("within_recorded_window", deadline)
