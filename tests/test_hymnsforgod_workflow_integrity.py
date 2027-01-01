"""Executable regression tests for HymnsForGod workflow admission and pre-send safety."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC
from pathlib import Path

import pytest
import yaml

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_state import (
    initialize_ledger,
    load_ledger,
    prepare_next,
    save_ledger,
)
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/hymnsforgod-scheduled-poster.yml"


def _load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))


def _step(job_name: str, step_name: str) -> dict:
    workflow = _load_workflow()
    for step in workflow["jobs"][job_name]["steps"]:
        if step.get("name") == step_name:
            return step
    raise AssertionError(f"step not found: {job_name}: {step_name}")


def _write_exe(path: Path, body: str) -> None:
    path.write_text(body, encoding="utf-8")
    path.chmod(0o755)


def test_scheduled_admission_compares_in_state_release_not_ledger(tmp_path: Path) -> None:
    """scheduled-admission must compare RELEASE_PATH against release.json, never ledger.json."""
    workflow = _load_workflow()
    job = workflow["jobs"]["scheduled-admission"]
    env_cfg = job["env"]
    script = _step("scheduled-admission", "Decide whether scheduled work needs the serialized writer")["run"]

    release_src = ROOT / env_cfg["RELEASE_PATH"]
    release = load_release(release_src)
    ledger = initialize_ledger(release)

    state_rel_dir = env_cfg["RELEASE_RELATIVE_DIR"]
    state_dir = tmp_path / ".state/lordchrist"
    state_cycle = state_dir / state_rel_dir
    state_cycle.mkdir(parents=True)
    in_state_release = state_cycle / "release.json"
    in_state_release.write_bytes(release_src.read_bytes())
    in_state_ledger = state_dir / env_cfg["LEDGER_RELATIVE_PATH"]
    save_ledger(in_state_ledger, ledger)

    # Confirm the fixture exercises the real bug condition: ledger bytes != release bytes.
    assert in_state_ledger.read_bytes() != release_src.read_bytes()

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    sha = "a" * 40
    _write_exe(bin_dir / "gh", f"#!/usr/bin/env bash\necho '{sha}'\n")
    _write_exe(
        bin_dir / "python",
        f"""#!{sys.executable}
import json, os, sys
if len(sys.argv) >= 3 and sys.argv[1] == "-m" and sys.argv[2] == "video_channel_manager.telegram_publication_freshness":
    print(os.environ.get("TEST_ADMISSION") or json.dumps({{"requires_writer": True, "reconciliation_required": False, "eligible": True, "publication_id": {release.items[0].publication_id!r}}}))
    raise SystemExit(0)
