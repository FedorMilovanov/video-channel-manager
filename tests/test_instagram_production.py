from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from video_channel_manager.config.settings import AppSettings
from video_channel_manager.instagram.production import (
    InstagramConfigurationError,
    InstagramIdentityMismatchError,
    InstagramMediaVerificationError,
    InstagramProductionError,
    InstagramProductionService,
    InstagramProviderClient,
    InstagramPublicationLedger,
    InstagramPublishManifest,
    InstagramReconciliationRequired,
    InstagramRuntimeConfig,
    InstagramWriteGateError,
    PublicationStatus,
    verify_instagram_manifest_media,
)
from video_channel_manager.persistence import Database


ACCOUNT_ID = "17841400000000000"
USERNAME = "example_creator"
API_VERSION = "v25.0"
MEDIA_BYTES = b"verified reel bytes"
MEDIA_SHA256 = f"sha256:{hashlib.sha256(MEDIA_BYTES).hexdigest()}"
MEDIA_URL = "https://cdn.example.com/reel.mp4"


def _config(
    *, writes_enabled: bool = True, media_allowed_hosts: tuple[str, ...] = ("cdn.example.com",)
) -> InstagramRuntimeConfig:
    return InstagramRuntimeConfig(
        login_mode="instagram",
        graph_host="https://graph.instagram.com",
        api_version=API_VERSION,
        account_id=ACCOUNT_ID,
        expected_username=USERNAME,
        access_token="test-token",
        writes_enabled=writes_enabled,
        media_allowed_hosts=media_allowed_hosts,
        timeout_seconds=1.0,
        poll_interval_seconds=0.0,
        poll_attempts=2,
    )


def _manifest(*, key: str = "test.reel.001", caption: str = "Caption") -> InstagramPublishManifest:
    return InstagramPublishManifest(
        publication_key=key,
        account_id=ACCOUNT_ID,
        video_url=MEDIA_URL,
        media_sha256=MEDIA_SHA256,
        media_size_bytes=len(MEDIA_BYTES),
        media_content_type="video/mp4",
        caption=caption,
    )


@contextmanager
def _ledger() -> Iterator[InstagramPublicationLedger]:
    database = Database("sqlite:///:memory:")
    database.create_schema()
    try:
        yield InstagramPublicationLedger(database)
    finally:
        database.close()


@contextmanager
def _shared_ledgers(path: Path) -> Iterator[tuple[InstagramPublicationLedger, InstagramPublicationLedger]]:
    database_url = f"sqlite:///{path.as_posix()}"
    first_database = Database(database_url)
    first_database.create_schema()
    second_database = Database(database_url)
    try:
        yield InstagramPublicationLedger(first_database), InstagramPublicationLedger(second_database)
    finally:
        second_database.close()
        first_database.close()


def _response(request: httpx.Request, status_code: int, payload: dict[str, object]) -> httpx.Response:
    return httpx.Response(status_code, request=request, json=payload)


def _media_response(request: httpx.Request, content: bytes = MEDIA_BYTES) -> httpx.Response:
    return httpx.Response(
        200,
        request=request,
        content=content,
        headers={"Content-Type": "video/mp4", "Content-Length": str(len(content))},
    )


@contextmanager
def _provider_client(config: InstagramRuntimeConfig, handler: httpx.MockTransport) -> Iterator[InstagramProviderClient]:
    with httpx.Client(transport=handler) as graph_client, httpx.Client(transport=handler) as media_client:
        yield InstagramProviderClient(config, client=graph_client, media_client=media_client)


def test_manifest_requires_public_https_media() -> None:
    with pytest.raises(ValidationError):
        InstagramPublishManifest(
            publication_key="bad-http",
            account_id=ACCOUNT_ID,
            video_url="http://cdn.example.com/reel.mp4",
            media_sha256=MEDIA_SHA256,
            media_size_bytes=len(MEDIA_BYTES),
        )
    with pytest.raises(ValidationError):
        InstagramPublishManifest(
            publication_key="bad-local",
            account_id=ACCOUNT_ID,
            video_url="https://127.0.0.1/reel.mp4",
            media_sha256=MEDIA_SHA256,
            media_size_bytes=len(MEDIA_BYTES),
        )


