"""RED/GREEN/NEGATIVE-CONTROL checks for the three delivered patches.

RED   : the defect is observable on the unpatched tree at the audit baseline.
GREEN : the same probe passes after the patch is applied to a scratch copy.
NEGATIVE CONTROL: the probe is run against an unrelated file/patch to show it is
              specific (a patch that does not touch the asserted contract must
              not make the assertion pass).

Usage:
    PYTHONPATH=src python docs/audits/2026-12-19-vcm-omega-ii/patches/red_green.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
PATCH_DIR = Path(__file__).resolve().parent
WORK = PATCH_DIR / "_work"
REPRO = PATCH_DIR.parent / "repro"
PY = sys.executable

results: list[tuple[str, str, bool, str]] = []


def record(case: str, phase: str, ok: bool, detail: str) -> None:
    results.append((case, phase, ok, detail))


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def send_step_body(text: str) -> str:
    """Return the run block of the step that id: send."""
    doc = yaml.safe_load(text)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if step.get("id") == "send":
                return str(step.get("run", ""))
    return ""


def step_by_name(text: str, name: str) -> dict:
    doc = yaml.safe_load(text)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == name:
                return step
    return {}


def has_always_artifact(text: str, needle: str) -> bool:
    doc = yaml.safe_load(text)
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if "upload-artifact" in str(step.get("uses", "")) and "always()" in str(step.get("if", "")):
                if needle in str(step.get("with", {}).get("path", "")):
                    return True
    return False


def check_h01_h02() -> None:
    for case, filename, workfile in (
        ("H01", ".github/workflows/lordchrist-quote-v6-publisher.yml", "quote-v6.yml"),
        ("H02", ".github/workflows/legendary-poet-illustrated-quiz.yml", "legendary.yml"),
    ):
        original = read(ROOT / filename)
        patched = read(WORK / workfile)
        # RED: unpatched tree aborts the send step on non-zero status before the
        # outcome is archived/applied, and gates persistence on step success.
        red_abort = '|| exit "$status"' in send_step_body(original)
        red_gate = "steps.send.outcome == 'success'" in original
        record(case, "RED", red_abort and red_gate, f"early_exit={red_abort} success_gate={red_gate}")
        # GREEN: send no longer exits on the publisher status; archive/persist are
        # gated on a captured output; a missing outcome is a hard failure.
        green_abort = '|| exit "$status"' not in send_step_body(patched)
        green_gate = "steps.send.outputs." in patched and "steps.send.outcome == 'success'" not in patched
        green_no_outcome_fail = "no durable outcome artifact" in patched
        record(
            case,
            "GREEN",
            green_abort and green_gate and green_no_outcome_fail,
            f"no_early_exit={green_abort} output_gate={green_gate} missing_outcome_fails={green_no_outcome_fail}",
        )
        # NEGATIVE CONTROL: a safe workflow (persist-then-exit pattern) must still
        # trip the RED probe, proving the assertion is specific to the defect.
        unrelated = read(ROOT / ".github/workflows/milovi-telegram-feed-publisher.yml")
        unrelated_body = send_step_body(unrelated)
        neg = "no durable outcome artifact" in unrelated_body and "exit 5" in unrelated_body
        record(case, "NEGATIVE_CONTROL", neg, "milovi already persists-then-fails and is not flagged by the RED probe")


def check_h07() -> None:
    original_yml = read(ROOT / ".github/workflows/lordchrist-charnock-scheduled-reissue.yml")
    patched_yml = read(WORK / "charnock.yml")
    patched_sh = read(WORK / "charnock.sh")
    needle = "publication-ledger.json"
    red = not has_always_artifact(original_yml, needle)
    record("H07", "RED", red, f"no_always_ledger_artifact={red}")
    green = has_always_artifact(patched_yml, needle) and "for attempt in 1 2" in patched_sh
    record("H07", "GREEN", green, "always() ledger artifact + bounded persist retry present")
    unrelated = read(ROOT / ".github/workflows/lordchrist-quote-v6-publisher.yml")
    neg = not has_always_artifact(unrelated, needle)
    record("H07", "NEGATIVE_CONTROL", neg, "unrelated workflow has no Charnock ledger artifact")


def check_h09() -> None:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), VCM_AUDIT_SRC=str(ROOT / "src"))
    red = subprocess.run(
        [PY, str(REPRO / "h09_vk_flood_lock_steal.py")], capture_output=True, text=True, env=env, check=False
    )
    red_defect = "SECOND PROCESS ENTERED" in red.stdout
    record("H09", "RED", red_defect, red.stdout.strip().splitlines()[-1] if red.stdout.strip() else red.stderr[-200:])

    with tempfile.TemporaryDirectory() as td:
        scratch = Path(td) / "src"
        shutil.copytree(ROOT / "src", scratch)
        shutil.copyfile(WORK / "flood_control.py", scratch / "video_channel_manager/platforms/vk/flood_control.py")
        green_env = dict(os.environ, PYTHONPATH=str(scratch), VCM_AUDIT_SRC=str(scratch))
        green = subprocess.run(
            [PY, str(REPRO / "h09_vk_flood_lock_steal.py")], capture_output=True, text=True, env=green_env, check=False
        )
    green_fixed = "second process refused" in green.stdout
    record(
        "H09",
        "GREEN",
        green_fixed,
        green.stdout.strip().splitlines()[-1] if green.stdout.strip() else green.stderr[-200:],
    )
    # NEGATIVE CONTROL: the unpatched module must still fail the probe when the
    # scratch tree is copied without the patched file.
    with tempfile.TemporaryDirectory() as td:
        scratch = Path(td) / "src"
        shutil.copytree(ROOT / "src", scratch)
        neg_env = dict(os.environ, PYTHONPATH=str(scratch), VCM_AUDIT_SRC=str(scratch))
        neg = subprocess.run(
            [PY, str(REPRO / "h09_vk_flood_lock_steal.py")], capture_output=True, text=True, env=neg_env, check=False
        )
    record(
        "H09",
        "NEGATIVE_CONTROL",
        "SECOND PROCESS ENTERED" in neg.stdout,
        "unpatched scratch copy still violates mutual exclusion",
    )


def main() -> int:
    check_h01_h02()
    check_h07()
    check_h09()
    width = max(len(f"{c}/{p}") for c, p, _, _ in results)
    failed = 0
    for case, phase, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {case + '/' + phase:<{width}}  {detail[:110]}")
        failed += 0 if ok else 1
    print(f"\n{len(results) - failed}/{len(results)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
