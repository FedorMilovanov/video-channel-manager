"""V4 is an explicit, versioned successor to the expired V3 recovery calendar."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_channel_manager import lordchrist_charnock_reschedule as m

ROOT = Path(__file__).resolve().parents[1]
FUTURE_DATES = ("2026-12-22", "2026-12-25", "2026-12-29", "2027-01-01", "2027-01-05", "2027-01-08")


def _copy_contract(root: Path) -> dict:
    for path in (m.MANIFEST, m.V3_CALENDAR, m.V4_CALENDAR):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / path).read_bytes())
    return json.loads((root / m.V4_CALENDAR).read_bytes())


def _write_calendar(root: Path, data: dict) -> bytes:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    (root / m.V4_CALENDAR).write_bytes(raw)
    return raw


def _scheduled(data: dict) -> dict:
    result = copy.deepcopy(data)
    result["calendar_status"] = "scheduled"
    for slot, day in zip(result["slots"], FUTURE_DATES, strict=True):
        slot["scheduled_on_moscow"] = day
    return result


def _approved_environment(monkeypatch: pytest.MonkeyPatch, root: Path, raw: bytes) -> None:
    legacy = (root / m.MANIFEST).read_bytes()
    monkeypatch.setenv("ENABLED", "true")
    monkeypatch.setenv("APPROVED_MANIFEST_SHA256", hashlib.sha256(legacy).hexdigest())
    monkeypatch.setenv(m.V4_APPROVAL_ENV, hashlib.sha256(raw).hexdigest())


def test_checked_in_v4_has_owner_selected_dates_but_no_item_release_approvals(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data = json.loads((ROOT / m.V4_CALENDAR).read_text(encoding="utf-8"))
    assert data["calendar_status"] == "scheduled"
    assert [slot["publication_id"] for slot in data["slots"]] == list(m.V4_CALENDAR_ORDER)
    assert [slot["scheduled_on_moscow"] for slot in data["slots"]] == list(FUTURE_DATES)
    assert all(slot["release_approval"] is None for slot in data["slots"])
    assert len(m.load_recovery_calendar_v4(ROOT, require_approved=False)) == 6
    monkeypatch.setenv("ENABLED", "false")
    monkeypatch.delenv("APPROVED_MANIFEST_SHA256", raising=False)
    monkeypatch.delenv(m.V4_APPROVAL_ENV, raising=False)
    with pytest.raises(RuntimeError, match="Exact V4 recovery execution approval"):
        m.load_recovery_calendar_v4(ROOT, require_approved=True)


def test_runbook_reference_digests_match_the_checked_in_artifacts() -> None:
    runbook = (ROOT / "docs/operations/charnock-recovery-calendar-v4-draft.md").read_text(encoding="utf-8")
    v4_digest = hashlib.sha256((ROOT / m.V4_CALENDAR).read_bytes()).hexdigest()
    manifest_digest = hashlib.sha256((ROOT / m.MANIFEST).read_bytes()).hexdigest()
    assert v4_digest in runbook
    assert manifest_digest in runbook


def test_unreleased_v4_draft_is_a_no_op_even_when_execution_is_requested(tmp_path: Path) -> None:
    data = _copy_contract(tmp_path)
    data["calendar_status"] = "draft"
    for slot in data["slots"]:
        slot["scheduled_on_moscow"] = None
        slot["release_approval"] = None
    _write_calendar(tmp_path, data)
    assert m.load_recovery_calendar_v4(tmp_path, require_approved=True) == []


def test_scheduled_v4_resolves_six_source_bound_items_and_stable_slot_identities(tmp_path: Path) -> None:
    data = _scheduled(_copy_contract(tmp_path))
    raw = _write_calendar(tmp_path, data)
    entries = m.load_recovery_calendar_v4(tmp_path)
    assert len(entries) == 6
    assert [entry["publication_id"] for entry in entries] == list(m.V4_CALENDAR_ORDER)
    assert [entry["scheduled_on_moscow"] for entry in entries] == list(FUTURE_DATES)
    assert all(entry["calendar_version"] == 4 for entry in entries)
    assert all(entry["calendar_sha256"] == hashlib.sha256(raw).hexdigest() for entry in entries)
    assert all(entry["release_approval"] is None for entry in entries)
    assert all(entry["binding_git_blob_sha"] != entry["source_binding_git_blob_sha"] for entry in entries)

    first_bindings = {entry["publication_id"]: entry["binding_git_blob_sha"] for entry in entries}
    updated = copy.deepcopy(data)
    updated["slots"][0]["release_approval"] = {
        "rights_receipt": "docs/rights/charnock-11.md",
        "editorial_receipt": "docs/editorial/charnock-11.md",
    }
    _write_calendar(tmp_path, updated)
    after_approval = m.load_recovery_calendar_v4(tmp_path)
    assert {entry["publication_id"]: entry["binding_git_blob_sha"] for entry in after_approval} == first_bindings
    assert m.has_v4_release_evidence(after_approval[0])
    assert not m.has_v4_release_evidence(after_approval[1])
    m.require_v4_release(after_approval[0])
    with pytest.raises(RuntimeError, match="per-item rights and editorial"):
        m.require_v4_release(after_approval[1])

    updated["slots"][0]["scheduled_on_moscow"] = "2027-01-06"
    _write_calendar(tmp_path, updated)
    with pytest.raises(RuntimeError, match="Tuesday/Friday"):
        m.load_recovery_calendar_v4(tmp_path)


def test_v4_exact_execution_digest_is_independent_of_the_draft_and_per_item_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][0]["release_approval"] = {
        "rights_receipt": "docs/rights/charnock-11.md",
        "editorial_receipt": "docs/editorial/charnock-11.md",
    }
    raw = _write_calendar(tmp_path, data)
    _approved_environment(monkeypatch, tmp_path, raw)
    entries = m.load_recovery_calendar_v4(tmp_path, require_approved=True)
    m.require_v4_release(entries[0])
    with pytest.raises(RuntimeError, match="per-item rights and editorial"):
        m.require_v4_release(entries[1])

    monkeypatch.setenv(m.V4_APPROVAL_ENV, "0" * 64)
    with pytest.raises(RuntimeError, match="Exact V4 recovery execution approval"):
        m.load_recovery_calendar_v4(tmp_path, require_approved=True)


def test_v4_rejects_stale_source_digest_unknown_ids_and_v3_or_v4_holds(tmp_path: Path) -> None:
    data = _scheduled(_copy_contract(tmp_path))
    data["source_calendar"]["sha256"] = "0" * 64
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="V4 source calendar changed"):
        m.load_recovery_calendar_v4(tmp_path)

    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][0]["publication_id"] = "lordchrist-telegraph-charnock-09"
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="unauthorized or drifted V4 source binding"):
        m.load_recovery_calendar_v4(tmp_path)

    with pytest.raises(RuntimeError, match="TELEGRAM SEND HOLD"):
        m.require_v4_release({"publication_id": "lordchrist-telegraph-charnock-13"})
    with pytest.raises(RuntimeError, match="not eligible"):
        m.require_v4_release({"publication_id": "lordchrist-telegraph-charnock-09"})


def test_v4_rejects_incomplete_dates_duplicate_days_and_unreviewed_fields(tmp_path: Path) -> None:
    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][1]["scheduled_on_moscow"] = data["slots"][0]["scheduled_on_moscow"]
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="Duplicate V4 recovery date"):
        m.load_recovery_calendar_v4(tmp_path)

    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][0]["scheduled_on_moscow"] = None
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="requires a date"):
        m.load_recovery_calendar_v4(tmp_path)

    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][0]["manual_bypass"] = True
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="Unexpected V4 recovery slot fields"):
        m.load_recovery_calendar_v4(tmp_path)

    data = _scheduled(_copy_contract(tmp_path))
    data["slots"][0]["release_approval"] = {
        "rights_receipt": "one shared receipt",
        "editorial_receipt": "one shared receipt",
    }
    _write_calendar(tmp_path, data)
    with pytest.raises(RuntimeError, match="separate rights and editorial"):
        m.load_recovery_calendar_v4(tmp_path)


def test_v4_rejects_duplicate_json_keys_before_calendar_validation(tmp_path: Path) -> None:
    data = _copy_contract(tmp_path)
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    raw = raw.replace(
        b'"calendar_status": "scheduled"',
        b'"calendar_status": "scheduled", "calendar_status": "draft"',
        1,
    )
    (tmp_path / m.V4_CALENDAR).write_bytes(raw)
    with pytest.raises(ValueError, match="duplicate JSON key"):
        m.load_recovery_calendar_v4(tmp_path)


def test_v4_requires_exact_legacy_manifest_and_v4_approval_digests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = _scheduled(_copy_contract(tmp_path))
    raw = _write_calendar(tmp_path, data)
    monkeypatch.setenv("ENABLED", "true")
    monkeypatch.setenv("APPROVED_MANIFEST_SHA256", "0" * 64)
    monkeypatch.setenv(m.V4_APPROVAL_ENV, hashlib.sha256(raw).hexdigest())
    with pytest.raises(RuntimeError, match="Exact V4 recovery execution approval"):
        m.load_recovery_calendar_v4(tmp_path, require_approved=True)

    _approved_environment(monkeypatch, tmp_path, raw)
    monkeypatch.setenv("ENABLED", "false")
    with pytest.raises(RuntimeError, match="Exact V4 recovery execution approval"):
        m.load_recovery_calendar_v4(tmp_path, require_approved=True)


def test_v4_prepare_blocks_missing_item_evidence_before_queue_or_provider_reads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = next(
        entry for entry in m.load_recovery_calendar_v3(ROOT) if entry["publication_id"] == m.V4_CALENDAR_ORDER[0]
    )
    selected = {
        **source,
        "scheduled_on_moscow": FUTURE_DATES[0],
        "calendar_version": 4,
        "release_approval": None,
        "binding_git_blob_sha": "b" * 40,
    }
    monkeypatch.setattr(m, "load_recovery_calendar_v4", lambda *_args, **_kwargs: [selected])
    monkeypatch.setattr(m, "load_telegraph_queue", lambda *_args, **_kwargs: pytest.fail("No queue or provider read"))
    args = SimpleNamespace(
        stage="prepare", calendar_v3=False, calendar_v4=True, repo_root=ROOT, publication_id=selected["publication_id"]
    )
    ledger = {"entries": {selected["publication_id"]: {}}}
    with pytest.raises(RuntimeError, match="per-item rights and editorial"):
        m._select_due(args, ledger, now=datetime.fromisoformat(FUTURE_DATES[0] + "T12:05:00+03:00"))


def test_v4_selection_uses_the_bound_new_date_and_rejects_the_start_of_the_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = next(
        entry for entry in m.load_recovery_calendar_v3(ROOT) if entry["publication_id"] == m.V4_CALENDAR_ORDER[0]
    )
    selected = {
        **source,
        "scheduled_on_moscow": FUTURE_DATES[0],
        "calendar_version": 4,
        "release_approval": None,
        "binding_git_blob_sha": "b" * 40,
    }
    monkeypatch.setattr(m, "load_recovery_calendar_v4", lambda *_args, **_kwargs: [selected])
    args = SimpleNamespace(
        stage="preview", calendar_v3=False, calendar_v4=True, repo_root=ROOT, publication_id=selected["publication_id"]
    )
    ledger = {
        "entries": {
            selected["publication_id"]: {
                "state": "published",
                "provider_effect": "verified",
                "telegram_message_id": selected["deleted_telegram_message_id"],
                "telegram_chat_id": -1001295216957,
                "telegraph_url": selected["verified_telegraph_url"],
                "article_sha256": selected["historical_source_article_sha256"],
                "cover_sha256": selected["original_cover_sha256"],
                "github_sha": selected["original_github_sha"],
            }
        }
    }
    now = datetime.fromisoformat(FUTURE_DATES[0] + "T12:05:00+03:00")
    resolved, _, payload, _ = m._select_due(args, ledger, now=now)
    assert resolved["calendar_version"] == 4
    assert resolved["scheduled_on_moscow"] == FUTURE_DATES[0]
    assert payload.article_sha256 == selected["source_article_sha256"]
    with pytest.raises(RuntimeError, match="due today"):
        m._select_due(args, ledger, now=datetime.fromisoformat("2026-12-23T12:05:00+03:00"))
    m._select_due(args, ledger, now=datetime.fromisoformat(FUTURE_DATES[0] + "T13:59:00+03:00"))
    with pytest.raises(RuntimeError, match="between 12:05 and 13:59"):
        m._select_due(args, ledger, now=datetime.fromisoformat(FUTURE_DATES[0] + "T14:00:00+03:00"))
    with pytest.raises(RuntimeError, match="starts at 12:05"):
        m._select_due(args, ledger, now=datetime.fromisoformat(FUTURE_DATES[0] + "T12:04:00+03:00"))
