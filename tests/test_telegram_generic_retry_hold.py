"""A no-effect receipt is not authority to retry or skip an attempted card."""

import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from test_telegram_multichannel_cli import PROFILE_PATH, _prepared_runtime, save_release
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome, apply_provider_outcome
from video_channel_manager.telegram_multichannel_state import (
    GenericPublicationLedger,
    load_ledger,
    prepare_next,
    save_ledger,
    skip_expired_pending,
    strict_next_item,
)
from video_channel_manager.telegram_publication_freshness import (
    next_publication_freshness,
    skip_expired_pending_by_freshness,
)
from video_channel_manager.telegram_transport import TelegramApiError

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("effect", ["confirmed_absent", "not_dispatched"])
@pytest.mark.parametrize("legacy", [False, True])
def test_no_repeat_or_expiry_bypass_after_reload(tmp_path, monkeypatch, effect, legacy):
    profile, release, ledger, e = _prepared_runtime()
    monkeypatch.setenv(profile.bot_token_env, "fixture")
    monkeypatch.delenv("MAX_PUBLICATION_LAG_MINUTES", raising=False)

    def reject(*args, **kwargs):
        raise TelegramApiError("fixture", provider_effect=effect, retryable=True, retry_after_seconds=75)

    monkeypatch.setattr(cli, "send_message_once", reject)
    raw = cli._send_exact_payload(profile, release, ledger, e).model_dump(mode="json")
    assert raw["retry_after_seconds"] == 75
    observed = e.prepared_at_utc + timedelta(seconds=1)
    raw["retry_observed_at_utc"] = observed.isoformat()
    if legacy:
        del raw["retry_after_seconds"], raw["retry_observed_at_utc"]
    outcome = GenericProviderOutcome.model_validate(raw)
    assert GenericProviderOutcome.model_validate_json(outcome.model_dump_json()) == outcome
    apply_provider_outcome(ledger, e, outcome)
    path = tmp_path / "ledger"
    save_ledger(path, ledger)
    ledger = load_ledger(path, release)
    before = ledger.model_dump_json()
    evidence = ledger.entries[e.publication_id].retry_evidence
    if legacy:
        assert evidence is None and "retry_evidence" not in before
    else:
        assert evidence.intent_id == e.intent_id and evidence.retry_after_seconds == 75
        assert evidence.observed_at_utc == observed and evidence.workflow_run_id == e.workflow_run_id
        invalid = ledger.model_dump(mode="json")
        invalid["entries"][e.publication_id]["retry_evidence"]["release_digest"] = "sha256:" + "0" * 64
        with pytest.raises(ValueError, match="retry evidence"):
            GenericPublicationLedger.model_validate(invalid)
    assert strict_next_item(release, ledger)[0] is None
    for seconds, run in [(0, e.workflow_run_id), (76, "888")]:
        now = e.prepared_at_utc + timedelta(seconds=seconds)
        prepared = prepare_next(
            profile,
            release,
            ledger,
            run_id=run,
            run_attempt="1",
            github_sha=e.github_sha,
            github_workflow_sha=e.github_workflow_sha,
            mode="manual",
            target=e.target.model_copy(update={"checked_at_utc": now}),
            expected_publication_id=e.publication_id,
            now=now,
        )
        assert prepared.envelope is None and "reconciliation" in prepared.reason
    expired = observed + timedelta(days=3)
    for skip in (skip_expired_pending, skip_expired_pending_by_freshness):
        assert skip(release, ledger, now=expired) == ()
    decision = next_publication_freshness(
        release,
        ledger,
        now=expired,
        expected_publication_id=release.items[1].publication_id,
        recover_stale_predecessors=True,
    )
    assert decision.reconciliation_required and decision.publication_id == e.publication_id
    assert ledger.model_dump_json() == before


