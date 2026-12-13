"""Provider-free backlog regressions: receipts, uncertainty, drift and spacing."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from scripts import lordchrist_telegraph_backlog as backlog


def _write(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _blob(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _fixture(tmp_path: Path) -> tuple[Path, Path, Path]:
    items = [
        {"publication_id": "a-old", "status": "ready", "scheduled_on_moscow": "2026-11-10"},
        {"publication_id": "b-held", "status": "ready", "scheduled_on_moscow": "2026-11-12"},
        {"publication_id": "c-done", "status": "ready", "scheduled_on_moscow": "2026-11-14"},
        {"publication_id": "d-undated", "status": "ready"},
        {"publication_id": "g-canary", "status": "ready", "is_canary": True},
    ]
    entries = {
        "c-done": {
            "publication_id": "c-done",
            "state": "published",
            "provider_effect": "verified",
            "telegram_provider_effect": "verified",
            "telegram_chat_id": backlog.LORDCHRIST_CHAT_ID,
            "telegram_message_id": 1,
            "telegraph_url": "https://telegra.ph/example",
            "telegram_published_at_utc": "2026-11-14T10:00:00+00:00",
        },
    }
    calendar = []
    for pid, when, original_id in (
        ("e-calendar-old", "2026-11-11", 1596),
        ("f-calendar-next", "2026-11-24", 1600),
        ("h-calendar-verified", "2026-11-20", 1599),
    ):
        article = tmp_path / f"{pid}.json"
        article.write_text(f"synthetic article for {pid}", encoding="utf-8")
        blob = _blob(article)
        url = f"https://telegra.ph/{pid}"
        source = "sha256:" + "a" * 64
        items.append(
            {
                "publication_id": pid,
                "status": "ready",
                "scheduled_on_moscow": when,
                "article": {"path": article.name, "git_blob_sha": blob},
            }
        )
        binding = {
            "publication_id": pid,
            "scheduled_on_moscow": when,
            "article_git_blob_sha": blob,
            "source_article_sha256": source,
            "verified_telegraph_url": url,
            "deleted_telegram_message_id": original_id,
        }
        calendar.append(binding)
        entries[pid] = {
            "publication_id": pid,
            "state": "published",
            "provider_effect": "verified",
            "telegram_chat_id": backlog.LORDCHRIST_CHAT_ID,
            "telegram_message_id": original_id,
            "telegram_published_at_utc": "2026-11-05T04:15:13+00:00",
            "telegraph_url": url,
            "article_sha256": source,
        }
        if pid == "h-calendar-verified":
            entries[pid]["scheduled_reissue"] = {
                "state": "verified",
                "provider_effect": "verified",
                "new_message_id": 1630,
                "scheduled_on_moscow": when,
                "original_deleted_message_id": original_id,
                "source_article_sha256": source,
                "telegraph_url": url,
                "sent_at_moscow": "2026-11-20T12:05:33+03:00",
                "verified_at_moscow": "2026-11-20T12:05:46+03:00",
            }
    queue = _write(tmp_path / "queue.json", {"items": items})
    ledger = _write(
        tmp_path / "ledger.json",
        {
            "schema_name": "video-channel-manager.lordchrist-telegraph-ledger",
            "schema_version": 1,
            "project_key": "lord-god-strength",
            "entries": entries,
        },
    )
    manifest = _write(
        tmp_path / "manifest.json",
        {
            "schema_name": "video-channel-manager.lordchrist-charnock-2026-reissue-v1",
            "schema_version": 1,
            "channel": "@lordchrist",
            "timezone": "Europe/Moscow",
            "release_time": "12:00",
            "items": calendar,
        },
    )
    return queue, ledger, manifest


def _plan_files(tmp_path: Path, *, today: str = "2026-11-21", gap: int = 3, priority=(), holds=None, **kwargs) -> dict:
    return backlog.build_plan(
        queue_path=tmp_path / "queue.json",
        ledger_path=tmp_path / "ledger.json",
        manifest_path=tmp_path / "manifest.json",
        today=date.fromisoformat(today),
        start=date.fromisoformat(today) + timedelta(days=1),
        gap_days=gap,
        priority=priority,
        holds=holds if holds is not None else frozenset({"b-held"} | set(backlog.EDITORIAL_HOLDS)),
        repo_root=tmp_path,
        **kwargs,
    )


def _plan(tmp_path: Path, **kwargs) -> dict:
    _fixture(tmp_path)
    return _plan_files(tmp_path, **kwargs)


def _record(plan: dict, group: str, pid: str) -> dict:
    return next(record for record in plan[group] if record["publication_id"] == pid)


def test_verified_reissue_wins_and_original_deleted_message_is_not_reissue(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    old = _record(plan, "calendar_owned", "e-calendar-old")
    assert old["deleted_telegram_message_id"] == 1596
    assert old["receipt_status"] == "unclaimed"
    assert old["calendar_overdue_days"] == 10
    reissued = _record(plan, "published", "h-calendar-verified")
    assert reissued["receipt_status"] == "verified"
    assert reissued["telegram_message_id"] == 1630  # never the deleted 1599
    assert "h-calendar-verified" not in [slot["publication_id"] for slot in plan["proposal"]]
    assert _record(plan, "published", "c-done")["receipt_status"] == "verified_receipt"


def test_jude_date_is_not_suggested_while_old_run_target_is_unknown(tmp_path: Path) -> None:
    queue_path, _, _ = _fixture(tmp_path)
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    jude = "lordchrist-telegraph-jude-1-5-20261105"
    queue["items"].append({"publication_id": jude, "status": "ready", "scheduled_on_moscow": "2026-11-15"})
    _write(queue_path, queue)

    plan = _plan_files(tmp_path, priority=(jude,))
    record = _record(plan, "overdue", jude)
    assert record["receipt_status"] == "no_ledger_entry"  # not proof of provider absence
    assert "queued_run_43098273140_target_unknown" in record["proposal_blockers"]
    assert jude not in [slot["publication_id"] for slot in plan["proposal"]]
    assert "queued_run_43098273140_target_unknown" in backlog.render(plan)


@pytest.mark.parametrize(
    "case", ["legacy", "verified", "missing", "wrong_blob", "wrong_message", "wrong_url", "conflict"]
)
def test_reformation_alias_never_becomes_a_new_release(tmp_path: Path, case: str) -> None:
    queue_path, ledger_path, _ = _fixture(tmp_path)
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    history = backlog.REFORMATION_QUEUE_ID
    original = backlog.REFORMATION_RECEIPT_ID
    queue["items"].append(
        {
            "publication_id": history,
            "status": "ready",
            "article": {"git_blob_sha": "0" * 40 if case == "wrong_blob" else backlog.REFORMATION_QUEUE_BLOB},
        }
    )
    receipt = {
        "publication_id": original,
        "telegram_chat_id": backlog.LORDCHRIST_CHAT_ID,
        "telegram_message_id": 1594 if case == "wrong_message" else backlog.REFORMATION_MESSAGE_ID,
        "telegraph_url": "https://telegra.ph/another-page" if case == "wrong_url" else backlog.REFORMATION_PAGE_URL,
        "telegram_published_at_utc": "2026-11-01T20:58:19+00:00",
    }
    if case == "verified":
        receipt.update(state="published", provider_effect="verified", telegram_provider_effect="verified")
    if case != "missing":
        ledger["entries"][original] = receipt
    if case == "conflict":
        ledger["entries"][history] = {**receipt, "publication_id": history}
    _write(queue_path, queue)
    _write(ledger_path, ledger)
    before = ledger_path.read_bytes()

    plan = _plan_files(tmp_path, priority=(history,))
    if case in {"legacy", "verified"}:
        record = _record(plan, "published", history)
        assert record["receipt_status"] == f"{case}_receipt"
        assert record["telegram_message_id"] == 1593
        assert record["published_on_moscow"] == "2026-11-01"
        assert not any(r["publication_id"] == original for r in plan["ledger_only"])
        assert "Telegram #1593" in backlog.render(plan)
    else:
        record = _record(plan, "needs_reconciliation", history)
        assert record["receipt_status"] == "ambiguous"
        assert plan["proposal"] == []
    assert record["historical_receipt_id"] == original
    assert "historical_article_no_replay" in record["proposal_blockers"]
    assert history not in [slot["publication_id"] for slot in plan["proposal"]]
    assert ledger_path.read_bytes() == before


def test_reissue_spacing_uses_actual_send_date_not_verification_date(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    receipt = ledger["entries"]["h-calendar-verified"]["scheduled_reissue"]
    receipt["sent_at_moscow"] = "2026-11-21T21:05:33+00:00"  # 22 November in Moscow
    receipt["verified_at_moscow"] = "2026-11-23T00:05:46+03:00"
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path, gap=1)
    reissued = _record(plan, "published", "h-calendar-verified")
    assert reissued["published_on_moscow"] == "2026-11-22"
    assert plan["proposal"]  # other proposals can still be considered
    assert all(slot["proposed_date"] != "2026-11-22" for slot in plan["proposal"])


@pytest.mark.parametrize("sent_at", [None, "", "invalid", "2026-11-20T12:05:33", 123])
def test_unknown_reissue_send_date_suppresses_all_date_proposals(tmp_path: Path, sent_at) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    receipt = ledger["entries"]["h-calendar-verified"]["scheduled_reissue"]
    if sent_at is None:
        receipt.pop("sent_at_moscow")
    else:
        receipt["sent_at_moscow"] = sent_at
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path)
    record = _record(plan, "published", "h-calendar-verified")
    assert record["receipt_status"] == "verified"  # retain the terminal no-replay evidence
    assert record["telegram_message_id"] == 1630
    assert record["published_on_moscow"] is None
    assert "h-calendar-verified:publication_date_unresolved" in plan["proposal_suppressed_by"]
    assert plan["proposal"] == []
    assert "publication_date_unresolved" in backlog.render(plan)


def test_uncertain_provider_effect_suppresses_other_date_proposals(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["a-old"] = {"publication_id": "a-old", "state": "dispatching", "provider_effect": "may_exist"}
    ledger["entries"]["e-calendar-old"]["scheduled_reissue"] = {"state": "sent", "provider_effect": "may_exist"}
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path)
    assert "a-old:publication_receipt_ambiguous" in plan["proposal_suppressed_by"]
    assert "e-calendar-old:reissue_receipt_ambiguous" in plan["proposal_suppressed_by"]
    assert plan["proposal"] == []


def test_deleted_original_receipt_still_reserves_its_actual_publication_date(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["e-calendar-old"]["telegram_published_at_utc"] = "2026-11-22T09:00:00+00:00"
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path, gap=1)
    record = _record(plan, "calendar_owned", "e-calendar-old")
    assert record["receipt_status"] == "unclaimed"
    assert record["original_published_on_moscow"] == "2026-11-22"
    assert plan["proposal"]
    assert all(slot["proposed_date"] != "2026-11-22" for slot in plan["proposal"])


@pytest.mark.parametrize("pid,group", [("e-calendar-old", "calendar_owned"), ("h-calendar-verified", "published")])
def test_missing_original_publication_date_blocks_all_draft_dates(tmp_path: Path, pid: str, group: str) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"][pid].pop("telegram_published_at_utc")
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path)
    assert _record(plan, group, pid)["original_published_on_moscow"] is None
    assert f"{pid}:original_publication_date_unresolved" in plan["proposal_suppressed_by"]
    assert plan["proposal"] == []


def test_ledger_only_receipt_reserves_send_date_but_is_never_requeued(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["orphan-legacy"] = {
        "publication_id": "orphan-legacy",
        "telegram_chat_id": backlog.LORDCHRIST_CHAT_ID,
        "telegram_message_id": 17,
        "telegraph_url": "https://telegra.ph/old-page",
        "telegram_published_at_utc": "2026-11-22T09:00:00+00:00",
    }
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path, gap=1, priority=("orphan-legacy",))
    old = _record(plan, "ledger_only", "orphan-legacy")
    assert old["receipt_status"] == "legacy_receipt"
    assert old["published_on_moscow"] == "2026-11-22"
    assert old["telegram_message_id"] == 17
    assert plan["proposal"]
    assert all(slot["proposed_date"] != "2026-11-22" for slot in plan["proposal"])
    assert "orphan-legacy" not in [slot["publication_id"] for slot in plan["proposal"]]
    assert "orphan-legacy" in backlog.render(plan)


def test_ambiguous_ledger_only_receipt_suppresses_all_date_proposals(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["orphan-unknown"] = {"publication_id": "orphan-unknown", "provider_effect": "may_exist"}
    _write(ledger_path, ledger)

    plan = _plan_files(tmp_path)
    assert _record(plan, "ledger_only", "orphan-unknown")["receipt_status"] == "ambiguous"
    assert "orphan-unknown:ledger_only_receipt_ambiguous" in plan["proposal_suppressed_by"]
    assert plan["proposal"] == []


def test_invalid_ledger_only_identity_fails_closed(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"][""] = {"publication_id": "", "provider_effect": "may_exist"}
    _write(ledger_path, ledger)
    with pytest.raises(SystemExit, match="invalid publication identity"):
        _plan_files(tmp_path)


def test_overdue_undated_and_holds_are_separate(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    assert [r["publication_id"] for r in plan["overdue"]] == ["a-old", "b-held"]
    assert [r["publication_id"] for r in plan["undated"]] == ["d-undated", "g-canary"]
    proposed = [slot["publication_id"] for slot in plan["proposal"]]
    assert sorted(proposed) == ["a-old", "d-undated", "e-calendar-old"]
    assert "b-held" not in proposed and "g-canary" not in proposed


def test_proposal_respects_gap_from_both_past_and_future_occupied_slots(tmp_path: Path) -> None:
    plan = _plan(tmp_path)
    dates = [date.fromisoformat(slot["proposed_date"]) for slot in plan["proposal"]]
    occupied = {date(2026, 11, 20), date(2026, 11, 24)}
    assert dates[0] == date(2026, 11, 27)  # 22/23 would be too close to the 24th
    assert all(abs((proposed - booked).days) >= 3 for proposed in dates for booked in occupied)
    assert all((later - earlier).days >= 3 for earlier, later in zip(dates, dates[1:], strict=False))
    assert dates == sorted(dates)
    busy = {date(2026, 11, 24)}
    slots = backlog.propose_slots(
        [{"publication_id": "x", "source": "queue"}], start=date(2026, 11, 22), gap_days=3, busy=busy
    )
    assert slots[0]["proposed_date"] == "2026-11-27"
    assert busy == {date(2026, 11, 24)}  # no caller mutation


def test_priority_does_not_override_safety(tmp_path: Path) -> None:
    plan = _plan(tmp_path, priority=("e-calendar-old", "b-held"))
    assert plan["proposal"][0]["publication_id"] == "e-calendar-old"
    assert "b-held" not in [r["publication_id"] for r in plan["proposal"]]


@pytest.mark.parametrize(
    "partial",
    [
        None,
        {},
        {"state": "sent", "provider_effect": "may_exist"},
        {"state": "verified", "provider_effect": "verified", "new_message_id": 1630},
    ],
)
def test_any_partial_reissue_is_ambiguous_and_never_proposed(tmp_path: Path, partial) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["e-calendar-old"]["scheduled_reissue"] = partial
    _write(ledger_path, ledger)
    plan = _plan_files(tmp_path)
    record = _record(plan, "calendar_owned", "e-calendar-old")
    assert record["receipt_status"] == "ambiguous"
    assert "reissue_receipt_ambiguous" in record["proposal_blockers"]
    assert "e-calendar-old" not in [slot["publication_id"] for slot in plan["proposal"]]


def test_mismatched_terminal_identity_is_never_treated_as_published_or_pending(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    ledger["entries"]["h-calendar-verified"]["scheduled_reissue"]["source_article_sha256"] = "sha256:" + "0" * 64
    _write(ledger_path, ledger)
    plan = _plan_files(tmp_path)
    assert _record(plan, "calendar_owned", "h-calendar-verified")["receipt_status"] == "ambiguous"
    assert "h-calendar-verified" not in [slot["publication_id"] for slot in plan["proposal"]]


def test_missing_ledger_disables_every_proposal_including_charnock(tmp_path: Path) -> None:
    queue, ledger, manifest = _fixture(tmp_path)
    ledger.unlink()
    plan = backlog.build_plan(
        queue_path=queue,
        ledger_path=ledger,
        manifest_path=manifest,
        today=date(2026, 11, 21),
        start=date(2026, 11, 22),
        gap_days=3,
        repo_root=tmp_path,
    )
    assert plan["ledger_source"] == "absent"
    assert plan["proposal"] == []
    assert _record(plan, "calendar_owned", "e-calendar-old")["receipt_status"] == "unavailable"
    assert _record(plan, "needs_reconciliation", "a-old")["receipt_status"] == "unavailable"
    assert "ledger не прочитан" in backlog.render(plan)


def test_missing_original_and_ambiguous_ordinary_receipt_never_propose(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    del ledger["entries"]["e-calendar-old"]
    ledger["entries"]["a-old"] = {"publication_id": "a-old", "state": "dispatching", "provider_effect": "may_exist"}
    _write(ledger_path, ledger)
    plan = _plan_files(tmp_path)
    assert _record(plan, "calendar_owned", "e-calendar-old")["receipt_status"] == "ambiguous"
    assert _record(plan, "needs_reconciliation", "a-old")["receipt_status"] == "ambiguous"
    assert not {"a-old", "e-calendar-old"} & {slot["publication_id"] for slot in plan["proposal"]}


def test_source_file_queue_and_date_drift_block_calendar_proposal(tmp_path: Path) -> None:
    queue_path, _, _ = _fixture(tmp_path)
    queue = json.loads(queue_path.read_text(encoding="utf-8"))
    entry = next(r for r in queue["items"] if r["publication_id"] == "e-calendar-old")
    entry["scheduled_on_moscow"] = "2026-11-12"
    entry["article"]["git_blob_sha"] = "0" * 40
    _write(queue_path, queue)
    plan = _plan_files(tmp_path)
    blockers = _record(plan, "calendar_owned", "e-calendar-old")["proposal_blockers"]
    assert {"queue_calendar_date_mismatch", "queue_calendar_blob_mismatch", "queue_article_file_blob_mismatch"} <= set(
        blockers
    )
    assert "e-calendar-old" not in [slot["publication_id"] for slot in plan["proposal"]]


def test_legacy_receipt_requires_matching_target_and_timestamp(tmp_path: Path) -> None:
    _, ledger_path, _ = _fixture(tmp_path)
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    entry = ledger["entries"]["c-done"]
    for field in ("state", "provider_effect", "telegram_provider_effect"):
        entry.pop(field)
    _write(ledger_path, ledger)
    assert _record(_plan_files(tmp_path), "published", "c-done")["receipt_status"] == "legacy_receipt"
    entry["telegram_chat_id"] = -1001234567890
    _write(ledger_path, ledger)
    assert _record(_plan_files(tmp_path), "needs_reconciliation", "c-done")["receipt_status"] == "ambiguous"


def test_invalid_or_proposal_manifest_and_bad_ledger_fail_closed(tmp_path: Path) -> None:
    _, ledger_path, manifest_path = _fixture(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["proposal_status"] = "PROPOSAL_ONLY_NOT_APPROVED"
    _write(manifest_path, manifest)
    with pytest.raises(SystemExit, match="unreviewed"):
        _plan_files(tmp_path)
    manifest.pop("proposal_status")
    _write(manifest_path, manifest)
    _write(ledger_path, {"entries": {}})
    with pytest.raises(SystemExit, match="invalid or unbound"):
        _plan_files(tmp_path)


def test_inert_charnock_proposal_never_moves_verified_09_or_becomes_active_manifest() -> None:
    directory = backlog.ROOT / "content/telegram/lordchrist/telegraph-v1/charnock"
    proposal_path = directory / "charnock-reschedule-2026-proposal-20261121.json"
    proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
    active = json.loads((directory / "charnock-reschedule-2026.json").read_text(encoding="utf-8"))
    by_id = lambda data: {item["publication_id"]: item for item in data["items"]}  # noqa: E731
    assert proposal["proposal_status"] == "PROPOSAL_ONLY_NOT_APPROVED"
    assert by_id(proposal)["lordchrist-telegraph-charnock-09"] == by_id(active)["lordchrist-telegraph-charnock-09"]
    for number in (10, 11, 12, 13):
        pid = f"lordchrist-telegraph-charnock-{number}"
        assert by_id(proposal)[pid] == by_id(active)[pid]
    for number, when in ((6, "2026-12-08"), (7, "2026-12-11"), (8, "2026-12-15")):
        assert by_id(proposal)[f"lordchrist-telegraph-charnock-{number:02}"]["scheduled_on_moscow"] == when
    with pytest.raises(SystemExit, match="unreviewed"):
        backlog.load_calendar_manifest(proposal_path)


def test_real_repository_without_ledger_is_inert_and_does_not_invent_publications(tmp_path: Path) -> None:
    plan = backlog.build_plan(
        queue_path=backlog.ROOT / backlog.QUEUE_PATH,
        ledger_path=tmp_path / "absent-ledger.json",
        manifest_path=backlog.ROOT / backlog.MANIFEST_PATH,
        today=date(2026, 11, 22),
        start=date(2026, 11, 23),
        gap_days=3,
    )
    assert plan["read_only"] is True
    assert plan["counts"]["published"] == 0
    assert plan["counts"]["calendar_owned"] == 8
    assert plan["proposal"] == []
    assert plan["editorial_holds"] == ["lordchrist-telegraph-charnock-13"]
    assert "Только чтение" in backlog.render(plan)


def test_canonical_backlog_uses_v3_dates_and_preserves_legacy_09() -> None:
    calendar = backlog.load_report_calendar(backlog.ROOT / backlog.MANIFEST_PATH, backlog.ROOT)
    dates = {
        6: "2026-12-08",
        7: "2026-12-11",
        8: "2026-12-15",
        10: "2026-12-18",
        11: "2026-11-27",
        12: "2026-12-01",
        13: "2026-12-04",
    }
    for number, day in dates.items():
        binding = calendar[f"lordchrist-telegraph-charnock-{number:02}"]
        assert binding["scheduled_on_moscow"] == day
        assert binding["report_calendar_version"] == 3
    assert calendar["lordchrist-telegraph-charnock-09"]["scheduled_on_moscow"] == "2026-11-20"
    assert "report_calendar_version" not in calendar["lordchrist-telegraph-charnock-09"]

    items = backlog.load_queue(backlog.ROOT / backlog.QUEUE_PATH)
    ledger = {}
    for pid, binding in calendar.items():
        entry = {
            "publication_id": pid,
            "state": "published",
            "provider_effect": "verified",
            "telegram_chat_id": backlog.LORDCHRIST_CHAT_ID,
            "telegram_message_id": binding["deleted_telegram_message_id"],
            "telegraph_url": binding["verified_telegraph_url"],
            "article_sha256": binding.get("historical_source_article_sha256", binding["source_article_sha256"]),
            "github_sha": binding.get("original_github_sha"),
            "cover_sha256": binding.get("original_cover_sha256"),
            "telegram_published_at_utc": "2026-11-05T04:15:13+00:00",
        }
        ledger[pid] = entry
    for number in (9, 11):
        pid = f"lordchrist-telegraph-charnock-{number:02}"
        binding = calendar[pid]
        receipt = {
            "state": "verified",
            "provider_effect": "verified",
            "new_message_id": 1630 if number == 9 else 1700,
            "scheduled_on_moscow": binding["scheduled_on_moscow"],
            "original_deleted_message_id": binding["deleted_telegram_message_id"],
            "source_article_sha256": binding["source_article_sha256"],
            "telegraph_url": binding["verified_telegraph_url"],
            "sent_at_moscow": binding["scheduled_on_moscow"] + "T12:05:33+03:00",
        }
        if binding.get("binding_git_blob_sha"):
            receipt["binding_git_blob_sha"] = binding["binding_git_blob_sha"]
        ledger[pid]["scheduled_reissue"] = receipt

    groups = backlog.classify(items, ledger, calendar, today=date(2026, 12, 19), root=backlog.ROOT)
    for number in (6, 7, 8, 10, 12, 13):
        pid = f"lordchrist-telegraph-charnock-{number:02}"
        record = _record(groups, "calendar_owned", pid)
        assert record["calendar_date"] == dates[number]
        assert record["receipt_status"] == "unclaimed"
        assert "queue_calendar_date_mismatch" not in record["proposal_blockers"]
        assert "queue_calendar_blob_mismatch" not in record["proposal_blockers"]
        assert "v3_calendar_owned_no_automatic_reschedule" in record["proposal_blockers"]
        assert "v3_release_approval_missing" in record["proposal_blockers"]
    assert _record(groups, "published", "lordchrist-telegraph-charnock-09")["telegram_message_id"] == 1630
    assert _record(groups, "published", "lordchrist-telegraph-charnock-11")["telegram_message_id"] == 1700

    # A terminal receipt for a different versioned binding is never accepted.
    ledger["lordchrist-telegraph-charnock-11"]["scheduled_reissue"]["binding_git_blob_sha"] = "0" * 40
    groups = backlog.classify(items, ledger, calendar, today=date(2026, 12, 19), root=backlog.ROOT)
    record = _record(groups, "calendar_owned", "lordchrist-telegraph-charnock-11")
    assert record["receipt_status"] == "ambiguous"


def test_default_slot_is_daytime_and_never_catches_up_after_1400_moscow() -> None:
    today = date(2026, 11, 22)
    assert backlog._default_proposal_start(today, datetime(2026, 11, 22, 2, tzinfo=UTC)) == today
    assert backlog._default_proposal_start(today, datetime(2026, 11, 22, 10, 59, tzinfo=UTC)) == today
    assert backlog._default_proposal_start(today, datetime(2026, 11, 22, 11, tzinfo=UTC)) == date(2026, 11, 23)
    assert backlog._default_proposal_start(today, datetime(2026, 11, 23, 9, tzinfo=UTC)) == date(2026, 11, 23)
    with pytest.raises(ValueError, match="timezone-aware"):
        backlog._default_proposal_start(today, datetime(2026, 11, 22, 9))


def test_output_cannot_overwrite_repo_content_or_input(tmp_path: Path) -> None:
    queue, ledger, manifest = _fixture(tmp_path)
    before = queue.read_bytes()
    with pytest.raises(SystemExit, match="cannot overwrite"):
        backlog._safe_output_path(tmp_path, queue, (queue, ledger, manifest))
    with pytest.raises(SystemExit, match="artifacts"):
        backlog._safe_output_path(tmp_path, tmp_path / "article.json", (queue, ledger, manifest))
    out = tmp_path / "artifacts" / "report.json"
    assert backlog._safe_output_path(tmp_path, out, (queue, ledger, manifest)) == out
    assert queue.read_bytes() == before


def test_main_falls_back_to_state_ref_without_claiming_freshness(tmp_path: Path, monkeypatch) -> None:
    seen: list[str] = []

    def fake_load(root, ref, ledger):
        seen.append(ref)
        return {}

    monkeypatch.setattr(backlog, "load_ledger_from_ref", fake_load)
    monkeypatch.setattr(
        backlog,
        "summarize_channel_lanes",
        lambda _root, _ref, **_kwargs: {
            "quote_v6": {
                "published": 13,
                "pending": 17,
                "blocked": 0,
                "ambiguous": 0,
                "latest_published_on_moscow": "2026-11-30",
                "queue_digest": "sha256:" + "d" * 64,
            }
        },
    )
    out = tmp_path / "plan.json"
    assert backlog.main(["--today", "2026-11-21", "--out", str(out), "--json"]) == 0
    assert seen == [backlog.DEFAULT_STATE_REMOTE_REF]
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert "not_proven" in saved["ledger_freshness"]
    assert saved["channel_lanes"]["quote_v6"]["published"] == 13
    assert "СОСЕДНИЕ ЛЕЙНЫ @lordchrist" in backlog.render(saved)


def test_lifecycle_view_reports_terminal_drift_and_unmonitored_platforms() -> None:
    plan = {
        "counts": {
            "published": 11,
            "overdue": 0,
            "upcoming": 0,
            "undated": 0,
            "calendar_owned": 1,
            "needs_reconciliation": 0,
            "ledger_only": 0,
        },
        "calendar_owned": [{"publication_id": "lordchrist-telegraph-charnock-11"}],
        "calendar_expired_counts": {
            "total": 1,
            "approval_present": 0,
            "approval_missing": 1,
            "editorial_hold": 0,
            "approval_missing_or_held": 1,
        },
        "channel_lanes": {
            "successor_depth_v3": {
                "source_status": "complete",
                "ambiguous": 0,
                "published": 30,
                "pending": 30,
                "unknown": 0,
                "pending_window_status": "undated",
            }
        },
        "external_channels": {},
    }
    view = backlog.build_lifecycle_view(backlog.ROOT, plan, today=date(2026, 12, 12))
    assert view["source_status"] == "complete"
    by_id = {queue["queue_id"]: queue for queue in view["queues"]}
    assert by_id["lordchrist-successor-depth-v3"]["consistency"] == "drift_terminal_with_pending"
    assert by_id["lordchrist-charnock-recovery-v3"]["consistency"] == "blocked"
    assert by_id["lord-god-vk-postponed-wave"]["consistency"] == "blocked"
    assert by_id["legendary-poet-instagram-reels"]["platform"] == "instagram"
    assert view["drift_count"] >= 1
    assert view["unmonitored_count"] >= 3
    assert any("drift_terminal_with_pending" in line for line in view["lines"])
    assert any("unmonitored" in line for line in view["lines"])


def test_lifecycle_view_consumes_drained_and_countdown_lanes() -> None:
    """`DRAINED` has a consequence: never-again and the pending countdown."""

    plan = {
        "counts": {
            "published": 0,
            "overdue": 0,
            "upcoming": 0,
            "undated": 0,
            "ledger_only": 0,
            "calendar_owned": 0,
            "needs_reconciliation": 0,
        },
        "calendar_owned": [],
        "calendar_expired_counts": {
            "total": 0,
            "approval_present": 0,
            "approval_missing": 0,
            "editorial_hold": 0,
            "approval_missing_or_held": 0,
        },
        "channel_lanes": {
            "quote_v6": {
                "source_status": "complete",
                "ambiguous": 0,
                "published": 30,
                "pending": 0,
                "unknown": 0,
                "pending_window_status": "none",
            },
            "quiz_s04": {
                "source_status": "complete",
                "ambiguous": 0,
                "published": 18,
                "pending": 6,
                "unknown": 0,
                "pending_window_status": "open",
            },
        },
        "external_channels": {},
    }
    view = backlog.build_lifecycle_view(backlog.ROOT, plan, today=date(2026, 12, 12))
    drains = {row["queue_id"]: row for row in view["drain_lanes"]}
    assert drains["lordchrist-quote-v6"] == {
        "queue_id": "lordchrist-quote-v6",
        "report_key": "quote_v6",
        "pending": 0,
        "state": "never_again",
    }
    assert drains["lordchrist-quiz-s04"]["state"] == "not_yet"
    assert drains["lordchrist-quiz-s04"]["pending"] == 6
    assert view["never_again_count"] >= 1
    assert view["near_drain_count"] >= 1
    text = "\n".join(view["lines"])
    assert "never again" in text
    assert "not yet" in text
    assert "pending=6" in text


def test_lifecycle_never_reports_never_again_with_unresolved_effects() -> None:
    plan = {
        "counts": {
            "published": 24,
            "overdue": 0,
            "upcoming": 0,
            "undated": 0,
            "ledger_only": 0,
            "needs_reconciliation": 0,
        },
        "calendar_owned": [],
        "calendar_expired_counts": {"approval_missing_or_held": 0},
        "channel_lanes": {
            "quote_v6": {
                "source_status": "complete",
                "ambiguous": 0,
                "published": 24,
                "pending": 0,
                "unknown": 1,
                "pending_window_status": "none",
            }
        },
        "external_channels": {},
    }
    view = backlog.build_lifecycle_view(backlog.ROOT, plan, today=date(2026, 12, 12))
    quote = next(row for row in view["queues"] if row["queue_id"] == "lordchrist-quote-v6")
    assert quote["consistency"] == "blocked"
    assert quote["unknown"] == 1
    assert any("unresolved provider effect" in reason for reason in quote["reasons"])
    assert all(row["queue_id"] != "lordchrist-quote-v6" for row in view["drain_lanes"])


def _bound_ledger(
    entries,
    *,
    project="lord-god-strength",
    channel="@lordchrist",
    schema="video-channel-manager.telegram-generic-publication-ledger",
    version=1,
):
    return {
        "schema_name": schema,
        "schema_version": version,
        "project_key": project,
        "channel_username": channel,
        "entries": {pid: {"publication_id": pid, **row} for pid, row in entries.items()},
    }


def test_quote_v6_lane_requires_exact_ledger_coverage_and_payload_binding(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    from scripts import lordchrist_quote_v6_publisher as publisher

    digest = "sha256:" + "1" * 64
    posts = [
        SimpleNamespace(publication_id="lordchrist-test-card-a", payload_sha256="sha256:" + "a" * 64),
        SimpleNamespace(publication_id="lordchrist-test-card-b", payload_sha256="sha256:" + "b" * 64),
    ]
    queue = SimpleNamespace(digest=digest, posts=posts)
    monkeypatch.setattr(publisher, "release_and_queue", lambda _root: queue)
    monkeypatch.setattr(publisher, "active_release_and_queue", lambda _root: queue)
    valid = {
        "schema_name": "video-channel-manager.telegram-publication-ledger",
        "schema_version": 3,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "queue_digest": digest,
        "entries": {
            post.publication_id: {
                "publication_id": post.publication_id,
                "payload_sha256": post.payload_sha256,
                "state": "pending",
                "provider_effect": "impossible",
            }
            for post in posts
        },
    }
    backlog._validate_quote_v6_ledger(tmp_path, valid)

    missing_row = json.loads(json.dumps(valid))
    missing_row["entries"].pop(posts[1].publication_id)
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", lambda *_args: missing_row)
    assert backlog._lane_summary(
        tmp_path,
        "state",
        backlog.QUOTE_V6_LEDGER_PATH,
        project="lord-god-strength",
        channel="@lordchrist",
        schema="video-channel-manager.telegram-publication-ledger",
        version=3,
    ) == {"source_status": "invalid_ledger_binding"}

    foreign_payload = json.loads(json.dumps(valid))
    foreign_payload["entries"][posts[0].publication_id]["payload_sha256"] = "sha256:" + "f" * 64
    with pytest.raises(ValueError, match="payload binding"):
        backlog._validate_quote_v6_ledger(tmp_path, foreign_payload)

    stale_digest = json.loads(json.dumps(valid))
    stale_digest["queue_digest"] = "sha256:" + "2" * 64
    monkeypatch.setattr(
        publisher, "active_release_and_queue", lambda _root: SimpleNamespace(digest=digest, posts=posts)
    )
    with pytest.raises(ValueError, match="not a recognized immutable queue"):
        backlog._validate_quote_v6_ledger(tmp_path, stale_digest)


def test_summarize_channel_lanes_counts_published_pending_blocked_and_ambiguous(monkeypatch, tmp_path: Path):
    docs = {
        backlog.QUOTE_V6_LEDGER_PATH: _bound_ledger(
            {
                "a": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 1,
                    "message_url": "https://t.me/lordchrist/1",
                    "published_at_utc": "2026-11-30T19:50:11Z",
                },
                "b": {"state": "pending", "provider_effect": "impossible"},
                "c": {"state": "skipped_blocked", "provider_effect": "impossible"},
                "d": {"state": "unknown", "provider_effect": "may_exist"},
                "e-skipped": {"state": "skipped", "provider_effect": "impossible"},
                "false_receipt": {"state": "published", "provider_effect": "verified"},
                "wrong_channel": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 2,
                    "message_url": "https://t.me/other/2",
                    "published_at_utc": "2026-11-30T19:50:11Z",
                },
                "false_pending": {"state": "pending", "provider_effect": "impossible", "message_id": 8},
            },
            schema="video-channel-manager.telegram-publication-ledger",
            version=3,
        ),
        backlog.SHORTS_V1_LEDGER_PATH: _bound_ledger({"s1": {"state": "pending", "provider_effect": "impossible"}}),
        backlog.RESEARCH_V2_LEDGER_PATH: _bound_ledger(
            {
                "lordchrist-research-three-preachers-numbers": {"state": "unknown", "provider_effect": "may_exist"},
                "next": {"state": "pending", "provider_effect": "impossible"},
            }
        ),
        backlog.RESEARCH_V2_RETIREMENT_PATH: {
            "schema_name": "video-channel-manager.lordchrist-research-retirement",
            "disposition": "retired_no_replay",
            "publication_id": "lordchrist-research-three-preachers-numbers",
        },
    }
    docs[backlog.QUOTE_V6_LEDGER_PATH]["entries"]["corrupt"] = None

    def read(_root, _ref, path):
        if path == backlog.QUIZ_S04_LEDGER_PATH:
            raise ValueError("invalid JSON")
        return docs.get(path)

    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", read)
    monkeypatch.setattr(backlog, "_validate_quote_v6_ledger", lambda _root, _document: None)
    summary = backlog.summarize_channel_lanes(tmp_path, "state")
    assert len(summary) == 8
    q = summary["quote_v6"]
    assert (q["published"], q["pending"], q["skipped"], q["blocked"], q["ambiguous"]) == (1, 1, 1, 1, 5)
    assert q["entry_count"] == 9
    assert q["unknown"] == 1
    assert "skipped=1" in backlog._render_lane("quote_v6", q)
    assert set(q["diagnostics"]) == {"d", "false_receipt", "wrong_channel", "false_pending", "corrupt"}
    assert q["source_status"] == "invalid_entries"
    assert q["latest_published_on_moscow"] == "2026-11-30"
    assert summary["quiz_s03"] == {"source_status": "unavailable"}
    assert summary["quiz_s04"] == {"source_status": "invalid_json"}
    assert summary["shorts_v1"]["pending"] == 1
    assert summary["research_v2"]["retirement_source_status"] == "invalid_schema_or_binding"
    assert summary["research_v2"]["ambiguous"] == 1
    assert summary["research_v2"]["pending"] == 1
    assert "counts=unknown" in backlog._render_lane("quiz_s03", summary["quiz_s03"])


def test_unclassified_state_effect_pair_invalidates_complete_inventory() -> None:
    summary = backlog._summarize_entries_dict(
        {
            "lordchrist-test-pending": {
                "publication_id": "lordchrist-test-pending",
                "state": "pending",
                "provider_effect": "not_dispatched",
            }
        },
        channel="@lordchrist",
    )
    assert summary["ambiguous"] == 1
    assert summary["source_status"] == "invalid_entries"
    assert summary["diagnostics"] == {"lordchrist-test-pending": "unrecognized_state_effect_pair"}


def test_summarize_external_channels_reads_milovi_and_svodka_readonly(monkeypatch, tmp_path: Path):
    docs = {
        ("milovi-ref", backlog.MILOVI_FEED_INDEX_PATH): _bound_ledger(
            {
                "m1": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 30,
                    "message_url": "https://t.me/MiloviCake/30",
                    "updated_at_utc": "2026-11-24T12:00:00Z",
                },
                "m2": {"state": "pending", "provider_effect": "impossible"},
            },
            project="milovi-cake",
            channel="@MiloviCake",
            schema="video-channel-manager.milovi-telegram-feed-index",
        ),
        ("svodka-ref", backlog.SVODKA_PILOT_LEDGER_PATH): _bound_ledger(
            {
                "sv1": {"state": "skipped", "provider_effect": "impossible"},
            },
            project="svodka",
            channel="@deep_info_life",
        ),
        ("svodka-ref", backlog.SVODKA_RICH_SUCCESSOR_V4_LEDGER_PATH): _bound_ledger(
            {
                "sv4": {
                    "state": "published",
                    "provider_effect": "verified",
                    "message_id": 29,
                    "message_url": "https://t.me/deep_info_life/29",
                    "scheduled_at": "2026-08-18T21:10:00+03:00",
                },
            },
            project="svodka",
            channel="@deep_info_life",
            schema="video-channel-manager.svodka-rich-production-ledger",
        ),
    }
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", lambda _root, ref, path: docs.get((ref, path)))
    ext = backlog.summarize_external_channels(tmp_path, milovi_ref="milovi-ref", svodka_ref="svodka-ref")
    assert ext is not None
    assert ext["milovi_cake"]["feed_index"]["ambiguous"] == 2  # no paired ledger or runtime
    assert ext["milovi_cake"]["feed_index"]["entry_count"] == 2
    assert ext["svodka"]["lanes"]["pilot"]["skipped"] == 1
    assert ext["svodka"]["lanes"]["pilot"]["blocked"] == 0
    assert ext["svodka"]["lanes"]["rich_v4"]["published"] == 1
    assert ext["svodka"]["lanes"]["rich_v4"]["latest_published_on_moscow"] is None
    assert ext["svodka"]["lanes"]["rich_v3"] == {"source_status": "unavailable"}
    plan = _plan(tmp_path, external_channels=ext)
    rendered = backlog.render(plan)
    assert "@MiloviCake (feed_index): published=0, pending=0" in rendered
    assert "@deep_info_life (rich_v4): published=1, pending=0" in rendered
    assert "@deep_info_life (rich_v3): source_status=unavailable; counts=unknown" in rendered


def test_duplicate_json_keys_and_invalid_bound_ledger_are_not_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(backlog.subprocess, "check_output", lambda *a, **k: b'{"entries":{"x":{},"x":null}}')
    with pytest.raises(ValueError, match="invalid ledger JSON"):
        backlog._read_optional_json_from_ref(tmp_path, "state", backlog.QUOTE_V6_LEDGER_PATH)
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", lambda *a: {"entries": {}})
    assert backlog.summarize_channel_lanes(tmp_path, "state")["quote_v6"] == {
        "source_status": "invalid_schema_or_binding",
    }


def test_calendar_expired_is_separate_from_general_overdue_and_hold(tmp_path):
    plan = _plan(tmp_path)
    assert plan["calendar_expired_counts"] == {
        "total": 1,
        "approval_present": 0,
        "approval_missing": 1,
        "editorial_hold": 0,
        "approval_missing_or_held": 1,
    }
    assert (
        "calendar_expired=1 (approval_present=0, approval_missing=1); editorial_hold=0 (independent)"
        in backlog.render(plan).splitlines()[0]
    )


def test_calendar_expired_breakdown_separates_missing_approval_from_editorial_hold(tmp_path):
    plan = _plan(tmp_path, holds=frozenset({"b-held", "e-calendar-old"} | set(backlog.EDITORIAL_HOLDS)))
    assert plan["calendar_expired_counts"] == {
        "total": 1,
        "approval_present": 0,
        "approval_missing": 1,
        "editorial_hold": 1,
        "approval_missing_or_held": 1,
    }
    counts = plan["calendar_expired_counts"]
    assert counts["approval_present"] + counts["approval_missing"] == counts["total"]
    assert (
        "calendar_expired=1 (approval_present=0, approval_missing=1); editorial_hold=1 (independent)"
        in backlog.render(plan)
    )


@pytest.mark.parametrize("approved", [False, True])
@pytest.mark.parametrize("held", [False, True])
def test_calendar_expired_approval_hold_axes_cover_all_combinations(tmp_path: Path, approved: bool, held: bool) -> None:
    _, _, manifest_path = _fixture(tmp_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    binding = next(item for item in manifest["items"] if item["publication_id"] == "e-calendar-old")
    if approved:
        # Synthetic reporting fixture only; this is not a production release approval.
        binding["release_approval"] = {"fixture_only": True}
    _write(manifest_path, manifest)

    plan = _plan_files(tmp_path, holds=frozenset({"e-calendar-old"} if held else ()))
    counts = plan["calendar_expired_counts"]
    assert counts == {
        "total": 1,
        "approval_present": int(approved),
        "approval_missing": int(not approved),
        "editorial_hold": int(held),
        "approval_missing_or_held": int(not approved or held),
    }
    assert counts["approval_present"] + counts["approval_missing"] == counts["total"]
    record = _record(plan, "calendar_owned", "e-calendar-old")
    assert record["calendar_release_approval_present"] is approved
    assert record["held"] is held
    assert plan["read_only"] is True
    assert (
        f"calendar_expired=1 (approval_present={int(approved)}, approval_missing={int(not approved)}); "
        f"editorial_hold={int(held)} (independent); approval_missing_or_held={int(not approved or held)}"
        in backlog.render(plan).splitlines()[0]
    )


@pytest.mark.parametrize(
    ("state", "effect"),
    [([], "verified"), ({}, "verified"), ("failed", []), ("failed", {}), (None, "verified")],
)
def test_malformed_receipt_state_or_effect_does_not_hide_other_entries(state, effect):
    entries = {
        "corrupt": {"publication_id": "corrupt", "state": state, "provider_effect": effect},
        "valid": {"publication_id": "valid", "state": "pending", "provider_effect": "impossible"},
    }
    summary = backlog._summarize_entries_dict(entries, channel="@lordchrist")
    assert summary["entry_count"] == 2
    assert summary["pending"] == 1
    assert summary["ambiguous"] == 1
    assert summary["source_status"] == "invalid_entries"
    assert summary["diagnostics"] == {"corrupt": "invalid_receipt_state_or_effect"}


@pytest.mark.parametrize("use_ref", [False, True])
def test_primary_ledger_rejects_duplicate_publication_keys(monkeypatch, tmp_path, use_ref):
    raw = (
        '{"schema_name":"video-channel-manager.lordchrist-telegraph-ledger",'
        '"schema_version":1,"project_key":"lord-god-strength",'
        '"entries":{"x":{"state":"published","provider_effect":"verified"},'
        '"x":{"state":"pending","provider_effect":"impossible"}}}'
    )
    path = tmp_path / "ledger.json"
    path.write_text(raw, encoding="utf-8")
    monkeypatch.setattr(backlog.subprocess, "check_output", lambda *a, **k: raw.encode("utf-8"))
    if use_ref:
        with pytest.raises(SystemExit, match="duplicate JSON key: x"):
            backlog.load_ledger_from_ref(tmp_path, "state", path)
    else:
        with pytest.raises(SystemExit, match="duplicate JSON key: x"):
            backlog.load_ledger(path)


@pytest.mark.parametrize("version", [True, 1.0, "1"])
def test_primary_ledger_rejects_non_integer_schema_version(tmp_path, version):
    path = tmp_path / "ledger.json"
    path.write_text(
        json.dumps(
            {
                "schema_name": "video-channel-manager.lordchrist-telegraph-ledger",
                "schema_version": version,
                "project_key": "lord-god-strength",
                "entries": {},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SystemExit, match="invalid or unbound"):
        backlog.load_ledger(path)


@pytest.mark.parametrize("stamp", ["9999-12-31T23:59:59-12:00", "0001-01-01T00:00:00+14:00"])
def test_unrepresentable_moscow_timestamp_is_ambiguous_without_losing_other_entries(stamp):
    entries = {
        "corrupt": {
            "publication_id": "corrupt",
            "state": "published",
            "provider_effect": "verified",
            "message_id": 1,
            "message_url": "https://t.me/lordchrist/1",
            "published_at_utc": stamp,
        },
        "valid": {"publication_id": "valid", "state": "pending", "provider_effect": "impossible"},
    }
    summary = backlog._summarize_entries_dict(entries, channel="@lordchrist")
    assert summary["entry_count"] == 2
    assert summary["pending"] == 1
    assert summary["ambiguous"] == 1
    assert summary["diagnostics"] == {"corrupt": "invalid_published_receipt"}


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("intent_id", "intent-1"),
        ("intent_created_at_utc", "2026-12-11T12:00:00Z"),
        ("dispatch_mode", "scheduled"),
        ("workflow_run_id", "123"),
        ("workflow_run_attempt", 1),
        ("github_sha", "a" * 40),
        ("github_workflow_sha", "b" * 40),
        ("attempted_at_utc", "2026-12-11T12:00:00Z"),
        ("published_at_utc", "2026-12-11T12:00:00Z"),
        ("actual_chat_id", -1001295216957),
        ("actual_chat_username", "@lordchrist"),
        ("bot_id", 123),
        ("bot_username", "fixture_bot"),
        ("last_error", "previous provider timeout"),
        ("intent_id", ""),
        ("workflow_run_attempt", 0),
    ],
)
def test_pending_with_attempt_evidence_is_ambiguous(field, value):
    pending = {"state": "pending", "provider_effect": "impossible"}
    entries = {
        "suspect": {"publication_id": "suspect", **pending, field: value},
        "clean": {"publication_id": "clean", **pending, field: None},
        "scheduled": {
            "publication_id": "scheduled",
            **pending,
            "scheduled_at": "2026-12-13T10:00:00Z",
            "provider_payload_sha256": "sha256:" + "a" * 64,
        },
    }
    summary = backlog._summarize_entries_dict(entries, channel="@lordchrist")
    assert summary["entry_count"] == 3
    assert summary["pending"] == 2
    assert summary["ambiguous"] == 1
    assert summary["source_status"] == "invalid_entries"
    assert summary["diagnostics"] == {"suspect": "pending_receipt_has_attempt_evidence"}


def test_pending_window_status_distinguishes_expired_future_mixed_and_undated() -> None:
    def summary(*scheduled: str | None) -> dict:
        entries = {
            f"p{index}": {
                "publication_id": f"p{index}",
                "state": "pending",
                "provider_effect": "impossible",
                "scheduled_at": stamp,
            }
            for index, stamp in enumerate(scheduled)
        }
        return backlog._summarize_entries_dict(entries, channel="@lordchrist")

    today = date(2026, 12, 12)
    expired = summary("2026-08-12T19:30:00+03:00", "2026-08-17T19:30:00+03:00")
    future = summary("2026-12-13T13:15:00+03:00", "2026-12-15T13:15:00+03:00")
    mixed = summary("2026-12-11T13:15:00+03:00", "2026-12-15T13:15:00+03:00")
    undated = summary("2026-08-12T19:30:00+03:00", None)

    assert backlog._pending_window_status(expired, today) == "expired"
    assert backlog._pending_window_status(future, today) == "future"
    assert backlog._pending_window_status(mixed, today) == "mixed"
    assert backlog._pending_window_status(undated, today) == "undated"
    assert expired["pending_schedule"] == {
        "dated": 2,
        "undated": 0,
        "earliest": "2026-08-12",
        "latest": "2026-08-17",
    }


def test_successor_depth_v3_lifecycle_exposes_disabled_publisher_and_stale_authority(
    monkeypatch, tmp_path: Path
) -> None:
    workflow = """name: test
