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
