from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import httpx
import pytest

import video_channel_manager.platforms.http as http_lifecycle_module
from video_channel_manager.platforms.http import HttpClientOwner
from video_channel_manager.platforms.vk.client import VkApiClient
from video_channel_manager.platforms.vk.models import VkAccessToken
from video_channel_manager.platforms.vk.store import VkTokenStore
from video_channel_manager.platforms.vk.thumbnails import VkThumbnailWriter
from video_channel_manager.platforms.vk.writer import VkVideoWriter
from video_channel_manager.platforms.youtube.client import YouTubeApiClient
from video_channel_manager.platforms.youtube.comments import YouTubeCommentWriter
from video_channel_manager.platforms.youtube.oauth import InstalledOAuthFlow
from video_channel_manager.platforms.youtube.writer import YouTubeDescriptionWriter

ROOT = Path(__file__).resolve().parents[1]


class RecordingHttpClient:
    def __init__(self) -> None:
        self.post_count = 0
        self.close_count = 0

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        del kwargs
        self.post_count += 1
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"response": [{"id": 42, "first_name": "Test", "last_name": "User"}]},
        )

    def close(self) -> None:
        self.close_count += 1


def _token_store(tmp_path: Path) -> VkTokenStore:
    store = VkTokenStore(tmp_path)
    store.save_token("synthetic-vk-lifecycle", VkAccessToken(access_token="access", user_id=42))
    return store


