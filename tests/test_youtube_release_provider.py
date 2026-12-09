from __future__ import annotations

import copy
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

import video_channel_manager.youtube_release_provider as provider_module
from video_channel_manager.platforms.youtube.models import InstalledClientConfig, OAuthToken
from video_channel_manager.platforms.youtube.oauth import YOUTUBE_FORCE_SSL_SCOPE, YOUTUBE_READONLY_SCOPE
from video_channel_manager.platforms.youtube.store import TokenStore
from youtube_privacy_fixtures import record_test_privacy_consent

from video_channel_manager.youtube_release_provider import (
    YouTubeReleaseProvider,
    YouTubeReleaseProviderError,
)

SESSION = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=abc123"


def _provider(
    tmp_path: Path,
    handler,
    *,
    write_scope: bool = True,
) -> YouTubeReleaseProvider:
    store = TokenStore(tmp_path / "data")
    scopes = [YOUTUBE_READONLY_SCOPE]
    if write_scope:
        scopes.append(YOUTUBE_FORCE_SSL_SCOPE)
    store.save_token(
        "legendary-poet",
        OAuthToken(
            access_token="test-token",
            scopes=scopes,
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        ),
    )
    record_test_privacy_consent(store, "legendary-poet", "UC-78ys2S3cQ3lpqgXfo-SvQ")
    config = InstalledClientConfig(client_id="client", client_secret="secret")
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return YouTubeReleaseProvider(
        client_config=config,
        token_store=store,
        account_alias="legendary-poet",
        http_client=client,
        sleep=lambda _seconds: None,
        jitter=lambda: 0.0,
    )


