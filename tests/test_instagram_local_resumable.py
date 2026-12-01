from __future__ import annotations

import hashlib
import io
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from pydantic import ValidationError

from video_channel_manager.instagram.gop import InstagramClosedGopError, InstagramClosedGopEvidence
from video_channel_manager.instagram.local_resumable import (
    InstagramLocalPublishManifest,
    InstagramLocalResumableService,
    InstagramResumableProviderClient,
    InstagramResumableUploadLedger,
    ResumableUploadState,
    build_local_publish_manifest,
    verify_local_reel,
)
from video_channel_manager.instagram.production import (
    InstagramMediaVerificationError,
    InstagramProductionError,
    InstagramProviderError,
    InstagramPublicationLedger,
    InstagramReconciliationRequired,
    InstagramRuntimeConfig,
    InstagramWriteGateError,
    PublicationStatus,
)
from video_channel_manager.local_media.quality import MediaQualityReport
from video_channel_manager.persistence import Database


ACCOUNT_ID = "17841400000000000"
USERNAME = "example_creator"
API_VERSION = "v25.0"
TOKEN = "test-token"
UPLOAD_URI = "https://rupload.facebook.com/ig-api-upload/v25.0/container-local-1"


def _box(box_type: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), box_type) + payload


VIDEO_BYTES = (
    _box(b"ftyp", b"isom\x00\x00\x02\x00isom")
    + _box(b"moov", _box(b"trak", _box(b"tkhd")))
    + _box(b"mdat", b"local resumable reel bytes")
)


def _config(*, writes_enabled: bool = True) -> InstagramRuntimeConfig:
    return InstagramRuntimeConfig(
        login_mode="facebook",
        graph_host="https://graph.facebook.com",
        api_version=API_VERSION,
        account_id=ACCOUNT_ID,
        expected_username=USERNAME,
        access_token=TOKEN,
        writes_enabled=writes_enabled,
        media_allowed_hosts=(),
        timeout_seconds=1.0,
        poll_interval_seconds=0.0,
        poll_attempts=2,
    )


@contextmanager
def _ledgers() -> Iterator[tuple[InstagramPublicationLedger, InstagramResumableUploadLedger, Database]]:
    database = Database("sqlite:///:memory:")
    database.create_schema()
    try:
        yield InstagramPublicationLedger(database), InstagramResumableUploadLedger(database), database
    finally:
        database.close()


@contextmanager
def _client(
    config: InstagramRuntimeConfig,
    transport: httpx.MockTransport,
) -> Iterator[InstagramResumableProviderClient]:
    with httpx.Client(transport=transport) as graph_client, httpx.Client(transport=transport) as media_client:
        yield InstagramResumableProviderClient(config, client=graph_client, media_client=media_client)


def _write_video(path: Path, content: bytes = VIDEO_BYTES) -> None:
    path.write_bytes(content)


def _compatible_probe(path: Path) -> MediaQualityReport:
    content = path.read_bytes()
    return MediaQualityReport(
        path=str(path.resolve()),
        size_bytes=len(content),
        sha256=f"sha256:{hashlib.sha256(content).hexdigest()}",
        duration_seconds=12.0,
        format_names=("mov", "mp4", "m4a", "3gp", "3g2", "mj2"),
        video_stream_count=1,
        audio_stream_count=1,
        video_codec="h264",
        audio_codec="aac",
        width=1080,
        height=1920,
        sample_rate_hz=48_000,
        audio_channels=2,
        pixel_format="yuv420p",
        field_order="progressive",
        video_frame_rate_fps=30.0,
        video_bitrate_bps=5_000_000,
        audio_bitrate_bps=128_000,
    )


def _closed_gop_probe(path: Path, expected_codec: str | None) -> InstagramClosedGopEvidence:
    assert path.is_file()
    assert expected_codec == "h264"
    return InstagramClosedGopEvidence(
        codec="h264",
        nal_length_size=4,
        intra_frame_count=2,
        idr_frame_count=2,
    )


def _response(request: httpx.Request, status_code: int, payload: dict[str, object]) -> httpx.Response:
    return httpx.Response(status_code, request=request, json=payload)