def test_vk_reader_creates_one_client_and_reuses_it_for_multiple_calls(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    created: list[RecordingHttpClient] = []

    def client_factory(**kwargs: Any) -> RecordingHttpClient:
        assert kwargs["timeout"] == 45.0
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        client = RecordingHttpClient()
        created.append(client)
        return client

    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", client_factory)
    client = VkApiClient(
        token_store=_token_store(tmp_path),
        account_alias="synthetic-vk-lifecycle",
        api_base_url="https://example.test/method",
    )

    assert client.owns_http_client is True
    assert client.get_current_user().user_id == 42
    assert client.get_current_user().user_id == 42
    assert len(created) == 1
    assert created[0].post_count == 2

    client.close()
    client.close()
    assert created[0].close_count == 1


def test_provider_never_closes_an_injected_client(tmp_path: Path) -> None:
    external = RecordingHttpClient()
    client = VkApiClient(
        token_store=_token_store(tmp_path),
        account_alias="synthetic-vk-lifecycle",
        http_client=external,  # type: ignore[arg-type]
        api_base_url="https://example.test/method",
    )

    assert client.owns_http_client is False
    assert client.get_current_user().user_id == 42
    client.close()
    assert external.close_count == 0


def test_owned_client_closes_on_context_exit(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    owned = RecordingHttpClient()
    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", lambda **_: owned)

    with VkApiClient(
        token_store=_token_store(tmp_path),
        account_alias="synthetic-vk-lifecycle",
        api_base_url="https://example.test/method",
    ) as client:
        assert client.get_current_user().user_id == 42

    assert owned.close_count == 1


def test_provider_clients_share_the_lifecycle_contract() -> None:
    for provider_class in (
        VkApiClient,
        VkVideoWriter,
        VkThumbnailWriter,
        YouTubeApiClient,
        YouTubeCommentWriter,
        YouTubeDescriptionWriter,
        InstalledOAuthFlow,
    ):
        assert issubclass(provider_class, HttpClientOwner)


def test_provider_request_methods_do_not_construct_per_call_clients() -> None:
    offenders: list[str] = []
    for relative_path in (
        "src/video_channel_manager/platforms/vk/client.py",
        "src/video_channel_manager/platforms/vk/writer.py",
        "src/video_channel_manager/platforms/vk/thumbnails.py",
        "src/video_channel_manager/platforms/youtube/client.py",
        "src/video_channel_manager/platforms/youtube/comments.py",
        "src/video_channel_manager/platforms/youtube/writer.py",
        "src/video_channel_manager/platforms/youtube/oauth.py",
    ):
        path = ROOT / relative_path
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name):
                continue
            if node.func.value.id == "httpx" and node.func.attr == "Client":
                offenders.append(f"{relative_path}:{node.lineno}")
    assert offenders == []


def test_http_client_owner_defaults_trust_env_false_and_allows_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[bool] = []

    def client_factory(**kwargs: Any) -> RecordingHttpClient:
        seen.append(kwargs["trust_env"])
        return RecordingHttpClient()

    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", client_factory)

    default_owner = HttpClientOwner()
    default_owner._initialize_http_client(None, timeout=10.0)
    default_owner.close()

    opt_in_owner = HttpClientOwner()
    opt_in_owner._initialize_http_client(None, timeout=10.0, trust_env=True)
    opt_in_owner.close()

    assert seen == [False, True]


def test_token_bearing_provider_clients_disable_trust_env_and_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_channel_manager.lordchrist_telegraph_publisher import HttpxLiveTransport
    from video_channel_manager.platforms.instagram.identity_client import InstagramFacebookIdentityClient

    seen_owner_kwargs: list[dict[str, Any]] = []

    def owner_factory(**kwargs: Any) -> RecordingHttpClient:
        seen_owner_kwargs.append(kwargs)
        return RecordingHttpClient()

    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", owner_factory)
    identity = InstagramFacebookIdentityClient(
        user_access_token="user-tok",
        debug_authorization_token="debug-tok",
        api_version="v23.0",
    )
    identity.close()

    telegraph = HttpxLiveTransport(timeout_seconds=15.0)
    telegraph.close()

    assert len(seen_owner_kwargs) == 2
    for kwargs in seen_owner_kwargs:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False


def test_http_client_owner_defaults_follow_redirects_false_and_allows_explicit_opt_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[bool] = []

    def client_factory(**kwargs: Any) -> RecordingHttpClient:
        seen.append(kwargs["follow_redirects"])
        return RecordingHttpClient()

    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", client_factory)

    default_owner = HttpClientOwner()
    default_owner._initialize_http_client(None, timeout=10.0)
    default_owner.close()

    opt_in_owner = HttpClientOwner()
    opt_in_owner._initialize_http_client(None, timeout=10.0, follow_redirects=True)
    opt_in_owner.close()

    assert seen == [False, True]


def test_vk_and_youtube_token_bearing_clients_disable_trust_env_and_redirects(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    from video_channel_manager.platforms.youtube.models import InstalledClientConfig
    from video_channel_manager.platforms.youtube.store import TokenStore
    from video_channel_manager.youtube_release_provider import YouTubeReleaseProvider

    seen_kwargs: list[dict[str, Any]] = []

    def owner_factory(**kwargs: Any) -> RecordingHttpClient:
        seen_kwargs.append(kwargs)
        return RecordingHttpClient()

    monkeypatch.setattr(http_lifecycle_module.httpx, "Client", owner_factory)

    vk_store = _token_store(tmp_path / "vk")
    yt_config = InstalledClientConfig(
        client_id="client-id",
        client_secret="client-secret",
        auth_uri="https://accounts.google.com/o/oauth2/auth",
        token_uri="https://oauth2.googleapis.com/token",
        redirect_uris=("http://127.0.0.1/callback",),
    )
    yt_store = TokenStore(tmp_path / "yt")

    clients = [
        VkApiClient(token_store=vk_store, account_alias="synthetic-vk-lifecycle"),
        VkVideoWriter(token_store=vk_store, account_alias="synthetic-vk-lifecycle"),
        VkThumbnailWriter(token_store=vk_store, account_alias="synthetic-vk-lifecycle"),
        YouTubeApiClient(client_config=yt_config, token_store=yt_store, account_alias="synthetic-yt"),
        YouTubeCommentWriter(client_config=yt_config, token_store=yt_store, account_alias="synthetic-yt"),
        YouTubeDescriptionWriter(client_config=yt_config, token_store=yt_store, account_alias="synthetic-yt"),
        InstalledOAuthFlow(yt_config),
        YouTubeReleaseProvider(client_config=yt_config, token_store=yt_store, account_alias="synthetic-yt"),
    ]
    for client in clients:
        client.close()

    assert len(seen_kwargs) == len(clients)
    for kwargs in seen_kwargs:
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
