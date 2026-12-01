from __future__ import annotations

from datetime import datetime
from pathlib import Path

import httpx
import pytest

from video_channel_manager.lordchrist_rich_live_canary import (
    ATTACHMENT_NAMES,
    OWNING_ISSUE,
    PUBLICATION_ID,
    RELEASE_ID,
    _Archiver,
    _LordChristMultipartProvider,
    build_document,
    load_release,
    new_ledger,
    require_live_window,
)
from video_channel_manager.telegram_rich_provider import TelegramRichProviderTimeout, TelegramRichRequestTimeout

RELEASE_PATH = Path("content/telegram/lordchrist/rich-v1/live-canary-release-2026-08-18.json")
MODULE_PATH = Path("src/video_channel_manager/lordchrist_rich_live_canary.py")


def _input_media_identities(value: object) -> list[str]:
    identities: list[str] = []

    def walk(candidate: object) -> None:
        if isinstance(candidate, dict):
            identity = candidate.get("media")
            if isinstance(identity, str) and (identity.startswith("attach://") or identity.startswith("https://")):
                identities.append(identity)
            for child in candidate.values():
                walk(child)
        elif isinstance(candidate, list):
            for child in candidate:
                walk(child)

    walk(value)
    return identities


def _attachments() -> dict[str, tuple[str, bytes, str]]:
    return {
        "lc_calvin": ("john-calvin.jpg", b"\xff\xd8\xffCALVIN_BYTES", "image/jpeg"),
        "lc_spurgeon": ("charles-spurgeon.jpg", b"\xff\xd8\xffSPURGEON_BYTES", "image/jpeg"),
        "lc_tape": ("reel-to-reel.jpg", b"\xff\xd8\xffTAPE_BYTES", "image/jpeg"),
    }


def _rich_message() -> dict[str, object]:
    return {
        "blocks": [
            {"type": "photo", "photo": {"type": "photo", "media": "attach://lc_calvin"}},
            {"type": "photo", "photo": {"type": "photo", "media": "attach://lc_spurgeon"}},
            {"type": "photo", "photo": {"type": "photo", "media": "attach://lc_tape"}},
        ]
    }


def test_live_canary_release_is_one_exact_issue_bound_publication() -> None:
    release = load_release(RELEASE_PATH, Path("."))
    assert release["release_id"] == RELEASE_ID
    assert release["revision"] == "v2-pre-provider-refresh"
    assert release["owning_issue"] == OWNING_ISSUE == 473
    assert release["publication_id"] == PUBLICATION_ID == "lordchrist-rich-sermons-survive-century"
    assert release["approved"] is True
    assert release["max_combined_verified_per_day_moscow"] == 2
    assert release["max_rich_verified_per_day_moscow"] == 1
    assert "three-expository-patterns" not in RELEASE_PATH.read_text(encoding="utf-8")


def test_live_canary_renders_exact_three_photo_multipart_document_without_fallback() -> None:
    release = load_release(RELEASE_PATH, Path("."))
    document, render, article = build_document(Path("."), release)
    assert document.publication_id == PUBLICATION_ID
    assert document.target.channel_username == "@lordchrist"
    assert document.target.chat_id == -1001295216957
    assert document.target.bot_id == 8716602202
    assert document.target.bot_username == "preaching_mp3_bot"
    assert document.legacy_fallback is None
    assert "skip_entity_detection" not in document.input_rich_message
    assert [media.media_id for media in article.media] == ["media-calvin", "media-spurgeon", "media-tape"]
    assert [media.uri for media in article.media] == [
        "attach://lc_calvin",
        "attach://lc_spurgeon",
        "attach://lc_tape",
    ]
    assert len(document.provider_assigned_media_paths) == 3
    assert render.provider_assigned_media == ("media-calvin", "media-spurgeon", "media-tape")
    assert sum(block.get("type") == "photo" for block in document.input_rich_message["blocks"]) == 3
    assert sorted(_input_media_identities(document.input_rich_message)) == sorted(
        f"attach://{name}" for name in ATTACHMENT_NAMES.values()
    )
    assert not any(identity.startswith("https://") for identity in _input_media_identities(document.input_rich_message))


