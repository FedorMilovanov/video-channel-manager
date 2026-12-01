from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

from typing import Any

import pytest

import video_channel_manager.telegram_cli as tcli
from video_channel_manager.telegram_presentation import CANONICAL_PRESENTATION_POLICY_PATH
from video_channel_manager.telegram_publisher import (
    TargetProof,
    TelegramApiError,
    initialize_ledger_file,
    load_queue,
)

ROOT = Path(__file__).resolve().parents[1]
QUEUE_PATH = ROOT / "content/telegram/lordchrist/verified-30-posts.json"
SHA40_A = "a" * 40
SHA40_B = "b" * 40
NOW = datetime(2026, 8, 8, 17, 0, tzinfo=UTC)


def _target(*, checked_at: datetime | None = None) -> TargetProof:
    return TargetProof(
        schema_name="video-channel-manager.telegram-target-proof",
        schema_version=2,
        bot_id=42,
        bot_username="lordchrist_publisher_bot",
        chat_id=-1001234567890,
        chat_username="lordchrist",
        chat_title="Господь Бог — Сила Моя",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=checked_at or datetime.now(UTC),
    )


def _invoke(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    queue_path: Path,
    ledger_path: Path,
    *args: str,
) -> tuple[int, dict[str, object]]:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_cli",
            "--queue",
            str(queue_path),
            "--ledger",
            str(ledger_path),
            "--presentation-policy",
            str(CANONICAL_PRESENTATION_POLICY_PATH),
            *args,
        ],
    )
    code = tcli.main()
    out = capsys.readouterr().out.strip()
    return code, json.loads(out)


def test_aware_datetime_and_token_helpers_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = tcli._aware_datetime("2026-08-08T17:00:00Z")
    assert parsed == NOW
    with pytest.raises(Exception, match="valid ISO 8601"):
        tcli._aware_datetime("not-iso")
    with pytest.raises(Exception, match="explicit timezone offset"):
        tcli._aware_datetime("2026-08-08T17:00:00")

    monkeypatch.delenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", raising=False)
    with pytest.raises(RuntimeError, match="missing LORDCHRIST_TELEGRAM_BOT_TOKEN"):
        tcli._token()
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "  synthetic-token  ")
    assert tcli._token() == "synthetic-token"


def test_initialize_validate_and_preview_commands_without_provider_access(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ledger_path = tmp_path / "ledger.json"

    # Bad confirmation fails closed before creating a ledger.
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_cli",
            "--queue",
            str(QUEUE_PATH),
            "--ledger",
            str(ledger_path),
            "initialize-ledger",
            "--confirm",
            "WRONG",
        ],
    )
    with pytest.raises(RuntimeError, match="exact confirmation"):
        tcli.main()
    assert not ledger_path.exists()

    code, init_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "initialize-ledger",
        "--confirm",
        tcli.INITIALIZE_CONFIRMATION,
    )
    assert code == 0
    assert init_payload["initialized"] is True
    assert init_payload["ledger_entries"] == 30

    monkeypatch.setattr(
        tcli,
        "_cross_track_guard",
        lambda _queue, _ledger: {"clear": True, "research_ledger_present": False},
    )
    code, val_payload = _invoke(monkeypatch, capsys, QUEUE_PATH, ledger_path, "validate")
    assert code == 0
    assert val_payload["valid"] is True
    assert val_payload["cross_track_provider_effects_clear"] is True

    code, prev_payload = _invoke(monkeypatch, capsys, QUEUE_PATH, ledger_path, "preview")
    assert code == 0
    assert isinstance(prev_payload["post"], dict)
    assert prev_payload["post"]["sequence"] == 1


