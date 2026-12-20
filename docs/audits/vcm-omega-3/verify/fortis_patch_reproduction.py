from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BASE_SHA = "0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f"
MAIN_SHA = "1923ef804a2dcba4016badc1d4ee589225aa02c1"
PATCH_DIR = ROOT / "docs/audits/vcm-omega-3/patches"
BASE_PATCHES = (
    "01-vk-flood-lock-pid-liveness.applied.patch",
    "02-telegram-dispatch-claim-lease.applied.patch",
    "03-fortis-regression-and-workflow-paths.applied.patch",
)
MAIN_PATCHES = (
    *BASE_PATCHES,
    "04-fortis-quote-batch-claim-lease-integration.applied.patch",
    "05-fortis-claim-lease-workflow-readers.applied.patch",
)
BASE_PATHS = (
    "src/video_channel_manager/platforms/vk/flood_control.py",
    "src/video_channel_manager/telegram_dispatch_claim.py",
    "src/video_channel_manager/telegram_multichannel_cli.py",
    "tests/test_github_action_pins.py",
    "tests/test_telegram_dispatch_claim.py",
    "tests/test_telegram_multichannel_cli.py",
    "tests/test_vk_flood_control.py",
    "tests/test_vk_lock.py",
)
MAIN_PATHS = (
    *BASE_PATHS,
    ".github/workflows/lordchrist-shorts-quality.yml",
    ".github/workflows/slot-watch-acceptance.yml",
    ".github/workflows/svodka-custom-emoji-harvest.yml",
    ".github/workflows/svodka-rollout-candidate.yml",
    "scripts/lordchrist_quote_v6_publisher.py",
    "scripts/wave-executors.json",
    "src/video_channel_manager/lordchrist_cross_track_effect_guard.py",
    "tests/test_lordchrist_quote_batch.py",
    ".github/workflows/legendary-poet-illustrated-quiz.yml",
    ".github/workflows/svodka-reconcile-skipped-send.yml",
    "tests/test_legendary_poet_illustrated_quiz.py",
    "tests/test_svodka_reconciliation_workflow.py",
)


def run(command: list[str], *, cwd: Path = ROOT) -> str:
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False, timeout=120)
    if result.returncode:
        raise RuntimeError(f"command failed ({result.returncode}): {' '.join(command)}\n{result.stderr}")
    return result.stdout


def git(*args: str) -> str:
    return run(["git", "-C", str(ROOT), *args])


def apply_stack(worktree: Path, ref: str, patches: tuple[str, ...], registered: list[Path]) -> None:
    git("worktree", "add", "--detach", str(worktree), ref)
    registered.append(worktree)
    for patch_name in patches:
        patch = PATCH_DIR / patch_name
        # Patch 01 is intentionally zero-context so its audit artifact has no
        # whitespace-only context lines; the stack is pinned to immutable refs
        # and verified byte-for-byte below.
        run(["git", "-C", str(worktree), "apply", "--unidiff-zero", "--check", str(patch)])
        run(["git", "-C", str(worktree), "apply", "--unidiff-zero", str(patch)])
        print(f"APPLIED {patch_name} to {ref[:12]}")


def assert_identical(worktree: Path, paths: tuple[str, ...], label: str) -> None:
    mismatches = [
        relative for relative in paths if (ROOT / relative).read_bytes() != (worktree / relative).read_bytes()
    ]
    if mismatches:
        raise RuntimeError(f"{label}: non-identical files: {', '.join(mismatches)}")
    print(f"PASS {label}: {len(paths)}/{len(paths)} files byte-identical to the current worktree")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="fortis-patch-repro-") as temporary:
        parent = Path(temporary)
        base_worktree = parent / "base"
        main_worktree = parent / "main"
        registered: list[Path] = []
        try:
            apply_stack(base_worktree, BASE_SHA, BASE_PATCHES, registered)
            assert_identical(base_worktree, BASE_PATHS, "original-base FORTIS patch stack")

            apply_stack(main_worktree, MAIN_SHA, MAIN_PATCHES, registered)
            assert_identical(main_worktree, MAIN_PATHS, "main-synced FORTIS patch stack")
        finally:
            for worktree in reversed(registered):
                git("worktree", "remove", "--force", str(worktree))
            git("worktree", "prune")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
