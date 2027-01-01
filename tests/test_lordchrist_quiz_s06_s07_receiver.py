from __future__ import annotations

import json
import shutil

import httpx
import pytest

from tests.test_lordchrist_quiz_s06_s07_fail_closed import _git, _pending_ledger, _target
from video_channel_manager import lordchrist_quiz as quiz
from video_channel_manager import lordchrist_quiz_receiver as receiver
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager import telegram_multichannel_transport as transport
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_state import load_ledger, save_ledger

pytest_plugins = ["tests.test_lordchrist_quiz_s06_s07_fail_closed"]


def test_full_s06_receiver_reaches_one_guarded_attempt(sequential_rollout, tmp_path, monkeypatch):
    state, _fixture_quiz_dir = sequential_rollout
    source_root = quiz.ROOT
    series_id = "lordchrist-quiz-series-06"
    runtime_release = quiz.load_quiz_release(quiz.series_runtime_path(series_id))
    now = runtime_release.items[0].scheduled_at

    # Add the current pending ledger to the isolated protected-state fixture.
    ledger_path = state / quiz.series_ledger_relative_path(series_id)
    save_ledger(ledger_path, _pending_ledger(runtime_release))
    _git(state, "add", "-A")
    _git(state, "commit", "--no-gpg-sign", "-m", "offline pending S06")
    _git(state, "push", "origin", "HEAD:refs/heads/state/lordchrist-telegram")

    # Build a temporary exact-main checkout with the real reviewed source files.
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    shutil.copytree(source_root / "content/telegram/lordchrist/quiz", runtime / "content/telegram/lordchrist/quiz")
    (runtime / "content/telegram/channels").mkdir(parents=True)
    shutil.copy2(
        source_root / "content/telegram/channels/lordchrist-rich.json",
        runtime / "content/telegram/channels/lordchrist-rich.json",
    )
    shutil.copy2(
        source_root / "content/telegram/channels/lordchrist-target-binding.json",
        runtime / "content/telegram/channels/lordchrist-target-binding.json",
    )
    activation = {
        "schema_name": "video-channel-manager.lordchrist-quiz-activation",
        "schema_version": 1,
        "series_id": series_id,
        "release_digest": runtime_release.digest,
        "automatic_execution": True,
    }
    (runtime / "content/telegram/lordchrist/quiz/active-series.json").write_text(
        json.dumps(activation), encoding="utf-8"
    )
    _git(runtime, "init")
    _git(runtime, "config", "user.name", "Offline fixture")
    _git(runtime, "config", "user.email", "fixture@example.invalid")
    _git(runtime, "checkout", "-b", "main")
    _git(runtime, "add", ".")
    _git(runtime, "commit", "--no-gpg-sign", "-m", "offline exact main")
    main_origin = tmp_path / "main-origin.git"
    main_origin.mkdir()
    _git(main_origin, "init", "--bare")
    _git(runtime, "remote", "add", "origin", str(main_origin))
    _git(runtime, "push", "origin", "main")
    main_sha = _git(runtime, "rev-parse", "HEAD")

    monkeypatch.setattr(quiz, "QUIZ_DIR", runtime / "content/telegram/lordchrist/quiz")
    monkeypatch.setattr(quiz, "ARCHIVED_QUIZ_DIR", runtime / "content/telegram/lordchrist/quiz/archived-old-queues")
    monkeypatch.setattr(quiz, "PROFILE_PATH", runtime / "content/telegram/channels/lordchrist-rich.json")
    monkeypatch.setattr(quiz, "BINDING_PATH", runtime / "content/telegram/channels/lordchrist-target-binding.json")
    monkeypatch.chdir(runtime)
    monkeypatch.setattr(receiver, "_require_state_origin", lambda _root: None)
    monkeypatch.setattr(receiver, "_now", lambda: now)
    profile = load_channel_profile(quiz.PROFILE_PATH)
    target = _target(runtime_release, now)
    monkeypatch.setattr(receiver, "_preflight_release_target", lambda *args: target)
    monkeypatch.setenv(profile.bot_token_env, "offline-test-token")
    monkeypatch.setattr(cli, "_token", lambda _profile: "offline-test-token")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)

    requests: list[httpx.Request] = []

    def provider_error(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500, request=request)

    client = httpx.Client(transport=httpx.MockTransport(provider_error))
    real_send = transport.send_poll_once

    def mock_send(*args, **kwargs):
        return real_send(*args, client=client, **kwargs)

    monkeypatch.setattr(cli, "send_poll_once", mock_send)
    real_exact = cli._send_exact_payload

    def exact_at_envelope_time(*args, **kwargs):
        return real_exact(*args, now=target.checked_at_utc, **kwargs)

    monkeypatch.setattr(cli, "_send_exact_payload", exact_at_envelope_time)

    args = dict(
        series_id=series_id,
        publication_id=runtime_release.items[0].publication_id,
        release_digest=runtime_release.digest,
        source_main_sha=main_sha,
        confirm=f"PUBLISH-SLOT:@lordchrist:{series_id}:{runtime_release.items[0].publication_id}",
        state_checkout=state,
        run_id="12345",
        run_attempt="1",
        workflow_sha=main_sha,
        outcome_path=tmp_path / "receiver-outcome.json",
        dispatch_mode="manual",
    )
    try:
        outcome = receiver.dispatch_future_quiz(**args)
    finally:
        client.close()
    assert outcome.provider_effect == "may_exist"
    assert len(requests) == 1
    entry = load_ledger(ledger_path, runtime_release).entries[runtime_release.items[0].publication_id]
    assert entry.state == "unknown" and entry.provider_effect == "may_exist"
    evidence = state / "content/telegram/lordchrist/quiz-series-dispatches/12345-1"
    assert (evidence / "claim.json").is_file() and (evidence / "outcome.json").is_file()

    args["run_id"] = "12346"
    args["outcome_path"] = tmp_path / "receiver-outcome-2.json"
    with pytest.raises(ValueError):
        receiver.dispatch_future_quiz(**args)
    assert len(requests) == 1
