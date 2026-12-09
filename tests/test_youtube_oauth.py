from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from video_channel_manager.platforms.youtube.models import (
    InstalledClientConfig,
    OAuthToken,
    YouTubeConfigurationError,
)
from video_channel_manager.platforms.youtube.oauth import (
    OAuthFlowError,
    InstalledOAuthFlow,
    YOUTUBE_READONLY_SCOPE,
)


def _config(tmp_path: Path) -> InstalledClientConfig:
    path = tmp_path / "client_secret.json"
    path.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "desktop.apps.googleusercontent.com",
                    "project_id": "video-channel-manager",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
                    "client_secret": "secret",
                    "redirect_uris": ["http://localhost"],
                }
            }
        ),
        encoding="utf-8",
    )
    return InstalledClientConfig.from_file(path)


def test_desktop_client_config_accepts_google_metadata_and_builds_authorization_url(tmp_path: Path) -> None:
    config = _config(tmp_path)
    flow = InstalledOAuthFlow(config)
    url = flow.build_authorization_url(
        redirect_uri="http://127.0.0.1:4567/oauth2/callback",
        state="state-value",
        code_verifier="verifier-value",
        force_consent=True,
    )
    query = parse_qs(urlparse(url).query)
    assert query["client_id"] == [config.client_id]
    assert query["scope"] == [YOUTUBE_READONLY_SCOPE]
    assert query["access_type"] == ["offline"]
    assert query["prompt"] == ["consent"]
    assert query["code_challenge_method"] == ["S256"]
    assert "client_secret" not in query


def test_web_client_reports_actionable_error(tmp_path: Path) -> None:
    path = tmp_path / "client_secret.json"
    path.write_text(json.dumps({"web": {"client_id": "web-id", "client_secret": "secret"}}), encoding="utf-8")

    with pytest.raises(YouTubeConfigurationError, match="Web application"):
        InstalledClientConfig.from_file(path)


