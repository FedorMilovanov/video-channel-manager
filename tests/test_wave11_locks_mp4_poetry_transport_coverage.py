from __future__ import annotations

import os
import socket
import struct
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from tests.test_lordchrist_provider_outcome import _prepared_fixture
from tests.test_poetry_quote_shorts import codes, packet
from video_channel_manager import poetry_quote_shorts as pqs, telegram_transport as tg_trans
from video_channel_manager.editorial._project_profiles import LEGENDARY_POET_AUTHOR_PLAYLISTS
from video_channel_manager.instagram import mp4_structure as mp4
from video_channel_manager.platforms.youtube import write_lock as yt_lock
from video_channel_manager.platforms.youtube.writer import YouTubeWriteError


def _box(box_type: str, payload: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(payload), box_type.encode("latin-1")) + payload


def test_youtube_write_lock_windows_pid_stale_quarantine_and_write_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # _windows_pid_is_running branches via stubbed kernel32
    assert yt_lock._windows_pid_is_running(0) is False

    class FakeKernel32:
        def __init__(self, *, open_ret: int, last_error: int = 0, exit_ok: bool = True, exit_val: int = 259) -> None:
            self.open_ret = open_ret
            self.last_error = last_error
            self.exit_ok = exit_ok
            self.exit_val = exit_val
            self.closed = False

        def OpenProcess(self, _access: int, _inherit: bool, _pid: int) -> int:
            return self.open_ret

        def GetExitCodeProcess(self, _handle: int, ptr: Any) -> bool:
            ptr._obj.value = self.exit_val
            return self.exit_ok

        def CloseHandle(self, _handle: int) -> bool:
            self.closed = True
            return True

    assert yt_lock._windows_pid_is_running(10, kernel32=FakeKernel32(open_ret=0, last_error=87)) is False
    assert yt_lock._windows_pid_is_running(10, kernel32=FakeKernel32(open_ret=0, last_error=5)) is True
    k_fail_exit = FakeKernel32(open_ret=1, exit_ok=False)
    assert yt_lock._windows_pid_is_running(10, kernel32=k_fail_exit) is True
    assert k_fail_exit.closed is True
    assert yt_lock._windows_pid_is_running(10, kernel32=FakeKernel32(open_ret=1, exit_ok=True, exit_val=0)) is False
    assert yt_lock._windows_pid_is_running(10, kernel32=FakeKernel32(open_ret=1, exit_ok=True, exit_val=259)) is True

    # Exercise the POSIX os.kill branch explicitly on Windows too.
    posix_os = SimpleNamespace(name="posix", kill=os.kill)
    monkeypatch.setattr(yt_lock, "os", posix_os)
    assert yt_lock._pid_is_running(0) is False
    assert yt_lock._pid_is_running(os.getpid()) is True
    monkeypatch.setattr(posix_os, "kill", lambda *_a: (_ for _ in ()).throw(PermissionError()))
    assert yt_lock._pid_is_running(999999) is True
    monkeypatch.setattr(posix_os, "kill", lambda *_a: (_ for _ in ()).throw(ProcessLookupError()))
    assert yt_lock._pid_is_running(999999) is False
    # Restore the real OS module before exercising filesystem/lock operations.
    monkeypatch.setattr(yt_lock, "os", os)

    # _existing_lock_is_stale & local_youtube_write_lock
    with pytest.raises(ValueError, match="cannot be blank"):
        with yt_lock.local_youtube_write_lock(tmp_path / "l.lock", account="  ", channel_id="UC1"):
            pass

    lock_file = tmp_path / "yt.lock"
    lock_file.write_text('{"hostname": "other-host", "pid": 1}', encoding="utf-8")
    assert yt_lock._existing_lock_is_stale(lock_file) is False
    with pytest.raises(YouTubeWriteError, match="already active"):
        with yt_lock.local_youtube_write_lock(lock_file, account="acc", channel_id="UC1"):
            pass

    # Stale lock (same host, dead pid) is quarantined and replaced cleanly
    lock_file.write_text(f'{{"hostname": "{socket.gethostname()}", "pid": 999999}}', encoding="utf-8")
    with yt_lock.local_youtube_write_lock(lock_file, account="acc", channel_id="UC1"):
        assert lock_file.is_file()
    assert not lock_file.exists()

    # Non-progress os.write cleans up lock and re-raises OSError
    monkeypatch.setattr(os, "write", lambda *_a: 0)
    with pytest.raises(OSError, match="no progress"):
        with yt_lock.local_youtube_write_lock(lock_file, account="acc", channel_id="UC1"):
            pass