def test_manifest_cover_requires_complete_integrity_contract() -> None:
    with pytest.raises(ValidationError, match="cover_url requires"):
        InstagramPublishManifest(
            publication_key="bad-cover",
            account_id=ACCOUNT_ID,
            video_url=MEDIA_URL,
            media_sha256=MEDIA_SHA256,
            media_size_bytes=len(MEDIA_BYTES),
            cover_url="https://cdn.example.com/cover.jpg",
        )


def test_runtime_config_refuses_missing_identity_token_and_version() -> None:
    settings = AppSettings(_env_file=None)
    with pytest.raises(InstagramConfigurationError, match="VCM_INSTAGRAM_GRAPH_API_VERSION"):
        InstagramRuntimeConfig.from_settings(settings)


def test_allowed_media_hosts_load_from_json_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VCM_INSTAGRAM_MEDIA_ALLOWED_HOSTS", '["cdn.example.com", "media.example.net"]')
    settings = AppSettings(_env_file=None)
    assert settings.instagram_media_allowed_hosts == ("cdn.example.com", "media.example.net")


def test_write_gate_blocks_before_any_provider_request() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _response(request, 500, {})

    config = _config(writes_enabled=False)
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramWriteGateError):
            service.publish(_manifest(), execute=True)
        assert requests == []


def test_preflight_requires_exact_provider_identity() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, 200, {"id": "different", "username": USERNAME})

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramIdentityMismatchError):
            service.preflight()


def test_container_creation_claim_has_one_winner_across_database_clients(tmp_path: Path) -> None:
    with _shared_ledgers(tmp_path / "container-claim.db") as (first, second):
        manifest = _manifest(key="container-claim")
        first.ensure_planned(manifest)
        claimed = first.claim_container_request(manifest.publication_key)
        assert claimed.status == PublicationStatus.CONTAINER_REQUESTED
        assert claimed.container_requested_at is not None

        with pytest.raises(InstagramReconciliationRequired, match="Container creation claim refused"):
            second.claim_container_request(manifest.publication_key)

        current = second.get(manifest.publication_key)
        assert current is not None
        assert current.status == PublicationStatus.CONTAINER_REQUESTED
        assert current.attempt_count == 1


def test_publish_claim_has_one_winner_across_database_clients(tmp_path: Path) -> None:
    with _shared_ledgers(tmp_path / "publish-claim.db") as (first, second):
        manifest = _manifest(key="publish-claim")
        first.ensure_planned(manifest)
        first.claim_container_request(manifest.publication_key)
        first.transition(
            manifest.publication_key,
            PublicationStatus.READY,
            expected_statuses={PublicationStatus.CONTAINER_REQUESTED},
            container_id="container-claim",
            provider_status="FINISHED",
        )

        claimed = first.claim_publish_request(manifest.publication_key, "container-claim")
        assert claimed.status == PublicationStatus.PUBLISH_REQUESTED
        assert claimed.publish_requested_at is not None

        with pytest.raises(InstagramReconciliationRequired, match="Publish claim refused"):
            second.claim_publish_request(manifest.publication_key, "container-claim")

        current = second.get(manifest.publication_key)
        assert current is not None
        assert current.status == PublicationStatus.PUBLISH_REQUESTED
        assert current.attempt_count == 2