os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])
""",
    )

    out_file = tmp_path / "github_output.txt"
    out_file.touch()
    run_env = {
        **os.environ,
        **{k: str(v) for k, v in env_cfg.items()},
        "PYTHONPATH": str(ROOT / "src"),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
        "GITHUB_SHA": sha,
        "GH_TOKEN": "stub-token",
        "GITHUB_OUTPUT": str(out_file),
        "PROFILE_PATH": str(ROOT / env_cfg["PROFILE_PATH"]),
        "BINDING_PATH": str(ROOT / env_cfg["BINDING_PATH"]),
        "RELEASE_PATH": str(release_src),
        "STATE_DIR": str(state_dir),
        "LEDGER_PATH": str(in_state_ledger),
    }

    ok = subprocess.run(
        ["bash", "-e", "-c", script], cwd=ROOT, env=run_env, text=True, capture_output=True, check=False
    )
    assert ok.returncode == 0, ok.stderr + ok.stdout
    assert "requires_writer=true" in out_file.read_text(encoding="utf-8")

    for action, error in [
        ({"requires_writer": True, "reconciliation_required": True}, "requires receipt reconciliation"),
        (
            {"requires_writer": True, "reconciliation_required": False, "reason": "publication_too_stale"},
            "slot expired",
        ),
        ({"requires_writer": "true"}, "invalid scheduled admission"),
    ]:
        out_file.write_text("", encoding="utf-8")
        blocked = subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=ROOT,
            env={**run_env, "TEST_ADMISSION": json.dumps(action)},
            text=True,
            capture_output=True,
            check=False,
        )
        assert blocked.returncode != 0 and error in blocked.stderr
        assert "requires_writer=true" not in out_file.read_text(encoding="utf-8")

    # Negative control: mutated in-state release copy must return requires_writer=false.
    in_state_release.write_text("{}\n", encoding="utf-8")
    out_file.write_text("", encoding="utf-8")
    mismatch = subprocess.run(
        ["bash", "-e", "-c", script], cwd=ROOT, env=run_env, text=True, capture_output=True, check=False
    )
    assert mismatch.returncode == 0, mismatch.stderr
    assert "requires_writer=false" in out_file.read_text(encoding="utf-8")


@pytest.mark.parametrize("job_name", ["scheduled-publish", "manual-control"])
def test_hymnsforgod_reprove_failure_contract_is_wired(job_name: str) -> None:
    persist = _step(job_name, "Persist and verify durable intent before provider mutation")
    reprove = _step(job_name, "Re-prove exact main and persisted intent")
    resolve = _step(job_name, "Resolve blocked pre-send intent as confirmed absent")
    send = _step(job_name, "Send exactly one hymn study")

    assert persist.get("id") == "persist_intent"
    assert 'echo "persisted=true" >> "$GITHUB_OUTPUT"' in persist["run"]
    assert reprove.get("id") == "reprove"
    assert reprove.get("continue-on-error") is True
    assert "steps.persist_intent.outputs.persisted == 'true'" in str(reprove.get("if"))
    assert "steps.persist_intent.outputs.persisted == 'true'" in str(resolve.get("if"))
    assert "steps.reprove.outcome != 'success'" in str(resolve.get("if"))
    assert "steps.persist_intent.outputs.persisted == 'true'" in str(send.get("if"))
    assert "steps.reprove.outcome == 'success'" in str(send.get("if"))
    if job_name == "manual-control":
        assert "inputs.operation == 'publish'" in str(persist.get("if"))
        assert "inputs.operation == 'publish'" in str(reprove.get("if"))
        assert "inputs.operation == 'publish'" in str(resolve.get("if"))
        assert "inputs.operation == 'publish'" in str(send.get("if"))


def _setup_intent_state(
    tmp_path: Path, job_name: str, *, extra_evidence: dict[str, str] | None = None
) -> tuple[dict, object, object, object, Path, Path, Path, Path, Path, str, str, dict[str, str]]:
    workflow = _load_workflow()
    env_cfg = workflow["jobs"][job_name]["env"]
    profile = load_channel_profile(ROOT / env_cfg["PROFILE_PATH"])
    release_src = ROOT / env_cfg["RELEASE_PATH"]
    release = load_release(release_src)
    item = release.items[0]
    ledger = initialize_ledger(release)

    now = item.scheduled_at.astimezone(UTC)
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=release.bot_id,
        bot_username=release.bot_username or "preaching_mp3_bot",
        chat_id=release.chat_id,
        chat_username=profile.channel_username.lstrip("@"),
        chat_title="HymnsForGod",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )
    prepared = prepare_next(
        profile,
        release,
        ledger,
        run_id="999",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=target,
        expected_publication_id=item.publication_id,
        now=now,
    )
    assert prepared.envelope is not None, prepared.reason
    envelope = prepared.envelope

    bare_origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "--bare", str(bare_origin)], check=True, capture_output=True)

    state_branch = env_cfg["STATE_BRANCH"]
    state_dir = tmp_path / ".state/lordchrist"
    subprocess.run(["git", "clone", str(bare_origin), str(state_dir)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_dir), "checkout", "-b", state_branch], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_dir), "config", "user.name", "test"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(state_dir), "config", "user.email", "test@example.com"], check=True, capture_output=True
    )

    state_rel_dir = env_cfg["RELEASE_RELATIVE_DIR"]
    evidence_rel_dir = f"{state_rel_dir}/dispatches/999-1"
    (state_dir / evidence_rel_dir).mkdir(parents=True)
    (state_dir / state_rel_dir / "release.json").write_bytes(release_src.read_bytes())
    ledger_path = state_dir / state_rel_dir / "ledger.json"
    save_ledger(ledger_path, ledger)
    (state_dir / evidence_rel_dir / "dispatch.json").write_text(
        envelope.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    for rel_name, body in (extra_evidence or {}).items():
        (state_dir / evidence_rel_dir / rel_name).write_text(body, encoding="utf-8")
    subprocess.run(["git", "-C", str(state_dir), "add", "--all"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_dir), "commit", "-m", "intent"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(state_dir), "push", "-u", "origin", f"HEAD:refs/heads/{state_branch}"],
        check=True,
        capture_output=True,
    )
    intent_sha = subprocess.run(
        ["git", "-C", str(state_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    runtime_dir = tmp_path / "work/.runtime"
    runtime_dir.mkdir(parents=True)
    envelope_path = runtime_dir / "hymns-dispatch.json"
    envelope_path.write_text(envelope.model_dump_json(indent=2) + "\n", encoding="utf-8")
    outcome_path = runtime_dir / "hymns-outcome.json"

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _write_exe(
        bin_dir / "python",
        f"""#!{sys.executable}
