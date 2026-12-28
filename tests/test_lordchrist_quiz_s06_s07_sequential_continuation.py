from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from video_channel_manager import lordchrist_quiz as q
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_state import (
    GenericLedgerEntry,
    GenericPublicationLedger,
    initialize_ledger,
    save_ledger,
)
from video_channel_manager.telegram_release_review import authorize_release_candidate
from video_channel_manager.telegram_target_binding import load_target_binding


def _pending_ledger(release: GenericReleaseQueue) -> GenericPublicationLedger:
    return GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries={
            item.publication_id: GenericLedgerEntry(
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
            )
            for item in release.items
        },
    )


def _published_ledger(release: GenericReleaseQueue, *, msg_base: int) -> GenericPublicationLedger:
    entries = {}
    for idx, item in enumerate(release.items):
        now = datetime(2026, 12, 22, 12, 5, tzinfo=UTC)
        entries[item.publication_id] = GenericLedgerEntry(
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id=f"protected-git-v1-{msg_base + idx:032d}",
            dispatch_mode="scheduled",
            workflow_run_id=str(9000 + msg_base + idx),
            workflow_run_attempt="1",
            github_sha="a" * 40,
            github_workflow_sha="b" * 40,
            attempted_at_utc=now,
            published_at_utc=now,
            message_id=msg_base + idx,
            message_url=f"https://t.me/{release.channel_username.removeprefix('@')}/{msg_base + idx}",
            actual_chat_id=release.chat_id,
            actual_chat_username=release.channel_username.removeprefix("@"),
            bot_id=release.bot_id,
            bot_username=release.bot_username,
        )
    return GenericPublicationLedger(
        schema_name="video-channel-manager.telegram-generic-publication-ledger",
        schema_version=1,
        release_digest=release.digest,
        release_id=release.release_id,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        entries=entries,
    )