def _phase_error_payload() -> dict[str, object]:
    return {
        "id": "container-local-1",
        "status": "In Progress: Media is still being processed.",
        "status_code": "IN_PROGRESS",
        "video_status": {
            "uploading_phase": {
                "status": "error",
                "bytes_transferred": 0,
                "source_file_size": 0,
                "errors": [
                    {
                        "code": 1363008,
                        "message": "OIL Error[FILE_NOT_FOUND: 6]: File not found.",
                    }
                ],
            },
            "processing_phase": {"status": "error"},
        },
    }


def test_local_manifest_binds_bytes_but_not_filesystem_path(tmp_path: Path) -> None:
    first = tmp_path / "first.mp4"
    second = tmp_path / "second.mp4"
    _write_video(first)
    _write_video(second)

    first_manifest = build_local_publish_manifest(
        first,
        publication_key="local.identity.001",
        account_id=ACCOUNT_ID,
        caption="Caption",
    )
    second_manifest = build_local_publish_manifest(
        second,
        publication_key="local.identity.001",
        account_id=ACCOUNT_ID,
        caption="Caption",
    )

    assert first_manifest.content_hash() == second_manifest.content_hash()
    assert first_manifest.media_sha256 == second_manifest.media_sha256
    assert "first.mp4" not in first_manifest.model_dump_json()
    assert "second.mp4" not in second_manifest.model_dump_json()


def test_provider_inert_local_verifier_returns_exact_v3_evidence(tmp_path: Path) -> None:
    video = tmp_path / "verified.mp4"
    _write_video(video)

    evidence = verify_local_reel(
        video,
        media_probe=_compatible_probe,
        closed_gop_probe=_closed_gop_probe,
    )

    assert evidence.media_sha256 == f"sha256:{hashlib.sha256(VIDEO_BYTES).hexdigest()}"
    assert evidence.media_size_bytes == len(VIDEO_BYTES)
    assert evidence.structure.moov_before_mdat is True
    assert evidence.structure.edit_list_paths == ()
    assert evidence.probe.video_codec == "h264"
    assert evidence.probe.pixel_format == "yuv420p"
    assert evidence.probe.field_order == "progressive"
    assert evidence.binding.ruleset_version == "meta-instagram-reels-2026-09-v3"
    assert evidence.binding.closed_gop_verified is True
    assert evidence.closed_gop.closed_gop is True
    assert evidence.closed_gop.intra_frame_count == 2
    assert evidence.closed_gop.idr_frame_count == 2


def test_provider_inert_local_verifier_uses_same_frozen_identity_failures(tmp_path: Path) -> None:
    video = tmp_path / "identity.mp4"
    _write_video(video)

    with pytest.raises(InstagramMediaVerificationError) as caught:
        verify_local_reel(
            video,
            expected_sha256="sha256:" + "0" * 64,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )

    assert caught.value.error_code == "local_video_sha256_mismatch"
    assert "SHA-256 mismatch" in str(caught.value)


def test_local_manifest_rejects_media_above_one_gigabyte() -> None:
    with pytest.raises(ValidationError):
        InstagramLocalPublishManifest(
            publication_key="local.too-large",
            account_id=ACCOUNT_ID,
            media_sha256="sha256:" + "0" * 64,
            media_size_bytes=1_000_000_001,
        )


def test_same_publication_key_rejects_changed_local_bytes(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video, b"first bytes")
    first = build_local_publish_manifest(video, publication_key="local.binding.001", account_id=ACCOUNT_ID)

    with _ledgers() as (ledger, _upload_ledger, _database):
        ledger.ensure_planned(first)  # type: ignore[arg-type]
        _write_video(video, b"different bytes")
        second = build_local_publish_manifest(video, publication_key="local.binding.001", account_id=ACCOUNT_ID)
        with pytest.raises(InstagramProductionError, match="already bound"):
            ledger.ensure_planned(second)  # type: ignore[arg-type]


def test_kill_switch_blocks_before_any_provider_request(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.kill-switch", account_id=ACCOUNT_ID)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _response(request, 500, {})

    config = _config(writes_enabled=False)
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )
        with pytest.raises(InstagramWriteGateError):
            service.publish_local(manifest, video, execute=True)
    assert requests == []


