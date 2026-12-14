"""No external services or live GitHub access in the ordinary test suite."""

from datetime import UTC, datetime
import re
import subprocess

import pytest
import yaml

import slot_watch_acceptance as smoke


def test_acceptance_is_read_only_and_pins_native_archives():
    workflow = smoke.watch.ROOT / ".github/workflows/slot-watch-acceptance.yml"
    text = workflow.read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    assert set(data[True]) == {"pull_request", "push"}
    assert data[True]["push"]["branches"] == ["main"]
    assert data[True]["push"]["paths"] == data[True]["pull_request"]["paths"]
    assert data["permissions"] == {"contents": "read"}
    assert "secrets." not in text and "github.token" not in text
    assert set(data["jobs"]) == {"local-delivery"}
    job = data["jobs"]["local-delivery"]
    assert "permissions" not in job and job["runs-on"] == "ubuntu-24.04"
    assert all("continue-on-error" not in step for step in job["steps"])
    assert re.findall(r"^          fetch (\w+) [\d.]+ [0-9a-f]{64} ", text, re.M) == [
        "prometheus",
        "alertmanager",
        "node_exporter",
    ]
    assert text.index("sha256sum --check --strict") < text.index("tar -xzf")
    assert 'promtool" check rules alerts.yml' in text and 'promtool" test rules alerts.test.yml' in text
    assert "python -B tests/slot_watch_acceptance.py" in text


def test_outage_samples_never_read_live_state_or_report_false_absence(monkeypatch):
    def forbid(*args, **kwargs):
        pytest.fail("live subprocess in synthetic observer")

    monkeypatch.setattr(subprocess, "run", forbid)
    outage, unavailable, empty, created, closed = smoke.samples()
    assert outage["status"] == "snapshot_unavailable" and "lanes" not in outage
    for report, risk in [
        (unavailable, "coverage_unknown"),
        (empty, "no_creation"),
        (created, "run_unconfirmed"),
        (closed, None),
    ]:
        report["observed_at"] = datetime.now(UTC).isoformat()
        lines = smoke.metrics.render(report).splitlines()
        assert [x for x in lines if "last_hour_" in x and x.endswith(" 1")] == (
            [f'vcm_slot_last_hour_{risk}{{lane="quiz"}} 1'] if risk else []
        )
        assert f'vcm_slot_evidence_unknown{{lane="quiz"}} {int(report is unavailable)}' in lines
        assert f'vcm_slot_attention_required{{lane="quiz"}} {int(report is not closed)}' in lines


def test_accelerated_copy_only_scales_cadence_and_hold():
    original = (smoke.OPS / "alerts.yml").read_text()
    group = yaml.safe_load(original)["groups"][0]
    group["interval"] = "2s"
    observer = next(rule for rule in group["rules"] if rule["alert"] == "VcmSlotObserverMissing")
    observer["for"] = "4s"
    assert yaml.safe_load(smoke.accelerated_rules(original)) == {"groups": [group]}
    for changed in (original.replace("for: 2m", "for: 2ms"), original + "for: 2m\n"):
        with pytest.raises(ValueError, match="cadence"):
            smoke.accelerated_rules(changed)


def test_observer_faults_restore_each_lane_without_changing_slot_evidence(tmp_path):
    healthy = list(smoke.samples())[-1]
    healthy["observed_at"] = datetime.now(UTC).isoformat()
    smoke.metrics.publish_snapshot(tmp_path, healthy)
    path = tmp_path / smoke.metrics.FILENAME
    baseline = path.read_text().splitlines()
    faults = smoke.observer_faults(tmp_path, healthy)
    for fault in ("missing", "stale", "future"):
        for status in ("firing", "resolved"):
            assert next(faults) == (fault, {("VcmSlotObserverMissing", lane, status) for lane in ("quiz", "quote")})
            if (fault, status) == ("missing", "firing"):
                assert not path.exists()
                continue
            rows = path.read_text().splitlines()
            assert len(rows) == len(baseline) == 18
            for line, reference in zip(rows, baseline, strict=True):
                if line.startswith("vcm_slot_observed_timestamp_seconds"):
                    age = datetime.now(UTC).timestamp() - int(line.split()[-1])
                    if status == "resolved":
                        assert 0 <= age < 10
                    elif fault == "stale":
                        assert age > 2100
                    else:
                        assert age < -60
                else:
                    assert line == reference
    assert list(faults) == []