def test_media_publish_extended_read_wait_keeps_other_graph_timeouts_short() -> None:
    observed: dict[str, dict[str, float | None]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        timeout = request.extensions.get("timeout")
        assert isinstance(timeout, dict)
        observed[request.url.path] = timeout
        if request.method == "GET" and request.url.path.endswith("/container-timeout"):
            return _response(request, 200, {"status_code": "FINISHED"})
        if request.method == "POST" and request.url.path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            return _response(request, 200, {"id": "media-timeout"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _provider_client(config, transport) as client:
        assert client.get_container_status("container-timeout")[0] == "FINISHED"
        assert client.publish_container("container-timeout") == "media-timeout"

    normal = observed["/v25.0/container-timeout"]
    publish = observed[f"/v25.0/{ACCOUNT_ID}/media_publish"]
    assert normal["read"] == 1.0
    assert normal["connect"] == normal["write"] == 1.0
    assert publish["read"] == 120.0
    assert publish["connect"] == publish["write"] == 1.0


def test_successful_reel_publish_is_durable_and_idempotent() -> None:
    writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            assert "authorization" not in request.headers
            return _media_response(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME, "account_type": "CREATOR"})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": [{"quota_usage": 1, "config": {"quota_total": 100}}]})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            writes.append("container")
            return _response(request, 200, {"id": "container-1"})
        if request.method == "GET" and path.endswith("/container-1"):
            return _response(request, 200, {"status_code": "FINISHED", "status": "ready"})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            writes.append("publish")
            return _response(request, 200, {"id": "media-1"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        first = service.publish(_manifest(), execute=True)
        second = service.publish(_manifest(), execute=True)

        assert first.status == PublicationStatus.PUBLISHED
        assert first.provider_media_id == "media-1"
        assert second.status == PublicationStatus.PUBLISHED
        assert writes == ["container", "publish"]
        durable = ledger.get("test.reel.001")
        assert durable is not None
        assert durable.provider_container_id == "container-1"
        assert durable.provider_media_id == "media-1"
        assert durable.container_requested_at is not None
        assert durable.publish_requested_at is not None
        assert durable.published_at is not None
        assert durable.attempt_count == 2


def test_container_transport_ambiguity_blocks_blind_duplicate_creation() -> None:
    create_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal create_calls
        if request.url.host == "cdn.example.com":
            return _media_response(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            create_calls += 1
            raise httpx.ReadTimeout("container response lost", request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        manifest = _manifest(key="container-unknown")

        with pytest.raises(InstagramReconciliationRequired, match="Container creation result"):
            service.publish(manifest, execute=True)
        current = ledger.get(manifest.publication_key)
        assert current is not None
        assert current.status == PublicationStatus.CONTAINER_UNKNOWN
        assert current.provider_container_id is None
        assert create_calls == 1

        with pytest.raises(InstagramReconciliationRequired):
            service.publish(manifest, execute=True)
        assert create_calls == 1

        with pytest.raises(InstagramReconciliationRequired, match="supply exact provider container evidence"):
            service.reconcile(manifest.publication_key)


def test_exact_container_evidence_resolves_creation_ambiguity_to_ready() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "GET" and path.endswith("/container-evidence"):
            return _response(request, 200, {"status_code": "FINISHED", "status": "ready"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        manifest = _manifest(key="container-reconcile")
        ledger.ensure_planned(manifest)
        ledger.claim_container_request(manifest.publication_key)
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.CONTAINER_UNKNOWN,
            expected_statuses={PublicationStatus.CONTAINER_REQUESTED},
            error_code="InstagramTransportError",
            error_message="response lost",
        )
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)

        resolved = service.reconcile(manifest.publication_key, observed_container_id="container-evidence")
        assert resolved.status == PublicationStatus.READY
        assert resolved.provider_container_id == "container-evidence"


def test_media_sha_mismatch_is_terminal_and_causes_zero_provider_posts() -> None:
    graph_posts: list[str] = []
    wrong_bytes = b"x" * len(MEDIA_BYTES)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            return _media_response(request, wrong_bytes)
        if request.method == "POST":
            graph_posts.append(request.url.path)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramMediaVerificationError) as error:
            service.publish(_manifest(key="bad-sha"), execute=True)
        assert error.value.error_code == "video_sha256_mismatch"
        assert graph_posts == []
        durable = ledger.get("bad-sha")
        assert durable is not None
        assert durable.status == PublicationStatus.TERMINAL_FAILURE


def test_media_size_mismatch_is_terminal_and_causes_zero_provider_posts() -> None:
    graph_posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            return httpx.Response(
                200,
                request=request,
                content=MEDIA_BYTES,
                headers={"Content-Type": "video/mp4", "Content-Length": str(len(MEDIA_BYTES) + 1)},
            )
        if request.method == "POST":
            graph_posts.append(request.url.path)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramMediaVerificationError) as error:
            service.publish(_manifest(key="bad-size"), execute=True)
        assert error.value.error_code == "video_size_mismatch"
        assert graph_posts == []


def test_trusted_github_release_redirect_is_verified_by_exact_bytes() -> None:
    release_url = "https://github.com/owner/repo/releases/download/instagram-staging/reel.mp4"
    asset_url = "https://release-assets.githubusercontent.com/release/reel.mp4?sig=test"
    manifest = InstagramPublishManifest(
        publication_key="trusted-release-redirect",
        account_id=ACCOUNT_ID,
        video_url=release_url,
        media_sha256=MEDIA_SHA256,
        media_size_bytes=len(MEDIA_BYTES),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "github.com":
            return httpx.Response(302, request=request, headers={"Location": asset_url})
        if request.url.host == "release-assets.githubusercontent.com":
            return httpx.Response(
                200,
                request=request,
                content=MEDIA_BYTES,
                headers={
                    "Content-Type": "application/octet-stream",
                    "Content-Length": str(len(MEDIA_BYTES)),
                },
            )
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, timeout=1.0) as media_client:
        proof = verify_instagram_manifest_media(
            manifest,
            allowed_hosts=("github.com", "release-assets.githubusercontent.com"),
            media_client=media_client,
        )

    assert proof["video"] == {
        "url": release_url,
        "sha256": MEDIA_SHA256,
        "size_bytes": len(MEDIA_BYTES),
        "content_type": "video/mp4",
    }


def test_allowlisted_redirect_chain_above_three_hops_is_refused_before_provider_post() -> None:
    graph_posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            hop = int(request.url.params.get("hop", "0"))
            return httpx.Response(
                302,
                request=request,
                headers={"Location": f"https://cdn.example.com/reel.mp4?hop={hop + 1}"},
            )
        if request.method == "POST":
            graph_posts.append(request.url.path)
        if request.method == "GET" and request.url.path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and request.url.path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramMediaVerificationError) as error:
            service.publish(_manifest(key="redirect-over-limit"), execute=True)
        assert error.value.error_code == "video_redirect_refused"
        assert graph_posts == []


def test_media_redirect_is_refused_before_provider_post() -> None:
    graph_posts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            return httpx.Response(302, request=request, headers={"Location": "https://other.example/reel.mp4"})
        if request.method == "POST":
            graph_posts.append(request.url.path)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramMediaVerificationError) as error:
            service.publish(_manifest(key="redirect"), execute=True)
        assert error.value.error_code == "video_redirect_refused"
        assert graph_posts == []


def test_untrusted_media_host_is_refused_before_media_fetch_or_provider_post() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config(media_allowed_hosts=())
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        with pytest.raises(InstagramConfigurationError, match="VCM_INSTAGRAM_MEDIA_ALLOWED_HOSTS"):
            service.publish(_manifest(key="untrusted-host"), execute=True)
        assert all(request.method == "GET" for request in requests)
        assert all(request.url.host == "graph.instagram.com" for request in requests)


def test_unknown_publish_result_never_reopens_ready_from_finished_status() -> None:
    publish_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal publish_calls
        if request.url.host == "cdn.example.com":
            return _media_response(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            return _response(request, 200, {"id": "container-ambiguous"})
        if request.method == "GET" and path.endswith("/container-ambiguous"):
            return _response(request, 200, {"status_code": "FINISHED"})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            publish_calls += 1
            raise httpx.ReadTimeout("provider response lost", request=request)
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        manifest = _manifest(key="ambiguous")

        with pytest.raises(InstagramReconciliationRequired):
            service.publish(manifest, execute=True)
        unknown = ledger.get(manifest.publication_key)
        assert unknown is not None
        assert unknown.status == PublicationStatus.PUBLISH_UNKNOWN
        assert publish_calls == 1

        with pytest.raises(InstagramReconciliationRequired):
            service.publish(manifest, execute=True)
        assert publish_calls == 1

        reconciled = service.reconcile(manifest.publication_key)
        assert reconciled.status == PublicationStatus.PUBLISH_UNKNOWN
        assert reconciled.provider_status == "FINISHED"
        assert publish_calls == 1


@pytest.mark.parametrize("variant", ["valid", "wrong-caption", "duplicate", "paged", "old-timestamp"])
def test_discover_published_reel_exact_provider_evidence_fails_closed(variant: str) -> None:
    requests: list[tuple[str, str]] = []
    manifest = _manifest(key="discover-existing", caption="Frozen title\nFull original caption")
    now = datetime.now(UTC).isoformat()
    matching = {
        "id": "18000000000000001",
        "caption": manifest.caption,
        "media_type": "VIDEO",
        "media_product_type": "REELS",
        "permalink": "https://www.instagram.com/reel/AbCdE_123/",
        "timestamp": "2020-01-01T00:00:00+00:00" if variant == "old-timestamp" else now,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "GET" and path.endswith("/container-discover"):
            return _response(request, 200, {"status_code": "PUBLISHED"})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/media"):
            entries = [matching.copy()]
            if variant == "wrong-caption":
                entries[0]["caption"] = "different original caption"
            if variant == "duplicate":
                entries.append({**matching, "id": "18000000000000002"})
            page: dict[str, object] = {"data": entries}
            if variant == "paged":
                page["paging"] = {"next": "https://graph.instagram.com/page/2"}
            return _response(request, 200, page)
        raise AssertionError(f"Unexpected provider call: {request.method} {request.url}")

    config = _config(writes_enabled=False)
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        ledger.ensure_planned(manifest)
        ledger.claim_container_request(manifest.publication_key)
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.READY,
            expected_statuses={PublicationStatus.CONTAINER_REQUESTED},
            container_id="container-discover",
            provider_status="FINISHED",
        )
        ledger.claim_publish_request(manifest.publication_key, "container-discover")
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.PUBLISH_UNKNOWN,
            expected_statuses={PublicationStatus.PUBLISH_REQUESTED},
        )
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)
        if variant == "valid":
            proven = service.discover_published_media(manifest.publication_key)
            assert proven.status == PublicationStatus.PUBLISHED
            assert proven.provider_media_id == "18000000000000001"
            assert proven.provider_container_id == "container-discover"
            assert proven.last_error_code is None
        else:
            with pytest.raises(InstagramReconciliationRequired):
                service.discover_published_media(manifest.publication_key)
            current = ledger.get(manifest.publication_key)
            assert current is not None
            assert current.status == PublicationStatus.PUBLISHED_UNRESOLVED
            assert current.provider_media_id is None
        assert all(method == "GET" for method, _ in requests)


def test_media_discovery_requires_known_ambiguous_final_publish() -> None:
    config = _config(writes_enabled=False)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"No provider call allowed: {request.method} {request.url}")

    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        manifest = _manifest(key="planned-discovery")
        ledger.ensure_planned(manifest)
        service = InstagramProductionService(config, ledger, client=client)
        with pytest.raises(InstagramReconciliationRequired, match="ambiguous final publish"):
            service.discover_published_media(manifest.publication_key)