def test_open_gop_local_mp4_fails_before_provider_write_or_durable_intent(tmp_path: Path) -> None:
    video = tmp_path / "open-gop.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.open-gop", account_id=ACCOUNT_ID)
    writes: list[str] = []

    def open_gop_probe(path: Path, expected_codec: str | None) -> InstagramClosedGopEvidence:
        del path, expected_codec
        raise InstagramClosedGopError(("non_idr_intra_frame:1",))

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST":
            writes.append(str(request.url))
        raise AssertionError(f"Unexpected provider request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=open_gop_probe,
        )
        with pytest.raises(InstagramMediaVerificationError, match="closed-GOP"):
            service.publish_local(manifest, video, execute=True)
        assert ledger.get(manifest.publication_key) is None
        assert upload_ledger.get(manifest.publication_key) is None
    assert writes == []


def test_incompatible_local_mp4_fails_before_provider_write_or_durable_intent(tmp_path: Path) -> None:
    video = tmp_path / "incompatible.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.incompatible", account_id=ACCOUNT_ID)
    writes: list[str] = []

    def incompatible_probe(path: Path) -> MediaQualityReport:
        return replace(_compatible_probe(path), sample_rate_hz=96_000)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST":
            writes.append(str(request.url))
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=incompatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )
        with pytest.raises(InstagramMediaVerificationError, match="canonical Reel compatibility"):
            service.publish_local(manifest, video, execute=True)
        assert ledger.get(manifest.publication_key) is None
        assert upload_ledger.get(manifest.publication_key) is None
    assert writes == []