def test_multipart_provider_sends_exact_three_attachments_in_one_request() -> None:
    observed: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        body = request.content
        content_type = request.headers["content-type"]
        assert "multipart/form-data" in content_type
        assert b"-1001295216957" in body
        for name in ATTACHMENT_NAMES.values():
            assert f"attach://{name}".encode() in body
            assert f'name="{name}"'.encode() in body
        assert b"CALVIN_BYTES" in body
        assert b"SPURGEON_BYTES" in body
        assert b"TAPE_BYTES" in body
        return httpx.Response(400, json={"ok": False, "error_code": 400, "description": "test rejection"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = _LordChristMultipartProvider(token="test-token", http_client=client, attachments=_attachments())
    try:
        response = provider.send_rich_message(
            chat_id=-1001295216957,
            rich_message=_rich_message(),
            timeout=TelegramRichRequestTimeout(),
        )
    finally:
        provider.close()
    assert response.status_code == 400
    assert response.body == {"ok": False, "error_code": 400, "description": "test rejection"}
    assert len(observed) == 1


def test_multipart_provider_rejects_wrong_attachment_reference_before_dispatch() -> None:
    observed: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        return httpx.Response(200, json={"ok": True})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = _LordChristMultipartProvider(token="test-token", http_client=client, attachments=_attachments())
    wrong = _rich_message()
    blocks = wrong["blocks"]
    assert isinstance(blocks, list)
    photo = blocks[-1]
    assert isinstance(photo, dict)
    media = photo["photo"]
    assert isinstance(media, dict)
    media["media"] = "attach://wrong_tape"
    try:
        with pytest.raises(ValueError, match="attachment references"):
            provider.send_rich_message(
                chat_id=-1001295216957,
                rich_message=wrong,
                timeout=TelegramRichRequestTimeout(),
            )
    finally:
        provider.close()
    assert observed == []


def test_multipart_provider_read_timeout_is_ambiguous_and_single_attempt() -> None:
    observed: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        observed.append(request)
        raise httpx.ReadTimeout("response lost after dispatch", request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    provider = _LordChristMultipartProvider(token="test-token", http_client=client, attachments=_attachments())
    try:
        with pytest.raises(TelegramRichProviderTimeout) as exc_info:
            provider.send_rich_message(
                chat_id=-1001295216957,
                rich_message=_rich_message(),
                timeout=TelegramRichRequestTimeout(),
            )
    finally:
        provider.close()
    assert exc_info.value.request_may_have_been_dispatched is True
    assert len(observed) == 1


def test_rich_outcome_archiver_rejects_wrong_digest_before_terminal_commit(tmp_path: Path) -> None:
    archiver = _Archiver(tmp_path / "provider-outcome.json")
    with pytest.raises(ValueError, match="archive digest mismatch"):
        archiver.archive(b'{"provider_effect":"verified"}', outcome_sha256="sha256:" + "0" * 64)


def test_live_canary_window_is_exact_and_expires_fail_closed() -> None:
    release = load_release(RELEASE_PATH, Path("."))
    require_live_window(release, datetime.fromisoformat("2026-08-18T23:30:00+03:00"))
    require_live_window(release, datetime.fromisoformat("2026-08-19T01:30:00+03:00"))
    with pytest.raises(ValueError, match="authorization window"):
        require_live_window(release, datetime.fromisoformat("2026-08-18T23:29:59+03:00"))
    with pytest.raises(ValueError, match="authorization window"):
        require_live_window(release, datetime.fromisoformat("2026-08-19T01:30:01+03:00"))


def test_new_live_canary_ledger_is_pending_and_non_retryable_states_are_named() -> None:
    release = load_release(RELEASE_PATH, Path("."))
    ledger = new_ledger(release)
    entry = ledger["entries"][PUBLICATION_ID]
    assert entry["state"] == "pending"
    assert entry["provider_effect"] == "impossible"
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert 'entry["state"] in {"intent", "may_exist", "failed_no_effect"}' in source
    assert '"automatic_retry_allowed": False' in source
    assert '"blind_retry_allowed": False' in source
    assert '"fallback_allowed": False' in source
    assert '"delivery_mode": "multipart-attach"' in source
    assert "publish_rich_once(" in source
    assert "sendMessage" not in source


def test_lordchrist_rich_live_canary_offline_lifecycle_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import json
    from datetime import UTC

    import video_channel_manager.lordchrist_rich_live_canary as canary
    from video_channel_manager.telegram_multichannel_transport import GenericTargetProof
    from video_channel_manager.telegram_rich_provider import TelegramRichProviderResponse

    root = Path(".")
    release = load_release(RELEASE_PATH, root)

    # Pin require_live_window so offline lifecycle runs inside the exact canary window
    window_time = datetime.fromisoformat("2026-08-19T00:00:00+03:00")
    orig_require_window = canary.require_live_window
    monkeypatch.setattr(
        canary,
        "require_live_window",
        lambda rel, now=None: orig_require_window(rel, window_time if now is None else now),
    )

    # Set up clean state_root with no same-Moscow-day publications
    state_root = tmp_path / "state_root"
    (state_root / "content/telegram/lordchrist").mkdir(parents=True)
    (state_root / "content/telegram/lordchrist/publication-ledger.json").write_text(
        json.dumps(
            {
                "entries": {
                    "p1": {
                        "state": "published",
                        "provider_effect": "verified",
                        "published_at_utc": "2026-08-10T10:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        canary,
        "require_no_cross_track_unresolved_effects",
        lambda **_kw: {"clear": True},
    )

    ledger_path = tmp_path / "rich-ledger.json"

    # 1. CLI preview & ensure-ledger & guard & status
    assert canary.main(["preview", "--release", str(RELEASE_PATH), "--root", str(root)]) == 0
    preview_payload = json.loads(capsys.readouterr().out)
    assert preview_payload["publication_id"] == PUBLICATION_ID
    assert preview_payload["provider_write_performed"] is False

    assert (
        canary.main(
            [
                "ensure-ledger",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--ledger",
                str(ledger_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["state"] == "pending"

    assert (
        canary.main(
            [
                "guard",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--ledger",
                str(ledger_path),
                "--state-root",
                str(state_root),
            ]
        )
        == 0
    )
    guard_payload = json.loads(capsys.readouterr().out)
    assert guard_payload["combined_verified_today"] == 0

    assert (
        canary.main(
            [
                "status",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--ledger",
                str(ledger_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["state"] == "pending"

    # 2. Mock _LordChristMediaReader.fetch for deterministic offline JPEG bytes
    monkeypatch.setattr(
        canary._LordChristMediaReader,
        "fetch",
        lambda _self, url: (200, "image/jpeg", b"\xff\xd8\xff" + url.encode("utf-8")),
    )
    media_proof_path = tmp_path / "media-proof.json"
    assert (
        canary.main(
            [
                "media-proof",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--output",
                str(media_proof_path),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert (
        canary.main(
            [
                "media-proof",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--expected",
                str(media_proof_path),
                "--output",
                str(media_proof_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 3. Synthesize valid offline GenericTargetProof and test preflight CLI via stubbed run_preflight
    document, _render, _article = build_document(root, release)
    target_proof = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="lord-god-strength",
        channel_username=document.target.channel_username,
        profile_sha256=document.target.profile_sha256,
        bot_id=document.target.bot_id,
        bot_username=document.target.bot_username,
        chat_id=document.target.chat_id,
        chat_username="lordchrist",
        chat_title="LordChrist",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=datetime.now(tz=UTC),
    )
    target_proof_path = tmp_path / "target-proof.json"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "fake-offline-token")
    monkeypatch.setattr(canary, "run_preflight", lambda *_a, **_kw: target_proof)
    assert (
        canary.main(
            [
                "preflight",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--output",
                str(target_proof_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 4. Prepare durable intent via CLI
    intent_path = tmp_path / "intent.json"
    assert (
        canary.main(
            [
                "prepare",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--ledger",
                str(ledger_path),
                "--state-root",
                str(state_root),
                "--target-proof",
                str(target_proof_path),
                "--media-proof",
                str(media_proof_path),
                "--github-repository",
                canary.REPOSITORY,
                "--github-sha",
                "a" * 40,
                "--run-id",
                "12345",
                "--run-attempt",
                "1",
                "--intent-output",
                str(intent_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Guard now fails closed on unresolved "intent" state
    with pytest.raises(ValueError, match="unresolved LordChrist rich canary state blocks writer"):
        canary.guard_state(root, state_root, release, canary.load_ledger(ledger_path, release))

    # 5. Offline send + apply across may_exist, verified, and failed_no_effect outcomes
    class StubRichProvider:
        def __init__(self, **_kw: object) -> None:
            return

        def get_me(self, **_kw: object) -> TelegramRichProviderResponse:
            return TelegramRichProviderResponse(
                status_code=200,
                body={
                    "ok": True,
                    "result": {
                        "id": document.target.bot_id,
                        "is_bot": True,
                        "username": document.target.bot_username,
                    },
                },
            )

        def send_rich_message(self, **_kw: object) -> TelegramRichProviderResponse:
            return TelegramRichProviderResponse(
                status_code=200,
                body={
                    "ok": True,
                    "result": {
                        "message_id": 777,
                        "chat": {
                            "id": document.target.chat_id,
                            "username": "lordchrist",
                            "type": "channel",
                        },
                    },
                },
            )

        def close(self) -> None:
            return

    monkeypatch.setattr(canary, "_LordChristMultipartProvider", StubRichProvider)
    outcome_path = tmp_path / "outcome.json"
    assert (
        canary.main(
            [
                "send",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--intent",
                str(intent_path),
                "--target-proof",
                str(target_proof_path),
                "--media-recheck",
                str(media_proof_path),
                "--outcome",
                str(outcome_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        canary.main(
            [
                "apply",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(root),
                "--ledger",
                str(ledger_path),
                "--intent",
                str(intent_path),
                "--outcome",
                str(outcome_path),
            ]
        )
        == 0
    )
    applied_entry = json.loads(capsys.readouterr().out)
    assert applied_entry["state"] == "may_exist"

    # Exercise apply branches for verified and failed_no_effect
    intent_obj = json.loads(intent_path.read_text(encoding="utf-8"))
    outcome_model = canary.TelegramRichProviderOutcome.model_validate_json(outcome_path.read_text(encoding="utf-8"))
    ledger_pub = new_ledger(release)
    ledger_pub["entries"][PUBLICATION_ID]["state"] = "intent"
    ledger_pub["entries"][PUBLICATION_ID]["document_sha256"] = intent_obj["document_sha256"]
    canary.apply(
        ledger_pub,
        intent_obj,
        outcome_model.model_copy(
            update={
                "provider_effect": "verified",
                "message_id": 777,
                "message_url": "https://t.me/lordchrist/777",
                "error": None,
            }
        ),
    )
    assert ledger_pub["entries"][PUBLICATION_ID]["state"] == "published"
    assert ledger_pub["entries"][PUBLICATION_ID]["message_id"] == 777

    ledger_fail = new_ledger(release)
    ledger_fail["entries"][PUBLICATION_ID]["state"] = "intent"
    ledger_fail["entries"][PUBLICATION_ID]["document_sha256"] = intent_obj["document_sha256"]
    canary.apply(
        ledger_fail,
        intent_obj,
        outcome_model.model_copy(update={"provider_effect": "impossible", "error": None}),
    )
    assert ledger_fail["entries"][PUBLICATION_ID]["state"] == "failed_no_effect"
