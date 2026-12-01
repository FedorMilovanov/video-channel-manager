from __future__ import annotations

import json
from io import BytesIO, TextIOWrapper
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

import video_channel_manager.cli.instagram_production as instagram_cli
from video_channel_manager.cli.instagram_production import instagram_production_app
from video_channel_manager.config import get_settings
from video_channel_manager.instagram.production import (
    InstagramProductionError,
    InstagramPublicationLedger,
    InstagramRuntimeConfig,
    PublicationStatus,
)
from video_channel_manager.persistence import Database


def test_reconcile_default_preserves_legacy_local_service_signature(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, str | None, str | None]] = []

    def legacy_reconcile(
        key: str, *, published_media_id: str | None = None, observed_container_id: str | None = None
    ) -> object:
        calls.append((key, published_media_id, observed_container_id))
        return SimpleNamespace(status=PublicationStatus.PUBLISHED)

    service = SimpleNamespace(reconcile=legacy_reconcile, close=lambda: None)
    database = SimpleNamespace(close=lambda: None)
    monkeypatch.setattr(instagram_cli, "_open_reconciliation_service", lambda key: (service, database))
    monkeypatch.setattr(instagram_cli, "_resumable_upload_snapshot", lambda _db, _key: None)
    monkeypatch.setattr(instagram_cli, "_render_snapshot", lambda _snapshot, _child: None)

    result = CliRunner().invoke(instagram_production_app, ["reconcile", "local-legacy"])
    assert result.exit_code == 0, result.output
    assert calls == [("local-legacy", None, None)]


@pytest.mark.parametrize("variant", ["success", "override", "local", "provider-error"])
def test_reconcile_discovery_cli_is_opt_in_and_fail_closed(monkeypatch: pytest.MonkeyPatch, variant: str) -> None:
    calls: list[str] = []

    class FakeLocalResumableService:
        def close(self) -> None:
            calls.append("close-local")

    class FakeHttpsService:
        def discover_published_media(self, key: str) -> object:
            calls.append("get-only-discovery:" + key)
            if variant == "provider-error":
                raise InstagramProductionError("Provider evidence is ambiguous")
            return SimpleNamespace(status=PublicationStatus.PUBLISHED)

        def close(self) -> None:
            calls.append("close-https")

    service = FakeLocalResumableService() if variant == "local" else FakeHttpsService()
    database = SimpleNamespace(close=lambda: calls.append("close-db"))
    monkeypatch.setattr(instagram_cli, "InstagramLocalResumableService", FakeLocalResumableService)
    monkeypatch.setattr(instagram_cli, "_open_reconciliation_service", lambda _key: (service, database))
    monkeypatch.setattr(instagram_cli, "_resumable_upload_snapshot", lambda _db, _key: None)
    monkeypatch.setattr(instagram_cli, "_render_snapshot", lambda _snapshot, _child: calls.append("render"))

    args = ["reconcile", "exact-frozen-key", "--discover-published-media"]
    if variant == "override":
        args.extend(["--published-media-id", "123"])
    result = CliRunner().invoke(instagram_production_app, args)

    assert result.exit_code == (0 if variant == "success" else 2), result.output
    if variant in ("success", "provider-error"):
        assert "get-only-discovery:exact-frozen-key" in calls
    else:
        assert not any(x.startswith("get-only-discovery:") for x in calls)
    assert ("render" in calls) == (variant == "success")
    assert "close-db" in calls
    assert ("close-local" if variant == "local" else "close-https") in calls
    if variant == "override":
        assert "cannot be combined" in result.output
    if variant == "local":
        assert "public-HTTPS" in result.output
    if variant == "provider-error":
        assert "ambiguous" in result.output


def test_runtime_config_repr_redacts_access_token() -> None:
    token = "super-secret-instagram-token"
    config = InstagramRuntimeConfig(
        login_mode="instagram",
        graph_host="https://graph.instagram.com",
        api_version="v25.0",
        account_id="17841400000000000",
        expected_username="example_creator",
        access_token=token,
        writes_enabled=False,
        media_allowed_hosts=("cdn.example.com",),
        timeout_seconds=30.0,
        poll_interval_seconds=5.0,
        poll_attempts=24,
    )
    assert token not in repr(config)


