from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from video_channel_manager.svodka_queue import load_svodka_draft
from video_channel_manager.svodka_release import authorize_svodka_release, build_svodka_release_candidate
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_cli import (
    _load_local_outcome,
    _preflight_release_target,
    _send_exact_payload,
    _send_persisted_once,
    main,
    parser,
)
from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
from video_channel_manager.telegram_multichannel_release import GenericReleaseQueue, save_release
from video_channel_manager.telegram_multichannel_state import (
    GenericDispatchEnvelope,
    initialize_ledger,
    load_ledger,
    prepare_next,
    save_ledger,
)
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof
from video_channel_manager.telegram_target_binding import load_target_binding

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka.json"
BINDING_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka-target-binding.json"
QUEUE_PATH = REPOSITORY_ROOT / "content/telegram/svodka/draft-14-posts-2026-08.json"
GITHUB_SHA = "1" * 40
WORKFLOW_SHA = "2" * 40


def _candidate_release() -> GenericReleaseQueue:
    profile = load_channel_profile(PROFILE_PATH)
    draft = load_svodka_draft(QUEUE_PATH, profile)
    binding = load_target_binding(BINDING_PATH, profile)
    return build_svodka_release_candidate(
        profile,
        draft,
        release_id="svodka-pilot-2026-08-cli-test",
        binding=binding,
    )


def _authorized_release() -> GenericReleaseQueue:
    profile = load_channel_profile(PROFILE_PATH)
    binding = load_target_binding(BINDING_PATH, profile)
    candidate = _candidate_release()
    return authorize_svodka_release(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="runtime-test",
        reviewed_at=datetime(2026, 8, 8, 0, 0, tzinfo=UTC),
    )


def _prepared_runtime(*, poll: bool = False, media_kind: str | None = None):
    base_profile = load_channel_profile(PROFILE_PATH)
    profile = base_profile.model_copy(update={"provider_writes_authorized": True})
    draft = load_svodka_draft(QUEUE_PATH, profile)
    binding = load_target_binding(BINDING_PATH, base_profile).model_copy(update={"profile_sha256": profile.digest})
    candidate = build_svodka_release_candidate(
        profile,
        draft,
        release_id="svodka-pilot-2026-08-send-test",
        binding=binding,
    )
    if poll:
        from video_channel_manager.telegram_multichannel_transport import render_poll_payload

        first = candidate.items[0]
        payload = render_poll_payload(
            profile,
            publication_id=first.publication_id,
            question="Offline outcome regression?",
            options=("First", "Second"),
            poll_type="regular",
        )
        candidate = candidate.model_copy(
            update={"items": (first.model_copy(update={"payload": payload}), *candidate.items[1:])}
        )
    if media_kind is not None:
        import hashlib

        from video_channel_manager.telegram_multichannel_audio import render_audio_payload
        from video_channel_manager.telegram_multichannel_transport import (
            render_illustrated_quiz_payload,
            render_photo_payload,
        )
        from video_channel_manager.telegram_multichannel_video import render_video_payload

        first = candidate.items[0]
        suffix = {"photo": "jpg", "illustrated": "jpg", "audio": "mp3", "video": "mp4"}[media_kind]
        media = {
            "publication_id": first.publication_id,
            "media_path": f"reviewed.{suffix}",
            "media_filename": f"reviewed.{suffix}",
            "media_byte_size": 5,
            "media_sha256": "sha256:" + hashlib.sha256(b"exact").hexdigest(),
        }
        if media_kind == "photo":
            payload = render_photo_payload(profile, caption="Reviewed", **media)
        elif media_kind == "illustrated":
            payload = render_illustrated_quiz_payload(
                profile,
                question="Reviewed?",
                options=("Yes", "No"),
                correct_option_ids=(0,),
                explanation="Reviewed",
                **media,
            )
        elif media_kind == "audio":
            payload = render_audio_payload(
                profile,
                caption_html="Reviewed",
                title="Title",
                performer="Author",
                duration=1,
                **media,
            )
        else:
            payload = render_video_payload(profile, caption="Reviewed", **media)
        candidate = candidate.model_copy(
            update={"items": (first.model_copy(update={"payload": payload}), *candidate.items[1:])}
        )
    release = authorize_svodka_release(
        candidate,
        profile=profile,
        binding=binding,
        expected_candidate_sha256=candidate.candidate_digest(),
        reviewed_by="runtime-test",
        reviewed_at=datetime(2026, 8, 8, 0, 0, tzinfo=UTC),
    )
    ledger = initialize_ledger(release)
    now = datetime(2026, 8, 9, 8, 0, tzinfo=UTC)
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=binding.bot_id,
        bot_username=binding.bot_username,
        chat_id=binding.chat_id,
        chat_username=binding.chat_username,
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    first_id = release.items[0].publication_id
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id="777",
        run_attempt="1",
        github_sha=GITHUB_SHA,
        github_workflow_sha=WORKFLOW_SHA,
        mode="manual",
        target=target,
        expected_publication_id=first_id,
        now=now,
    )
    assert prepared.envelope is not None
    return profile, release, ledger, prepared.envelope


def test_missing_token_becomes_retryable_not_dispatched_outcome(monkeypatch) -> None:
    profile, release, ledger, envelope = _prepared_runtime()

    monkeypatch.delenv(profile.bot_token_env, raising=False)
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    outcome = _send_exact_payload(profile, release, ledger, envelope)

    assert outcome.provider_effect == "not_dispatched"
    assert outcome.retryable is True
    assert outcome.receipt is None
    assert outcome.error == f"missing Telegram token in {profile.bot_token_env}"

    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == "pending"
    assert entry.provider_effect == "not_dispatched"
    assert entry.intent_id is None


