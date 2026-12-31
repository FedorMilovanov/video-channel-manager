from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from video_channel_manager.platforms.vk.lock import (
    _pid_is_running,
    _release_owned_lock,
    _require_issue323_execution_identity,
    _stale,
    _windows_pid_is_running,
    community_vk_write_lock_path,
    local_vk_write_lock,
)
from video_channel_manager.platforms.vk.writer import VkWriteError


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


def _canonical(tmp_path: Path, community_id: int) -> Path:
    return community_vk_write_lock_path(tmp_path, community_id=community_id)


def _exact_issue323_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, approved_sha: str) -> None:
    monkeypatch.setenv("VCM_ISSUE323_APPROVED_MAIN_SHA", approved_sha)

    def fake_git(args: tuple[str, ...], *, cwd: Path) -> str:
        if args == ("rev-parse", "--show-toplevel"):
            return str(tmp_path.resolve())
        if args == ("branch", "--show-current"):
            return "main"
        if args == ("rev-parse", "HEAD"):
            return approved_sha
        if args == ("rev-parse", "--verify", "origin/main"):
            return approved_sha
        if args == ("status", "--porcelain=v1", "--untracked-files=normal"):
            return ""
        raise AssertionError(f"unexpected git invocation: {args} @ {cwd}")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._git_output", fake_git)


def test_windows_pid_probe_reports_active_without_terminating_process() -> None:
    kernel32 = _FakeKernel32(exit_code=259)

    assert _windows_pid_is_running(42, kernel32=kernel32) is True
    assert kernel32.closed == [1]


def test_windows_pid_probe_reports_finished_process() -> None:
    kernel32 = _FakeKernel32(exit_code=0)

    assert _windows_pid_is_running(42, kernel32=kernel32) is False
    assert kernel32.closed == [1]


def test_windows_pid_probe_treats_invalid_pid_as_finished() -> None:
    kernel32 = _FakeKernel32(handle=0, last_error=87)

    assert _windows_pid_is_running(42, kernel32=kernel32) is False


def test_windows_pid_probe_fails_closed_on_access_denied() -> None:
    kernel32 = _FakeKernel32(handle=0, last_error=5)

    assert _windows_pid_is_running(42, kernel32=kernel32) is True


def test_pid_probe_reports_live_process_and_reaped_child() -> None:
    import subprocess
    import sys

    assert _pid_is_running(os.getpid()) is True

    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait(timeout=15)
    assert _pid_is_running(child.pid) is False


def test_pid_dispatch_never_calls_os_kill_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("video_channel_manager.platforms.vk.lock.os.name", "nt")
    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._windows_pid_is_running", lambda pid: pid == 42)

    def destructive_probe(pid: int, signal: int) -> None:
        raise AssertionError(f"os.kill({pid}, {signal}) must not be used on Windows")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock.os.kill", destructive_probe)

    assert _pid_is_running(42) is True


def test_community_lock_path_is_deterministic_and_identity_scoped(tmp_path: Path) -> None:
    assert _canonical(tmp_path, 7) == tmp_path / "locks" / "vk-community-7.lock"
    assert _canonical(tmp_path, 8) == tmp_path / "locks" / "vk-community-8.lock"


