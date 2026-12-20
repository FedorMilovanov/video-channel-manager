"""Recompute the closed December window counts from the frozen audit, not from live services."""

from collections import Counter
import csv
from datetime import UTC, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re

import pytest

from scripts import lordchrist_slot_watch as watch

SNAPSHOT = Path(__file__).resolve().parents[1] / "docs/audits/2026-12-14-lordchrist-delivery.csv"


@pytest.fixture(scope="module")
def runs():
    raw = SNAPSHOT.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "2ed903d48acdc18ccd19330854755ad5c10967204491d6fd096da6de761e6752"
    return list(csv.DictReader(raw.decode("ascii").splitlines()))


def test_inventory_includes_unsuccessful_and_non_schedule_events(runs):
    assert len(runs) == len({r["run_id"] for r in runs}) == 140
    assert all(r["attempt"] == "1" and re.fullmatch("[a-f0-9]{40}", r["head_sha"]) for r in runs)
    for lane, numbers in [("quote", range(53, 140)), ("quiz", range(3, 56))]:
        assert sorted(int(r["number"]) for r in runs if r["lane"] == lane) == list(numbers)
    assert Counter(r["event"] for r in runs) == {"schedule": 133, "push": 2, "workflow_dispatch": 5}
    scheduled = [r for r in runs if r["event"] == "schedule"]
    assert Counter(r["result"] for r in scheduled) == {"success": 122, "failure": 11}
    assert Counter(r["classification"] for r in scheduled) == {
        "published_verified": 17,
        "not_open": 29,
        "already_verified": 29,
        "not_due": 25,
        "writer_skipped": 20,
        "expired_before_dispatch": 2,
        "ci_gate_failed": 10,
        "main_gate_failed": 1,
    }


def test_receipts_not_inferred_from_green_jobs(runs):
    sent = [r for r in runs if r["classification"] == "published_verified"]
    assert len({r["message_id"] for r in sent}) == len({r["publication_id"] for r in sent}) == 17
    assert len({r["outcome_blob"] for r in sent}) == 17
    for r in runs:
        if r["classification"] == "published_verified":
            assert r["event"] == "schedule" and r["writer_result"] == r["send_step"] == r["result"] == "success"
            assert r["publication_id"].startswith("lordchrist-") and int(r["message_id"]) > 0
            assert re.fullmatch("[a-f0-9]{40}", r["outcome_blob"])
            times = [
                datetime.fromisoformat(r[k])
                for k in ("created", "started", "writer_start", "prepared", "published", "last_job_end")
            ]
            assert times == sorted(times) and (times[4] - times[2]).total_seconds() < 38
        else:
            assert r["send_step"] in ("skipped", "")
            assert not any(r[k] for k in ("prepared", "published", "message_id", "outcome_blob"))
    skipped = {r["run_id"]: r["publication_id"] for r in runs if r["skip_commit"]}
    assert skipped == {
        "46703843619": "lordchrist-quiz-s04-melchizedek-greater",
        "48826094758": "lordchrist-quiz-s04-one-sacrifice",
    }


@pytest.mark.parametrize(
    "lane,start,end,days,empty",
    [
        ("quote", 7, 18, range(1, 14), {2}),
        ("quiz", 10, 16, range(1, 14, 2), {1, 11}),
    ],
)
def test_no_observed_schedule_interval_intersects_the_three_gaps(runs, lane, start, end, days, empty):
    relevant = [r for r in runs if r["event"] == "schedule" and r["lane"] == lane]
    for day in days:
        lo = datetime(2026, 12, day, start, tzinfo=UTC)
        hi = lo.replace(hour=end)
        # Count even a job created before opening that finished inside the window.
        overlapping = [
            r
            for r in relevant
            if datetime.fromisoformat(r["created"]) < hi and datetime.fromisoformat(r["last_job_end"]) >= lo
        ]
        if day in empty:
            assert not overlapping
        else:
            (receipt,) = [r for r in overlapping if r["message_id"]]
            assert lo <= datetime.fromisoformat(receipt["published"]) < hi


