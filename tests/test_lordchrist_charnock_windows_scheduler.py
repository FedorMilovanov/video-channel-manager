"""Guardrails for the independent Windows Charnock backup clock.

These are static contract checks. The real publishing workflow remains the
same guarded GitHub Actions job; this local tool only dispatches it.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DISPATCH = ROOT / "scripts" / "lordchrist_charnock_external_dispatch.ps1"
INSTALL = ROOT / "scripts" / "install_lordchrist_charnock_windows_backup.ps1"


def _dispatch() -> str:
    return DISPATCH.read_text(encoding="utf-8")


def _install() -> str:
    return INSTALL.read_text(encoding="utf-8")


def test_only_approved_dates_and_publications() -> None:
    content = _dispatch()
    assert "'2026-11-27' = 'lordchrist-telegraph-charnock-11'" in content
    assert "'2026-12-01' = 'lordchrist-telegraph-charnock-12'" in content
    assert "'2026-12-18' = 'lordchrist-telegraph-charnock-10'" in content
    assert "'2026-11-20'" not in content
    assert "'2026-11-24'" not in content
    for num in ("06", "07", "08", "09", "13"):
        assert f"lordchrist-telegraph-charnock-{num}" not in content
    assert "$local.Hour -notin @(12, 13) -or ($local.Hour -eq 12 -and $local.Minute -lt 5)" in content
    assert "NO_DUE" in content
    assert "OUTSIDE_APPROVED_WINDOW" in content


def test_no_forged_clock_can_dispatch() -> None:
    content = _dispatch()
    assert "if ($Dispatch -and $ProbeAt)" in content
    assert "Simulated time forbidden in execution mode" in content
    assert "[DateTimeOffset]::UtcNow" in content
    assert "ConvertTime($instant, $moscow)" in content
    assert "Russian Standard Time" in content
    assert "WOULD_DISPATCH" in content


def test_expired_v3_windows_dispatcher_is_stale_and_fails_closed() -> None:
    import re
    import subprocess

    actual_workflow_blob = subprocess.check_output(
        ["git", "-C", str(ROOT), "hash-object", ".github/workflows/lordchrist-charnock-scheduled-reissue.yml"],
        text=True,
    ).strip()
    content = _dispatch()
    pinned_workflow_blob = re.search(r"approvedWorkflowBlob = '([0-9a-f]{40})'", content)
    assert pinned_workflow_blob is not None
    assert pinned_workflow_blob.group(1) != actual_workflow_blob
    assert "repo = 'FedorMilovanov/video-channel-manager'" in content
    assert "actor -cne 'FedorMilovanov'" in content
    assert "approvedManifestSha256 = '13f3716d5dffc32291ac3c9ee12f82591389bcb5154e7ecf0a534741c6b960fd'" in content
    assert "workflowFile.Blob -cne $approvedWorkflowBlob" in content
    assert "Approved publisher workflow changed on main; no dispatch" in content
    assert "hash -cne $approvedManifestSha256" in content
    assert "charnock-recovery-calendar-v3-20261124.json" in content
    assert "rights_receipt" in content
    assert "editorial_receipt" in content
    assert "'state/lordchrist-telegram'" in content
    assert "ALREADY_CLAIMED" in content
    assert "Original verified receipt missing" in content
    assert "Original receipt mismatch" in content


def test_only_git_workflow_dispatch_can_mutate_remotely() -> None:
    content = _dispatch()
    assert "if (-not $Dispatch)" in content
    assert "Invoke-CheckedGh -Arguments @('workflow','run',$workflow" in content
    assert "RUN_APPROVED_CHARNOCK_SLOT_ONCE" in content
    assert "DISPATCH_REQUESTED" in content
    assert "sendMessage" not in content
    assert "editPage" not in content
    assert "createPage" not in content
    assert "gh auth login" not in content
    assert "GH_TOKEN" not in content
    assert "GITHUB_TOKEN" not in content


def test_future_one_date_tasks_with_wake_and_no_catchup() -> None:
    content = _install()
    for number, day in (("12", "2026-12-01"), ("10", "2026-12-18")):
        assert f"'{number}' = '{day}T12:05:00'" in content
    for retired in ("'09'", "'11'", "2026-11-20", "2026-11-24"):
        assert retired not in content
    assert "New-ScheduledTaskTrigger -Once -At" in content
    assert "New-TimeSpan -Minutes 30" in content
    assert "New-TimeSpan -Minutes 95" in content
    assert "-WakeToRun" in content
    assert "-LogonType Interactive" in content
    assert "-RunLevel Limited" in content
    assert "-MultipleInstances IgnoreNew" in content
    assert "Windows Task Scheduler must use Europe/Moscow local clock" in content
    assert "Pre-existing Charnock backup task(s) require explicit reconciliation" in content
    assert "SourceHash" not in content or "$sourceHash" in content
    assert "Get-FileHash -LiteralPath $target" in content
    assert "Register-ScheduledTask" in content
    assert "Start-ScheduledTask" not in content
    assert "param([switch]$Install, [switch]$Verify)" in content
    assert "Choose either -Install or -Verify" in content
    assert "if ($Verify)" in content
    assert "Confirm-CharnockTasks" in content
    assert "ownerName -ieq $env:USERNAME" in content
    assert "task.Triggers[0].StartBoundary -cne $start" in content
    assert "task.Triggers[0].Repetition.Interval -cne 'PT30M'" in content


def test_installer_is_opt_in_and_requires_readonly_proof() -> None:
    content = _install()
    assert "param([switch]$Install, [switch]$Verify)" in content
    assert "if (-not $Install)" in content
    assert "READ_ONLY_PLAN" in content
    assert "-ProbeAt $probe" in content
    assert "WOULD_DISPATCH lordchrist-telegraph-charnock-$num " in content
    assert "Register-ScheduledTask" in content
    assert "secrets." not in content