def test_instagram_mp4_structure_boxes_edit_lists_and_video_samples(tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(mp4.InstagramMp4StructureError, match="empty_mp4"):
        mp4.inspect_instagram_mp4_structure(empty)
    with pytest.raises(mp4.InstagramMp4StructureError, match="empty_mp4"):
        mp4.inspect_instagram_mp4_video_sample(empty)

    with pytest.raises(mp4.InstagramMp4StructureError, match="read_failed"):
        mp4.inspect_instagram_mp4_structure(tmp_path / "missing.mp4")
    with pytest.raises(mp4.InstagramMp4StructureError, match="read_failed"):
        mp4.inspect_instagram_mp4_video_sample(tmp_path / "missing.mp4")

    # Truncated & invalid size boxes
    short = tmp_path / "short.mp4"
    short.write_bytes(b"1234")
    with pytest.raises(mp4.InstagramMp4StructureError, match="trailing_or_truncated"):
        mp4.inspect_instagram_mp4_structure(short)

    bad_sz = tmp_path / "badsz.mp4"
    bad_sz.write_bytes(struct.pack(">I4s", 4, b"ftyp") + b"xxxx")
    with pytest.raises(mp4.InstagramMp4StructureError, match="invalid_mp4_box_size"):
        mp4.inspect_instagram_mp4_structure(bad_sz)

    exceed_sz = tmp_path / "exceed.mp4"
    exceed_sz.write_bytes(struct.pack(">I4s", 999, b"ftyp") + b"xxxx")
    with pytest.raises(mp4.InstagramMp4StructureError, match="mp4_box_exceeds_parent"):
        mp4.inspect_instagram_mp4_structure(exceed_sz)

    # Valid extended-size ftyp + moov (with edts without elst) + size==0 mdat
    ext_ftyp = struct.pack(">I4sQ", 1, b"ftyp", 20) + b"isom"
    edts_empty = _box("edts", b"")
    trak_edts = _box("trak", edts_empty)
    moov_edts = _box("moov", trak_edts)
    mdat_zero = struct.pack(">I4s", 0, b"mdat") + b"videodata"
    edts_mp4 = tmp_path / "edts.mp4"
    edts_mp4.write_bytes(ext_ftyp + moov_edts + mdat_zero)
    with pytest.raises(mp4.InstagramMp4StructureError, match="mp4_edit_list_present"):
        mp4.inspect_instagram_mp4_structure(edts_mp4)

    # Clean ftyp + moov + mdat structure
    clean_mp4 = tmp_path / "clean.mp4"
    clean_mp4.write_bytes(_box("ftyp", b"isom") + _box("moov", _box("mvhd", b"0123")) + _box("mdat", b"abcd"))
    ev = mp4.inspect_instagram_mp4_structure(clean_mp4)
    assert ev.moov_before_mdat is True

    # Video sample inspection: h264 avc1 + avcC, and hevc hvc1 + hvcC
    avcc = _box("avcC", bytes([1, 0x64, 0, 0x1F, 0xFF]))  # nal_length_size = 4
    avc1 = _box("avc1", b"\x00" * 78 + avcc)
    stsd_h264 = _box("stsd", b"\x00" * 8 + avc1)
    moov_h264 = _box("moov", _box("trak", _box("mdia", _box("minf", _box("stbl", stsd_h264)))))
    h264_mp4 = tmp_path / "h264.mp4"
    h264_mp4.write_bytes(_box("ftyp", b"isom") + moov_h264 + _box("mdat", b"0000"))
    sample_ev = mp4.inspect_instagram_mp4_video_sample(h264_mp4)
    assert sample_ev.codec == "h264"
    assert sample_ev.nal_length_size == 4

    hvcc_short = _box("hvcC", b"\x00" * 10)
    hvc1_short = _box("hvc1", b"\x00" * 78 + hvcc_short)
    moov_hevc = _box(
        "moov", _box("trak", _box("mdia", _box("minf", _box("stbl", _box("stsd", b"\x00" * 8 + hvc1_short)))))
    )
    hevc_mp4 = tmp_path / "hevc_short.mp4"
    hevc_mp4.write_bytes(_box("ftyp", b"isom") + moov_hevc)
    with pytest.raises(mp4.InstagramMp4StructureError, match="mp4_hvcC_truncated"):
        mp4.inspect_instagram_mp4_video_sample(hevc_mp4)


def test_poetry_quote_shorts_all_remaining_validation_branches() -> None:
    assert pqs._web_url(123) is False
    assert pqs._web_url("https://example.org/with space") is False
    assert pqs._web_url("https://user:pass@example.org/x") is False

    # Schema, project, poet/work, edition, source & pronunciation branches
    bad1 = packet()
    bad1.update(
        {
            "schema_version": 2,
            "project_key": "other",
            "poet": "",
            "edition": "not-map",
            "sources": ["not-map", {"url": "http://bad", "citation": "", "class": ""}],
            "pronunciation_notes": ["not-map", {"token": "", "stressed": "", "sense": ""}],
            "other_playlists": "not-list",
            "format_mode": "unknown",
            "audio_review": "not-map",
        }
    )
    c1 = codes(bad1, require_audio_review=True)
    assert {
        "schema_version",
        "project_identity",
        "work_identity",
        "edition",
        "source_record",
        "source_class",
        "pronunciation_note",
        "playlist_schema",
        "format_mode",
        "audio_review",
        "audio_unverified",
    }.issubset(c1)

    # Playlist & public-facing URL guards + audio_review="reviewed" checks
    some_poet, some_pl = next(iter(LEGENDARY_POET_AUTHOR_PLAYLISTS.items()))
    bad2 = packet()
    bad2["author_playlist"] = "https://www.youtube.com/playlist?list=PLunknown"
    bad2["other_playlists"] = ["https://example.org/not-playlist", some_pl]
    bad2["short_description"] = (
        "Достаточно длинное описание с чужой ссылкой https://gospod-bog.ru/test и "
        "https://www.youtube.com/playlist?list=PLunreg и https://vk.ru/unknown_club для проверки."
    )
    bad2["audio_review"] = {"status": "reviewed", "sha256": "bad", "reviewer": "  "}
    c2 = {issue.code for issue in pqs.validate_poetry_quote_packet(bad2, planned_comment="mismatch")}
    assert {
        "unknown_playlist",
        "foreign_author_playlist",
        "foreign_or_admin_url",
        "unknown_public_link",
        "planned_comment_mismatch",
        "audio_receipt",
        "audio_reviewer",
    }.issubset(c2)

    bad3 = packet()
    bad3["author_playlist"] = some_pl  # poet is "Тестовый Поэт", not some_poet
    assert some_poet != bad3["poet"]
    assert "author_playlist_mismatch" in codes(bad3)


def test_telegram_transport_error_paths_preflight_and_dispatch() -> None:
    # _api_call transport & protocol errors
    for exc_to_raise, expected_effect in [
        (httpx.ConnectError("conn"), "not_dispatched"),
        (httpx.ReadTimeout("timeout"), "may_exist"),
        (httpx.HTTPError("http"), "may_exist"),
    ]:
        c_err = httpx.Client(transport=httpx.MockTransport(lambda _r, _e=exc_to_raise: (_ for _ in ()).throw(_e)))
        with pytest.raises(tg_trans.TelegramApiError) as ei:
            tg_trans._api_call(
                c_err, api_base="https://api.telegram.org", token="tok", method="sendMessage", payload={}, mutation=True
            )
        assert ei.value.provider_effect == expected_effect

    for resp_fn, expected_msg in [
        (lambda r: httpx.Response(502, text="not-json", request=r), "non-JSON"),
        (lambda r: httpx.Response(200, json=["list"], request=r), "non-object"),
        (
            lambda r: httpx.Response(
                429, json={"ok": False, "error_code": "bad", "parameters": {"retry_after": "bad"}}, request=r
            ),
            "Telegram rejected request",
        ),
        (lambda r: httpx.Response(200, json={"ok": True}, request=r), "no result"),
    ]:
        c_resp = httpx.Client(transport=httpx.MockTransport(resp_fn))
        with pytest.raises(tg_trans.TelegramApiError, match=expected_msg):
            tg_trans._api_call(
                c_resp, api_base="https://api.telegram.org", token="tok", method="getMe", payload={}, mutation=False
            )

    with pytest.raises(tg_trans.TelegramApiError, match="not an object"):
        tg_trans._result_dict([], method="getMe", provider_effect="not_dispatched")
    with pytest.raises(tg_trans.TelegramApiError, match="not a list"):
        tg_trans._result_list({}, method="getChatAdministrators")

    # _validate_channel_record errors
    for bad_chat, match in [
        ({}, "no valid numeric id"),
        ({"id": 999}, "id does not match"),
        ({"id": -1001295216957, "username": "wrong"}, "username does not match"),
        ({"id": -1001295216957, "username": "lordchrist", "type": "supergroup"}, "not a channel"),
    ]:
        with pytest.raises(tg_trans.TelegramApiError, match=match):
            tg_trans._validate_channel_record(bad_chat, expected_chat_id=-1001295216957)

    # dispatch_prepared timestamp, legacy rendered=None mode, and 429 retryable reset
    queue, _policy, ledger, envelope, _rendered, now = _prepared_fixture()
    with pytest.raises(ValueError, match="timezone-aware"):
        tg_trans.dispatch_prepared(queue, envelope, ledger, token="tok", now=datetime(2026, 8, 9, 6, 17))
    with pytest.raises(ValueError, match="expired or has an invalid future timestamp"):
        tg_trans.dispatch_prepared(queue, envelope, ledger, token="tok", now=now + timedelta(hours=2))

    # 429 retryable resets entry to pending
    ledger_429 = ledger.model_copy(deep=True)
    c_429 = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                429,
                json={
                    "ok": False,
                    "error_code": 429,
                    "description": "Too Many Requests",
                    "parameters": {"retry_after": 5},
                },
                request=r,
            )
        )
    )
    out_429 = tg_trans.dispatch_prepared(queue, envelope, ledger_429, token="tok", rendered=None, client=c_429, now=now)
    assert out_429.state == "pending"
    assert out_429.provider_effect == "confirmed_absent"

    # Legacy rendered=None success path
    ledger_ok = ledger.model_copy(deep=True)
    c_ok = httpx.Client(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(
                200,
                json={
                    "ok": True,
                    "result": {
                        "message_id": 777,
                        "text": envelope.text,
                        "chat": {
                            "id": envelope.target.chat_id,
                            "username": envelope.target.chat_username,
                            "type": "channel",
                        },
                    },
                },
                request=r,
            )
        )
    )
    out_ok = tg_trans.dispatch_prepared(queue, envelope, ledger_ok, token="tok", rendered=None, client=c_ok, now=now)
    assert out_ok.state == "published"
    assert out_ok.message_id == 777
