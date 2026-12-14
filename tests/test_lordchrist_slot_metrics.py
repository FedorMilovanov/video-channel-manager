"""External clock contract: fixtures only; never enable the timer or contact a provider."""

from datetime import datetime
import json
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts import lordchrist_slot_metrics as metrics

OPS = metrics.watch.ROOT / "ops/lordchrist-slot-watch"
STAMP = "2026-12-13T14:35:00+03:00"


def _values(report):
    text = metrics.render(report)
    assert text.endswith("\n") and len(text.splitlines()) == 16
    values = {}
    for line in text.splitlines():
        name, value = line.split()
        values[name] = int(value)
    assert len(values) == 16
    return values


@pytest.mark.parametrize(
    "status,coverage,attention,unknown,no_creation",
    [
        ("grace", None, 0, 0, 0),
        ("not_due", None, 0, 0, 0),
        ("complete", None, 0, 0, 0),
        ("daily_budget_closed", None, 0, 0, 0),
        ("published", None, 0, 0, 0),
        ("blocked", None, 1, 0, 0),
        ("skipped", None, 1, 0, 0),
        ("unknown", None, 0, 1, 0),
        ("pending_without_receipt", "no_creation_observed", 1, 0, 1),
        ("pending_without_receipt", "created_in_window", 1, 0, 0),
        ("expired_pending", "unknown", 1, 1, 0),
    ],
)
def test_metrics_dont_confuse_health_with_collection(status, coverage, attention, unknown, no_creation):
    lane = {"status": status, "coverage": coverage, "publication_id": "untrusted\nexternal 123", "run_ids": [77777]}
    report = {"observed_at": STAMP, "lanes": {"quote": lane, "quiz": {"status": "not_due"}}}
    values = _values(report)
    assert values['vcm_slot_observed_timestamp_seconds{lane="quote"}'] == int(datetime.fromisoformat(STAMP).timestamp())
    assert values['vcm_slot_attention_required{lane="quote"}'] == attention
    assert values['vcm_slot_expired_pending{lane="quote"}'] == int(status == "expired_pending")
    assert values['vcm_slot_expired_pending{lane="quiz"}'] == 0
    assert values['vcm_slot_evidence_unknown{lane="quote"}'] == unknown
    assert values['vcm_slot_no_creation_observed{lane="quote"}'] == no_creation
    assert values['vcm_slot_attention_required{lane="quiz"}'] == 0
    assert "untrusted" not in metrics.render(report) and "77777" not in metrics.render(report)


def test_unavailable_snapshot_replaces_previous_sample_without_false_absence(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(metrics, "DIRECTORY", tmp_path)
    monkeypatch.setattr(metrics.watch, "_check_main", lambda: (_ for _ in ()).throw(ValueError("not public")))
    dest = tmp_path / metrics.FILENAME
    dest.write_text("old")
    metrics.main()
    output = capsys.readouterr().out
    assert "not public" not in output
    report = json.loads(output)
    assert report["status"] == "snapshot_unavailable"
    assert dest.read_text() == metrics.render(report)
    for lane in ("quote", "quiz"):
        assert f'vcm_slot_evidence_unknown{{lane="{lane}"}} 1' in dest.read_text()
        assert f'vcm_slot_no_creation_observed{{lane="{lane}"}} 0' in dest.read_text()


def test_failed_replace_keeps_prior_heartbeat_and_no_partial_files(tmp_path, monkeypatch):
    dest = tmp_path / metrics.FILENAME
    dest.write_text("last good sample")

    def refuse(source, target):
        assert source.parent.parent == tmp_path and source.suffix != ".prom"
        assert source.read_text().endswith("\n") and target == dest
        assert dest.read_text() == "last good sample"
        raise OSError("fixture")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(OSError, match="fixture"):
        metrics.publish_snapshot(tmp_path, {"observed_at": STAMP})
    assert list(tmp_path.iterdir()) == [dest] and dest.read_text() == "last good sample"


def test_refuse_linked_directory_and_naive_clock(tmp_path):
    link = tmp_path / "linked"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="directory"):
        metrics.publish_snapshot(link, {"observed_at": STAMP})
    with pytest.raises(ValueError, match="timezone"):
        metrics.publish_snapshot(tmp_path, {"observed_at": "2026-12-13T00:00:00"})
    assert not (tmp_path / metrics.FILENAME).exists()


