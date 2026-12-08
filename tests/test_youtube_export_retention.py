from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager.platforms.youtube.retention import ExportRetentionEvidence, inspect_owner_audit_export

NOW = datetime(2026, 12, 2, tzinfo=UTC)
CHANNEL = "UC-example"
ACCOUNT = "example"


def _export(path: Path, *, generated: datetime, started: datetime | None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_name": "video-manager.audit-package",
        "schema_version": "1.0",
        "generated_at": generated.isoformat(),
        "channel": {
            "ref": {"platform": "youtube", "channel_id": CHANNEL, "remote_id": CHANNEL},
            "title": "Synthetic fixture",
            "kind": "video_channel",
        },
        "metadata": {"source": "youtube-data-api-v3", "account_alias": ACCOUNT, "read_only": True},
    }
    if started is not None:
        payload["metadata"]["collection_started_at"] = started.isoformat()
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def _inspect(path: Path) -> ExportRetentionEvidence:
    return inspect_owner_audit_export(path, account=ACCOUNT, channel=CHANNEL, now=NOW)


def test_retention_uses_oldest_collection_boundary_and_expires_at_deadline(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    _export(path, generated=NOW - timedelta(days=1), started=NOW - timedelta(days=30))
    result = _inspect(path)
    assert result.status == "refresh_or_delete_due"
    assert result.deadline == NOW
    _export(path, generated=NOW, started=NOW - timedelta(days=30) + timedelta(seconds=1))
    result = _inspect(path)
    assert result.status == "within_recorded_window"
    assert result.deadline == NOW + timedelta(seconds=1)


def test_legacy_export_never_proves_recent_collection_start(tmp_path: Path) -> None:
    path = tmp_path / "legacy.json"
    _export(path, generated=NOW - timedelta(days=1), started=None)
    assert _inspect(path).status == "collection_start_unknown"
    _export(path, generated=NOW - timedelta(days=31), started=None)
    assert _inspect(path).status == "refresh_or_delete_due"


@pytest.mark.parametrize("field", ["generated_at", "schema_name", "schema_version"])
def test_missing_explicit_fields_are_rejected(tmp_path: Path, field: str) -> None:
    path = tmp_path / "export.json"
    payload = _export(path, generated=NOW, started=NOW)
    del payload[field]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        _inspect(path)


@pytest.mark.parametrize(
    "generated,started",
    [
        (NOW.replace(tzinfo=None), NOW),
        (NOW + timedelta(seconds=1), NOW),
        (NOW - timedelta(seconds=1), NOW),
        (NOW, NOW.replace(tzinfo=None)),
    ],
)
def test_invalid_capture_times_are_rejected(tmp_path: Path, generated: datetime, started: datetime) -> None:
    path = tmp_path / "export.json"
    _export(path, generated=generated, started=started)
    with pytest.raises(ValueError):
        _inspect(path)


def test_wrong_owner_and_non_authorized_source_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "export.json"
    payload = _export(path, generated=NOW, started=NOW)
    with pytest.raises(ValueError, match="exact owner"):
        inspect_owner_audit_export(path, account="other", channel=CHANNEL, now=NOW)
    with pytest.raises(ValueError, match="exact owner"):
        inspect_owner_audit_export(path, account=ACCOUNT, channel="other", now=NOW)
    payload["metadata"]["read_only"] = False
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="exact owner"):
        _inspect(path)
