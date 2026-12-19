"""FORTIS H12 verification: dispatch-claim lease diagnosis.

RED   : with the pre-remediation `telegram_dispatch_claim.py`, a consumed claim
        leaves no claimant evidence, so `describe_claim` cannot distinguish a
        live holder from a crashed one (`claim_without_lease`).
GREEN : the remediated tree records a lease beside the claim; `describe_claim`
        resolves the holder PID and reports `live_claim` with
        `resend_permitted = False`.
NEGATIVE CONTROL: a lease whose PID is provably dead is reported as
        `stale_claim_proven_dead_holder`, still with `resend_permitted = False`.

Usage:
    PYTHONPATH=src python docs/audits/vcm-omega-3/verify/fortis_h12_claim.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
# Branch base = the pre-remediation tree; RED is reproduced from this exact commit.
BASE_SHA = "0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f"
REL = "src/video_channel_manager/telegram_dispatch_claim.py"

CONSUME = """
import subprocess, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from video_channel_manager.telegram_dispatch_claim import consume_dispatch_claim

def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()

root = Path(sys.argv[2]); branch = "state/test-telegram"
claim = root / "content/telegram/test/.ledger.json.dispatch-claims/exact.json"
base = git(root, "rev-parse", "HEAD")
print(consume_dispatch_claim(root, branch, claim, "{\\"intent_id\\":\\"same-intent\\"}", base, git))
"""

RESULTS: list[tuple[str, bool, str]] = []


def make_repo(td: Path) -> Path:
    origin = td / "origin.git"
    origin.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    seed = td / "seed"
    seed.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=seed, check=True)
    subprocess.run(["git", "config", "user.email", "f@e.test"], cwd=seed, check=True)
    subprocess.run(["git", "config", "user.name", "fixture"], cwd=seed, check=True)
    subprocess.run(["git", "checkout", "-q", "-b", "state/test-telegram"], cwd=seed, check=True)
    (seed / "ledger.json").write_text("dispatching\n", encoding="utf-8")
    subprocess.run(["git", "add", "ledger.json"], cwd=seed, check=True)
    subprocess.run(["git", "commit", "-qm", "intent"], cwd=seed, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=seed, check=True)
    subprocess.run(["git", "push", "-q", "origin", "state/test-telegram"], cwd=seed, check=True)
    clone = td / "clone"
    subprocess.run(["git", "clone", "-q", "--branch", "state/test-telegram", str(origin), str(clone)], check=True)
    return clone.resolve()


def consume_in(src: str, root: Path) -> "subprocess.Popen[str]":
    """Consume the claim in a live process and leave it running for diagnosis."""
    script = root.parent / "consume.py"
    script.write_text(CONSUME, encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(script), src, str(root)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert proc.stdout is not None
    line = proc.stdout.readline().strip()
    if not line:
        proc.kill()
        raise SystemExit(f"consume failed: {proc.stderr.read()[:300]}")
    return proc


def scratch(original: bool) -> str:
    td = Path(tempfile.mkdtemp())
    scratch_src = td / "src"
    shutil.copytree(SRC, scratch_src)
    if original:
        text = subprocess.run(
            ["git", "-C", str(ROOT), "show", f"{BASE_SHA}:{REL}"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        (scratch_src / Path(REL).relative_to("src")).write_text(text, encoding="utf-8")
    return str(scratch_src)


def main() -> int:
    sys.path.insert(0, str(SRC))
    from video_channel_manager.telegram_dispatch_claim import describe_claim

    envelope = '{"intent_id":"same-intent"}'
    claim_rel = Path("content/telegram/test/.ledger.json.dispatch-claims/exact.json")

    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td))
        holder = consume_in(scratch(original=True), root)
        claim = root / claim_rel
        red = describe_claim(claim, envelope, resolve_pid=True)
        holder.kill()
        RESULTS.append(
            (
                "RED pre-remediation claim has no lease evidence",
                red["lease_present"] is False and red["verdict"] == "claim_without_lease",
                f"lease_present={red['lease_present']} verdict={red['verdict']}",
            )
        )

    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td))
        holder = consume_in(scratch(original=False), root)
        claim = root / claim_rel
        green = describe_claim(claim, envelope, resolve_pid=True)
        holder.kill()
        RESULTS.append(
            (
                "GREEN remediated claim resolves its live holder",
                green["lease_present"] is True
                and green["verdict"] == "live_claim"
                and green["resend_permitted"] is False,
                f"verdict={green['verdict']} pid={green['claim_pid']} alive={green['claim_pid_alive']}",
            )
        )

    with tempfile.TemporaryDirectory() as td:
        root = make_repo(Path(td))
        holder = consume_in(scratch(original=False), root)
        claim = root / claim_rel
        from video_channel_manager.telegram_dispatch_claim import claim_lease_document, claim_lease_path

        lease = claim_lease_path(claim)
        document = claim_lease_document(envelope)
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait(timeout=15)
        document["pid"] = child.pid
        import json

        lease.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
        stale = describe_claim(claim, envelope, resolve_pid=True)
        holder.kill()
        RESULTS.append(
            (
                "NEGATIVE CONTROL dead holder reported, resend still refused",
                stale["verdict"] == "stale_claim_proven_dead_holder" and stale["resend_permitted"] is False,
                f"verdict={stale['verdict']} pid={stale['claim_pid']}",
            )
        )

    failed = 0
    for name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<58}  {detail[:90]}")
        failed += 0 if ok else 1
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
