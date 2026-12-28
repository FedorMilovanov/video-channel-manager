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
    print(json.dumps({{"requires_writer": True, "eligible": True, "publication_id": {release.items[0].publication_id!r}}}))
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
    reprove = _step(job_name, "Re-prove exact main and persisted intent")
    resolve = _step(job_name, "Resolve blocked pre-send intent as confirmed absent")
    send = _step(job_name, "Send exactly one hymn study")

    assert reprove.get("id") == "reprove"
    assert reprove.get("continue-on-error") is True
    assert "steps.reprove.outcome != 'success'" in str(resolve.get("if"))
    assert "steps.reprove.outcome == 'success'" in str(send.get("if"))
    if job_name == "manual-control":
        assert "inputs.operation == 'publish'" in str(resolve.get("if"))
        assert "inputs.operation == 'publish'" in str(send.get("if"))


@pytest.mark.parametrize("job_name", ["scheduled-publish", "manual-control"])
def test_hymnsforgod_blocked_reprove_resolves_intent_as_confirmed_absent(tmp_path: Path, job_name: str) -> None:
    """When Re-prove fails before send, the persisted intent must be resolved as confirmed_absent."""
    workflow = _load_workflow()
    env_cfg = workflow["jobs"][job_name]["env"]
    script = _step(job_name, "Resolve blocked pre-send intent as confirmed absent")["run"]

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
        "RELEASE_RELATIVE_DIR": state_rel_dir,
        "RELEASE_PATH": str(release_src),
        "LEDGER_PATH": str(ledger_path),
        "ENVELOPE_PATH": str(envelope_path),
        "OUTCOME_PATH": str(outcome_path),
        "INTENT_SHA": intent_sha,
        "EVIDENCE_DIR": evidence_rel_dir,
    }

    res = subprocess.run(
        ["bash", "-e", "-c", script], cwd=tmp_path / "work", env=run_env, text=True, capture_output=True, check=False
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

    # Negative control: an existing dispatch claim must block confirmed_absent resolution.
    (state_dir / evidence_rel_dir / "claim.json").write_text("{}", encoding="utf-8")
    blocked = subprocess.run(
        ["bash", "-e", "-c", script], cwd=tmp_path / "work", env=run_env, text=True, capture_output=True, check=False
    )
    assert blocked.returncode == 3
    assert "already exists" in blocked.stderr
    head_after = subprocess.run(
        ["git", "-C", str(state_dir), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    assert head_after == resolved_sha