def test_plan_is_provider_inert_without_instagram_credentials(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database_path = tmp_path / "provider-inert-plan.db"
    database_url = f"sqlite:///{database_path.as_posix()}"
    database = Database(database_url)
    database.create_schema()
    database.close()

    monkeypatch.setenv("VCM_DATABASE_URL", database_url)
    for variable in (
        "VCM_INSTAGRAM_GRAPH_API_VERSION",
        "VCM_INSTAGRAM_ACCOUNT_ID",
        "VCM_INSTAGRAM_ACCOUNT_USERNAME",
        "VCM_INSTAGRAM_ACCESS_TOKEN",
        "VCM_INSTAGRAM_MEDIA_ALLOWED_HOSTS",
    ):
        monkeypatch.delenv(variable, raising=False)
    # The host's actual .env may contain a different Instagram account.
    # Provider-inert planning must be tested without importing that file.
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    manifest_path = tmp_path / "plan.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "publication_key": "provider-inert.plan.001",
                "account_id": "17841400000000000",
                "video_url": "https://cdn.example.com/reel.mp4",
                "media_sha256": f"sha256:{'0' * 64}",
                "media_size_bytes": 1,
                "media_content_type": "video/mp4",
                "caption": "planned locally",
            }
        ),
        encoding="utf-8",
    )

    try:
        result = CliRunner().invoke(instagram_production_app, ["plan", str(manifest_path)])
    finally:
        get_settings.cache_clear()

    assert result.exit_code == 0, result.output

    database = Database(database_url)
    try:
        snapshot = InstagramPublicationLedger(database).get("provider-inert.plan.001")
        assert snapshot is not None
        assert snapshot.status == PublicationStatus.PLANNED
        assert snapshot.provider_container_id is None
        assert snapshot.provider_media_id is None
    finally:
        database.close()


def test_validate_public_is_credential_and_database_inert(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for variable in (
        "VCM_INSTAGRAM_GRAPH_API_VERSION",
        "VCM_INSTAGRAM_ACCOUNT_ID",
        "VCM_INSTAGRAM_ACCOUNT_USERNAME",
        "VCM_INSTAGRAM_ACCESS_TOKEN",
        "VCM_DATABASE_URL",
    ):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("VCM_INSTAGRAM_MEDIA_ALLOWED_HOSTS", '["cdn.example.com"]')
    monkeypatch.chdir(tmp_path)
    get_settings.cache_clear()

    media = b"public exact bytes"
    digest = __import__("hashlib").sha256(media).hexdigest()
    manifest_path = tmp_path / "validate-public.json"
    manifest_path.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "publication_key": "provider-inert.validate-public.001",
                "account_id": "17841400000000000",
                "video_url": "https://cdn.example.com/reel.mp4",
                "media_sha256": f"sha256:{digest}",
                "media_size_bytes": len(media),
                "media_content_type": "video/mp4",
                "caption": "",
            }
        ),
        encoding="utf-8",
    )

    calls: list[tuple[str, tuple[str, ...]]] = []

    def fake_verify(manifest, *, allowed_hosts, media_client):
        calls.append((str(manifest.video_url), allowed_hosts))
        assert media_client.headers.get("authorization") is None
        return {
            "video": {
                "url": str(manifest.video_url),
                "sha256": manifest.media_sha256,
                "size_bytes": manifest.media_size_bytes,
                "content_type": manifest.media_content_type,
            }
        }

    monkeypatch.setattr(instagram_cli, "verify_instagram_manifest_media", fake_verify)

    try:
        result = CliRunner().invoke(instagram_production_app, ["validate-public", str(manifest_path)])
    finally:
        get_settings.cache_clear()

    assert result.exit_code == 0, result.output
    assert calls == [("https://cdn.example.com/reel.mp4", ("cdn.example.com",))]
    assert "Instagram public media validation passed" in result.output
    assert "Meta provider calls/writes: none" in result.output


def _cp1252_console() -> tuple[BytesIO, TextIOWrapper, Console]:
    raw = BytesIO()
    stream = TextIOWrapper(raw, encoding="cp1252", errors="strict", newline="")
    console = Console(file=stream, force_terminal=False, color_system=None, width=200)
    return raw, stream, console


