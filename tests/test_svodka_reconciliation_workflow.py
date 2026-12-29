from __future__ import annotations

from pathlib import Path

from video_channel_manager.telegram_channel_profile import load_channel_profile

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/svodka-reconcile-skipped-send.yml"
LEGACY_PUBLISHER = ROOT / ".github/workflows/svodka-scheduled-publisher.yml"
PROFILE = ROOT / "content/telegram/channels/svodka.json"


def test_reconciliation_is_manual_main_only_and_provider_free() -> None:
    profile = load_channel_profile(PROFILE)
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in workflow
    assert "schedule:" not in workflow
    assert "if: github.ref == 'refs/heads/main'" in workflow
    assert f"group: {profile.concurrency_group}" in workflow
    assert "cancel-in-progress: false" in workflow
    assert "actions: read" in workflow
    assert "contents: write" in workflow
    assert "secrets." not in workflow
    assert "sendMessage" not in workflow
    assert "sendPoll" not in workflow
    assert "send-once" not in workflow


def test_legacy_publisher_source_contract_is_manual_recovery_only() -> None:
    publisher = LEGACY_PUBLISHER.read_text(encoding="utf-8")

    assert "workflow_dispatch:" in publisher
    assert "schedule:" not in publisher
    assert "github.event_name == 'workflow_dispatch'" in publisher
    assert "SVODKA-LEGACY-RECOVERY:@deep_info_life" in publisher
    assert "Persist scheduled intent before Telegram mutation" in publisher
    assert "Send exactly one scheduled payload" in publisher


def test_reconciliation_requires_completed_matching_exact_github_attempt_and_provenance() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")

    assert "source_run_id" in workflow
    assert "source_run_attempt" in workflow
    assert "RECONCILE-SKIPPED:" in workflow
    assert "verify-intent" in workflow
    assert 'run = github_json(f"{api}/repos/{repo}/actions/runs/{run_id}/attempts/{attempt}")' in workflow
    assert 'run = github_json(f"{api}/repos/{repo}/actions/runs/{run_id}")' not in workflow
    assert "/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100" in workflow
    assert 'run.get("status") != "completed"' in workflow
    assert 'workflow_path = str(run.get("path") or "").split("@", 1)[0]' in workflow
    assert (
        '".github/workflows/svodka-canary.yml": (\n'
        '                  ("workflow_dispatch",),\n'
        '                  "Persist intent before Telegram mutation",\n'
        '                  "Send exactly one canary payload",\n'
        "              ),"
    ) in workflow
    assert (
        '".github/workflows/svodka-scheduled-publisher.yml": (\n'
        '                  ("schedule", "workflow_dispatch"),\n'
        '                  "Persist scheduled intent before Telegram mutation",\n'
        '                  "Send exactly one scheduled payload",\n'
        "              ),"
    ) in workflow
    assert "expected_events, persist_name, send_name = allowed[workflow_path]" in workflow
    assert 'run.get("event") not in expected_events' in workflow
    assert 'persist_steps[0].get("conclusion") != "success"' in workflow
    assert 'send_steps[0].get("conclusion") != "skipped"' in workflow
    assert 'run.get("head_sha")' in workflow
    assert 'dispatch["github_sha"]' in workflow
    assert "provider send step is not proven skipped; reconciliation is forbidden" in workflow


def test_reconciliation_writes_confirmed_absent_outcome_only_after_proof() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")

    proof_index = workflow.index("Prove original provider send step never ran")
    resolution_index = workflow.index("Resolve only the proven no-effect intent")
    quality_index = workflow.index("telegram_github_quality_gate", resolution_index)
    commit_index = workflow.index(
        'git -C "$STATE_DIR" commit -m "Reconcile skipped Svodka provider send',
        resolution_index,
    )
    assert proof_index < resolution_index < quality_index < commit_index
    assert 'SVODKA_SKIPPED_STATE_BASE_SHA=$(git -C "$STATE_DIR" rev-parse HEAD)' in workflow
    assert '[[ "$parent_sha" == "$SVODKA_SKIPPED_STATE_BASE_SHA" ]]' in workflow
    assert '[[ "$remote_before" == "$parent_sha" ]]' in workflow
    assert '--sha "$GITHUB_SHA"' in workflow
    assert 'provider_effect="confirmed_absent"' in workflow
    assert "retryable=True" in workflow
    assert "apply-outcome" in workflow
    assert "reconciliation-proof.json" in workflow
    assert "outcome.json" in workflow


def test_skipped_send_recovery_never_reopens_a_consumed_intent() -> None:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    claim_guard = '"$evidence_abs_dir/claim.json"'
    lease_guard = '"$evidence_abs_dir/claim.meta.json"'
    assert workflow.count(claim_guard) == 4
    assert workflow.count(lease_guard) == 4
    verify = workflow.index("Verify persisted abandoned intent")
    prove = workflow.index("Prove original provider send step never ran")
    resolve = workflow.index("Resolve only the proven no-effect intent")
    first_claim_guard = workflow.index(claim_guard, verify)
    second_claim_guard = workflow.index(claim_guard, resolve)
    assert verify < first_claim_guard < prove
    assert resolve < second_claim_guard < workflow.index("outcome = GenericProviderOutcome(", resolve)
    assert workflow.index(lease_guard, verify) < prove
    assert workflow.index(lease_guard, resolve) < workflow.index("outcome = GenericProviderOutcome(", resolve)
    assert "intent_id=envelope.intent_id," in workflow
    remote_check = workflow.index('[[ "$remote_before" == "$parent_sha" ]]', resolve)
    push = workflow.index('git -C "$STATE_DIR" push origin "HEAD:$STATE_BRANCH"', resolve)
    assert remote_check < push
    assert "urllib.request.ProxyHandler({})" in workflow
    assert "_NoRedirectHandler" in workflow
