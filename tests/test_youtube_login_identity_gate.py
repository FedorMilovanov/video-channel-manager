"""Reauthorization must not overwrite a trusted YouTube alias before owner GET."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from typer.testing import CliRunner

import video_channel_manager.cli.youtube as youtube_cli
from video_channel_manager.cli.app import app
from video_channel_manager.platforms.youtube import (
    ChannelIdentity,
    OAuthToken,
    TokenStore,
    YouTubeAccount,
    YOUTUBE_FORCE_SSL_SCOPE,
    YOUTUBE_READONLY_SCOPE,
)

RUNNER = CliRunner()
POET = "UC-78ys2S3cQ3lpqgXfo-SvQ"
LORD_GOD = "UCeSJsC6go2c9pdJCuUI1BYA"


def _token(value: str, scopes: list[str]) -> OAuthToken:
    return OAuthToken(
        access_token=value,
        refresh_token="refresh-placeholder",
        scopes=scopes,
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


def _setup(monkeypatch, tmp_path: Path, *, claimed_id: str, grant_scopes: list[str]):
    store = TokenStore(tmp_path)
    store.save_token("legendary-poet", _token("original", [YOUTUBE_READONLY_SCOPE]))
    store.save_account(
        YouTubeAccount(
            alias="legendary-poet",
            token_file=str(store.token_path("legendary-poet")),
            channels=[ChannelIdentity(channel_id=POET, title="The Legendary Poet", url="https://example.test")],
        )
    )
    original = store.token_path("legendary-poet").read_bytes()
    registry = store.registry_path.read_bytes()
    observed: list[str] = []
    monkeypatch.setattr(
        youtube_cli,
        "get_settings",
        lambda: SimpleNamespace(
            data_dir=tmp_path,
            youtube_client_secret_file=tmp_path / "client_secret.json",
            youtube_oauth_timeout_seconds=300,
        ),
    )
    monkeypatch.setattr(
        youtube_cli.InstalledClientConfig,
        "from_file",
        lambda path: SimpleNamespace(client_id="fake-only"),
    )

    class Flow:
        def __init__(self, config, *, scopes):
            observed.append("request:" + ",".join(scopes))

        def authorize(self, **kwargs):
            observed.append("oauth")
            return _token("candidate", grant_scopes)

    class Client:
        def __init__(self, *, client_config, token_store, account_alias):
            self.token_store = token_store
            self.account_alias = account_alias

        def list_my_channels(self):
            assert self.token_store.load_token(self.account_alias).access_token == "candidate"
            observed.append("google-get")
            return [
                SimpleNamespace(
                    ref=SimpleNamespace(remote_id=claimed_id),
                    title="Google channel",
                    url="https://example.test",
                )
            ]

        def close(self):
            observed.append("client-close")

    monkeypatch.setattr(youtube_cli, "InstalledOAuthFlow", Flow)
    monkeypatch.setattr(youtube_cli, "YouTubeApiClient", Client)
    return store, original, registry, observed


def test_wrong_google_identity_preserves_existing_poet_token_and_registry(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=LORD_GOD, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    result = RUNNER.invoke(app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input="y\n")
    assert result.exit_code == 2
    assert "different YouTube channel" in result.stdout
    assert "Neither the original token" in result.stdout
    assert store.token_path("legendary-poet").read_bytes() == original
    assert store.registry_path.read_bytes() == registry
    assert steps == ["request:" + YOUTUBE_FORCE_SSL_SCOPE, "oauth", "google-get", "client-close"]


def test_exact_channel_and_full_write_scope_replace_only_selected_alias(monkeypatch, tmp_path: Path):
    store, original, _registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    other_alias = "fedor-milovanov"
    store.save_token(other_alias, _token("other-original", [YOUTUBE_FORCE_SSL_SCOPE]))
    other_bytes = store.token_path(other_alias).read_bytes()
    result = RUNNER.invoke(app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input="y\n")
    assert result.exit_code == 0, (result.stdout, result.exception)
    assert store.token_path("legendary-poet").read_bytes() != original
    assert store.load_token("legendary-poet").access_token == "candidate"
    assert YOUTUBE_FORCE_SSL_SCOPE in store.load_token("legendary-poet").scopes
    assert [ch.channel_id for ch in store.get_account("legendary-poet").channels] == [POET]
    assert store.token_path(other_alias).read_bytes() == other_bytes
    assert "google-get" in steps
    receipt = json.loads(youtube_cli._privacy_receipt_path(store, "legendary-poet").read_text(encoding="utf-8"))
    assert receipt["channel_ids"] == [POET]
    assert receipt["policy_git_blob"] == youtube_cli._PRIVACY_POLICY_BLOB
    assert receipt["policy_url"] == youtube_cli._PRIVACY_POLICY_URL
    assert datetime.fromisoformat(receipt["accepted_at"]).tzinfo is not None
    assert not youtube_cli._privacy_receipt_path(store, other_alias).exists()


def test_google_partial_scope_grant_never_replaces_existing_token(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_READONLY_SCOPE]
    )
    result = RUNNER.invoke(app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input="y\n")
    assert result.exit_code == 2
    assert "did not grant" in result.stdout
    assert store.token_path("legendary-poet").read_bytes() == original
    assert store.registry_path.read_bytes() == registry
    assert "google-get" not in steps


def test_unregistered_existing_token_refuses_authorization(monkeypatch, tmp_path: Path):
    store, original, _registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    store.registry_path.unlink()
    result = RUNNER.invoke(app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input="y\n")
    assert result.exit_code == 2
    assert "no trusted channel identity" in result.stdout
    assert store.token_path("legendary-poet").read_bytes() == original
    assert "oauth" not in steps


def test_missing_offline_refresh_token_refuses_persist(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )

    class FlowWithoutRefresh:
        def __init__(self, config, *, scopes):
            pass

        def authorize(self, **kwargs):
            token = _token("candidate", [YOUTUBE_FORCE_SSL_SCOPE])
            token.refresh_token = None
            return token

    monkeypatch.setattr(youtube_cli, "InstalledOAuthFlow", FlowWithoutRefresh)
    result = RUNNER.invoke(app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input="y\n")
    assert result.exit_code == 2
    assert "did not issue an offline refresh token" in result.stdout
    assert store.token_path("legendary-poet").read_bytes() == original
    assert store.registry_path.read_bytes() == registry
    assert "google-get" not in steps


def test_privacy_decline_and_default_do_not_start_oauth(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    for answer in ("n\n", "\n", ""):
        result = RUNNER.invoke(
            app, ["youtube", "login", "--account", "legendary-poet", "--force", "--write"], input=answer
        )
        assert result.exit_code == 2, (result.stdout, result.exception)
        assert "Privacy Policy" in result.stdout
        assert "authorization was not started" in " ".join(result.stdout.split())
        assert steps == []
        assert not youtube_cli._privacy_receipt_path(store, "legendary-poet").exists()
        assert store.token_path("legendary-poet").read_bytes() == original
        assert store.registry_path.read_bytes() == registry


def test_policy_blob_matches_current_repository_policy():
    # A policy change must update the immutable link and receipt identity.
    policy = (Path(__file__).resolve().parents[1] / "PRIVACY.md").read_bytes().replace(b"\r\n", b"\n")
    blob = b"blob " + str(len(policy)).encode("ascii") + b"\0" + policy
    assert hashlib.sha1(blob, usedforsecurity=False).hexdigest() == youtube_cli._PRIVACY_POLICY_BLOB


def test_existing_account_consent_is_local_and_exact(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    command = ["youtube", "privacy-accept", "--account", "legendary-poet", "--channel"]
    path = youtube_cli._privacy_receipt_path(store, "legendary-poet")
    wrong = RUNNER.invoke(app, [*command, LORD_GOD], input="y\n")
    assert wrong.exit_code == 2
    assert not path.exists()
    declined = RUNNER.invoke(app, [*command, POET], input="n\n")
    assert declined.exit_code == 2
    assert not path.exists()
    accepted = RUNNER.invoke(app, [*command, POET], input="y\n")
    assert accepted.exit_code == 0, (accepted.stdout, accepted.exception)
    receipt = json.loads(path.read_text(encoding="utf-8"))
    assert receipt["account_alias"] == "legendary-poet"
    assert receipt["channel_ids"] == [POET]
    assert receipt["policy_git_blob"] == youtube_cli._PRIVACY_POLICY_BLOB
    assert steps == []
    assert store.token_path("legendary-poet").read_bytes() == original
    assert store.registry_path.read_bytes() == registry


def test_privacy_status_fails_closed_for_missing_stale_or_invalid_receipts(monkeypatch, tmp_path: Path):
    store, original, registry, steps = _setup(
        monkeypatch, tmp_path, claimed_id=POET, grant_scopes=[YOUTUBE_FORCE_SSL_SCOPE]
    )
    status = ["youtube", "privacy-status", "--account", "legendary-poet"]
    assert RUNNER.invoke(app, status).exit_code == 2
    accept = ["youtube", "privacy-accept", "--account", "legendary-poet", "--channel", POET]
    assert RUNNER.invoke(app, accept, input="y\n").exit_code == 0
    assert RUNNER.invoke(app, status).exit_code == 0
    path = youtube_cli._privacy_receipt_path(store, "legendary-poet")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    for change in (
        {"policy_git_blob": "stale"},
        {"channel_ids": [LORD_GOD]},
        {"account_alias": "other"},
        {"accepted_at": "not-a-timestamp"},
        {"accepted_at": "9999-12-31T00:00:00+00:00"},
    ):
        path.write_text(json.dumps({**receipt, **change}), encoding="utf-8")
        assert RUNNER.invoke(app, status).exit_code == 2
    path.write_text("{", encoding="utf-8")
    assert RUNNER.invoke(app, status).exit_code == 2
    assert steps == []
    assert store.token_path("legendary-poet").read_bytes() == original
    assert store.registry_path.read_bytes() == registry
