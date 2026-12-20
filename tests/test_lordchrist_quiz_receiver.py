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


@pytest.mark.parametrize("effect", ["verified", "unknown", "crash"])
def test_receiver_protected_git_mock_no_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    future_data: tuple[dict[str, Any], dict[str, Any], dict[str, Any]],
    effect: str,
) -> None:
    activation, raw_release, raw_ledger = future_data
    release = GenericReleaseQueue.model_validate(raw_release)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    now = datetime(2026, 12, 23, 10, 5, tzinfo=UTC)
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
    item = release.items[0]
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
        if effect == "crash":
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
    if effect == "crash":
        with pytest.raises(RuntimeError, match="offline crash"):
            receiver.dispatch_future_quiz(**args)
    else:
        outcome = receiver.dispatch_future_quiz(**args)
        assert outcome.provider_effect == ("verified" if effect == "verified" else "may_exist")
    fresh = tmp_path / "fresh"
    _git(tmp_path, "clone", "--branch", "state/lordchrist-telegram", str(remote), str(fresh))
    entry = state.load_ledger(fresh / ledger_rel, release).entries[item.publication_id]
    assert entry.state == {"verified": "published", "unknown": "unknown", "crash": "dispatching"}[effect]
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/claim.json").is_file()
    assert (fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/outcome.json").is_file() == (
        effect != "crash"
    )
    from video_channel_manager.lordchrist_quiz_future_recovery import verify_protected_future_claim
    from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope

    dispatch_path = fresh / "content/telegram/lordchrist/quiz-series-dispatches/777-1/dispatch.json"
    persisted = GenericDispatchEnvelope.model_validate_json(dispatch_path.read_text())
    with pytest.raises(ValueError, match="exact series release"):
        verify_protected_future_claim(
            state_checkout=fresh,
            release=release.model_copy(update={"release_id": "lordchrist-quiz-series-05-v2"}),
            dispatch=persisted,
        )
    if effect == "crash":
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
    if effect == "crash":
        claim_rel = "content/telegram/lordchrist/quiz-series-dispatches/777-1/claim.json"
        _git(fresh, "rm", claim_rel)
        _git(fresh, "commit", "-m", "remove fixture claim")
        _git(fresh, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")
        with pytest.raises(ValueError, match="evidence is missing"):
            verify_protected_future_claim(state_checkout=fresh, release=release, dispatch=persisted)


@pytest.mark.parametrize("effect,status", [("verified", 0), ("may_exist", 4)])
def test_receiver_cli_reports_only_bound_outcome(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], effect: str, status: int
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
    ]
    assert receiver.main(args) == status
    assert calls[0]["series_id"] == "lordchrist-quiz-series-05"
    assert json.loads(capsys.readouterr().out)["provider_effect"] == effect
