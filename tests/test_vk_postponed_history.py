"""Offline replay of archive validation only. No VK calls or external archives."""

import hashlib
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest
import yaml

from video_channel_manager import vk_postponed_history as history
from video_channel_manager.wave_engine.canonical import object_sha256

TODAY = date(2026, 12, 13)


def _payload(pin, start):
    operations = []
    for i in range(pin.accepted + pin.rejected + pin.not_attempted):
        n = start + i
        status = "succeeded" if i < pin.accepted else "failed" if i == pin.accepted else "not_attempted"
        evidence = {}
        if status == "succeeded":
            evidence = dict(
                status="scheduled_community_key",
                surface="postponed",
                source_id=f"quote-{n}",
                remote_id=f"-60805374_{n}",
                publish_date=1797066000 + n * 3600,
                readback={"status": "unavailable"},
                private="must-not-leak",
            )
        operations.append(
            dict(
                operation_id=f"{n:064x}",
                status=status,
                attempt_count=int(status != "not_attempted"),
                retry_safe=False,
                unknown_requires_reconciliation=False,
                evidence=evidence,
                error_kind="provider_rejected" if status == "failed" else None,
                error_message="must-not-leak" if status == "failed" else None,
            )
        )
    return dict(
        schema_name="video-manager.wave-result",
        schema_version=1,
        plan_self_digest="1" * 64,
        project=dict(project_key="lord-god-strength", owner_id=-60805374, community_id=60805374),
        source_snapshot_id="2" * 64,
        operation_set_digest="3" * 64,
        status="failed" if pin.rejected else "succeeded",
        operations=operations,
    )


def _fixtures(directory, monkeypatch, case="valid"):
    pins = []
    for i, pin in enumerate(history.ARCHIVES):
        path = directory / f"{pin.artifact}.zip"
        payload = _payload(pin, 1 + i * 100)
        if i == 0:
            rows = payload["operations"]
            receipt = rows[0]["evidence"]
            if case == "project":
                payload["project"] = dict(project_key="legendary-poet", community_id=235216998, owner_id=-235216998)
            if case == "owner":
                receipt["remote_id"] = "-235216998_1"
            if case == "time":
                receipt["publish_date"] = True
            if case == "injection":
                receipt["source_id"] = "foo\n::warning::bar"
            if case == "surface":
                receipt["surface"] = "published"
            if case == "unknown":
                receipt["readback"]["status"] = "other"
            if case == "missing":
                del receipt["source_id"]
            if case == "count":
                rows.pop()
            if case == "duplicate_op":
                rows[0]["operation_id"] = rows[1]["operation_id"]
            if case in ("source_id", "remote_id", "publish_date"):
                receipt[case] = rows[1]["evidence"][case]
        if i == 1 and case == "error":
            payload["operations"][0]["error_kind"] = "other"
        data = json.dumps(dict(payload, self_digest=object_sha256(payload)))
        if i == 0 and case == "digest":
            data = data.replace("quote-1", "another-1")
        if i == 0 and case == "duplicate_key":
            data = data.replace('"source_id":', '"source_id":"other","source_id":', 1)
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("../result.json" if i == 0 and case == "unsafe_path" else "dir/result.json", data)
            z.writestr("other/private.json", "must-not-leak")
            if i == 0 and case == "ambiguous":
                z.writestr("result.json", data)
        pins.append(pin._replace(digest=hashlib.sha256(path.read_bytes()).hexdigest()))
        if i == 0 and case == "absent":
            path.unlink()
        if i == 0 and case == "zip_hash":
            path.write_bytes(b"changed")
    monkeypatch.setattr(history, "ARCHIVES", tuple(pins))


def test_historical_acceptance_is_not_a_wall_census(tmp_path, monkeypatch):
    _fixtures(tmp_path, monkeypatch)
    report = history.review_history(tmp_path, today=TODAY)
    assert report["status"] == "historical_only"
    assert report["accepted_count"] == 57 and report["archived_readbacks"] == {"unavailable": 57}
    assert report["wall_visibility"] == "unknown" and not report["execution_authorized"]
    assert report["missing_apply_run"] == 40146004759
    assert [r["accepted"] for r in report["runs"]] == [25, 0, 1, 31]
    assert sum(r["provider_rejected"] for r in report["runs"]) == 2
    assert sum(r["not_attempted"] for r in report["runs"]) == 61
    assert set(report["slot_days"]) == {"elapsed", "today", "future"}
    assert "must-not-leak" not in json.dumps(report)
    assert len(list(tmp_path.iterdir())) == 4
    after = history.review_history(tmp_path, today=date(2027, 1, 1))
    assert after["slot_days"] == {"elapsed": 57} and after["accepted_count"] == 57


@pytest.mark.parametrize(
    "case",
    [
        "absent",
        "zip_hash",
        "ambiguous",
        "unsafe_path",
        "digest",
        "duplicate_key",
        "owner",
        "time",
        "injection",
        "surface",
        "unknown",
        "missing",
        "count",
        "duplicate_op",
        "source_id",
        "remote_id",
        "publish_date",
        "error",
        "project",
    ],
)
def test_incomplete_history_never_reports_zero_or_partial_total(tmp_path, monkeypatch, case):
    _fixtures(tmp_path, monkeypatch, case)
    report = history.review_history(tmp_path, today=TODAY)
    assert report["status"] == "reconcile_first"
    assert "accepted_count" not in report and "accepted" not in report
    assert report["wall_visibility"] == "unknown" and not report["execution_authorized"]