def test_pre_provider_intent_mismatch_becomes_retryable_not_dispatched_outcome(monkeypatch) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    ledger.entries[envelope.publication_id].intent_id = "different-persisted-intent"
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)

    outcome = _send_exact_payload(profile, release, ledger, envelope)

    assert outcome.provider_effect == "not_dispatched"
    assert outcome.retryable is True
    assert outcome.receipt is None
    assert "persisted ledger intent differs" in (outcome.error or "")


def test_expired_last_mile_freshness_proves_absence_without_provider_call(monkeypatch) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    monkeypatch.setenv(profile.bot_token_env, "provider-token-must-not-be-used")
    monkeypatch.setenv("MAX_PUBLICATION_LAG_MINUTES", "120")

    def unexpected_provider_call(*args, **kwargs):
        raise AssertionError("provider transport must not run after the last-mile freshness deadline")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.send_message_once", unexpected_provider_call)
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.send_poll_once", unexpected_provider_call)
    after_deadline = release.items[0].scheduled_at + timedelta(minutes=120)

    outcome = _send_exact_payload(profile, release, ledger, envelope, now=after_deadline)

    assert outcome.provider_effect == "confirmed_absent"
    assert outcome.retryable is True
    assert outcome.receipt is None
    assert outcome.error == "publication freshness gate closed before provider mutation: publication_too_stale"

    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == "pending"
    assert entry.provider_effect == "confirmed_absent"
    assert entry.intent_id is None


@pytest.mark.parametrize("error_type", [ValueError, RuntimeError])
@pytest.mark.parametrize("poll", [False, True])
def test_adapter_error_after_acceptance_never_reopens_queue(monkeypatch, tmp_path, error_type, poll) -> None:
    from video_channel_manager.telegram_multichannel_state import strict_next_item

    profile, release, ledger, envelope = _prepared_runtime(poll=poll)
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    accepted = []

    def accepted_then_error(*args, **kwargs):
        accepted.append(envelope.publication_id)
        raise error_type("synthetic failure after provider accepted the message")

    adapter = "send_poll_once" if poll else "send_message_once"
    monkeypatch.setattr(f"video_channel_manager.telegram_multichannel_cli.{adapter}", accepted_then_error)
    outcome = _send_exact_payload(profile, release, ledger, envelope)
    assert outcome.provider_effect == "may_exist"
    assert outcome.retryable is False
    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == "unknown"
    assert entry.intent_id == envelope.intent_id

    path = tmp_path / "ledger.json"
    save_ledger(path, ledger)
    reloaded = load_ledger(path, release)
    next_item, reason = strict_next_item(release, reloaded)
    assert next_item is None
    assert "unknown" in reason
    assert accepted == [envelope.publication_id]


def test_initialize_ledger_confirmation_is_exact_release_digest(monkeypatch, tmp_path: Path) -> None:
    release = _authorized_release()
    release_path = tmp_path / "release.json"
    ledger_path = tmp_path / "ledger.json"
    save_release(release_path, release)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "initialize-ledger",
            "--release",
            str(release_path),
            "--output",
            str(ledger_path),
            "--confirm",
            f"INITIALIZE:{release.digest}",
        ],
    )

    assert main() == 0
    ledger = load_ledger(ledger_path, release)
    assert ledger.release_digest == release.digest
    assert len(ledger.entries) == len(release.items)


def test_initialize_ledger_rejects_legacy_or_wrong_confirmation(monkeypatch, tmp_path: Path) -> None:
    release = _authorized_release()
    release_path = tmp_path / "release.json"
    ledger_path = tmp_path / "ledger.json"
    save_release(release_path, release)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "initialize-ledger",
            "--release",
            str(release_path),
            "--output",
            str(ledger_path),
            "--confirm",
            f"INITIALIZE:{release.release_id}:{release.digest}",
        ],
    )

    with pytest.raises(ValueError, match="exact release digest"):
        main()
    assert not ledger_path.exists()


def test_initialize_ledger_rejects_unauthorized_candidate(monkeypatch, tmp_path: Path) -> None:
    candidate = _candidate_release()
    release_path = tmp_path / "candidate.json"
    ledger_path = tmp_path / "ledger.json"
    save_release(release_path, candidate)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "initialize-ledger",
            "--release",
            str(release_path),
            "--output",
            str(ledger_path),
            "--confirm",
            f"INITIALIZE:{candidate.digest}",
        ],
    )

    with pytest.raises(ValueError, match="authorized immutable release"):
        main()
    assert not ledger_path.exists()


def test_low_level_initialize_ledger_rejects_unauthorized_candidate() -> None:
    candidate = _candidate_release()

    with pytest.raises(ValueError, match="authorized immutable release"):
        initialize_ledger(candidate)


def test_integrated_preflight_uses_exact_release_binding(monkeypatch) -> None:
    profile = load_channel_profile(PROFILE_PATH)
    release = _authorized_release()
    binding = load_target_binding(BINDING_PATH, profile)
    _, _, _, envelope = _prepared_runtime()
    calls = []

    def preflight(selected, **kwargs):
        calls.append((selected, kwargs))
        return envelope.target

    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.preflight_channel", preflight)
    assert _preflight_release_target(profile, release, BINDING_PATH) == envelope.target
    assert calls == [
        (
            profile,
            {
                "token": "offline-test-token",
                "expected_chat_id": binding.chat_id,
                "expected_bot_id": binding.bot_id,
                "expected_bot_username": binding.bot_username,
            },
        )
    ]


