"""One scheduled owner for Charnock reissues; old renderers stay manual/inert."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _cron_triggers(filename: str) -> list[str]:
    data = (WORKFLOWS / filename).read_text(encoding="utf-8")
    triggers = data.split("\npermissions:", 1)[0]
    return re.findall(r'^\s*- cron: "([^"]+)"$', triggers, flags=re.MULTILINE)


def test_only_charnock_reissue_owns_tuesday_friday_midday_schedule() -> None:
    prefire_triggers = ["47 1 * * 2,5", "7 3 * * 2,5", "37 4 * * 2,5", "13 6 * * 2,5"]
    approved_triggers = ["5 9 * * 2,5", "11 9 * * 2,5", "37 9 * * 2,5", "11 10 * * 2,5"]
    expected_send_triggers = [*prefire_triggers, *approved_triggers]
    assert _cron_triggers("lordchrist-charnock-scheduled-reissue.yml") == [*expected_send_triggers, "19 8 * * *"]
    assert _cron_triggers("lordchrist-telegraph-poster.yml") == []
    # The only crons in the poster are the owner-directed historical-archival lane
    # (Mon/Wed/Sat 19:17 MSK), pre-fired 6x per slot day against measured GitHub
    # cron lag; admission stays inert outside the slot window. The Christmas lane
    # has its own morning probe and on-time tick. Neither is a Charnock
    # midday owner.
    assert _cron_triggers("lordchrist-telegram-poster.yml") == [
        "31 9 * * 1,3,6",
        "13 11 * * 1,3,6",
        "53 12 * * 1,3,6",
        "35 14 * * 1,3,6",
        "17 16 * * 1,3,6",
        "17 17 * * 1,3,6",
    ]
    assert _cron_triggers("lordchrist-historical-christmas-poster.yml") == ["53 9 * * 1,3,6", "17 16 * * 1,3,6"]
    all_midday_owners = {
        workflow.name
        for workflow in WORKFLOWS.glob("lordchrist-*.yml")
        if set(expected_send_triggers) & set(_cron_triggers(workflow.name))
    }
    assert all_midday_owners == {"lordchrist-charnock-scheduled-reissue.yml"}

    # Verify early pre-fire crons cover measured +3h..+7h GitHub Actions cron lag inside 12:05-13:59 MSK.
    utc_minutes = [int(expr.split()[1]) * 60 + int(expr.split()[0]) for expr in expected_send_triggers]
    window_start_utc = 9 * 60 + 5  # 12:05 MSK
    window_end_utc = 10 * 60 + 59  # 13:59 MSK
    for lag_minutes in (0, 180, 270, 360, 420):
        assert any(window_start_utc <= start + lag_minutes <= window_end_utc for start in utc_minutes), (
            f"no Charnock cron hits 12:05-13:59 MSK at lag={lag_minutes}m"
        )


def test_sole_scheduled_reissue_preserves_immutable_approval_and_no_backfill() -> None:
    data = (WORKFLOWS / "lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
    assert "run-name:" in data and "inputs.publication_id || github.event.schedule" in data
    assert "LORDCHRIST_CHARNOCK_RECOVERY_V4_ENABLED" in data
    assert "LORDCHRIST_CHARNOCK_RECOVERY_MANIFEST_SHA256" in data
    assert "now.hour < 12 or (now.hour == 12 and now.minute < 5)" in data
    assert 'print("Pre-window scheduled attempt (before 12:05 MSK); no provider effect")' in data
    assert "now.hour not in (12,13)" in data
    # Staff mode: late/stale scheduled attempts are clean no-ops (no outputs,
    # no send), never red runs and never catch-up sends; manual dispatch and
    # every in-window send gate stay hard-fail.
    assert 'print("Late scheduled run: no catch-up; no provider effect")' in data
    assert 'raise SystemExit("Late scheduled run: no catch-up")' not in data
    assert "Run is not pinned to the current main SHA; no provider effect" in data
    assert "Quality proof unavailable for this SHA; no provider effect" in data
    assert 'if [[ "$GITHUB_EVENT_NAME" == "schedule" ]]; then' in data
    # Draft V4 is a clean no-op; scheduled V4 needs exact execution digests, not duplicate item receipts.
    assert 'entries=load_recovery_calendar_v4(Path("."),require_approved=False)' in data
    assert 'approved_entries=load_recovery_calendar_v4(Path("."),require_approved=True)' in data
    assert 'readback_only=os.environ["RECOVERY_READBACK_ONLY"]=="true"' in data
    assert "approved=approved_matches[0]" in data
    assert "require_v4_eligible_item(approved)" in data
    assert "require_v4_release" not in data
    assert "rights_receipt" not in data and "editorial_receipt" not in data
    assert "APPROVED_CALENDAR_V4_SHA256: f2a645f6349ea424b833716c0279c7cc0ec2af3113f7bd48d053b4f49e85548f" in data
    assert "scheduled_reissue_preflight_status(state,approved)" in data
    assert "APPROVED_MANIFEST_SHA256" in data
    assert 'RECOVERY_CALENDAR_VERSION: "4"' in data
    assert "github.event_name == 'workflow_dispatch'" in data
    assert "github.actor == 'FedorMilovanov'" in data
    dispatch_gate = data.split("  scheduled-reissue:\n    if: >-\n", 1)[1].split("\n    runs-on:", 1)[0]
    assert "inputs.confirm == 'RUN_APPROVED_CHARNOCK_V4_SLOT_ONCE'" in dispatch_gate
    assert "RECOVERY_DISPATCH_CONFIRM: ${{ inputs.confirm }}" in data
    assert '[[ "$RECOVERY_DISPATCH_CONFIRM" == "RUN_APPROVED_CHARNOCK_V4_SLOT_ONCE" ]]' in data
    assert '[[ "${{ inputs.confirm }}"' not in data
    assert "Rejected Charnock V4 dispatch" in data
    assert "Charnock workflow reruns are forbidden" in data
    allowed_dispatch_ids = (11, 12, 6, 7, 8, 10)
    dispatch_options = re.findall(r"^          - (lordchrist-telegraph-charnock-\d{2})$", data, re.MULTILINE)
    assert dispatch_options == [f"lordchrist-telegraph-charnock-{number:02d}" for number in allowed_dispatch_ids]
    for number in allowed_dispatch_ids:
        assert f"inputs.publication_id == 'lordchrist-telegraph-charnock-{number:02d}'" in data
        assert f"          - lordchrist-telegraph-charnock-{number:02d}" in data
    for number in (9, 13):
        assert f"inputs.publication_id == 'lordchrist-telegraph-charnock-{number:02d}'" not in data
        assert f"          - lordchrist-telegraph-charnock-{number:02d}" not in data
    assert 'matches[0]["publication_id"] != os.environ.get("REVIEWED_PUBLICATION_ID")' in data
    assert "bash scripts/lordchrist_charnock_reschedule.sh" in data
    assert "cancel-in-progress: false" in data


def test_retired_rich_and_telegraph_jobs_do_not_resolve_scheduled_articles() -> None:
    rich = (WORKFLOWS / "lordchrist-telegram-poster.yml").read_text(encoding="utf-8")
    rich_job = rich.split("\n  charnock-rich:", 1)[1]
    assert "github.event.schedule == '0 9 * * 2,5'" not in rich_job
    assert "github.event_name == 'workflow_dispatch'" in rich_job
    telegraph = (WORKFLOWS / "lordchrist-telegraph-poster.yml").read_text(encoding="utf-8")
    assert "steps.resolve.outputs" not in telegraph
    assert "github.event_name == 'schedule'" not in telegraph
    assert "if: inputs.action == 'publish'" in telegraph


def test_dispatch_uses_exact_same_protected_writer_and_ledger() -> None:
    workflow = (WORKFLOWS / "lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
    script = (ROOT / "scripts/lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8")
    runtime = (ROOT / "src/video_channel_manager/lordchrist_charnock_reschedule.py").read_text(encoding="utf-8")
    scheduled_job = workflow.split("  scheduled-reissue:\n", 1)[1].split("\n  rejected-manual-dispatch:", 1)[0]
    rejected_job = workflow.split("  rejected-manual-dispatch:\n", 1)[1]
    assert "concurrency:\n      group: lordchrist-telegram-publisher" in scheduled_job
    assert "cancel-in-progress: false" in scheduled_job
    rejected_gate = rejected_job.split("if: >-\n", 1)[1].split("\n    permissions:", 1)[0]
    assert "inputs.confirm != 'RUN_APPROVED_CHARNOCK_V4_SLOT_ONCE'" in rejected_gate
    assert all(
        f"inputs.publication_id != 'lordchrist-telegraph-charnock-{number:02d}'" in rejected_gate
        for number in (6, 7, 8, 10, 11, 12)
    )
    assert "group: charnock-v4-dispatch-diagnostic-${{ github.run_id }}" in rejected_job
    assert "group: lordchrist-telegram-publisher" not in rejected_job
    assert "actions: none" in rejected_job and "contents: none" in rejected_job
    assert "GH_TOKEN" not in rejected_job and "secrets." not in rejected_job
    assert "REVIEWED_PUBLICATION_ID:" in workflow
    assert "LORDCHRIST_CHARNOCK_RECOVERY_MANIFEST_SHA256" in workflow
    assert "telegram_github_quality_gate" in workflow
    assert 'if [[ "$GITHUB_EVENT_NAME" == "workflow_dispatch" ]]; then' in script
    assert 'payload=json.loads(Path(os.environ["GITHUB_EVENT_PATH"])' in script
    assert 'version=int(os.environ.get("RECOVERY_CALENDAR_VERSION", "3"))' in script
    assert "owner_dispatch_contract(version)" in script
    assert all(x in script for x in ("stage prepare", "stage send", "stage verify", "current_main_ci", "persist"))
    assert "CHARNOCK_EDITORIAL_HOLDS" in runtime
    assert "Forged clock forbidden on live recovery" in runtime
    assert "if datetime.now(tz=MOSCOW).hour not in LIVE_WINDOW_HOUR" in runtime


def test_daily_readback_is_not_a_second_sender():
    workflow = (WORKFLOWS / "lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
    script = (ROOT / "scripts/lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8")
    daily = workflow.split("if readback_only:", 1)[1].split("matches=", 1)[0]
    assert "select_sent_recovery(state,entries)" in daily and "raise SystemExit(0)" in daily
    assert 'load_recovery_calendar_v4(Path("."),require_approved=False)' in workflow
    assert 'load_recovery_calendar_v4(Path("."),require_approved=True)' in workflow
    assert "APPROVED_CALENDAR_V4_SHA256" in workflow
    assert "APPROVED_MANIFEST_SHA256" in workflow
    assert 'select_sent_recovery(state,[approved],publication_id=approved["publication_id"])' in workflow
    assert "steps.due.outputs.mode == 'send' && secrets." in workflow
    assert '&& "${RECOVERY_READBACK_ONLY:-false}" != "true"' in script
    assert (
        workflow.index("if readback_only:")
        < workflow.index("require_approved=True")
        < workflow.index("require_v4_eligible_item(approved)")
    )
    assert workflow.index('print("mode=reconcile"') < workflow.index('print("mode=send"')
    block = script.split('if [[ "${RECOVERY_MODE:-send}" == "reconcile" ]]; then', 1)[1].split("stage prepare", 1)[0]
    assert "stage reconcile" in block and "exit 0" in block
    assert "stage send" not in block


def test_operational_docs_reflect_merged_v4_without_claiming_delivery() -> None:
    current_state = (ROOT / "docs/operations/current-state.md").read_text(encoding="utf-8")
    state_section = current_state.split("- **Charnock recovery V4 schedule", 1)[1].split(
        "- **24 November read-only checkpoint", 1
    )[0]
    v4_runbook = (ROOT / "docs/operations/charnock-recovery-calendar-v4-draft.md").read_text(encoding="utf-8")
    publisher_runbook = (ROOT / "docs/operations/lordchrist-telegram-publisher.md").read_text(encoding="utf-8")

    assert "implementation merged in PR #1313" in state_section
    assert "unmerged V4 branch changes" not in state_section
    assert "until merge" not in state_section
    assert "no V4 in-window dispatch has been demonstrated" in state_section
    assert "Keep #997 open" in state_section

    assert "PR #1313 merged the guarded owner-only manual workflow fallback into `main`" in v4_runbook
    assert "After this change is merged" not in v4_runbook
    assert "The owner-only fallback is now present on `main`" in v4_runbook

    assert "merged in PR #1317" in publisher_runbook
    assert "present in the merged `main` implementation (PR #1317)" in publisher_runbook
    assert "does not prove live writer execution" in publisher_runbook
    assert "`lordchrist-quote-v7-christmas-2026`" in publisher_runbook
    assert "`intake_schema: preaccepted-v1`" in publisher_runbook
    assert "checked-in artifacts establish package admission" in publisher_runbook
    assert (
        "A delivery claim\nrequires the exact verified protected receipt and public Telegram readback."
        in publisher_runbook
    )
    assert "This quote batch is separate from Charnock V4" in publisher_runbook
    assert "read the protected Charnock Telegraph ledger and refuse an unresolved" in publisher_runbook
    assert "checks the exact protected quote-batch ledger before preparation and before" in publisher_runbook
    assert "contains no admitted successor activation/queue/review package" not in publisher_runbook
    assert "no real V2 package is admitted" not in publisher_runbook
    assert "These local changes are not evidence" not in publisher_runbook


def test_tuesday_friday_windows_cover_long_delays_without_counting_readback() -> None:
    triggers = _cron_triggers("lordchrist-charnock-scheduled-reissue.yml")
    minutes = []
    for cron in triggers:
        minute, hour, _, _, weekdays = cron.split()
        if weekdays == "2,5":
            minutes.append(60 * int(hour) + int(minute))
    # Moscow 12:05–14:00, allowing five minutes before closing.
    for lag in range(375, 496):
        assert any(9 * 60 + 5 <= start + lag < 11 * 60 - 5 for start in minutes), lag