def test_workflow_reads_only_pinned_github_archives_outside_uploaded_artifacts():
    import re

    path = Path(".github/workflows/lordchrist-release-backlog.yml")
    steps = yaml.safe_load(path.read_text())["jobs"]["report"]["steps"]
    fetch = next(s for s in steps if "actions/artifacts/" in s.get("run", ""))
    command = fetch["run"]
    assert fetch["if"] == "github.ref == 'refs/heads/main'"
    assert set(re.findall(r"\b\d{11}\b", command)) == {str(pin.artifact) for pin in history.ARCHIVES}
    assert 'dir="$RUNNER_TEMP/vk-history"' in command and "unzip" not in command
    assert (
        '--vk-archive-dir "$RUNNER_TEMP/vk-history"'
        in next(s for s in steps if "--quiz-runs" in s.get("run", ""))["run"]
    )
    assert all("vk-history" not in str(s["with"]) for s in steps if "upload-artifact" in s.get("uses", ""))


def test_cli_does_not_use_historical_receipts_as_current_wall_evidence(tmp_path, monkeypatch, capsys):
    from scripts import lordchrist_telegraph_backlog as backlog

    _fixtures(tmp_path, monkeypatch)
    monkeypatch.setattr(backlog, "_state_commit", lambda root: pytest.fail("unexpected state lookup"))
    monkeypatch.setattr(backlog, "load_ledger_from_ref", lambda *args: {})
    monkeypatch.setattr(backlog, "summarize_channel_lanes", lambda *args, **kwargs: {})
    args = ["--vk-archive-dir", str(tmp_path), "--today", TODAY.isoformat(), "--ledger-ref", "offline", "--json"]
    assert backlog.main(args) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["vk_postponed_history"]["accepted_count"] == 57
    assert "vk_historical_accepted=57" in backlog.render(plan)
    (vk,) = (q for q in plan["queue_lifecycle"]["queues"] if q["platform"] == "vk")
    assert vk["published"] is None and vk["pending"] is None and vk["observed_state"] == "unavailable"
    plan.pop("vk_postponed_history")
    assert backlog.main(args[2:]) == 0
    assert json.loads(capsys.readouterr().out) == plan
    with pytest.raises(SystemExit, match="cannot overwrite"):
        backlog.main(args + ["--out", str(tmp_path / f"{history.ARCHIVES[0].artifact}.zip")])


def test_export_is_opt_in_and_reproducible_from_checks(tmp_path, monkeypatch):
    workflow = yaml.safe_load(Path(".github/workflows/lordchrist-release-backlog.yml").read_text())
    assert workflow[True]["workflow_dispatch"]["inputs"]["export_vk_acceptance"]["default"] is False
    step = next(s for s in workflow["jobs"]["report"]["steps"] if "export_acceptance" in s.get("run", ""))
    assert (
        step["if"]
        == "github.ref == 'refs/heads/main' && github.event_name == 'workflow_dispatch' && inputs.export_vk_acceptance"
    )
    assert "GH_TOKEN" not in str(step)
    archive = tmp_path / "vk-history"
    archive.mkdir()
    with pytest.raises(ValueError, match="no snapshot"):
        history.acceptance_snapshot(archive)
    _fixtures(archive, monkeypatch)
    out, notices = history.export_acceptance(archive)
    digest = hashlib.sha256(out).hexdigest()
    parts = []
    for i, line in enumerate(notices, 1):
        prefix = f"VK_ACCEPTANCE_V1 {digest} {i}/7 "
        assert line.startswith(prefix) and len(line) < 5000
        parts.append(json.loads(line.removeprefix(prefix)))
    assert len(parts) == 7
    rebuilt = dict(parts[0], accepted=[row for part in parts[1:] for row in part])
    assert out == (json.dumps(rebuilt, sort_keys=True, indent=2) + "\n").encode("ascii")
    assert rebuilt == history.acceptance_snapshot(archive)
    assert len(rebuilt["accepted"]) == 57 and not rebuilt["execution_authorized"]
    assert rebuilt["wall_visibility"] == "unknown" and rebuilt["missing_apply_run"] == 40146004759
    assert b"must-not-leak" not in out and b"slot_day" not in out
    assert [r["archive_sha256"] for r in rebuilt["runs"]] == [p.digest for p in history.ARCHIVES]


def test_retained_acceptance_matches_export_and_archive_inventory():
    path = Path(__file__).resolve().parents[1] / "docs/audits/2026-12-13-vk-postponed-acceptance-v1.json"
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "0ee34bf8f0e5d5945d96de012600d2dc61144570f57cc5924d687e0b0c36873c"
    snapshot = json.loads(raw)
    assert snapshot["execution_authorized"] is False
    assert snapshot["wall_visibility"] == "unknown"
    assert snapshot["missing_apply_run"] == 40146004759
    assert snapshot["owner_id"] == -60805374
    rows = snapshot["accepted"]
    assert len(rows) == 57
    for field in ("operation_id", "source_id", "remote_id", "scheduled_at"):
        assert len({row[field] for row in rows}) == len(rows)
    assert {row["archived_readback"] for row in rows} == {"unavailable"}
    for run, pin in zip(snapshot["runs"], history.ARCHIVES, strict=True):
        assert run["status"] == "validated"
        assert (run["run_id"], run["artifact_id"], run["archive_sha256"]) == (pin.run, pin.artifact, pin.digest)
        assert sum(row["run_id"] == pin.run for row in rows) == run["accepted"] == pin.accepted
        assert (run["provider_rejected"], run["not_attempted"]) == (pin.rejected, pin.not_attempted)