def test_validate_local_cyrillic_filename_is_safe_on_cp1252_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    video_path = tmp_path / "Что Это Такое - Shorts IG CLEAN.mp4"
    raw, stream, legacy_console = _cp1252_console()
    monkeypatch.setattr(instagram_cli, "console", legacy_console)

    evidence = SimpleNamespace(
        path=str(video_path),
        media_sha256=f"sha256:{'1' * 64}",
        media_size_bytes=123,
        structure=SimpleNamespace(moov_before_mdat=True, edit_list_paths=()),
        probe=SimpleNamespace(pixel_format="yuv420p", field_order="progressive"),
        binding=SimpleNamespace(
            ruleset_version="meta-instagram-reels-2026-09-v3",
            container="mp4",
            media_content_type="video/mp4",
            video_codec="h264",
            width=1080,
            height=1920,
            pixel_format="yuv420p",
            field_order="progressive",
            video_frame_rate_fps=30.0,
            video_bitrate_bps=3_600_000,
            audio_codec="aac",
            audio_sample_rate_hz=48_000,
            audio_channels=2,
            audio_bitrate_bps=128_000,
            duration_seconds=174.7,
            advisories=(),
        ),
        closed_gop=SimpleNamespace(
            closed_gop=True,
            intra_frame_count=35,
            idr_frame_count=35,
            nal_length_size=4,
        ),
    )
    monkeypatch.setattr(instagram_cli, "verify_local_reel", lambda _path: evidence)

    result = CliRunner().invoke(instagram_production_app, ["validate-local", str(video_path)])
    stream.flush()
    rendered = raw.getvalue().decode("cp1252")

    assert result.exit_code == 0, result.output
    assert "\\u0427\\u0442\\u043e" in rendered
    assert "Instagram local Reel validation passed" in rendered