def test_manual_media_id_is_restricted_to_ambiguous_publish_with_known_container() -> None:
    config = _config()

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"No provider call expected: {request.method} {request.url}")

    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        manifest = _manifest(key="manual-media-id")
        ledger.ensure_planned(manifest)
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)

        with pytest.raises(InstagramProductionError, match="ambiguous publish"):
            service.reconcile(manifest.publication_key, published_media_id="media-not-proven")


def test_reconcile_published_container_never_republishes_without_exact_media_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "GET" and path.endswith("/container-published"):
            return _response(request, 200, {"status_code": "PUBLISHED"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    with _ledger() as ledger, _provider_client(config, transport) as client:
        manifest = _manifest(key="published-unknown")
        ledger.ensure_planned(manifest)
        ledger.claim_container_request(manifest.publication_key)
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.READY,
            expected_statuses={PublicationStatus.CONTAINER_REQUESTED},
            container_id="container-published",
            provider_status="FINISHED",
        )
        ledger.claim_publish_request(manifest.publication_key, "container-published")
        ledger.transition(
            manifest.publication_key,
            PublicationStatus.PUBLISH_UNKNOWN,
            expected_statuses={PublicationStatus.PUBLISH_REQUESTED},
        )
        service = InstagramProductionService(config, ledger, client=client, sleep=lambda _: None)

        unresolved = service.reconcile(manifest.publication_key)
        assert unresolved.status == PublicationStatus.PUBLISHED_UNRESOLVED
        with pytest.raises(InstagramReconciliationRequired):
            service.publish(manifest, execute=True)

        resolved = service.reconcile(manifest.publication_key, published_media_id="media-exact-evidence")
        assert resolved.status == PublicationStatus.PUBLISHED
        assert resolved.provider_media_id == "media-exact-evidence"


def test_publication_key_cannot_be_rebound_to_different_content() -> None:
    with _ledger() as ledger:
        ledger.ensure_planned(_manifest(key="stable", caption="one"))
        with pytest.raises(InstagramProductionError, match="different canonical content"):
            ledger.ensure_planned(_manifest(key="stable", caption="two"))


def test_provider_inert_manifest_media_verifier_sends_no_authorization_header() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.url.host == "cdn.example.com"
        assert "authorization" not in request.headers
        assert request.headers.get("accept") == "video/mp4"
        return _media_response(request)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, timeout=1.0) as media_client:
        evidence = verify_instagram_manifest_media(
            _manifest(key="validate-public-no-auth"),
            allowed_hosts=("cdn.example.com",),
            media_client=media_client,
        )

    assert len(requests) == 1
    assert evidence["video"] == {
        "url": MEDIA_URL,
        "sha256": MEDIA_SHA256,
        "size_bytes": len(MEDIA_BYTES),
        "content_type": "video/mp4",
    }


