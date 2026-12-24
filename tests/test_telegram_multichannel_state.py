from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from video_channel_manager.svodka_queue import load_svodka_draft
from video_channel_manager.svodka_release import authorize_svodka_release, build_svodka_release_candidate
from video_channel_manager.telegram_channel_profile import TelegramChannelProfile, load_channel_profile
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericPublicationLedger,
    initialize_ledger,
    mark_published,
    prepare_next,
    publication_window,
    save_ledger,
    skip_expired_pending,
    strict_next_item,
    verify_persisted_intent,
)
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt, GenericTargetProof
from video_channel_manager.telegram_target_binding import TelegramTargetBinding, load_target_binding

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka.json"
BINDING_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka-target-binding.json"
QUEUE_PATH = REPOSITORY_ROOT / "content/telegram/svodka/draft-14-posts-2026-08.json"
GITHUB_SHA = "1" * 40
WORKFLOW_SHA = "2" * 40


def _authorized_release() -> tuple[TelegramChannelProfile, TelegramTargetBinding, GenericReleaseQueue]:
    base_profile = load_channel_profile(PROFILE_PATH)
    profile = base_profile.model_copy(update={"provider_writes_authorized": True})
    binding = load_target_binding(BINDING_PATH, base_profile).model_copy(update={"profile_sha256": profile.digest})
    draft = load_svodka_draft(QUEUE_PATH, profile)
    candidate = build_svodka_release_candidate(
        profile,
        draft,
        release_id="svodka-pilot-2026-08-release",
        binding=binding,
    )
    release = authorize_svodka_release(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="test-reviewer",
        reviewed_at=datetime(2026, 8, 8, tzinfo=UTC),
    )
    return profile, binding, release


def _target(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    now: datetime,
    *,
    chat_id: int | None = None,
    bot_id: int | None = None,
    bot_username: str | None = None,
) -> GenericTargetProof:
    return GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=bot_id if bot_id is not None else binding.bot_id,
        bot_username=bot_username if bot_username is not None else binding.bot_username,
        chat_id=chat_id if chat_id is not None else binding.chat_id,
        chat_username=binding.chat_username,
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )


def _publish_first_manual_canary(
    profile: TelegramChannelProfile,
    binding: TelegramTargetBinding,
    release: GenericReleaseQueue,
    ledger: GenericPublicationLedger,
) -> None:
    manual_now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    manual_target = _target(profile, binding, manual_now)
    first_id = release.items[0].publication_id
    manual = prepare_next(
        profile,
        release,
        ledger,
        run_id="201",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="manual",
        target=manual_target,
        expected_publication_id=first_id,
        now=manual_now,
    )
    assert manual.envelope is not None
    receipt = GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key=profile.project_key,
        publication_id=first_id,
        provider_payload_sha256=manual.envelope.provider_payload_sha256,
        chat_id=manual_target.chat_id,
        chat_username=manual_target.chat_username,
        message_id=7101,
        message_url="https://t.me/deep_info_life/7101",
        verified_at_utc=manual_now,
    )
    entry = mark_published(ledger, manual.envelope, receipt)
    assert entry.state == "published"
    assert entry.provider_effect == "verified"
    assert entry.dispatch_mode == "manual"


def test_scheduled_dispatch_is_blocked_until_verified_manual_canary() -> None:
    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)
    now = datetime(2026, 8, 9, 17, 0, tzinfo=UTC)
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id="100",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, now),
        now=now,
    )
    assert prepared.envelope is None
    assert prepared.reason == "scheduled execution requires a verified manual canary"
    assert ledger.entries[release.items[0].publication_id].state == "pending"


def test_release_bound_state_rejects_wrong_numeric_channel_or_bot() -> None:
    profile, binding, release = _authorized_release()
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="release-bound Telegram target"):
        prepare_next(
            profile,
            release,
            initialize_ledger(release),
            run_id="103",
            run_attempt="1",
            github_sha=GITHUB_SHA,
            github_workflow_sha=WORKFLOW_SHA,
            mode="manual",
            target=_target(profile, binding, now, chat_id=-1009999999999),
            expected_publication_id=release.items[0].publication_id,
            now=now,
        )

    with pytest.raises(ValueError, match="release-bound Telegram target"):
        prepare_next(
            profile,
            release,
            initialize_ledger(release),
            run_id="104",
            run_attempt="1",
            github_sha=GITHUB_SHA,
            github_workflow_sha=WORKFLOW_SHA,
            mode="manual",
            target=_target(profile, binding, now, bot_id=binding.bot_id + 1),
            expected_publication_id=release.items[0].publication_id,
            now=now,
        )


