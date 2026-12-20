"""FORTIS mutation certification for the H09/H12 remediation.

Each mutant is a one-line safety weakening of the applied patch. The suite must
kill every one of them: a survivor means a test gap, not a harmless edit.

The tree is mutated in place and restored from the exact original bytes after
every run; the script refuses to continue if a restore does not reproduce the
original content (checked against ``git diff``).

Usage:
    PYTHONPATH=src python docs/audits/vcm-omega-3/verify/fortis_mutation_certification.py
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
PYTEST = ["/tmp/vcmvenv/bin/python", "-m", "pytest", "-o", "addopts=", "-q"]

FLOOD = "src/video_channel_manager/platforms/vk/flood_control.py"
CLAIM = "src/video_channel_manager/telegram_dispatch_claim.py"
FLOOD_TESTS = ["tests/test_vk_flood_control.py", "tests/test_vk_lock.py"]
CLAIM_TESTS = ["tests/test_telegram_dispatch_claim.py", "tests/test_telegram_multichannel_cli.py"]
QUOTE_BATCH_TESTS = ["tests/test_lordchrist_quote_batch.py"]

# (name, file, exact original text, mutant text, tests that must fail)
MUTANTS: list[tuple[str, str, str, str, list[str]]] = [
    (
        "F_M1_reclaim_a_live_holder",
        FLOOD,
        "            try:\n                owner_pid = int(pid_text)\n            except ValueError:\n                return age_seconds > 30.0\n            return not _pid_is_running(owner_pid)\n",
        "            try:\n                owner_pid = int(pid_text)\n            except ValueError:\n                return age_seconds > 30.0\n            return True  # mutant\n",
        FLOOD_TESTS,
    ),
    (
        "F_M2_release_never_checks_the_recorded_nonce",
        FLOOD,
        "            if len(current) == 3 and current[0] == host and current[2] == nonce:\n",
        "            if True:  # mutant\n",
        FLOOD_TESTS,
    ),
    (
        "F_M3_quarantine_does_not_move_the_stale_lock",
        FLOOD,
        "            os.replace(self.lock_path, quarantine)\n",
        "            pass  # mutant: leave the stale lock in place\n",
        FLOOD_TESTS,
    ),
    (
        "F_M4_lock_released_without_waiting_out_the_grace_period",
        FLOOD,
        "        if time.monotonic() >= deadline:\n",
        "        if True:  # mutant: never wait\n",
        FLOOD_TESTS,
    ),
    (
        "F_M5_describe_claim_authorises_a_resend",
        CLAIM,
        '        "resend_permitted": False,\n',
        '        "resend_permitted": True,  # mutant\n',
        CLAIM_TESTS,
    ),
    (
        "F_M6_existing_claim_is_not_refused",
        CLAIM,
        '        raise ValueError("Telegram intent already claimed; reconcile existing outcome, never resend")\n',
        "        pass  # mutant: allow a second claimant\n",
        CLAIM_TESTS,
    ),
    (
        "F_M7_orphan_lease_is_not_refused",
        CLAIM,
        '        raise ValueError("dispatch claim lease already exists; reconcile existing claim, never resend")\n',
        "        pass  # mutant: ignore an orphan lease\n",
        CLAIM_TESTS,
    ),
    (
        "F_M8_lease_is_left_out_of_the_verified_transaction",
        CLAIM,
        "    expected_changed = sorted([relative, lease_relative])\n",
        "    expected_changed = sorted([relative])  # mutant: lease may be omitted\n",
        CLAIM_TESTS,
    ),
    (
        "F_M10_committed_claim_is_not_verified",
        CLAIM,
        '        raise ValueError("committed dispatch claim differs from exact envelope")\n',
        "        pass  # mutant: trust the commit\n",
        CLAIM_TESTS,
    ),
    (
        "F_M9_committed_lease_is_not_verified",
        CLAIM,
        '        raise ValueError("committed dispatch claim lease differs from the recorded claimant")\n',
        "        pass  # mutant: trust the commit\n",
        CLAIM_TESTS,
    ),
    (
        "F_M11_committed_claim_lease_digest_is_not_verified",
        CLAIM,
        '        or lease_document["envelope_sha256"] != digest\n',
        "        or False  # mutant: accept an unbound lease\n",
        CLAIM_TESTS,
    ),
    (
        "F_M12_witness_wrongly_requires_a_claim_only_commit",
        CLAIM,
        "changed != sorted((relative, lease_relative))",
        "changed != [relative]",
        QUOTE_BATCH_TESTS,
    ),
]


TIMEOUT_RC = 124


def run_tests(tests: list[str]) -> int:
    """Run the guarding tests; a hang counts as a failure (the mutant survived
    as a livelock, which is exactly what the suite must not tolerate)."""
    try:
        return subprocess.run([*PYTEST, *tests], capture_output=True, text=True, timeout=240, check=False).returncode
    except subprocess.TimeoutExpired:
        return TIMEOUT_RC


def main() -> int:
    survivors: list[tuple[str, str]] = []
    for name, relative, original, mutant, tests in MUTANTS:
        path = ROOT / relative
        before = path.read_text(encoding="utf-8")
        if before.count(original) != 1:
            print(f"ERROR  {name}: anchor occurs {before.count(original)} times in {relative}")
            return 2
        path.write_text(before.replace(original, mutant, 1), encoding="utf-8")
        rc = 1
        try:
            rc = run_tests(tests)
        finally:
            path.write_text(before, encoding="utf-8")
        if path.read_text(encoding="utf-8") != before:
            print(f"ERROR  {name}: restore did not reproduce the original bytes")
            return 2
        verdict = "KILLED" if rc != 0 else "SURVIVED"
        note = " (livelock: pytest timed out)" if rc == TIMEOUT_RC else ""
        print(f"{verdict:9} {name}  (pytest rc={rc}, {len(tests)} test file(s){note})")
        if rc == 0:
            survivors.append((name, relative))

    # Only these files are ever mutated, so only they have to come back clean.
    watched = [relative for _name, relative, _original, _mutant, _tests in MUTANTS]
    dirty = subprocess.run(
        ["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no", "--", *watched],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    if dirty:
        print(f"ERROR  a mutated file did not come back clean:\n{dirty}")
        return 2

    print(f"\n{len(MUTANTS) - len(survivors)}/{len(MUTANTS)} mutants killed")
    return 1 if survivors else 0


if __name__ == "__main__":
    raise SystemExit(main())
