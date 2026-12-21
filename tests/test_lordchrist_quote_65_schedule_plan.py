from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESEARCH = ROOT / "content/research/lordchrist-golden-quotes-20261217"
TELEGRAM = ROOT / "content/telegram/lordchrist"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_inventory_covers_corpus_once_and_does_not_authorize_provider() -> None:
    plan = _load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    entries = plan["entries"]
    assert plan["provider_writes_authorized"] is False
    assert {entry["id"] for entry in entries} == {f"A{i:02}" for i in range(1, 66)}
    assert len(entries) == 65
    assert Counter(entry["state"] for entry in entries) == {
        "published_verified": 3,
        "v8_active": 5,
        "v9_candidate": 6,
        "v10_candidate": 2,
        "proposed_unbound": 49,
    }
    assert next(entry for entry in entries if entry["id"] == "A03")["blocked_source_variant"]
    slots = [(entry["date"], entry["slot"]) for entry in entries if "date" in entry]
    assert len(slots) == len(set(slots))
    assert all(entry["slot"] in {"morning", "evening"} for entry in entries if entry["state"] == "proposed_unbound")


def test_existing_candidate_calendars_are_not_silently_rescheduled() -> None:
    plan = _load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    for label, filename in [
        ("v9_candidate", "quote-batch-v9-candidate.json"),
        ("v10_candidate", "quote-batch-v10-candidate.json"),
    ]:
        candidate = _load(TELEGRAM / filename)
        expected = {(x["publication_id"], x["scheduled_on"], x["slot"]) for x in candidate["calendar_slots"]}
        actual = {(x["publication_id"], x["date"], x["slot"]) for x in plan["entries"] if x["state"] == label}
        assert actual == expected
