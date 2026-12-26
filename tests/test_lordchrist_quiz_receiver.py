from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from tests.test_lordchrist_quiz_cloud_route import future_data as future_data
from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager import lordchrist_quiz_receiver as receiver
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager import telegram_multichannel_state as state
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_editorial_hold import EditorialExecutionHold
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue
from video_channel_manager.telegram_multichannel_transport import GenericSendReceipt, GenericTargetProof


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(root), *args], check=True, capture_output=True, text=True, timeout=15
    ).stdout.strip()


@pytest.mark.parametrize("effect", ["verified", "unknown", "crash-verified", "crash-unknown"])
@pytest.mark.parametrize("dispatch_mode", ["manual", "scheduled"])
def test_receiver_protected_git_mock_no_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    effect: str,
    dispatch_mode: str,
) -> None:
    activation, raw_release, raw_ledger = future_data
    release = GenericReleaseQueue.model_validate(raw_release)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    now = datetime(2026, 12, 23 if dispatch_mode == "manual" else 25, 10, 5, tzinfo=UTC)
    remote = tmp_path / "origin.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init")
    _git(source, "config", "user.name", "Test")
    _git(source, "config", "user.email", "test@example.invalid")
    _git(source, "checkout", "-b", "main")
    qdir = source / "content/telegram/lordchrist/quiz"
    qdir.mkdir(parents=True)
    (qdir / "active-series.json").write_text(json.dumps(activation))
    for name in (
        f"{activation['series_id']}.json",
        f"{activation['series_id']}-runtime.json",
        f"{activation['series_id']}-editorial-signoff.json",
        "profile.json",
        "binding.json",
    ):
        (qdir / name).write_text("{}\n")
    archived = qdir / "archived-old-queues"
    archived.mkdir()
    (archived / "lordchrist-quiz-book-without-gods-name.json").write_text("{}\n")
    _git(source, "add", ".")
    _git(source, "commit", "-m", "main")
    _git(source, "remote", "add", "origin", str(remote))
    _git(source, "push", "origin", "main")
    sha = _git(source, "rev-parse", "HEAD")
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init")
    _git(seed, "config", "user.name", "Test")
    _git(seed, "config", "user.email", "test@example.invalid")
    _git(seed, "checkout", "-b", "state/lordchrist-telegram")
    for old in ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5)]:
        path = seed / quiz.series_ledger_relative_path(old)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    ledger_rel = quiz.series_ledger_relative_path(activation["series_id"])
    (seed / ledger_rel).write_text(json.dumps(raw_ledger))
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "state")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "origin", "state/lordchrist-telegram")
    root = tmp_path / "state"
    _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(root))
    monkeypatch.chdir(source)
    monkeypatch.setattr(quiz, "QUIZ_DIR", qdir)
    monkeypatch.setattr(quiz, "ARCHIVED_QUIZ_DIR", archived)
    monkeypatch.setattr(quiz, "PROFILE_PATH", qdir / "profile.json")
    monkeypatch.setattr(quiz, "BINDING_PATH", qdir / "binding.json")
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, release))
    reviews: list[str] = []
    monkeypatch.setattr(quiz, "validate_series", lambda *a, **kw: reviews.append("review"))
    monkeypatch.setattr(quiz, "check_future_quiz_history", lambda *a: None)
    monkeypatch.setattr(receiver, "_require_state_origin", lambda _: None)
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)
    monkeypatch.setattr(receiver, "_now", lambda: now)
    monkeypatch.setattr(receiver, "load_channel_profile", lambda _: profile)
    assert release.bot_id is not None and release.chat_id is not None and release.bot_username is not None
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=release.bot_id,
        bot_username=release.bot_username,
        chat_id=release.chat_id,
        chat_username="lordchrist",
        chat_title="Fixture",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    monkeypatch.setattr(receiver, "_preflight_release_target", lambda *a: target)
    if dispatch_mode == "scheduled":
        first = release.items[0]
        canary_at = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
        ledger = state.load_ledger(root / ledger_rel, release)
        ledger.entries[first.publication_id] = state.GenericLedgerEntry(
            publication_id=first.publication_id,
            provider_payload_sha256=first.payload.provider_payload_sha256,
            state="published",
            provider_effect="verified",
            intent_id="manual-canary-fixture-0001",
            dispatch_mode="manual",
            workflow_run_id="776",
            workflow_run_attempt="1",
            github_sha=sha,
            github_workflow_sha=sha,
            attempted_at_utc=canary_at,
            published_at_utc=canary_at,
            message_id=998,
            message_url="https://t.me/lordchrist/998",
            actual_chat_id=target.chat_id,
            actual_chat_username="lordchrist",
            bot_id=target.bot_id,
            bot_username=target.bot_username,
        )
        state.save_ledger(root / ledger_rel, ledger)
        _git(root, "config", "user.name", "Test")
        _git(root, "config", "user.email", "test@example.invalid")
        _git(root, "add", ledger_rel)
        _git(root, "commit", "-m", "fixture verified manual canary")
        _git(root, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
    item = release.items[0 if dispatch_mode == "manual" else 1]
    args = dict(
        series_id=activation["series_id"],
        publication_id=item.publication_id,
        release_digest=release.digest,
        source_main_sha=sha,
        confirm=f"PUBLISH-SLOT:@lordchrist:{activation['series_id']}:{item.publication_id}",
        state_checkout=root,
        run_id="777",
        run_attempt="1",
        workflow_sha=sha,
        outcome_path=tmp_path / "outcome.json",
        dispatch_mode=dispatch_mode,
    )
    with pytest.raises(EditorialExecutionHold):
        receiver.dispatch_future_quiz(**args)
    assert not (root / "content/telegram/lordchrist/quiz-series-dispatches/777-1").exists()
    # Synthetic authority and provider are substituted only in this offline test.
    monkeypatch.setattr(receiver, "require_execution_not_held", lambda _: None)
    monkeypatch.setattr(state, "require_execution_not_held", lambda _: None)
    monkeypatch.setattr(cli, "require_execution_not_held", lambda _: None)
    reviews.clear()
    calls: list[str] = []

    def fake_send(profile: Any, release: Any, ledger: Any, envelope: Any) -> GenericProviderOutcome:
        calls.append(effect)
        assert reviews == ["review"]  # no second editorial review after intent
        if effect.startswith("crash-"):
            raise RuntimeError("offline crash after possible send")
        receipt = None
        if effect == "verified":
            receipt = GenericSendReceipt(
                schema_name="video-channel-manager.telegram-generic-send-receipt",
                schema_version=1,
                project_key=profile.project_key,
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
                chat_id=target.chat_id,
                chat_username=target.chat_username,
                message_id=999,
                message_url="https://t.me/lordchrist/999",
                verified_at_utc=now,
            )
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="verified" if receipt else "may_exist",
            receipt=receipt,
            error=None if receipt else "offline ambiguous provider effect",
        )

    monkeypatch.setattr(cli, "_send_exact_payload", fake_send)
    if effect.startswith("crash-"):
        with pytest.raises(RuntimeError, match="offline crash"):
            receiver.dispatch_future_quiz(**args)
    else:
        outcome = receiver.dispatch_future_quiz(**args)
        assert outcome.provider_effect == ("verified" if effect == "verified" else "may_exist")
    fresh = tmp_path / "fresh"
    _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(fresh))
    entry = state.load_ledger(fresh / ledger_rel, release).entries[item.publication_id]
    assert (
        entry.state
        == {
            "verified": "published",
            "unknown": "unknown",
            "crash-verified": "dispatching",
            "crash-unknown": "dispatching",
        }[effect]
    )
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/claim.json").is_file()
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").is_file() == (
        not effect.startswith("crash-")
    )
    from video_channel_manager.lordchrist_quiz_future_recovery import verify_protected_future_claim
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

    dispatch_path = fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/dispatch.json"
    persisted = GenericDispatchEnvelope.model_validate_json(dispatch_path.read_text())
    assert persisted.dispatch_mode == dispatch_mode
    with pytest.raises(ValueError, match="exact series release"):
        verify_protected_future_claim(
            state_checkout=fresh,
            release=release.model_copy(update={"release_id": "lordchrist-quiz-series-05-v2"}),
            dispatch=persisted,
        )
    if effect.startswith("crash-"):
        initial, claim_commit = verify_protected_future_claim(state_checkout=fresh, release=release, dispatch=persisted)
        assert initial == claim_commit
        # An unrelated later state commit must not invalidate the historical
        # claim, but changing the claim itself must never be silently accepted.
        _git(fresh, "config", "user.name", "Test")
        _git(fresh, "config", "user.email", "test@example.invalid")
        (fresh / "other-lane.txt").write_text("unrelated state\n")
        _git(fresh, "add", "other-lane.txt")
        _git(fresh, "commit", "-m", "unrelated state")
        _git(fresh, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
        advanced, preserved = verify_protected_future_claim(state_checkout=fresh, release=release, dispatch=persisted)
        assert advanced != claim_commit and preserved == claim_commit
        with pytest.raises(ValueError, match="differs from recovery"):
            verify_protected_future_claim(
                state_checkout=fresh, release=release, dispatch=persisted.model_copy(update={"github_sha": "f" * 40})
            )
    else:
        with pytest.raises(ValueError, match="outcome already recorded"):
            verify_protected_future_claim(state_checkout=fresh, release=release, dispatch=persisted)
    args["state_checkout"] = fresh
    args["run_id"] = "778"
    args["outcome_path"] = tmp_path / "again.json"
    with pytest.raises(ValueError):
        receiver.dispatch_future_quiz(**args)
    assert calls == [effect]
    if effect.startswith("crash-"):
        import hashlib

        from tests.test_lordchrist_quiz_outcome_recovery import _artifacts, _run, _zip_bytes
        from video_channel_manager import lordchrist_quiz_future_apply as recovery_apply
        from video_channel_manager import lordchrist_quiz_future_recovery as recovery

        recovered_receipt = None
        if effect == "crash-verified":
            recovered_receipt = GenericSendReceipt(
                schema_name="video-channel-manager.telegram-generic-send-receipt",
                schema_version=1,
                project_key=profile.project_key,
                publication_id=item.publication_id,
                provider_payload_sha256=item.payload.provider_payload_sha256,
                chat_id=target.chat_id,
                chat_username=target.chat_username,
                message_id=999,
                message_url="https://t.me/lordchrist/999",
                verified_at_utc=now,
            )
        archived_outcome = GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            intent_id=persisted.intent_id,
            provider_effect="verified" if recovered_receipt else "may_exist",
            receipt=recovered_receipt,
            error=None if recovered_receipt else "offline ambiguous effect",
        )
        archive = _zip_bytes(recovery.OUTCOME_FILENAME, archived_outcome.model_dump_json().encode())
        run = _run(event="schedule" if dispatch_mode == "scheduled" else "workflow_dispatch", head_sha=sha)
        run["id"] = 777
        jobs = {
            "total_count": 1,
            "jobs": [
                {
                    "steps": [
                        {"name": recovery.SEND_STEP, "conclusion": "failure"},
                        {"name": recovery.ARCHIVE_STEP, "conclusion": "success"},
                    ]
                }
            ],
        }
        artifacts = _artifacts(digest="sha256:" + hashlib.sha256(archive).hexdigest(), size=len(archive), run_id=777)
        artifacts["total_count"] = 1
        artifacts["artifacts"][0]["name"] = f"{recovery.ARTIFACT_PREFIX}777-1"
        artifacts["artifacts"][0]["workflow_run"]["head_sha"] = sha

        def fake_json(url: str, *, token: str) -> dict[str, Any]:
            assert token == "fixture-only" and url.startswith("https://api.github.com/repos/FedorMilovanov/")
            return jobs if "/jobs?" in url else artifacts if "/artifacts?" in url else run

        monkeypatch.setattr(recovery, "_safe_github_json", fake_json)
        monkeypatch.setattr(recovery, "_safe_github_bytes", lambda *a, **kw: archive)
        monkeypatch.setattr(recovery_apply, "_require_state_origin", lambda _: None)
        recover_args: dict[str, Any] = dict(
            series_id=activation["series_id"],
            publication_id=item.publication_id,
            source_run_id="777",
            source_run_attempt="1",
            confirm=f"RECOVER-LORDCHRIST-QUIZ:777:1:{item.publication_id}",
            state_checkout=fresh,
            token="fixture-only",
        )
        bad_args: dict[str, Any] = dict(recover_args)
        bad_args["confirm"] = "wrong"
        with pytest.raises(ValueError, match="confirmation"):
            recovery_apply.recover_future_quiz(**bad_args)
        original_fetch = recovery.fetch_verified_future_outcome
        no_effect = archived_outcome.model_copy(
            update={
                "provider_effect": "confirmed_absent",
                "receipt": None,
                "error": "fixture no effect",
                "retryable": True,
            }
        )
        monkeypatch.setattr(recovery_apply, "fetch_verified_future_outcome", lambda **kw: (None, no_effect))
        with pytest.raises(ValueError, match="cannot reopen"):
            recovery_apply.recover_future_quiz(**recover_args)
        assert not (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").exists()
        monkeypatch.setattr(recovery_apply, "fetch_verified_future_outcome", original_fetch)
        monkeypatch.setattr(recovery, "_safe_github_bytes", lambda *a, **kw: b"tampered")
        with pytest.raises(ValueError, match="digest or size"):
            recovery_apply.recover_future_quiz(**recover_args)
        monkeypatch.setattr(recovery, "_safe_github_bytes", lambda *a, **kw: archive)
        concurrent = tmp_path / "concurrent"
        _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(concurrent))
        _git(concurrent, "config", "user.name", "Test")
        _git(concurrent, "config", "user.email", "test@example.invalid")

        def advance_during_fetch(**kw: Any) -> Any:
            evidence = original_fetch(**kw)
            (concurrent / "another-lane.txt").write_text("advance\n")
            _git(concurrent, "add", "another-lane.txt")
            _git(concurrent, "commit", "-m", "concurrent change")
            _git(concurrent, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
            return evidence

        monkeypatch.setattr(recovery_apply, "fetch_verified_future_outcome", advance_during_fetch)
        with pytest.raises(ValueError, match="not the current protected state"):
            recovery_apply.recover_future_quiz(**recover_args)
        assert not (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").exists()
        _git(fresh, "pull", "--ff-only", "origin", "state/lordchrist-telegram")
        monkeypatch.setattr(recovery_apply, "fetch_verified_future_outcome", original_fetch)
        stale = tmp_path / "stale-recovery"
        _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(stale))
        concurrent2 = tmp_path / "concurrent-before-push"
        _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(concurrent2))
        _git(concurrent2, "config", "user.name", "Test")
        _git(concurrent2, "config", "user.email", "test@example.invalid")
        original_push = receiver._push_exact_state

        def advance_before_push(root: Path, commit: str) -> None:
            (concurrent2 / "last-race.txt").write_text("advance before CAS\n")
            _git(concurrent2, "add", "last-race.txt")
            _git(concurrent2, "commit", "-m", "concurrent state before push")
            _git(concurrent2, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
            original_push(root, commit)

        monkeypatch.setattr(recovery_apply, "_push_exact_state", advance_before_push)
        stale_args: dict[str, Any] = dict(recover_args)
        stale_args["state_checkout"] = stale
        with pytest.raises(ValueError, match="Git push failed"):
            recovery_apply.recover_future_quiz(**stale_args)
        remote_check = tmp_path / "race-remote-check"
        _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(remote_check))
        assert not (remote_check / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").exists()
        assert state.load_ledger(remote_check / ledger_rel, release).entries[item.publication_id].state == "dispatching"
        _git(fresh, "pull", "--ff-only", "origin", "state/lordchrist-telegram")
        monkeypatch.setattr(recovery_apply, "_push_exact_state", original_push)
        result = recovery_apply.recover_future_quiz(**recover_args)
        assert result == archived_outcome and calls == [effect]
        verified = tmp_path / "verified-state"
        _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(verified))
        restored = state.load_ledger(verified / ledger_rel, release).entries[item.publication_id]
        assert restored.state == ("published" if recovered_receipt else "unknown")
        assert restored.provider_effect == ("verified" if recovered_receipt else "may_exist")
        proof_path = verified / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome-recovery-proof.json"
        assert proof_path.is_file()
        with pytest.raises(ValueError, match="outcome already recorded"):
            recovery_apply.recover_future_quiz(**recover_args)
        assert calls == [effect]
        claim_rel = "content/telegram/lordchrist/quiz-series-dispatches/777-1/claim.json"
        _git(fresh, "rm", claim_rel)
        _git(fresh, "commit", "-m", "remove fixture claim")
        _git(fresh, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
        with pytest.raises(ValueError, match="evidence is missing"):
            verify_protected_future_claim(state_checkout=fresh, release=release, dispatch=persisted)


def test_receiver_manual_recover_skips_only_expired_then_dispatches_exact_slot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
) -> None:
    """The manual opt-in skips deadline-expired predecessors and nothing else."""
    from video_channel_manager import telegram_publication_freshness as freshness

    activation, raw_release, raw_ledger = future_data
    release = GenericReleaseQueue.model_validate(raw_release)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    # items are dated 2026-12-23 + 2 days each: items 0 and 1 are past their
    # freshness deadlines, item 2 (2026-12-27 10:00) is the exact fresh slot.
    now = datetime(2026, 12, 27, 10, 5, tzinfo=UTC)
    remote = tmp_path / "origin.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    source = tmp_path / "source"
    source.mkdir()
    _git(source, "init")
    _git(source, "config", "user.name", "Test")
    _git(source, "config", "user.email", "test@example.invalid")
    _git(source, "checkout", "-b", "main")
    qdir = source / "content/telegram/lordchrist/quiz"
    qdir.mkdir(parents=True)
    (qdir / "active-series.json").write_text(json.dumps(activation))
    for name in (
        f"{activation['series_id']}.json",
        f"{activation['series_id']}-runtime.json",
        f"{activation['series_id']}-editorial-signoff.json",
        "profile.json",
        "binding.json",
    ):
        (qdir / name).write_text("{}\n")
    archived = qdir / "archived-old-queues"
    archived.mkdir()
    (archived / "lordchrist-quiz-book-without-gods-name.json").write_text("{}\n")
    _git(source, "add", ".")
    _git(source, "commit", "-m", "main")
    _git(source, "remote", "add", "origin", str(remote))
    _git(source, "push", "origin", "main")
    sha = _git(source, "rev-parse", "HEAD")
    seed = tmp_path / "seed"
    seed.mkdir()
    _git(seed, "init")
    _git(seed, "config", "user.name", "Test")
    _git(seed, "config", "user.email", "test@example.invalid")
    _git(seed, "checkout", "-b", "state/lordchrist-telegram")
    for old in ["lordchrist-quiz-city-of-palms"] + [f"lordchrist-quiz-series-{i:02d}" for i in range(1, 5)]:
        path = seed / quiz.series_ledger_relative_path(old)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}\n")
    ledger_rel = quiz.series_ledger_relative_path(activation["series_id"])
    (seed / ledger_rel).write_text(json.dumps(raw_ledger))
    _git(seed, "add", ".")
    _git(seed, "commit", "-m", "state")
    _git(seed, "remote", "add", "origin", str(remote))
    _git(seed, "push", "origin", "state/lordchrist-telegram")
    root = tmp_path / "state"
    _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(root))
    monkeypatch.chdir(source)
    monkeypatch.setattr(quiz, "QUIZ_DIR", qdir)
    monkeypatch.setattr(quiz, "ARCHIVED_QUIZ_DIR", archived)
    monkeypatch.setattr(quiz, "PROFILE_PATH", qdir / "profile.json")
    monkeypatch.setattr(quiz, "BINDING_PATH", qdir / "binding.json")
    monkeypatch.setattr(quiz, "_load_series_bundle", lambda _: (None, release))
    reviews: list[str] = []
    monkeypatch.setattr(quiz, "validate_series", lambda *a, **kw: reviews.append("review"))
    monkeypatch.setattr(quiz, "check_future_quiz_history", lambda *a: None)
    monkeypatch.setattr(receiver, "_require_state_origin", lambda _: None)
    monkeypatch.setattr(cli, "_require_state_origin", lambda _: None)
    monkeypatch.setattr(receiver, "_now", lambda: now)
    monkeypatch.setattr(receiver, "load_channel_profile", lambda _: profile)
    monkeypatch.setattr(receiver, "require_execution_not_held", lambda _: None)
    monkeypatch.setattr(state, "require_execution_not_held", lambda _: None)
    monkeypatch.setattr(cli, "require_execution_not_held", lambda _: None)
    monkeypatch.setattr(freshness, "require_execution_not_held", lambda _: None)
    assert release.bot_id is not None and release.chat_id is not None and release.bot_username is not None
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=release.bot_id,
        bot_username=release.bot_username,
        chat_id=release.chat_id,
        chat_username="lordchrist",
        chat_title="Fixture",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    monkeypatch.setattr(receiver, "_preflight_release_target", lambda *a: target)
    item = release.items[2]

    def fake_send(profile_arg: Any, release_arg: Any, ledger_arg: Any, envelope: Any) -> GenericProviderOutcome:
        assert envelope.publication_id == item.publication_id
        receipt = GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key=profile.project_key,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            chat_id=target.chat_id,
            chat_username=target.chat_username,
            message_id=1001,
            message_url="https://t.me/lordchrist/1001",
            verified_at_utc=now,
        )
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="verified",
            receipt=receipt,
            error=None,
        )

    monkeypatch.setattr(cli, "_send_exact_payload", fake_send)
    args = dict(
        series_id=activation["series_id"],
        publication_id=item.publication_id,
        release_digest=release.digest,
        source_main_sha=sha,
        confirm=f"PUBLISH-SLOT:@lordchrist:{activation['series_id']}:{item.publication_id}",
        state_checkout=root,
        run_attempt="1",
        workflow_sha=sha,
        outcome_path=tmp_path / "outcome.json",
    )
    # Without the explicit opt-in the expired strict head blocks the fresh slot
    # and no durable state is touched.
    with pytest.raises(ValueError, match="not fresh strict-next"):
        receiver.dispatch_future_quiz(run_id="776", **args)
    assert not (root / "content/telegram/lordchrist/quiz-series-dispatches/776-1").exists()
    # With the opt-in only the deadline-expired predecessors become skipped, in
    # the same durable commit as the exact fresh slot's intent.
    outcome = receiver.dispatch_future_quiz(run_id="777", recover_stale_predecessors=True, **args)
    assert outcome.provider_effect == "verified"
    fresh = tmp_path / "fresh"
    _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(fresh))
    entries = state.load_ledger(fresh / ledger_rel, release).entries
    for expired in (release.items[0].publication_id, release.items[1].publication_id):
        assert entries[expired].state == "skipped"
        assert "freshness deadline expired" in (entries[expired].last_error or "")
    assert entries[item.publication_id].state == "published"
    assert entries[release.items[3].publication_id].state == "pending"
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/claim.json").is_file()
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").is_file()


