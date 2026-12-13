"""Offline sendAudio contract for the guarded generic Telegram publisher."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_audio import (
    GenericAudioPayload,
    render_audio_payload,
    send_audio_once,
)
from video_channel_manager.telegram_multichannel_cli import (
    _audio_intent_path,
    _persist_remote_audio_state,
    _recover_remote_audio_outcome,
    _register_audio_release,
    _require_current_audio_state,
    _state_git,
    _send_persisted_once,
    main,
)
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome
from video_channel_manager.telegram_multichannel_transport import (
    GenericSendReceipt,
    GenericTargetProof,
    TelegramApiError,
)
from video_channel_manager.telegram_multichannel_release import GenericReleaseItem, GenericReleaseQueue, save_release
from video_channel_manager.telegram_multichannel_state import (
    AudioHistoryBaseline,
    HistoricalAudioPost,
    audit_audio_history,
    audio_history_baseline_path,
    initialize_ledger,
    load_ledger,
    mark_published,
    prepare_next,
    require_audio_channel_admission,
    save_ledger,
)

from video_channel_manager.telegram_target_binding import load_target_binding

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "content/telegram/channels/milovi-cake.json"
NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
CHAT_ID = -1002215328390
CAPTION = '<b>Михаил Лермонтов</b> · <i>3:08</i>\n🎧 <a href="https://thelegendarypoet.ru/">Слушать</a>'


def _profile(authorized: bool = True):
    return load_channel_profile(PROFILE).model_copy(update={"provider_writes_authorized": authorized})


def _target(profile, checked_at=NOW):
    return GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=8716602202,
        bot_username="fixture_test_bot",
        chat_id=CHAT_ID,
        chat_username="MiloviCake",
        chat_title="Milovi Cake",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=checked_at,
    )


def _payload(
    profile,
    audio: bytes,
    *,
    publication_id: str = "milovi-test-audio-20261118",
    caption=CAPTION,
    thumb: bytes | None = None,
):
    props: dict[str, Any] = {}
    if thumb is not None:
        props = {
            "thumbnail_path": ".runtime/artwork.jpg",
            "thumbnail_sha256": "sha256:" + hashlib.sha256(thumb).hexdigest(),
            "thumbnail_byte_size": len(thumb),
            "thumbnail_filename": "artwork.jpg",
        }
    return render_audio_payload(
        profile,
        publication_id=publication_id,
        caption_html=caption,
        media_path=".runtime/test-song.mp3",
        media_sha256="sha256:" + hashlib.sha256(audio).hexdigest(),
        media_byte_size=len(audio),
        media_filename="original-song.mp3",
        title="Когда волнуется желтеющая нива",
        performer="The Legendary Poet",
        duration=188,
        **props,
    )


def _result(payload, **patch):
    base = {
        "message_id": 891,
        "chat": {"id": CHAT_ID, "username": "MiloviCake", "type": "channel"},
        "caption": payload.expected_plain_caption,
        "caption_entities": [x.model_dump(mode="json", exclude_none=True) for x in payload.expected_caption_entities],
        "audio": {
            "file_id": "original-audio-telegram-id",
            "mime_type": "audio/mpeg",
            "title": payload.title,
            "performer": payload.performer,
            "duration": 188,
        },
    }
    base.update(patch)
    return {"ok": True, "result": base}


def _files(tmp_path, monkeypatch, *, thumbnail: bool = True):
    monkeypatch.chdir(tmp_path)
    Path(".runtime").mkdir()
    audio = b"ID3" + b"\x07" * 1500
    thumb = b"\xff\xd8" + b"test-jpeg-bytes" + b"\xff\xd9" if thumbnail else None
    Path(".runtime/test-song.mp3").write_bytes(audio)
    if thumb is not None:
        Path(".runtime/artwork.jpg").write_bytes(thumb)
    return audio, thumb


def test_audio_payload_deterministic_and_release_union(tmp_path, monkeypatch):
    audio, thumb = _files(tmp_path, monkeypatch)
    profile = _profile(False)
    payload = _payload(profile, audio, thumb=thumb)
    assert payload == _payload(profile, audio, thumb=thumb)
    assert payload.media_sha256 == "sha256:" + hashlib.sha256(audio).hexdigest()
    item = GenericReleaseItem(
        sequence=1,
        publication_id=payload.publication_id,
        scheduled_at=NOW,
        source_sha256="sha256:" + "1" * 64,
        payload=payload.model_dump(mode="json"),
    )
    assert isinstance(item.payload, GenericAudioPayload)
    assert item.payload == payload


def test_send_audio_exact_single_multipart_and_html_entities(tmp_path, monkeypatch):
    audio, thumb = _files(tmp_path, monkeypatch)
    profile = _profile()
    payload = _payload(profile, audio, thumb=thumb)
    captured = []

    def handler(request):
        captured.append(request)
        return httpx.Response(200, request=request, json=_result(payload))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        receipt = send_audio_once(
            profile,
            _target(profile),
            payload,
            token="test-token",
            client=client,
            now=NOW,
        )
    assert receipt.provider_effect == "verified"
    assert receipt.message_id == 891
    assert len(captured) == 1
    assert captured[0].url.path.endswith("/bottest-token/sendAudio")
    body = captured[0].content
    for expected in [
        b"multipart/form-data",
        b"original-song.mp3",
        b"artwork.jpg",
        b"audio/mpeg",
        b"parse_mode",
        b"HTML",
        b"duration",
        b"188",
        CAPTION.encode("utf-8"),
        audio,
        thumb,
    ]:
        if expected == b"multipart/form-data":
            assert expected in captured[0].headers["content-type"].encode()
        else:
            assert expected in body


def test_unauthorized_profile_never_contacts_provider(tmp_path, monkeypatch):
    audio, thumb = _files(tmp_path, monkeypatch)
    profile = _profile(False)
    payload = _payload(profile, audio, thumb=thumb)
    called = []

    def _unexpected_request(req: httpx.Request) -> httpx.Response:
        called.append(req)
        raise AssertionError("unexpected HTTP request")

    with httpx.Client(transport=httpx.MockTransport(_unexpected_request)) as client:
        with pytest.raises(ValueError, match="not authorized"):
            send_audio_once(profile, _target(profile), payload, token="test", client=client, now=NOW)
    assert not called


def test_rejects_stale_target_without_provider_call(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    with pytest.raises(ValueError, match="stale"):
        send_audio_once(
            profile,
            _target(profile, NOW - timedelta(hours=3)),
            payload,
            token="test",
            now=NOW,
        )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda payload: {"caption": "подменённые слова"},
        lambda payload: {"chat": {"id": CHAT_ID - 1, "username": "MiloviCake", "type": "channel"}},
        lambda payload: {"caption_entities": []},
        lambda payload: {"audio": {}},
        lambda payload: {"audio": {"file_id": "x", "mime_type": "video/mp4"}},
        lambda payload: {"audio": {"file_id": "x", "mime_type": "audio/mpeg", "title": "Wrong"}},
    ],
)
def test_ambiguous_provider_echo_is_may_exist_no_second_send(tmp_path, monkeypatch, mutate):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, request=request, json=_result(payload, **mutate(payload)))

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as error:
            send_audio_once(profile, _target(profile), payload, token="test", client=client, now=NOW)
    assert error.value.provider_effect == "may_exist"
    assert len(requests) == 1


def test_changed_media_digest_fails_before_dispatch(tmp_path, monkeypatch):
    audio, thumb = _files(tmp_path, monkeypatch)
    profile = _profile()
    payload = _payload(profile, audio, thumb=thumb)
    Path(".runtime/test-song.mp3").write_bytes(b"ID3bad-media")
    with pytest.raises(ValueError, match="byte-size"):
        send_audio_once(profile, _target(profile), payload, token="test", now=NOW)


def test_changed_thumbnail_digest_fails_before_dispatch(tmp_path, monkeypatch):
    audio, thumb = _files(tmp_path, monkeypatch)
    profile = _profile()
    payload = _payload(profile, audio, thumb=thumb)
    Path(".runtime/artwork.jpg").write_bytes(b"X" * len(thumb))
    with pytest.raises(ValueError, match="thumbnail SHA-256"):
        send_audio_once(profile, _target(profile), payload, token="test", now=NOW)


def test_tampered_caption_invalidates_frozen_payload(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    mutated = payload.model_dump(mode="json")
    mutated["caption_html"] = "<b>Подмена</b>"
    with pytest.raises(ValueError, match="caption"):
        GenericAudioPayload.model_validate(mutated)


@pytest.mark.parametrize(
    "media_path,media_filename",
    [
        ("../parent.mp3", "valid.mp3"),
        (".runtime/wrong.wav", "valid.mp3"),
        (".runtime/test-song.mp3", "wrong.wav"),
        ("C:/Users/test-song.mp3", "valid.mp3"),
        ("..\\escape.mp3", "valid.mp3"),
        ("C:\\Users\\test-song.mp3", "valid.mp3"),
    ],
)
def test_non_mp3_or_traversal_is_blocked(tmp_path, monkeypatch, media_path, media_filename):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    with pytest.raises(ValueError):
        render_audio_payload(
            profile,
            publication_id="milovi-test-audio-20261118",
            caption_html=CAPTION,
            media_path=media_path,
            media_sha256="sha256:" + hashlib.sha256(audio).hexdigest(),
            media_byte_size=len(audio),
            media_filename=media_filename,
            title="title",
            performer="artist",
            duration=188,
        )


def test_caption_limit_is_measured_after_html_parse(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    with pytest.raises(ValueError, match="1024"):
        _payload(profile, audio, caption="<b>" + "а" * 1025 + "</b>")


def test_provider_http_failure_never_retries(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(500, request=request, json={"ok": False, "description": "Internal Server Error"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError):
            send_audio_once(profile, _target(profile), payload, token="test", client=client, now=NOW)
    assert len(requests) == 1


def test_send_audio_once_read_timeout_is_one_ambiguous_attempt(tmp_path, monkeypatch):
    """After a request is dispatched, a lost response is may_exist and never replayed."""
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    dispatched = []

    def handler(request):
        dispatched.append(request)
        raise httpx.ReadTimeout("lost sendAudio provider response", request=request)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(TelegramApiError) as error:
            send_audio_once(profile, _target(profile), payload, token="test", client=client, now=NOW)
    assert error.value.provider_effect == "may_exist"
    assert error.value.retryable is False
    assert len(dispatched) == 1


def _history_release(profile, payload, release_id, *, scheduled_at=NOW):
    candidate = GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id=release_id,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256="sha256:" + "2" * 64,
        chat_id=CHAT_ID,
        bot_id=8716602202,
        bot_username="fixture_test_bot",
        items=(
            GenericReleaseItem(
                sequence=1,
                publication_id=payload.publication_id,
                scheduled_at=scheduled_at,
                source_sha256="sha256:" + "1" * 64,
                payload=payload,
            ),
        ),
    )
    return GenericReleaseQueue.model_validate(
        {
            **candidate.model_dump(),
            "release_authorized": True,
            "reviewed_candidate_sha256": candidate.candidate_digest(),
            "reviewed_by": "offline fixture",
            "reviewed_at": NOW,
        }
    )


def _history_message_release(profile):
    from video_channel_manager.telegram_multichannel_transport import render_message_payload

    message_payload = render_message_payload(
        profile,
        publication_id="milovi-message-20261118",
        html_text="A provider-inert message in the canonical audio history fixture.",
    )
    candidate = GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id="milovi-message-history",
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256="sha256:" + "2" * 64,
        chat_id=CHAT_ID,
        bot_id=8716602202,
        bot_username="fixture_test_bot",
        items=(
            GenericReleaseItem(
                sequence=1,
                publication_id=message_payload.publication_id,
                scheduled_at=NOW,
                source_sha256="sha256:" + "1" * 64,
                payload=message_payload,
            ),
        ),
    )
    return GenericReleaseQueue.model_validate(
        {
            **candidate.model_dump(),
            "release_authorized": True,
            "reviewed_candidate_sha256": candidate.candidate_digest(),
            "reviewed_by": "offline fixture",
            "reviewed_at": NOW,
        }
    )


def _published_audio_ledger(profile, release, *, message_id: int, published_at=NOW):
    ledger = initialize_ledger(release)
    item = release.items[0]
    target = _target(profile, published_at)
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id=str(message_id),
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=target,
        expected_publication_id=item.publication_id,
        now=published_at,
    )
    assert prepared.envelope is not None
    mark_published(
        ledger,
        prepared.envelope,
        GenericSendReceipt(
            schema_name="video-channel-manager.telegram-generic-send-receipt",
            schema_version=1,
            project_key=release.project_key,
            publication_id=item.publication_id,
            provider_payload_sha256=item.payload.provider_payload_sha256,
            chat_id=target.chat_id,
            chat_username=target.chat_username,
            message_id=message_id,
            message_url=f"https://t.me/{target.chat_username}/{message_id}",
            verified_at_utc=published_at,
        ),
    )
    return ledger


def test_audio_history_matches_bytes_despite_different_release_and_caption(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    original = _payload(profile, audio)
    revised = _payload(profile, audio, caption="<b>Другая подпись</b>")
    historical = _history_release(profile, original, "milovi-old-audio")
    candidate = _history_release(profile, revised, "milovi-new-audio")
    ledger = initialize_ledger(historical)
    assert original.provider_payload_sha256 != revised.provider_payload_sha256
    assert audit_audio_history(candidate, revised.publication_id, ((historical, ledger),)) == ()
    prepared = prepare_next(
        profile,
        historical,
        ledger,
        run_id="123",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=_target(profile),
        expected_publication_id=original.publication_id,
        now=NOW,
    )
    assert prepared.envelope is not None
    matches = audit_audio_history(candidate, revised.publication_id, ((historical, ledger),))
    assert len(matches) == 1
    assert matches[0].release_id == historical.release_id
    assert matches[0].provider_effect == "may_exist"
    assert matches[0].media_sha256 == revised.media_sha256
    different = _history_release(profile, _payload(profile, audio + b"x"), "milovi-different-audio")
    assert audit_audio_history(different, revised.publication_id, ((historical, ledger),)) == ()


def test_audio_history_rejects_wrong_ledger_channel_and_repeated_release(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    historical = _history_release(profile, payload, "milovi-old-audio")
    candidate = _history_release(profile, payload, "milovi-new-audio")
    ledger = initialize_ledger(historical)
    with pytest.raises(ValueError, match="ledger identity differs"):
        audit_audio_history(candidate, payload.publication_id, ((historical, initialize_ledger(candidate)),))
    foreign = candidate.model_copy(update={"chat_id": -1001234567890})
    with pytest.raises(ValueError, match="exact candidate channel"):
        audit_audio_history(foreign, payload.publication_id, ((historical, ledger),))
    with pytest.raises(ValueError, match="repeated release identity"):
        audit_audio_history(candidate, payload.publication_id, ((historical, ledger), (historical, ledger)))


def test_audio_history_requires_exact_candidate_and_authorized_history():
    profile = _profile()
    payload = _payload(profile, b"ID3 offline history fixture")
    historical = _history_release(profile, payload, "milovi-audio-history-authority")
    candidate = _history_release(profile, payload, "milovi-audio-history-candidate")
    ledger = initialize_ledger(historical)

    with pytest.raises(ValueError, match="exact audio publication"):
        audit_audio_history(candidate, "milovi-unknown-publication", ((historical, ledger),))
    unbound = candidate.model_copy(update={"target_binding_sha256": None})
    with pytest.raises(ValueError, match="exact bound Telegram channel"):
        audit_audio_history(unbound, payload.publication_id, ((historical, ledger),))
    unreviewed = historical.model_copy(update={"release_authorized": False})
    with pytest.raises(ValueError, match="authorized immutable releases"):
        audit_audio_history(candidate, payload.publication_id, ((unreviewed, ledger),))


def test_audio_history_rejects_wrong_effect_channel_and_ignores_other_media_kinds():
    profile = _profile()
    payload = _payload(profile, b"ID3 offline history fixture")
    historical = _history_release(profile, payload, "milovi-audio-history-routing")
    candidate = _history_release(profile, payload, "milovi-audio-history-routing-candidate")
    ledger = initialize_ledger(historical)
    prepared = prepare_next(
        profile,
        historical,
        ledger,
        run_id="123",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=_target(profile),
        expected_publication_id=payload.publication_id,
        now=NOW,
    )
    assert prepared.envelope is not None
    ledger.entries[payload.publication_id].actual_chat_id = CHAT_ID - 1
    with pytest.raises(ValueError, match="ledger effect differs from the exact channel"):
        audit_audio_history(candidate, payload.publication_id, ((historical, ledger),))

    other_kind = _history_message_release(profile)
    assert (
        audit_audio_history(
            candidate,
            payload.publication_id,
            ((other_kind, initialize_ledger(other_kind)),),
        )
        == ()
    )


def _save_audio_state(root, release, ledger):
    directory = root / release.release_id
    directory.mkdir(parents=True)
    save_release(directory / "release.json", release)
    ledger_path = directory / "ledger.json"
    save_ledger(ledger_path, ledger)
    baseline_path = audio_history_baseline_path(ledger_path)
    if not baseline_path.exists():
        baseline = AudioHistoryBaseline(
            schema_name="video-channel-manager.telegram-audio-history-baseline",
            schema_version=1,
            project_key=release.project_key,
            channel_username=release.channel_username,
            profile_sha256=release.profile_sha256,
            chat_id=CHAT_ID,
            cutover_utc=NOW - timedelta(days=1),
            reviewed_at_utc=NOW - timedelta(days=1),
            reviewed_by="offline fixture",
            source_evidence_sha256="sha256:" + "a" * 64,
            posts=(),
        )
        baseline_path.write_text(baseline.model_dump_json(), encoding="utf-8")
    return ledger_path


@pytest.mark.parametrize("same_audio", [True, False])
def test_canonical_audio_history_blocks_other_unresolved_release(tmp_path, monkeypatch, same_audio):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    original = _payload(profile, audio)
    revised = _payload(profile, audio if same_audio else audio + b"x")
    historical = _history_release(profile, original, "milovi-old-audio")
    candidate = _history_release(profile, revised, "milovi-new-audio")
    root = tmp_path / profile.project_key / "audio-releases"
    old_ledger = initialize_ledger(historical)
    new_ledger = initialize_ledger(candidate)
    old_path = _save_audio_state(root, historical, old_ledger)
    new_path = _save_audio_state(root, candidate, new_ledger)
    require_audio_channel_admission(candidate, new_path, revised.publication_id, now=NOW)

    prepared = prepare_next(
        profile,
        historical,
        old_ledger,
        run_id="123",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=_target(profile),
        expected_publication_id=original.publication_id,
        now=NOW,
    )
    assert prepared.envelope is not None
    save_ledger(old_path, old_ledger)
    require_audio_channel_admission(
        historical,
        old_path,
        original.publication_id,
        current_intent_id=prepared.envelope.intent_id,
        now=NOW,
    )
    with pytest.raises(ValueError, match=r"already published|unresolved channel"):
        require_audio_channel_admission(candidate, new_path, revised.publication_id, now=NOW)


def test_audio_admission_rejects_incomplete_state_checkout(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-new-audio")
    root = tmp_path / profile.project_key / "audio-releases"
    ledger_path = _save_audio_state(root, release, initialize_ledger(release))
    with pytest.raises(ValueError, match="exact audio publication"):
        require_audio_channel_admission(release, ledger_path, "milovi-missing-audio", now=NOW)
    (root / "missing-release").mkdir()
    with pytest.raises(ValueError, match="invalid Telegram release"):
        require_audio_channel_admission(release, ledger_path, payload.publication_id, now=NOW)
    with pytest.raises(ValueError, match="canonical channel"):
        require_audio_channel_admission(release, tmp_path / "ledger.json", payload.publication_id, now=NOW)


def test_audio_history_baseline_loader_rejects_symlink_and_future_review(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-baseline-guards")
    path = _save_audio_state(tmp_path / profile.project_key / "audio-releases", release, initialize_ledger(release))
    baseline_path = audio_history_baseline_path(path)
    baseline = AudioHistoryBaseline.model_validate_json(baseline_path.read_text(encoding="utf-8"))
    external = tmp_path / "reviewed-baseline.json"
    external.write_text(baseline.model_dump_json(), encoding="utf-8")
    baseline_path.unlink()
    baseline_path.symlink_to(external)
    with pytest.raises(ValueError, match="must not be a symlink"):
        require_audio_channel_admission(release, path, payload.publication_id, now=NOW)

    baseline_path.unlink()
    future_review = baseline.model_copy(update={"reviewed_at_utc": NOW + timedelta(minutes=1)})
    baseline_path.write_text(future_review.model_dump_json(), encoding="utf-8")
    with pytest.raises(ValueError, match="baseline differs from exact channel or review time"):
        require_audio_channel_admission(release, path, payload.publication_id, now=NOW)


@pytest.mark.parametrize(
    ("scenario", "message"),
    [
        ("unexpected_file", "unexpected entry"),
        ("symlink", "unexpected entry"),
        ("release_identity", "directory differs from immutable release identity"),
        ("non_audio", "cannot contain a non-audio release"),
        ("missing_current", "does not contain the exact current release"),
    ],
)
def test_audio_admission_requires_exact_canonical_release_tree(tmp_path, monkeypatch, scenario, message):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-tree-current")
    root = tmp_path / profile.project_key / "audio-releases"
    current_path = _save_audio_state(root, release, initialize_ledger(release))

    if scenario == "unexpected_file":
        (root / "stray.txt").write_text("not a release directory", encoding="utf-8")
    elif scenario == "symlink":
        (root / "linked-release").symlink_to(current_path.parent, target_is_directory=True)
    elif scenario == "release_identity":
        wrong_release = _history_release(profile, _payload(profile, audio + b"x"), "declared-release")
        wrong_dir = root / "directory-name"
        wrong_dir.mkdir()
        save_release(wrong_dir / "release.json", wrong_release)
        save_ledger(wrong_dir / "ledger.json", initialize_ledger(wrong_release))
    elif scenario == "non_audio":
        message_release = _history_message_release(profile)
        message_dir = root / message_release.release_id
        message_dir.mkdir()
        save_release(message_dir / "release.json", message_release)
        save_ledger(message_dir / "ledger.json", initialize_ledger(message_release))
    else:
        current_path.parent.rename(tmp_path / "removed-current-release")

    with pytest.raises(ValueError, match=message):
        require_audio_channel_admission(release, current_path, payload.publication_id, now=NOW)


def _git(directory: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.longpaths=true", "-C", str(directory), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.mark.parametrize(
    ("race_after_check", "failure_mode"),
    [(False, None), (True, None), (False, "before_commit"), (False, "before_push"), (False, "after_push")],
)
def test_remote_audio_claim_allows_only_one_sender(tmp_path, monkeypatch, race_after_check, failure_mode):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-new-audio")
    ledger = initialize_ledger(release)
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id="123",
        run_attempt="1",
        github_sha="1" * 40,
        github_workflow_sha="2" * 40,
        mode="manual",
        target=_target(profile),
        expected_publication_id=payload.publication_id,
        now=NOW,
    )
    assert prepared.envelope is not None
    envelope = prepared.envelope
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    first = tmp_path / "first"
    first.mkdir()
    _git(first, "init", "-b", profile.state_branch)
    _git(first, "config", "core.autocrlf", "false")
    _git(first, "config", "user.name", "test")
    _git(first, "config", "user.email", "test@example.invalid")
    path = _save_audio_state(first / "content/telegram" / profile.project_key / "audio-releases", release, ledger)
    relative = path.relative_to(first)
    intent = _audio_intent_path(path, envelope)
    intent.parent.mkdir()
    intent.write_text(envelope.model_dump_json(), encoding="utf-8")
    _git(first, "add", ".")
    _git(first, "commit", "-m", "persist exact intent")
    _git(first, "remote", "add", "origin", str(remote))
    _git(first, "push", "origin", f"HEAD:refs/heads/{profile.state_branch}")
    second = tmp_path / "second"
    _git(tmp_path, "clone", "-b", profile.state_branch, str(remote), str(second))
    calls = []

    def send(*args):
        calls.append(args)
        return GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=envelope.publication_id,
            provider_payload_sha256=envelope.provider_payload_sha256,
            intent_id=envelope.intent_id,
            provider_effect="may_exist",
            error="offline ambiguous effect",
        )

    # Use an isolated local bare Git repository, never a live provider.
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_state_origin", lambda root: None)
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli._require_current_main_before_dispatch", lambda: None
    )
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", send)

    def winner():
        return _send_persisted_once(profile, release, path, envelope, tmp_path / "first-outcome.json")

    if race_after_check:

        def race(profile_arg, ledger_arg):
            root = _require_current_audio_state(profile_arg, ledger_arg)
            if root == second:
                assert winner().provider_effect == "may_exist"
            return root

        monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_current_audio_state", race)
    elif failure_mode is not None:

        def interrupted_commit(root, profile_arg, phase, *paths):
            if phase == "outcome" and failure_mode == "before_commit":
                raise ValueError("simulated Git interruption")
            return _persist_remote_audio_state(root, profile_arg, phase, *paths)

        def interrupted_git(root, *args):
            if args[0] == "push" and "Record Telegram audio outcome " in _state_git(root, "log", "-1", "--format=%s"):
                if failure_mode == "before_push":
                    raise ValueError("simulated Git interruption")
                if failure_mode == "after_push":
                    _state_git(root, *args)
                    raise ValueError("simulated Git interruption")
            return _state_git(root, *args)

        with monkeypatch.context() as patch:
            patch.setattr(
                "video_channel_manager.telegram_multichannel_cli._persist_remote_audio_state", interrupted_commit
            )
            patch.setattr("video_channel_manager.telegram_multichannel_cli._state_git", interrupted_git)
            with pytest.raises(ValueError, match="simulated Git interruption"):
                winner()
        assert not (tmp_path / "first-outcome.json").exists()
        assert len(calls) == 1
        # Recovery remains possible with provider writes disabled and no sender.
        disabled = profile.model_copy(update={"provider_writes_authorized": False})
        assert _recover_remote_audio_outcome(disabled, release, path, envelope).provider_effect == "may_exist"
        recovered_head = _git(first, "rev-parse", "HEAD")
        assert _recover_remote_audio_outcome(disabled, release, path, envelope).provider_effect == "may_exist"
        assert _git(first, "rev-parse", "HEAD") == recovered_head
        assert len(calls) == 1
    else:
        assert winner().provider_effect == "may_exist"

    with pytest.raises(ValueError, match=r"not the exact current remote state|Git push failed"):
        _send_persisted_once(profile, release, second / relative, envelope, tmp_path / "second-outcome.json")
    assert len(calls) == 1
    assert not (tmp_path / "second-outcome.json").exists()

    fresh = tmp_path / "fresh"
    _git(tmp_path, "clone", "-b", profile.state_branch, str(remote), str(fresh))
    final = load_ledger(fresh / relative, release)
    assert final.entries[envelope.publication_id].state == "unknown"
    archived = _audio_intent_path(fresh / relative, envelope)
    assert archived.is_file()
    result = archived.parent.parent / ".ledger.json.dispatch-claims" / (archived.stem + ".outcome.json")
    outcome = GenericProviderOutcome.model_validate_json(result.read_text(encoding="utf-8"))
    assert outcome.provider_effect == "may_exist"
    with pytest.raises(ValueError, match="conservative dispatching state"):
        _send_persisted_once(profile, release, fresh / relative, envelope, tmp_path / "fresh-outcome.json")
    assert len(calls) == 1


@pytest.mark.parametrize("scenario", ["verified", "wrong_id", "disabled", "inside_state"])
def test_publish_audio_command_uses_single_durable_executor(tmp_path, monkeypatch, scenario):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile(scenario != "disabled")
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-command-audio")
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    state = tmp_path / "state"
    state.mkdir()
    _git(state, "init", "-b", profile.state_branch)
    _git(state, "config", "user.name", "test")
    _git(state, "config", "user.email", "test@example.invalid")
    path = _save_audio_state(
        state / "content/telegram" / profile.project_key / "audio-releases",
        release,
        initialize_ledger(release),
    )
    _git(state, "add", ".")
    _git(state, "commit", "-m", "initialize authorized release")
    _git(state, "remote", "add", "origin", str(remote))
    _git(state, "push", "origin", f"HEAD:refs/heads/{profile.state_branch}")
    base = _git(state, "rev-parse", "HEAD")
    profile_path = tmp_path / "profile.json"
    profile_path.write_text(profile.model_dump_json(), encoding="utf-8")
    binding = tmp_path / "binding.json"
    calls = []
    checks = []

    def preflight(profile_arg, release_arg, binding_arg):
        checks.append(binding_arg)
        assert profile_arg == profile and release_arg == release
        return _target(profile)

    def handler(request):
        calls.append(request)
        return httpx.Response(200, request=request, json=_result(payload))

    def send(profile_arg, target, payload_arg, *, token, now=None):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return send_audio_once(profile_arg, target, payload_arg, token=token, client=client, now=NOW)

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_state_origin", lambda root: None)
    monkeypatch.setattr(
        "video_channel_manager.telegram_multichannel_cli._require_current_main_before_dispatch", lambda: None
    )
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._preflight_release_target", preflight)
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.send_audio_once", send)
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_state.utc_now", lambda: NOW)
    monkeypatch.setenv(profile.bot_token_env, "offline-test")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)
    for key, value in (
        ("GITHUB_RUN_ID", "123"),
        ("GITHUB_RUN_ATTEMPT", "1"),
        ("GITHUB_SHA", "1" * 40),
        ("GITHUB_WORKFLOW_SHA", "2" * 40),
    ):
        monkeypatch.setenv(key, value)
    output = state / "outcome.json" if scenario == "inside_state" else tmp_path / "outcome.json"
    args = [
        "telegram_multichannel_cli",
        "publish-audio",
        "--profile",
        str(profile_path),
        "--release",
        str(path.parent / "release.json"),
        "--ledger",
        str(path),
        "--binding",
        str(binding),
        "--publication-id",
        "wrong-publication" if scenario == "wrong_id" else payload.publication_id,
        "--outcome-output",
        str(output),
    ]
    monkeypatch.setattr(sys, "argv", args)
    if scenario != "verified":
        with pytest.raises(ValueError, match=r"exact strict-next|write-disabled|outside the durable"):
            main()
        assert not checks and not calls and not output.exists()
        assert _git(state, "rev-parse", "HEAD") == base
        return

    assert main() == 0
    assert len(checks) == len(calls) == 1
    result = GenericProviderOutcome.model_validate_json(output.read_text(encoding="utf-8"))
    assert result.provider_effect == "verified"
    assert result.receipt is not None and result.receipt.message_id == 891
    assert _git(state, "rev-list", "--count", f"{base}..HEAD") == "3"
    assert _git(state, "rev-parse", "HEAD") == _git(remote, "rev-parse", profile.state_branch)
    assert load_ledger(path, release).entries[payload.publication_id].state == "published"
    assert main() == 3
    assert len(checks) == len(calls) == 1


@pytest.mark.parametrize("scenario", ["missing", "foreign", "duplicate", "daily_limit", "different"])
def test_reviewed_pre_cutover_audio_history_admission(tmp_path, monkeypatch, scenario):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-baseline-audio")
    path = _save_audio_state(tmp_path / profile.project_key / "audio-releases", release, initialize_ledger(release))
    baseline_path = audio_history_baseline_path(path)
    baseline = AudioHistoryBaseline.model_validate_json(baseline_path.read_text(encoding="utf-8"))
    if scenario == "missing":
        baseline_path.unlink()
        expected = "baseline missing"
    elif scenario == "foreign":
        baseline = baseline.model_copy(update={"chat_id": CHAT_ID - 1})
        expected = "differs from exact channel"
    else:
        same = scenario == "duplicate"
        published = NOW - timedelta(hours=2) if scenario == "daily_limit" else NOW - timedelta(days=2)
        baseline = baseline.model_copy(
            update={
                "cutover_utc": NOW - timedelta(hours=1),
                "reviewed_at_utc": NOW,
                "posts": tuple(
                    HistoricalAudioPost(
                        message_id=123 + index,
                        media_sha256=payload.media_sha256 if same else "sha256:" + "b" * 64,
                        published_at_utc=published,
                    )
                    for index in range(release.daily_verified_limit if scenario == "daily_limit" else 1)
                ),
            }
        )
        expected = "pre-cutover" if same else "daily verified limit"
    if scenario != "missing":
        baseline_path.write_text(baseline.model_dump_json(), encoding="utf-8")
    if scenario == "different":
        require_audio_channel_admission(release, path, payload.publication_id, now=NOW)
    else:
        with pytest.raises(ValueError, match=expected):
            require_audio_channel_admission(release, path, payload.publication_id, now=NOW)


@pytest.mark.parametrize("scenario", ["registered", "missing_baseline", "unreviewed", "wrong_binding"])
def test_register_audio_release_without_provider_access(tmp_path, monkeypatch, scenario):
    profile = _profile(False)
    binding_path = ROOT / "content/telegram/channels/milovi-cake-target-binding.json"
    binding = load_target_binding(binding_path, profile)
    payload = _payload(profile, b"ID3 fixture")
    release = _history_release(profile, payload, "milovi-registration")
    candidate = release.model_copy(
        update={
            "release_authorized": False,
            "reviewed_candidate_sha256": None,
            "reviewed_by": None,
            "reviewed_at": None,
            "target_binding_sha256": binding.digest if scenario != "wrong_binding" else "sha256:" + "f" * 64,
            "bot_username": binding.bot_username,
        }
    )
    release = (
        candidate
        if scenario == "unreviewed"
        else GenericReleaseQueue.model_validate(
            {
                **candidate.model_dump(),
                "release_authorized": True,
                "reviewed_candidate_sha256": candidate.candidate_digest(),
                "reviewed_by": "offline fixture",
                "reviewed_at": NOW,
            }
        )
    )
    remote = tmp_path / "remote.git"
    remote.mkdir()
    _git(remote, "init", "--bare")
    state = tmp_path / "state"
    state.mkdir()
    _git(state, "init", "-b", profile.state_branch)
    _git(state, "config", "user.name", "test")
    _git(state, "config", "user.email", "test@example.invalid")
    directory = state / "content/telegram" / profile.project_key
    directory.mkdir(parents=True)
    (state / "README.md").write_text("offline state", encoding="utf-8")
    baseline = AudioHistoryBaseline(
        schema_name="video-channel-manager.telegram-audio-history-baseline",
        schema_version=1,
        project_key=release.project_key,
        channel_username=release.channel_username,
        profile_sha256=release.profile_sha256,
        chat_id=CHAT_ID,
        cutover_utc=NOW - timedelta(days=1),
        reviewed_at_utc=NOW - timedelta(days=1),
        reviewed_by="offline fixture",
        source_evidence_sha256="sha256:" + "a" * 64,
        posts=(),
    )
    if scenario != "missing_baseline":
        (directory / "audio-history-baseline.json").write_text(baseline.model_dump_json(), encoding="utf-8")
    _git(state, "add", ".")
    _git(state, "commit", "-m", "reviewed baseline fixture")
    _git(state, "remote", "add", "origin", str(remote))
    _git(state, "push", "origin", f"HEAD:refs/heads/{profile.state_branch}")
    base = _git(state, "rev-parse", "HEAD")
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._require_state_origin", lambda root: None)

    def forbidden(*args, **kwargs):
        pytest.fail("registration must not contact Telegram")

    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli.preflight_channel", forbidden)
    monkeypatch.setattr("video_channel_manager.telegram_multichannel_cli._send_exact_payload", forbidden)
    if scenario != "registered":
        with pytest.raises(ValueError, match=r"tracked reviewed|exact authorized|exact pinned"):
            _register_audio_release(profile, release, binding_path, state)
        assert _git(state, "rev-parse", "HEAD") == base
        assert not (directory / "audio-releases").exists()
        return
    path, created = _register_audio_release(profile, release, binding_path, state)
    assert created
    assert load_ledger(path, release).entries[payload.publication_id].state == "pending"
    assert _git(state, "rev-list", "--count", f"{base}..HEAD") == "1"
    assert _git(state, "rev-parse", "HEAD") == _git(remote, "rev-parse", profile.state_branch)
    head = _git(state, "rev-parse", "HEAD")
    assert _register_audio_release(profile, release, binding_path, state) == (path, False)
    assert _git(state, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("scenario", ["assessed", "unassessed", "known_duplicate", "cutover_gap", "cutover_covered"])
def test_partial_history_is_exact_candidate_scoped(tmp_path, monkeypatch, scenario):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    payload = _payload(profile, audio)
    release = _history_release(profile, payload, "milovi-candidate-history")
    path = _save_audio_state(tmp_path / profile.project_key / "audio-releases", release, initialize_ledger(release))
    baseline_path = audio_history_baseline_path(path)
    original = AudioHistoryBaseline.model_validate_json(baseline_path.read_text(encoding="utf-8"))
    same_day = scenario in {"cutover_gap", "cutover_covered"}
    updates = {
        "coverage": "candidate_specific",
        "coverage_note": "Older hidden posts not inventoried; retained evidence covers exact candidate only.",
        "assessed_media_sha256": () if scenario == "unassessed" else (payload.media_sha256,),
        "cutover_utc": NOW - (timedelta(hours=1) if same_day else timedelta(days=1)),
        "reviewed_at_utc": NOW,
        "complete_since_utc": NOW - timedelta(days=1) if scenario == "cutover_covered" else None,
        "posts": (
            HistoricalAudioPost(
                message_id=123,
                media_sha256=payload.media_sha256,
                published_at_utc=NOW - timedelta(days=2),
            ),
        )
        if scenario == "known_duplicate"
        else (),
    }
    baseline = AudioHistoryBaseline.model_validate({**original.model_dump(), **updates})
    baseline_path.write_text(baseline.model_dump_json(), encoding="utf-8")
    failures = {
        "unassessed": "candidate is not covered",
        "known_duplicate": "already published in pre-cutover",
        "cutover_gap": "today's audio publication limit",
    }
    if scenario in failures:
        with pytest.raises(ValueError, match=failures[scenario]):
            require_audio_channel_admission(release, path, payload.publication_id, now=NOW)
    else:
        require_audio_channel_admission(release, path, payload.publication_id, now=NOW)


@pytest.mark.parametrize(
    ("scenario", "expected_error"),
    [
        ("wrong_channel", "canonical channel"),
        ("duplicate_publication_id", "already verified in audio history"),
        ("baseline_overlap", "baseline and release ledgers overlap"),
        ("before_cutover", "predates history cutover"),
        ("daily_limit", "daily verified limit"),
        ("one_verified_today", None),
    ],
)
def test_audio_admission_accounts_for_managed_verified_history(
    tmp_path,
    monkeypatch,
    scenario,
    expected_error,
):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    current_payload = _payload(profile, audio, publication_id="milovi-test-audio-current")
    current_release = _history_release(profile, current_payload, "milovi-current-managed-audio")
    root = tmp_path / profile.project_key / "audio-releases"
    current_path = _save_audio_state(root, current_release, initialize_ledger(current_release))
    baseline_path = audio_history_baseline_path(current_path)
    if scenario == "baseline_overlap":
        baseline = AudioHistoryBaseline.model_validate_json(baseline_path.read_text(encoding="utf-8"))
        baseline = baseline.model_copy(
            update={
                "posts": (
                    HistoricalAudioPost(
                        message_id=901,
                        media_sha256="sha256:" + "c" * 64,
                        published_at_utc=NOW - timedelta(days=2),
                    ),
                )
            }
        )
        baseline_path.write_text(baseline.model_dump_json(), encoding="utf-8")

    historical_count = 2 if scenario == "daily_limit" else 1
    for index in range(historical_count):
        same_publication = scenario == "duplicate_publication_id"
        history_payload = _payload(
            profile,
            audio + bytes([index + 1]),
            publication_id=(
                current_payload.publication_id if same_publication else f"milovi-test-audio-history-{scenario}-{index}"
            ),
        )
        published_at = NOW - timedelta(days=2) if scenario == "before_cutover" else NOW
        history_release = _history_release(
            profile,
            history_payload,
            f"milovi-history-{scenario}-{index}",
            scheduled_at=published_at,
        )
        history_ledger = _published_audio_ledger(
            profile,
            history_release,
            message_id=901 + index,
            published_at=published_at,
        )
        if scenario == "wrong_channel":
            history_ledger.entries[history_payload.publication_id].actual_chat_id = CHAT_ID - 1
        _save_audio_state(root, history_release, history_ledger)

    if expected_error is None:
        require_audio_channel_admission(current_release, current_path, current_payload.publication_id, now=NOW)
    else:
        with pytest.raises(ValueError, match=expected_error):
            require_audio_channel_admission(current_release, current_path, current_payload.publication_id, now=NOW)


def test_partial_history_cannot_claim_coverage_without_explanation(tmp_path, monkeypatch):
    audio, _ = _files(tmp_path, monkeypatch, thumbnail=False)
    profile = _profile()
    release = _history_release(profile, _payload(profile, audio), "milovi-partial-invalid")
    path = _save_audio_state(tmp_path / profile.project_key / "audio-releases", release, initialize_ledger(release))
    original = AudioHistoryBaseline.model_validate_json(audio_history_baseline_path(path).read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="coverage explanation"):
        AudioHistoryBaseline.model_validate({**original.model_dump(), "coverage": "candidate_specific"})


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"cutover_utc": datetime(2026, 11, 17, 12, 0)}, "timezone-aware timestamps"),
        ({"reviewed_at_utc": NOW - timedelta(days=2)}, "review after cutover"),
        ({"reviewed_by": "   "}, "review after cutover"),
        (
            {
                "posts": (
                    HistoricalAudioPost(
                        message_id=300,
                        media_sha256="sha256:" + "a" * 64,
                        published_at_utc=NOW - timedelta(days=2),
                    ),
                    HistoricalAudioPost(
                        message_id=300,
                        media_sha256="sha256:" + "b" * 64,
                        published_at_utc=NOW - timedelta(days=2),
                    ),
                )
            },
            "repeated message identities",
        ),
        (
            {
                "posts": (
                    HistoricalAudioPost(
                        message_id=301,
                        media_sha256="sha256:" + "a" * 64,
                        published_at_utc=NOW,
                    ),
                )
            },
            "at or before cutover",
        ),
        ({"assessed_media_sha256": ("sha256:" + "a" * 64,)}, "partial-coverage fields"),
        (
            {
                "coverage": "candidate_specific",
                "coverage_note": "Reviewed exact-candidate evidence.",
                "assessed_media_sha256": ("sha256:" + "a" * 64, "sha256:" + "a" * 64),
            },
            "unique exact media digests",
        ),
        (
            {
                "coverage": "candidate_specific",
                "coverage_note": "Reviewed exact-candidate evidence.",
                "assessed_media_sha256": ("not-a-digest",),
            },
            "unique exact media digests",
        ),
        (
            {
                "coverage": "candidate_specific",
                "coverage_note": "Reviewed exact-candidate evidence.",
                "complete_since_utc": NOW,
            },
            "at or before cutover",
        ),
        (
            {
                "coverage": "candidate_specific",
                "coverage_note": "Reviewed exact-candidate evidence.",
                "complete_since_utc": datetime(2026, 11, 17, 12, 0),
            },
            "at or before cutover",
        ),
    ],
)
def test_audio_history_baseline_rejects_inconsistent_inventory(patch, message):
    baseline = AudioHistoryBaseline(
        schema_name="video-channel-manager.telegram-audio-history-baseline",
        schema_version=1,
        project_key="milovi-cake",
        channel_username="@MiloviCake",
        profile_sha256="sha256:" + "a" * 64,
        chat_id=CHAT_ID,
        cutover_utc=NOW - timedelta(days=1),
        reviewed_at_utc=NOW,
        reviewed_by="offline fixture",
        source_evidence_sha256="sha256:" + "b" * 64,
        posts=(),
    )
    with pytest.raises(ValueError, match=message):
        AudioHistoryBaseline.model_validate({**baseline.model_dump(), **patch})
