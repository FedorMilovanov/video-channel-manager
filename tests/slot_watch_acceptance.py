"""Bounded loopback smoke test on a disposable Linux runner, never a deployed observer."""

from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from scripts import lordchrist_slot_metrics as metrics
from scripts import lordchrist_slot_watch as watch

HOST = "127.0.0.1"
OPS = watch.ROOT / "ops/lordchrist-slot-watch"


def samples():
    """Use the real error handling and window classifier, but no git, gh, credentials or provider."""
    with patch.object(watch, "_get", side_effect=TimeoutError("synthetic outage")):
        outage = watch.sample()
    yield outage
    # Drive the classifier with a fixed S04 clock; the scrape heartbeat uses real time.
    start = datetime(2026, 12, 13, 10, tzinfo=UTC)
    name, wid = watch.WORKFLOWS["quiz"]
    run = dict(
        id=1,
        workflow_id=wid,
        path=f".github/workflows/{name}",
        head_branch="main",
        event="schedule",
        repository={"full_name": watch.REPO},
        run_attempt=1,
        created_at=start.isoformat(),
        conclusion="success",
    )
    quote = {"status": "daily_budget_closed", "stock": {"remaining": 10}}
    for rows in (None, [], [run]):
        with patch.object(
            watch,
            "_get",
            side_effect=TimeoutError() if rows is None else None,
            return_value=json.dumps({"workflow_runs": rows, "total_count": len(rows or [])}),
        ):
            quiz = watch._window_signal(
                "quiz", start, start + timedelta(hours=6), start + timedelta(hours=5, minutes=30)
            )
        yield {"lanes": {"quote": quote, "quiz": dict(quiz, recovery={"items": []})}}
    yield {"lanes": {"quote": quote, "quiz": {"status": "published", "recovery": {"items": []}}}}


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/test":
            self.send_error(404)
            return
        message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if message["receiver"] != "loopback" or message["version"] != "4" or message["truncatedAlerts"]:
            self.send_error(400)
            return
        for alert in message["alerts"]:
            labels = alert["labels"]
            name = labels["alertname"]
            severity = "warning" if name in {"VcmSlotNeedsReview", "VcmSlotEvidenceUnknown"} else "critical"
            if (
                labels["job"] != "vcm-slot-watch"
                or labels["severity"] != severity
                or not alert["annotations"]["summary"]
            ):
                self.send_error(400)
                return
            self.server.events.add((name, labels["lane"], alert["status"]))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


@contextmanager
def service(work, tool, *args):
    with subprocess.Popen([tool, *args], cwd=work, env={"HOME": str(work)}) as child:
        try:
            yield child
        finally:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()


def wait_for(server, children, expected):
    deadline = time.monotonic() + 90
    while not expected <= server.events:
        if any(proc.poll() is not None for proc in children):
            raise RuntimeError("monitor process exited before delivery")
        if time.monotonic() >= deadline:
            raise TimeoutError(f"missing webhook events: {expected - server.events}; observed {server.events}")
        server.handle_request()
        if server.events - expected:
            raise RuntimeError(f"unexpected webhook events: {server.events - expected}")
    print(f"::notice title=Slot test::Loopback confirmed {sorted(expected)}", flush=True)


def exercise(tools, work, server):
    # Distinct ephemeral ports on the disposable host. Do not use default service ports.
    with ExitStack() as ports:
        addresses = []
        for _ in range(3):
            sock = ports.enter_context(socket.socket())
            sock.bind((HOST, 0))
            addresses.append(f"{HOST}:{sock.getsockname()[1]}")
        node, manager, prom = addresses
    collector = work / "metrics"
    collector.mkdir()
    rules = (OPS / "alerts.yml").read_text(encoding="utf-8")
    if rules.count("interval: 1m") != 1:
        raise ValueError("review evaluation cadence")
    (work / "rules.yml").write_text(rules.replace("interval: 1m", "interval: 2s"), encoding="utf-8")
    (work / "prom.yml").write_text(
        json.dumps(
            {
                "global": {"scrape_interval": "1s", "scrape_timeout": "1s", "evaluation_interval": "2s"},
                "rule_files": ["rules.yml"],
                "scrape_configs": [{"job_name": "vcm-slot-watch", "static_configs": [{"targets": [node]}]}],
                "alerting": {"alertmanagers": [{"static_configs": [{"targets": [manager]}]}]},
            }
        )
    )
    (work / "am.yml").write_text(
        json.dumps(
            {
                "route": {
                    "receiver": "loopback",
                    "group_by": ["alertname", "lane"],
                    "group_wait": "1s",
                    "group_interval": "1s",
                },
                "receivers": [
                    {
                        "name": "loopback",
                        "webhook_configs": [{"url": f"http://{HOST}:{server.server_port}/test", "send_resolved": True}],
                    }
                ],
            }
        )
    )
    subprocess.run([tools / "amtool", "check-config", "am.yml"], cwd=work, check=True)
    subprocess.run([tools / "promtool", "check", "config", "prom.yml"], cwd=work, check=True)
    phases = [
        {("VcmSlotEvidenceUnknown", "quote", "firing"), ("VcmSlotEvidenceUnknown", "quiz", "firing")},
        {
            ("VcmSlotEvidenceUnknown", "quote", "resolved"),
            ("VcmSlotCoverageUnknown", "quiz", "firing"),
            ("VcmSlotNeedsReview", "quiz", "firing"),
        },
        {
            ("VcmSlotEvidenceUnknown", "quiz", "resolved"),
            ("VcmSlotCoverageUnknown", "quiz", "resolved"),
            ("VcmSlotNoCreation", "quiz", "firing"),
        },
        {("VcmSlotNoCreation", "quiz", "resolved"), ("VcmSlotRunUnconfirmed", "quiz", "firing")},
        {("VcmSlotRunUnconfirmed", "quiz", "resolved"), ("VcmSlotNeedsReview", "quiz", "resolved")},
    ]
    server.timeout = 0.5
    server.events = set()
    with ExitStack() as stack:
        children = []
        for report, expected in zip(samples(), phases, strict=True):
            report["observed_at"] = datetime.now(UTC).isoformat()
            metrics.publish_snapshot(collector, report)
            if not children:
                for binary, addr, flags in [
                    (
                        "node_exporter",
                        node,
                        [
                            "--collector.disable-defaults",
                            "--collector.textfile",
                            f"--collector.textfile.directory={collector}",
                        ],
                    ),
                    ("alertmanager", manager, ["--config.file=am.yml", "--cluster.listen-address="]),
                    ("prometheus", prom, ["--config.file=prom.yml"]),
                ]:
                    children.append(
                        stack.enter_context(service(work, tools / binary, f"--web.listen-address={addr}", *flags))
                    )
            wait_for(server, children, expected)
            server.events.clear()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder, HTTPServer((HOST, 0), Receiver) as receiver:
        exercise(Path(sys.argv[1]).resolve(), Path(folder), receiver)