@pytest.mark.parametrize("case", ["disabled", "unauthorized", "wrong_digest", "wrong_chat"])
def test_integrated_preflight_rejects_invalid_authority_before_network(monkeypatch, case: str) -> None:
    profile = load_channel_profile(PROFILE_PATH)
    release = _authorized_release()
    if case == "disabled":
        profile = profile.model_copy(update={"provider_writes_authorized": False})
    elif case == "unauthorized":
        release = _candidate_release()
    elif case == "wrong_digest":
        release = release.model_copy(update={"target_binding_sha256": "sha256:" + "0" * 64})
    else:
        release = release.model_copy(update={"chat_id": -12345})

    def unexpected(*args, **kwargs):
        pytest.fail("invalid profile or release must not reach the provider")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.preflight_channel", unexpected)
    with pytest.raises(ValueError, match=r"write-disabled|not authorized|binding differs"):
        _preflight_release_target(profile, release, BINDING_PATH)


def test_prepare_accepts_one_target_source_without_extra_flags() -> None:
    args = [
        "prepare",
        "--profile",
        "profile.json",
        "--release",
        "release.json",
        "--ledger",
        "ledger.json",
        "--mode",
        "manual",
        "--publication-id",
        "sample-id",
        "--run-id",
        "1",
        "--run-attempt",
        "1",
        "--github-sha",
        GITHUB_SHA,
        "--github-workflow-sha",
        WORKFLOW_SHA,
        "--envelope-output",
        "envelope.json",
    ]
    assert parser().parse_args(args + ["--binding", "binding.json"]).binding == Path("binding.json")
    assert parser().parse_args(args + ["--target-proof", "proof.json"]).target_proof == Path("proof.json")
    with pytest.raises(SystemExit):
        parser().parse_args(args)
    with pytest.raises(SystemExit):
        parser().parse_args(args + ["--binding", "binding.json", "--target-proof", "proof.json"])


def _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope):
    from video_channel_manager.telegram_dispatch_claim import dispatch_state_paths
    from video_channel_manager.telegram_multichannel_cli import _state_git

    origin = tmp_path / "offline-state.git"
    origin.mkdir()
    _state_git(origin, "init", "--bare")
    root = tmp_path / "protected-state"
    root.mkdir()
    _state_git(root, "init")
    _state_git(root, "config", "user.name", "Offline fixture")
    _state_git(root, "config", "user.email", "fixture@example.test")
    _state_git(root, "checkout", "-b", profile.state_branch)
    ledger_rel, evidence_rel = dispatch_state_paths(
        profile.project_key,
        profile.state_branch,
        envelope.release_id,
        envelope.publication_id,
        envelope.workflow_run_id,
        envelope.workflow_run_attempt,
    )
    ledger_path = root / ledger_rel
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    save_ledger(ledger_path, ledger)
    dispatch = root / evidence_rel / "dispatch.json"
    dispatch.parent.mkdir(parents=True, exist_ok=True)
    dispatch.write_text(envelope.model_dump_json(indent=2), encoding="utf-8")
    _state_git(root, "add", "--", ledger_rel.as_posix(), (evidence_rel / "dispatch.json").as_posix())
    _state_git(root, "commit", "--no-gpg-sign", "-m", "Exact offline intent")
    _state_git(root, "remote", "add", "origin", str(origin))
    _state_git(root, "push", "origin", profile.state_branch)

    def verify_offline_origin(checkout):
        assert Path(_state_git(checkout, "remote", "get-url", "origin")).resolve() == origin.resolve()

    # Exercise real non-forced Git pushes while replacing only the production
    # origin allowlist with the exact temporary local bare repository.
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_state_origin", verify_offline_origin)
    return root, origin, ledger_path


@pytest.mark.parametrize("interrupted", [False, True])
def test_persisted_send_claim_blocks_replay_even_with_new_output_path(
    monkeypatch, tmp_path: Path, interrupted: bool
) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    _, _, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    output = tmp_path / "outcome.json"
    calls = []

    def send(*args):
        calls.append(args)
        if interrupted:
            raise RuntimeError("simulated crash after possible provider dispatch")
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=envelope.publication_id,
            provider_payload_sha256=envelope.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="may_exist",
            retryable=False,
            error="offline ambiguous effect",
        )

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", send)
    if interrupted:
        with pytest.raises(RuntimeError, match="simulated crash"):
            _send_persisted_once(profile, release, ledger_path, envelope, output)
        assert not output.exists()
    else:
        outcome = _send_persisted_once(profile, release, ledger_path, envelope, output)
        assert GenericProviderOutcome.model_validate_json(output.read_text(encoding="utf-8")) == outcome

    with pytest.raises(ValueError, match=r"intent already claimed|outcome already exists"):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "other-outcome.json")
    assert len(calls) == 1
    assert load_ledger(ledger_path, release).entries[envelope.publication_id].provider_effect == "may_exist"


def test_persisted_send_rejects_wrong_intent_before_claim(monkeypatch, tmp_path: Path) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    ledger_path = tmp_path / "ledger.json"
    ledger.entries[envelope.publication_id].intent_id = "different-persisted-intent"
    save_ledger(ledger_path, ledger)

    def unexpected(*args):
        pytest.fail("invalid intent must not reach the sender")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", unexpected)
    with pytest.raises(ValueError, match="persisted ledger intent differs"):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "outcome.json")
    assert not (tmp_path / ".ledger.json.dispatch-claims").exists()


def test_recover_local_outcome_after_export_failure(monkeypatch, tmp_path: Path) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    _, _, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")
    # A file as the output parent makes export fail after the canonical result is saved.
    blocked_parent = tmp_path / "blocked"
    blocked_parent.write_text("not a directory", encoding="utf-8")
    calls = []

    def send(*args):
        calls.append(args)
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=envelope.publication_id,
            provider_payload_sha256=envelope.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="not_dispatched",
            retryable=True,
            error="offline connection failure",
        )

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", send)
    with pytest.raises(OSError):
        _send_persisted_once(profile, release, ledger_path, envelope, blocked_parent / "outcome.json")
    assert _load_local_outcome(ledger_path, envelope).provider_effect == "not_dispatched"

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "recover-outcome",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
        ],
    )
    assert main() == 0
    assert len(calls) == 1
    entry = load_ledger(ledger_path, release).entries[envelope.publication_id]
    assert entry.state == "pending"
    assert entry.intent_id is None
    with pytest.raises(ValueError, match="conservative dispatching state"):
        main()