jobs:
  publish-next:
    if: >-
      false &&
      github.ref == 'refs/heads/main'
    runs-on: ubuntu-latest
  historical-rich:
    if: true
    runs-on: ubuntu-latest
"""
    activation = {
        "release_id": "lordchrist-successor-depth-v3",
        "provider_writes_authorized": True,
    }

    def read_text(_root, ref, path):
        assert ref == "HEAD"
        return workflow if path == backlog.LORDCHRIST_TELEGRAM_POSTER_WORKFLOW_PATH else None

    def read_json(_root, ref, path):
        assert ref == "HEAD"
        return activation if path == backlog.SUCCESSOR_DEPTH_V3_ACTIVATION_PATH else None

    monkeypatch.setattr(backlog, "_read_optional_text_from_ref", read_text)
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", read_json)

    lifecycle = backlog._successor_depth_v3_lifecycle(tmp_path)
    assert lifecycle == {
        "execution_status": "retired",
        "execution_source_status": "complete",
        "activation_status": "authorized",
        "authority_consistency": "mismatch",
    }

    rendered = backlog._render_lane(
        "successor_depth_v3",
        {
            "published": 0,
            "pending": 30,
            "blocked": 0,
            "ambiguous": 0,
            **lifecycle,
        },
    )
    assert "lifecycle=execution=retired;activation=authorized;authority_consistency=mismatch" in rendered


@pytest.mark.parametrize(
    ("condition", "registry_state", "execution", "activation_status", "consistency"),
    [
        ("false && github.ref == 'refs/heads/main'", "valid", "retired", "historical_authorization", "consistent"),
        ("false || true", "valid", "enabled", "historical_authorization", "mismatch"),
        ("false && true\n      || true", "valid", "enabled", "historical_authorization", "mismatch"),
        (">-\n      false && true\n      || true", "valid", "enabled", "historical_authorization", "mismatch"),
        (None, "valid", "enabled", "historical_authorization", "mismatch"),
        ("true", "valid", "enabled", "historical_authorization", "mismatch"),
        ("false && true\n     || true", "valid", "enabled", "historical_authorization", "mismatch"),
        ("false", "boolean_version", "retired", "authorized", "mismatch"),
        ("false", "duplicate", "retired", "authorized", "mismatch"),
        ("false", "invalid", "retired", "authorized", "mismatch"),
        ("false", "missing", "retired", "authorized", "mismatch"),
    ],
)
def test_successor_depth_retirement_registry_preserves_history_without_current_authority(
    monkeypatch,
    tmp_path: Path,
    condition: str | None,
    registry_state: str,
    execution: str,
    activation_status: str,
    consistency: str,
) -> None:
    gate = f"    if: {condition}\n" if condition is not None else ""
    workflow = f"jobs:\n  publish-next:\n{gate}    runs-on: ubuntu-latest\n"
    entry = {
        "id": "lordchrist-successor-depth-v2-v3",
        "status": "retired_non_executable",
        "execution_prohibited": True,
        "replacement": ".github/workflows/lordchrist-quote-v6-publisher.yml",
    }
    registry = {
        "schema_name": "video-manager.retirement-registry",
        "schema_version": 1,
        "execution_authority": False,
        "provider_writes_authorized": False,
        "retired_families": [entry, entry] if registry_state == "duplicate" else [entry],
    }
    activation = {"release_id": "lordchrist-successor-depth-v3", "provider_writes_authorized": True}
    if registry_state == "boolean_version":
        registry["schema_version"] = True
    if registry_state == "invalid":
        registry["provider_writes_authorized"] = True

    def read_json(_root, _ref, path):
        if path == backlog.SUCCESSOR_DEPTH_V3_ACTIVATION_PATH:
            return activation
        if path == backlog.RETIREMENT_REGISTRY_PATH:
            return None if registry_state == "missing" else registry
        return None

    monkeypatch.setattr(backlog, "_read_optional_text_from_ref", lambda *_args: workflow)
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", read_json)
    result = backlog._successor_depth_v3_lifecycle(tmp_path)
    assert result["execution_status"] == execution
    assert result["activation_status"] == activation_status
    assert result["authority_consistency"] == consistency
    assert activation["provider_writes_authorized"] is True


def test_backlog_render_does_not_equate_pending_with_send_authority(tmp_path):
    assert "Pending — состояние ledger, а не разрешённая к отправке очередь." in backlog.render(_plan(tmp_path))


def test_non_telegram_platform_lanes_report_real_or_missing_evidence() -> None:
    instagram = backlog.summarize_instagram_lanes(backlog.ROOT, today=date(2026, 12, 12))
    lane = instagram["legendary-poet-instagram-reels"]
    assert lane["source_status"] == "complete"
    assert lane["published"] == 2
    assert lane["pending"] == 54
    assert lane["blocked"] == 6
    assert lane["pending_window_status"] == "expired"
    assert lane["provider_writes_authorized"] is False

    vk = backlog.summarize_vk_lanes(backlog.ROOT)["lord-god-vk-postponed-wave"]
    assert vk["source_status"] == "queue_absent"
    youtube = backlog.summarize_youtube_lanes(backlog.ROOT)["lord-god-youtube-release"]
    assert youtube["source_status"] == "unavailable"
    assert "caller-supplied" in youtube["detail"]


def test_lifecycle_view_monitors_instagram_instead_of_calling_it_absent() -> None:
    plan = {
        "counts": {
            "published": 11,
            "overdue": 0,
            "upcoming": 0,
            "undated": 0,
            "calendar_owned": 0,
            "needs_reconciliation": 0,
            "ledger_only": 0,
        },
        "calendar_owned": [],
        "calendar_expired_counts": {
            "total": 0,
            "approval_present": 0,
            "approval_missing": 0,
            "editorial_hold": 0,
            "approval_missing_or_held": 0,
        },
        "channel_lanes": {},
        "external_channels": {},
    }
    view = backlog.build_lifecycle_view(backlog.ROOT, plan, today=date(2026, 12, 12))
    by_id = {queue["queue_id"]: queue for queue in view["queues"]}
    instagram = by_id["legendary-poet-instagram-reels"]
    assert instagram["consistency"] == "blocked"
    assert instagram["published"] == 2 and instagram["pending"] == 54
    assert by_id["lord-god-vk-postponed-wave"]["consistency"] == "blocked"
    assert "queue_absent" in by_id["lord-god-vk-postponed-wave"]["reasons"][0]
    assert by_id["lord-god-youtube-release"]["consistency"] == "blocked"
    assert instagram["consistency"] != "unmonitored"


@pytest.mark.parametrize(
    "field", ["error", "scheduled_slot", "reconciliation_note", "retry_history", "resolved_at_utc", "document_sha256"]
)
def test_pending_lane_residual_evidence_is_not_pristine(field):
    stats = backlog._summarize_entries_dict(
        {"x": {"publication_id": "x", "state": "pending", "provider_effect": "impossible", field: ""}},
        channel="@lordchrist",
    )
    assert stats["ambiguous"] == 1 and not stats["pending"]


def test_collision_and_claim_dates_across_ledger(tmp_path):
    _, path, _ = _fixture(tmp_path)
    data = json.loads(path.read_text())
    data["entries"]["c-done"]["telegram_claimed_at_utc"] = "2026-11-21T21:10:00Z"
    _write(path, data)
    plan = _plan_files(tmp_path, gap=1)
    assert plan["proposal"][0]["proposed_date"] == "2026-11-23"
    assert plan["calendar_at_risk"]["within_days"] == {"1": 0, "3": 1, "7": 1}
    assert "calendar_at_risk_7d=1 next=2026-11-24" in backlog.render(plan).splitlines()[0]
    data["entries"]["c-done"]["telegram_message_id"] = 1630
    _write(path, data)
    plan = _plan_files(tmp_path)
    assert not plan["proposal"] and any("message_identity_collision" in s for s in plan["proposal_suppressed_by"])


def test_partial_inventory_cannot_imply_free_days(tmp_path):
    plan = _plan(tmp_path, channel_lanes={})
    assert not plan["proposal"]
    assert "quote_v6:occupancy_unresolved" in plan["proposal_suppressed_by"]


@pytest.mark.parametrize("drift", [None, "release_digest", "release_id", "payload", "coverage"])
def test_runtime_binds_exact_ids_and_payloads_before_deriving_slots(monkeypatch, drift):
    from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
    from video_channel_manager.telegram_multichannel_state import initialize_ledger

    path = backlog.QUIZ_S04_LEDGER_PATH
    runtime = path.with_name("lordchrist-quiz-series-04-runtime.json")
    raw = json.loads((backlog.ROOT / runtime).read_text())
    doc = initialize_ledger(GenericReleaseQueue.model_validate(raw)).model_dump(mode="json")
    if drift == "coverage":
        doc["entries"].popitem()
    elif drift == "payload":
        next(iter(doc["entries"].values()))["provider_payload_sha256"] = "sha256:" + "a" * 64
    elif drift:
        doc[drift] = "unbound"
    monkeypatch.setattr(
        backlog, "_read_optional_json_from_ref", lambda root, ref, p: raw if p == runtime and ref == "HEAD" else None
    )
    stats = backlog._summarize_entries_dict(doc["entries"], channel="@lordchrist")
    backlog._bound_schedule(backlog.ROOT, path, doc, stats)
    if drift:
        assert stats["runtime_status"] == "unresolved" and "slots" not in stats
    else:
        assert stats["runtime_status"] == "bound"
        assert stats["slots"]["lordchrist-quiz-s04-faith-and-works"] == {
            "scheduled_at": "2026-12-13T13:00:00+03:00",
            "deadline": "2026-12-13T19:00:00+03:00",
        }


@pytest.mark.parametrize(
    ("middle", "expected"), [("10:00", "schedule_start_observed"), ("16:00", "no_schedule_start_observed")]
)
def test_run_observation_not_success_or_dispatch(tmp_path, middle, expected):
    quiz = {
        "expired_skips": ["q"],
        "slots": {"q": {"scheduled_at": "2026-12-11T13:00:00+03:00", "deadline": "2026-12-11T19:00:00+03:00"}},
    }
    runs = [
        {
            "id": i,
            "run_attempt": 1,
            "conclusion": "success",
            "event": "schedule",
            "path": ".github/workflows/lordchrist-quiz-series-04-poster.yml",
            "head_branch": "main",
            "run_started_at": f"2026-12-11T{stamp}:00Z",
        }
        for i, stamp in enumerate(["09:59", middle, "17:00"], 1)
    ]
    path = tmp_path / "runs.json"
    path.write_text(json.dumps([{"total_count": 3, "workflow_runs": runs}]))
    assert backlog._quiz_coverage(quiz, path) == {"q": expected}
    for total, attempt in [(4, 1), (3, 2)]:
        runs[0]["run_attempt"] = attempt
        path.write_text(json.dumps([{"total_count": total, "workflow_runs": runs}]))
        assert backlog._quiz_coverage(quiz, path) == {"q": "schedule_coverage_unknown"}


def test_svodka_overlaps_preserve_individual_receipts(monkeypatch, tmp_path):
    def ledger(entry):
        return _bound_ledger(
            {"same-id": entry},
            project="svodka",
            channel="@deep_info_life",
            schema="video-channel-manager.svodka-rich-production-ledger",
        )

    docs = {
        backlog.SVODKA_RICH_PRODUCTION_LEDGER_PATH: ledger({"state": "pending", "provider_effect": "impossible"}),
        backlog.SVODKA_RICH_SUCCESSOR_V4_LEDGER_PATH: ledger(
            {
                "state": "published",
                "provider_effect": "verified",
                "message_id": 29,
                "message_url": "https://t.me/deep_info_life/29",
            }
        ),
    }
    monkeypatch.setattr(backlog, "_read_optional_json_from_ref", lambda root, ref, p: docs.get(p))
    result = backlog.summarize_external_channels(tmp_path, svodka_ref="test")["svodka"]
    assert result["cross_release_review"]["same-id"] == {
        "pending_lanes": ["rich_v1"],
        "verified_messages": {"rich_v4": 29},
    }
    assert result["inventory_complete"] is False
    assert result["lanes"]["rich_v1"]["pending"] == 1


def test_duplicate_message_identity_with_different_publications_is_not_two_successes():
    entries = {
        pid: {
            "publication_id": pid,
            "state": "published",
            "provider_effect": "verified",
            "message_id": 42,
            "message_url": "https://t.me/lordchrist/42",
            "published_at_utc": "2026-12-11T11:45:00Z",
        }
        for pid in ("one", "two")
    }
    stats = backlog._summarize_entries_dict(entries, channel="@lordchrist")
    assert stats["ambiguous"] == 2 and not stats["published_messages"]


def test_adjacent_verified_days_and_pending_slots_block_proposals(tmp_path):
    lanes = {name: backlog._summarize_entries_dict({}, channel="@lordchrist") for name, *_ in backlog._CHANNEL_LANES}
    lanes["quiz_s04"].update(
        pending=1, pending_ids=["quiz"], slots={"quiz": {"scheduled_at": "2026-11-22T13:00:00+03:00"}}
    )
    lanes["quote_v6"].update(published_dates_moscow=["2026-11-23"], published_messages={"quote": 24})
    plan = _plan(tmp_path, gap=1, channel_lanes=lanes)
    assert plan["proposal"][0]["proposed_date"] == "2026-11-25"
    lanes["quote_v6"]["published_messages"]["quote"] = 1630
    assert not _plan_files(tmp_path, gap=1, channel_lanes=lanes)["proposal"]


def test_unknown_retirement_authority_never_releases_calendar_capacity(tmp_path):
    lanes = {name: backlog._summarize_entries_dict({}, channel="@lordchrist") for name, *_ in backlog._CHANNEL_LANES}
    lanes["successor_depth_v3"].update(execution_status="retired", authority_consistency="unknown")
    plan = _plan(tmp_path, gap=1, channel_lanes=lanes)
    assert "successor_depth_v3:occupancy_unresolved" in plan["proposal_suppressed_by"]
    assert not plan["proposal"]
    assert "Календарь не подтверждает запуск или отправку" in backlog.render(plan)


@pytest.fixture
def original_v3_receipts():
    calendar = backlog.load_report_calendar(backlog.ROOT / backlog.MANIFEST_PATH, backlog.ROOT)
    return {
        pid: dict(
            publication_id=pid,
            state="published",
            provider_effect="verified",
            telegram_provider_effect="verified",
            telegram_chat_id=backlog.LORDCHRIST_CHAT_ID,
            telegram_message_id=slot["deleted_telegram_message_id"],
            telegraph_url=slot["verified_telegraph_url"],
            article_sha256=slot["historical_source_article_sha256"],
            github_sha=slot["original_github_sha"],
            cover_sha256=slot["original_cover_sha256"],
            telegram_published_at_utc="2026-11-05T04:15:13Z",
        )
        for pid, slot in calendar.items()
        if slot.get("report_calendar_version") == 3
    }


def _review_plan(ledger, **kwargs):
    today = date(2026, 12, 13)
    return backlog.build_plan(
        queue_path=backlog.ROOT / backlog.QUEUE_PATH,
        ledger_path=backlog.ROOT / backlog.LEDGER_PATH,
        manifest_path=backlog.ROOT / backlog.MANIFEST_PATH,
        today=today,
        start=today,
        gap_days=2,
        ledger_entries=ledger,
        **kwargs,
    )


def test_expired_v3_review_only_partitions_snapshot_never_reschedules(original_v3_receipts):
    ledger = original_v3_receipts
    before = json.dumps(ledger)
    plan = _review_plan(ledger)
    assert plan["expired_v3_review"] == {
        "reconcile": [],
        "editorial_hold": ["lordchrist-telegraph-charnock-13"],
        "unclaimed_in_snapshot": [f"lordchrist-telegraph-charnock-{n:02}" for n in (11, 12, 6, 7)],
    }
    assert plan["read_only"] and not plan["proposal"]
    assert "v3_expired_review=5" in backlog.render(plan).splitlines()[0]
    assert json.dumps(ledger) == before
    assert _review_plan(ledger, holds=frozenset())["expired_v3_review"]["editorial_hold"] == [
        "lordchrist-telegraph-charnock-13"
    ]
    assert len(_review_plan({}, ledger_source="absent")["expired_v3_review"]["reconcile"]) == 5


@pytest.mark.parametrize(
    "field,value",
    [
        ("article_sha256", "sha256:" + "0" * 64),
        ("cover_sha256", "sha256:" + "0" * 64),
        ("github_sha", "0" * 40),
        ("telegraph_url", "https://example.invalid"),
        ("telegram_provider_effect", "may_exist"),
        ("telegram_provider_effect", None),
        ("telegram_chat_id", -1),
        ("telegram_intent_at_utc", "bad"),
        ("scheduled_reissue", None),
        ("scheduled_reissue", {"state": "verified", "provider_effect": "verified", "new_message_id": -1}),
    ],
)
def test_v3_review_does_not_treat_misbound_history_as_absence(original_v3_receipts, field, value):
    pid = "lordchrist-telegraph-charnock-06"
    original_v3_receipts[pid][field] = value
    review = _review_plan(original_v3_receipts)["expired_v3_review"]
    assert review["reconcile"] == [pid] and pid not in review["unclaimed_in_snapshot"]


def test_v3_review_reconciles_collisions_and_reviewed_projection_drift(original_v3_receipts, monkeypatch):
    from video_channel_manager import lordchrist_charnock_reschedule as calendar

    pid = "lordchrist-telegraph-charnock-06"
    ledger = original_v3_receipts
    ledger["orphan"] = {"telegram_message_id": ledger[pid]["telegram_message_id"]}
    assert _review_plan(ledger)["expired_v3_review"]["reconcile"] == [pid]
    del ledger["orphan"]
    original = calendar.read_v3_source

    def drift(root, slot):
        if slot["publication_id"] == pid:
            return original(root, {**slot, "source_sha256": "sha256:" + "0" * 64})
        return original(root, slot)

    monkeypatch.setattr(calendar, "read_v3_source", drift)
    plan = _review_plan(ledger)
    assert plan["expired_v3_review"]["reconcile"] == [pid]
    assert "v3_reviewed_source_unbound" in _record(plan, "calendar_owned", pid)["proposal_blockers"]
