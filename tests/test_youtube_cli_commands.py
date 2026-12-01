from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from typer.testing import CliRunner

import video_channel_manager.cli.youtube as yt_cli
from video_channel_manager.cli.youtube import LORD_GOD_OWNER_CHANNEL, youtube_app
from video_channel_manager.domain.enums import ChannelKind, PlatformName
from video_channel_manager.domain.models import ChannelRecord, RemoteRef, VideoRecord
from video_channel_manager.exchange.audit_package import AuditPackage
from video_channel_manager.platforms.youtube.models import ChannelIdentity, OAuthToken, YouTubeAccount
from video_channel_manager.platforms.youtube.oauth import YOUTUBE_FORCE_SSL_SCOPE
from video_channel_manager.platforms.youtube.store import TokenStore, YouTubeQuotaBlocked
from video_channel_manager.platforms.youtube.writer import YouTubeWriteError

runner = CliRunner()
POET_CHANNEL = "UC-78ys2S3cQ3lpqgXfo-SvQ"


def _channel_record(channel_id: str = POET_CHANNEL, title: str = "The Legendary Poet") -> ChannelRecord:
    ref = RemoteRef(platform=PlatformName.YOUTUBE, channel_id=channel_id, remote_id=channel_id)
    return ChannelRecord(
        ref=ref, title=title, kind=ChannelKind.VIDEO_CHANNEL, url=f"https://youtube.com/channel/{channel_id}"
    )


