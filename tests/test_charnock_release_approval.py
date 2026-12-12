"""Digest-bound release approval for the SHA-pinned Charnock V3 calendar."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_charnock_reschedule as m
from video_channel_manager.charnock_release_approval import (
    APPROVAL_REGISTRY_PATH,
    CharnockReleaseApprovalError,
    load_release_approval_registry,
    require_v3_release_approval,
    v3_calendar_digest,
)

ROOT = Path(__file__).resolve().parents[1]
V3_ROOT = ROOT / "content/telegram/lordchrist/telegraph-v1/charnock"


def _approval(publication_id: str, **overrides) -> dict:
    payload = {
        "publication_id": publication_id,
        "rights_receipt": "rights-2026-12-12",
        "editorial_receipt": "editorial-2026-12-12",
        "approved_by": "FedorMilovanov",
        "approved_at_utc": "2026-12-12T08:00:00+00:00",
        "owning_issue": 1,
    }
    payload.update(overrides)
    return payload


def _copy_calendar(root: Path) -> None:
    for path in (m.MANIFEST, m.V3_CALENDAR):
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_bytes((V3_ROOT / path.name).read_bytes())


def _write_registry(root: Path, approvals: list[dict]) -> None:
    target = root / APPROVAL_REGISTRY_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-charnock-recovery-approvals",
                "schema_version": 1,
                "project_key": "lord-god-strength",
                "channel": "@lordchrist",
                "calendar_digest": v3_calendar_digest(root),
                "approvals": approvals,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def test_real_registry_is_empty_and_bound_to_the_pinned_calendar() -> None:
    registry = load_release_approval_registry(ROOT)
    assert registry is not None
    assert registry.approvals == ()
    assert (
        registry.calendar_digest == "sha256:" + hashlib.sha256((V3_ROOT / m.V3_CALENDAR.name).read_bytes()).hexdigest()
    )


def test_missing_registry_is_none_not_an_error() -> None:
    assert load_release_approval_registry(V3_ROOT) is None


def test_external_approval_authorizes_an_unapproved_slot(tmp_path: Path) -> None:
    _copy_calendar(tmp_path)
    slot = "lordchrist-telegraph-charnock-11"
    entry = {"publication_id": slot, "release_approval": None}
    with pytest.raises(RuntimeError, match="release evidence"):
        require_v3_release_approval(entry, None)
    _write_registry(tmp_path, [_approval(slot)])
    require_v3_release_approval(entry, load_release_approval_registry(tmp_path))


def test_calendar_edit_invalidates_every_approval(tmp_path: Path) -> None:
    _copy_calendar(tmp_path)
    slot = "lordchrist-telegraph-charnock-12"
    _write_registry(tmp_path, [_approval(slot)])
    data = json.loads((tmp_path / m.V3_CALENDAR).read_text(encoding="utf-8"))
    data["slots"][0]["scheduled_on_moscow"] = "2026-12-15"
    (tmp_path / m.V3_CALENDAR).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(CharnockReleaseApprovalError, match="different V3 calendar digest"):
        load_release_approval_registry(tmp_path)


def test_editorial_hold_cannot_be_cleared_by_an_approval(tmp_path: Path) -> None:
    _copy_calendar(tmp_path)
    _write_registry(tmp_path, [_approval("lordchrist-telegraph-charnock-13")])
    with pytest.raises(CharnockReleaseApprovalError, match="editorial send hold"):
        load_release_approval_registry(tmp_path)
    entry = {"publication_id": "lordchrist-telegraph-charnock-13", "release_approval": None}
    with pytest.raises(RuntimeError, match="TELEGRAM SEND HOLD"):
        require_v3_release_approval(entry, None)


def test_unknown_slot_and_naive_timestamp_are_rejected(tmp_path: Path) -> None:
    _copy_calendar(tmp_path)
    _write_registry(tmp_path, [_approval("lordchrist-telegraph-charnock-99")])
    with pytest.raises(CharnockReleaseApprovalError, match="outside the V3 calendar"):
        load_release_approval_registry(tmp_path)
    _write_registry(tmp_path, [_approval("lordchrist-telegraph-charnock-10", approved_at_utc="2026-12-12T08:00:00")])
    with pytest.raises(CharnockReleaseApprovalError, match="timezone-aware"):
        load_release_approval_registry(tmp_path)


def test_duplicate_slot_approvals_are_rejected(tmp_path: Path) -> None:
    _copy_calendar(tmp_path)
    _write_registry(
        tmp_path,
        [
            _approval("lordchrist-telegraph-charnock-10"),
            _approval("lordchrist-telegraph-charnock-10"),
        ],
    )
    with pytest.raises(CharnockReleaseApprovalError, match="at most once"):
        load_release_approval_registry(tmp_path)


def test_in_calendar_evidence_still_authorizes(tmp_path: Path) -> None:
    entry = {
        "publication_id": "lordchrist-telegraph-charnock-10",
        "release_approval": {"rights_receipt": "r", "editorial_receipt": "e"},
    }
    require_v3_release_approval(entry, None)
    assert datetime.now(tz=UTC).year == 2026
