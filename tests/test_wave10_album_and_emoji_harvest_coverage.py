from __future__ import annotations

import json
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from video_channel_manager import _album_core as album
from video_channel_manager import telegram_custom_emoji_harvest as emoji_harvest
from video_channel_manager.local_media import AudioBatchError

CUSTOM_ID = "5368324170671202286"


def test_album_core_validation_acquire_probe_timing_and_render_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # AlbumTrack & AlbumManifest validators
    with pytest.raises(ValidationError, match="track title cannot be blank"):
        album.AlbumTrack(ordinal=1, title="   ")
    with pytest.raises(ValidationError, match="source-less tracks must remain empty"):
        album.AlbumTrack(ordinal=1, title="T1", status="configured")
    with pytest.raises(ValidationError, match="require exact video"):
        album.AlbumTrack(ordinal=1, title="T1", source_kind="youtube_exact_source", status="configured")
    with pytest.raises(ValidationError, match="cannot claim a local controlled-master path"):
        album.AlbumTrack(
            ordinal=1,
            title="T1",
            source_kind="youtube_exact_source",
            status="configured",
            youtube_video_id="dQw4w9WgXcQ",
            expected_channel_id="UC1",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            local_path="/tmp/x.mp3",
        )
    with pytest.raises(ValidationError, match="require an explicit path"):
        album.AlbumTrack(ordinal=1, title="T1", source_kind="local_controlled_master", status="configured")
    with pytest.raises(ValidationError, match="cannot fabricate a remote YouTube identity"):
        album.AlbumTrack(
            ordinal=1,
            title="T1",
            source_kind="local_controlled_master",
            status="configured",
            local_path="/tmp/x.mp3",
            youtube_video_id="dQw4w9WgXcQ",
        )

    with pytest.raises(ValueError, match="album key must match"):
        album.validate_album_key("INVALID_KEY!!")
    with pytest.raises(album.AlbumError, match="Unknown project_key"):
        album.create_album_manifest(project_key="unknown", album_key="ok-key", total_tracks=2)
    with pytest.raises(album.AlbumError, match="between 1 and 99"):
        album.create_album_manifest(project_key="legendary-poet", album_key="ok-key", total_tracks=0)

    manifest = album.create_album_manifest(project_key="legendary-poet", album_key="poet-01", total_tracks=2)
    dumped = manifest.model_dump(mode="json")
    for patch, match in [
        ({"project_key": "bogus"}, "not registered"),
        ({"expected_channel_id": "UCwrong"}, "does not belong"),
        ({"tracks": [dumped["tracks"][0]]}, "track count does not match"),
        (
            {"tracks": [dumped["tracks"][0], {**dumped["tracks"][1], "ordinal": 5}]},
            "ordered contiguously",
        ),
    ]:
        with pytest.raises(ValidationError, match=match):
            album.AlbumManifest.model_validate({**dumped, **patch})

    # Load/save & track configuration guards
    m_path = album.manifest_path(tmp_path, "poet-01")
    with pytest.raises(album.AlbumError, match="Cannot read album manifest"):
        album.load_album_manifest(m_path)
    saved = album.save_album_manifest(m_path, manifest)
    assert album.load_album_manifest(m_path).manifest_sha256 == saved.manifest_sha256

    tampered = json.loads(m_path.read_text(encoding="utf-8"))
    tampered["display_title"] = "Tampered"
    m_path.write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(album.AlbumError, match="SHA-256 does not match"):
        album.load_album_manifest(m_path)

    with pytest.raises(album.AlbumError, match="11 URL-safe characters"):
        album.configure_youtube_track(manifest, ordinal=1, video_id="short")
    with pytest.raises(album.AlbumError, match=r"outside 1\.\.2"):
        album.configure_youtube_track(manifest, ordinal=9, video_id="dQw4w9WgXcQ")

    # _run error handling
    with pytest.raises(album.AlbumError, match="was not found"):
        album._run(["definitely-not-an-executable-xyz"], timeout_seconds=1.0)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd="x", timeout=1.0)),
    )
    with pytest.raises(album.AlbumError, match="timed out"):
        album._run(["echo"], timeout_seconds=1.0)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["x"], returncode=2, stdout="", stderr="boom"),
    )
    with pytest.raises(album.AlbumError, match="failed: boom"):
        album._run(["echo"], timeout_seconds=1.0)

    # acquire_youtube_tracks error & success paths
    monkeypatch.setattr("shutil.which", lambda _cmd: None)
    with pytest.raises(album.AlbumError, match="was not found"):
        album.acquire_youtube_tracks(manifest, root=tmp_path)

    monkeypatch.setattr("shutil.which", lambda _cmd: "/usr/bin/fake")
    with pytest.raises(album.AlbumError, match="no configured YouTube tracks"):
        album.acquire_youtube_tracks(manifest, root=tmp_path)

    yt_manifest = album.configure_youtube_track(manifest, ordinal=1, video_id="dQw4w9WgXcQ")
    with pytest.raises(album.AlbumError, match="not configured as a YouTube source"):
        album.acquire_youtube_tracks(yt_manifest, root=tmp_path, track_ordinal=2)

    for bad_stdout, match in [
        ("{broken", "invalid metadata JSON"),
        ("[]", "not an object"),
        (
            json.dumps({"id": "other000000", "channel_id": yt_manifest.expected_channel_id}),
            "different YouTube video ID",
        ),
        (json.dumps({"id": "dQw4w9WgXcQ", "channel_id": "UCwrong"}), "outside expected channel"),
    ]:
        monkeypatch.setattr(
            album,
            "_run",
            lambda *_a, _out=bad_stdout, **_kw: subprocess.CompletedProcess(["yt-dlp"], 0, stdout=_out, stderr=""),
        )
        with pytest.raises(album.AlbumError, match=match):
            album.acquire_youtube_tracks(yt_manifest, root=tmp_path)

    # probe_album_tracks error branches
    with pytest.raises(album.AlbumError, match="Unknown track"):
        album.probe_album_tracks(yt_manifest, track_ordinal=9)
    with pytest.raises(album.AlbumError, match="must be acquired before probing"):
        album.probe_album_tracks(yt_manifest, track_ordinal=1)

    missing_local = album.configure_local_track(yt_manifest, ordinal=2, path=tmp_path / "missing.mp3")
    probed_pending = album.probe_album_tracks(missing_local, track_ordinal=2)
    assert probed_pending.tracks[1].status == "pending_local_master"

    local_mp3 = tmp_path / "ok.mp3"
    local_mp3.write_bytes(b"audio")
    ok_local = album.configure_local_track(yt_manifest, ordinal=2, path=local_mp3)
    monkeypatch.setattr(
        album,
        "probe_audio_file",
        lambda *_a, **_kw: (_ for _ in ()).throw(AudioBatchError("bad codec")),
    )
    with pytest.raises(album.AlbumError, match="audio probe failed"):
        album.probe_album_tracks(ok_local, track_ordinal=2)

    # Timing & render guards
    assert album._chapter_timestamp(3661.0) == "01:01:01"
    with pytest.raises(album.AlbumError, match="grid_seconds must be between"):
        album.build_album_timing(manifest, grid_seconds=0)
    with pytest.raises(album.AlbumError, match="minimum_gap_seconds"):
        album.build_album_timing(manifest, grid_seconds=5, minimum_gap_seconds=5.0)
    with pytest.raises(album.AlbumError, match="artwork dimensions are too small"):
        album.build_artwork_plan(manifest, width=8, height=8)

    t_path = album.timing_path(tmp_path, "poet-01")
    with pytest.raises(album.AlbumError, match="Cannot read album timing"):
        album.load_album_timing(t_path, manifest=manifest)

    root = album.album_root(tmp_path, "poet-01")
    timing_stub = album.AlbumTimingManifest(
        album_key="poet-01",
        source_manifest_sha256=manifest.manifest_sha256,
        grid_seconds=5,
        minimum_gap_seconds=1.0,
        tracks=[
            album.AlbumTimingTrack(
                ordinal=1,
                title="T1",
                start_seconds=0.0,
                duration_seconds=10.0,
                end_seconds=10.0,
                gap_after_seconds=0.0,
                chapter_timestamp="00:00",
            )
        ],
        total_duration_seconds=10.0,
        timing_sha256="sha256:" + "a" * 64,
    )
    with pytest.raises(album.AlbumError, match="Missing neutral artwork"):
        album.render_album(manifest, timing_stub, root=root)
    (root / "artwork").mkdir(parents=True, exist_ok=True)
    (root / "artwork" / "cover-neutral.png").write_bytes(b"png")
    with pytest.raises(album.AlbumError, match="Missing active-track artwork"):
        album.render_album(manifest, timing_stub, root=root)
    (root / "artwork" / "track-01.png").write_bytes(b"png")
    with pytest.raises(album.AlbumError, match="has no local audio source"):
        album.render_album(manifest, timing_stub, root=root)

    with pytest.raises(album.AlbumError, match="cannot be negative"):
        album.verify_album_render(manifest, timing_stub, final_path=local_mp3, duration_tolerance_seconds=-1.0)
    monkeypatch.setattr(album, "probe_media", lambda *_a, **_kw: SimpleNamespace(duration_seconds=99.0))
    with pytest.raises(album.AlbumError, match="above tolerance"):
        album.verify_album_render(manifest, timing_stub, final_path=local_mp3, duration_tolerance_seconds=1.0)
    with pytest.raises(album.AlbumError, match="successful render verification"):
        album.build_album_package(manifest, timing_stub, {"verified": False}, final_path=local_mp3)