@pytest.mark.parametrize("bound", [False, True])
def test_apply_outcome_split_job_requires_intent_binding(monkeypatch, tmp_path: Path, bound: bool) -> None:
    _, release, ledger, envelope = _prepared_runtime()
    ledger_path = tmp_path / "ledger.json"
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    outcome_path = tmp_path / "outcome.json"
    save_ledger(ledger_path, ledger)
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")
    outcome = GenericProviderOutcome(
        schema_name="video-channel-manager.telegram-generic-provider-outcome",
        schema_version=1,
        publication_id=envelope.publication_id,
        provider_payload_sha256=envelope.provider_payload_sha256,
        intent_id=envelope.intent_id if bound else None,
        provider_effect="not_dispatched",
        retryable=True,
        error="offline connection failure",
    )
    outcome_path.write_text(outcome.model_dump_json(exclude_none=True), encoding="utf-8")
    before = ledger_path.read_bytes()
    assert not (tmp_path / ".ledger.json.dispatch-claims").exists()

    def unexpected(*args, **kwargs):
        pytest.fail("applying a receipt must never invoke the sender")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", unexpected)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "apply-outcome",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome",
            str(outcome_path),
        ],
    )
    if not bound:
        with pytest.raises(ValueError, match="no intent binding"):
            main()
        assert ledger_path.read_bytes() == before
    else:
        assert main() == 0
        assert load_ledger(ledger_path, release).entries[envelope.publication_id].state == "pending"


def test_cli_initialize_validate_skip_expired_verify_and_send_once_subcommands(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from video_channel_manager.telegram_multichannel_cli import (
        _configured_max_publication_lag_minutes,
        _provider_effect,
        _recover_expired_before_exact_manual_prepare,
        _safe_error,
    )
    from video_channel_manager.telegram_multichannel_transport import TelegramApiError

    release = _authorized_release()
    release_path = tmp_path / "release.json"
    save_release(release_path, release)
    ledger_path = tmp_path / "ledger.json"

    # initialize-ledger wrong confirm vs exact confirm
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "initialize-ledger",
            "--release",
            str(release_path),
            "--output",
            str(ledger_path),
            "--confirm",
            "WRONG",
        ],
    )
    with pytest.raises(ValueError, match="confirmation does not match"):
        main()

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "initialize-ledger",
            "--release",
            str(release_path),
            "--output",
            str(ledger_path),
            "--confirm",
            f"INITIALIZE:{release.digest}",
        ],
    )
    assert main() == 0
    assert ledger_path.is_file()
    with pytest.raises(ValueError, match="refusing to overwrite"):
        main()

    # validate-ledger
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "validate-ledger",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
        ],
    )
    assert main() == 0

    # skip-expired without and with MAX_PUBLICATION_LAG_MINUTES
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "skip-expired",
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
        ],
    )
    assert main() == 0

    monkeypatch.setenv("MAX_PUBLICATION_LAG_MINUTES", "not-an-int")
    with pytest.raises(ValueError, match="must be an integer"):
        _configured_max_publication_lag_minutes()
    monkeypatch.setenv("MAX_PUBLICATION_LAG_MINUTES", "999")
    with pytest.raises(ValueError, match="between 1 and 360"):
        _configured_max_publication_lag_minutes()
    monkeypatch.setenv("MAX_PUBLICATION_LAG_MINUTES", "60")
    assert _configured_max_publication_lag_minutes() == 60
    assert main() == 0

    # verify-intent & send-once CLI paths
    profile, send_release, send_ledger, envelope = _prepared_runtime()
    send_release_path = tmp_path / "send-release.json"
    _, _, send_ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, send_ledger, envelope)
    send_profile_path = tmp_path / "send-profile.json"
    envelope_path = tmp_path / "send-envelope.json"
    outcome_path = tmp_path / "send-outcome.json"
    save_release(send_release_path, send_release)
    send_profile_path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
    envelope_path.write_text(envelope.model_dump_json(indent=2), encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "verify-intent",
            "--release",
            str(send_release_path),
            "--ledger",
            str(send_ledger_path),
            "--envelope",
            str(envelope_path),
        ],
    )
    assert main() == 0

    monkeypatch.delenv(profile.bot_token_env, raising=False)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "send-once",
            "--profile",
            str(send_profile_path),
            "--release",
            str(send_release_path),
            "--ledger",
            str(send_ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(outcome_path),
        ],
    )
    assert main() == 4
    assert outcome_path.is_file()

    # Unit helper branches
    assert "RuntimeError" in _safe_error(RuntimeError("internal secret"))
    assert _provider_effect(TelegramApiError("x", provider_effect="confirmed_absent")) == "confirmed_absent"
    assert _provider_effect(TelegramApiError("x", provider_effect="verified")) == "verified"
    assert _provider_effect(TelegramApiError("x", provider_effect="may_exist")) == "may_exist"

    with pytest.raises(ValueError, match="exact manual prepare"):
        _recover_expired_before_exact_manual_prepare(
            send_release,
            send_ledger,
            mode="scheduled",
            expected_publication_id=None,
            recover_stale_predecessors=True,
        )


