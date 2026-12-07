from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event

import httpx
import pytest

from video_channel_manager.platforms.http import RequestRateLimiter, RetryPolicy
from video_channel_manager.platforms.youtube.client import YouTubeApiClient, YouTubeApiError
from video_channel_manager.platforms.youtube.comments import YouTubeCommentError, YouTubeCommentWriter
from video_channel_manager.platforms.youtube.models import (
    ChannelIdentity,
    InstalledClientConfig,
    OAuthToken,
    YouTubeAccount,
)
from video_channel_manager.platforms.youtube.oauth import InstalledOAuthFlow, YOUTUBE_FORCE_SSL_SCOPE
from video_channel_manager.platforms.youtube.privacy import (
    CandidateOAuthTokenStore,
    PRIVACY_POLICY_BLOB,
    PRIVACY_POLICY_URL,
    privacy_receipt_path,
    require_current_privacy_consent,
)
from video_channel_manager.platforms.youtube.store import ProjectQuotaGuard, TokenStore
from video_channel_manager.platforms.youtube.writer import YouTubeDescriptionWriter, YouTubeWriteError
from video_channel_manager.youtube_release_provider import YouTubeReleaseProvider, YouTubeReleaseProviderError

_CONFIG = InstalledClientConfig(client_id="privacy-test", client_secret="privacy-test")


def _token(*, expired: bool = True) -> OAuthToken:
    expires_at = datetime.now(UTC) - timedelta(minutes=5) if expired else datetime.now(UTC) + timedelta(hours=1)
    return OAuthToken(
        access_token="privacy-test-access",
        refresh_token="privacy-test-refresh",
        scopes=[YOUTUBE_FORCE_SSL_SCOPE],
        expires_at=expires_at,
    )


def _store(tmp_path: Path, *, alias: str = "account", channel_id: str = "UC1") -> TokenStore:
    store = TokenStore(tmp_path)
    store.save_token(alias, _token())
    store.save_account(
        YouTubeAccount(
            alias=alias,
            token_file=str(store.token_path(alias)),
            channels=[ChannelIdentity(channel_id=channel_id, title="Test channel", url="")],
        )
    )
    return store


def _no_http(_: httpx.Request) -> httpx.Response:
    pytest.fail("Privacy admission must fail before any provider HTTP request")


def _client(store: TokenStore, alias: str = "account") -> YouTubeApiClient:
    return YouTubeApiClient(
        client_config=_CONFIG,
        token_store=store,
        account_alias=alias,
        http_client=httpx.Client(transport=httpx.MockTransport(_no_http)),
        api_base_url="https://youtube.test",
    )


def _writer(store: TokenStore, alias: str = "account") -> YouTubeDescriptionWriter:
    return YouTubeDescriptionWriter(
        client_config=_CONFIG,
        token_store=store,
        account_alias=alias,
        http_client=httpx.Client(transport=httpx.MockTransport(_no_http)),
        api_base_url="https://youtube.test",
    )


def _comments(store: TokenStore, alias: str = "account") -> YouTubeCommentWriter:
    return YouTubeCommentWriter(
        client_config=_CONFIG,
        token_store=store,
        account_alias=alias,
        http_client=httpx.Client(transport=httpx.MockTransport(_no_http)),
        api_base_url="https://youtube.test",
    )


def _release(store: TokenStore, alias: str = "account") -> YouTubeReleaseProvider:
    return YouTubeReleaseProvider(
        client_config=_CONFIG,
        token_store=store,
        account_alias=alias,
        http_client=httpx.Client(transport=httpx.MockTransport(_no_http)),
        api_base_url="https://youtube.test",
    )


def _write_receipt(store: TokenStore, alias: str = "account", channel_id: str = "UC1") -> Path:
    path = privacy_receipt_path(store, alias)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "account_alias": alias,
                "channel_ids": [channel_id],
                "policy_git_blob": PRIVACY_POLICY_BLOB,
                "policy_url": PRIVACY_POLICY_URL,
                "accepted_at": datetime.now(UTC).isoformat(),
            }
        ),
        encoding="utf-8",
    )
    return path