def test_custom_emoji_harvest_parser_validators_errors_and_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    spec1 = emoji_harvest.CustomEmojiExemplarSpec(
        key="key-one",
        query="Животный мир",
        fingerprint="ТОП-10: Животный мир",
        expected_date=date(2026, 3, 21),
    )
    with pytest.raises(ValidationError, match="must be unique"):
        emoji_harvest.CustomEmojiExemplarConfig(
            schema_name="video-channel-manager.telegram-custom-emoji-exemplars",
            schema_version=1,
            channel_username="@deep_info_life",
            exemplars=(spec1, spec1),
        )

    cfg_path = tmp_path / "cfg.json"
    with pytest.raises(ValueError, match="invalid custom emoji exemplar config"):
        emoji_harvest.load_exemplar_config(cfg_path)

    cfg = emoji_harvest.CustomEmojiExemplarConfig(
        schema_name="video-channel-manager.telegram-custom-emoji-exemplars",
        schema_version=1,
        channel_username="@deep_info_life",
        exemplars=(spec1,),
    )
    cfg_path.write_text(cfg.model_dump_json(), encoding="utf-8")
    assert emoji_harvest.load_exemplar_config(cfg_path).channel_username == "@deep_info_life"

    # Rich HTML parser edge branches (non-matching channel, invalid id, <br/>, <img alt>, invalid datetime)
    tricky_html = f"""
    <html><body>
      <div class="tgme_widget_message" data-post="bad"></div>
      <div class="tgme_widget_message" data-post="other_chan/10"></div>
      <div class="tgme_widget_message" data-post="deep_info_life/321" data-emoji="tg://emoji?id={CUSTOM_ID}">
        <time datetime="invalid-date"></time>
        <time datetime="2026-03-21T17:01:00Z"></time>
        <div class="tgme_widget_message_text">
          ТОП-10:<br/>Животный мир<br><img alt="🌍">
        </div>
      </div>
    </body></html>
    """
    parsed_msgs = emoji_harvest._parse_page(tricky_html, channel_username="@deep_info_life")
    assert len(parsed_msgs) == 1
    assert parsed_msgs[0].custom_emoji_ids == (CUSTOM_ID,)

    # Report validator guards
    harvested = emoji_harvest._to_harvested(cfg, {"key-one": parsed_msgs[0]})
    with pytest.raises(ValidationError, match="must cover every harvested"):
        emoji_harvest.CustomEmojiHarvestReport(
            schema_name="video-channel-manager.telegram-custom-emoji-harvest-report",
            schema_version=1,
            channel_username="@deep_info_life",
            checked_at_utc=datetime(2026, 8, 10, tzinfo=UTC),
            bot_api_validation_performed=True,
            exemplars=harvested,
            all_custom_emoji_ids=(CUSTOM_ID,),
            verified_custom_emoji=(),
        )
    verified_one = emoji_harvest.VerifiedCustomEmoji(
        custom_emoji_id=CUSTOM_ID,
        emoji="1️⃣",
        is_animated=True,
        is_video=False,
        needs_repainting=False,
        source_exemplar_keys=("key-one",),
        source_message_ids=(321,),
    )
    with pytest.raises(ValidationError, match="requires Bot API validation"):
        emoji_harvest.CustomEmojiHarvestReport(
            schema_name="video-channel-manager.telegram-custom-emoji-harvest-report",
            schema_version=1,
            channel_username="@deep_info_life",
            checked_at_utc=datetime(2026, 8, 10, tzinfo=UTC),
            bot_api_validation_performed=False,
            exemplars=harvested,
            all_custom_emoji_ids=(CUSTOM_ID,),
            verified_custom_emoji=(verified_one,),
        )

    # _select_unique ambiguous & _resolve_archive guards
    dup_msg = parsed_msgs[0].model_copy(update={"message_id": 322})
    with pytest.raises(ValueError, match="ambiguous public Telegram exemplar"):
        emoji_harvest._select_unique((parsed_msgs[0], dup_msg), spec=spec1)
    with pytest.raises(ValueError, match="max_archive_pages must be between"):
        emoji_harvest._resolve_archive(
            client=httpx.Client(), channel_username="@deep_info_life", specs=(spec1,), max_pages=0
        )

    # Non-HTML response & _verify_custom_emoji_ids error branches
    json_resp = httpx.Response(
        200, text="{}", headers={"content-type": "application/json"}, request=httpx.Request("GET", "https://t.me")
    )
    with pytest.raises(ValueError, match="non-HTML"):
        emoji_harvest._validate_public_response(json_resp, context="ctx")

    for bad_stickers, match in [
        (["not-dict"], "non-object sticker"),
        ([{"custom_emoji_id": CUSTOM_ID}, {"custom_emoji_id": CUSTOM_ID}], "duplicate custom emoji id"),
        ([], "verification mismatch"),
        ([{"custom_emoji_id": CUSTOM_ID, "emoji": "   "}], "no fallback emoji"),
    ]:
        client = httpx.Client(
            transport=httpx.MockTransport(
                lambda req, _res=bad_stickers: httpx.Response(200, json={"ok": True, "result": _res}, request=req)
            )
        )
        with pytest.raises(ValueError, match=match):
            emoji_harvest._verify_custom_emoji_ids(
                token="tok",
                api_base="https://api.telegram.org",
                custom_ids=(CUSTOM_ID,),
                exemplars=harvested,
                client=client,
            )

    # CLI main() error & success paths
    monkeypatch.delenv("SVODKA_TELEGRAM_BOT_TOKEN", raising=False)
    out_path = tmp_path / "harvest-report.json"
    with pytest.raises(SystemExit, match="SVODKA_TELEGRAM_BOT_TOKEN is required"):
        emoji_harvest.main(["--config", str(cfg_path), "--output", str(out_path), "--verify-bot-api"])

    fake_report = emoji_harvest.CustomEmojiHarvestReport(
        schema_name="video-channel-manager.telegram-custom-emoji-harvest-report",
        schema_version=1,
        channel_username="@deep_info_life",
        checked_at_utc=datetime(2026, 8, 10, tzinfo=UTC),
        bot_api_validation_performed=False,
        exemplars=harvested,
        all_custom_emoji_ids=(CUSTOM_ID,),
        verified_custom_emoji=(),
    )
    monkeypatch.setattr(emoji_harvest, "harvest_custom_emoji", lambda *_a, **_kw: fake_report)
    assert emoji_harvest.main(["--config", str(cfg_path), "--output", str(out_path)]) == 0
    assert out_path.is_file()
    assert CUSTOM_ID in capsys.readouterr().out