def test_provider_inert_manifest_media_verifier_refuses_redirect_and_untrusted_host() -> None:
    def redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            request=request,
            headers={"Location": "https://other.example/reel.mp4"},
        )

    redirect_transport = httpx.MockTransport(redirect_handler)
    with httpx.Client(transport=redirect_transport, timeout=1.0) as media_client:
        with pytest.raises(InstagramMediaVerificationError) as error:
            verify_instagram_manifest_media(
                _manifest(key="validate-public-redirect"),
                allowed_hosts=("cdn.example.com",),
                media_client=media_client,
            )
        assert error.value.error_code == "video_redirect_refused"

    requests: list[httpx.Request] = []

    def unexpected_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise AssertionError("untrusted media must fail before network access")

    unexpected_transport = httpx.MockTransport(unexpected_handler)
    with httpx.Client(transport=unexpected_transport, timeout=1.0) as media_client:
        with pytest.raises(InstagramConfigurationError, match="VCM_INSTAGRAM_MEDIA_ALLOWED_HOSTS"):
            verify_instagram_manifest_media(
                _manifest(key="validate-public-untrusted"),
                allowed_hosts=(),
                media_client=media_client,
            )
    assert requests == []


def test_transient_container_error_can_recover_to_finished_without_duplicate_creation() -> None:
    writes: list[str] = []
    container_statuses = iter(
        [
            {"status_code": "ERROR", "status": "Error: Media upload has failed with error code 2207077"},
            {"status_code": "FINISHED", "status": "ready"},
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            return _media_response(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            writes.append("container")
            return _response(request, 200, {"id": "container-transient-error"})
        if request.method == "GET" and path.endswith("/container-transient-error"):
            return _response(request, 200, next(container_statuses))
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            writes.append("publish")
            return _response(request, 200, {"id": "media-transient-error"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    sleeps: list[float] = []
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=sleeps.append)
        result = service.publish(_manifest(key="transient-container-error"), execute=True)

        assert result.status == PublicationStatus.PUBLISHED
        assert result.provider_container_id == "container-transient-error"
        assert result.provider_media_id == "media-transient-error"
        assert writes == ["container", "publish"]
        assert sleeps == [0.0]


def test_repeated_container_error_is_terminal_without_media_publish() -> None:
    writes: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "cdn.example.com":
            return _media_response(request)
        path = request.url.path
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}"):
            return _response(request, 200, {"id": ACCOUNT_ID, "username": USERNAME})
        if request.method == "GET" and path.endswith(f"/{ACCOUNT_ID}/content_publishing_limit"):
            return _response(request, 200, {"data": []})
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media"):
            writes.append("container")
            return _response(request, 200, {"id": "container-persistent-error"})
        if request.method == "GET" and path.endswith("/container-persistent-error"):
            return _response(
                request,
                200,
                {"status_code": "ERROR", "status": "Error: Media upload has failed with error code 2207077"},
            )
        if request.method == "POST" and path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            writes.append("publish")
            return _response(request, 200, {"id": "should-not-publish"})
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    config = _config()
    transport = httpx.MockTransport(handler)
    sleeps: list[float] = []
    with _ledger() as ledger, _provider_client(config, transport) as client:
        service = InstagramProductionService(config, ledger, client=client, sleep=sleeps.append)
        result = service.publish(_manifest(key="persistent-container-error"), execute=True)

        assert result.status == PublicationStatus.TERMINAL_FAILURE
        assert result.provider_container_id == "container-persistent-error"
        assert result.provider_media_id is None
        assert result.publish_requested_at is None
        assert writes == ["container"]
        assert sleeps == [0.0]


def test_public_url_container_status_omits_unsupported_video_status() -> None:
    """Meta returns HTTP 400 / 2207065 if a video_url container GET asks for video_status."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path.endswith("/container-url-finished")
        if "video_status" in request.url.params["fields"]:
            return _response(
                request,
                400,
                {
                    "error": {
                        "code": 100,
                        "error_subcode": 2207065,
                        "message": "video_status is invalid for this media type",
                    }
                },
            )
        assert request.url.params["fields"] == "status_code,status"
        return _response(request, 200, {"status_code": "FINISHED", "status": "ready"})

    with _provider_client(_config(), httpx.MockTransport(handler)) as client:
        assert client.get_container_status("container-url-finished") == ("FINISHED", "ready")


def test_public_url_container_in_progress_preserves_pending_without_unsupported_fields() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["fields"] == "status_code,status"
        return _response(request, 200, {"status_code": "IN_PROGRESS", "status": "still processing"})

    with _provider_client(_config(), httpx.MockTransport(handler)) as client:
        assert client.get_container_status("container-url-pending") == ("IN_PROGRESS", "still processing")


def test_public_url_container_error_uses_official_status_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["fields"] == "status_code,status"
        return _response(request, 200, {"status_code": "ERROR", "status": "Video fetch failed"})

    with _provider_client(_config(), httpx.MockTransport(handler)) as client:
        assert client.get_container_status("container-url-error") == ("ERROR", "Video fetch failed")


def test_manifest_runtime_config_ledger_and_provider_error_guards() -> None:
    from pydantic import SecretStr

    from video_channel_manager.instagram.production import (
        InstagramProviderError,
        require_instagram_media_host,
    )

    # Manifest URL & cover integrity validators
    with pytest.raises(ValidationError, match="public host"):
        InstagramPublishManifest(
            publication_key="k",
            account_id=ACCOUNT_ID,
            video_url="https://localhost/reel.mp4",
            media_sha256=MEDIA_SHA256,
            media_size_bytes=len(MEDIA_BYTES),
            media_content_type="video/mp4",
            caption="c",
        )

    cover_bytes = b"jpeg-cover"
    cover_sha = f"sha256:{hashlib.sha256(cover_bytes).hexdigest()}"
    # Global IP address accepted on video_url/cover_url validator
    ip_manifest = InstagramPublishManifest(
        publication_key="k-ip",
        account_id=ACCOUNT_ID,
        video_url="https://93.184.216.34/reel.mp4",
        media_sha256=MEDIA_SHA256,
        media_size_bytes=len(MEDIA_BYTES),
        media_content_type="video/mp4",
        caption="c",
        cover_url="https://cdn.example.com/cover.jpg",
        cover_sha256=cover_sha,
        cover_size_bytes=len(cover_bytes),
        cover_content_type="image/jpeg",
        thumb_offset_ms=500,
    )
    assert ip_manifest.thumb_offset_ms == 500

    with pytest.raises(ValidationError, match="Cover integrity fields require cover_url"):
        InstagramPublishManifest(
            publication_key="k-cov",
            account_id=ACCOUNT_ID,
            video_url=MEDIA_URL,
            media_sha256=MEDIA_SHA256,
            media_size_bytes=len(MEDIA_BYTES),
            media_content_type="video/mp4",
            caption="c",
            cover_sha256=cover_sha,
        )

    with pytest.raises(InstagramConfigurationError, match="empty"):
        require_instagram_media_host(ip_manifest.video_url, ())

    # Cover verification in verify_instagram_manifest_media + transport failure
    def media_handler(req: httpx.Request) -> httpx.Response:
        if str(req.url).endswith("cover.jpg"):
            return httpx.Response(
                200,
                request=req,
                content=cover_bytes,
                headers={"Content-Type": "image/jpeg", "Content-Length": str(len(cover_bytes))},
            )
        return _media_response(req)

    manifest_with_cover = InstagramPublishManifest(
        publication_key="k-with-cover",
        account_id=ACCOUNT_ID,
        video_url=MEDIA_URL,
        media_sha256=MEDIA_SHA256,
        media_size_bytes=len(MEDIA_BYTES),
        media_content_type="video/mp4",
        caption="c",
        cover_url="https://cdn.example.com/cover.jpg",
        cover_sha256=cover_sha,
        cover_size_bytes=len(cover_bytes),
        cover_content_type="image/jpeg",
        thumb_offset_ms=250,
    )
    with httpx.Client(transport=httpx.MockTransport(media_handler)) as mc:
        verified = verify_instagram_manifest_media(
            manifest_with_cover,
            allowed_hosts=("cdn.example.com",),
            media_client=mc,
        )
        assert "cover" in verified

    def net_fail(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=req)

    with httpx.Client(transport=httpx.MockTransport(net_fail)) as mc:
        with pytest.raises(InstagramMediaVerificationError):
            verify_instagram_manifest_media(_manifest(), allowed_hosts=("cdn.example.com",), media_client=mc)

    # RuntimeConfig proxy, graph_host mismatch, write_gate, require_media_host
    with pytest.raises(InstagramConfigurationError, match="loopback HTTP"):
        InstagramRuntimeConfig(
            login_mode="instagram",
            graph_host="https://graph.instagram.com",
            api_version=API_VERSION,
            account_id=ACCOUNT_ID,
            expected_username=USERNAME,
            access_token="t",
            writes_enabled=True,
            media_allowed_hosts=("cdn.example.com",),
            timeout_seconds=1.0,
            poll_interval_seconds=0.0,
            poll_attempts=1,
            meta_proxy_url="https://evil.example.com:8080",
        )

    bad_settings = AppSettings.model_construct(
        instagram_graph_api_version="v25.0",
        instagram_account_id=ACCOUNT_ID,
        instagram_access_token=SecretStr("tok"),
        instagram_login_mode="instagram",
        instagram_graph_host="https://graph.facebook.com",
        instagram_account_username=USERNAME,
        instagram_writes_enabled=False,
        instagram_media_allowed_hosts=("cdn.example.com",),
        instagram_request_timeout_seconds=5.0,
        instagram_poll_interval_seconds=1.0,
        instagram_poll_attempts=2,
        instagram_meta_proxy_url=None,
    )
    with pytest.raises(InstagramConfigurationError, match="requires graph host"):
        InstagramRuntimeConfig.from_settings(bad_settings)

    cfg = _config()
    with pytest.raises(InstagramWriteGateError, match="pass --execute"):
        cfg.require_write_gate(execute=False)
    cfg.require_media_host(_manifest().video_url)

    # Ledger unconditional transition (expected_statuses=None) & unknown key errors
    with _ledger() as ledger:
        with pytest.raises(InstagramProductionError, match="Unknown publication key"):
            ledger.get_manifest("missing-key")
        with pytest.raises(InstagramProductionError, match="Unknown publication key"):
            ledger.transition("missing-key", PublicationStatus.PLANNED)

        m = _manifest(key="uncond-key")
        ledger.ensure_planned(m)
        snap = ledger.transition(
            "uncond-key",
            PublicationStatus.PUBLISHED,
            expected_statuses=None,
            container_id="c-1",
            media_id="m-1",
            provider_status="PUBLISHED",
            error_code=None,
            error_message=None,
            increment_attempt=True,
            container_requested=True,
            publish_requested=True,
            published=True,
        )
        assert snap.status == PublicationStatus.PUBLISHED
        assert snap.provider_container_id == "c-1"
        assert snap.provider_media_id == "m-1"
        assert snap.attempt_count == 1
        assert snap.published_at is not None

        # Reconcile guards on service
        with _provider_client(cfg, httpx.MockTransport(lambda r: _response(r, 200, {}))) as client:
            svc = InstagramProductionService(cfg, ledger, client=client)
            with pytest.raises(InstagramProductionError, match="Unknown publication key"):
                svc.reconcile("no-such-key")
            with pytest.raises(InstagramProductionError, match="Unknown publication key"):
                svc.discover_published_media("no-such-key")
            assert svc.reconcile("uncond-key").status == PublicationStatus.PUBLISHED
            with pytest.raises(InstagramProductionError, match="does not accept reconciliation overrides"):
                svc.reconcile("uncond-key", published_media_id="override")

    # ProviderClient response malformed payload guards
    def bad_provider_handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/non-json-err"):
            return httpx.Response(502, request=req, content=b"plain gateway error")
        if req.url.path.endswith("/non-obj"):
            return httpx.Response(200, request=req, json=[1, 2])
        if req.url.path.endswith(f"/{ACCOUNT_ID}/media"):
            return _response(req, 200, {})
        if req.url.path.endswith("/no-status"):
            return _response(req, 200, {"id": "no-status"})
        if req.url.path.endswith(f"/{ACCOUNT_ID}/media_publish"):
            return _response(req, 200, {})
        raise AssertionError(req.url)

    with _provider_client(cfg, httpx.MockTransport(bad_provider_handler)) as client:
        with pytest.raises(InstagramProviderError, match="HTTP 502"):
            client._request("GET", "non-json-err")
        with pytest.raises(InstagramProviderError, match="non-object JSON"):
            client._request("GET", "non-obj")
        with pytest.raises(InstagramProviderError, match="did not include an id"):
            client.create_reel_container(manifest_with_cover)
        with pytest.raises(InstagramProviderError, match="did not include status_code"):
            client.get_container_status("no-status")
        with pytest.raises(InstagramProviderError, match="did not include a media id"):
            client.publish_container("c-1")