def test_successful_local_resumable_publish_sends_exact_protocol_and_is_idempotent(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(
        video,
        publication_key="local.success.001",
        account_id=ACCOUNT_ID,
        caption="Exact caption",
    )
    writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": [{"quota_usage": 1}]})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            writes.append("container")
            body = parse_qs(request.content.decode("utf-8"))
            assert body["media_type"] == ["REELS"]
            assert body["upload_type"] == ["resumable"]
            assert body["caption"] == ["Exact caption"]
            assert "video_url" not in body
            return _response(request, 200, {"id": "container-local-1", "uri": UPLOAD_URI})
        if request.method == "POST" and request.url.host == "rupload.facebook.com":
            writes.append("upload")
            assert request.headers["authorization"] == f"OAuth {TOKEN}"
            assert request.headers["offset"] == "0"
            assert request.headers["file_size"] == str(len(VIDEO_BYTES))
            assert request.headers["content-length"] == str(len(VIDEO_BYTES))
            assert request.headers["content-type"] == "application/octet-stream"
            assert request.content == VIDEO_BYTES
            timeout = request.extensions.get("timeout")
            assert isinstance(timeout, dict)
            assert timeout["connect"] == 30.0
            assert timeout["read"] == 300.0
            assert timeout["write"] == 900.0
            return _response(request, 200, {"success": True})
        if request.method == "GET" and path.endswith("/container-local-1"):
            assert request.url.params["fields"] == "id,status,status_code,video_status"
            return _response(request, 200, {"status_code": "FINISHED", "status": "ready"})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            writes.append("publish")
            return _response(request, 200, {"id": "media-local-1"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )
        first = service.publish_local(manifest, video, execute=True)
        second = service.publish_local(manifest, video, execute=True)

        assert first.status == PublicationStatus.PUBLISHED
        assert first.provider_container_id == "container-local-1"
        assert first.provider_media_id == "media-local-1"
        assert second.status == PublicationStatus.PUBLISHED
        assert writes == ["container", "upload", "publish"]

        child = upload_ledger.get(manifest.publication_key)
        assert child is not None
        assert child.provider_container_id == "container-local-1"
        assert child.state == ResumableUploadState.UPLOADED
        assert child.attempt_count == 1
        assert child.upload_requested_at is not None
        assert child.uploaded_at is not None


def test_upload_transport_ambiguity_blocks_blind_binary_replay(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.upload-unknown", account_id=ACCOUNT_ID)
    container_calls = 0
    upload_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal container_calls, upload_calls
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            container_calls += 1
            return _response(request, 200, {"id": "container-local-1", "uri": UPLOAD_URI})
        if request.method == "POST" and request.url.host == "rupload.facebook.com":
            upload_calls += 1
            raise httpx.ReadTimeout("upload response lost", request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )

        with pytest.raises(InstagramReconciliationRequired, match="Binary upload result"):
            service.publish_local(manifest, video, execute=True)
        child = upload_ledger.get(manifest.publication_key)
        assert child is not None
        assert child.state == ResumableUploadState.UPLOAD_UNKNOWN
        assert child.last_error_code == "InstagramTransportError"
        assert child.last_error_message is not None
        assert "ReadTimeout" in child.last_error_message
        assert "upload response lost" in child.last_error_message
        assert "; upload_dispatch_elapsed_ms=" in child.last_error_message
        assert TOKEN not in child.last_error_message
        assert container_calls == 1
        assert upload_calls == 1

        with pytest.raises(InstagramReconciliationRequired, match="ambiguous"):
            service.publish_local(manifest, video, execute=True)
        assert container_calls == 1
        assert upload_calls == 1


def test_persisted_container_response_recovers_without_duplicate_container_write(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.container-recover", account_id=ACCOUNT_ID)

    with _ledgers() as (ledger, upload_ledger, _database):
        ledger.ensure_planned(manifest)  # type: ignore[arg-type]
        ledger.claim_container_request(manifest.publication_key)
        upload_ledger.bind_container_response(
            manifest.publication_key,
            provider_container_id="container-local-1",
            upload_uri=UPLOAD_URI,
        )

        writes: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
                return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
            if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
                return _response(request, 200, {"data": []})
            if request.method == "POST" and request.url.host == "rupload.facebook.com":
                writes.append("upload")
                return _response(request, 200, {"success": True})
            if request.method == "GET" and path.endswith("/container-local-1"):
                return _response(request, 200, {"status_code": "FINISHED"})
            if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
                writes.append("publish")
                return _response(request, 200, {"id": "media-local-1"})
            if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
                raise AssertionError("container creation must not be replayed")
            raise AssertionError(f"Unexpected request: {request.method} {request.url}")

        config = _config()
        transport = httpx.MockTransport(handler)
        with _client(config, transport) as client:
            service = InstagramLocalResumableService(
                config,
                ledger,
                upload_ledger,
                client=client,
                media_probe=_compatible_probe,
                closed_gop_probe=_closed_gop_probe,
            )
            result = service.publish_local(manifest, video, execute=True)

        assert result.status == PublicationStatus.PUBLISHED
        assert result.provider_container_id == "container-local-1"
        assert writes == ["upload", "publish"]


def test_resumable_container_rejects_non_meta_upload_uri_fail_closed(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.bad-uri", account_id=ACCOUNT_ID)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            return _response(
                request,
                200,
                {"id": "container-local-1", "uri": "https://attacker.example/upload"},
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )
        with pytest.raises(InstagramReconciliationRequired):
            service.publish_local(manifest, video, execute=True)
        snapshot = ledger.get(manifest.publication_key)
        assert snapshot is not None
        assert snapshot.status == PublicationStatus.CONTAINER_UNKNOWN
        assert upload_ledger.get(manifest.publication_key) is None


def test_provider_client_rejects_local_resumable_on_instagram_login_mode(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    config = InstagramRuntimeConfig(
        login_mode="instagram",
        graph_host="https://graph.instagram.com",
        api_version=API_VERSION,
        account_id=ACCOUNT_ID,
        expected_username=USERNAME,
        access_token=TOKEN,
        writes_enabled=True,
        media_allowed_hosts=(),
        timeout_seconds=1.0,
        poll_interval_seconds=0.0,
        poll_attempts=1,
    )
    manifest = build_local_publish_manifest(video, publication_key="local.mode", account_id=ACCOUNT_ID)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"No provider request expected: {request.method} {request.url}")

    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )
        with pytest.raises(InstagramProductionError, match="Facebook Login"):
            service.publish_local(manifest, video, execute=True)


def test_resumable_client_surfaces_provider_http_error_without_token_leak() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, 500, {"error": {"message": "provider failed", "code": 2}})

    config = _config()
    transport = httpx.MockTransport(handler)
    with _client(config, transport) as client:
        with pytest.raises(InstagramProviderError) as error:
            client.upload_local_video(UPLOAD_URI, io.BytesIO(VIDEO_BYTES), file_size=len(VIDEO_BYTES))
    assert error.value.error_code == "2"
    assert "provider failed" in str(error.value)
    assert "HTTP 500" in str(error.value)
    assert TOKEN not in str(error.value)


def test_resumable_client_preserves_debug_info_and_meta_request_ids_without_token_leak() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            request=request,
            json={
                "debug_info": {
                    "type": "ProcessingFailedError",
                    "message": f"backend rejected credential echo {TOKEN}",
                    "retriable": False,
                }
            },
            headers={"x-fb-request-id": "request-123", "x-fb-trace-id": "trace-456"},
        )

    config = _config()
    transport = httpx.MockTransport(handler)
    with _client(config, transport) as client:
        with pytest.raises(InstagramProviderError) as error:
            client.upload_local_video(UPLOAD_URI, io.BytesIO(VIDEO_BYTES), file_size=len(VIDEO_BYTES))

    assert error.value.status_code == 400
    assert error.value.error_code == "ProcessingFailedError"
    assert error.value.retryable is False
    message = str(error.value)
    assert "ProcessingFailedError" in message
    assert "body=" in message
    assert "request-123" in message
    assert "trace-456" in message
    assert "; upload_dispatch_elapsed_ms=" in message
    assert "[REDACTED_TOKEN]" in message
    assert TOKEN not in message


@pytest.mark.parametrize("phase_readback", ["nested_error", "no_phase_error", "provider_unavailable"])
def test_nonretriable_http_400_terminalizes_parent_and_child_without_reconcile(
    tmp_path: Path, phase_readback: str
) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(
        video,
        publication_key=f"local.nonretriable-400-{phase_readback}",
        account_id=ACCOUNT_ID,
    )
    writes: list[str] = []
    phase_reads: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith("/container-local-1"):
            phase_reads.append("container-local-1")
            if phase_readback == "provider_unavailable":
                return _response(request, 503, {"error": {"message": "phase readback unavailable", "code": 2}})
            if phase_readback == "no_phase_error":
                return _response(request, 200, {"id": "container-local-1", "status_code": "IN_PROGRESS"})
            return _response(
                request,
                200,
                {
                    "id": "container-local-1",
                    "status_code": "IN_PROGRESS",
                    "video_status": {
                        "uploading_phase": {
                            "status": "error",
                            "bytes_transferred": 0,
                            "source_file_size": 0,
                            "errors": [
                                {
                                    "code": 1363008,
                                    "message": f"OIL Error[FILE_NOT_FOUND: 6]; OAuth {TOKEN}; {UPLOAD_URI}",
                                }
                            ],
                        }
                    },
                },
            )
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            writes.append("container")
            return _response(request, 200, {"id": "container-local-1", "uri": UPLOAD_URI})
        if request.method == "POST" and request.url.host == "rupload.facebook.com":
            writes.append("upload")
            return _response(
                request,
                400,
                {
                    "debug_info": {
                        "message": "Request processing failed",
                        "retriable": False,
                        "type": "ProcessingFailedError",
                    }
                },
            )
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            writes.append("publish")
            raise AssertionError("non-retriable upload rejection must block media_publish")
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )

        with pytest.raises(InstagramProviderError) as error:
            service.publish_local(manifest, video, execute=True)

        assert error.value.status_code == 400
        assert error.value.error_code == "ProcessingFailedError"
        assert error.value.retryable is False
        assert writes == ["container", "upload"]
        assert phase_reads == ["container-local-1"]

        parent = ledger.get(manifest.publication_key)
        child = upload_ledger.get(manifest.publication_key)
        assert parent is not None
        assert parent.status == PublicationStatus.TERMINAL_FAILURE
        assert parent.provider_status == "ERROR"
        assert parent.last_error_code == "ProcessingFailedError"
        assert parent.last_error_message is not None
        assert "retriable" in parent.last_error_message
        assert "; upload_dispatch_elapsed_ms=" in parent.last_error_message
        if phase_readback == "nested_error":
            assert "provider_phase_readback=" in parent.last_error_message
            assert "provider_error_code=1363008" in parent.last_error_message
            assert "OIL Error[FILE_NOT_FOUND: 6]" in parent.last_error_message
            assert "bytes_transferred=0" in parent.last_error_message
            assert TOKEN not in parent.last_error_message
            assert UPLOAD_URI not in parent.last_error_message
        else:
            assert "provider_phase_readback=" not in parent.last_error_message
        assert child is not None
        assert child.state == ResumableUploadState.PROVIDER_FAILED
        assert child.attempt_count == 1
        assert child.last_error_code == "ProcessingFailedError"
        assert child.last_error_message == parent.last_error_message

        with pytest.raises(InstagramProductionError, match="terminally failed"):
            service.publish_local(manifest, video, execute=True)
        assert writes == ["container", "upload"]
        assert phase_reads == ["container-local-1"]


