from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_channel_manager.platforms.youtube import write_lock
from video_channel_manager.platforms.youtube.write_lock import (
    _existing_lock_is_stale,
    _pid_is_running,
    _windows_pid_is_running,
    local_youtube_write_lock,
)
from video_channel_manager.platforms.youtube.writer import YouTubeWriteError


class _FakeKernel32:
    def __init__(self, *, handle: int = 1, exit_code: int = 259, last_error: int = 0) -> None:
        self.handle = handle
        self.exit_code = exit_code
        self.last_error = last_error
        self.closed: list[int] = []

    def OpenProcess(self, access: int, inherit_handle: bool, pid: int) -> int:
        assert access == 0x1000
        assert inherit_handle is False
        assert pid > 0
        return self.handle

    def GetExitCodeProcess(self, handle: int, exit_code: object) -> int:
        assert handle == self.handle
        exit_code._obj.value = self.exit_code  # type: ignore[attr-defined]
        return 1

    def CloseHandle(self, handle: int) -> int:
        self.closed.append(handle)
        return 1


def test_windows_pid_probe_reports_active_without_terminating_process() -> None:
    kernel32 = _FakeKernel32(exit_code=259)

    assert _windows_pid_is_running(42, kernel32=kernel32) is True
    assert kernel32.closed == [1]


def test_windows_pid_probe_reports_finished_process() -> None:
    kernel32 = _FakeKernel32(exit_code=0)

    assert _windows_pid_is_running(42, kernel32=kernel32) is False
    assert kernel32.closed == [1]


def test_windows_pid_probe_treats_invalid_pid_as_finished() -> None:
    assert _windows_pid_is_running(42, kernel32=_FakeKernel32(handle=0, last_error=87)) is False


def test_windows_pid_probe_fails_closed_when_query_is_denied() -> None:
    assert _windows_pid_is_running(42, kernel32=_FakeKernel32(handle=0, last_error=5)) is True


def test_pid_dispatch_never_calls_os_kill_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    def destructive_probe(pid: int, signal: int) -> None:
        raise AssertionError(f"os.kill({pid}, {signal}) must not be used on Windows")

    monkeypatch.setattr(write_lock, "os", SimpleNamespace(name="nt", kill=destructive_probe))
    monkeypatch.setattr(write_lock, "_windows_pid_is_running", lambda pid: pid == 42)

    assert _pid_is_running(42) is True


def test_nested_lock_is_rejected_and_owner_lock_survives(tmp_path: Path) -> None:
    lock_path = tmp_path / "youtube.lock"

    with local_youtube_write_lock(lock_path, account="legendary-poet", channel_id="channel"):
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        assert payload["pid"] == os.getpid()
        assert payload["nonce"]
        with pytest.raises(YouTubeWriteError, match="already active"):
            with local_youtube_write_lock(lock_path, account="legendary-poet", channel_id="channel"):
                pass
        assert lock_path.exists()

    assert not lock_path.exists()


def test_fresh_incomplete_lock_is_not_deleted(tmp_path: Path) -> None:
    lock_path = tmp_path / "youtube.lock"
    lock_path.write_text("", encoding="utf-8")

    assert _existing_lock_is_stale(lock_path) is False


def test_old_incomplete_lock_is_never_auto_reclaimed(tmp_path: Path) -> None:
    lock_path = tmp_path / "youtube.lock"
    lock_path.write_text("", encoding="utf-8")
    old = time.time() - 120
    os.utime(lock_path, (old, old))

    assert _existing_lock_is_stale(lock_path) is False
    with pytest.raises(YouTubeWriteError, match="already active"):
        with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
            pytest.fail("an incomplete lock requires manual inspection")
    assert lock_path.read_text(encoding="utf-8") == ""


def test_duplicate_lock_metadata_is_not_auto_reclaimed(tmp_path: Path) -> None:
    lock_path = tmp_path / "duplicate.lock"
    lock_path.write_text(
        json.dumps({"pid": 99999999, "hostname": socket.gethostname(), "nonce": "old"}).replace(
            '"pid": 99999999', '"pid": 99999999, "pid": 1'
        ),
        encoding="utf-8",
    )

    assert _existing_lock_is_stale(lock_path) is False
    with pytest.raises(YouTubeWriteError, match="already active"):
        with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
            pytest.fail("duplicate lock metadata requires manual inspection")
    assert '"pid": 99999999, "pid": 1' in lock_path.read_text(encoding="utf-8")


def test_release_does_not_remove_replacement_lock(tmp_path: Path) -> None:
    lock_path = tmp_path / "youtube.lock"

    replaced = False
    with local_youtube_write_lock(lock_path, account="legendary-poet", channel_id="channel"):
        try:
            lock_path.unlink()
        except PermissionError:
            # Windows keeps the lock file open while the OS guard is held.
            assert lock_path.exists()
        else:
            replaced = True
            lock_path.write_text(
                json.dumps({"pid": os.getpid(), "nonce": "replacement", "hostname": "replacement-host"}),
                encoding="utf-8",
            )

    if replaced:
        assert lock_path.exists()
        lock_path.unlink()
    else:
        assert not lock_path.exists()


def test_lock_rejects_blank_identity(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="cannot be blank"):
        with local_youtube_write_lock(tmp_path / "youtube.lock", account=" ", channel_id="channel"):
            pass