def test_multichannel_cli_and_state_validation_and_dispatch_error_guards(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    import subprocess
    from pydantic import ValidationError

    import video_channel_manager.telegram_multichannel_cli as cli_mod
    from video_channel_manager.telegram_multichannel_state import (
        GenericLedgerEntry,
        GenericPublicationLedger,
    )
    from video_channel_manager.telegram_multichannel_transport import TelegramApiError

    profile, send_release, send_ledger, envelope = _prepared_runtime()

    # _send_exact_payload error handlers: TelegramApiError + unexpected Exception -> may_exist
    monkeypatch.setenv(profile.bot_token_env, "123456:TESTTOKEN")
    monkeypatch.setattr(
        cli_mod,
        "send_message_once",
        lambda *_a, **_kw: (_ for _ in ()).throw(
            TelegramApiError("rate limit", provider_effect="not_dispatched", retryable=True)
        ),
    )
    out_api = _send_exact_payload(profile, send_release, send_ledger, envelope)
    assert out_api.provider_effect == "not_dispatched"
    assert out_api.retryable is True

    monkeypatch.setattr(
        cli_mod,
        "send_message_once",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("socket reset mid-stream")),
    )
    out_exc = _send_exact_payload(profile, send_release, send_ledger, envelope)
    assert out_exc.provider_effect == "may_exist"
    assert out_exc.retryable is False

    # _load_model, _load_local_outcome, _state_git, _require_state_origin, _remote_state_head guards
    with pytest.raises(ValueError, match="invalid runtime artifact"):
        cli_mod._load_model(tmp_path / "missing-model.json", GenericProviderOutcome)

    claim_p, res_p = cli_mod._local_dispatch_paths(tmp_path / "l.json", envelope)
    claim_p.parent.mkdir(parents=True, exist_ok=True)
    claim_p.write_text(envelope.model_copy(update={"intent_id": "x" * 24}).model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="local dispatch claim differs"):
        _load_local_outcome(tmp_path / "l.json", envelope)

    claim_p.write_text(envelope.model_dump_json(), encoding="utf-8")
    res_p.write_text(out_api.model_copy(update={"intent_id": "y" * 24}).model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="local outcome intent differs"):
        _load_local_outcome(tmp_path / "l.json", envelope)

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("git missing")),
    )
    with pytest.raises(ValueError, match="Git operation unavailable"):
        cli_mod._state_git(tmp_path, "status")

    monkeypatch.setattr(cli_mod, "_state_git", lambda *_a: "https://evil.example.com/repo.git")
    with pytest.raises(ValueError, match="exact canonical repository"):
        cli_mod._require_state_origin(tmp_path)

    monkeypatch.setattr(cli_mod, "_state_git", lambda *_a: "only-one-token")
    with pytest.raises(ValueError, match="remote ref is missing or ambiguous"):
        cli_mod._remote_state_head(tmp_path, "state/svodka")

    # GenericLedgerEntry & GenericPublicationLedger invariant validation guards
    base_entry = {
        "publication_id": "pub-001",
        "provider_payload_sha256": "sha256:" + "a" * 64,
    }
    valid_prov = {
        "intent_id": "intent-0123456789abcdef",
        "workflow_run_id": "100",
        "workflow_run_attempt": "1",
        "github_sha": "1" * 40,
        "github_workflow_sha": "2" * 40,
        "dispatch_mode": "manual",
        "attempted_at_utc": datetime(2026, 8, 9, 8, 0, tzinfo=UTC),
        "actual_chat_id": -100123,
        "actual_chat_username": "svodka",
        "bot_id": 42,
        "bot_username": "svodkabot",
    }
    for bad_patch, match_text in (
        ({"state": "published", "provider_effect": "may_exist"}, "provider_effect=verified"),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "intent_id": "short"},
            "durable intent_id",
        ),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "workflow_run_id": None},
            "workflow run provenance",
        ),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "workflow_run_attempt": "0"},
            "valid workflow run attempt",
        ),
        ({**valid_prov, "state": "published", "provider_effect": "verified", "github_sha": "bad"}, "exact GitHub SHA"),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "github_workflow_sha": "bad"},
            "exact workflow SHA",
        ),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "actual_chat_id": 5},
            "exact channel identity",
        ),
        ({**valid_prov, "state": "published", "provider_effect": "verified", "bot_id": 0}, "exact bot identity"),
        (
            {**valid_prov, "state": "published", "provider_effect": "verified", "message_id": None},
            "verified message identity",
        ),
        (
            {
                **valid_prov,
                "state": "published",
                "provider_effect": "verified",
                "message_id": 10,
                "message_url": "https://t.me/svodka/10",
                "published_at_utc": None,
            },
            "timezone-aware published timestamp",
        ),
        (
            {
                **valid_prov,
                "state": "published",
                "provider_effect": "verified",
                "message_id": 10,
                "message_url": "https://t.me/svodka/10",
                "published_at_utc": datetime(2026, 8, 9, 7, 0, tzinfo=UTC),
            },
            "cannot precede dispatch attempt",
        ),
        ({**valid_prov, "state": "dispatching", "provider_effect": "verified"}, "provider_effect=may_exist"),
        (
            {**valid_prov, "state": "dispatching", "provider_effect": "may_exist", "message_id": 1},
            "cannot claim a verified message",
        ),
        ({"state": "failed", "provider_effect": "may_exist"}, "no provider message was created"),
        (
            {"state": "failed", "provider_effect": "not_dispatched", "intent_id": "intent-0123456789abcdef"},
            "cannot retain live dispatch",
        ),
        ({"state": "skipped", "provider_effect": "not_dispatched"}, "provider_effect=impossible"),
        ({"state": "skipped", "provider_effect": "impossible", "message_id": 1}, "cannot retain dispatch"),
        ({"state": "pending", "provider_effect": "may_exist"}, "cannot retain a possible or verified"),
        ({"state": "pending", "provider_effect": "impossible", "message_id": 1}, "cannot retain dispatch"),
    ):
        with pytest.raises(ValidationError, match=match_text):
            GenericLedgerEntry(**{**base_entry, **bad_patch})  # type: ignore[arg-type]

    e1 = GenericLedgerEntry(**{**base_entry, **valid_prov, "state": "dispatching", "provider_effect": "may_exist"})  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="does not match publication_id"):
        GenericPublicationLedger(
            schema_name="video-channel-manager.telegram-generic-publication-ledger",
            schema_version=1,
            release_digest="sha256:" + "a" * 64,
            release_id="r1",
            project_key="svodka",
            channel_username="svodka",
            profile_sha256="sha256:" + "b" * 64,
            entries={"wrong-key": e1},
        )