def test_exchange_and_refresh_preserve_refresh_token(tmp_path: Path) -> None:
    config = _config(tmp_path)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = request.content.decode()
        if "grant_type=authorization_code" in body:
            return httpx.Response(
                200,
                json={
                    "access_token": "access-1",
                    "refresh_token": "refresh-1",
                    "expires_in": 3600,
                    "scope": YOUTUBE_READONLY_SCOPE,
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(
            200,
            json={"access_token": "access-2", "expires_in": 3600, "scope": YOUTUBE_READONLY_SCOPE},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    flow = InstalledOAuthFlow(config, http_client=client)
    token = flow.exchange_code(code="code", redirect_uri="http://127.0.0.1/callback", code_verifier="verifier")
    refreshed = flow.refresh(token)
    assert token.refresh_token == "refresh-1"
    assert refreshed.access_token == "access-2"
    assert refreshed.refresh_token == "refresh-1"
    assert len(requests) == 2


def test_oauth_transport_failure_is_single_attempt_and_redacted(tmp_path: Path) -> None:
    config = _config(tmp_path)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout(
            f"lost response from {request.url} client_secret=secret",
            request=request,
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    flow = InstalledOAuthFlow(config, http_client=client)

    with pytest.raises(OAuthFlowError) as captured:
        flow.exchange_code(
            code="code-secret",
            redirect_uri="http://127.0.0.1/private-callback",
            code_verifier="verifier-secret",
        )

    message = str(captured.value)
    assert calls == 1
    assert "attempt(s)" in message
    assert "oauth2.googleapis.com" not in message
    assert "client_secret" not in message
    assert "code-secret" not in message
    assert "verifier-secret" not in message
    assert "private-callback" not in message


def test_oauth_refresh_transient_http_is_not_replayed_and_detail_is_redacted(tmp_path: Path) -> None:
    config = _config(tmp_path)
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            503,
            json={
                "error": "temporarily_unavailable",
                "error_description": "refresh-1 client_secret=secret https://private.example/token",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    flow = InstalledOAuthFlow(config, http_client=client)
    token = OAuthToken(
        access_token="access-1",
        refresh_token="refresh-1",
        expires_at=datetime.now(UTC) - timedelta(minutes=5),
        scopes=[YOUTUBE_READONLY_SCOPE],
    )

    with pytest.raises(OAuthFlowError) as captured:
        flow.refresh(token)

    message = str(captured.value)
    assert calls == 1
    assert "kind=transient_http" in message
    assert "attempts=1" in message
    assert "refresh-1" not in message
    assert "client_secret" not in message
    assert "private.example" not in message


def test_needs_refresh_uses_leeway() -> None:
    token = OAuthToken(
        access_token="a",
        refresh_token="r",
        expires_at=datetime.now(UTC) + timedelta(seconds=30),
    )
    assert token.needs_refresh(leeway_seconds=90)


def test_oauth_authorize_loopback_callback_and_error_guards(tmp_path: Path) -> None:
    import threading
    import urllib.error
    import urllib.request

    config = _config(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "access_token": "loopback-access",
                "refresh_token": "loopback-refresh",
                "expires_in": 3600,
                "scope": YOUTUBE_READONLY_SCOPE,
                "token_type": "Bearer",
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    flow = InstalledOAuthFlow(config, http_client=client)
    seen_urls: list[str] = []

    def simulate_browser(auth_url: str) -> bool:
        parsed = urlparse(auth_url)
        query = parse_qs(parsed.query)
        redirect_uri = query["redirect_uri"][0]
        state = query["state"][0]

        def _hit() -> None:
            wrong_url = redirect_uri.replace("/oauth2/callback", "/other")
            with pytest.raises(urllib.error.HTTPError) as http_err:
                urllib.request.urlopen(wrong_url, timeout=2)
            assert http_err.value.code == 404
            cb_url = f"{redirect_uri}?code=loopback-code&state={state}"
            with urllib.request.urlopen(cb_url, timeout=2) as resp:
                assert resp.status == 200
                assert b"Authorization received" in resp.read()

        t = threading.Thread(target=_hit, daemon=True)
        t.start()
        return True

    token = flow.authorize(
        timeout_seconds=5,
        force_consent=False,
        open_browser=simulate_browser,
        on_authorization_url=seen_urls.append,
    )
    assert token.access_token == "loopback-access"
    assert len(seen_urls) == 1
    assert "prompt=consent" not in seen_urls[0]

    # Timeout when no callback arrives
    with pytest.raises(OAuthFlowError, match="timed out"):
        flow.authorize(timeout_seconds=0, open_browser=lambda _u: True)

    # State mismatch
    def bad_state_browser(auth_url: str) -> bool:
        redirect_uri = parse_qs(urlparse(auth_url).query)["redirect_uri"][0]
        threading.Thread(
            target=lambda: urllib.request.urlopen(f"{redirect_uri}?code=x&state=wrong", timeout=2).read(),
            daemon=True,
        ).start()
        return True

    with pytest.raises(OAuthFlowError, match="state mismatch"):
        flow.authorize(timeout_seconds=5, open_browser=bad_state_browser)

    # Provider error callback
    def error_browser(auth_url: str) -> bool:
        q = parse_qs(urlparse(auth_url).query)
        redirect_uri, state = q["redirect_uri"][0], q["state"][0]
        threading.Thread(
            target=lambda: urllib.request.urlopen(
                f"{redirect_uri}?error=access_denied&state={state}", timeout=2
            ).read(),
            daemon=True,
        ).start()
        return True

    with pytest.raises(OAuthFlowError, match="access_denied"):
        flow.authorize(timeout_seconds=5, open_browser=error_browser)

    # Missing code callback
    def missing_code_browser(auth_url: str) -> bool:
        q = parse_qs(urlparse(auth_url).query)
        redirect_uri, state = q["redirect_uri"][0], q["state"][0]
        threading.Thread(
            target=lambda: urllib.request.urlopen(f"{redirect_uri}?state={state}", timeout=2).read(),
            daemon=True,
        ).start()
        return True

    with pytest.raises(OAuthFlowError, match="did not include an authorization code"):
        flow.authorize(timeout_seconds=5, open_browser=missing_code_browser)


def test_oauth_payload_and_refresh_validation_errors(tmp_path: Path) -> None:
    config = _config(tmp_path)

    # Missing refresh token
    flow_empty = InstalledOAuthFlow(
        config,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={}))),
    )
    no_refresh = OAuthToken(
        access_token="access",
        refresh_token=None,
        expires_at=datetime.now(UTC) + timedelta(minutes=10),
    )
    with pytest.raises(OAuthFlowError, match="do not contain a refresh token"):
        flow_empty.refresh(no_refresh)

    # Usable access token missing on exchange & refresh
    with pytest.raises(OAuthFlowError, match="usable access token"):
        flow_empty.exchange_code(code="c", redirect_uri="http://127.0.0.1/cb", code_verifier="v")
    with pytest.raises(OAuthFlowError, match="usable access token"):
        flow_empty.refresh(
            OAuthToken(access_token="a", refresh_token="r", expires_at=datetime.now(UTC) + timedelta(minutes=5))
        )

    # Non-JSON 400 response, invalid JSON 200 response, and non-dict 200 response
    responses = iter(
        [
            httpx.Response(400, text="plain error client_secret=secret"),
            httpx.Response(200, text="not-json"),
            httpx.Response(200, json=["list-payload"]),
        ]
    )
    flow_bad = InstalledOAuthFlow(
        config,
        http_client=httpx.Client(transport=httpx.MockTransport(lambda _r: next(responses))),
    )
    with pytest.raises(OAuthFlowError, match="HTTP 400"):
        flow_bad.exchange_code(code="c", redirect_uri="http://127.0.0.1/cb", code_verifier="v")
    with pytest.raises(OAuthFlowError, match="invalid JSON"):
        flow_bad.exchange_code(code="c", redirect_uri="http://127.0.0.1/cb", code_verifier="v")
    with pytest.raises(OAuthFlowError, match="non-object payload"):
        flow_bad.exchange_code(code="c", redirect_uri="http://127.0.0.1/cb", code_verifier="v")


def test_revocation_posts_refresh_token_once_to_fixed_google_endpoint(tmp_path: Path) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200)

    token = OAuthToken(
        access_token="test-access",
        refresh_token="test-refresh",
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        InstalledOAuthFlow(_config(tmp_path), http_client=client).revoke(token)
    assert len(requests) == 1
    request = requests[0]
    assert request.method == "POST"
    assert str(request.url) == "https://oauth2.googleapis.com/revoke"
    assert parse_qs(request.content.decode()) == {"token": ["test-refresh"]}
    assert "authorization" not in request.headers


@pytest.mark.parametrize("status", [302, 400, 429, 503])
def test_revocation_rejects_non_success_without_replay_or_redirect(tmp_path: Path, status: int) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            status,
            text="test-access-sensitive",
            headers={"Location": "https://other.invalid/revoke"},
        )

    token = OAuthToken(access_token="test-access-sensitive", expires_at=datetime.now(UTC))
    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        with pytest.raises(OAuthFlowError, match="revocation not confirmed") as captured:
            InstalledOAuthFlow(_config(tmp_path), http_client=client).revoke(token)
    assert len(requests) == 1
    assert "test-access-sensitive" not in str(captured.value)
    assert parse_qs(requests[0].content.decode()) == {"token": ["test-access-sensitive"]}


def test_revocation_timeout_is_ambiguous_and_not_replayed(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("test-sensitive-token", request=request)

    token = OAuthToken(access_token="test-sensitive-token", expires_at=datetime.now(UTC))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(OAuthFlowError, match="outcome unknown") as captured:
            InstalledOAuthFlow(_config(tmp_path), http_client=client).revoke(token)
    assert calls == 1
    assert "test-sensitive-token" not in str(captured.value)


def test_revocation_blank_credential_never_dispatches(tmp_path: Path) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200)

    token = OAuthToken(access_token=" ", expires_at=datetime.now(UTC))
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(OAuthFlowError, match="No usable credential"):
            InstalledOAuthFlow(_config(tmp_path), http_client=client).revoke(token)
    assert calls == 0


@pytest.mark.parametrize("status", [301, 302, 307, 308])
@pytest.mark.parametrize("operation", ["exchange", "refresh"])
def test_oauth_token_redirect_is_rejected_without_forwarding_credentials(
    tmp_path: Path, status: int, operation: str
) -> None:
    config = _config(tmp_path)
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status, headers={"Location": "https://destination.invalid/token"})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True) as client:
        flow = InstalledOAuthFlow(config, http_client=client)
        if operation == "exchange":

            def request():
                return flow.exchange_code(
                    code="synthetic-code", redirect_uri="http://127.0.0.1/callback", code_verifier="verifier"
                )

        else:

            def request():
                return flow.refresh(
                    OAuthToken(
                        access_token="synthetic-access",
                        refresh_token="synthetic-refresh",
                        expires_at=datetime.now(UTC) - timedelta(minutes=5),
                    )
                )

        with pytest.raises(OAuthFlowError, match=f"HTTP {status} redirect") as captured:
            request()
    assert len(requests) == 1
    assert str(requests[0].url) == config.token_uri
    assert "destination.invalid" not in str(captured.value)
    assert "synthetic-refresh" not in str(captured.value)