@pytest.mark.parametrize("effect,status", [("verified", 0), ("may_exist", 4)])
@pytest.mark.parametrize("dispatch_mode", ["manual", "scheduled"])
def test_receiver_cli_reports_only_bound_outcome(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], effect: str, status: int, dispatch_mode: str
) -> None:
    from types import SimpleNamespace

    calls: list[dict[str, Any]] = []
    receipt = SimpleNamespace(message_url="https://t.me/lordchrist/999") if effect == "verified" else None

    def fake(**kwargs: Any) -> Any:
        calls.append(kwargs)
        return SimpleNamespace(publication_id="lordchrist-quiz-s05-test-0", provider_effect=effect, receipt=receipt)

    monkeypatch.setattr(receiver, "dispatch_future_quiz", fake)
    args = [
        "--series-id",
        "lordchrist-quiz-series-05",
        "--publication-id",
        "lordchrist-quiz-s05-test-0",
        "--release-digest",
        "sha256:" + "a" * 64,
        "--source-main-sha",
        "b" * 40,
        "--confirm",
        "exact",
        "--state-checkout",
        "/tmp/state",
        "--run-id",
        "1",
        "--run-attempt",
        "1",
        "--workflow-sha",
        "b" * 40,
        "--outcome",
        "/tmp/outcome.json",
        "--dispatch-mode",
        dispatch_mode,
        "--recover-stale-predecessors",
    ]
    assert receiver.main(args) == status
    assert calls[0]["series_id"] == "lordchrist-quiz-series-05"
    assert calls[0]["recover_stale_predecessors"] is True
    assert calls[0]["dispatch_mode"] == dispatch_mode
    assert json.loads(capsys.readouterr().out)["provider_effect"] == effect


