from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import pytest

import video_channel_manager.milovi_telegram_feed as feed
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import (
    GenericReleaseItem,
    GenericReleaseQueue,
    save_release,
)
from video_channel_manager.telegram_multichannel_transport import render_message_payload
from video_channel_manager.telegram_target_binding import load_target_binding


ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content" / "telegram" / "milovi-cake"
PROFILE_PATH = ROOT / "content" / "telegram" / "channels" / "milovi-cake.json"
TARGET_PATH = ROOT / "content" / "telegram" / "channels" / "milovi-cake-target-binding.json"
WORKFLOW = ROOT / ".github" / "workflows" / "milovi-telegram-feed-publisher.yml"


def _sha256_text(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def _write_message_bundle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, text: str) -> tuple[str, Path, Path]:
    publication_id = "milovi-feed-20990101-001"
    releases = tmp_path / "releases"
    releases.mkdir()
    monkeypatch.setattr(feed, "RELEASE_ROOT", releases)

    profile = load_channel_profile(PROFILE_PATH)
    target = load_target_binding(TARGET_PATH, profile)
    payload = render_message_payload(profile, publication_id=publication_id, html_text=text)
    text_sha256 = _sha256_text(text)
    item = GenericReleaseItem(
        sequence=1,
        publication_id=publication_id,
        scheduled_at=datetime.fromisoformat("2099-01-01T10:30:00+03:00"),
        source_sha256=text_sha256,
        payload=payload,
    )
    release = GenericReleaseQueue(
        schema_name="video-channel-manager.telegram-release-queue",
        schema_version=1,
        release_id=publication_id,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        timezone=profile.timezone,
        daily_verified_limit=profile.daily_verified_limit,
        target_binding_sha256=target.digest,
        chat_id=target.chat_id,
        bot_id=target.bot_id,
        bot_username=target.bot_username,
        release_authorized=False,
        reviewed_candidate_sha256=None,
        reviewed_by=None,
        reviewed_at=None,
        items=(item,),
    )
    save_release(releases / f"{publication_id}-runtime.json", release)

    candidate_path = tmp_path / "candidate.json"
    candidate = {
        "schema_name": "video-channel-manager.milovi-telegram-feed-candidate",
        "schema_version": 1,
        "project_key": "milovi-cake",
        "publication_id": publication_id,
        "operation": "sendMessage",
        "caption": text,
        "publication_authorized": False,
        "execution_authorized": False,
        "provider_mutation_allowed": False,
    }
    candidate_path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    message_path = releases / f"{publication_id}-message.json"
    message = {
        "schema_name": "video-channel-manager.milovi-telegram-feed-message",
        "schema_version": 1,
        "project_key": "milovi-cake",
        "publication_id": publication_id,
        "candidate_path": str(candidate_path),
        "text_field": "caption",
        "text_sha256": text_sha256,
        "provider_write_performed": False,
    }
    message_path.write_text(json.dumps(message, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    authority = {
        "schema_name": "video-channel-manager.milovi-telegram-execution-authority",
        "schema_version": 1,
        "project_key": "milovi-cake",
        "publication_id": publication_id,
        "release_id": publication_id,
        "release_candidate_sha256": release.candidate_digest(),
        "release_digest": None,
        "provider_payload_sha256": payload.provider_payload_sha256,
        "execution_authorized": False,
        "provider_mutation_allowed": False,
        "authorized_by": None,
        "authorized_at": None,
        "authority_source": "fresh_exact_human_authorization_only",
        "historical_authorization_inherits": False,
        "automation_is_execution_authority": False,
        "max_provider_attempts": 1,
        "blind_mutation_retries": 0,
    }
    (releases / f"{publication_id}-execution-authority.json").write_text(
        json.dumps(authority, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return publication_id, candidate_path, releases


def test_existing_photo_bundle_still_uses_exact_photo_path() -> None:
    result = feed.validate_bundle("milovi-feed-20260820-001")

    assert result["valid"] is True
    assert result["payload_kind"] == "photo"
    assert result["provider_access_performed"] is False


def test_marathon_school_copy_validates_as_exact_permanent_message_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marathon = json.loads((CONTENT / "marathon-wave-2026-08.json").read_text(encoding="utf-8"))
    frozen = json.loads((CONTENT / "follow-on-wave-candidates-2026-08.json").read_text(encoding="utf-8"))
    school = next(item for item in marathon["items"] if item["position"] == 3)
    source = frozen["items"][school["legacy_position"] - 1]
    publication_id, _, releases = _write_message_bundle(tmp_path, monkeypatch, text=source["caption"])

    result = feed.validate_bundle(publication_id)

    assert result["valid"] is True
    assert result["payload_kind"] == "message"
    assert result["release_authorized"] is False
    assert result["execution_authorized"] is False
    assert result["provider_mutation_allowed"] is False
    assert result["provider_access_performed"] is False
    assert not (releases / f"{publication_id}-media.json").exists()


def test_message_bundle_fails_closed_on_candidate_text_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publication_id, candidate_path, _ = _write_message_bundle(
        tmp_path,
        monkeypatch,
        text="Исходный проверенный текст",
    )
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    candidate["caption"] = "Изменённый после freeze текст"
    candidate_path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="text digest differs"):
        feed.validate_bundle(publication_id)


def test_message_bundle_rejects_ambiguous_media_binding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    publication_id, _, releases = _write_message_bundle(
        tmp_path,
        monkeypatch,
        text="Точный текст без медиа",
    )
    (releases / f"{publication_id}-media.json").write_text("{}\n", encoding="utf-8")

    with pytest.raises(ValueError, match="must not carry a media binding"):
        feed.validate_bundle(publication_id)


def test_permanent_writer_materializes_media_only_for_photo_payloads() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert 'echo "payload_kind=$payload_kind" >> "$GITHUB_OUTPUT"' in text
    assert "if: inputs.operation == 'publish' && steps.gate.outputs.payload_kind == 'photo'" in text
    assert text.count("telegram_multichannel_cli send-once") == 1
    assert "schedule:" not in text
    assert "cron:" not in text


def test_milovi_feed_cli_materialize_state_and_sync_lifecycle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import sys
    import types
    from datetime import UTC
    from video_channel_manager.telegram_multichannel_release import load_release
    from video_channel_manager.telegram_multichannel_state import load_ledger, save_ledger

    publication_id, candidate_path, releases = _write_message_bundle(
        tmp_path,
        monkeypatch,
        text="Проверенный текст для CLI и индекса Milovi",
    )
    release_path = releases / f"{publication_id}-runtime.json"
    base_release = load_release(release_path)
    authorized_release = base_release.model_copy(
        update={
            "release_authorized": True,
            "reviewed_publication_id": publication_id,
            "reviewed_candidate_sha256": base_release.candidate_digest(),
            "reviewed_by": "Fedor Milovanov",
            "reviewed_at": datetime(2099, 1, 1, 8, 0, tzinfo=UTC),
        }
    )
    save_release(release_path, authorized_release)

    auth_path = releases / f"{publication_id}-execution-authority.json"
    auth_data = json.loads(auth_path.read_text(encoding="utf-8"))
    auth_data.update(
        {
            "release_digest": authorized_release.digest,
            "execution_authorized": True,
            "provider_mutation_allowed": True,
            "authorized_by": "Fedor Milovanov",
            "authorized_publication_id": publication_id,
            "authorized_at": "2099-01-01T08:05:00+00:00",
        }
    )
    auth_path.write_text(json.dumps(auth_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "validate",
            "--publication-id",
            publication_id,
            "--require-release-authorized",
            "--require-execution-authorized",
        ],
    )
    assert feed.main() == 0

    state_checkout = tmp_path / "state-checkout"
    state_checkout.mkdir()
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "state-init",
            "--publication-id",
            publication_id,
            "--state-checkout",
            str(state_checkout),
        ],
    )
    assert feed.main() == 0
    # Idempotent re-init covers existing ledger & index branches
    assert feed.main() == 0

    feed.require_never_attempted_pending(publication_id, state_checkout=state_checkout)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "state-check",
            "--publication-id",
            publication_id,
            "--state-checkout",
            str(state_checkout),
            "--require-publishable",
        ],
    )
    assert feed.main() == 0

    # Transition ledger entry to published/verified and sync index via CLI
    paths = feed.exact_paths(publication_id)
    ledger = load_ledger(state_checkout / paths["ledger"], authorized_release)
    entry = ledger.entries[publication_id]
    entry.state = "published"
    entry.provider_effect = "verified"
    entry.intent_id = "milovi-cli-intent-0001"
    entry.dispatch_mode = "manual"
    entry.workflow_run_id = "123456789"
    entry.workflow_run_attempt = "1"
    entry.github_sha = "a" * 40
    entry.github_workflow_sha = "b" * 40
    entry.attempted_at_utc = datetime(2099, 1, 1, 8, 10, tzinfo=UTC)
    entry.published_at_utc = datetime(2099, 1, 1, 8, 11, tzinfo=UTC)
    entry.message_id = 4242
    entry.message_url = "https://t.me/MiloviCake/4242"
    entry.actual_chat_id = feed.EXPECTED_CHAT_ID
    entry.actual_chat_username = "MiloviCake"
    entry.bot_id = feed.EXPECTED_BOT_ID
    entry.bot_username = feed.EXPECTED_BOT_USERNAME
    save_ledger(state_checkout / paths["ledger"], ledger)

    with pytest.raises(ValueError, match="differs from exact durable release ledger"):
        feed.state_check(publication_id, state_checkout=state_checkout)

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "sync-index",
            "--publication-id",
            publication_id,
            "--state-checkout",
            str(state_checkout),
        ],
    )
    assert feed.main() == 0
    feed.require_raw_receipt_identifiers(publication_id, state_checkout=state_checkout)

    with pytest.raises(ValueError, match="duplicate guard blocks another provider attempt"):
        feed.state_check(publication_id, state_checkout=state_checkout, require_publishable=True)

    # Test materialize-photo and materialize-video via CLI on synthetic bindings
    photo_pub = "milovi-feed-20990102-001"
    webp_bytes = b"RIFF\x24\x00\x00\x00WEBPVP8 synthetic-webp-source"
    jpeg_bytes = b"\xff\xd8\xff\xe0exact-pillow-encoded-jpeg-bytes\xff\xd9"

    class _FakeRgb:
        def save(self, buf: io.BytesIO, **_kwargs: object) -> None:
            buf.write(jpeg_bytes)

    class _FakeOpenedImage:
        format = "WEBP"
        size = (64, 48)

        def __enter__(self) -> "_FakeOpenedImage":
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

        def load(self) -> None:
            return None

        def convert(self, mode: str) -> _FakeRgb:
            assert mode == "RGB"
            return _FakeRgb()

    fake_pil = types.ModuleType("PIL")
    fake_image_mod = types.ModuleType("PIL.Image")
    fake_image_mod.open = lambda _stream: _FakeOpenedImage()  # type: ignore[attr-defined]
    fake_pil.Image = fake_image_mod  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "PIL", fake_pil)
    monkeypatch.setitem(sys.modules, "PIL.Image", fake_image_mod)

    webp_src = tmp_path / "gallery.webp"
    webp_src.write_bytes(webp_bytes)
    jpeg_rel = Path(f".runtime/milovi-test/{photo_pub}.jpg")
    monkeypatch.chdir(tmp_path)
    media_binding = {
        "schema_name": "video-channel-manager.milovi-telegram-feed-media",
        "schema_version": 1,
        "project_key": "milovi-cake",
        "publication_id": photo_pub,
        "media_id": "p99",
        "candidate_path": str(candidate_path),
        "caption_sha256": _sha256_text("caption"),
        "source": {
            "repository": "FedorMilovanov/Milovi_Cake",
            "commit": "c4eb3bf6ed6fd5c3c9e4c2d857e53d8bae093370",
            "path": "img/gallery/test.webp",
            "git_blob_sha1": feed._git_blob_sha1(webp_bytes),
            "byte_size": len(webp_bytes),
            "sha256": feed._sha256_bytes(webp_bytes),
            "media_type": "image/webp",
            "pixel_width": 64,
            "pixel_height": 48,
        },
        "transport": {
            "format": "image/jpeg",
            "byte_size": len(jpeg_bytes),
            "sha256": feed._sha256_bytes(jpeg_bytes),
            "media_path": jpeg_rel.as_posix(),
            "filename": f"{photo_pub}.jpg",
            "encoder": "Pillow/JPEG quality=95 subsampling=0 optimize=false progressive=false exif=empty",
        },
        "provider_write_performed": False,
    }
    (releases / f"{photo_pub}-media.json").write_text(json.dumps(media_binding, indent=2), encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "materialize-photo",
            "--publication-id",
            photo_pub,
            "--source",
            str(webp_src),
            "--output",
            jpeg_rel.as_posix(),
        ],
    )
    assert feed.main() == 0
    assert (tmp_path / jpeg_rel).read_bytes() == jpeg_bytes

    with pytest.raises(ValueError, match="source bytes differ"):
        bad_webp = tmp_path / "bad.webp"
        bad_webp.write_bytes(b"corrupt")
        feed.materialize_photo(photo_pub, source_path=bad_webp, output_path=jpeg_rel)

    video_pub = "milovi-feed-20990103-001"
    mp4_bytes = b"\x00\x00\x00\x18ftypmp42exact-video-bytes"
    mp4_src = tmp_path / "source.mp4"
    mp4_src.write_bytes(mp4_bytes)
    video_rel = Path(".runtime/milovi-test/milovi-v01-muted.mp4")
    video_binding = {
        "schema_name": "video-channel-manager.milovi-telegram-feed-video",
        "schema_version": 3,
        "project_key": "milovi-cake",
        "publication_id": video_pub,
        "media_id": "v01-muted",
        "candidate_path": str(candidate_path),
        "caption_sha256": _sha256_text("caption"),
        "artifact_repository": "FedorMilovanov/video-channel-manager",
        "artifact_ref": "agent/milovi-video-muted15-80ee7f9fea",
        "artifact_commit": "9331af0c6015404bfda0cd2c6392066b78dc68b3",
        "artifact_path": "artifacts/milovi-telegram/video-muted15/milovi-v01-muted.mp4",
        "artifact_git_blob_sha1": feed._git_blob_sha1(mp4_bytes),
        "artifact_byte_size": len(mp4_bytes),
        "artifact_sha256": feed._sha256_bytes(mp4_bytes),
        "provenance_sha256": "sha256:c62a03c876dfee047f39890d8837056a95f96d2f2a34062db7e5fa5f83ef31ba",
        "local_media_path": video_rel.as_posix(),
        "filename": "milovi-v01-muted.mp4",
        "provider_write_performed": False,
    }
    (releases / f"{video_pub}-video.json").write_text(json.dumps(video_binding, indent=2), encoding="utf-8")

    monkeypatch.setattr(
        sys,
        "argv",
        [
            "milovi_telegram_feed",
            "materialize-video",
            "--publication-id",
            video_pub,
            "--source",
            str(mp4_src),
            "--output",
            video_rel.as_posix(),
        ],
    )
    assert feed.main() == 0
    assert (tmp_path / video_rel).read_bytes() == mp4_bytes

    with pytest.raises(ValueError, match="video bytes differ"):
        feed.materialize_video(video_pub, source_path=bad_webp, output_path=video_rel)
