from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

import pytest

from video_channel_manager.platforms.vk import lock as vk_lock
from video_channel_manager.platforms.vk.writer import VkWriteError
from video_channel_manager.platforms.youtube import write_lock as yt_lock
from video_channel_manager.platforms.youtube.writer import YouTubeWriteError


def _write_json(path: Path, payload: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _dead_payload(nonce: str = "dead-lock") -> dict[str, object]:
    return {"pid": 999_999, "hostname": socket.gethostname(), "nonce": nonce}


def _live_payload(nonce: str = "live-lock") -> dict[str, object]:
    return {"pid": os.getpid(), "hostname": socket.gethostname(), "nonce": nonce}


@pytest.mark.parametrize(
    ("module", "stale_attr"),
    [
        (vk_lock, "_stale"),
        (yt_lock, "_existing_lock_is_stale"),
    ],
)
def test_remove_stale_lock_refuses_to_evict_replacement_after_stale_check(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    stale_attr: str,
) -> None:
    lock_path = tmp_path / "writer.lock"
    _write_json(lock_path, _dead_payload())
    original_stale = getattr(module, stale_attr)

    def stale_then_replace(path: Path, **kwargs: object) -> bool:
        result = original_stale(path, **kwargs)
        assert result is True
        # Simulate another writer replacing the dead lock before os.replace runs.
        lock_path.unlink()
        _write_json(lock_path, _live_payload("live-contender-B"))
        return result

    monkeypatch.setattr(module, stale_attr, stale_then_replace)

    assert module._remove_stale_lock(lock_path) is False  # type: ignore[attr-defined]
    assert lock_path.exists()
    assert json.loads(lock_path.read_text(encoding="utf-8"))["nonce"] == "live-contender-B"
    assert list(tmp_path.glob("*.stale-*")) == []


@pytest.mark.parametrize(
    ("module", "stale_attr"),
    [
        (vk_lock, "_stale"),
        (yt_lock, "_existing_lock_is_stale"),
    ],
)
def test_remove_stale_lock_restores_live_lock_if_replaced_immediately_before_os_replace(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    stale_attr: str,
) -> None:
    lock_path = tmp_path / "writer.lock"
    _write_json(lock_path, _dead_payload())
    real_replace = os.replace
    swapped = False

    def race_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        nonlocal swapped
        if not swapped and Path(src) == lock_path:
            swapped = True
            lock_path.unlink()
            _write_json(lock_path, _live_payload("live-nano-race"))
        real_replace(src, dst)

    monkeypatch.setattr(module.os, "replace", race_replace)  # type: ignore[attr-defined]

    assert module._remove_stale_lock(lock_path) is False  # type: ignore[attr-defined]
    assert swapped is True
    assert lock_path.exists()
    assert json.loads(lock_path.read_text(encoding="utf-8"))["nonce"] == "live-nano-race"
    assert list(tmp_path.glob("*.stale-*")) == []


@pytest.mark.parametrize("kind", ["vk", "youtube"])
def test_os_guard_blocks_stale_reclaim_even_when_lock_metadata_looks_dead_or_ancient(
    tmp_path: Path,
    kind: str,
) -> None:
    if kind == "vk":
        lock_path = vk_lock.community_vk_write_lock_path(tmp_path / "vk.lock", community_id=1)
        ctx = vk_lock.local_vk_write_lock(lock_path, account="acc", community_id=1, operation="op")
        exc_type: type[Exception] = VkWriteError
        module = vk_lock
    else:
        lock_path = tmp_path / "guarded.lock"
        ctx = yt_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="ch")
        exc_type = YouTubeWriteError
        module = yt_lock

    with ctx:
        # Even if metadata is overwritten with a dead PID and ancient mtime,
        # the OS-level .guard lock protects the active owner.
        _write_json(lock_path, _dead_payload("forged-dead"))
        old = time.time() - 86_400
        os.utime(lock_path, (old, old))

        assert module._remove_stale_lock(lock_path) is False
        contender = (
            vk_lock.local_vk_write_lock(lock_path, account="acc", community_id=1, operation="op2")
            if kind == "vk"
            else yt_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="ch")
        )
        with pytest.raises(exc_type, match="already active"):
            contender.__enter__()
        assert lock_path.exists()


