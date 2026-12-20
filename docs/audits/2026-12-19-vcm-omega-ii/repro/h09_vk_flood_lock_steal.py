"""H09 RED/GREEN repro: VK flood-control lock must not be stolen from a live process.

Run with the workspace src on PYTHONPATH to observe the defect (RED).
Run with a patched src tree to observe the fix (GREEN).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = os.environ.get("VCM_AUDIT_SRC", "src")

HOLDER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate
gate = VkFloodControlGate(Path(sys.argv[2]), "alias")
with gate._mutation_lock():
    print("holder-acquired", flush=True)
    time.sleep(60)
"""


def main() -> int:
    sys.path.insert(0, SRC)
    from video_channel_manager.platforms.vk.flood_control import VkFloodControlGate

    with tempfile.TemporaryDirectory() as td:
        data = Path(td) / "data"
        gate = VkFloodControlGate(data, "alias")
        proc = subprocess.Popen(
            [sys.executable, "-c", HOLDER, SRC, str(data)],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert proc.stdout is not None
        print("holder:", proc.stdout.readline().strip())
        time.sleep(0.5)
        # A runner that stalled >30s inside its critical section. Its PID is alive.
        old = time.time() - 45
        os.utime(gate.lock_path, (old, old))
        try:
            with gate._mutation_lock(timeout_seconds=5.0):
                print("SECOND PROCESS ENTERED while holder alive:", proc.poll() is None)
        except TimeoutError as exc:
            print("second process refused:", exc)
        finally:
            proc.kill()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