def test_preflight_prepare_render_verify_send_and_resolve_flows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queue = load_queue(QUEUE_PATH)
    ledger_path = tmp_path / "ledger.json"
    initialize_ledger_file(ledger_path, queue)

    monkeypatch.setattr(
        tcli,
        "_cross_track_guard",
        lambda _queue, _ledger: {"clear": True, "research_ledger_present": False},
    )
    monkeypatch.setattr(tcli, "require_preflight_config", lambda *, queue_digest: None)
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "synthetic-token")

    # 1. Preflight failure returns exit code 4 with structured retry metadata.
    def fail_preflight(**kwargs: object) -> TargetProof:
        raise TelegramApiError(
            "rate limited",
            provider_effect="impossible",
            retryable=True,
            retry_after_seconds=12,
        )

    monkeypatch.setattr(tcli, "preflight_target", fail_preflight)
    proof_path = tmp_path / "target-proof.json"
    code, err_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "preflight",
        "--mode",
        "manual",
        "--expected-chat-id",
        "-1001234567890",
        "--expected-bot-id",
        "42",
        "--expected-bot-username",
        "lordchrist_publisher_bot",
        "--output",
        str(proof_path),
    )
    assert code == 4
    assert err_payload["preflight"] is False
    assert err_payload["retry_after_seconds"] == 12

    # 2. Preflight success persists TargetProof.
    monkeypatch.setattr(tcli, "preflight_target", lambda **kwargs: _target())
    code, ok_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "preflight",
        "--mode",
        "manual",
        "--expected-chat-id",
        "-1001234567890",
        "--expected-bot-id",
        "42",
        "--expected-bot-username",
        "lordchrist_publisher_bot",
        "--output",
        str(proof_path),
    )
    assert code == 0
    assert ok_payload["preflight"] is True
    assert proof_path.is_file()

    # 3. Prepare slot flag validation & non-envelope exit codes (3 vs 5).
    dispatch_path = tmp_path / "dispatch.json"
    for bad_args, err_match in (
        (
            [
                "prepare",
                "--mode",
                "scheduled",
                "--run-id",
                "1",
                "--run-attempt",
                "1",
                "--github-sha",
                SHA40_A,
                "--github-workflow-sha",
                SHA40_B,
                "--target-proof",
                str(proof_path),
                "--dispatch",
                str(dispatch_path),
            ],
            "requires exact --scheduled-slot",
        ),
        (
            [
                "prepare",
                "--mode",
                "manual",
                "--scheduled-slot",
                "morning",
                "--run-id",
                "1",
                "--run-attempt",
                "1",
                "--github-sha",
                SHA40_A,
                "--github-workflow-sha",
                SHA40_B,
                "--target-proof",
                str(proof_path),
                "--dispatch",
                str(dispatch_path),
            ],
            "must not carry --scheduled-slot",
        ),
    ):
        monkeypatch.setattr(
            sys,
            "argv",
            ["telegram_cli", "--queue", str(QUEUE_PATH), "--ledger", str(ledger_path), *bad_args],
        )
        with pytest.raises(RuntimeError, match=err_match):
            tcli.main()

    real_prepare = tcli.prepare_next
    monkeypatch.setattr(
        tcli,
        "prepare_next",
        lambda *a, **kw: SimpleNamespace(envelope=None, reason="strict queue blocked by unresolved item"),
    )
    code, blocked = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "prepare",
        "--mode",
        "manual",
        "--run-id",
        "1",
        "--run-attempt",
        "1",
        "--github-sha",
        SHA40_A,
        "--github-workflow-sha",
        SHA40_B,
        "--target-proof",
        str(proof_path),
        "--dispatch",
        str(dispatch_path),
    )
    assert code == 5
    assert blocked["prepared"] is False

    monkeypatch.setattr(
        tcli,
        "prepare_next",
        lambda *a, **kw: SimpleNamespace(envelope=None, reason="daily slot already consumed"),
    )
    code, not_due = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "prepare",
        "--mode",
        "manual",
        "--run-id",
        "1",
        "--run-attempt",
        "1",
        "--github-sha",
        SHA40_A,
        "--github-workflow-sha",
        SHA40_B,
        "--target-proof",
        str(proof_path),
        "--dispatch",
        str(dispatch_path),
    )
    assert code == 3
    assert not_due["prepared"] is False

    # 4. Real prepare -> render-dispatch -> verify-intent -> verify-rendered -> mocked send -> resolve.
    monkeypatch.setattr(tcli, "prepare_next", real_prepare)
    first_pub_id = queue.posts[0].publication_id
    code, prep_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "prepare",
        "--mode",
        "manual",
        "--expected-publication-id",
        first_pub_id,
        "--run-id",
        "101",
        "--run-attempt",
        "1",
        "--github-sha",
        SHA40_A,
        "--github-workflow-sha",
        SHA40_B,
        "--target-proof",
        str(proof_path),
        "--dispatch",
        str(dispatch_path),
    )
    assert code == 0
    assert prep_payload["prepared"] is True
    assert prep_payload["publication_id"] == first_pub_id

    rendered_path = tmp_path / "rendered.json"
    code, rend_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "render-dispatch",
        "--dispatch",
        str(dispatch_path),
        "--output",
        str(rendered_path),
    )
    assert code == 0
    assert rend_payload["rendered"] is True

    code, vi_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "verify-intent",
        "--dispatch",
        str(dispatch_path),
    )
    assert code == 0
    assert vi_payload["verified"] is True

    code, vr_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "verify-rendered",
        "--dispatch",
        str(dispatch_path),
        "--rendered",
        str(rendered_path),
    )
    assert code == 0
    assert vr_payload["verified"] is True

    # Mocked send returning unknown (exit 4) then resolve confirmed_absent (exit 0).
    monkeypatch.setattr(tcli, "require_execution_enabled", lambda **kwargs: None)

    def fake_dispatch_unknown(q: object, env: object, led: Any, **kwargs: object) -> Any:
        entry = led.entries[first_pub_id]
        entry.state = "unknown"
        entry.provider_effect = "may_exist"
        entry.last_error = "network timeout"
        return entry

    monkeypatch.setattr(tcli, "dispatch_prepared", fake_dispatch_unknown)
    code, send_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "send",
        "--dispatch",
        str(dispatch_path),
        "--rendered",
        str(rendered_path),
    )
    assert code == 4
    assert send_payload["state"] == "unknown"

    # Guard against --published-at-utc on non-confirmed_published resolution.
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "telegram_cli",
            "--queue",
            str(QUEUE_PATH),
            "--ledger",
            str(ledger_path),
            "resolve",
            "--publication-id",
            first_pub_id,
            "--resolution",
            "confirmed_absent",
            "--evidence-note",
            "Verified channel history shows message was never delivered.",
            "--resolved-by",
            "operator",
            "--published-at-utc",
            "2026-08-08T17:01:00Z",
        ],
    )
    with pytest.raises(RuntimeError, match="valid only with confirmed_published"):
        tcli.main()

    code, res_payload = _invoke(
        monkeypatch,
        capsys,
        QUEUE_PATH,
        ledger_path,
        "resolve",
        "--publication-id",
        first_pub_id,
        "--resolution",
        "confirmed_absent",
        "--evidence-note",
        "Verified channel history shows message was never delivered.",
        "--resolved-by",
        "operator",
    )
    assert code == 0
    assert res_payload["state"] == "pending"
    assert res_payload["provider_effect"] == "confirmed_absent"
