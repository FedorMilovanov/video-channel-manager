"""FORTIS H09 verification: VK flood-control lock liveness.

RED   : a scratch tree with the pre-remediation `flood_control.py` steals the
        lock of a live holder once the file is older than the 30s grace.
GREEN : the remediated tree refuses to enter (TimeoutError) while the holder is
        alive, and reclaims the lock only when the recorded PID is provably dead.
NEGATIVE CONTROL: a lock whose PID is alive is never reclaimed; a lock whose PID
        is dead is reclaimed.

Usage:
    PYTHONPATH=src python docs/audits/vcm-omega-3/verify/fortis_h09_lock.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SRC = ROOT / "src"
# Branch base = the pre-remediation tree; RED is reproduced from this exact commit.
BASE_SHA = "0fd98ad1fc3ee7ab91d968da440d6dbdaece1c6f"
REL = "src/video_channel_manager/platforms/vk/flood_control.py"

HOLDER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate
gate = VkFloodControlGate(Path(sys.argv[2]), "alias")
with gate._mutation_lock():
    print("acquired", flush=True)
    time.sleep(30)
"""

RESULTS: list[tuple[str, bool, str]] = []


def run_probe(src: str) -> tuple[bool, str]:
    """Return (second_process_entered, detail) for a live holder."""
    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "data"
        script = Path(td) / "holder.py"
        script.write_text(HOLDER, encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(script), src, str(data)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        line = proc.stdout.readline().strip()
        if line != "acquired":
            proc.kill()
            return False, f"holder failed: {proc.stderr.read()[:200]}"
        time.sleep(0.4)
        lock = data / "vk" / "flood-control" / "alias.json.lock"
        old = time.time() - 120
        os.utime(lock, (old, old))
        probe = (
            "import sys, time\n"
            f"sys.path.insert(0, {src!r})\n"
            "from pathlib import Path\n"
            "from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate\n"
            f"gate = VkFloodControlGate(Path({str(data)!r}), 'alias')\n"
            "try:\n"
            "    with gate._mutation_lock(timeout_seconds=1.0):\n"
            "        print('ENTERED')\n"
            "except TimeoutError:\n"
            "    print('REFUSED')\n"
        )
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=30, check=False)
        proc.kill()
        out = result.stdout.strip()
        entered = "ENTERED" in out
        return entered, out or result.stderr.strip()[:200]


def scratch_with_original() -> str:
    td = tempfile.mkdtemp()
    scratch = Path(td) / "src"
    shutil.copytree(SRC, scratch)
    original = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{BASE_SHA}:{REL}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    (scratch / Path(REL).relative_to("src")).write_text(original, encoding="utf-8")
    return str(scratch)


def main() -> int:
    red_entered, red_detail = run_probe(scratch_with_original())
    RESULTS.append(("RED live-holder lock stolen by pre-remediation code", red_entered, red_detail))

    green_entered, green_detail = run_probe(str(SRC))
    RESULTS.append(("GREEN remediated code refuses a live holder", not green_entered, green_detail))

    # NEGATIVE CONTROL: dead PID is reclaimable, live PID is not.
    sys.path.insert(0, str(SRC))
    from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate

    with tempfile.TemporaryDirectory() as td:
        gate = VkFloodControlGate(Path(td), "alias")
        gate.lock_path.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait(timeout=15)
        gate.lock_path.write_text(
            f"{os.uname().nodename if hasattr(os, 'uname') else 'host'} {proc.pid} n\n", encoding="utf-8"
        )
        dead_reclaimed = gate._is_reclaimable_stale_lock(120.0)
        gate.lock_path.write_text(f"host {os.getpid()} n\n", encoding="utf-8")
        live_reclaimed = gate._is_reclaimable_stale_lock(120.0)
    RESULTS.append(("NEGATIVE CONTROL dead PID reclaimable", dead_reclaimed, f"pid={proc.pid}"))
    RESULTS.append(("NEGATIVE CONTROL live PID not reclaimable", not live_reclaimed, f"pid={os.getpid()}"))

    failed = 0
    for name, ok, detail in RESULTS:
        print(f"{'PASS' if ok else 'FAIL'}  {name:<58}  {detail[:90]}")
        failed += 0 if ok else 1
    print(f"\n{len(RESULTS) - failed}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
