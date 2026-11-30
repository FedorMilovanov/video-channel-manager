from pathlib import Path

from typer.testing import CliRunner

import video_channel_manager.cli.album as album_cli
from video_channel_manager.cli.app import app
from video_channel_manager.config.settings import AppSettings

runner = CliRunner()


def test_album_command_is_registered() -> None:
    result = runner.invoke(app, ["album", "--help"])

    assert result.exit_code == 0
    assert "init" in result.stdout
    assert "add-youtube" in result.stdout
    assert "add-local" in result.stdout
    assert "acquire" in result.stdout
    assert "probe" in result.stdout
    assert "timing" in result.stdout
    assert "artwork-plan" in result.stdout
    assert "render" in result.stdout
    assert "verify" in result.stdout
    assert "package" in result.stdout


def test_cli_initializes_seven_tracks_and_accepts_pending_bonus(tmp_path: Path, monkeypatch) -> None:
    settings = AppSettings(data_dir=tmp_path)
    monkeypatch.setattr(album_cli, "get_settings", lambda: settings)

    init_result = runner.invoke(
        app,
        [
            "album",
            "init",
            "--project",
            "legendary-poet",
            "--album",
            "black-man",
            "--tracks",
            "7",
            "--title",
            "Сергей Есенин — Чёрный человек",
        ],
    )
    assert init_result.exit_code == 0, init_result.stdout

    youtube_result = runner.invoke(
        app,
        [
            "album",
            "add-youtube",
            "--album",
            "black-man",
            "--track",
            "1",
            "--video-id",
            "8ULM0GD_HdU",
            "--title",
            "Чёрный человек — Version 1",
        ],
    )
    assert youtube_result.exit_code == 0, youtube_result.stdout

    pending_path = tmp_path / "future" / "version-7.wav"
    local_result = runner.invoke(
        app,
        [
            "album",
            "add-local",
            "--album",
            "black-man",
            "--track",
            "7",
            "--path",
            str(pending_path),
            "--title",
            "Чёрный человек — Bonus Track",
        ],
    )
    assert local_result.exit_code == 0, local_result.stdout
    assert "pending_local_master" in local_result.stdout

    status_result = runner.invoke(app, ["album", "status", "--album", "black-man"])
    assert status_result.exit_code == 0, status_result.stdout
    assert "8ULM0GD_HdU" in status_result.stdout
    assert "pending_local_master" in status_result.stdout


def test_album_cli_local_pipeline_commands_and_fail_closed_errors(tmp_path: Path, monkeypatch) -> None:
    import hashlib
    import json

    import video_channel_manager.album_quality as album_quality
    from video_channel_manager.album import (
        bind_quality_master,
        create_quality_master_manifest,
        load_album_manifest,
        manifest_path,
        render_path,
        save_quality_master_manifest,
    )

    settings = AppSettings(data_dir=tmp_path)
    monkeypatch.setattr(album_cli, "get_settings", lambda: settings)

    # Missing album fails closed with exit 2 across subcommands
    assert runner.invoke(app, ["album", "status", "--album", "missing"]).exit_code == 2

    assert (
        runner.invoke(
            app,
            ["album", "init", "--project", "legendary-poet", "--album", "single", "--tracks", "1"],
        ).exit_code
        == 0
    )
    # Duplicate init fails closed
    assert (
        runner.invoke(
            app,
            ["album", "init", "--project", "legendary-poet", "--album", "single", "--tracks", "1"],
        ).exit_code
        == 2
    )

    master_wav = tmp_path / "track1.wav"
    master_wav.write_bytes(b"deterministic-local-wav-bytes")
    assert (
        runner.invoke(
            app,
            [
                "album",
                "add-local",
                "--album",
                "single",
                "--track",
                "1",
                "--path",
                str(master_wav),
                "--title",
                "Track 1",
            ],
        ).exit_code
        == 0
    )

    sha = "sha256:" + hashlib.sha256(master_wav.read_bytes()).hexdigest()

    class _FakeAudioReport:
        def __init__(self, path: Path) -> None:
            self.sha256 = sha
            self.duration_seconds = 12.0
            self._path = path

        def to_dict(self) -> dict[str, object]:
            return {"path": str(self._path.resolve()), "sha256": self.sha256, "duration_seconds": 12.0}

    monkeypatch.setattr(album_cli, "acquire_youtube_tracks", lambda m, **kw: m)
    assert runner.invoke(app, ["album", "acquire", "--album", "single"]).exit_code == 0

    def fake_probe_tracks(manifest, **kwargs):
        t = manifest.tracks[0].model_copy(
            update={"status": "probed", "sha256": sha, "duration_seconds": 12.0, "probe": {"ok": True}}
        )
        return manifest.model_copy(update={"tracks": [t]})

    monkeypatch.setattr(album_cli, "probe_album_tracks", fake_probe_tracks)
    assert runner.invoke(app, ["album", "probe", "--album", "single"]).exit_code == 0

    # Bind quality master sidecar so timing succeeds offline
    m_path = manifest_path(tmp_path, "single")
    loaded = load_album_manifest(m_path)
    monkeypatch.setattr(album_quality, "probe_audio_file", lambda p, **_: _FakeAudioReport(p))
    q_manifest = bind_quality_master(
        loaded, create_quality_master_manifest(loaded), ordinal=1, path=master_wav, ffprobe="unused"
    )
    save_quality_master_manifest(m_path.parent / "quality-masters.json", q_manifest)

    timing_res = runner.invoke(app, ["album", "timing", "--album", "single", "--grid", "5"])
    assert timing_res.exit_code == 0, timing_res.stdout

    art_res = runner.invoke(app, ["album", "artwork-plan", "--album", "single"])
    assert art_res.exit_code == 0, art_res.stdout

    final_mp4 = render_path(tmp_path, "single")

    def fake_render(manifest, timing_manifest, *, root: Path, ffmpeg: str) -> Path:
        final_mp4.parent.mkdir(parents=True, exist_ok=True)
        final_mp4.write_bytes(b"rendered-mp4-bytes")
        return final_mp4

    monkeypatch.setattr(album_cli, "render_album", fake_render)
    render_res = runner.invoke(app, ["album", "render", "--album", "single"])
    assert render_res.exit_code == 0, render_res.stdout

    final_sha = "sha256:" + hashlib.sha256(final_mp4.read_bytes()).hexdigest()
    monkeypatch.setattr(
        album_cli,
        "verify_album_render",
        lambda m, t, **kw: {
            "schema_name": "video-manager.album-render-verification",
            "schema_version": "1.0",
            "album_key": m.album_key,
            "manifest_sha256": m.manifest_sha256,
            "timing_sha256": t.timing_sha256,
            "final_media_path": str(final_mp4.resolve()),
            "final_media_sha256": final_sha,
            "verified": True,
            "duration_seconds": 12.0,
        },
    )
    verify_res = runner.invoke(app, ["album", "verify", "--album", "single"])
    assert verify_res.exit_code == 0, verify_res.stdout

    pkg_res = runner.invoke(app, ["album", "package", "--album", "single"])
    assert pkg_res.exit_code == 0, pkg_res.stdout
    upload_meta = json.loads((m_path.parent / "package" / "upload-metadata.json").read_text(encoding="utf-8"))
    assert upload_meta["provider_write_authorized"] is False