def test_validate_public_cyrillic_manifest_error_is_safe_on_cp1252_console(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest_path = tmp_path / "манифест отсутствует.json"
    raw, stream, legacy_console = _cp1252_console()
    monkeypatch.setattr(instagram_cli, "console", legacy_console)

    result = CliRunner().invoke(instagram_production_app, ["validate-public", str(manifest_path)])
    stream.flush()
    rendered = raw.getvalue().decode("cp1252")

    assert result.exit_code == 2
    assert "\\u043c\\u0430\\u043d\\u0438\\u0444\\u0435\\u0441\\u0442" in rendered
    assert "Instagram public media validation failed" in rendered


def test_instagram_production_cli_helpers_and_commands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from video_channel_manager.instagram.production import (
        InstagramPublishManifest,
        InstagramProviderError,
    )

    # _console_safe_text LookupError fallback
    bogus_console = SimpleNamespace(file=SimpleNamespace(encoding="unknown-encoding-xyz"))
    monkeypatch.setattr(instagram_cli, "console", bogus_console)
    assert "\\u0427" in instagram_cli._console_safe_text("Что")
    monkeypatch.undo()

    # _enforce_local_reel_size missing file vs oversize
    instagram_cli._enforce_local_reel_size(tmp_path / "missing.mp4")
    big = tmp_path / "big.mp4"
    big.write_bytes(b"x")
    monkeypatch.setattr(instagram_cli, "_META_REEL_MAX_BYTES", 0)
    with pytest.raises(InstagramProductionError, match="accepts at most 0 bytes"):
        instagram_cli._enforce_local_reel_size(big)
    monkeypatch.setattr(instagram_cli, "_META_REEL_MAX_BYTES", 1_000_000_000)

    # _preflight_failure_message branches
    err_190 = InstagramProviderError("expired", error_code="190")
    assert "Facebook Login credential" in instagram_cli._preflight_failure_message(err_190, login_mode="facebook")
    assert "Instagram credential" in instagram_cli._preflight_failure_message(err_190, login_mode="instagram")
    assert instagram_cli._preflight_failure_message(InstagramProductionError("plain"), login_mode=None) == "plain"

    # Open service helpers + status + plan + preflight + publish + publish-local
    db_url = f"sqlite:///{tmp_path / 'ig.db'}"
    settings = SimpleNamespace(
        database_url=db_url,
        instagram_writes_enabled=False,
        instagram_access_token="secret-token",
        instagram_account_id="17841400000000001",
        instagram_expected_username="thelegendarypoet",
        instagram_login_mode="instagram",
        instagram_facebook_page_id=None,
        instagram_api_version="v22.0",
        instagram_graph_base_url="https://graph.instagram.com",
        instagram_rupload_base_url="https://rupload.facebook.com",
        instagram_media_allowed_hosts=("cdn.example.com",),
        instagram_request_timeout_seconds=10.0,
        instagram_poll_interval_seconds=1.0,
        instagram_poll_timeout_seconds=5.0,
    )
    monkeypatch.setattr(instagram_cli, "get_settings", lambda: settings)
    monkeypatch.setattr(
        InstagramRuntimeConfig,
        "from_settings",
        classmethod(
            lambda cls, _s: InstagramRuntimeConfig(
                login_mode="instagram",
                graph_host="graph.instagram.com",
                api_version="v22.0",
                account_id="17841400000000001",
                expected_username="thelegendarypoet",
                access_token="secret-token",
                writes_enabled=False,
                media_allowed_hosts=("cdn.example.com",),
                timeout_seconds=10.0,
                poll_interval_seconds=1.0,
                poll_attempts=3,
            )
        ),
    )

    svc, db = instagram_cli._open_service()
    db.create_schema()
    svc.close()
    assert instagram_cli._resumable_upload_snapshot(db, "missing") is None
    db.close()

    local_svc, local_db = instagram_cli._open_local_service()
    local_svc.close()
    local_db.close()

    rec_svc, rec_db = instagram_cli._open_reconciliation_service("missing")
    rec_svc.close()
    rec_db.close()

    manifest = InstagramPublishManifest(
        publication_key="pub-1",
        account_id="17841400000000001",
        video_url="https://cdn.example.com/reel.mp4",
        media_sha256="sha256:" + "1" * 64,
        media_size_bytes=1024,
        caption="Test caption",
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")

    # plan mismatch vs success
    settings.instagram_account_id = "other-account"
    assert CliRunner().invoke(instagram_production_app, ["plan", str(manifest_path)]).exit_code == 2
    settings.instagram_account_id = "17841400000000001"
    res_plan = CliRunner().invoke(instagram_production_app, ["plan", str(manifest_path)])
    assert res_plan.exit_code == 0, res_plan.output

    # status unknown vs known
    assert CliRunner().invoke(instagram_production_app, ["status", "unknown-key"]).exit_code == 2
    res_status = CliRunner().invoke(instagram_production_app, ["status", "pub-1"])
    assert res_status.exit_code == 0, res_status.output

    # preflight pass and fail
    monkeypatch.setattr(
        instagram_cli,
        "_open_service",
        lambda: (
            SimpleNamespace(
                config=SimpleNamespace(login_mode="facebook"),
                preflight=lambda: {"account_id": "17841400000000001", "ok": True},
                publish=lambda _m, *, execute: (_ for _ in ()).throw(InstagramProductionError("writes disabled")),
                close=lambda: None,
            ),
            SimpleNamespace(close=lambda: None),
        ),
    )
    assert CliRunner().invoke(instagram_production_app, ["preflight"]).exit_code == 0
    assert CliRunner().invoke(instagram_production_app, ["publish", str(manifest_path)]).exit_code == 2

    monkeypatch.setattr(
        instagram_cli,
        "_open_service",
        lambda: (
            SimpleNamespace(
                config=SimpleNamespace(login_mode="facebook"),
                preflight=lambda: (_ for _ in ()).throw(err_190),
                close=lambda: None,
            ),
            SimpleNamespace(close=lambda: None),
        ),
    )
    res_pf_fail = CliRunner().invoke(instagram_production_app, ["preflight"])
    assert res_pf_fail.exit_code == 2
    assert "Facebook Login" in res_pf_fail.output

    # validate-local failure & publish-local failure
    monkeypatch.setattr(
        instagram_cli,
        "verify_local_reel",
        lambda _p: (_ for _ in ()).throw(InstagramProductionError("bad mp4")),
    )
    assert CliRunner().invoke(instagram_production_app, ["validate-local", str(big)]).exit_code == 2

    monkeypatch.setattr(
        instagram_cli,
        "_open_local_service",
        lambda: (
            SimpleNamespace(
                config=SimpleNamespace(account_id="17841400000000001"),
                publish_local=lambda *_a, **_kw: (_ for _ in ()).throw(InstagramProductionError("writes disabled")),
                close=lambda: None,
            ),
            SimpleNamespace(close=lambda: None),
        ),
    )
    monkeypatch.setattr(instagram_cli, "build_local_publish_manifest", lambda *_a, **_kw: manifest)
    assert (
        CliRunner()
        .invoke(instagram_production_app, ["publish-local", str(big), "--publication-key", "pub-local"])
        .exit_code
        == 2
    )
