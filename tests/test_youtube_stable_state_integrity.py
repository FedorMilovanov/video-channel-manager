from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from video_channel_manager.youtube_stable_state import (
    _journal_temp_prefix,
    read_json,
    stable_key_mutation_lock,
    write_json_atomic,
)
from video_channel_manager.youtube_release_plan import load_json_object
from video_channel_manager.youtube_upload_plan import UploadPlanError


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    source = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
    return env


def test_stable_key_lock_preserves_replacement_lock(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    lock_path = journal.with_suffix(journal.suffix + ".lock")

    replaced = False
    with stable_key_mutation_lock(journal):
        try:
            lock_path.unlink()
        except PermissionError:
            # Windows keeps the lock file open while its OS guard is held.
            assert lock_path.exists()
        else:
            replaced = True
            lock_path.write_text("replacement-owner\n", encoding="utf-8")

    if replaced:
        assert lock_path.read_text(encoding="utf-8") == "replacement-owner\n"
    else:
        assert not lock_path.exists()


def test_stable_key_lock_recovers_after_owner_process_crashes(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from video_channel_manager.youtube_stable_state import stable_key_mutation_lock
        with stable_key_mutation_lock(Path(sys.argv[1])):
            os._exit(37)
        """
    )
    child = subprocess.run(
        [sys.executable, "-c", script, str(journal)],
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert child.returncode == 37, child.stderr

    with stable_key_mutation_lock(journal):
        assert journal.with_suffix(journal.suffix + ".lock").exists()


def test_stable_key_lock_excludes_a_second_process(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    script = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from video_channel_manager.youtube_stable_state import stable_key_mutation_lock
        from video_channel_manager.youtube_upload_plan import UploadPlanError
        try:
            with stable_key_mutation_lock(Path(sys.argv[1])):
                raise SystemExit(41)
        except UploadPlanError:
            raise SystemExit(0)
        """
    )
    with stable_key_mutation_lock(journal):
        child = subprocess.run(
            [sys.executable, "-c", script, str(journal)],
            env=_child_env(),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    assert child.returncode == 0, child.stderr


def test_stable_key_lock_excludes_a_second_thread(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"

    def attempt() -> str:
        try:
            with stable_key_mutation_lock(journal):
                return "acquired"
        except UploadPlanError:
            return "rejected"

    with stable_key_mutation_lock(journal):
        with ThreadPoolExecutor(max_workers=1) as pool:
            assert pool.submit(attempt).result(timeout=10) == "rejected"


def test_stable_key_lock_never_reclaims_legacy_text_lock(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    lock_path = journal.with_suffix(journal.suffix + ".lock")
    lock_path.write_text("stable YouTube identity mutation in progress\n", encoding="utf-8")
    old = time.time() - 120
    os.utime(lock_path, (old, old))

    with pytest.raises(UploadPlanError, match="legacy or incomplete metadata"):
        with stable_key_mutation_lock(journal):
            pytest.fail("legacy lock must not be reclaimed automatically")

    assert lock_path.read_text(encoding="utf-8") == "stable YouTube identity mutation in progress\n"


def test_stable_key_lock_never_reclaims_remote_host_lock(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    lock_path = journal.with_suffix(journal.suffix + ".lock")
    payload = {
        "pid": 99999999,
        "hostname": "another-host.invalid",
        "nonce": "remote-owner",
        "account": "youtube-stable-state",
        "channel_id": journal.stem,
        "started_at": "2026-12-24T00:00:00+00:00",
    }
    lock_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(UploadPlanError, match="already locked"):
        with stable_key_mutation_lock(journal):
            pytest.fail("remote host lock must remain blocking")

    assert json.loads(lock_path.read_text(encoding="utf-8")) == payload


def test_stable_key_lock_preserves_body_exception_type(tmp_path: Path) -> None:
    from video_channel_manager.platforms.youtube.writer import YouTubeWriteError

    journal = tmp_path / "stable.json"
    with pytest.raises(YouTubeWriteError, match="body failure"):
        with stable_key_mutation_lock(journal):
            raise YouTubeWriteError("body failure")

    assert not journal.with_suffix(journal.suffix + ".lock").exists()


def test_read_json_rejects_duplicate_keys(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    state.write_text('{"state":"planned","state":"verified"}\n', encoding="utf-8")

    with pytest.raises(UploadPlanError, match="duplicate JSON object key"):
        read_json(state)


def test_read_json_rejects_invalid_utf8(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    state.write_bytes(bytes((0xFF, 0xFE)))

    with pytest.raises(UploadPlanError, match="Cannot read JSON"):
        read_json(state)


def test_write_json_atomic_cleans_temporary_file_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "journal.json"
    target.write_text('{"old": true}\n', encoding="utf-8")

    def fail_replace(_self: Path, _target: Path) -> Path:
        raise OSError("simulated interrupted replace")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="simulated interrupted replace"):
        write_json_atomic(target, {"new": True})

    assert target.read_text(encoding="utf-8") == '{"old": true}\n'
    assert list(tmp_path.glob(f"{_journal_temp_prefix(target)}*.tmp")) == []


def test_write_json_atomic_replaces_valid_json_and_cleans_temp(tmp_path: Path) -> None:
    target = tmp_path / "journal.json"
    target.write_text('{"old": true}\n', encoding="utf-8")

    write_json_atomic(target, {"new": True})

    assert read_json(target) == {"new": True}
    assert list(tmp_path.glob(".journal.json.*.tmp")) == []


def test_atomic_journal_write_crash_preserves_old_state_and_recovers(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    journal.write_text('{"old": true}\n', encoding="utf-8")
    script = textwrap.dedent(
        """
        import os, sys
        from pathlib import Path
        from video_channel_manager.youtube_stable_state import stable_key_mutation_lock, write_json_atomic
        with stable_key_mutation_lock(Path(sys.argv[1])):
            os.fsync = lambda _fd: os._exit(38)
            write_json_atomic(Path(sys.argv[1]), {"new": True})
        """
    )
    child = subprocess.run(
        [sys.executable, "-c", script, str(journal)],
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert child.returncode == 38, child.stderr
    assert read_json(journal) == {"old": True}
    assert len(list(tmp_path.glob(f"{_journal_temp_prefix(journal)}*.tmp"))) == 1

    with stable_key_mutation_lock(journal):
        assert list(tmp_path.glob(".stable.json.*.tmp")) == []
        write_json_atomic(journal, {"recovered": True})

    assert read_json(journal) == {"recovered": True}


def test_release_plan_loader_rejects_duplicate_approval_keys(tmp_path: Path) -> None:
    approval = tmp_path / "approval.json"
    approval.write_text('{"approved_child_ids":["upload"],"approved_child_ids":[] }\n', encoding="utf-8")

    with pytest.raises(UploadPlanError, match="duplicate JSON object key"):
        load_json_object(approval)


def test_stable_key_lock_never_reclaims_incomplete_json_metadata(tmp_path: Path) -> None:
    journal = tmp_path / "stable.json"
    lock_path = journal.with_suffix(journal.suffix + ".lock")
    lock_path.write_text('{"pid": 123, "hostname":', encoding="utf-8")
    old = time.time() - 120
    os.utime(lock_path, (old, old))

    with pytest.raises(UploadPlanError, match="legacy or incomplete metadata"):
        with stable_key_mutation_lock(journal):
            pytest.fail("incomplete lock metadata must not be reclaimed automatically")

    assert lock_path.read_text(encoding="utf-8") == '{"pid": 123, "hostname":'


def test_read_json_rejects_truncated_state(tmp_path: Path) -> None:
    state = tmp_path / "state.json"
    state.write_text('{"state":', encoding="utf-8")

    with pytest.raises(UploadPlanError, match="Cannot read JSON"):
        read_json(state)


def test_journal_temp_cleanup_does_not_overlap_a_longer_journal_name(tmp_path: Path) -> None:
    first = tmp_path / "stable.json"
    second = tmp_path / "stable.json.backup"
    orphan_for_second = tmp_path / f"{_journal_temp_prefix(second)}orphan.tmp"
    orphan_for_second.write_text("other journal's abandoned temp", encoding="utf-8")

    with stable_key_mutation_lock(first):
        assert orphan_for_second.exists()

    assert orphan_for_second.read_text(encoding="utf-8") == "other journal's abandoned temp"



def test_stable_key_lock_tolerates_lock_release_during_metadata_precheck(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import video_channel_manager.youtube_stable_state as state

    journal = tmp_path / "stable.json"
    lock_path = journal.with_suffix(journal.suffix + ".lock")
    lock_path.write_text(
        json.dumps(
            {
                "pid": 99999999,
                "hostname": "former-owner.invalid",
                "nonce": "released-owner",
                "account": "youtube-stable-state",
                "channel_id": journal.stem,
                "started_at": "2026-12-24T00:00:00+00:00",
            }
        ),
        encoding="utf-8",
    )
    original_read_json = state.read_json

    def read_after_release(path: Path) -> dict:
        if path == lock_path:
            lock_path.unlink()
        return original_read_json(path)

    monkeypatch.setattr(state, "read_json", read_after_release)

    # Simulate the prior owner releasing between the preliminary exists() and
    # metadata read. The guarded acquisition must re-arbitrate, not fail on a
    # lock file that no longer exists.
    with state.stable_key_mutation_lock(journal):
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        assert payload["account"] == "youtube-stable-state"
        assert payload["channel_id"] == journal.stem
        assert payload["pid"] == os.getpid()