def test_manual_canary_cannot_publish_before_or_after_exact_release_window() -> None:
    profile, binding, release = _authorized_release()
    first_id = release.items[0].publication_id
    window_start, window_end = publication_window(release, first_id)
    assert window_start == datetime(2026, 8, 9, 7, 30, tzinfo=UTC)
    assert window_end == datetime(2026, 8, 9, 16, 30, tzinfo=UTC)

    before = datetime(2026, 8, 9, 7, 0, tzinfo=UTC)
    too_early = prepare_next(
        profile,
        release,
        initialize_ledger(release),
        run_id="105",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="manual",
        target=_target(profile, binding, before),
        expected_publication_id=first_id,
        now=before,
    )
    assert too_early.envelope is None
    assert "does not open until" in too_early.reason

    expired = datetime(2026, 8, 9, 16, 30, tzinfo=UTC)
    too_late = prepare_next(
        profile,
        release,
        initialize_ledger(release),
        run_id="106",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="manual",
        target=_target(profile, binding, expired),
        expected_publication_id=first_id,
        now=expired,
    )
    assert too_late.envelope is None
    assert "publication window expired" in too_late.reason


def test_stale_pending_items_can_be_skipped_without_provider_effect() -> None:
    _, _, release = _authorized_release()
    ledger = initialize_ledger(release)
    now = datetime(2026, 8, 10, 8, 0, tzinfo=UTC)

    skipped = skip_expired_pending(release, ledger, now=now)

    assert skipped == (release.items[0].publication_id, release.items[1].publication_id)
    for publication_id in skipped:
        entry = ledger.entries[publication_id]
        assert entry.state == "skipped"
        assert entry.provider_effect == "impossible"
        assert entry.intent_id is None
        assert "publication window expired" in (entry.last_error or "")

    next_item, reason = strict_next_item(release, ledger)
    assert next_item is not None
    assert next_item.publication_id == release.items[2].publication_id
    assert reason == "next pending publication"


def test_manual_canary_unlocks_due_scheduled_item_without_blind_state_reset() -> None:
    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)

    manual_now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    manual_target = _target(profile, binding, manual_now)
    first_id = release.items[0].publication_id
    manual = prepare_next(
        profile,
        release,
        ledger,
        run_id="101",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="manual",
        target=manual_target,
        expected_publication_id=first_id,
        now=manual_now,
    )
    assert manual.envelope is not None
    assert manual.reason == "prepared"
    verify_persisted_intent(release, ledger, manual.envelope)

    receipt = GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key=profile.project_key,
        publication_id=first_id,
        provider_payload_sha256=manual.envelope.provider_payload_sha256,
        chat_id=manual_target.chat_id,
        chat_username=manual_target.chat_username,
        message_id=7001,
        message_url="https://t.me/deep_info_life/7001",
        verified_at_utc=manual_now,
    )
    entry = mark_published(ledger, manual.envelope, receipt)
    assert entry.state == "published"
    assert entry.provider_effect == "verified"
    assert entry.dispatch_mode == "manual"

    scheduled_now = datetime(2026, 8, 9, 17, 0, tzinfo=UTC)
    scheduled = prepare_next(
        profile,
        release,
        ledger,
        run_id="102",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, scheduled_now),
        now=scheduled_now,
    )
    assert scheduled.envelope is not None
    assert scheduled.item is not None
    assert scheduled.item.publication_id == release.items[1].publication_id
    assert scheduled.envelope.dispatch_mode == "scheduled"
    assert ledger.entries[scheduled.item.publication_id].state == "dispatching"
    assert ledger.entries[scheduled.item.publication_id].provider_effect == "may_exist"