def test_unregistered_alias_is_rejected_before_refresh_or_provider_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = TokenStore(tmp_path)
    store.save_token("account", _token())
    refresh_calls = 0

    def forbidden_refresh(*args, **kwargs):
        nonlocal refresh_calls
        refresh_calls += 1
        pytest.fail("An unregistered alias must block OAuth refresh")

    monkeypatch.setattr(InstalledOAuthFlow, "refresh", forbidden_refresh)
    api = _client(store)
    writer = _writer(store)
    comments = _comments(store)
    release = _release(store)
    try:
        with pytest.raises(YouTubeApiError, match="privacy policy consent"):
            api._get("channels", params={"part": "snippet", "mine": "true"})
        with pytest.raises(YouTubeWriteError, match="privacy policy consent"):
            writer._token(require_write=False)
        with pytest.raises(YouTubeCommentError, match="privacy policy consent"):
            comments._token(require_write=False)
        with pytest.raises(YouTubeReleaseProviderError, match="privacy policy consent"):
            release._token(require_write=False)
        assert refresh_calls == 0
    finally:
        api.close()
        writer.close()
        comments.close()
        release.close()


def test_all_four_stored_token_boundaries_block_missing_consent_before_refresh_or_http(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = _store(tmp_path)
    refresh_calls = 0

    def forbidden_refresh(*args, **kwargs):
        nonlocal refresh_calls
        refresh_calls += 1
        pytest.fail("A missing privacy receipt must block OAuth refresh")

    monkeypatch.setattr(InstalledOAuthFlow, "refresh", forbidden_refresh)
    api = _client(store)
    writer = _writer(store)
    comments = _comments(store)
    release = _release(store)
    try:
        with pytest.raises(YouTubeApiError, match="privacy policy consent"):
            api._get("channels", params={"part": "snippet", "mine": "true"})
        with pytest.raises(YouTubeWriteError, match="privacy policy consent"):
            writer._token(require_write=False)
        with pytest.raises(YouTubeCommentError, match="privacy policy consent"):
            comments._token(require_write=False)
        with pytest.raises(YouTubeReleaseProviderError, match="privacy policy consent"):
            release._token(require_write=False)
        assert refresh_calls == 0
    finally:
        api.close()
        writer.close()
        comments.close()
        release.close()


def test_receipt_is_rechecked_for_each_request_on_a_long_lived_client(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.save_token("account", _token(expired=False))
    receipt = _write_receipt(store)
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"items": []})

    client = YouTubeApiClient(
        client_config=_CONFIG,
        token_store=store,
        account_alias="account",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://youtube.test",
    )
    try:
        assert client._get("channels", params={"part": "snippet", "mine": "true"}) == {"items": []}
        receipt.unlink()
        with pytest.raises(YouTubeApiError, match="privacy policy consent"):
            client._get("channels", params={"part": "snippet", "mine": "true"})
        assert calls == 1
    finally:
        client.close()


def test_candidate_oauth_proof_allows_only_minimal_owner_channel_identity_read(tmp_path: Path) -> None:
    pending = CandidateOAuthTokenStore(
        tmp_path,
        _token(expired=False),
        account_alias="new-account",
        accepted_at=datetime.now(UTC).isoformat(),
    )
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith("/channels")
        assert request.url.params["mine"] == "true"
        assert request.url.params["part"] == "snippet"
        return httpx.Response(200, json={"items": [{"id": "UC-new", "snippet": {"title": "New"}}]})

    client = YouTubeApiClient(
        client_config=_CONFIG,
        token_store=pending,
        account_alias="new-account",
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
        api_base_url="https://youtube.test",
    )
    writer = _writer(pending, "new-account")
    comments = _comments(pending, "new-account")
    release = _release(pending, "new-account")
    try:
        assert client.list_my_channels()[0].ref.remote_id == "UC-new"
        with pytest.raises(ValueError, match="already been consumed"):
            client.list_my_channels()
        with pytest.raises(YouTubeApiError, match="fresh interactive privacy acceptance"):
            client._get("channels", params={"part": "snippet", "mine": "true"})
        with pytest.raises(YouTubeApiError, match="minimal owner-channel identity read"):
            client._get("videos", params={"part": "snippet", "id": "video-1"})
        with pytest.raises(YouTubeWriteError, match="Candidate OAuth consent"):
            writer._token(require_write=False)
        with pytest.raises(YouTubeCommentError, match="Candidate OAuth consent"):
            comments._token(require_write=False)
        with pytest.raises(YouTubeReleaseProviderError, match="Candidate OAuth consent"):
            release._token(require_write=False)
        assert calls == 1
    finally:
        client.close()
        writer.close()
        comments.close()
        release.close()