def test_start_upload_session_persists_only_valid_google_location(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.method == "POST"
        assert request.url.params["uploadType"] == "resumable"
        return httpx.Response(200, headers={"Location": SESSION}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.start_upload_session(
            snippet={"title": "Black Man"},
            status={"privacyStatus": "private"},
            media_size_bytes=100,
            media_mime_type="video/mp4",
        )
    finally:
        provider.close()
    assert calls == 1
    assert result.provider_effect == "verified"
    assert result.runtime["session_url"] == SESSION
    assert result.runtime["session_url_sha256"].startswith("sha256:")


def test_start_upload_session_missing_location_is_ambiguous(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={}, request=request),
    )
    try:
        result = provider.start_upload_session(
            snippet={"title": "Black Man"},
            status={"privacyStatus": "private"},
            media_size_bytes=100,
            media_mime_type="video/mp4",
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"


def test_start_upload_session_rejects_non_google_location(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(
            200,
            headers={"Location": "https://evil.example/upload/youtube/v3/videos?x=1"},
            request=request,
        ),
    )
    try:
        result = provider.start_upload_session(
            snippet={"title": "Black Man"},
            status={"privacyStatus": "private"},
            media_size_bytes=100,
            media_mime_type="video/mp4",
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert "allowed Google API host" in result.evidence["reason"]


def test_mutation_read_timeout_is_may_exist_and_not_retried(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("unknown outcome", request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.start_upload_session(
            snippet={"title": "Black Man"},
            status={"privacyStatus": "private"},
            media_size_bytes=100,
            media_mime_type="video/mp4",
        )
    finally:
        provider.close()
    assert calls == 1
    assert result.provider_effect == "may_exist"
    assert result.evidence["known_no_dispatch"] is False


def test_mutation_connect_error_is_confirmed_absent_and_not_retried(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("never connected", request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.start_upload_session(
            snippet={"title": "Black Man"},
            status={"privacyStatus": "private"},
            media_size_bytes=100,
            media_mime_type="video/mp4",
        )
    finally:
        provider.close()
    assert calls == 1
    assert result.provider_effect == "confirmed_absent"
    assert result.evidence["known_no_dispatch"] is True


def test_write_requires_force_ssl_scope_before_http(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, request=request)

    provider = _provider(tmp_path, handler, write_scope=False)
    try:
        with pytest.raises(YouTubeReleaseProviderError, match="read-only"):
            provider.start_upload_session(
                snippet={"title": "Black Man"},
                status={"privacyStatus": "private"},
                media_size_bytes=100,
                media_mime_type="video/mp4",
            )
    finally:
        provider.close()
    assert calls == 0


def test_upload_308_proves_incomplete_and_exact_next_offset(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")

    def handler(request: httpx.Request) -> httpx.Response:
        assert "content-range" not in request.headers
        assert request.headers["content-length"] == "10"
        return httpx.Response(308, headers={"Range": "bytes=0-4"}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.upload_media(
            session_url=SESSION,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=0,
        )
    finally:
        provider.close()
    assert result.provider_effect == "confirmed_absent"
    assert result.runtime["next_offset"] == 5
    assert result.runtime["resume_requires_status_query"] is False


def test_upload_invalid_308_range_remains_ambiguous(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(308, headers={"Range": "garbage"}, request=request),
    )
    try:
        result = provider.upload_media(
            session_url=SESSION,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=0,
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.runtime["resume_requires_status_query"] is True


def test_upload_completion_requires_exact_video_id(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(201, json={"id": "video123"}, request=request),
    )
    try:
        result = provider.upload_media(
            session_url=SESSION,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=0,
        )
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "video123"
    assert result.runtime["next_offset"] == 10


def test_upload_success_without_video_id_is_may_exist(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={}, request=request),
    )
    try:
        result = provider.upload_media(
            session_url=SESSION,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=0,
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.runtime["resume_requires_status_query"] is True


def test_upload_rejects_invalid_offset_before_http(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    provider = _provider(
        tmp_path,
        lambda request: pytest.fail("HTTP must not be called"),
    )
    try:
        with pytest.raises(YouTubeReleaseProviderError, match="offset"):
            provider.upload_media(
                session_url=SESSION,
                media_path=media,
                media_size_bytes=10,
                media_mime_type="video/mp4",
                offset=10,
            )
    finally:
        provider.close()


def test_status_query_308_returns_server_next_offset(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["content-range"] == "bytes */10"
        assert request.headers["content-length"] == "0"
        return httpx.Response(308, headers={"Range": "bytes=0-6"}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.query_upload_status(session_url=SESSION, media_size_bytes=10)
    finally:
        provider.close()
    assert result.provider_effect == "confirmed_absent"
    assert result.runtime["next_offset"] == 7


def test_status_query_can_prove_completed_video(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"id": "video123"}, request=request),
    )
    try:
        result = provider.query_upload_status(session_url=SESSION, media_size_bytes=10)
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "video123"


def test_playlist_readback_follows_all_pages(tmp_path: Path) -> None:
    calls: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        token = request.url.params.get("pageToken")
        calls.append(token)
        if token is None:
            return httpx.Response(
                200,
                json={
                    "items": [{"contentDetails": {"videoId": "other"}}],
                    "nextPageToken": "page-2",
                },
                request=request,
            )
        return httpx.Response(
            200,
            json={"items": [{"contentDetails": {"videoId": "video123"}}]},
            request=request,
        )

    provider = _provider(tmp_path, handler)
    try:
        assert provider.playlist_contains_video("PL-one", "video123") is True
    finally:
        provider.close()
    assert calls == [None, "page-2"]


def test_playlist_missing_after_full_pagination_returns_false(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(
            200,
            json={"items": [{"contentDetails": {"videoId": "other"}}]},
            request=request,
        ),
    )
    try:
        assert provider.playlist_contains_video("PL-one", "video123") is False
    finally:
        provider.close()


def test_insert_playlist_item_persists_returned_membership_id_but_waits_for_readback(
    tmp_path: Path,
) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"id": "membership-1"}, request=request),
    )
    try:
        result = provider.insert_playlist_item(playlist_id="PL-one", video_id="video123")
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.remote_id == "membership-1"
    assert result.evidence["accepted_response"] is True


def test_metadata_update_accepted_response_stays_may_exist_until_readback(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"id": "video123"}, request=request),
    )
    try:
        result = provider.update_metadata_status(
            video_id="video123",
            snippet={"title": "Black Man"},
            status={
                "privacyStatus": "private",
                "license": "youtube",
                "embeddable": True,
                "publicStatsViewable": True,
                "containsSyntheticMedia": True,
            },
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.runtime["accepted_response"] is True


def test_visibility_update_accepted_response_stays_may_exist_until_readback(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"id": "video123"}, request=request),
    )
    try:
        result = provider.update_visibility(
            video_id="video123",
            status={
                "privacyStatus": "public",
                "license": "youtube",
                "embeddable": True,
                "publicStatsViewable": True,
                "containsSyntheticMedia": True,
            },
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.evidence["accepted_response"] is True


def test_visibility_preserves_synthetic_field_and_records_contradictory_response(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "containsSyntheticMedia" not in json.loads(request.content)["status"]
        return httpx.Response(
            200, json={"id": "video123", "status": {"containsSyntheticMedia": False}}, request=request
        )

    provider = _provider(tmp_path, handler)
    try:
        result = provider.update_visibility(
            video_id="video123",
            status={
                "privacyStatus": "public",
                "license": "youtube",
                "embeddable": True,
                "publicStatsViewable": True,
            },
            preserve_synthetic=True,
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"
    assert result.runtime["visibility_synthetic_preserve_write_response_verdict"] == "mismatch"


def test_thumbnail_valid_json_receipt_is_verified(tmp_path: Path) -> None:
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"image")
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"items": [{"url": "x"}]}, request=request),
    )
    try:
        result = provider.set_thumbnail(
            video_id="video123",
            thumbnail_path=image,
            mime_type="image/jpeg",
        )
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "video123"


def test_thumbnail_invalid_json_remains_ambiguous(tmp_path: Path) -> None:
    image = tmp_path / "cover.jpg"
    image.write_bytes(b"image")
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, text="not-json", request=request),
    )
    try:
        result = provider.set_thumbnail(
            video_id="video123",
            thumbnail_path=image,
            mime_type="image/jpeg",
        )
    finally:
        provider.close()
    assert result.provider_effect == "may_exist"


def test_read_video_requires_exact_single_id(tmp_path: Path) -> None:
    provider = _provider(
        tmp_path,
        lambda request: httpx.Response(200, json={"items": []}, request=request),
    )
    try:
        with pytest.raises(YouTubeReleaseProviderError, match="not found"):
            provider.read_video("video123")
    finally:
        provider.close()


def test_top_level_comment_reuses_repository_writer(monkeypatch, tmp_path: Path) -> None:
    class FakeWriter:
        def __init__(self, **kwargs) -> None:
            assert kwargs["account_alias"] == "legendary-poet"

        def create_top_level_comment(self, **kwargs):
            assert kwargs["video_id"] == "video123"
            return type(
                "Snapshot",
                (),
                {
                    "thread_id": "thread-1",
                    "comment_id": "comment-1",
                    "text_sha256": "sha256:" + "a" * 64,
                    "channel_id": "UC-78ys2S3cQ3lpqgXfo-SvQ",
                },
            )()

    monkeypatch.setattr(provider_module, "YouTubeCommentWriter", FakeWriter)
    provider = _provider(
        tmp_path,
        lambda request: pytest.fail("Fake comment writer should own provider behavior"),
    )
    try:
        result = provider.create_top_level_comment(
            video_id="video123",
            expected_channel_id="UC-78ys2S3cQ3lpqgXfo-SvQ",
            text="Pinned later manually",
        )
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "comment-1"


def test_full_upload_preserves_google_resumable_session_query(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    session = SESSION + "&uploadType=resumable&part=snippet%2Cstatus"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "PUT"
        assert str(request.url) == session
        assert request.url.params["upload_id"] == "abc123"
        assert request.url.params["part"] == "snippet,status"
        assert request.headers["content-length"] == "10"
        assert request.headers["content-type"] == "video/mp4"
        assert "content-range" not in request.headers
        assert request.read() == b"0123456789"
        return httpx.Response(201, json={"id": "video123"}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.upload_media(
            session_url=session,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=0,
        )
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "video123"


def test_resumed_upload_preserves_session_query_and_content_range(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"0123456789")
    session = SESSION + "&uploadType=resumable"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == session
        assert request.url.params["upload_id"] == "abc123"
        assert request.headers["content-range"] == "bytes 5-9/10"
        assert request.headers["content-length"] == "5"
        assert request.read() == b"56789"
        return httpx.Response(201, json={"id": "resumed123"}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        result = provider.upload_media(
            session_url=session,
            media_path=media,
            media_size_bytes=10,
            media_mime_type="video/mp4",
            offset=5,
        )
    finally:
        provider.close()
    assert result.provider_effect == "verified"
    assert result.remote_id == "resumed123"


def test_safe_read_preserves_existing_query_when_no_params(tmp_path: Path) -> None:
    uri = SESSION + "&part=snippet%2Cstatus"

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == uri
        assert request.url.params["upload_id"] == "abc123"
        return httpx.Response(200, json={"items": []}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        response = provider._safe_request("GET", uri, resource="test-session-url")
    finally:
        provider.close()
    assert response.status_code == 200


def test_safe_read_empty_explicit_params_preserve_resumable_url(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == SESSION
        assert request.url.params["upload_id"] == "abc123"
        return httpx.Response(200, json={"items": []}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        response = provider._safe_request("GET", SESSION, resource="read-session", params={})
    finally:
        provider.close()
    assert response.status_code == 200


def test_mutation_empty_explicit_params_preserve_resumable_url(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == SESSION
        assert request.url.params["upload_id"] == "abc123"
        return httpx.Response(201, json={"id": "video123"}, request=request)

    provider = _provider(tmp_path, handler)
    try:
        response, failure = provider._mutation_request("PUT", SESSION, resource="write-session", params={}, content=b"")
    finally:
        provider.close()
    assert failure is None
    assert response is not None and response.status_code == 201


@pytest.mark.parametrize("outcome", ["verified", "drift", "timeout", "timeout_applied", "wrong_owner"])
def test_playlist_rename_preserves_metadata_and_never_retries(tmp_path: Path, outcome: str) -> None:
    raw = {
        "id": "playlist-1",
        "snippet": {"channelId": "owner", "title": "Old", "description": "Keep", "defaultLanguage": "ru"},
        "status": {"privacyStatus": "unlisted", "podcastStatus": "unspecified"},
        "localizations": {
            "ru": {"title": "Old", "description": "Keep"},
            "en": {"title": "English", "description": "Keep English"},
        },
    }
    before = copy.deepcopy(raw)
    methods: list[str] = []
    intents: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.url.path.endswith("/playlists")
        if request.method == "GET":
            value = copy.deepcopy(raw)
            value["snippet"]["tags"] = ["legacy-deprecated"]
            value["snippet"]["localized"] = {"title": value["snippet"]["title"]}
            if outcome == "wrong_owner":
                value["snippet"]["channelId"] = "other"
            return httpx.Response(200, json={"items": [value]})
        assert intents == [True]
        assert request.url.params["part"] == "snippet"
        body = json.loads(request.content)
        assert body == {
            "id": "playlist-1",
            "snippet": {"title": "New", "description": "Keep", "defaultLanguage": "ru"},
        }
        if outcome == "timeout":
            raise httpx.ReadTimeout("unknown", request=request)
        raw["snippet"].update(body["snippet"])
        # Observed provider behavior on the actual New Year playlist:
        # updating snippet also updates its exact default-language mirror.
        raw["localizations"]["ru"]["title"] = body["snippet"]["title"]
        if outcome == "timeout_applied":
            raise httpx.ReadTimeout("response lost after update", request=request)
        if outcome == "drift":
            raw["snippet"]["description"] = ""
        return httpx.Response(200, json=raw)

    provider = _provider(tmp_path, handler)
    try:
        if outcome == "wrong_owner":
            with pytest.raises(YouTubeReleaseProviderError, match="owner"):
                provider.rename_playlist(
                    playlist_id="playlist-1",
                    channel_id="owner",
                    expected_before=before,
                    new_title="New",
                    before_dispatch=lambda: intents.append(True),
                )
            assert methods == ["GET"]
            assert not intents
        else:
            result = provider.rename_playlist(
                playlist_id="playlist-1",
                channel_id="owner",
                expected_before=before,
                new_title="New",
                before_dispatch=lambda: intents.append(True),
            )
            assert result.provider_effect == ("verified" if outcome in {"verified", "timeout_applied"} else "may_exist")
            assert methods == ["GET", "PUT", "GET"]
            assert raw["status"] == before["status"]
            assert raw["localizations"]["en"] == before["localizations"]["en"]
    finally:
        provider.close()


@pytest.mark.parametrize(
    "problem",
    ["missing", "bad_language", "missing_language", "bad_locale", "preflight_drift", "blank", "unchanged"],
)
def test_playlist_rename_validates_before_dispatch(tmp_path: Path, problem: str) -> None:
    raw = {
        "id": "playlist-1",
        "snippet": {"channelId": "owner", "title": "Old", "description": "Keep", "defaultLanguage": "ru"},
        "status": {"privacyStatus": "public"},
        "localizations": {"ru": {"title": "Old", "description": "Keep"}},
    }
    before = copy.deepcopy(raw)
    if problem == "bad_language":
        raw["snippet"]["defaultLanguage"] = ""
    elif problem == "missing_language":
        raw["snippet"].pop("defaultLanguage")
    elif problem == "bad_locale":
        raw["localizations"]["ru"].pop("description")
    elif problem == "preflight_drift":
        raw["snippet"]["description"] = "Concurrent change"
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        assert request.method == "GET"
        return httpx.Response(200, json={"items": [] if problem == "missing" else [raw]})

    provider = _provider(tmp_path, handler)
    kwargs = {
        "playlist_id": "playlist-1",
        "channel_id": "owner",
        "expected_before": before,
        "new_title": "Old" if problem == "unchanged" else " " if problem == "blank" else "New",
        "before_dispatch": lambda: pytest.fail("No intent for a rejected or unchanged operation"),
    }
    try:
        if problem == "unchanged":
            assert provider.rename_playlist(**kwargs).provider_effect == "verified"
        else:
            with pytest.raises((YouTubeReleaseProviderError, ValueError)):
                provider.rename_playlist(**kwargs)
        assert methods == ["GET"]
    finally:
        provider.close()


@pytest.mark.parametrize("outcome", ["rejected", "wrong_id", "readback_error"])
def test_playlist_rename_handles_response_without_replaying(tmp_path: Path, outcome: str) -> None:
    raw = {
        "id": "playlist-1",
        "snippet": {"channelId": "owner", "title": "Old", "description": "Keep"},
        "status": {"privacyStatus": "private"},
        "localizations": {},
    }
    methods: list[str] = []
    intents: list[bool] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            if len(methods) > 1:
                return httpx.Response(404, json={"error": {"message": "Unavailable"}})
            return httpx.Response(200, json={"items": [raw]})
        assert intents == [True]
        if outcome == "rejected":
            return httpx.Response(400, json={"error": {"message": "Invalid title"}})
        return httpx.Response(200, json={"id": "other" if outcome == "wrong_id" else "playlist-1"})

    provider = _provider(tmp_path, handler)
    try:
        result = provider.rename_playlist(
            playlist_id="playlist-1",
            channel_id="owner",
            expected_before=raw,
            new_title="New",
            before_dispatch=lambda: intents.append(True),
        )
        assert result.provider_effect == ("confirmed_absent" if outcome == "rejected" else "may_exist")
        assert methods == (["GET", "PUT", "GET"] if outcome == "readback_error" else ["GET", "PUT"])
    finally:
        provider.close()


@pytest.mark.parametrize("problem", ["valid", "empty", "missing", "foreign", "duplicate", "partial", "invalid_json"])
def test_exact_caption_inventory(tmp_path: Path, problem: str) -> None:
    row = {
        "id": "track-1",
        "snippet": {"videoId": "video-1", "language": "ru", "trackKind": "ASR", "status": "serving"},
    }
    payload = {"items": [row]}
    if problem == "empty":
        payload = {"items": []}
    elif problem == "missing":
        payload = {}
    elif problem == "foreign":
        row["snippet"]["videoId"] = "other"
    elif problem == "duplicate":
        payload["items"].append(copy.deepcopy(row))
    elif problem == "partial":
        payload["nextPageToken"] = "next"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/captions")
        assert dict(request.url.params) == {"part": "snippet", "videoId": "video-1"}
        if problem == "invalid_json":
            return httpx.Response(200, content=b"not json")
        return httpx.Response(200, json=payload)

    provider = _provider(tmp_path, handler)
    try:
        if problem in {"valid", "empty"}:
            expected = {} if problem == "empty" else {"track-1": row["snippet"]}
            assert provider.read_caption_inventory("video-1") == expected
        else:
            with pytest.raises(YouTubeReleaseProviderError, match="Incomplete exact caption inventory"):
                provider.read_caption_inventory("video-1")
    finally:
        provider.close()


@pytest.mark.parametrize("outcome", ["srt", "empty", "refused", "blank", "html", "invalid_utf8"])
def test_caption_download_original_language_only(tmp_path: Path, outcome: str) -> None:
    calls: list[str] = []
    data = b"1\n00:00:01,000 --> 00:00:02,000\nTest\n"

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        assert request.method == "GET"
        assert request.url.path.endswith("/captions/track-1")
        assert dict(request.url.params) == {"tfmt": "srt"}
        if outcome == "refused":
            return httpx.Response(403, json={"error": {"message": "Forbidden"}})
        body = {"empty": b"", "html": b"<html>error</html>", "invalid_utf8": b"\xff"}
        return httpx.Response(200, content=body.get(outcome, data))

    provider = _provider(tmp_path, handler)
    try:
        if outcome == "srt":
            assert provider.download_caption_srt("track-1") == data
        elif outcome == "blank":
            with pytest.raises(ValueError, match="nonblank"):
                provider.download_caption_srt(" ")
        else:
            with pytest.raises(YouTubeReleaseProviderError):
                provider.download_caption_srt("track-1")
        assert calls == ([] if outcome == "blank" else ["GET"])
    finally:
        provider.close()


@pytest.mark.parametrize(
    "outcome",
    [
        "verified",
        "timeout",
        "timeout_applied",
        "processing",
        "wrong_text",
        "old_track_missing",
        "readback_error",
        "wrong_id",
        "rejected",
        "conflict",
        "conflict_applied",
        "wrong_owner",
        "drift",
        "existing",
        "bad_language",
        "missing_duration",
        "readonly",
    ],
)
def test_caption_insert_exact_post_and_no_replay(tmp_path: Path, outcome: str) -> None:
    srt = b"1\n00:00:00,000 --> 00:00:01,000\nTest\n"
    old = {"videoId": "video-1", "language": "ru", "name": "", "trackKind": "asr"}
    before = {"auto": old}
    created = {
        "videoId": "video-1",
        "language": "ru",
        "name": "Lyrics",
        "trackKind": "standard",
        "status": "syncing" if outcome == "processing" else "serving",
        "isDraft": False,
    }
    if outcome == "existing":
        before["existing"] = created
    calls: list[str] = []
    intents: list[bool] = []
    inserted = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal inserted
        resource = request.url.path.rsplit("/", 1)[-1]
        calls.append(f"{request.method}:{resource}")
        if resource == "videos":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "video-1",
                            "snippet": {"channelId": "foreign" if outcome == "wrong_owner" else "owner"},
                            "contentDetails": {} if outcome == "missing_duration" else {"duration": "PT2S"},
                        }
                    ]
                },
            )
        if request.method == "POST":
            assert resource == "captions"
            assert intents == [True]
            assert dict(request.url.params) == {"part": "snippet", "uploadType": "multipart"}
            assert request.headers["Content-Type"].startswith("multipart/related; boundary=")
            assert b'"videoId": "video-1"' in request.content
            assert b'"isDraft": false' in request.content
            assert srt in request.content
            if outcome == "rejected":
                return httpx.Response(400, json={"error": {"message": "Invalid metadata"}})
            if outcome == "timeout":
                raise httpx.ReadTimeout("response lost", request=request)
            if outcome == "conflict":
                return httpx.Response(409, json={"error": {"message": "captionExists"}})
            inserted = True
            if outcome == "conflict_applied":
                return httpx.Response(409, json={"error": {"message": "captionExists"}})
            if outcome == "timeout_applied":
                raise httpx.ReadTimeout("response lost after dispatch", request=request)
            return httpx.Response(200, json={"id": "wrong" if outcome == "wrong_id" else "manual"})
        if resource == "captions":
            rows = dict(before)
            if outcome == "drift":
                rows = {}
            if inserted:
                if outcome == "readback_error":
                    return httpx.Response(404, json={"error": {"message": "Unavailable"}})
                rows["manual"] = created
                if outcome == "old_track_missing":
                    rows.pop("auto")
            return httpx.Response(200, json={"items": [{"id": k, "snippet": v} for k, v in rows.items()]})
        assert resource == "manual"
        return httpx.Response(200, content=srt.replace(b"Test", b"Other") if outcome == "wrong_text" else srt)

    provider = _provider(tmp_path, handler, write_scope=outcome != "readonly")
    try:
        kwargs = dict(
            video_id="video-1",
            channel_id="owner",
            language="?" if outcome == "bad_language" else "ru",
            name="Lyrics",
            srt=srt,
            expected_before=before,
            before_dispatch=lambda: intents.append(True),
        )
        if outcome in {"wrong_owner", "drift", "existing", "bad_language", "missing_duration", "readonly"}:
            with pytest.raises((ValueError, YouTubeReleaseProviderError)):
                provider.insert_caption_srt(**kwargs)
            assert not intents
            assert "POST:captions" not in calls
        else:
            result = provider.insert_caption_srt(**kwargs)
            expected = (
                "verified"
                if outcome in {"verified", "timeout_applied", "conflict_applied"}
                else "confirmed_absent"
                if outcome == "rejected"
                else "may_exist"
            )
            assert result.provider_effect == expected
            assert calls.count("POST:captions") == 1
            if expected == "verified":
                assert result.remote_id == "manual"
    finally:
        provider.close()