def test_daily_verified_limit_counts_manual_canary_and_scheduled_publication() -> None:
    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)
    _publish_first_manual_canary(profile, binding, release, ledger)

    scheduled_now = datetime(2026, 8, 9, 17, 0, tzinfo=UTC)
    scheduled_target = _target(profile, binding, scheduled_now)
    scheduled = prepare_next(
        profile,
        release,
        ledger,
        run_id="202",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=scheduled_target,
        now=scheduled_now,
    )
    assert scheduled.envelope is not None
    second_id = release.items[1].publication_id
    receipt = GenericSendReceipt(
        schema_name="video-channel-manager.telegram-generic-send-receipt",
        schema_version=1,
        project_key=profile.project_key,
        publication_id=second_id,
        provider_payload_sha256=scheduled.envelope.provider_payload_sha256,
        chat_id=scheduled_target.chat_id,
        chat_username=scheduled_target.chat_username,
        message_id=7102,
        message_url="https://t.me/deep_info_life/7102",
        verified_at_utc=scheduled_now,
    )
    second_entry = mark_published(ledger, scheduled.envelope, receipt)
    assert second_entry.state == "published"
    assert second_entry.provider_effect == "verified"

    same_day_later = datetime(2026, 8, 9, 18, 0, tzinfo=UTC)
    blocked = prepare_next(
        profile,
        release,
        ledger,
        run_id="203",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, same_day_later),
        now=same_day_later,
    )
    assert blocked.envelope is None
    assert blocked.reason == "daily verified limit already used for 2026-08-09"
    assert ledger.entries[release.items[2].publication_id].state == "pending"


def test_catch_up_cannot_bypass_existing_dispatching_may_exist_intent() -> None:
    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)
    _publish_first_manual_canary(profile, binding, release, ledger)

    primary_now = datetime(2026, 8, 9, 17, 0, tzinfo=UTC)
    primary = prepare_next(
        profile,
        release,
        ledger,
        run_id="204",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, primary_now),
        now=primary_now,
    )
    assert primary.envelope is not None
    second_id = release.items[1].publication_id
    entry = ledger.entries[second_id]
    original_intent = entry.intent_id
    assert entry.state == "dispatching"
    assert entry.provider_effect == "may_exist"
    assert original_intent is not None

    catch_up_now = datetime(2026, 8, 9, 17, 47, tzinfo=UTC)
    catch_up = prepare_next(
        profile,
        release,
        ledger,
        run_id="205",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, catch_up_now),
        now=catch_up_now,
    )
    assert catch_up.envelope is None
    assert catch_up.reason == f"strict queue blocked by {second_id} in state dispatching"
    assert entry.intent_id == original_intent
    assert entry.state == "dispatching"
    assert entry.provider_effect == "may_exist"


def test_scheduled_workflow_rerun_attempt_is_forbidden_but_separate_catch_up_can_be_attempt_one() -> None:
    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)
    _publish_first_manual_canary(profile, binding, release, ledger)

    scheduled_now = datetime(2026, 8, 9, 17, 0, tzinfo=UTC)
    rerun = prepare_next(
        profile,
        release,
        ledger,
        run_id="206",
        run_attempt="2",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="scheduled",
        target=_target(profile, binding, scheduled_now),
        now=scheduled_now,
    )
    assert rerun.envelope is None
    assert rerun.reason == "scheduled workflow re-runs are forbidden"
    assert ledger.entries[release.items[1].publication_id].state == "pending"


def test_verified_message_cannot_satisfy_two_publications(tmp_path):
    from video_channel_manager.telegram_multichannel_state import load_ledger
    import json

    profile, binding, release = _authorized_release()
    ledger = initialize_ledger(release)
    _publish_first_manual_canary(profile, binding, release, ledger)
    raw = ledger.model_dump(mode="json")
    first, second = list(raw["entries"].values())[:2]
    second.update({k: v for k, v in first.items() if k not in {"publication_id", "provider_payload_sha256"}})
    second["intent_id"] = "b" * 32
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(raw))
    with pytest.raises(ValueError, match="duplicate Telegram message"):
        load_ledger(path, release)
    path.write_text(ledger.model_dump_json().replace('"state":"pending"', '"state":"unknown","state":"pending"', 1))
    with pytest.raises(ValueError, match="duplicate JSON key"):
        load_ledger(path, release)