@pytest.mark.parametrize("kind", ["photo", "illustrated", "audio", "video"])
@pytest.mark.parametrize("content", [None, b"x", b"wrong"])
def test_local_media_failure_is_proven_no_effect_and_survives_reload(monkeypatch, tmp_path, kind, content):
    import httpx

    from video_channel_manager.telegram_multichannel_state import strict_next_item

    profile, release, ledger, envelope = _prepared_runtime(media_kind=kind)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    if content is not None:
        (tmp_path / release.items[0].payload.media_path).write_bytes(content)
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("No client may be created for damaged media"))
    outcome = _send_exact_payload(profile, release, ledger, envelope, now=envelope.target.checked_at_utc)
    assert outcome.provider_effect == "not_dispatched"
    assert outcome.retryable is True
    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == "pending" and entry.intent_id is None
    path = tmp_path / "ledger.json"
    save_ledger(path, ledger)
    reloaded = load_ledger(path, release)
    item, reason = strict_next_item(release, reloaded)
    assert item is None and envelope.publication_id in reason and "reconciliation" in reason
    assert reloaded.entries[envelope.publication_id].retry_evidence.intent_id == envelope.intent_id


@pytest.mark.parametrize("restore_media", [False, True])
def test_remote_consumption_survives_provider_crash_in_a_fresh_copy(monkeypatch, tmp_path, restore_media):
    import httpx

    from video_channel_manager import telegram_multichannel_cli as cli

    profile, release, ledger, envelope = _prepared_runtime(media_kind="photo")
    root, origin, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    first, second = tmp_path / "first-media", tmp_path / "second-media"
    first.mkdir()
    second.mkdir()
    (first / "reviewed.jpg").write_bytes(b"exact")
    if restore_media:
        (second / "reviewed.jpg").write_bytes(b"exact")
    calls = []

    class SimulatedCrash(BaseException):
        pass

    def accepted_then_crash(*args, **kwargs):
        calls.append(1)
        raise SimulatedCrash

    real = cli._send_exact_payload
    monkeypatch.setattr(cli, "_send_exact_payload", lambda *args: real(*args, now=envelope.target.checked_at_utc))
    monkeypatch.setattr(httpx.Client, "post", accepted_then_crash)
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    monkeypatch.chdir(first)
    with pytest.raises(SimulatedCrash):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "first-outcome.json")
    assert calls == [1]

    fresh = tmp_path / "fresh-state"
    from video_channel_manager.telegram_multichannel_cli import _state_git

    _state_git(tmp_path, "clone", "--branch", profile.state_branch, str(origin), str(fresh))
    fresh_ledger = fresh / ledger_path.relative_to(root)
    assert load_ledger(fresh_ledger, release) == ledger
    monkeypatch.chdir(second)
    with pytest.raises(ValueError, match="already claimed"):
        _send_persisted_once(profile, release, fresh_ledger, envelope, tmp_path / "second-outcome.json")
    assert calls == [1]
    assert not (tmp_path / "second-outcome.json").exists()
    assert load_ledger(fresh_ledger, release).entries[envelope.publication_id].state == "dispatching"


def test_first_winning_claim_with_missing_media_remains_recoverable(monkeypatch, tmp_path):
    import httpx

    from video_channel_manager import telegram_multichannel_cli as cli

    profile, release, ledger, envelope = _prepared_runtime(media_kind="photo")
    _, _, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    real = cli._send_exact_payload
    monkeypatch.setattr(cli, "_send_exact_payload", lambda *args: real(*args, now=envelope.target.checked_at_utc))
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("No client for missing media"))
    outcome = _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "first-outcome.json")
    assert outcome.provider_effect == "not_dispatched" and outcome.retryable
    entry = apply_provider_outcome(ledger, envelope, outcome)
    assert entry.state == "pending" and entry.intent_id is None


def test_pre_protocol_intent_is_recovery_only_even_in_a_fresh_state_clone(monkeypatch, tmp_path):
    profile, release, ledger, envelope = _prepared_runtime()
    envelope = envelope.model_copy(update={"intent_id": "a" * 32})
    ledger.entries[envelope.publication_id].intent_id = envelope.intent_id
    _, _, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli._send_exact_payload",
        lambda *a: pytest.fail("Legacy ambiguous intent cannot be sent"),
    )
    with pytest.raises(ValueError, match="legacy Telegram intent is recovery-only"):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "outcome.json")
    assert load_ledger(ledger_path, release) == ledger


@pytest.mark.parametrize("state", ["dispatching", "unknown", "failed"])
def test_blocking_head_cannot_be_reported_as_an_ineligible_tick(tmp_path, monkeypatch, capsys, state):
    from video_channel_manager import telegram_publication_freshness as freshness

    _, release, ledger, envelope = _prepared_runtime()
    entry = ledger.entries[envelope.publication_id]
    entry.state = state
    if state == "failed":
        entry.intent_id = None
        entry.provider_effect = "confirmed_absent"
    path = tmp_path / "ledger.json"
    runtime = tmp_path / "release.json"
    save_release(runtime, release)
    save_ledger(path, ledger)
    before = path.read_bytes()
    common = ["--release", str(runtime), "--ledger", str(path)]
    for args in ([], ["--publication-id", envelope.publication_id, "--recover-stale-predecessors"]):
        monkeypatch.setattr(sys, "argv", ["freshness", "next", *common, *args])
        assert freshness.main() == 5
        assert f"strict queue blocked by {envelope.publication_id} in state {state}" in capsys.readouterr().out
    output = tmp_path / "unreachable.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "generic",
            "prepare",
            *common,
            "--mode",
            "scheduled",
            "--profile",
            str(PROFILE_PATH),
            "--target-proof",
            str(tmp_path / "missing.json"),
            "--run-id",
            "999",
            "--run-attempt",
            "1",
            "--github-sha",
            GITHUB_SHA,
            "--github-workflow-sha",
            WORKFLOW_SHA,
            "--envelope-output",
            str(output),
        ],
    )
    assert main() == 5
    assert "strict queue blocked" in capsys.readouterr().out
    assert not output.exists() and path.read_bytes() == before


