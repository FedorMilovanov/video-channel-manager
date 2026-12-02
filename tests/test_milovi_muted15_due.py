from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from scripts import milovi_muted15_due as due
from video_channel_manager.milovi_telegram_feed import PENDING_NULL_ATTEMPT_FIELDS


def test_fifteen_muted_release_rows_are_exact_but_editorially_blocked() -> None:
    rows = due.reviewed_items()
    assert len(rows) == 15
    assert rows[0]["publication_id"] == due.EXACT_FIRST
    assert rows[-1]["publication_id"] == due.EXACT_LAST
    assert len({row["sha256"] for row in rows}) == 15
    assert all(row["publishable"] is False for row in rows)
    assert all(
        row["editorial_blockers"]
        == [
            "historical_duplicate_reconciliation_pending",
            "source_visual_rights_not_verified",
        ]
        for row in rows
    )


def test_due_dates_one_each_day_and_absolute_year_gate() -> None:
    rows = due.reviewed_items()
    tz = ZoneInfo("Europe/Moscow")
    dispatchable_rows = [{**row, "publishable": True, "editorial_blockers": []} for row in rows]
    for day in range(8, 23):
        start = datetime(2026, 11, day, 19, 0, tzinfo=tz)
        assert due.due_row(start + timedelta(minutes=7), dispatchable_rows)["publication_id"] == (
            f"milovi-feed-202611{day:02d}-001"
        )
        assert due.due_row(start + timedelta(minutes=7), rows) is None
        assert due.due_row(start - timedelta(seconds=1), dispatchable_rows) is None
        assert due.due_row(start + timedelta(hours=2), dispatchable_rows) is None
    for wrong in (
        datetime(2026, 11, 7, 19, 7, tzinfo=tz),
        datetime(2026, 11, 23, 19, 7, tzinfo=tz),
        datetime(2027, 11, 8, 19, 7, tzinfo=tz),
    ):
        assert due.due_row(wrong, rows) is None


def test_refuses_clock_without_timezone() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        due.due_row(datetime(2026, 11, 8, 19, 7), due.reviewed_items())


def test_unresolved_editorial_gates_never_dispatch_even_with_clean_pending_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = due.reviewed_items()[0]
    assert row["publishable"] is False
    checked: list[str] = []

    def unexpected_state_check(
        name: str, *, state_checkout: Path, require_publishable: bool = False
    ) -> dict[str, object]:
        checked.append(name)
        return {}

    monkeypatch.setattr(due, "state_check", unexpected_state_check)
    assert due.exact_state_decision(row, checkout=tmp_path) is False
    assert checked == []


def test_provider_inert_schedule_requires_actual_publishable_protected_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = {**due.reviewed_items()[0], "publishable": True, "editorial_blockers": []}
    pid = row["publication_id"]
    state_file = tmp_path / "content/telegram/milovi-cake/feed" / (pid + ".json")
    state_file.parent.mkdir(parents=True)
    data = {
        "entries": {
            pid: {
                "state": "pending",
                "provider_effect": "impossible",
                **dict.fromkeys(PENDING_NULL_ATTEMPT_FIELDS),
            }
        }
    }
    state_file.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(
        due,
        "state_check",
        lambda name, *, state_checkout, require_publishable=False: {
            "valid": True,
            "state": "pending",
            "provider_effect": "impossible",
        },
    )
    assert due.exact_state_decision(row, checkout=tmp_path) is True
    data["entries"][pid]["intent_id"] = "already-attempted"
    state_file.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="unresolved provider intent"):
        due.exact_state_decision(row, checkout=tmp_path)