def test_youtube_cli_helpers_and_lord_god_confirmation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert yt_cli._is_youtube_quota_exhaustion(ValueError("not write")) is False
    blocked = YouTubeWriteError("blocked")
    blocked.__cause__ = YouTubeQuotaBlocked("exhausted")
    assert yt_cli._is_youtube_quota_exhaustion(blocked) is True
    assert yt_cli._is_youtube_quota_exhaustion(YouTubeWriteError("YouTube API 403: quotaExceeded")) is True
    assert yt_cli._is_youtube_quota_exhaustion(YouTubeWriteError("YouTube API 500: backend")) is False

    # _load_copy_fix_plan guards
    missing = tmp_path / "missing.json"
    with pytest.raises(ValueError, match="Cannot read copy-fix plan"):
        yt_cli._load_copy_fix_plan(missing)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"schema_name": "wrong"}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"Expected a video-manager\.youtube-copy-fix-plan"):
        yt_cli._load_copy_fix_plan(bad)
    bad.write_text(
        json.dumps({"schema_name": "video-manager.youtube-copy-fix-plan", "operations": ["not-dict"]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="operations must be a list of objects"):
        yt_cli._load_copy_fix_plan(bad)

    # _require_lord_god_copy_execute_confirmation branches
    yt_cli._require_lord_god_copy_execute_confirmation(
        {}, [], execute=False, confirm_channel=LORD_GOD_OWNER_CHANNEL, confirm_target="", confirm_after_sha256=""
    )
    yt_cli._require_lord_god_copy_execute_confirmation(
        {"project_key": "legendary-poet", "target_channel_id": POET_CHANNEL},
        [{"channel_id": POET_CHANNEL}],
        execute=True,
        confirm_channel=POET_CHANNEL,
        confirm_target="",
        confirm_after_sha256="",
    )
    with pytest.raises(ValueError, match="one exact owner-bound operation"):
        yt_cli._require_lord_god_copy_execute_confirmation(
            {"project_key": "wrong", "target_channel_id": LORD_GOD_OWNER_CHANNEL},
            [{"channel_id": LORD_GOD_OWNER_CHANNEL}],
            execute=True,
            confirm_channel=LORD_GOD_OWNER_CHANNEL,
            confirm_target="v1",
            confirm_after_sha256="sha256:00",
        )
    with pytest.raises(ValueError, match="lacks an exact video ID"):
        yt_cli._require_lord_god_copy_execute_confirmation(
            {"project_key": "lord-god-strength", "target_channel_id": LORD_GOD_OWNER_CHANNEL},
            [{"channel_id": LORD_GOD_OWNER_CHANNEL, "video_id": ""}],
            execute=True,
            confirm_channel=LORD_GOD_OWNER_CHANNEL,
            confirm_target="v1",
            confirm_after_sha256="sha256:00",
        )
    after_desc = "Clean description"
    after_sha = "sha256:" + hashlib.sha256(after_desc.encode("utf-8")).hexdigest()
    with pytest.raises(ValueError, match="independent --confirm-target"):
        yt_cli._require_lord_god_copy_execute_confirmation(
            {"project_key": "lord-god-strength", "target_channel_id": LORD_GOD_OWNER_CHANNEL},
            [{"channel_id": LORD_GOD_OWNER_CHANNEL, "video_id": "vid123", "after_description": after_desc}],
            execute=True,
            confirm_channel=LORD_GOD_OWNER_CHANNEL,
            confirm_target="wrong",
            confirm_after_sha256=after_sha,
        )
    yt_cli._require_lord_god_copy_execute_confirmation(
        {"project_key": "lord-god-strength", "target_channel_id": LORD_GOD_OWNER_CHANNEL},
        [{"channel_id": LORD_GOD_OWNER_CHANNEL, "video_id": "vid123", "after_description": after_desc}],
        execute=True,
        confirm_channel=LORD_GOD_OWNER_CHANNEL,
        confirm_target="vid123",
        confirm_after_sha256=after_sha,
    )

    # _CandidateOAuthTokenStore & _show_oauth_storage relative warning
    monkeypatch.setattr(yt_cli, "get_settings", lambda: SimpleNamespace(data_dir=Path("relative-data")))
    rel_store = TokenStore(Path("relative-data"))
    yt_cli._show_oauth_storage(rel_store)
    tok = OAuthToken(
        access_token="tok",
        refresh_token="ref",
        expires_at=datetime(2026, 12, 31, tzinfo=UTC),
        scopes=[],
    )
    cand = yt_cli._CandidateOAuthTokenStore(tok)
    assert cand.load_token("default") is tok
    assert cand.save_token("default", tok) == Path(":not-persisted:")


def test_youtube_cli_accounts_channels_quota_recent_and_scan(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    secret_file = tmp_path / "client_secret.json"
    secret_file.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "123456789012-abc.apps.googleusercontent.com",
                    "client_secret": "sec",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        yt_cli,
        "get_settings",
        lambda: SimpleNamespace(data_dir=data_dir, youtube_client_secret_file=secret_file),
    )

    # accounts: empty -> populated (write + invalid token)
    res_empty = runner.invoke(youtube_app, ["accounts"])
    assert res_empty.exit_code == 0
    assert "No YouTube accounts are registered" in res_empty.output

    store = TokenStore(data_dir)
    store.save_token(
        "writer",
        OAuthToken(
            access_token="a",
            refresh_token="r",
            expires_at=datetime(2026, 12, 31, tzinfo=UTC),
            scopes=[YOUTUBE_FORCE_SSL_SCOPE],
        ),
    )
    store.save_account(
        YouTubeAccount(
            alias="writer",
            token_file=str(store.token_path("writer")),
            channels=[ChannelIdentity(channel_id=POET_CHANNEL, title="Poet", url="")],
        )
    )
    bad_tok = store.token_path("broken")
    bad_tok.parent.mkdir(parents=True, exist_ok=True)
    bad_tok.write_text("{invalid", encoding="utf-8")
    store.save_account(YouTubeAccount(alias="broken", token_file=str(bad_tok), channels=[]))
    res_acc = runner.invoke(youtube_app, ["accounts"])
    assert res_acc.exit_code == 0
    assert "writer" in res_acc.output and "broken" in res_acc.output

    # quota-status & quota-configure
    pacific_today = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    res_qs = runner.invoke(youtube_app, ["quota-status", "--client-secret", str(secret_file)])
    assert res_qs.exit_code == 0
    res_qc_bad = runner.invoke(
        youtube_app,
        [
            "quota-configure",
            "--confirm-project-number",
            "999",
            "--pacific-day",
            pacific_today,
            "--shared",
            "1000",
            "--search",
            "100",
            "--uploads",
            "100",
            "--evidence",
            "console-screenshot",
        ],
    )
    assert res_qc_bad.exit_code == 2
    res_qc_ok = runner.invoke(
        youtube_app,
        [
            "quota-configure",
            "--confirm-project-number",
            "123456789012",
            "--pacific-day",
            pacific_today,
            "--shared",
            "1000",
            "--search",
            "100",
            "--uploads",
            "100",
            "--evidence",
            "console-screenshot",
        ],
    )
    assert res_qc_ok.exit_code == 0

    # channels, recent, scan via fake _components
    ch_rec = _channel_record()
    vid_rec = VideoRecord(
        ref=RemoteRef(platform=PlatformName.YOUTUBE, channel_id=POET_CHANNEL, remote_id="vid001"),
        title="Poem",
        duration_seconds=45,
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
        privacy_status="public",
        revision="sha256:rev",
    )

    class FakeClient:
        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *_args: object) -> None:
            return None

        def close(self) -> None:
            return None

        def list_my_channels(self) -> list[ChannelRecord]:
            return [ch_rec]

        def list_recent_videos(self, _cid: str, *, limit: int = 10) -> list[VideoRecord]:
            assert limit == 5
            return [vid_rec]

        def get_video(self, _vid: str) -> VideoRecord:
            return vid_rec

    monkeypatch.setattr(yt_cli, "_components", lambda account, _cs=None: (store, SimpleNamespace(), FakeClient()))
    assert runner.invoke(youtube_app, ["channels", "--account", "writer"]).exit_code == 0

    assert runner.invoke(youtube_app, ["recent", "--account", "writer", "--channel", "UCwrong"]).exit_code == 2
    res_recent = runner.invoke(
        youtube_app, ["recent", "--account", "writer", "--channel", POET_CHANNEL, "--limit", "5"]
    )
    assert res_recent.exit_code == 0
    assert "vid001" in res_recent.output

    monkeypatch.setattr(
        yt_cli,
        "YouTubeInventoryService",
        lambda _client: SimpleNamespace(
            build_audit_package=lambda _cid: AuditPackage(channel=ch_rec, videos=[vid_rec])
        ),
    )
    scan_out = tmp_path / "scan-audit.json"
    assert runner.invoke(youtube_app, ["scan", "--account", "writer", "--output", str(scan_out)]).exit_code == 0
    assert scan_out.exists()
    assert runner.invoke(youtube_app, ["scan", "--account", "writer", "--channel", "UCwrong"]).exit_code == 2

    # captions read + download
    class FakeReleaseProvider:
        def read_caption_inventory(self, _vid: str) -> dict[str, object]:
            return {"cap1": {"language": "ru", "trackKind": "standard"}}

        def download_caption_srt(self, _cid: str) -> bytes:
            return b"1\n00:00:00,000 --> 00:00:01,000\nHello\n"

        def close(self) -> None:
            return None

    monkeypatch.setattr(yt_cli, "YouTubeReleaseProvider", lambda **_kw: FakeReleaseProvider())
    srt_out = tmp_path / "track.srt"
    res_cap = runner.invoke(
        youtube_app,
        [
            "captions",
            "vid001",
            "--account",
            "legendary-poet",
            "--confirm-channel",
            POET_CHANNEL,
            "--download-track",
            "cap1",
            "--output",
            str(srt_out),
        ],
    )
    assert res_cap.exit_code == 0, res_cap.output
    assert srt_out.exists()


def test_youtube_cli_release_subcommands_fail_closed_on_relative_or_missing_inputs(tmp_path: Path) -> None:
    missing = tmp_path / "missing.json"
    rel_dir = Path("relative-data")
    out = tmp_path / "out.json"

    assert (
        runner.invoke(youtube_app, ["release-status", "--plan", str(missing), "--data-dir", str(tmp_path)]).exit_code
        == 2
    )
    assert (
        runner.invoke(youtube_app, ["release-prepare-plan", "--intent", str(missing), "--output", str(out)]).exit_code
        == 2
    )
    assert (
        runner.invoke(
            youtube_app,
            ["release-adopt-existing", "--evidence", str(missing), "--data-dir", str(rel_dir), "--output", str(out)],
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(
            youtube_app,
            ["release-init", "--plan", str(missing), "--data-dir", str(rel_dir), "--output", str(out)],
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(
            youtube_app,
            [
                "release-record-manual-evidence",
                "--plan",
                str(missing),
                "--data-dir",
                str(rel_dir),
                "--child",
                "c1",
                "--evidence",
                str(missing),
            ],
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(
            youtube_app,
            ["release-execute-next", "--plan", str(missing), "--approval", str(missing), "--data-dir", str(rel_dir)],
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(youtube_app, ["release-reconcile", "--plan", str(missing), "--data-dir", str(rel_dir)]).exit_code
        == 2
    )


def test_youtube_cli_components_login_accounts_channels_quota_and_recent_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret_file = tmp_path / "client_secret.json"
    secret_file.write_text(
        json.dumps(
            {
                "installed": {
                    "client_id": "123456789012-abc.apps.googleusercontent.com",
                    "client_secret": "GOCSPX-test",
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                    "redirect_uris": ["http://localhost"],
                }
            }
        ),
        encoding="utf-8",
    )
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setattr(
        yt_cli,
        "get_settings",
        lambda: SimpleNamespace(
            data_dir=data_dir,
            youtube_client_secret_file=secret_file,
            youtube_oauth_timeout_seconds=10,
        ),
    )

    store, cfg, client = yt_cli._components("legendary-poet")
    assert cfg.client_id.startswith("123456789012-")
    client.close()
    _store2, _cfg2, writer = yt_cli._writer_components("legendary-poet")
    writer.close()

    # login fail-closed config/registry/existing-token guards
    assert (
        runner.invoke(youtube_app, ["login", "--account", "bad alias!", "--client-secret", str(secret_file)]).exit_code
        == 2
    )
    # Token without account registry -> untrusted alias guard
    tok = OAuthToken(
        access_token="at",
        refresh_token="rt",
        token_type="Bearer",
        scopes=[YOUTUBE_FORCE_SSL_SCOPE],
        expires_at=datetime(2099, 1, 1, tzinfo=UTC),
    )
    store.save_token("legendary-poet", tok)
    res_untrusted = runner.invoke(youtube_app, ["login", "--account", "legendary-poet"])
    assert res_untrusted.exit_code == 2
    assert "no trusted channel identity" in res_untrusted.output

    # Register trusted channel, then login without --force -> already authorized guard
    store.save_account(
        YouTubeAccount(
            alias="legendary-poet",
            token_file=str(store.token_path("legendary-poet")),
            channels=[ChannelIdentity(channel_id=POET_CHANNEL, title="Poet", url="https://youtube.com")],
        )
    )
    res_exists = runner.invoke(youtube_app, ["login", "--account", "legendary-poet"])
    assert res_exists.exit_code == 2
    assert "already authorized" in res_exists.output

    # accounts command with valid + broken registry
    assert runner.invoke(youtube_app, ["accounts"]).exit_code == 0

    # channels empty list warning
    class EmptyClient:
        def list_my_channels(self):
            return []

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return None

    monkeypatch.setattr(yt_cli, "_components", lambda _a, _c=None: (store, cfg, EmptyClient()))
    res_ch = runner.invoke(youtube_app, ["channels", "--account", "legendary-poet"])
    assert res_ch.exit_code == 0
    assert "No channels returned" in res_ch.output

    # recent mismatch channel -> exit 2
    res_rec_bad = runner.invoke(youtube_app, ["recent", "--account", "legendary-poet", "--channel", POET_CHANNEL])
    assert res_rec_bad.exit_code == 2

    # quota-status & quota-configure mismatch + valid configure
    pacific_today = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    assert runner.invoke(youtube_app, ["quota-status", "--client-secret", str(tmp_path / "nope.json")]).exit_code == 2
    assert runner.invoke(youtube_app, ["quota-status"]).exit_code == 0
    assert (
        runner.invoke(
            youtube_app,
            [
                "quota-configure",
                "--confirm-project-number",
                "999",
                "--pacific-day",
                pacific_today,
                "--shared",
                "1000",
                "--search",
                "100",
                "--uploads",
                "100",
                "--evidence",
                "reviewed-console",
            ],
        ).exit_code
        == 2
    )
    assert (
        runner.invoke(
            youtube_app,
            [
                "quota-configure",
                "--confirm-project-number",
                "123456789012",
                "--pacific-day",
                pacific_today,
                "--shared",
                "1000",
                "--search",
                "100",
                "--uploads",
                "100",
                "--evidence",
                "reviewed-console",
            ],
        ).exit_code
        == 0
    )