def test_missing_or_mismatched_candidate_acceptance_is_rejected(tmp_path: Path) -> None:
    store = CandidateOAuthTokenStore(tmp_path, _token(expired=False), account_alias="new-account")
    with pytest.raises(ValueError, match="fresh interactive privacy acceptance"):
        require_current_privacy_consent(store, "new-account", allow_candidate_oauth=True)
    accepted = CandidateOAuthTokenStore(
        tmp_path,
        _token(expired=False),
        account_alias="new-account",
        accepted_at=datetime.now(UTC).isoformat(),
    )
    with pytest.raises(ValueError, match="another account"):
        accepted.load_token("other-account")


@pytest.mark.parametrize("defect", ["wrong-channel-set", "old-policy", "future-timestamp"])
def test_persisted_receipt_must_match_exact_identity_policy_and_time(tmp_path: Path, defect: str) -> None:
    store = _store(tmp_path)
    path = _write_receipt(store)
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if defect == "wrong-channel-set":
        receipt["channel_ids"] = ["UC-other"]
    elif defect == "old-policy":
        receipt["policy_git_blob"] = "0" * 40
    else:
        receipt["accepted_at"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError):
        require_current_privacy_consent(store, "account")


@pytest.mark.parametrize(
    "boundary",
    ["api", "description", "comment", "release-read", "release-status", "release-mutation"],
)
@pytest.mark.parametrize("case", ["first-revoked", "retry-revoked", "retry-intact", "second-request"])
def test_consent_rechecked_before_actual_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str, case: str
) -> None:
    store = _store(tmp_path)
    store.save_token("account", _token(expired=False))
    receipt = _write_receipt(store)
    calls = 0
    quota_attempts = 0
    sleeps = 0

    def forbidden_refresh(*args, **kwargs):
        pytest.fail("A dispatch admission check must not refresh OAuth")

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1 and case in {"retry-revoked", "retry-intact"}:
            return httpx.Response(503)
        return httpx.Response(200, json={"items": []})

    def sleep(_: float) -> None:
        nonlocal sleeps
        sleeps += 1
        if case == "retry-revoked":
            receipt.unlink()

    def quota_guard(request, method, resource, *, before_dispatch=None):
        nonlocal quota_attempts
        if before_dispatch is not None:
            before_dispatch()
        quota_attempts += 1
        if before_dispatch is not None:
            before_dispatch()
        return request()

    def revoke_during_wait() -> float:
        receipt.unlink()
        return 0.0

    monkeypatch.setattr(InstalledOAuthFlow, "refresh", forbidden_refresh)
    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        kwargs = {
            "client_config": _CONFIG,
            "token_store": store,
            "account_alias": "account",
            "http_client": transport,
            "api_base_url": "https://youtube.test",
            "retry_policy": RetryPolicy(max_attempts=2),
            "sleep": sleep,
        }
        if boundary == "api":
            adapter = YouTubeApiClient(**kwargs)
            error = YouTubeApiError

            def request():
                return adapter._get("channels", params={"part": "snippet", "mine": "true"})

        elif boundary == "description":
            adapter = YouTubeDescriptionWriter(**kwargs)
            error = YouTubeWriteError

            def request():
                return adapter._request("GET", "videos", params={"part": "snippet", "id": "test"})

        elif boundary == "comment":
            adapter = YouTubeCommentWriter(**kwargs)
            error = YouTubeCommentError

            def request():
                return adapter._request("GET", "comments", params={"part": "snippet", "id": "test"})

        else:
            adapter = YouTubeReleaseProvider(**kwargs)
            error = YouTubeReleaseProviderError

            def request():
                if boundary == "release-status":
                    return adapter.query_upload_status(
                        session_url="https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test",
                        media_size_bytes=100,
                    )
                if boundary == "release-mutation":
                    return adapter._mutation_request("POST", "https://youtube.test/videos", resource="videos")
                return adapter._safe_request("GET", "https://youtube.test/videos", resource="videos")

        monkeypatch.setattr(adapter, "_quota_guard", quota_guard)
        try:
            if case == "first-revoked":
                monkeypatch.setattr(adapter.request_limiter, "wait", revoke_during_wait)
                with pytest.raises(error, match="privacy policy consent"):
                    request()
                assert calls == quota_attempts == sleeps == 0
            elif case == "second-request":
                request()
                receipt.unlink()
                with pytest.raises(error, match="privacy policy consent"):
                    request()
                assert calls == quota_attempts == 1
                assert sleeps == 0
            elif boundary == "release-mutation":
                # A 503 mutation response must not be blindly retried, even with valid consent.
                request()
                assert calls == quota_attempts == 1
                assert sleeps == 0
            elif case == "retry-revoked":
                with pytest.raises(error, match="privacy policy consent"):
                    request()
                assert calls == quota_attempts == sleeps == 1
            else:
                request()
                assert calls == quota_attempts == 2
                assert sleeps == 1
        finally:
            adapter.close()