@pytest.mark.parametrize("kind", ["vk", "youtube"])
def test_dead_lock_without_active_guard_is_reclaimed_and_cleaned_up(tmp_path: Path, kind: str) -> None:
    if kind == "vk":
        lock_path = vk_lock.community_vk_write_lock_path(tmp_path / "vk.lock", community_id=1)
        _write_json(lock_path, _dead_payload("stale-owner"))
        with vk_lock.local_vk_write_lock(lock_path, account="acc", community_id=1, operation="op"):
            payload = json.loads(lock_path.read_text(encoding="utf-8"))
            assert payload["pid"] == os.getpid()
            assert payload["nonce"] != "stale-owner"
    else:
        lock_path = tmp_path / "reclaim.lock"
        _write_json(lock_path, _dead_payload("stale-owner"))
        with yt_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="ch"):
            payload = json.loads(lock_path.read_text(encoding="utf-8"))
            assert payload["pid"] == os.getpid()
            assert payload["nonce"] != "stale-owner"

    assert not lock_path.exists()
    assert list(tmp_path.glob("*.stale-*")) == []


@pytest.mark.parametrize("kind", ["vk", "youtube"])
def test_foreign_host_lock_is_not_reclaimed(tmp_path: Path, kind: str) -> None:
    if kind == "vk":
        lock_path = vk_lock.community_vk_write_lock_path(tmp_path / "vk.lock", community_id=1)
        _write_json(lock_path, {"pid": 999_999, "hostname": "other-host.example", "nonce": "remote-owner"})
        with pytest.raises(VkWriteError, match="already active"):
            with vk_lock.local_vk_write_lock(lock_path, account="acc", community_id=1, operation="op"):
                pass
    else:
        lock_path = tmp_path / "foreign.lock"
        _write_json(lock_path, {"pid": 999_999, "hostname": "other-host.example", "nonce": "remote-owner"})
        with pytest.raises(YouTubeWriteError, match="already active"):
            with yt_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="ch"):
                pass

    assert json.loads(lock_path.read_text(encoding="utf-8"))["nonce"] == "remote-owner"


@pytest.mark.parametrize("kind", ["vk", "youtube"])
def test_windows_os_guard_lock_acquire_contention_and_release(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    import sys
    import types

    calls: list[tuple[int, int]] = []
    should_fail = False

    fake_msvcrt = types.ModuleType("msvcrt")
    fake_msvcrt.LK_NBLCK = 2  # type: ignore[attr-defined]
    fake_msvcrt.LK_UNLCK = 0  # type: ignore[attr-defined]

    def fake_locking(fd: int, mode: int, nbytes: int) -> None:
        assert nbytes == 1
        calls.append((fd, mode))
        if should_fail:
            raise OSError("locked by another process")

    fake_msvcrt.locking = fake_locking  # type: ignore[attr-defined]
    module = vk_lock if kind == "vk" else yt_lock
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(module.os, "name", "nt")

    guard_path = tmp_path / "win.lock.guard"
    fd = os.open(guard_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        assert module._try_acquire_os_lock(fd) is True
        assert guard_path.stat().st_size == 1
        should_fail = True
        assert module._try_acquire_os_lock(fd) is False
        module._release_os_lock(fd)
        assert [mode for _, mode in calls] == [2, 2, 0]
    finally:
        os.close(fd)


@pytest.mark.parametrize("kind", ["vk", "youtube"])
def test_concurrent_threads_never_co_acquire_guarded_lock(tmp_path: Path, kind: str) -> None:
    lock_path = tmp_path / "race.lock"
    barrier = threading.Barrier(8)
    entered = threading.Event()
    release = threading.Event()
    winners = 0
    losers = 0
    count_lock = threading.Lock()
    exc_type: type[Exception] = VkWriteError if kind == "vk" else YouTubeWriteError

    def worker() -> None:
        nonlocal winners, losers
        barrier.wait()
        try:
            ctx = (
                vk_lock.local_vk_write_lock(lock_path, account="acc", community_id=1, operation="op")
                if kind == "vk"
                else yt_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="ch")
            )
            with ctx:
                with count_lock:
                    winners += 1
                entered.set()
                release.wait(timeout=5.0)
        except exc_type:
            with count_lock:
                losers += 1

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    assert entered.wait(timeout=5.0)
    time.sleep(0.05)
    release.set()
    for t in threads:
        t.join(timeout=5.0)

    assert winners == 1
    assert losers == 7
    assert not lock_path.exists()
    assert list(tmp_path.glob("*.stale-*")) == []


@pytest.mark.parametrize(
    ("module", "stale_attr"),
    [
        (vk_lock, "_stale"),
        (yt_lock, "_existing_lock_is_stale"),
    ],
)
def test_remove_stale_lock_returns_true_when_lock_disappeared_before_check(
    tmp_path: Path,
    module: object,
    stale_attr: str,
) -> None:
    del stale_attr
    missing = tmp_path / "missing.lock"
    assert module._remove_stale_lock(missing) is True  # type: ignore[attr-defined]
