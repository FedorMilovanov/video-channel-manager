#!/usr/bin/env python3
"""Reproducible OMEGA III mutation-certification runner for VCM VERITAS.

Creates an isolated copy of the repository in a temporary directory, applies
each safety mutation individually, runs pytest, and checks whether the test
suite kills every mutation.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class SafetyMutation:
    id: str
    rel_path: str
    old: str
    new: str
    baseline_test_files: tuple[str, ...]
    veritas_test_file: str = "tests/test_omega_iii_veritas_certification.py"
    alt_replacements: tuple[tuple[str, str], ...] = ()


MUTATIONS: tuple[SafetyMutation, ...] = (
    SafetyMutation(
        id="M1_cross_track_drop_may_exist",
        rel_path="src/video_channel_manager/lordchrist_cross_track_effect_guard.py",
        old='if (entry.state == "dispatching" or entry.provider_effect == "may_exist")',
        new='if (entry.state == "dispatching")',
        baseline_test_files=("tests/test_lordchrist_cross_track_effect_guard.py",),
    ),
    SafetyMutation(
        id="M2_freshness_allow_over_360",
        rel_path="src/video_channel_manager/telegram_publication_freshness.py",
        old=(
            "    if not 1 <= max_lag_minutes <= 360:\n"
            '        raise ValueError("max publication lag must be between 1 and 360 minutes")\n\n'
            "    item = next((candidate for candidate in release.items"
        ),
        new=(
            "    if max_lag_minutes < 1:\n"
            '        raise ValueError("max publication lag must be between 1 and 360 minutes")\n\n'
            "    item = next((candidate for candidate in release.items"
        ),
        baseline_test_files=(
            "tests/test_telegram_publication_freshness.py",
            "tests/test_legendary_poet_illustrated_quiz.py",
        ),
    ),
    SafetyMutation(
        id="M3_charnock_drop_prepost_window",
        rel_path="src/video_channel_manager/lordchrist_charnock_reschedule.py",
        old=(
            "        if datetime.now(tz=MOSCOW).hour not in LIVE_WINDOW_HOUR:\n"
            '            raise RuntimeError("Charnock Telegram send window expired before provider POST")'
        ),
        new=(
            "        if False:\n"
            '            raise RuntimeError("Charnock Telegram send window expired before provider POST")'
        ),
        baseline_test_files=(
            "tests/test_lordchrist_charnock_reschedule.py",
            "tests/test_lordchrist_charnock_single_scheduled_writer.py",
        ),
    ),
    SafetyMutation(
        id="M4_charnock_drop_unique_msg_id",
        rel_path="src/video_channel_manager/lordchrist_charnock_reschedule.py",
        old="        _require_unique_replacement_message(ledger, args.publication_id, new_id)",
        new="        pass  # mutated: skip unique check",
        baseline_test_files=("tests/test_lordchrist_charnock_reschedule.py",),
    ),
    SafetyMutation(
        id="M5_vk_flood_blind_release",
        rel_path="src/video_channel_manager/platforms/vk/flood_control.py",
        old="            if len(current) == 2 and current[1] == nonce:",
        new="            if True:",
        baseline_test_files=("tests/test_vk_flood_control.py",),
        alt_replacements=(
            (
                "            if len(current) == 3 and current[0] == host and current[2] == nonce:",
                "            if True:",
            ),
            (
                "        if current == [host, str(owner_pid), nonce]:",
                "        if True:",
            ),
        ),
    ),
    SafetyMutation(
        id="M7_telegram_drop_contradictory_response_check",
        rel_path="src/video_channel_manager/telegram_transport.py",
        old="        if not (consistent_success or consistent_rejection):",
        new="        if False:",
        baseline_test_files=(
            "tests/test_telegram_transport.py",
            "tests/test_telegram_multichannel_cli.py",
        ),
    ),
    SafetyMutation(
        id="M8_telegram_429_may_exist_flip",
        rel_path="src/video_channel_manager/telegram_transport.py",
        old='                effect: ProviderEffect = "confirmed_absent"',
        new='                effect: ProviderEffect = "may_exist"',
        baseline_test_files=(
            "tests/test_telegram_transport.py",
            "tests/test_telegram_multichannel_cli.py",
        ),
    ),
    SafetyMutation(
        id="M13_charnock_skip_deleted_msg_check",
        rel_path="src/video_channel_manager/lordchrist_charnock_reschedule.py",
        old='or new_id == source["deleted_telegram_message_id"]',
        new="",
        baseline_test_files=("tests/test_lordchrist_charnock_reschedule.py",),
    ),
    SafetyMutation(
        id="M14_telegraph_skip_outcome_intent_match",
        rel_path="src/video_channel_manager/telegram_multichannel_cli.py",
        old=(
            "    if outcome.intent_id != envelope.intent_id:\n"
            '        raise ValueError("new Telegram outcome is not bound to the consumed intent")'
        ),
        new=('    if False:\n        raise ValueError("new Telegram outcome is not bound to the consumed intent")'),
        baseline_test_files=("tests/test_telegram_multichannel_cli.py",),
    ),
    SafetyMutation(
        id="M15_cross_track_ignore_retired_filter",
        rel_path="src/video_channel_manager/lordchrist_cross_track_effect_guard.py",
        old="and entry.publication_id not in retired",
        new="",
        baseline_test_files=("tests/test_lordchrist_cross_track_effect_guard.py",),
    ),
    SafetyMutation(
        id="M16_vk_flood_skip_iso_tz_check",
        rel_path="src/video_channel_manager/platforms/vk/flood_control.py",
        old=(
            "            if observed.tzinfo is None or observed.utcoffset() is None:\n"
            '                raise ValueError(f"VK flood-control {field} must be timezone-aware")'
        ),
        new=(
            "            if False:\n"
            '                raise ValueError(f"VK flood-control {field} must be timezone-aware")'
        ),
        baseline_test_files=("tests/test_vk_flood_control.py",),
    ),
    SafetyMutation(
        id="M19_cross_track_ignore_single_predecessor_env",
        rel_path="src/video_channel_manager/lordchrist_cross_track_effect_guard.py",
        old=(
            "    if bool(predecessor_queue_raw) != bool(predecessor_ledger_raw):\n"
            '        raise ValueError("LordChrist predecessor guard paths must be configured together")'
        ),
        new=(
            '    if False:\n        raise ValueError("LordChrist predecessor guard paths must be configured together")'
        ),
        baseline_test_files=("tests/test_lordchrist_cross_track_effect_guard.py",),
    ),
)


def run_suite(*, include_veritas: bool, json_output: Path | None) -> int:
    results: list[dict[str, object]] = []
    with tempfile.TemporaryDirectory(prefix="vcm-mut-cert-") as td:
        work = Path(td) / "repo"
        shutil.copytree(
            ROOT,
            work,
            ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"),
        )
        env = os.environ.copy()
        env["PYTHONPATH"] = f"{work / 'src'}:{work}"

        for mut in MUTATIONS:
            target = work / mut.rel_path
            orig = target.read_text(encoding="utf-8")
            candidates = ((mut.old, mut.new), *mut.alt_replacements)
            matched = [(old, new) for old, new in candidates if orig.count(old) == 1]
            if len(matched) != 1:
                counts = [orig.count(old) for old, _ in candidates]
                raise RuntimeError(f"{mut.id}: expected 1 unique match in {mut.rel_path}, got counts={counts}")
            old_str, new_str = matched[0]
            target.write_text(orig.replace(old_str, new_str, 1), encoding="utf-8")
            try:
                tests = list(mut.baseline_test_files)
                if include_veritas and (work / mut.veritas_test_file).is_file():
                    tests.append(mut.veritas_test_file)
                proc = subprocess.run(
                    [sys.executable, "-m", "pytest", "-q", *tests],
                    check=False,
                    cwd=work,
                    env=env,
                    capture_output=True,
                    text=True,
                )
                killed = proc.returncode != 0
                results.append(
                    {
                        **asdict(mut),
                        "include_veritas": include_veritas,
                        "status": "KILLED" if killed else "SURVIVED",
                        "pytest_rc": proc.returncode,
                    }
                )
                print(f"{mut.id:46s} -> {'KILLED' if killed else 'SURVIVED'} (rc={proc.returncode})")
            finally:
                target.write_text(orig, encoding="utf-8")

    killed_count = sum(1 for r in results if r["status"] == "KILLED")
    survived = [str(r["id"]) for r in results if r["status"] == "SURVIVED"]
    print(f"\nSUMMARY: {killed_count}/{len(results)} killed, {len(survived)} survived: {survived}")
    if json_output is not None:
        json_output.write_text(
            json.dumps(
                {
                    "include_veritas": include_veritas,
                    "total": len(results),
                    "killed": killed_count,
                    "survived": survived,
                    "results": results,
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0 if not survived else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline-only", action="store_true", help="Run without VERITAS certification tests")
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()
    return run_suite(include_veritas=not args.baseline_only, json_output=args.json_out)


if __name__ == "__main__":
    raise SystemExit(main())
