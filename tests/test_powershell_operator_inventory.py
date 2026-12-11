from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REGISTRY_PATH = ROOT / "scripts" / "operator" / "powershell-wrappers.json"
SUPPORTED_PATH = "scripts/operator/Invoke-VideoManager.ps1"
DELEGATING_SUPPORTED_PATH = "scripts/Invoke-VkPostponedTextEdit.ps1"
PROVIDER_INERT_PATH = "scripts/operator/Invoke-InstagramDailyQueue.ps1"
STATUSES = {
    "supported",
    "delegating_supported",
    "provider_inert",
    "compatibility_only",
    "retired",
    "scoped_release",
    "owner_dispatch_only",
}
RETIRED_GUARD = "Stop-VcmRetiredWrapper"
RISK_MARKERS = (
    "apply_vk_editorial_cleanup_plan.py",
    "run_vk_p1_final_megawave_resume.py",
    "recover_youtube_comment_wave.py",
    "schedule_lord_god_article_wave_v3.py",
    "schedule_lord_god_wall_tail_current.py",
    "vk_shorts_reset_current.py",
    "run_vk_wall_wave.py",
    "--execute",
)


def _registry() -> dict[str, object]:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def _canonical_text_sha256(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _code_without_comments(path: Path) -> str:
    return "\n".join(
        line for line in path.read_text(encoding="utf-8-sig").splitlines() if not line.lstrip().startswith("#")
    )


# Local development environments live inside the checkout. A virtualenv ships its
# own activation scripts, so a bare rglob("*.ps1") reports wrapper drift that has
# nothing to do with this repository and breaks the test for every developer who
# follows the documented `.venv` setup.
IGNORED_DEVELOPMENT_DIRECTORIES = frozenset(
    {".git", ".venv", "venv", "node_modules", "site-packages", "__pycache__", ".mypy_cache", ".ruff_cache"}
)


def _tracked_powershell_paths(base: Path) -> list[Path]:
    return sorted(
        (
            path
            for path in base.rglob("*.ps1")
            if not IGNORED_DEVELOPMENT_DIRECTORIES.intersection(path.relative_to(ROOT).parts)
        ),
        # WindowsPath sorts case-insensitively whereas the registry uses exact
        # case-sensitive path strings. Compare using the same canonical key.
        key=lambda path: path.relative_to(ROOT).as_posix(),
    )


def test_every_powershell_wrapper_is_classified_exactly_once() -> None:
    registry = _registry()
    assert registry["schema_name"] == "video-manager.powershell-wrapper-registry"
    assert registry["schema_version"] == 1

    wrappers = registry["wrappers"]
    assert isinstance(wrappers, list)
    registered_paths = [str(item["path"]).replace("\\", "/") for item in wrappers]
    discovered_paths = [path.relative_to(ROOT).as_posix() for path in _tracked_powershell_paths(ROOT / "scripts")]

    test_files = registry["test_files"]
    assert isinstance(test_files, list)
    test_paths = [str(item["path"]).replace("\\", "/") for item in test_files]
    discovered_all = [path.relative_to(ROOT).as_posix() for path in _tracked_powershell_paths(ROOT)]

    assert len(registered_paths) == len(set(registered_paths))
    assert len(test_paths) == len(set(test_paths))
    assert sorted(registered_paths) == discovered_paths
    assert sorted(registered_paths + test_paths) == discovered_all
    assert {str(item["status"]) for item in wrappers} <= STATUSES


def test_registry_hashes_bind_every_wrapper_to_reviewed_content() -> None:
    registry = _registry()
    for section in ("wrappers", "test_files"):
        for item in registry[section]:
            expected = str(item["sha256"])
            assert re.fullmatch(r"[0-9a-f]{64}", expected), item["path"]
            assert _canonical_text_sha256(ROOT / str(item["path"])) == expected, item["path"]


def test_single_supported_wrapper_has_no_historical_operator_antipatterns() -> None:
    wrappers = _registry()["wrappers"]
    supported = [item for item in wrappers if item["status"] == "supported"]
    assert [item["path"] for item in supported] == [SUPPORTED_PATH]
    assert supported[0]["provider_write_capable"] is True

    text = _code_without_comments(ROOT / SUPPORTED_PATH)
    prohibited = (
        "LastWriteTime",
        "C:\\Users\\",
        "Select-String",
        "Tee-Object",
        "& py ",
        "& python ",
        "& pwsh ",
        "& powershell ",
    )
    for marker in prohibited:
        assert marker not in text
    assert "RequestSha256" in text
    assert "Invoke-VcmOperatorRequest" in text


def test_delegating_supported_wrapper_is_not_a_second_provider_client() -> None:
    wrappers = _registry()["wrappers"]
    delegating = [item for item in wrappers if item["status"] == "delegating_supported"]
    assert [item["path"] for item in delegating] == [DELEGATING_SUPPORTED_PATH]
    assert delegating[0]["provider_write_capable"] is True

    text = _code_without_comments(ROOT / DELEGATING_SUPPORTED_PATH)
    for marker in ("VK_API_TOKEN", "access_token", "Invoke-RestMethod", "api.vk.com"):
        assert marker not in text
    assert "video_channel_manager.cli.vk_postponed_text" in text
    assert "--enable-provider-writes" in text
    assert "--confirm-plan-sha256" in text


def test_retired_provider_write_wrappers_stop_before_historical_executor_markers() -> None:
    wrappers = _registry()["wrappers"]
    retired = [item for item in wrappers if item["status"] == "retired"]
    assert retired
    for item in retired:
        assert item["provider_write_capable"] is True
        path = ROOT / str(item["path"])
        text = _code_without_comments(path)
        guard_index = text.find(RETIRED_GUARD)
        assert guard_index >= 0, item["path"]
        marker_indexes = [text.find(marker) for marker in RISK_MARKERS if text.find(marker) >= 0]
        if marker_indexes:
            assert guard_index < min(marker_indexes), item["path"]


def test_provider_inert_wrapper_cannot_publish_to_meta() -> None:
    wrappers = _registry()["wrappers"]
    provider_inert = [item for item in wrappers if item["status"] == "provider_inert"]
    assert [item["path"] for item in provider_inert] == [PROVIDER_INERT_PATH]
    assert provider_inert[0]["provider_write_capable"] is False

    text = _code_without_comments(ROOT / PROVIDER_INERT_PATH)
    assert '$env:VCM_INSTAGRAM_WRITES_ENABLED = "false"' in text
    assert "publish --execute" not in text
    assert "instagram production validate-local" in text
    assert "instagram production validate-public" in text
    assert "instagram production plan" in text


def test_compatibility_wrappers_are_explicitly_non_provider_write() -> None:
    wrappers = _registry()["wrappers"]
    compatibility = [item for item in wrappers if item["status"] == "compatibility_only"]
    assert {item["path"] for item in compatibility} == {
        "scripts/Invoke-VkWallContentAudit.ps1",
        "scripts/check.ps1",
        "scripts/setup.ps1",
    }
    assert all(item["provider_write_capable"] is False for item in compatibility)


def test_scoped_milovi_https_release_is_exactly_one_owner_authorized_slot() -> None:
    """No broad second operator can hide behind the scoped-release inventory."""

    wrappers = _registry()["wrappers"]
    scoped = {str(item["path"]): item for item in wrappers if item["status"] == "scoped_release"}
    expected_paths = {
        "scripts/instagram/milovi_cake_due_slot_single_writer.ps1",
        "scripts/instagram/milovi_cake_https_single_slot_20261114.ps1",
    }
    assert set(scoped) == expected_paths
    assert all(item["project_key"] == "milovi-cake" for item in scoped.values())
    assert all(item["provider_write_capable"] is True for item in scoped.values())
    assert all("14 Nov" in item["reason"] for item in scoped.values())

    runner = _code_without_comments(ROOT / "scripts/instagram/milovi_cake_due_slot_single_writer.ps1")
    canary = _code_without_comments(ROOT / "scripts/instagram/milovi_cake_https_single_slot_20261114.ps1")
    assert "milovi-reels-single-writer.lock" in runner
    assert "[System.IO.FileShare]::None" in runner
    assert "milovi_cake_https_single_slot_20261114.ps1" in runner
    assert "milovi_original_audio_owner_risk_release.ps1" in runner
    assert "2026-11-14T19:00:00" in runner
    assert "fbGZYKS7byM" in runner
    assert "if ($Execute -and ($Msk -lt $Slot -or $Msk -ge $Slot.AddMinutes(18)))" in canary
    assert "milovi-cake.2026-11-14.yt-fbGZYKS7byM.public-https-v1" in canary
    assert "Any previous durable attempt blocks re-dispatch of this source" in canary
    assert "FRESH_INSTAGRAM_DUPLICATE_PREFLIGHT_PASS" in canary
    assert "& $Cli instagram production publish $ManifestPath --execute" in canary
    assert "Invoke-RestMethod -Method POST" not in (runner + canary)
    assert "Register-ScheduledTask" not in (runner + canary)
    assert "Start-ScheduledTask" not in (runner + canary)


def test_lordchrist_backup_wrappers_are_exactly_owner_scoped() -> None:
    """Independent Windows clock is not an unregistered general provider writer."""
    items = {item["path"]: item for item in _registry()["wrappers"] if item["status"] == "owner_dispatch_only"}
    dispatcher = "scripts/lordchrist_charnock_external_dispatch.ps1"
    installer = "scripts/install_lordchrist_charnock_windows_backup.ps1"
    assert set(items) == {dispatcher, installer, "scripts/Invoke-LordchristQuizBackupClock.ps1"}
    assert all(item["project_key"] == "lord-god-strength" for item in items.values())
    assert all(item["provider_write_capable"] is True for item in items.values())

    script = _code_without_comments(ROOT / dispatcher)
    assert "FedorMilovanov" in script
    assert "approvedManifestSha256" in script
    assert "approvedWorkflowBlob" in script
    assert "if ($Dispatch -and $ProbeAt)" in script
    assert "if (-not $Dispatch)" in script
    assert "ALREADY_CLAIMED" in script
    assert "Invoke-CheckedGh -Arguments @('workflow','run'" in script
    assert "sendMessage" not in script
    assert "editPage" not in script
    assert "GH_TOKEN" not in script

    setup = _code_without_comments(ROOT / installer)
    assert "Russian Standard Time" in setup
    assert "if (-not $Install)" in setup
    assert "New-ScheduledTaskTrigger -Once" in setup
    assert "Register-ScheduledTask" in setup
    assert "New-ScheduledTaskPrincipal" in setup
    assert "-LogonType Interactive" in setup
    assert "Copy-Item" in setup
    assert "-ProbeAt $probe" in setup
    assert "Start-ScheduledTask" not in setup

    quiz = _code_without_comments(ROOT / "scripts/Invoke-LordchristQuizBackupClock.ps1")
    assert "publish-exact-slot" in quiz
    assert "PUBLISH-SLOT:@lordchrist:" in quiz
    assert "Test-Pristine" in quiz
    assert "Assert-Source" in quiz
    assert "ACTIVE_DUE_RUN" in quiz
    assert "Get-QuizSlot ([DateTimeOffset]::UtcNow)" in quiz
    assert "state/lordchrist-telegram" in quiz
    assert "Get-InstallDays ([DateTimeOffset]::UtcNow)" in quiz
    assert "Existing task $day has no installed source" in quiz
    assert "Confirm-Task $day $target $owner" in quiz
    assert "Test-TaskStartBoundary" in quiz
    assert "Get-InstallDays ([DateTimeOffset]::UtcNow)" in quiz
    assert "Register-ScheduledTask" in quiz
    assert "Start-ScheduledTask" not in quiz
    assert "sendMessage" not in quiz
    assert "GH_TOKEN" not in quiz