def test_stale_dead_pid_recovery_and_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert _windows_pid_is_running(0) is False
    assert _pid_is_running(0) is False

    # Dead local PID is quarantined and replaced cleanly on next lock acquisition.
    lock_path = tmp_path / "dead.lock"
    lock_path.write_text(
        json.dumps({"pid": 99999999, "hostname": socket.gethostname(), "nonce": "old-nonce"}),
        encoding="utf-8",
    )
    monkeypatch.setattr("video_channel_manager.platforms.youtube.write_lock._pid_is_running", lambda _pid: False)
    with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
        assert json.loads(lock_path.read_text(encoding="utf-8"))["account"] == "acc"
    assert not lock_path.exists()

    # Different hostname is never treated as stale.
    remote_lock = tmp_path / "remote.lock"
    remote_lock.write_text(
        json.dumps({"pid": 99999999, "hostname": "other-host.invalid", "nonce": "n"}),
        encoding="utf-8",
    )
    assert _existing_lock_is_stale(remote_lock) is False

    # Malformed PID metadata is ambiguous and fails closed.
    bad_pid_lock = tmp_path / "badpid.lock"
    bad_pid_lock.write_text(json.dumps({"pid": "not-an-int", "hostname": socket.gethostname()}), encoding="utf-8")
    assert _existing_lock_is_stale(bad_pid_lock) is False
    bad_type_lock = tmp_path / "badtype.lock"
    bad_type_lock.write_text(json.dumps({"pid": [], "hostname": socket.gethostname()}), encoding="utf-8")
    assert _existing_lock_is_stale(bad_type_lock) is False

    # Exercise POSIX os.kill branches without mutating the process-wide os.name.
    os_proxy = SimpleNamespace(name="posix", kill=None)
    monkeypatch.setattr(write_lock, "os", os_proxy)

    def raise_lookup(_pid: int, _sig: int) -> None:
        raise ProcessLookupError

    os_proxy.kill = raise_lookup
    assert _pid_is_running(12345) is False

    def raise_perm(_pid: int, _sig: int) -> None:
        raise PermissionError

    os_proxy.kill = raise_perm
    assert _pid_is_running(12345) is True

    def raise_unknown(_pid: int, _sig: int) -> None:
        raise OSError("process state cannot be determined")

    os_proxy.kill = raise_unknown
    assert _pid_is_running(12345) is True


def _lock_child_env() -> dict[str, str]:
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_crash_before_atomic_lock_publication_leaves_no_stale_sentinel(tmp_path: Path) -> None:
    lock_path = tmp_path / "youtube.lock"
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from video_channel_manager.platforms.youtube import write_lock
        write_lock.os.link = lambda *_args, **_kwargs: os._exit(37)
        with write_lock.local_youtube_write_lock(Path(sys.argv[1]), account="acc", channel_id="chan"):
            pass
        """
    )
    child = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        env=_lock_child_env(),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert child.returncode == 37, child.stderr
    assert not lock_path.exists()
    assert len(list(tmp_path.glob(f"{write_lock._lock_temp_prefix(lock_path)}*.tmp"))) == 1

    with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
        assert lock_path.exists()
        assert list(tmp_path.glob(f"{write_lock._lock_temp_prefix(lock_path)}*.tmp")) == []

    assert not lock_path.exists()


def test_crash_after_atomic_lock_link_is_recovered_without_replay(tmp_path: Path, monkeypatch) -> None:
    lock_path = tmp_path / "youtube.lock"
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from video_channel_manager.platforms.youtube import write_lock
        original_unlink = Path.unlink
        lock_path = Path(sys.argv[1])
        def crash_after_link(path, *args, **kwargs):
            if path.parent == lock_path.parent and path.name.startswith(write_lock._lock_temp_prefix(lock_path)) and path.suffix == ".tmp":
                os._exit(38)
            return original_unlink(path, *args, **kwargs)
        Path.unlink = crash_after_link
        with write_lock.local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
            pass
        """
    )
    child = subprocess.run(
        [sys.executable, "-c", script, str(lock_path)],
        env=_lock_child_env(),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert child.returncode == 38, child.stderr
    assert lock_path.is_file()
    assert len(list(tmp_path.glob(f"{write_lock._lock_temp_prefix(lock_path)}*.tmp"))) == 1
    monkeypatch.setattr(write_lock, "_pid_is_running", lambda _pid: False)

    with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
        assert json.loads(lock_path.read_text(encoding="utf-8"))["account"] == "acc"
        assert list(tmp_path.glob(f"{write_lock._lock_temp_prefix(lock_path)}*.tmp")) == []

    assert not lock_path.exists()


def test_pid_reuse_never_reclaims_a_lock_owned_by_another_live_process(tmp_path: Path, monkeypatch) -> None:
    lock_path = tmp_path / "youtube.lock"
    payload = {
        "pid": 4242,
        "hostname": socket.gethostname(),
        "nonce": "prior-owner",
        "account": "acc",
        "channel_id": "chan",
        "started_at": "2026-12-24T00:00:00+00:00",
    }
    lock_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(write_lock, "_pid_is_running", lambda _pid: True)

    with pytest.raises(YouTubeWriteError, match="already active"):
        with local_youtube_write_lock(lock_path, account="acc", channel_id="chan"):
            pytest.fail("a reused live PID must keep the prior lock blocking")

    assert json.loads(lock_path.read_text(encoding="utf-8")) == payload


def test_lock_temp_cleanup_does_not_overlap_a_longer_lock_name(tmp_path: Path) -> None:
    first = tmp_path / "youtube.lock"
    second = tmp_path / "youtube.lock.extra"
    orphan_for_second = tmp_path / f"{write_lock._lock_temp_prefix(second)}orphan.tmp"
    orphan_for_second.write_text("other lock's abandoned temp", encoding="utf-8")

    with local_youtube_write_lock(first, account="acc", channel_id="first"):
        assert orphan_for_second.exists()

    assert orphan_for_second.read_text(encoding="utf-8") == "other lock's abandoned temp"