def test_http_500_remains_ambiguous_even_when_debug_info_says_nonretriable(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(
        video,
        publication_key="local.server-error-500",
        account_id=ACCOUNT_ID,
    )
    upload_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upload_calls
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            return _response(request, 200, {"id": "container-local-1", "uri": UPLOAD_URI})
        if request.method == "POST" and request.url.host == "rupload.facebook.com":
            upload_calls += 1
            return _response(
                request,
                500,
                {
                    "debug_info": {
                        "message": "Request processing failed",
                        "retriable": False,
                        "type": "ProcessingFailedError",
                    }
                },
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledgers() as (ledger, upload_ledger, _database), _client(config, transport) as client:
        service = InstagramLocalResumableService(
            config,
            ledger,
            upload_ledger,
            client=client,
            media_probe=_compatible_probe,
            closed_gop_probe=_closed_gop_probe,
        )

        with pytest.raises(InstagramReconciliationRequired, match="unknown"):
            service.publish_local(manifest, video, execute=True)

        parent = ledger.get(manifest.publication_key)
        child = upload_ledger.get(manifest.publication_key)
        assert parent is not None
        assert parent.status == PublicationStatus.CONTAINER_CREATED
        assert child is not None
        assert child.state == ResumableUploadState.UPLOAD_UNKNOWN
        assert child.attempt_count == 1
        assert upload_calls == 1

        with pytest.raises(InstagramReconciliationRequired, match="ambiguous"):
            service.publish_local(manifest, video, execute=True)
        assert upload_calls == 1


def test_resumable_status_phase_error_overrides_stale_in_progress() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.params["fields"] == "id,status,status_code,video_status"
        return _response(request, 200, _phase_error_payload())

    config = _config()
    transport = httpx.MockTransport(handler)
    with _client(config, transport) as client:
        status_code, message = client.get_container_status("container-local-1")

    assert status_code == "ERROR"
    assert message is not None
    assert "uploading phase reported error" in message
    assert "bytes_transferred=0" in message
    assert "source_file_size=0" in message
    assert "provider_error_code=1363008" in message
    assert "FILE_NOT_FOUND" in message


@pytest.mark.parametrize(
    ("status_code", "human_status"),
    [
        ("EXPIRED", "Finished: Media has been uploaded and it is ready to be published."),
        ("EXPIRED", "In Progress: Media is still being processed."),
    ],
)
def test_resumable_expired_machine_status_overrides_stale_human_status(status_code: str, human_status: str) -> None:
    """The machine status wins even when Meta's prose contradicts it."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.params["fields"] == "id,status,status_code,video_status"
        return _response(
            request,
            200,
            {
                "id": "container-local-1",
                "status_code": status_code,
                "status": human_status,
                "video_status": {
                    "uploading_phase": {"status": "not_started"},
                    "processing_phase": {"status": "not_started"},
                },
            },
        )

    with _client(_config(), httpx.MockTransport(handler)) as client:
        provider_status, detail = client.get_container_status("container-local-1")
    assert provider_status == "EXPIRED"
    assert detail == human_status


def test_reconcile_phase_error_marks_parent_and_child_terminal(tmp_path: Path) -> None:
    video = tmp_path / "reel.mp4"
    _write_video(video)
    manifest = build_local_publish_manifest(video, publication_key="local.phase-error", account_id=ACCOUNT_ID)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "GET" and path.endswith("/container-local-1"):
            return _response(request, 200, _phase_error_payload())
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    with _ledgers() as (ledger, upload_ledger, _database):
        ledger.ensure_planned(manifest)  # type: ignore[arg-type]
        ledger.claim_container_request(manifest.publication_key)
        upload_ledger.bind_container_response(
            manifest.publication_key,
            provider_container_id="container-local-1",
            upload_uri=UPLOAD_URI,
        )
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.CONTAINER_CREATED,
            expected_statuses={PublicationStatus.CONTAINER_REQUESTED},
            container_id="container-local-1",
        )
        upload_ledger.claim_upload(manifest.publication_key, "container-local-1")
        upload_ledger.mark_unknown(
            manifest.publication_key,
            InstagramProviderError("initial HTTP 400", status_code=400),
        )

        config = _config()
        transport = httpx.MockTransport(handler)
        with _client(config, transport) as client:
            service = InstagramLocalResumableService(
                config,
                ledger,
                upload_ledger,
                client=client,
                media_probe=_compatible_probe,
                closed_gop_probe=_closed_gop_probe,
            )
            result = service.reconcile(manifest.publication_key)

        assert result.status == PublicationStatus.TERMINAL_FAILURE
        assert result.provider_status == "ERROR"
        assert result.last_error_message is not None
        assert "1363008" in result.last_error_message
        assert "bytes_transferred=0" in result.last_error_message
        child = upload_ledger.get(manifest.publication_key)
        assert child is not None
        assert child.state == ResumableUploadState.PROVIDER_FAILED
        assert child.last_error_message == result.last_error_message
        assert child.attempt_count == 1


@pytest.mark.parametrize(
    "payload",
    [{}, {"success": None}, {"success": "true"}, {"success": 1}, {"success": []}],
)
def test_http_200_without_explicit_boolean_success_cannot_complete_upload(payload: dict[str, object]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, 200, payload)

    with _client(_config(), httpx.MockTransport(handler)) as client:
        with pytest.raises(InstagramProviderError, match="no explicit boolean success=true") as error:
            client.upload_local_video(UPLOAD_URI, io.BytesIO(VIDEO_BYTES), file_size=len(VIDEO_BYTES))
    assert error.value.error_code == "resumable_upload_ack_unverified"
    assert error.value.retryable is None
    assert TOKEN not in str(error.value)
    assert UPLOAD_URI not in str(error.value)


def test_http_200_with_non_json_body_is_not_upload_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, request=request, text="<html>accepted?</html>")

    with _client(_config(), httpx.MockTransport(handler)) as client:
        with pytest.raises(InstagramProviderError, match="no explicit boolean success=true"):
            client.upload_local_video(UPLOAD_URI, io.BytesIO(VIDEO_BYTES), file_size=len(VIDEO_BYTES))


def test_local_resumable_validation_ledger_and_provider_error_guards(tmp_path: Path) -> None:
    import video_channel_manager.instagram.local_resumable as lr_module
    from video_channel_manager.instagram.mp4_structure import InstagramMp4StructureError
    from video_channel_manager.instagram.production import (
        InstagramMediaVerificationError,
        InstagramProductionError,
    )

    # inspect_local_reel error paths
    txt_file = tmp_path / "bad.mov"
    txt_file.write_bytes(b"abc")
    with pytest.raises(InstagramMediaVerificationError, match=r"\.mp4 files only"):
        lr_module.inspect_local_reel(txt_file)
    with pytest.raises(InstagramMediaVerificationError, match="not a readable file"):
        lr_module.inspect_local_reel(tmp_path / "missing.mp4")
    empty_mp4 = tmp_path / "empty.mp4"
    empty_mp4.write_bytes(b"")
    with pytest.raises(InstagramMediaVerificationError, match="empty"):
        lr_module.inspect_local_reel(empty_mp4)

    # _validated_upload_uri guards
    with pytest.raises(InstagramProviderError, match="forbidden authority/fragment"):
        lr_module._validated_upload_uri("https://user:pass@rupload.facebook.com/ig-api-upload/1")
    with pytest.raises(InstagramProviderError, match="no provider path"):
        lr_module._validated_upload_uri("https://rupload.facebook.com/")

    # _verify_local_reel_stream error guards
    with pytest.raises(InstagramMediaVerificationError, match=r"\.mp4 files only"):
        lr_module._verify_local_reel_stream(txt_file, io.BytesIO(b"abc"))
    with pytest.raises(InstagramMediaVerificationError, match="empty"):
        lr_module._verify_local_reel_stream(empty_mp4, io.BytesIO(b""))

    valid_video = tmp_path / "valid.mp4"
    _write_video(valid_video)
    with pytest.raises(InstagramMediaVerificationError, match="size mismatch"):
        lr_module._verify_local_reel_stream(valid_video, io.BytesIO(VIDEO_BYTES), expected_size_bytes=999999)
    with pytest.raises(InstagramMediaVerificationError, match="SHA-256 mismatch"):
        lr_module._verify_local_reel_stream(valid_video, io.BytesIO(VIDEO_BYTES), expected_sha256="sha256:" + "0" * 64)

    bad_mp4 = tmp_path / "corrupt.mp4"
    bad_mp4.write_bytes(b"not-an-mp4")
    with pytest.raises(InstagramMediaVerificationError, match="MP4 structure"):
        lr_module._verify_local_reel_stream(bad_mp4, io.BytesIO(b"not-an-mp4"))
    assert isinstance(InstagramMp4StructureError(("x",)), Exception)

    # Resumable ledger transitions & duplicate/conflict guards
    manifest = build_local_publish_manifest(
        valid_video,
        publication_key="local.ledger.guards",
        account_id=ACCOUNT_ID,
        thumb_offset_ms=200,
    )
    with _ledgers() as (ledger, upload_ledger, _db):
        with pytest.raises(InstagramProductionError, match="Missing resumable upload child"):
            upload_ledger.mark_provider_observed("missing-child")
        with pytest.raises(InstagramProductionError, match="Missing resumable upload child"):
            upload_ledger.mark_provider_failed("missing-child", error_code="e", error_message="m")

        ledger.ensure_planned(manifest)  # type: ignore[arg-type]
        first_bind = upload_ledger.bind_container_response(
            manifest.publication_key,
            provider_container_id="c-1",
            upload_uri=UPLOAD_URI,
        )
        # Idempotent re-bind with identical values returns snapshot
        second_bind = upload_ledger.bind_container_response(
            manifest.publication_key,
            provider_container_id="c-1",
            upload_uri=UPLOAD_URI,
        )
        assert second_bind.provider_container_id == first_bind.provider_container_id
        # Conflicting re-bind raises reconciliation required
        with pytest.raises(InstagramReconciliationRequired):
            upload_ledger.bind_container_response(
                manifest.publication_key,
                provider_container_id="c-different",
                upload_uri=UPLOAD_URI,
            )

        # Claim upload, then mark_provider_observed (and idempotent second call), then mark_provider_failed (and idempotent second call)
        upload_ledger.claim_upload(manifest.publication_key, "c-1")
        obs1 = upload_ledger.mark_provider_observed(manifest.publication_key)
        obs2 = upload_ledger.mark_provider_observed(manifest.publication_key)
        assert obs1.state == ResumableUploadState.PROVIDER_OBSERVED
        assert obs2.state == ResumableUploadState.PROVIDER_OBSERVED
        fail1 = upload_ledger.mark_provider_failed(manifest.publication_key, error_code="err", error_message="failed")
        fail2 = upload_ledger.mark_provider_failed(manifest.publication_key, error_code="err", error_message="failed")
        assert fail1.state == ResumableUploadState.PROVIDER_FAILED
        assert fail2.state == ResumableUploadState.PROVIDER_FAILED

    # Client malformed container / HTTP upload error responses
    def bad_handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "rupload.facebook.com":
            return _response(req, 400, {"debug_info": {"message": "bad upload stream"}})
        if req.url.path.endswith(f"/{ACCOUNT_ID}/media"):
            return _response(req, 200, {})
        if req.url.path.endswith("/c-no-code"):
            return _response(req, 200, {"id": "c-no-code"})
        raise AssertionError(req.url)

    with _client(_config(), httpx.MockTransport(bad_handler)) as client:
        with pytest.raises(InstagramProviderError, match="did not include an id"):
            client.create_resumable_reel_container(manifest)
        with pytest.raises(InstagramProviderError, match="did not include status_code"):
            client.get_container_status("c-no-code")
        with pytest.raises(InstagramProviderError):
            client.upload_local_video(UPLOAD_URI, io.BytesIO(VIDEO_BYTES), file_size=len(VIDEO_BYTES))