def test_issue323_execution_identity_requires_exact_approved_sha(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VCM_ISSUE323_APPROVED_MAIN_SHA", raising=False)

    with pytest.raises(VkWriteError, match="VCM_ISSUE323_APPROVED_MAIN_SHA"):
        _require_issue323_execution_identity(
            community_id=68859909,
            operation="milovi-issue-323-finalize-internal-promotion",
        )


def test_issue323_execution_identity_blocks_dirty_checkout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    approved_sha = "a" * 40
    _exact_issue323_git(monkeypatch, tmp_path, approved_sha)

    def dirty_git(args: tuple[str, ...], *, cwd: Path) -> str:
        if args == ("status", "--porcelain=v1", "--untracked-files=normal"):
            return " M src/video_channel_manager/platforms/vk/lock.py"
        if args == ("rev-parse", "--show-toplevel"):
            return str(tmp_path.resolve())
        if args == ("branch", "--show-current"):
            return "main"
        if args in {("rev-parse", "HEAD"), ("rev-parse", "--verify", "origin/main")}:
            return approved_sha
        raise AssertionError(f"unexpected git invocation: {args} @ {cwd}")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._git_output", dirty_git)
    with pytest.raises(VkWriteError, match="worktree=dirty"):
        _require_issue323_execution_identity(
            community_id=68859909,
            operation="milovi-issue-323-finalize-internal-promotion",
        )


def test_issue323_execution_identity_blocks_origin_main_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    approved_sha = "a" * 40
    _exact_issue323_git(monkeypatch, tmp_path, approved_sha)

    def stale_origin_git(args: tuple[str, ...], *, cwd: Path) -> str:
        if args == ("rev-parse", "--show-toplevel"):
            return str(tmp_path.resolve())
        if args == ("branch", "--show-current"):
            return "main"
        if args == ("rev-parse", "HEAD"):
            return approved_sha
        if args == ("rev-parse", "--verify", "origin/main"):
            return "b" * 40
        if args == ("status", "--porcelain=v1", "--untracked-files=normal"):
            return ""
        raise AssertionError(f"unexpected git invocation: {args} @ {cwd}")

    monkeypatch.setattr("video_channel_manager.platforms.vk.lock._git_output", stale_origin_git)
    with pytest.raises(VkWriteError, match="origin/main"):
        _require_issue323_execution_identity(
            community_id=68859909,
            operation="milovi-issue-323-finalize-internal-promotion",
        )


def test_issue323_lock_records_exact_execution_identity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    approved_sha = "c" * 40
    _exact_issue323_git(monkeypatch, tmp_path, approved_sha)
    requested = tmp_path / "locks" / "issue-323-finalizer.lock"
    canonical = _canonical(tmp_path, 68859909)

    with local_vk_write_lock(
        requested,
        account="legendary-poet",
        community_id=68859909,
        operation="milovi-issue-323-finalize-internal-promotion",
    ):
        payload = json.loads(canonical.read_text(encoding="utf-8"))
        assert payload["execution_identity"] == {
            "approved_main_sha": approved_sha,
            "head_sha": approved_sha,
            "origin_main_sha": approved_sha,
            "branch": "main",
            "repo_root": str(tmp_path.resolve()),
            "worktree": "clean",
        }


def test_nested_lock_is_rejected_and_owner_lock_survives(tmp_path: Path) -> None:
    requested_path = tmp_path / "locks" / "outer-operation.lock"
    lock_path = _canonical(tmp_path, 7)

    with local_vk_write_lock(requested_path, account="legendary-poet", community_id=7, operation="outer"):
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        assert payload["pid"] == os.getpid()
        assert payload["nonce"]
        with pytest.raises(VkWriteError, match="Another local VK write process"):
            with local_vk_write_lock(
                tmp_path / "locks" / "different-operation.lock",
                account="legendary-poet",
                community_id=7,
                operation="inner",
            ):
                pass
        assert lock_path.exists()
        assert not requested_path.exists()

    assert not lock_path.exists()


def test_different_operation_names_cannot_bypass_same_community_mutex(tmp_path: Path) -> None:
    first = tmp_path / "locks" / "issue-323-live-resume.lock"
    second = tmp_path / "locks" / "issue-323-finalizer.lock"

    with local_vk_write_lock(first, account="shared", community_id=68859909, operation="resume"):
        with pytest.raises(VkWriteError, match="Another local VK write process"):
            with local_vk_write_lock(second, account="shared", community_id=68859909, operation="finalizer"):
                pass


def test_different_communities_use_independent_mutexes(tmp_path: Path) -> None:
    with local_vk_write_lock(
        tmp_path / "locks" / "same-name.lock",
        account="shared",
        community_id=7,
        operation="first",
    ):
        with local_vk_write_lock(
            tmp_path / "locks" / "same-name.lock",
            account="shared",
            community_id=8,
            operation="second",
        ):
            assert _canonical(tmp_path, 7).exists()
            assert _canonical(tmp_path, 8).exists()


def test_fresh_incomplete_lock_is_not_deleted(tmp_path: Path) -> None:
    lock_path = tmp_path / "vk.lock"
    lock_path.write_text("", encoding="utf-8")

    assert _stale(lock_path, invalid_grace_seconds=30.0) is False


def test_old_incomplete_lock_is_stale(tmp_path: Path) -> None:
    lock_path = tmp_path / "vk.lock"
    lock_path.write_text("", encoding="utf-8")
    old = time.time() - 120
    os.utime(lock_path, (old, old))

    assert _stale(lock_path, invalid_grace_seconds=30.0) is True


def test_release_owned_lock_does_not_remove_replacement_lock(tmp_path: Path) -> None:
    lock_path = _canonical(tmp_path, 7)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(
        json.dumps({"pid": os.getpid(), "nonce": "replacement", "hostname": "replacement-host"}),
        encoding="utf-8",
    )

    _release_owned_lock(lock_path, "original-owner")

    assert lock_path.exists()
    assert json.loads(lock_path.read_text(encoding="utf-8"))["nonce"] == "replacement"


def test_context_manager_releases_owned_lock_normally(tmp_path: Path) -> None:
    requested_path = tmp_path / "locks" / "owner-operation.lock"
    lock_path = _canonical(tmp_path, 7)

    with local_vk_write_lock(requested_path, account="legendary-poet", community_id=7, operation="owner"):
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        assert payload["nonce"]

    assert not lock_path.exists()


def test_vk_lock_edge_cases_and_issue323_git_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import ctypes
    import subprocess
    import video_channel_manager.platforms.vk.lock as lock_mod
    from video_channel_manager.platforms.vk.lock import community_vk_write_lock_path

    assert _windows_pid_is_running(0) is False
    assert lock_mod._pid_is_running(0) is False

    # kernel32=None branch with missing WinDLL returns True (fail-closed)
    monkeypatch.setattr(ctypes, "WinDLL", None, raising=False)
    assert _windows_pid_is_running(42) is True

    # Posix _pid_is_running branches
    monkeypatch.setattr(lock_mod.os, "name", "posix")
    monkeypatch.setattr(lock_mod.os, "kill", lambda _pid, _sig: (_ for _ in ()).throw(PermissionError("denied")))
    assert lock_mod._pid_is_running(42) is True
    monkeypatch.setattr(lock_mod.os, "kill", lambda _pid, _sig: (_ for _ in ()).throw(OSError("bad")))
    assert lock_mod._pid_is_running(42) is False

    # _lock_age_seconds missing path & _stale non-int / bad-str pid + foreign hostname
    assert lock_mod._lock_age_seconds(tmp_path / "missing.lock") == 0.0
    foreign = tmp_path / "foreign.lock"
    foreign.write_text(json.dumps({"hostname": "other-host-xyz", "pid": 1}), encoding="utf-8")
    assert _stale(foreign) is False

    bad_pid = tmp_path / "bad-pid.lock"
    bad_pid.write_text(json.dumps({"pid": []}), encoding="utf-8")
    assert _stale(bad_pid, invalid_grace_seconds=0.0) is True
    bad_pid.write_text(json.dumps({"pid": "not-an-int"}), encoding="utf-8")
    assert _stale(bad_pid, invalid_grace_seconds=0.0) is True

    # community_vk_write_lock_path & local_vk_write_lock validation guards
    with pytest.raises(ValueError, match="community_id must be positive"):
        community_vk_write_lock_path(tmp_path, community_id=0)
    with pytest.raises(ValueError, match="community_id must be positive"):
        lock_mod._canonicalize_requested_lock_path(tmp_path / "a.lock", community_id=-1)
    with pytest.raises(ValueError, match="community_id must be positive"):
        with local_vk_write_lock(tmp_path / "a.lock", account="acc", community_id=0, operation="op"):
            pass
    with pytest.raises(ValueError, match="account and operation cannot be blank"):
        with local_vk_write_lock(tmp_path / "a.lock", account="  ", community_id=7, operation="op"):
            pass

    # _git_output OSError & nonzero exit
    monkeypatch.setattr(
        lock_mod.subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(OSError("no git")),
    )
    with pytest.raises(VkWriteError, match="git unavailable"):
        lock_mod._git_output(("status",), cwd=tmp_path)

    monkeypatch.setattr(
        lock_mod.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["git"], 128, stdout="", stderr="fatal: bad repo"),
    )
    with pytest.raises(VkWriteError, match="fatal: bad repo"):
        lock_mod._git_output(("status",), cwd=tmp_path)

    # _require_issue323_execution_identity mismatch & clean match
    sha = "a" * 40
    monkeypatch.setenv("VCM_ISSUE323_APPROVED_MAIN_SHA", sha)
    outputs = iter([str(tmp_path), "feature-branch", "b" * 40, "c" * 40, " M dirty.py"])
    monkeypatch.setattr(lock_mod, "_git_output", lambda *_a, **_kw: next(outputs))
    with pytest.raises(VkWriteError, match="execution identity mismatch"):
        lock_mod._require_issue323_execution_identity(
            community_id=68859909,
            operation="milovi-issue-323-live-resume",
        )

    clean_outputs = iter([str(tmp_path), "main", sha, sha, ""])
    monkeypatch.setattr(lock_mod, "_git_output", lambda *_a, **_kw: next(clean_outputs))
    identity = lock_mod._require_issue323_execution_identity(
        community_id=68859909,
        operation="milovi-issue-323-live-resume",
    )
    assert identity is not None and identity["worktree"] == "clean"


def test_vk_lock_git_output_enforces_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import video_channel_manager.platforms.vk.lock as lock_mod

    def _timeout(*_a: object, **kw: object) -> object:
        assert kw.get("timeout") == 30
        raise subprocess.TimeoutExpired(["git", "status"], 30)

    monkeypatch.setattr(lock_mod.subprocess, "run", _timeout)
    with pytest.raises(VkWriteError, match="git unavailable"):
        lock_mod._git_output(("status",), cwd=tmp_path)
