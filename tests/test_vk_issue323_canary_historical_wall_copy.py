from __future__ import annotations

import hashlib

from video_channel_manager.platforms.vk.milovi_issue323_read_model import (
    _copy_state,
    _legacy_wall_message,
    _promote_asset,
)
from video_channel_manager.platforms.vk.milovi_rollout_sources import SourceAsset

SOURCE_ID = "d48QLgOuiTs"
LATE_PREPARED_WALL = (
    "Романтичный Торт с Бантом от #Milovi_Cake #ТортыНаЗаказ #Cake #Shorts #CakeDecorating\n\n"
    "🌐 https://milovicake.ru/\n"
    "Источник: https://www.youtube.com/shorts/d48QLgOuiTs"
)
HISTORICAL_WALL = (
    "Романтичный Торт с Бантом от #Milovi_Cake #ТортыНаЗаказСПб #Cake #Shorts #CakeDecorating\n\n"
    "🌐 https://milovicake.ru/"
)


def _asset(*, wall_message: str = LATE_PREPARED_WALL, legacy_wall_message: str | None = None) -> SourceAsset:
    return SourceAsset(
        source_id=SOURCE_ID,
        source_url=f"https://www.youtube.com/shorts/{SOURCE_ID}",
        title="Романтичный Торт с Бантом от #Milovi_Cake #ТортыНаЗаказ #Cake #Shorts #CakeDecorating",
        duration_seconds=30,
        media_path="Z:/protected/d48QLgOuiTs.mp4",
        media_sha256="0" * 64,
        width=1080,
        height=1920,
        description=f"Источник YouTube Shorts: https://www.youtube.com/shorts/{SOURCE_ID}",
        wall_message=wall_message,
        legacy_wall_message=legacy_wall_message,
    )


def test_exact_live_canary_copy_restores_historical_legacy_before_state() -> None:
    asset = _asset()

    assert hashlib.sha256(LATE_PREPARED_WALL.encode("utf-8")).hexdigest() == (
        "3a8ed916bd6e86ff924ed0ae6315ccbfad05fc972e2604ba98ec1171a0119fc0"
    )
    assert hashlib.sha256(HISTORICAL_WALL.encode("utf-8")).hexdigest() == (
        "cddb2b01370b146708556779244c493f8e97f4a3da873cd914e121c97031e4b0"
    )
    assert asset.legacy_wall_message == HISTORICAL_WALL

    promoted = _promote_asset(asset)
    assert _legacy_wall_message(promoted) == HISTORICAL_WALL
    assert (
        _copy_state(
            current=HISTORICAL_WALL,
            legacy=_legacy_wall_message(promoted),
            promoted=promoted.wall_message.strip(),
            source_id=SOURCE_ID,
            field="Wall message",
        )
        == "legacy"
    )


def test_canary_near_miss_prepared_copy_is_not_rewritten() -> None:
    near_miss = LATE_PREPARED_WALL.replace("#ТортыНаЗаказ ", "#ТортыНаЗаказX ", 1)
    asset = _asset(wall_message=near_miss)

    assert asset.legacy_wall_message is None


def test_canary_explicit_different_legacy_copy_is_not_overwritten() -> None:
    explicit = LATE_PREPARED_WALL + "\noperator-reviewed-different-state"
    asset = _asset(legacy_wall_message=explicit)

    assert asset.legacy_wall_message == explicit


def test_milovi_rollout_sources_offline_download_cache_and_transcode(tmp_path, monkeypatch) -> None:
    import json
    from pathlib import Path
    from types import SimpleNamespace

    import pytest

    import video_channel_manager.platforms.vk.milovi_rollout_sources as mrs

    assert (
        mrs.build_description("  Торт  ", "abc")
        == "Торт\n\nИсточник YouTube Shorts: https://www.youtube.com/shorts/abc"
    )
    assert mrs.build_description("   ", "abc") == "Источник YouTube Shorts: https://www.youtube.com/shorts/abc"
    assert "Milovi Cake" in mrs.build_wall_message("", "abc")

    # Missing executable check
    monkeypatch.setattr(mrs.shutil, "which", lambda _n: None)
    with pytest.raises(mrs.MiloviSourceError, match="Required executable is missing"):
        mrs._require_tool("ffprobe")

    # Subprocess failure branch
    monkeypatch.setattr(
        mrs.subprocess,
        "run",
        lambda *_a, **_kw: SimpleNamespace(returncode=1, stdout="", stderr="boom"),
    )
    with pytest.raises(mrs.MiloviSourceError, match="Command failed"):
        mrs._run_checked(["ffprobe"], timeout=5)

    # Stubbed subprocess for initial 12-item download, cache hit, and legacy codec transcode
    codec_mode = {"v": "h264", "a": "aac"}

    def fake_which(name: str) -> str:
        return f"/usr/bin/{name}"

    def fake_run(args: list[str], **_kw: object) -> object:
        exe = Path(args[0]).name
        if exe == "yt-dlp" and "--dump-single-json" in args:
            sid = args[-1].rsplit("/", 1)[-1]
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    {
                        "id": sid,
                        "channel_id": mrs.YOUTUBE_CHANNEL_ID,
                        "duration": 30.0,
                        "title": f"Clip {sid}",
                    }
                ),
                stderr="",
            )
        if exe == "yt-dlp":
            out_idx = args.index("-o") + 1
            mp4_path = Path(args[out_idx].replace("%(ext)s", "mp4"))
            mp4_path.parent.mkdir(parents=True, exist_ok=True)
            mp4_path.write_bytes(b"mp4-" + mp4_path.name.encode("utf-8"))
            return SimpleNamespace(returncode=0, stdout=str(mp4_path) + "\n", stderr="")
        if exe == "ffprobe":
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps(
                    {
                        "streams": [
                            {"codec_type": "video", "codec_name": codec_mode["v"], "width": 1080, "height": 1920},
                            {"codec_type": "audio", "codec_name": codec_mode["a"]},
                        ],
                        "format": {"duration": "30.0"},
                    }
                ),
                stderr="",
            )
        if exe == "ffmpeg":
            out_path = Path(args[-1])
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(b"transcoded-" + out_path.name.encode("utf-8"))
            codec_mode["v"] = "h264"
            codec_mode["a"] = "aac"
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(exe)

    monkeypatch.setattr(mrs.shutil, "which", fake_which)
    monkeypatch.setattr(mrs.subprocess, "run", fake_run)

    work_dir = tmp_path / "work"
    downloaded = mrs.prepare_sources(work_dir)
    assert len(downloaded) == 12
    assert (work_dir / "prepared-sources.json").is_file()

    # Second call hits existing valid H.264/AAC cache without downloading or transcoding
    cached = mrs.prepare_sources(work_dir)
    assert cached == downloaded

    # Simulate legacy codec (vp9) triggering local ffmpeg transcode path
    codec_mode["v"] = "vp9"
    transcoded = mrs.prepare_sources(work_dir)
    assert len(transcoded) == 12