def test_inspect_claim_diagnoses_an_interrupted_send_without_resend(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    profile, release, ledger, envelope = _prepared_runtime()
    _, _, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")

    def crash(*args):
        raise RuntimeError("simulated crash after claim")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "outcome.json")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "inspect-claim",
            "--profile",
            str(PROFILE_PATH),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--resolve-pid",
        ],
    )
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["resend_permitted"] is False
    assert report["remote"]["claim_present"] is True
    assert report["remote"]["outcome_present"] is False
    assert report["remote"]["lease_matches_envelope"] is True
    assert report["remote"]["verdict"] == "live_claim"

    # Diagnosis must not become authority to replay the intent.
    with pytest.raises(ValueError, match="already claimed"):
        _send_persisted_once(profile, release, ledger_path, envelope, tmp_path / "second-outcome.json")


def test_process_crash_after_fake_provider_execution_keeps_remote_claim_and_blocks_reentry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    profile, release, ledger, envelope = _prepared_runtime(media_kind="photo")
    root, origin, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    profile_path = tmp_path / "profile.json"
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    output_path = tmp_path / "first-outcome.json"
    marker = tmp_path / "fake-provider-invoked.txt"
    profile_path.write_text(profile.model_dump_json(), encoding="utf-8")
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")
    _ledger_rel, evidence_rel = dispatch_state_paths(
        profile.project_key,
        profile.state_branch,
        envelope.release_id,
        envelope.publication_id,
        envelope.workflow_run_id,
        envelope.workflow_run_attempt,
    )

    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from video_channel_manager.telegram_channel_profile import load_channel_profile
        from video_channel_manager.telegram_multichannel_cli import _send_persisted_once
        from video_channel_manager.telegram_multichannel_release import load_release
        from video_channel_manager.telegram_multichannel_state import GenericDispatchEnvelope
        import video_channel_manager.telegram_multichannel_cli as cli

        profile = load_channel_profile(Path(sys.argv[1]))
        release = load_release(Path(sys.argv[2]))
        ledger_path = Path(sys.argv[3])
        envelope = GenericDispatchEnvelope.model_validate_json(Path(sys.argv[4]).read_text(encoding="utf-8"))
        marker = Path(sys.argv[5])
        cli._require_state_origin = lambda _root: None
        os.environ[profile.bot_token_env] = "offline-test-token"

        def fake_provider_executes_then_crashes(*_args, **_kwargs):
            marker.write_text("fake_provider_invoked", encoding="utf-8")
            os._exit(47)

        # Keep the real dispatch/claim path. Replace only the provider adapter
        # reached by _send_exact_payload after durable remote claim consumption.
        cli.send_photo_once = fake_provider_executes_then_crashes
        _send_persisted_once(profile, release, ledger_path, envelope, Path(sys.argv[6]))
        """
    )
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            str(profile_path),
            str(release_path),
            str(ledger_path),
            str(envelope_path),
            str(marker),
            str(output_path),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert child.returncode == 47, child.stderr
    assert marker.read_text(encoding="utf-8") == "fake_provider_invoked"
    assert not output_path.exists()

    fresh = tmp_path / "fresh-state"
    from video_channel_manager.telegram_multichannel_cli import _state_git

    _state_git(tmp_path, "clone", "--branch", profile.state_branch, str(origin), str(fresh))
    fresh_ledger_path = fresh / ledger_path.relative_to(root)
    fresh_ledger = load_ledger(fresh_ledger_path, release)
    fresh_envelope_path = fresh / evidence_rel / "dispatch.json"
    fresh_envelope = GenericDispatchEnvelope.model_validate_json(fresh_envelope_path.read_text(encoding="utf-8"))
    entry = fresh_ledger.entries[envelope.publication_id]
    assert entry.state == "dispatching"
    assert entry.provider_effect == "may_exist"
    claim_path = fresh / evidence_rel / "claim.json"
    assert claim_path.is_file()
    assert claim_path.with_suffix(".meta.json").is_file()

    def forbidden_second_provider_call(*_args, **_kwargs):
        pytest.fail("a persisted remote claim must block a second fake-provider call")

    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli.send_photo_once",
        forbidden_second_provider_call,
    )
    with pytest.raises(ValueError, match="already claimed"):
        _send_persisted_once(
            profile,
            release,
            fresh_ledger_path,
            fresh_envelope,
            tmp_path / "second-outcome.json",
        )
    assert not (tmp_path / "second-outcome.json").exists()


def test_resolve_pre_send_absent_transitions_unclaimed_intent_to_confirmed_absent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from video_channel_manager.telegram_multichannel_cli import _state_git

    profile, release, ledger, envelope = _prepared_runtime(media_kind="photo")
    root, _origin, ledger_path = _protected_runtime_checkout(monkeypatch, tmp_path, profile, ledger, envelope)
    profile_path = tmp_path / "profile.json"
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    outcome_path = tmp_path / "outcome.json"
    profile_path.write_text(profile.model_dump_json(), encoding="utf-8")
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")

    _ledger_rel, evidence_rel = dispatch_state_paths(
        profile.project_key,
        profile.state_branch,
        envelope.release_id,
        envelope.publication_id,
        envelope.workflow_run_id,
        envelope.workflow_run_attempt,
    )
    intent_sha = _state_git(root, "rev-parse", "HEAD")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "resolve-pre-send-absent",
            "--profile",
            str(profile_path),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(outcome_path),
            "--expected-intent-sha",
            intent_sha,
            "--evidence-dir",
            str(root / evidence_rel),
            "--allow-target-proof",
            "--error",
            "Pre-send exact-main check failed.",
        ],
    )
    assert main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report == {
        "resolved": True,
        "publication_id": envelope.publication_id,
        "state": "pending",
        "provider_effect": "confirmed_absent",
    }

    updated = load_ledger(ledger_path, release)
    entry = updated.entries[envelope.publication_id]
    assert entry.state == "pending"
    assert entry.provider_effect == "confirmed_absent"
    assert entry.intent_id is None
    assert entry.last_error == "Pre-send exact-main check failed."
    outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
    assert outcome["provider_effect"] == "confirmed_absent"
    assert outcome["intent_id"] == envelope.intent_id


def test_resolve_pre_send_absent_rejects_audio_legacy_noncanonical_and_tampered_commit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from video_channel_manager.telegram_multichannel_cli import _state_git

    # 1. Refuses audio lane.
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir()
    audio_profile, audio_release, audio_ledger, audio_envelope = _prepared_runtime(media_kind="audio")
    audio_root, _origin, audio_ledger_path = _protected_runtime_checkout(
        monkeypatch, audio_dir, audio_profile, audio_ledger, audio_envelope
    )
    audio_profile_path = tmp_path / "audio-profile.json"
    audio_release_path = tmp_path / "audio-release.json"
    audio_envelope_path = tmp_path / "audio-envelope.json"
    audio_profile_path.write_text(audio_profile.model_dump_json(), encoding="utf-8")
    save_release(audio_release_path, audio_release)
    audio_envelope_path.write_text(audio_envelope.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "resolve-pre-send-absent",
            "--profile",
            str(audio_profile_path),
            "--release",
            str(audio_release_path),
            "--ledger",
            str(audio_ledger_path),
            "--envelope",
            str(audio_envelope_path),
            "--outcome-output",
            str(tmp_path / "audio-outcome.json"),
            "--expected-intent-sha",
            _state_git(audio_root, "rev-parse", "HEAD"),
        ],
    )
    with pytest.raises(ValueError, match="non-audio lanes"):
        main()

    # 2. Refuses non-canonical evidence_dir, non-canonical ledger, and legacy intent.
    photo_dir = tmp_path / "photo"
    photo_dir.mkdir()
    profile, release, ledger, envelope = _prepared_runtime(media_kind="photo")
    root, _origin2, ledger_path = _protected_runtime_checkout(monkeypatch, photo_dir, profile, ledger, envelope)
    profile_path = tmp_path / "profile.json"
    release_path = tmp_path / "release.json"
    envelope_path = tmp_path / "envelope.json"
    profile_path.write_text(profile.model_dump_json(), encoding="utf-8")
    save_release(release_path, release)
    envelope_path.write_text(envelope.model_dump_json(), encoding="utf-8")
    intent_sha = _state_git(root, "rev-parse", "HEAD")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "resolve-pre-send-absent",
            "--profile",
            str(profile_path),
            "--release",
            str(release_path),
            "--ledger",
            str(ledger_path),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(tmp_path / "bad-evidence-outcome.json"),
            "--expected-intent-sha",
            intent_sha,
            "--evidence-dir",
            str(root / "wrong"),
        ],
    )
    with pytest.raises(ValueError, match="canonical protected evidence directory"):
        main()

    wrong_ledger = root / "wrong-ledger.json"
    wrong_ledger.write_text(ledger_path.read_text(encoding="utf-8"), encoding="utf-8")
    _state_git(root, "add", "wrong-ledger.json")
    _state_git(root, "commit", "--no-gpg-sign", "-m", "wrong ledger")
    _state_git(root, "push", "origin", profile.state_branch)
    wrong_sha = _state_git(root, "rev-parse", "HEAD")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "resolve-pre-send-absent",
            "--profile",
            str(profile_path),
            "--release",
            str(release_path),
            "--ledger",
            str(wrong_ledger),
            "--envelope",
            str(envelope_path),
            "--outcome-output",
            str(tmp_path / "bad-ledger-outcome.json"),
            "--expected-intent-sha",
            wrong_sha,
        ],
    )
    with pytest.raises(ValueError, match="canonical protected ledger path"):
        main()

    # 3. Refuses legacy intent_id without protected-git-v1- prefix.
    legacy_envelope = envelope.model_copy(update={"intent_id": "legacy-intent-0001"})
    legacy_ledger = ledger.model_copy(
        update={
            "entries": {
                **ledger.entries,
                envelope.publication_id: ledger.entries[envelope.publication_id].model_copy(
                    update={"intent_id": "legacy-intent-0001"}
                ),
            }
        }
    )
    legacy_ledger_path = tmp_path / "legacy-ledger.json"
    legacy_envelope_path = tmp_path / "legacy-envelope.json"
    legacy_ledger_path.write_text(legacy_ledger.model_dump_json(), encoding="utf-8")
    legacy_envelope_path.write_text(legacy_envelope.model_dump_json(), encoding="utf-8")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_multichannel_cli",
            "resolve-pre-send-absent",
            "--profile",
            str(profile_path),
            "--release",
            str(release_path),
            "--ledger",
            str(legacy_ledger_path),
            "--envelope",
            str(legacy_envelope_path),
            "--outcome-output",
            str(tmp_path / "legacy-outcome.json"),
            "--expected-intent-sha",
            intent_sha,
        ],
    )
    with pytest.raises(ValueError, match="recovery-only"):
        main()