@pytest.mark.parametrize("effect,status", [("verified", 0), ("may_exist", 4)])
def test_future_recovery_cli_has_no_provider_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], effect: str, status: int
) -> None:
    from types import SimpleNamespace

    from video_channel_manager import lordchrist_quiz_future_apply as future_apply

    recorded: list[dict[str, Any]] = []
    monkeypatch.setenv("GITHUB_TOKEN", "github-fixture")

    def fake_recover(**kw: Any) -> Any:
        recorded.append(kw)
        return SimpleNamespace(publication_id="test", provider_effect=effect)

    monkeypatch.setattr(future_apply, "recover_future_quiz", fake_recover)
    assert (
        future_apply.main(
            [
                "--series-id",
                "lordchrist-quiz-series-05",
                "--publication-id",
                "test",
                "--source-run-id",
                "777",
                "--source-run-attempt",
                "1",
                "--confirm",
                "test",
                "--state-checkout",
                "/tmp/example-state",
            ]
        )
        == status
    )
    assert recorded[0]["token"] == "github-fixture"
    assert "github-fixture" not in capsys.readouterr().out


def test_future_recovery_workflow_reuses_shared_lock_and_has_no_telegram_secret() -> None:
    import yaml  # type: ignore[import-untyped]

    workflow = yaml.safe_load(Path(".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text())
    jobs = workflow["jobs"]
    job = next(
        job
        for job in jobs.values()
        if any(
            step.get("name") == "Reconcile exact future quiz outcome without provider access"
            for step in job.get("steps", [])
        )
    )
    assert job["concurrency"]["group"] == "lordchrist-telegram-publisher"
    step = next(
        step
        for step in job["steps"]
        if step.get("name") == "Reconcile exact future quiz outcome without provider access"
    )
    assert "reconcile-future" in step["if"]
    assert "lordchrist_quiz_future_apply" in step["run"]
    assert "TELEGRAM" not in str(step.get("env", {})).upper()


def test_future_recovery_accepts_scheduled_runs_and_rejects_untrusted_events() -> None:
    from tests.test_lordchrist_quiz_future_recovery import ATTEMPT, NOW, RUN_ID, _data
    from video_channel_manager import lordchrist_quiz_future_recovery as recovery

    run, jobs, artifacts, dispatch, archive = _data()
    scheduled_run = {**run, "event": "schedule"}

    proof = recovery.prove_future_outcome_artifact(
        run_payload=scheduled_run,
        jobs_payload=jobs,
        artifacts_payload=artifacts,
        dispatch=dispatch,
        source_run_id=RUN_ID,
        source_run_attempt=ATTEMPT,
        now=NOW,
    )
    recovered = recovery.validate_future_outcome_archive(archive, proof, dispatch)
    assert proof.source_run_id == RUN_ID
    assert recovered.receipt and recovered.receipt.message_id == 2001

    bad_event = {**scheduled_run, "event": "pull_request"}
    with pytest.raises(ValueError, match="provenance does not match"):
        recovery.prove_future_outcome_artifact(
            run_payload=bad_event,
            jobs_payload=jobs,
            artifacts_payload=artifacts,
            dispatch=dispatch,
            source_run_id=RUN_ID,
            source_run_attempt=ATTEMPT,
            now=NOW,
        )


def test_future_scheduled_workflow_passes_dispatch_mode_to_receiver() -> None:
    import yaml  # type: ignore[import-untyped]

    workflow = yaml.safe_load(Path(".github/workflows/lordchrist-quiz-series-04-poster.yml").read_text())
    steps = [step for job in workflow["jobs"].values() for step in job.get("steps", [])]
    step = next(step for step in steps if step.get("name") == "Dispatch exact future quiz through the existing writer")
    assert step["env"]["DISPATCH_MODE"] == "${{ steps.gate.outputs.dispatch_mode }}"
    assert '--dispatch-mode "$DISPATCH_MODE"' in step["run"]