def test_classification_taxonomy_is_total_and_each_label_is_falsifiable(runs):
    """Every run carries one label, and each label constrains the columns it names.

    The row-level assertions above only cover `published_verified` and its complement. This
    pins the rest of the taxonomy so a re-extraction that silently relabels, say, an
    unstarted job as `writer_skipped` fails here instead of padding a count.
    """
    known = {
        "published_verified",
        "already_verified",
        "not_open",
        "not_due",
        "writer_skipped",
        "ci_gate_failed",
        "main_gate_failed",
        "expired_before_dispatch",
        "validation",
        "rebind",
        "no_jobs",
    }
    assert {r["classification"] for r in runs} == known

    # No job in the API means no job columns at all -- not an inference about the provider.
    for r in runs:
        if r["classification"] == "no_jobs":
            assert all(
                not r[k]
                for k in ("admission_job", "writer_job", "writer_start", "writer_result", "send_step", "last_job_end")
            )

    # A skipped writer never started, and only an expired dispatch is skipped rather than
    # reporting a result.
    for r in runs:
        if r["classification"] == "writer_skipped":
            assert r["writer_result"] == "skipped" and r["writer_start"] == r["send_step"] == ""
        if r["classification"] == "expired_before_dispatch":
            assert r["writer_result"] == "success" and r["send_step"] == "skipped"
            assert re.fullmatch("[a-f0-9]{40}", r["skip_commit"])

    # The two failure gates keep their own result, and only they carry a failed writer.
    failed = {r["classification"] for r in runs if r["writer_result"] == "failure"}
    assert failed == {"ci_gate_failed", "main_gate_failed"}

    # A receipt is exactly the label that means a message number exists.
    labelled_sent = {r["run_id"] for r in runs if r["classification"] == "published_verified"}
    has_message = {r["run_id"] for r in runs if r["message_id"]}
    assert labelled_sent == has_message


def test_last_hour_quarter_hour_replay_without_looking_ahead(runs, monkeypatch):
    """Timing model only: assume immediate visibility of run creation and receipt at their timestamps."""
    alerts = {}
    for lane, start, end, days in [("quote", 7, 18, range(1, 14)), ("quiz", 10, 16, range(1, 14, 2))]:
        name, wid = watch.WORKFLOWS[lane]
        scheduled = [r for r in runs if r["event"] == "schedule" and r["lane"] == lane]
        for day in days:
            lo = datetime(2026, 12, day, start, tzinfo=UTC)
            hi = lo.replace(hour=end)
            today = [r for r in scheduled if datetime.fromisoformat(r["created"]).date() == lo.date()]
            for minutes in (60, 45, 30, 15):
                now = hi - timedelta(minutes=minutes)
                if any(r["published"] and datetime.fromisoformat(r["published"]) <= now for r in today):
                    continue
                visible = [
                    dict(
                        id=int(r["run_id"]),
                        workflow_id=wid,
                        path=f".github/workflows/{name}",
                        event=r["event"],
                        head_branch="main",
                        repository={"full_name": watch.REPO},
                        run_attempt=int(r["attempt"]),
                        created_at=r["created"],
                    )
                    for r in today
                    if datetime.fromisoformat(r["created"]) <= now
                ]
                payload = json.dumps({"workflow_runs": visible, "total_count": len(visible)})
                monkeypatch.setattr(watch, "_get", lambda path, data=payload: data)
                signal = watch._window_signal(lane, lo, hi, now)
                alerts.setdefault((lane, day), []).append((minutes, signal["last_hour_risk"]))
    gap = [(m, "no_creation") for m in (60, 45, 30, 15)]
    assert alerts == {
        ("quote", 1): gap[:2],
        ("quote", 2): gap,
        ("quote", 8): [(60, "run_unconfirmed")],
        ("quiz", 1): gap,
        ("quiz", 11): gap,
    }