def test_save_ledger_uses_unique_temp_files_under_concurrent_writes(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from video_channel_manager.telegram_multichannel_state import load_ledger

    _, _, release = _authorized_release()
    ledger = initialize_ledger(release)
    path = tmp_path / "ledger.json"

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: save_ledger(path, ledger), range(32)))

    assert load_ledger(path, release) == ledger
    assert list(tmp_path.glob("*.tmp")) == []


def test_save_ledger_retries_only_transient_windows_replace_denial(tmp_path, monkeypatch):
    import os

    if os.name != "nt":
        pytest.skip("Windows replacement sharing behavior only")

    import video_channel_manager.telegram_multichannel_state as state

    _, _, release = _authorized_release()
    ledger = initialize_ledger(release)
    path = tmp_path / "ledger.json"
    real_replace = state.os.replace
    attempts = 0

    def fail_twice_then_replace(source, destination):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            error = PermissionError("transient Windows replacement denial")
            error.winerror = 5
            raise error
        real_replace(source, destination)

    monkeypatch.setattr(state.os, "replace", fail_twice_then_replace)
    state.save_ledger(path, ledger)

    assert attempts == 3
    assert state.load_ledger(path, release) == ledger
    assert list(tmp_path.glob("*.tmp")) == []


def test_save_ledger_rejects_distinct_stale_snapshot_without_losing_committed_update(
    tmp_path,
):
    from video_channel_manager.telegram_multichannel_state import (
        load_ledger_snapshot,
        save_ledger,
    )

    profile, binding, release = _authorized_release()
    path = tmp_path / "ledger.json"
    save_ledger(path, initialize_ledger(release))

    first, revision_a = load_ledger_snapshot(path, release)
    stale, revision_b = load_ledger_snapshot(path, release)
    assert revision_a == revision_b

    _publish_first_manual_canary(profile, binding, release, first)
    stale_entry = stale.entries[release.items[1].publication_id]
    stale_entry.state = "skipped"
    stale_entry.provider_effect = "impossible"
    stale_entry.last_error = "synthetic competing writer transition"

    save_ledger(path, first, expected_revision=revision_a)
    committed, committed_revision = load_ledger_snapshot(path, release)
    assert committed.entries[release.items[0].publication_id].state == "published"

    with pytest.raises(ValueError, match="stale Telegram ledger snapshot"):
        save_ledger(path, stale, expected_revision=revision_b)

    after_rejection, after_revision = load_ledger_snapshot(path, release)
    assert after_revision == committed_revision
    assert after_rejection == committed
    assert after_rejection.entries[release.items[0].publication_id].state == "published"
    assert after_rejection.entries[release.items[1].publication_id].state == "pending"
    assert list(tmp_path.glob("*.tmp")) == []


def _competing_ledger_process_writer(
    release_path: str,
    ledger_path: str,
    publication_id: str,
    barrier: Any,
    results: Any,
) -> None:
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_multichannel_state import load_ledger_snapshot, save_ledger

    release = load_release(Path(release_path))
    ledger, revision = load_ledger_snapshot(Path(ledger_path), release)
    entry = ledger.entries[publication_id]
    entry.state = "skipped"
    entry.provider_effect = "impossible"
    entry.last_error = f"synthetic competing process transition: {publication_id}"
    barrier.wait(timeout=20)
    try:
        save_ledger(Path(ledger_path), ledger, expected_revision=revision)
    except ValueError as exc:
        results.put(("stale", str(exc)))
    else:
        results.put(("saved", publication_id))