def test_s06_s07_sequential_continuation_authorized_and_non_burst_dates(
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = q.check_sequential_continuation()
    assert report["sequential_non_burst_ok"] is True
    assert report["daily_verified_limit"] == 1
    assert q.main(["check-sequential-continuation"]) == 0
    assert '"sequential_non_burst_ok": true' in capsys.readouterr().out

    s05 = report["series"]["lordchrist-quiz-series-05"]
    s06 = report["series"]["lordchrist-quiz-series-06"]
    s07 = report["series"]["lordchrist-quiz-series-07"]

    # Active calendars under the 2026-12-22 owner regime: S05 v2 daily through
    # 2026-12-31, S06 daily through 2027-01-07 then 2-3 day gaps, S07 every 2
    # days to 2027-02-02.
    assert (s05["first_local_date"], s05["last_local_date"]) == ("2026-12-22", "2026-12-31")
    assert (s06["first_local_date"], s06["last_local_date"]) == ("2027-01-01", "2027-01-13")
    assert (s07["first_local_date"], s07["last_local_date"]) == ("2027-01-15", "2027-02-02")

    # Owner publish-first extension pinned to decision PR #1419 (owner
    # selection 2026-12-26): S06/S07 runtimes and signoffs exist and both
    # series validate as release-authorized with exact candidate digests.
    assert s05["release_authorized"] is True
    assert s06["candidate_digest"] == "sha256:8d9f6b3d99d2355a44848513221b5dc6fb43603ebfebfefeac087be81aa428af"
    assert s07["candidate_digest"] == "sha256:c7054345418821d2ed51ec3fb5f5808ca460e5981c68786937bd29616732129f"
    for summary in (s06, s07):
        assert summary["runtime_present"] is True
        assert summary["signoff_present"] is True
        assert summary["release_authorized"] is True

    for sid in ("lordchrist-quiz-series-06", "lordchrist-quiz-series-07"):
        assert q.validate_series(sid, require_release_authorized=True)["release_authorized"] is True


def test_s06_s07_history_gate_enforces_strict_sequential_activation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(q, "select_series04_runtime", lambda _: q.series_runtime_path("lordchrist-quiz-series-04"))
    for old_id in ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5)]:
        rel_path = q.runtime_path(old_id) if old_id.endswith("city-of-palms") else q.series_runtime_path(old_id)
        old_rel = q.load_quiz_release(rel_path)
        ledger = _published_ledger(old_rel, msg_base=1000)
        dest = tmp_path / f"{q.STATE_LEDGER_PREFIX}/{old_id}-ledger.json"
        dest.parent.mkdir(parents=True, exist_ok=True)
        save_ledger(dest, ledger)

    s05_rel = q.load_quiz_release(q.series_runtime_path("lordchrist-quiz-series-05"))
    s05_ledger_path = tmp_path / q.series_ledger_relative_path("lordchrist-quiz-series-05")
    save_ledger(s05_ledger_path, initialize_ledger(s05_rel))

    profile = load_channel_profile(q.PROFILE_PATH)
    binding = load_target_binding(q.BINDING_PATH, profile)
    s06_spec = q.load_quiz_series(q.series_spec_path("lordchrist-quiz-series-06"))
    s06_cand = q.build_series_candidate(profile, s06_spec, binding)
    s06_rel = authorize_release_candidate(
        s06_cand,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=s06_cand.candidate_digest(),
        reviewed_by="test-reviewer",
        reviewed_at=datetime(2027, 1, 9, 16, 0, tzinfo=UTC),
    )

    s07_spec = q.load_quiz_series(q.series_spec_path("lordchrist-quiz-series-07"))
    s07_cand = q.build_series_candidate(profile, s07_spec, binding)
    s07_rel = authorize_release_candidate(
        s07_cand,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=s07_cand.candidate_digest(),
        reviewed_by="test-reviewer",
        reviewed_at=datetime(2027, 1, 19, 16, 0, tzinfo=UTC),
    )

    # While S05 is still pending, S06 cannot register.
    with pytest.raises(ValueError, match="predecessor is not terminal"):
        q.check_future_quiz_history("lordchrist-quiz-series-06", s06_rel, tmp_path)

    # Once S05 closes, S06 passes history check — while S07 remains blocked until S06 closes.
    save_ledger(s05_ledger_path, _published_ledger(s05_rel, msg_base=2000))
    q.check_future_quiz_history("lordchrist-quiz-series-06", s06_rel, tmp_path)
    with pytest.raises(ValueError, match="unavailable: lordchrist-quiz-series-06"):
        q.check_future_quiz_history("lordchrist-quiz-series-07", s07_rel, tmp_path)

    # Unpinned/synthetic test release differs from the committed PR #1419 runtime
    # and remains blocked by EditorialExecutionHold.
    with pytest.raises(EditorialExecutionHold):
        initialize_ledger(s06_rel)

    # Even with S06 initialized as pending (post-HOLD), S07 is blocked until S06 finishes.
    s06_rel_path = tmp_path / "lordchrist-quiz-series-06-runtime.json"
    s06_rel_path.write_text(s06_rel.model_dump_json(indent=2) + "\n", encoding="utf-8")
    monkeypatch.setattr(
        q,
        "_select_future_series_runtime_path",
        lambda sid, _root: s06_rel_path if sid == "lordchrist-quiz-series-06" else q.series_runtime_path(sid),
    )
    s06_ledger_path = tmp_path / q.series_ledger_relative_path("lordchrist-quiz-series-06")
    save_ledger(s06_ledger_path, _pending_ledger(s06_rel))
    with pytest.raises(ValueError, match="predecessor is not terminal"):
        q.check_future_quiz_history("lordchrist-quiz-series-07", s07_rel, tmp_path)

    # Once S06 closes too, S07 passes history check sequentially without burst.
    save_ledger(s06_ledger_path, _published_ledger(s06_rel, msg_base=3000))
    q.check_future_quiz_history("lordchrist-quiz-series-07", s07_rel, tmp_path)


def test_s06_s07_committed_owner_publish_first_releases_require_explicit_context() -> None:
    from video_channel_manager.telegram_editorial_hold import (
        require_execution_not_held,
        require_quiz_target_not_held,
    )

    for sid in ("lordchrist-quiz-series-06", "lordchrist-quiz-series-07"):
        # Publish-first is a content decision, not a bare execution grant.
        res = q.validate_series(sid, require_release_authorized=True)
        assert res["release_authorized"] is True
        release = q.load_quiz_release(q.series_runtime_path(sid))
        with pytest.raises(EditorialExecutionHold):
            q.validate_series(sid, require_execution_authorized=True)
        with pytest.raises(EditorialExecutionHold):
            require_execution_not_held(release)
        with pytest.raises(EditorialExecutionHold):
            initialize_ledger(release)
        with pytest.raises(EditorialExecutionHold):
            require_quiz_target_not_held(
                channel_username=release.channel_username,
                chat_id=release.chat_id,
                poll_type="quiz",
                payload=release.items[0].payload,
            )
        tampered = release.model_copy(update={"release_id": f"{sid}-v99", "digest": "sha256:" + "0" * 64})
        with pytest.raises(EditorialExecutionHold):
            require_execution_not_held(tampered)
