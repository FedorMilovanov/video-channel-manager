"""H12 negative control: a consumed dispatch claim refuses a second process.

Runs against the *pre-remediation* `consume_dispatch_claim` (one-shot claim).
The remediated implementation is exercised by
`docs/audits/vcm-omega-3/verify/fortis_h12_claim.py`.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, "src")

from video_channel_manager.telegram_dispatch_claim import consume_dispatch_claim

ENVELOPE = '{"intent_id":"protected-git-v1-abc"}'


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def main() -> int:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory) / "state"
        root.mkdir()
        remote = Path(directory) / "remote.git"
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "a@b")
        git(root, "config", "user.name", "a")
        (root / "seed.json").write_text("{}", encoding="utf-8")
        git(root, "add", "-A")
        git(root, "commit", "-qm", "init")
        subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
        git(root, "remote", "add", "origin", str(remote))
        base = git(root, "rev-parse", "HEAD")
        git(root, "push", "-q", "origin", f"{base}:refs/heads/state/x")

        commit = consume_dispatch_claim(root, "state/x", root / "claim.json", ENVELOPE, base, git)
        print("winner committed claim:", commit[:10])

        clone = Path(directory) / "clone2"
        subprocess.run(["git", "clone", "-q", str(remote), str(clone)], check=True)
        git(clone, "fetch", "-q", "origin", "state/x")
        git(clone, "checkout", "-q", "FETCH_HEAD")
        git(clone, "config", "user.email", "a@b")
        git(clone, "config", "user.name", "a")
        base2 = git(clone, "rev-parse", "HEAD")

        try:
            consume_dispatch_claim(clone, "state/x", clone / "claim.json", ENVELOPE, base2, git)
        except ValueError as exc:
            print("second process refused:", exc)
        else:
            print("SECOND PROCESS WON -> duplicate send possible")
            return 1

        remote_head = git(root, "ls-remote", "origin", "refs/heads/state/x").split()[0]
        print("remote ref:", remote_head[:10])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