@pytest.mark.parametrize("boundary", ["BEGIN IMMEDIATE", "COMMIT"])
@pytest.mark.parametrize("revoke", [False, True])
def test_consent_rechecked_across_real_sqlite_admission_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str, revoke: bool
) -> None:
    store = _store(tmp_path)
    store.save_token("account", _token(expired=False))
    receipt = _write_receipt(store)
    config = InstalledClientConfig(client_id="123-privacy-test.apps.googleusercontent.com", client_secret="test")
    calls = 0

    def handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"items": []})

    reached = Event()
    real_connect = sqlite3.connect

    def trace(statement: str) -> None:
        if statement == boundary:
            reached.set()

    def traced_connect(*args, **kwargs):
        db = real_connect(*args, **kwargs)
        db.set_trace_callback(trace)
        return db

    with httpx.Client(transport=httpx.MockTransport(handler)) as transport:
        client = YouTubeApiClient(
            client_config=config,
            token_store=store,
            account_alias="account",
            http_client=transport,
            api_base_url="https://youtube.test",
        )
        guard = client._quota_guard
        assert isinstance(guard, ProjectQuotaGuard)
        guard.budget_status()  # Initialize the real ledger before taking the competing lock.
        with closing(real_connect(guard.path)) as blocker, ThreadPoolExecutor(max_workers=1) as pool:
            assert blocker.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
            if boundary == "BEGIN IMMEDIATE":
                blocker.execute("BEGIN IMMEDIATE")
            else:
                blocker.execute("BEGIN")
                blocker.execute("SELECT COUNT(*) FROM attempts").fetchone()
            monkeypatch.setattr(sqlite3, "connect", traced_connect)
            future = pool.submit(client._get, "channels", params={"part": "snippet", "mine": "true"})
            try:
                # The trace marks the exact SQL boundary. The held lock prevents
                # that operation from finishing until the receipt decision.
                assert reached.wait(timeout=5), f"Did not reach {boundary}"
                if revoke:
                    receipt.unlink()
            finally:
                blocker.rollback()
            if revoke:
                with pytest.raises(YouTubeApiError, match="privacy policy consent"):
                    future.result(timeout=15)
            else:
                assert future.result(timeout=15) == {"items": []}
        client.close()

    assert calls == int(not revoke)
    # BEGIN rejection must be free; a post-COMMIT rejection retains the
    # already committed conservative admission, not a provider request count.
    expected = int(not revoke or boundary == "COMMIT")
    with closing(real_connect(guard.path)) as db:
        assert db.execute("SELECT COALESCE(SUM(count), 0) FROM attempts").fetchone() == (expected,)
        assert db.execute("SELECT COALESCE(SUM(units), 0) FROM quota_usage").fetchone() == (expected,)


@pytest.mark.parametrize("boundary", ["api", "description", "comment", "release"])
def test_consent_rechecked_before_oauth_refresh_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, boundary: str
) -> None:
    store = _store(tmp_path)
    receipt = _write_receipt(store)
    before = store.token_path("account").read_bytes()
    waits = 0

    def revoke_during_refresh_wait(self: RequestRateLimiter) -> float:
        nonlocal waits
        waits += 1
        receipt.unlink()
        return 0.0

    monkeypatch.setattr(RequestRateLimiter, "wait", revoke_during_refresh_wait)
    if boundary == "api":
        adapter = _client(store)
        error = YouTubeApiError

        def request():
            return adapter._get("channels", params={"part": "snippet", "mine": "true"})

    elif boundary == "description":
        adapter = _writer(store)
        error = YouTubeWriteError

        def request():
            return adapter._token(require_write=False)

    elif boundary == "comment":
        adapter = _comments(store)
        error = YouTubeCommentError

        def request():
            return adapter._token(require_write=False)

    else:
        adapter = _release(store)
        error = YouTubeReleaseProviderError

        def request():
            return adapter._token(require_write=False)

    try:
        # All four helpers use a forbidden MockTransport: any OAuth or API
        # HTTP request after the receipt deletion fails the test.
        with pytest.raises(error, match="privacy policy consent"):
            request()
        assert waits == 1
        assert not receipt.exists()
        assert store.token_path("account").read_bytes() == before
    finally:
        adapter.close()