def test_save_ledger_rejects_stale_competing_process_snapshot(tmp_path):
    from multiprocessing import get_context
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_multichannel_state import load_ledger_snapshot, save_ledger

    _, _, release = _authorized_release()
    release_path = tmp_path / "release.json"
    release_path.write_text(release.model_dump_json(indent=2), encoding="utf-8")
    ledger_path = tmp_path / "ledger.json"
    save_ledger(ledger_path, initialize_ledger(release))

    context = get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    publication_ids = [item.publication_id for item in release.items[:2]]
    processes = [
        context.Process(
            target=_competing_ledger_process_writer,
            args=(str(release_path), str(ledger_path), publication_id, barrier, results),
        )
        for publication_id in publication_ids
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
    for process in processes:
        if process.is_alive():
            process.terminate()
            process.join()
            pytest.fail("competing ledger writer process did not finish")
        assert process.exitcode == 0

    outcomes = [results.get(timeout=5) for _ in processes]
    assert sorted(status for status, _ in outcomes) == ["saved", "stale"]
    stale_errors = [detail for status, detail in outcomes if status == "stale"]
    assert len(stale_errors) == 1
    assert "stale Telegram ledger snapshot" in stale_errors[0]

    committed, _ = load_ledger_snapshot(ledger_path, load_release(release_path))
    skipped = [publication_id for publication_id, entry in committed.entries.items() if entry.state == "skipped"]
    assert len(skipped) == 1
    assert list(tmp_path.glob("*.tmp")) == []


def _competing_ledger_initializer(
    release_path: str,
    ledger_path: str,
    barrier: Any,
    results: Any,
) -> None:
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_multichannel_state import initialize_ledger, save_ledger

    release = load_release(Path(release_path))
    ledger = initialize_ledger(release)
    barrier.wait(timeout=20)
    try:
        save_ledger(Path(ledger_path), ledger, require_absent=True)
    except ValueError as exc:
        results.put(("rejected", str(exc)))
    else:
        results.put(("created", ledger.release_digest))


def test_create_only_ledger_initialization_is_serialized_across_processes(tmp_path):
    from multiprocessing import get_context
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_multichannel_state import load_ledger

    _, _, release = _authorized_release()
    release_path = tmp_path / "release.json"
    release_path.write_text(release.model_dump_json(indent=2), encoding="utf-8")
    ledger_path = tmp_path / "ledger.json"

    context = get_context("spawn")
    barrier = context.Barrier(2)
    results = context.Queue()
    processes = [
        context.Process(
            target=_competing_ledger_initializer,
            args=(str(release_path), str(ledger_path), barrier, results),
        )
        for _ in range(2)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
    for process in processes:
        if process.is_alive():
            process.terminate()
            process.join()
            pytest.fail("competing ledger initializer did not finish")
        assert process.exitcode == 0

    outcomes = [results.get(timeout=5) for _ in processes]
    assert sorted(status for status, _ in outcomes) == ["created", "rejected"]
    rejection = next(detail for status, detail in outcomes if status == "rejected")
    assert "refusing to overwrite existing Telegram ledger" in rejection

    committed = load_ledger(ledger_path, load_release(release_path))
    assert committed == initialize_ledger(release)
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.parametrize("existing_kind", ["file", "directory", "symlink", "dangling_symlink"])
def test_save_ledger_create_only_rejects_existing_path_kinds(tmp_path, existing_kind):
    _, _, release = _authorized_release()
    ledger = initialize_ledger(release)
    ledger_path = tmp_path / "ledger.json"
    target_path = tmp_path / "target.json"
    sentinel = b"existing-ledger-must-remain-untouched"

    if existing_kind == "file":
        ledger_path.write_bytes(sentinel)
    elif existing_kind == "directory":
        ledger_path.mkdir()
    elif existing_kind == "symlink":
        target_path.write_bytes(sentinel)
        try:
            ledger_path.symlink_to(target_path)
        except OSError as exc:
            pytest.skip(f"symlink creation is unavailable on this platform: {exc}")
    else:
        try:
            ledger_path.symlink_to(target_path)
        except OSError as exc:
            pytest.skip(f"symlink creation is unavailable on this platform: {exc}")

    with pytest.raises(ValueError, match="refusing to overwrite existing Telegram ledger"):
        save_ledger(ledger_path, ledger, require_absent=True)

    if existing_kind == "file":
        assert ledger_path.read_bytes() == sentinel
    elif existing_kind == "directory":
        assert ledger_path.is_dir()
        assert list(ledger_path.iterdir()) == []
    elif existing_kind == "symlink":
        assert ledger_path.is_symlink()
        assert target_path.read_bytes() == sentinel
    else:
        assert ledger_path.is_symlink()
        assert not target_path.exists()
        assert ledger_path.resolve() == target_path
    assert list(tmp_path.glob(".ledger.json.*.tmp")) == []