def test_service_invokes_only_exporter_and_does_not_echo_credentials(tmp_path):
    service = (OPS / "vcm-slot-watch.service").read_text()
    line = next(s for s in service.splitlines() if s.startswith("ExecStart="))
    command = shlex.split(line.removeprefix("ExecStart=:"))
    assert command[:2] == ["/bin/sh", "-ec"]
    assert command[2].endswith("exec /opt/vcm-slot-watch/venv/bin/python -B -m scripts.lordchrist_slot_metrics")
    binary = tmp_path / "python"
    binary.write_text('#!/bin/sh\ntest "$GH_TOKEN" = "fixture only" || exit 3\necho called\n')
    binary.chmod(0o700)
    command[2] = command[2].replace("/opt/vcm-slot-watch/venv/bin/python", str(binary))
    for credential in ("", "fixture only"):
        (tmp_path / "github-read").write_text(credential)
        result = subprocess.run(
            command,
            env={"PATH": "/usr/bin:/bin", "CREDENTIALS_DIRECTORY": str(tmp_path)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert (result.returncode == 0) == bool(credential)
        assert result.stdout == ("called\n" if credential else "") and not result.stderr
    assert "ProtectSystem=strict" in service and "User=vcm-slot-watch" in service
    assert "OnCalendar=*-*-* *:00/15:00 UTC" in (OPS / "vcm-slot-watch.timer").read_text()


def test_independent_rules_cover_first_absence_stale_and_future_clock():
    group = yaml.safe_load((OPS / "alerts.yml").read_text())["groups"][0]
    rules = {r["alert"]: r["expr"] for r in group["rules"]}
    missing = rules["VcmSlotObserverMissing"]
    for lane in metrics.watch.WORKFLOWS:
        assert f'absent(vcm_slot_observed_timestamp_seconds{{job="vcm-slot-watch",lane="{lane}"}})' in missing
    assert (
        "time() - vcm_slot_observed_timestamp_seconds" in missing and "> 2100" in missing and "> time() + 60" in missing
    )
    assert 'vcm_slot_evidence_unknown{job="vcm-slot-watch"} == 1' in rules["VcmSlotEvidenceUnknown"]
    assert 'unless vcm_slot_recovery_open{job="vcm-slot-watch",lane="quiz"}' in rules["VcmSlotEvidenceUnknown"]
    expired = 'vcm_slot_expired_pending{job="vcm-slot-watch"} == 1'
    assert rules["VcmSlotExpiredPending"] == expired
    assert rules["VcmSlotNeedsReview"].splitlines() == [
        '(vcm_slot_attention_required{job="vcm-slot-watch"} == 1)',
        f"unless ({expired})",
    ]


def test_promtool_expected_notifications_match_operator_rules():
    # Offline contract check only. The time series are evaluated by promtool at acceptance.
    group = yaml.safe_load((OPS / "alerts.yml").read_text())["groups"][0]
    rules = {rule["alert"]: rule for rule in group["rules"]}
    fixtures = yaml.safe_load((OPS / "alerts.test.yml").read_text())
    assert fixtures["rule_files"] == ["alerts.yml"] and fixtures["evaluation_interval"] == group["interval"]
    assert rules["VcmSlotObserverMissing"]["for"] == "2m"
    assert rules["VcmSlotExpiredPending"]["labels"]["severity"] == "critical"
    for case in fixtures["tests"]:
        for check in case["alert_rule_test"]:
            rule = rules[check["alertname"]]
            for alert in check["exp_alerts"]:
                labels = alert["exp_labels"]
                assert labels["severity"] == rule["labels"]["severity"]
                assert labels["lane"] in metrics.watch.WORKFLOWS
                assert labels["job"] == "vcm-slot-watch"
                assert alert["exp_annotations"]["summary"] == rule["annotations"]["summary"].replace(
                    "{{ $labels.lane }}", labels["lane"]
                ).replace("{{ $value }}", "2")


@pytest.mark.parametrize("remaining", [0, 6, 7, 8, None])
def test_quote_stock_is_separate_from_daily_budget_and_unknown_is_not_zero(remaining):
    stock = {"status": "unknown"} if remaining is None else {"remaining": remaining}
    text = metrics.render({"observed_at": STAMP, "lanes": {"quote": {"status": "daily_budget_closed", "stock": stock}}})
    assert 'vcm_slot_attention_required{lane="quote"} 0\n' in text
    if remaining is None:
        assert "stock_remaining" not in text and 'vcm_slot_evidence_unknown{lane="quote"} 1' in text
    else:
        assert f'vcm_slot_stock_remaining{{lane="quote"}} {remaining}\n' in text
    rules = yaml.safe_load((OPS / "alerts.yml").read_text())["groups"][0]["rules"]
    rule = next(r for r in rules if r["alert"] == "VcmQuoteStockLow")
    assert (
        rule["expr"]
        == f'vcm_slot_stock_remaining{{job="vcm-slot-watch",lane="quote"}} <= {metrics.watch.QUOTE_REVIEW_THRESHOLD}'
    )


@pytest.mark.parametrize(
    "risk,alert",
    [
        ("no_creation", "VcmSlotNoCreation"),
        ("run_unconfirmed", "VcmSlotRunUnconfirmed"),
        ("coverage_unknown", "VcmSlotCoverageUnknown"),
    ],
)
def test_last_hour_alert_uses_positive_evidence_only(risk, alert):
    rules = yaml.safe_load((OPS / "alerts.yml").read_text())["groups"][0]["rules"]
    (rule,) = [r for r in rules if r["alert"] == alert]
    assert rule["expr"] == f'vcm_slot_last_hour_{risk}{{job="vcm-slot-watch"}} == 1'
    fallback = next(r for r in rules if r["alert"] == "VcmSlotEvidenceUnknown")
    assert rule["expr"].removesuffix(" == 1") in fallback["expr"]
    assert rule["labels"]["severity"] == "critical" and "for" not in rule
    assert "Не повторять" in rule["annotations"]["summary"]
    # Missing snapshot and unrelated alarms cannot imply last-hour coverage.
    for lanes in (
        {},
        {
            "quote": {"status": "blocked"},
            "quiz": {"status": "published", "recovery": {"items": [{"next_action": "review_missed_slot"}]}},
        },
    ):
        text = metrics.render({"observed_at": STAMP, "lanes": lanes})
        for lane in ("quote", "quiz"):
            assert f'vcm_slot_last_hour_{risk}{{lane="{lane}"}} 0\n' in text
