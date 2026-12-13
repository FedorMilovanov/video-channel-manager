"""Safe catch-up planning for Charnock slots whose reviewed date has passed."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_charnock_reschedule as m
from video_channel_manager.charnock_catchup import (
    CATCHUP_REGISTRY_PATH,
    CatchupApproval,
    CatchupSlot,
    CharnockCatchupError,
    apply_catchup,
    calendar_digest,
    missed_slots,
    plan_catchup,
    render,
    require_catchup_approval,
    slot_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
CALENDAR = ROOT / "content/telegram/lordchrist/telegraph-v1/charnock/charnock-recovery-calendar-v3-20261124.json"
MANIFEST = ROOT / "content/telegram/lordchrist/telegraph-v1/charnock/charnock-reschedule-2026.json"
TODAY = date(2026, 12, 12)


def _copy_contract(root: Path) -> None:
    for source in (MANIFEST, CALENDAR):
        target = root / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())


def _ledger(entries: dict[str, dict | None] | None = None) -> dict:
    slots = json.loads(CALENDAR.read_text(encoding="utf-8"))["slots"]
    rows = {}
    for slot in slots:
        rows[slot["publication_id"]] = {
            "publication_id": slot["publication_id"],
            "state": "published",
            "provider_effect": "verified",
            "telegram_message_id": slot["original_deleted_telegram_message_id"],
            "telegram_chat_id": -1001295216957,
        }
    for publication_id, override in (entries or {}).items():
        if override is None:
            rows.pop(publication_id, None)
            continue
        rows.setdefault(publication_id, {"publication_id": publication_id}).update(override)
    return {"schema_name": "video-channel-manager.telegram-generic-publication-ledger", "entries": rows}


def _slot(publication_id: str, new: str) -> CatchupSlot:
    return CatchupSlot(publication_id=publication_id, new_scheduled_on_moscow=new)


def _approval(slots: list[CatchupSlot], root: Path, **overrides) -> CatchupApproval:
    payload = {
        "schema_name": "video-channel-manager.lordchrist-charnock-catchup",
        "schema_version": 1,
        "project_key": "lord-god-strength",
        "channel": "@lordchrist",
        "calendar_digest": calendar_digest(root),
        "slots": [slot.model_dump(mode="json") for slot in slots],
        "approved_by": "FedorMilovanov",
        "approved_at_utc": "2026-12-12T08:00:00+00:00",
        "owning_issue": 1,
    }
    payload.update(overrides)
    return CatchupApproval.model_validate(payload)


def test_real_calendar_missed_slots_are_provable_and_dated(tmp_path: Path) -> None:
    _copy_contract(tmp_path)
    calendar = m.load_recovery_calendar_v3(tmp_path)
    missed = missed_slots(calendar, _ledger(), today=TODAY)
    ids = {row["publication_id"] for row in missed}
    assert ids == {
        "lordchrist-telegraph-charnock-06",
        "lordchrist-telegraph-charnock-07",
        "lordchrist-telegraph-charnock-11",
        "lordchrist-telegraph-charnock-12",
    }
    # 13 is an editorial hold, not a missed slot; 08 and 10 are still in the future.
    assert all(row["evidence"]["status"] == "never_reissued" for row in missed)
    # The calendar records the original as deleted; the ledger never proves liveness.
    assert all(row["evidence"]["liveness_proven"] is False for row in missed)

    # Without proven occupancy the plan is a diagnostic only: no date proposals.
    plan = plan_catchup(repo_root=tmp_path, ledger=_ledger(), today=TODAY)
    assert plan["read_only"] is True and plan["sends_authorized"] is False
    assert plan["missed_count"] == 4
    assert plan["held_slots_excluded"] == ["lordchrist-telegraph-charnock-13"]
    assert plan["proposals_suppressed_by"] == ["reported_occupancy_unproven"]
    assert all(row["proposed_scheduled_on_moscow"] is None for row in plan["missed"])
    text = render(plan)
    assert "отправка не разрешена" in text
    assert "дата не предлагается" in text
    assert "предложения дат подавлены" in text

    # A caller that proves occupancy complete may still see the proposal dates;
    # the approval artifact remains the only way to apply them.
    proven = plan_catchup(repo_root=tmp_path, ledger=_ledger(), today=TODAY, occupancy_complete=True)
    assert proven["proposals_suppressed_by"] == []
    proposed = {row["publication_id"]: row["proposed_scheduled_on_moscow"] for row in proven["missed"]}
    # 08 keeps 15.12 and 10 keeps 18.12, so the catch-up moves around them and
    # preserves the original slot order.
    assert proposed["lordchrist-telegraph-charnock-11"] == "2026-12-22"
    assert proposed["lordchrist-telegraph-charnock-12"] == "2026-12-25"
    assert proposed["lordchrist-telegraph-charnock-06"] == "2026-12-29"
    assert proposed["lordchrist-telegraph-charnock-07"] == "2027-01-01"
    assert "2027-01-01" in render(proven)


@pytest.mark.parametrize(
    ("substitution", "reason", "mismatch"),
    [
        ({"scheduled_reissue": "corrupt"}, "malformed_reissue_receipt", None),
        ({"telegram_chat_id": -1234}, "original_receipt_unbound", "telegram_chat_id"),
        ({"telegram_provider_effect": "may_exist"}, "original_receipt_unbound", "telegram_provider_effect"),
        ({"publication_id": "lordchrist-telegraph-charnock-99"}, "original_receipt_unbound", "publication_id"),
    ],
)
def test_misbound_or_malformed_receipt_is_never_read_as_never_reissued(
    tmp_path: Path, substitution: dict, reason: str, mismatch: str | None
) -> None:
    """HOLD: a wrong type or a wrong value is not an absent reissue."""

    _copy_contract(tmp_path)
    calendar = m.load_recovery_calendar_v3(tmp_path)
    slot = next(row for row in calendar if row["publication_id"] == "lordchrist-telegraph-charnock-06")
    ledger = _ledger()
    ledger["entries"]["lordchrist-telegraph-charnock-06"].update(substitution)
    evidence = slot_evidence(slot, ledger)
    assert evidence["status"] == "unprovable"
    assert evidence["reason"] == reason
    if mismatch is not None:
        assert mismatch in evidence["binding_mismatches"]
    assert "lordchrist-telegraph-charnock-06" not in {
        row["publication_id"] for row in missed_slots(calendar, ledger, today=TODAY)
    }


def test_terminal_or_ambiguous_receipts_are_never_missed(tmp_path: Path) -> None:
    _copy_contract(tmp_path)
    calendar = m.load_recovery_calendar_v3(tmp_path)
    terminal = _ledger(
        {
            "lordchrist-telegraph-charnock-11": {
                "publication_id": "lordchrist-telegraph-charnock-11",
                "state": "published",
                "provider_effect": "verified",
                "telegram_message_id": 1601,
                "scheduled_reissue": {"state": "verified", "provider_effect": "verified", "new_message_id": 1700},
            }
        }
    )
    evidence = slot_evidence(calendar[0], terminal)
    assert evidence["status"] == "already_reissued"
    remaining = {row["publication_id"] for row in missed_slots(calendar, terminal, today=TODAY)}
    assert "lordchrist-telegraph-charnock-11" not in remaining

    partial = _ledger(
        {
            "lordchrist-telegraph-charnock-11": {
                "publication_id": "lordchrist-telegraph-charnock-11",
                "state": "published",
                "provider_effect": "verified",
                "telegram_message_id": 1601,
                "scheduled_reissue": {"state": "dispatching"},
            }
        }
    )
    assert slot_evidence(calendar[0], partial)["status"] == "ambiguous"

    orphan = _ledger({"lordchrist-telegraph-charnock-11": None})
    assert slot_evidence(calendar[0], orphan)["status"] == "unprovable"

    # A deletion without a replacement is an incident, not a catch-up candidate.
    deleted = _ledger(
        {
            "lordchrist-telegraph-charnock-11": {
                "publication_id": "lordchrist-telegraph-charnock-11",
                "state": "published",
                "provider_effect": "verified",
                "telegram_message_id": 9999,
            }
        }
    )
    assert slot_evidence(calendar[0], deleted)["status"] == "unprovable"


def test_approval_requires_the_exact_missed_slot_and_a_free_future_day(tmp_path: Path) -> None:
    _copy_contract(tmp_path)
    ledger = _ledger()
    good = _approval([_slot("lordchrist-telegraph-charnock-06", "2026-12-22")], tmp_path)
    assert require_catchup_approval(good, repo_root=tmp_path, ledger=ledger, today=TODAY)["slots"]

    with pytest.raises(CharnockCatchupError, match="different V3 calendar digest"):
        require_catchup_approval(
            _approval(
                [_slot("lordchrist-telegraph-charnock-06", "2026-12-22")],
                tmp_path,
                calendar_digest="sha256:" + "0" * 64,
            ),
            repo_root=tmp_path,
            ledger=ledger,
            today=TODAY,
        )
    with pytest.raises(CharnockCatchupError, match="not a provably missed slot"):
        require_catchup_approval(
            _approval([_slot("lordchrist-telegraph-charnock-08", "2026-12-22")], tmp_path),
            repo_root=tmp_path,
            ledger=ledger,
            today=TODAY,
        )
    with pytest.raises(CharnockCatchupError, match="must be in the future"):
        require_catchup_approval(
            _approval([_slot("lordchrist-telegraph-charnock-06", "2026-12-11")], tmp_path),
            repo_root=tmp_path,
            ledger=ledger,
            today=TODAY,
        )
    with pytest.raises(CharnockCatchupError, match="conflicts with an existing reservation"):
        require_catchup_approval(
            _approval(
                [
                    _slot("lordchrist-telegraph-charnock-06", "2026-12-22"),
                    _slot("lordchrist-telegraph-charnock-07", "2026-12-22"),
                ],
                tmp_path,
            ),
            repo_root=tmp_path,
            ledger=ledger,
            today=TODAY,
        )


def test_editorial_hold_and_unknown_slot_cannot_be_catch_up_slots(tmp_path: Path) -> None:
    _copy_contract(tmp_path)
    with pytest.raises(ValueError, match="editorial send hold"):
        _approval([_slot("lordchrist-telegraph-charnock-13", "2026-12-22")], tmp_path)
    with pytest.raises(ValueError, match="outside the V3 calendar"):
        _slot("lordchrist-telegraph-charnock-99", "2026-12-22")
    with pytest.raises(ValueError, match="Tuesday/Friday"):
        _slot("lordchrist-telegraph-charnock-06", "2026-12-16")  # Wednesday


def test_apply_returns_an_amended_calendar_without_touching_the_pinned_one(tmp_path: Path) -> None:
    _copy_contract(tmp_path)
    pinned = (tmp_path / m.V3_CALENDAR).read_bytes()
    approval = _approval([_slot("lordchrist-telegraph-charnock-06", "2026-12-22")], tmp_path)
    payload = apply_catchup(approval, repo_root=tmp_path, ledger=_ledger(), today=TODAY)
    assert payload["calendar_digest_before"] != payload["calendar_digest_after"]
    amended = {slot["publication_id"]: slot["scheduled_on_moscow"] for slot in payload["amended_calendar"]["slots"]}
    assert amended["lordchrist-telegraph-charnock-06"] == "2026-12-22"
    assert amended["lordchrist-telegraph-charnock-08"] == "2026-12-15"
    assert (tmp_path / m.V3_CALENDAR).read_bytes() == pinned
    assert payload["applied_by"] == "FedorMilovanov"


def test_cli_plan_is_read_only_and_apply_requires_an_approval(tmp_path: Path, capsys) -> None:
    _copy_contract(tmp_path)
    ledger_path = tmp_path / "ledger.json"
    ledger_path.write_text(json.dumps(_ledger()), encoding="utf-8")
    from video_channel_manager import charnock_catchup

    assert (
        charnock_catchup.main(["--calendar-root", str(tmp_path), "--ledger", str(ledger_path), "--today", "2026-12-12"])
        == 0
    )
    assert "ПРОПУЩЕННЫЕ СЛОТЫ ЧАРНОКА" in capsys.readouterr().out

    approval_path = tmp_path / "approval.json"
    approval_path.write_text(
        json.dumps(
            _approval([_slot("lordchrist-telegraph-charnock-06", "2026-12-22")], tmp_path).model_dump(mode="json")
        ),
        encoding="utf-8",
    )
    assert (
        charnock_catchup.main(
            [
                "--calendar-root",
                str(tmp_path),
                "--ledger",
                str(ledger_path),
                "--today",
                "2026-12-12",
                "--approval",
                str(approval_path),
                "--apply",
            ]
        )
        == 0
    )
    applied = json.loads(capsys.readouterr().out)
    assert applied["amended_calendar"]["slots"]

    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    assert (
        charnock_catchup.main(
            [
                "--calendar-root",
                str(tmp_path),
                "--ledger",
                str(ledger_path),
                "--today",
                "2026-12-12",
                "--approval",
                str(bad),
            ]
        )
        == 3
    )
    assert "refused" in capsys.readouterr().out


def test_approval_registry_path_is_the_declared_artifact() -> None:
    assert str(CATCHUP_REGISTRY_PATH).endswith("charnock-catchup-v1.json")