import os, sys
if "resolve-pre-send-absent" in sys.argv:
    import video_channel_manager.telegram_multichannel_cli as cli
    cli._require_state_origin = lambda _root: None
    sys.argv = sys.argv[2:] if sys.argv[1:3] == ["-m", "video_channel_manager.telegram_multichannel_cli"] else sys.argv
    raise SystemExit(cli.main())
os.execv({sys.executable!r}, [{sys.executable!r}, *sys.argv[1:]])
""",
    )

    run_env = {
        **os.environ,
        "PYTHONPATH": str(ROOT / "src"),
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_TOKEN": "stub-token",
        "GITHUB_RUN_ID": "999",
        "GITHUB_RUN_ATTEMPT": "1",
        "STATE_BRANCH": state_branch,
        "STATE_DIR": str(state_dir),
        "PROFILE_PATH": str(ROOT / env_cfg["PROFILE_PATH"]),
        "RELEASE_RELATIVE_DIR": state_rel_dir,
        "RELEASE_PATH": str(release_src),
        "LEDGER_PATH": str(ledger_path),
        "ENVELOPE_PATH": str(envelope_path),
        "OUTCOME_PATH": str(outcome_path),
        "INTENT_SHA": intent_sha,
        "EVIDENCE_DIR": evidence_rel_dir,
    }
    return (
        env_cfg,
        profile,
        release,
        item,
        bare_origin,
        state_dir,
        ledger_path,
        runtime_dir.parent,
        outcome_path,
        intent_sha,
        evidence_rel_dir,
        run_env,
    )


@pytest.mark.parametrize("job_name", ["scheduled-publish", "manual-control"])
def test_hymnsforgod_blocked_reprove_resolves_intent_as_confirmed_absent(tmp_path: Path, job_name: str) -> None:
    """When Re-prove fails before send, the persisted intent must be resolved as confirmed_absent and allow a later clean run."""
    script = _step(job_name, "Resolve blocked pre-send intent as confirmed absent")["run"]
    (
        _env_cfg,
        profile,
        release,
        item,
        _bare_origin,
        state_dir,
        ledger_path,
        work_dir,
        _outcome_path,
        intent_sha,
        evidence_rel_dir,
        run_env,
    ) = _setup_intent_state(tmp_path, job_name)

    now = item.scheduled_at.astimezone(UTC)
    target = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=release.bot_id,
        bot_username=release.bot_username or "preaching_mp3_bot",
        chat_id=release.chat_id,
        chat_username=profile.channel_username.lstrip("@"),
        chat_title="HymnsForGod",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now,
    )

    # While the intent is still unresolved, neither a rerun nor a new run can prepare again.
    unresolved_ledger = load_ledger(ledger_path, release)
    blocked_next = prepare_next(
        profile,
        release,
        unresolved_ledger,
        run_id="1000",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=target,
        expected_publication_id=item.publication_id,
        now=now,
    )
    assert blocked_next.envelope is None
    assert "state dispatching" in blocked_next.reason

    res = subprocess.run(
        ["bash", "-e", "-c", script], cwd=work_dir, env=run_env, text=True, capture_output=True, check=False
    )
    assert res.returncode == 3, res.stderr + res.stdout
    resolved_sha = subprocess.run(
        ["git", "-C", str(state_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert resolved_sha != intent_sha
    updated = load_ledger(ledger_path, release)
    entry = updated.entries[item.publication_id]
    assert entry.state == "pending"
    assert entry.provider_effect == "confirmed_absent"
    persisted_outcome = json.loads((state_dir / evidence_rel_dir / "outcome.json").read_text(encoding="utf-8"))
    assert persisted_outcome["provider_effect"] == "confirmed_absent"
    assert persisted_outcome["retryable"] is True

    # Scheduled workflow re-runs (attempt > 1) are always rejected, and strict queue preserves no-replay blocker after confirmed_absent.
    rerun_rejected = prepare_next(
        profile,
        release,
        updated,
        run_id="999",
        run_attempt="2",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
        mode="scheduled",
        target=target,
        now=now,
    )
    assert rerun_rejected.envelope is None
    assert "re-runs are forbidden" in rerun_rejected.reason

    no_silent_replay = prepare_next(
        profile,
        release,
        updated,
        run_id="1000",
        run_attempt="1",
        github_sha="b" * 40,
        github_workflow_sha="b" * 40,
        mode="manual",
        target=target,
        expected_publication_id=item.publication_id,
        now=now,
    )
    assert no_silent_replay.envelope is None
    assert "prior attempt requires reconciliation" in no_silent_replay.reason


def test_hymnsforgod_confirmed_absent_refuses_concurrent_remote_mutation(tmp_path: Path) -> None:
    """Concurrent protected-state advances after INTENT_SHA must block confirmed_absent resolution."""
    script = _step("scheduled-publish", "Resolve blocked pre-send intent as confirmed absent")["run"]
    (
        env_cfg,
        _profile,
        release,
        item,
        bare_origin,
        _state_dir,
        ledger_path,
        work_dir,
        _outcome_path,
        intent_sha,
        _evidence_rel_dir,
        run_env,
    ) = _setup_intent_state(tmp_path, "scheduled-publish")

    competitor = tmp_path / "competitor"
    state_branch = env_cfg["STATE_BRANCH"]
    subprocess.run(
        ["git", "clone", "-b", state_branch, str(bare_origin), str(competitor)], check=True, capture_output=True
    )
    subprocess.run(["git", "-C", str(competitor), "config", "user.name", "other"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(competitor), "config", "user.email", "other@example.com"], check=True, capture_output=True
    )
    (competitor / "concurrent.txt").write_text("concurrent update\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(competitor), "add", "concurrent.txt"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(competitor), "commit", "-m", "concurrent"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(competitor), "push", "origin", f"HEAD:refs/heads/{state_branch}"],
        check=True,
        capture_output=True,
    )
    remote_head = subprocess.run(
        ["git", "-C", str(competitor), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert remote_head != intent_sha

    res = subprocess.run(
        ["bash", "-e", "-c", script], cwd=work_dir, env=run_env, text=True, capture_output=True, check=False
    )
    assert res.returncode == 4
    assert "remote changed" in res.stderr
    assert load_ledger(ledger_path, release).entries[item.publication_id].state == "dispatching"
    remote_after = subprocess.run(
        ["git", "--git-dir", str(bare_origin), "rev-parse", f"refs/heads/{state_branch}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert remote_after == remote_head


@pytest.mark.parametrize(
    ("extra_committed", "untracked_rel", "expected_msg"),
    [
        ({}, "claim.json", "already exists"),
        ({}, "claim.meta.json", "already exists"),
        ({}, "outcome.json", "already exists"),
        ({}, "stray.tmp", "dirty protected state checkout"),
        ({"partial.tmp": "{}"}, None, "unexpected evidence files"),
    ],
)
def test_hymnsforgod_confirmed_absent_refuses_partial_evidence(
    tmp_path: Path,
    extra_committed: dict[str, str],
    untracked_rel: str | None,
    expected_msg: str,
) -> None:
    """Partial claim/lease/outcome/untracked files must block confirmed_absent resolution without mutating HEAD."""
    script = _step("scheduled-publish", "Resolve blocked pre-send intent as confirmed absent")["run"]
    (
        _env_cfg,
        _profile,
        _release,
        _item,
        _bare_origin,
        state_dir,
        _ledger_path,
        work_dir,
        _outcome_path,
        intent_sha,
        evidence_rel_dir,
        run_env,
    ) = _setup_intent_state(tmp_path, "scheduled-publish", extra_evidence=extra_committed)

    if untracked_rel is not None:
        (state_dir / evidence_rel_dir / untracked_rel).write_text("{}", encoding="utf-8")

    res = subprocess.run(
        ["bash", "-e", "-c", script], cwd=work_dir, env=run_env, text=True, capture_output=True, check=False
    )
    assert res.returncode != 0
    assert expected_msg in res.stderr
    head_after = subprocess.run(
        ["git", "-C", str(state_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert head_after == intent_sha