def test_no_partial_transition_on_invalid_observation():
    _, _, ledger, e = _prepared_runtime()
    before = ledger.model_dump_json()
    outcome = cli._failure_outcome(
        e, effect="confirmed_absent", retryable=True, error="fixture", retry_after_seconds=75
    )
    for patch in (
        {"retry_after_seconds": True},
        {"retry_after_seconds": -1},
        {"retry_observed_at_utc": None},
        {"retry_observed_at_utc": 123},
        {"retryable": False},
    ):
        with pytest.raises(ValidationError):
            GenericProviderOutcome.model_validate({**outcome.model_dump(), **patch})
    with pytest.raises(ValueError, match="precede"):
        apply_provider_outcome(
            ledger, e, outcome.model_copy(update={"retry_observed_at_utc": e.prepared_at_utc - timedelta(seconds=1)})
        )
    with pytest.raises(ValueError, match="persisted intent"):
        apply_provider_outcome(ledger, e.model_copy(update={"workflow_run_id": "222"}), outcome)
    assert ledger.model_dump_json() == before


@pytest.mark.parametrize("state", ["failed", "dispatching", "unknown", "retry", "complete"])
def test_svodka_shell_distinguishes_hold_from_noop(tmp_path, state):
    """Run only the two real gate bodies, without credentials or target proof."""
    _, release, ledger, e = _prepared_runtime()
    entry = ledger.entries[e.publication_id]
    if state == "complete":
        ledger = cli.initialize_ledger(release)
        for row in ledger.entries.values():
            row.state = "skipped"
    elif state in ("failed", "retry"):
        apply_provider_outcome(
            ledger, e, cli._failure_outcome(e, effect="confirmed_absent", retryable=state == "retry", error="fixture")
        )
    else:
        entry.state = state
    save_release(tmp_path / "release", release)
    path = tmp_path / "ledger"
    save_ledger(path, ledger)
    before = path.read_bytes()
    workflow = yaml.safe_load((ROOT / ".github/workflows/svodka-scheduled-publisher.yml").read_text(encoding="utf-8"))
    steps = {
        step["id"]: step["run"]
        for job in workflow["jobs"].values()
        for step in job["steps"]
        if step.get("id") in ("freshness", "prepare")
    }
    assert set(steps) == {"freshness", "prepare"}
    for name, body in steps.items():
        if state == "complete" and name == "prepare":
            continue
        env = dict(
            PATH=os.pathsep.join([str(Path(sys.executable).parent), "/usr/bin", "/bin"]),
            PYTHONPATH=str(ROOT / "src"),
            GITHUB_OUTPUT="output",
            PROFILE_PATH=str(PROFILE_PATH),
            RELEASE_PATH="release",
            LEDGER_PATH="ledger",
            MAX_PUBLICATION_LAG_MINUTES="120",
            TARGET_PROOF_PATH="absent",
            GITHUB_RUN_ID="4567",
            GITHUB_RUN_ATTEMPT="1",
            GITHUB_SHA="b" * 40,
            ENVELOPE_PATH="never",
        )
        cmd = body.replace("${{ github.workflow_sha }}", "a" * 40)
        result = subprocess.run(
            ["bash", "-e", "-o", "pipefail", "-c", cmd],
            check=False,
            env=env,
            cwd=tmp_path,
            text=True,
            capture_output=True,
            timeout=20,
        )
        assert result.returncode == (0 if state == "complete" else 5), result.stderr
        assert not (tmp_path / "never").exists() and path.read_bytes() == before
        if state == "complete":
            assert (tmp_path / "output").read_text().strip() == "fresh=false"
        else:
            assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("field,value", [("workflow_run_id", "777"), ("last_error", "prior attempt"), ("bot_id", 10)])
def test_impossible_does_not_override_attempt_evidence(field, value):
    _, release, _, e = _prepared_runtime()
    ledger = cli.initialize_ledger(release)
    setattr(ledger.entries[e.publication_id], field, value)
    assert strict_next_item(release, ledger)[0] is None
