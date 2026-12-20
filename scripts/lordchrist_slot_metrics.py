"""Optional external observer: export a single read-only sample to node_exporter."""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path

from scripts import lordchrist_slot_watch as watch

DIRECTORY = Path("/var/lib/vcm-slot-watch")
FILENAME = "vcm_slot_watch.prom"


def render(report: dict) -> str:
    """Fixed series only: no GitHub strings, publication IDs or errors as labels."""
    observed = datetime.fromisoformat(report["observed_at"])
    if observed.utcoffset() is None:
        raise ValueError("observation timestamp must have a timezone")
    lines = []
    for lane in watch.WORKFLOWS:
        row = report.get("lanes", {}).get(lane, {"status": "unknown"})
        # A lane may be overdue even if GitHub did not return a complete run inventory.
        values = {
            "observed_timestamp_seconds": int(observed.timestamp()),
            "attention_required": int(watch.needs_attention(row)),
            # Use the ledger-backed window decision, not scrape time or the existence of a run.
            "expired_pending": int(row["status"] == "expired_pending"),
            "evidence_unknown": int(watch.incomplete(row)),
            "no_creation_observed": int(row.get("coverage") == "no_creation_observed"),
        }
        # Do not infer a run from a zero absence gauge or advance the clock at scrape time.
        for risk in watch.LAST_HOUR_RISKS.values():
            values[f"last_hour_{risk}"] = int(row.get("last_hour_risk") == risk)
        # Missing evidence is not an empty queue. Omit the gauge in this case.
        remaining = row.get("stock", {}).get("remaining")
        if lane == "quote" and type(remaining) is int and remaining >= 0:
            values["stock_remaining"] = remaining
        if lane == "quiz" and "recovery" in row:
            values["recovery_open"] = len(row["recovery"]["items"])
        for name, value in values.items():
            lines.append(f'vcm_slot_{name}{{lane="{lane}"}} {value}\n')
    return "".join(lines)


def publish_snapshot(directory: Path, report: dict) -> None:
    """Atomic replacement on the same filesystem. Failed samples must not refresh old bytes."""
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError("dedicated local metrics directory required")
    text = render(report)
    with tempfile.TemporaryDirectory(dir=directory, prefix=".sample-") as staging:
        temporary = Path(staging) / "snapshot"
        with temporary.open("xb") as stream:
            stream.write(text.encode("ascii"))
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o644)
        temporary.replace(directory / FILENAME)


def main() -> None:
    report = watch.sample()
    publish_snapshot(DIRECTORY, report)
    # The service tracks successful collection. Alerts are based on the gauges,
    # not on the exit status of this exporter or the mtime of the file.
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