def test_terminal_receipt_is_never_dispatched_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = {**due.reviewed_items()[0], "publishable": True, "editorial_blockers": []}
    pid = row["publication_id"]
    state_file = tmp_path / "content/telegram/milovi-cake/feed" / (pid + ".json")
    state_file.parent.mkdir(parents=True)
    state_file.write_text(
        json.dumps(
            {
                "entries": {
                    pid: {
                        "state": "published",
                        "provider_effect": "verified",
                        "message_id": 32,
                        "message_url": "https://t.me/MiloviCake/32",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        due,
        "state_check",
        lambda name, *, state_checkout, require_publishable=False: {
            "valid": True,
            "state": "published",
            "provider_effect": "verified",
        },
    )
    checked: list[str] = []

    def check_receipt(candidate: dict, *, checkout: Path, as_of: datetime) -> None:
        assert checkout == tmp_path and as_of.tzinfo is not None
        checked.append(candidate["publication_id"])

    monkeypatch.setattr(due, "_require_exact_verified_receipt", check_receipt)
    assert due.exact_state_decision(row, checkout=tmp_path) is False
    assert checked == [pid]


def test_unknown_result_fails_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = {**due.reviewed_items()[0], "publishable": True, "editorial_blockers": []}
    pid = row["publication_id"]
    file = tmp_path / "content/telegram/milovi-cake/feed" / (pid + ".json")
    file.parent.mkdir(parents=True)
    file.write_text(
        json.dumps(
            {
                "entries": {
                    pid: {
                        "state": "unknown",
                        "provider_effect": "may_exist",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        due,
        "state_check",
        lambda name, *, state_checkout, require_publishable=False: {
            "valid": True,
            "state": "unknown",
            "provider_effect": "may_exist",
        },
    )
    with pytest.raises(ValueError, match="unresolved"):
        due.exact_state_decision(row, checkout=tmp_path)


def test_workflow_serializes_shared_state_and_does_not_send_directly() -> None:
    src = Path(".github/workflows/milovi-telegram-muted15-due-20261108.yml").read_text(encoding="utf-8")
    assert "schedule:" not in src
    assert "cron:" not in src
    assert "workflow_dispatch:" in src
    assert "audit-expired" in src
    assert "always() && github.event_name == 'schedule'" in src
    assert "Milovi Telegram feed quality" not in src
    assert "workflow_run:" not in src
    assert "group: milovi-cake-telegram-publisher" in src
    assert "milovi-telegram-feed-publisher.yml" in src
    assert "initialize-all" not in src
    assert "state/milovi-cake-telegram" in src
    assert "contents: read" in src and "actions: write" in src
    assert 'git -C "$STATE_DIR" push' not in src
    assert "steps.due.outputs.dispatch == " + "'true'" in src
    assert "operation=publish" in src
    assert "sendVideo" not in src
    assert "MILOVI_CAKE_TELEGRAM_BOT_TOKEN" not in src


def test_expired_windows_report_only_elapsed_pending_items(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = due.reviewed_items()
    calls: list[str] = []

    def fake_check(pid: str, *, state_checkout: Path) -> dict[str, object]:
        assert state_checkout == tmp_path
        calls.append(pid)
        if pid.endswith("08-001"):
            return {"state": "published", "provider_effect": "verified"}
        return {"state": "pending", "provider_effect": "impossible"}

    monkeypatch.setattr(due, "state_check", fake_check)
    checked: list[str] = []

    def check_receipt(candidate: dict, *, checkout: Path, as_of: datetime) -> None:
        assert checkout == tmp_path and as_of.tzinfo is not None
        checked.append(candidate["publication_id"])

    monkeypatch.setattr(due, "_require_exact_verified_receipt", check_receipt)
    pending_checked: list[str] = []

    def check_pending(pid: str, *, checkout: Path) -> None:
        assert checkout == tmp_path
        pending_checked.append(pid)

    monkeypatch.setattr(due, "_require_clean_pending", check_pending)
    moment = datetime(2026, 11, 10, 0, 53, tzinfo=ZoneInfo("Europe/Moscow"))
    assert due.missed_delivery_windows(moment, rows, checkout=tmp_path) == ["milovi-feed-20261109-001"]
    assert calls == ["milovi-feed-20261108-001", "milovi-feed-20261109-001"]
    assert checked == ["milovi-feed-20261108-001"]
    assert pending_checked == ["milovi-feed-20261109-001"]


def test_all_verified_elapsed_windows_have_no_false_missed_alert(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = due.reviewed_items()
    monkeypatch.setattr(
        due,
        "state_check",
        lambda pid, *, state_checkout: {"state": "published", "provider_effect": "verified"},
    )
    checked: list[str] = []

    def check_receipt(candidate: dict, *, checkout: Path, as_of: datetime) -> None:
        assert checkout == tmp_path and as_of.tzinfo is not None
        checked.append(candidate["publication_id"])

    monkeypatch.setattr(due, "_require_exact_verified_receipt", check_receipt)
    moment = datetime(2026, 11, 14, 0, 53, tzinfo=ZoneInfo("Europe/Moscow"))
    assert due.missed_delivery_windows(moment, rows, checkout=tmp_path) == []
    assert checked == [f"milovi-feed-202611{day:02d}-001" for day in range(8, 14)]


@pytest.mark.parametrize(
    ("state", "effect"),
    [("unknown", "may_exist"), ("dispatching", "may_exist"), ("skipped", "impossible")],
)
def test_overdue_window_with_unresolved_or_inconsistent_state_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state: str, effect: str
) -> None:
    rows = due.reviewed_items()
    monkeypatch.setattr(due, "state_check", lambda pid, *, state_checkout: {"state": state, "provider_effect": effect})
    moment = datetime(2026, 11, 10, 0, 53, tzinfo=ZoneInfo("Europe/Moscow"))
    with pytest.raises(ValueError, match="unsafe or inconsistent"):
        due.missed_delivery_windows(moment, rows, checkout=tmp_path)


def test_no_lookahead_and_no_timezone_free_overdue_audit(tmp_path: Path) -> None:
    rows = due.reviewed_items()
    with pytest.raises(ValueError, match="timezone-aware"):
        due.missed_delivery_windows(datetime(2026, 11, 10, 0, 53), rows, checkout=tmp_path)
    # Before the very first two-hour boundary, no past publication may be inspected.
    assert (
        due.missed_delivery_windows(
            datetime(2026, 11, 8, 20, 59, tzinfo=ZoneInfo("Europe/Moscow")),
            rows,
            checkout=tmp_path,
        )
        == []
    )