def test_webhook_does_not_reuse_notifications_across_faults():
    class Server:
        def __init__(self):
            self.events = {("VcmSlotObserverMissing", "quiz", "firing")}

        def handle_request(self):
            self.events.add(("VcmSlotObserverMissing", "quote", "firing"))

    server = Server()
    expected = {("VcmSlotObserverMissing", lane, "firing") for lane in ("quiz", "quote")}
    smoke.wait_for(server, [], expected)
    assert not server.events
    server.events.add(("VcmSlotObserverMissing", "quote", "resolved"))
    with pytest.raises(RuntimeError, match="unexpected webhook"):
        smoke.wait_for(server, [], expected)


def _workflow_paths() -> list[str]:
    workflow = smoke.watch.ROOT / ".github/workflows/slot-watch-acceptance.yml"
    return yaml.safe_load(workflow.read_text(encoding="utf-8"))[True]["pull_request"]["paths"]


def _matches(path: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        if pattern.endswith("/**"):
            if path.startswith(pattern[:-2]):
                return True
        elif pattern.endswith("_*.py"):
            prefix = pattern[:-5]
            if path.startswith(prefix) and path.endswith(".py") and "/" not in path[len(prefix) :]:
                return True
        elif path == pattern:
            return True
    return False


def _observer_import_closure() -> set[str]:
    """Repo paths of scripts.lordchrist_slot_* and everything they import, per importer."""
    import ast
    from pathlib import Path

    root = smoke.watch.ROOT

    def dotted(p: Path) -> str:
        parts = list(p.relative_to(root).parts)
        if parts[0] == "src":
            parts = parts[1:]
        return ".".join(parts[:-1])

    def resolve(module: str) -> Path | None:
        for base in ("src/", ""):
            candidate = root / (base + module.replace(".", "/") + ".py")
            if candidate.is_file():
                return candidate
            package = root / base / module.replace(".", "/") / "__init__.py"
            if package.is_file():
                return package
        return None

    def imported_paths(p: Path) -> set[str]:
        tree = ast.parse(p.read_text(encoding="utf-8"))
        pkg = dotted(p)
        names: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = node.module or ""
                if node.level:
                    base = pkg.split(".")[: max(0, len(pkg.split(".")) - (node.level - 1))]
                    prefix = ".".join(base + ([node.module] if node.module else []))
                names.add(prefix)
                names.update(f"{prefix}.{a.name}" for a in node.names if a.name != "*")
        return {
            resolve(n).relative_to(root).as_posix()
            for n in names
            if n.startswith(("video_channel_manager", "scripts")) and resolve(n)
        }

    seen: set[str] = set()
    todo = [root / "scripts/lordchrist_slot_watch.py", root / "scripts/lordchrist_slot_metrics.py"]
    while todo:
        p = todo.pop()
        key = p.relative_to(root).as_posix()
        if key in seen:
            continue
        seen.add(key)
        todo.extend(root / dep for dep in imported_paths(p))
    return seen


def test_the_acceptance_filter_covers_the_observers_import_closure() -> None:
    """A dependency change must trigger the workflow that proves the observer still samples.

    The filter watches `scripts/lordchrist_slot_*.py` and `ops/**`, but the observer imports
    package modules under `src/` — including `telegram_evidence.parse_evidence`, which changed
    in 3ebe0aa without this workflow running. Assert the closure is covered, and fail when a
    new import lands outside it.
    """
    closure = _observer_import_closure()
    patterns = _workflow_paths()
    uncovered = sorted(path for path in closure if not _matches(path, patterns))
    assert uncovered == [], (
        "the observer depends on files the acceptance workflow does not watch: "
        f"{uncovered}. Add them to the `paths` filter or the workflow will not run when they change."
    )
