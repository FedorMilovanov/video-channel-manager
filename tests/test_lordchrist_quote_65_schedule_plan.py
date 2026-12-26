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
    # A03 variant resolved 2026-12-26: CCEL/Banner "we" reading admitted as verified
    # intake (1692 TCP "he" treated as a press error); see quote-batch-v13-intake.json.
    assert next(entry for entry in entries if entry["id"] == "A03")["blocked_source_variant"] is False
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


def test_planned_material_is_hash_bound_without_implying_approval() -> None:
    import hashlib
    import re

    plan = _load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    book = (RESEARCH / "a01-a65-posts-working-20261221.md").read_text(encoding="utf-8")
    sections = {
        m.group(1): m.group(2)
        for m in re.finditer(
            r"^## (A\d{2}) — [^\n]*\n(.*?)(?=^## A\d{2} — |\Z)",
            book,
            flags=re.MULTILINE | re.DOTALL,
        )
    }
    drafts = _load(RESEARCH / "a21-a65-unverified-drafts-intake.json")
    by_id = {item["research_id"]: item for item in drafts["items"]}
    for entry in plan["entries"]:
        if entry["state"] != "proposed_unbound":
            continue
        rid = entry["id"]
        if entry["candidate_kind"] == "research_draft_preview":
            assert entry["candidate_evidence_path"].endswith("a21-a65-unverified-drafts-intake.json")
            assert by_id[rid]["provider_writes_authorized"] is False
            text = by_id[rid]["html_preview"]
        elif entry["candidate_kind"] == "verified_intake_snapshot":
            assert entry["candidate_evidence_path"].endswith("quote-batch-v13-intake.json")
            intake = _load(TELEGRAM / "quote-batch-v13-intake.json")
            text = next(item for item in intake["items"] if item["research_id"] == rid)["html_text"]
        else:
            assert entry["candidate_kind"] == "prepared_html_snapshot"
            assert entry["candidate_evidence_path"].endswith("a01-a65-posts-working-20261221.md")
            match = re.search(r"```html\n(.*?)\n```", sections[rid], flags=re.DOTALL)
            assert match is not None
            text = match.group(1)
        assert entry["candidate_html_sha256"] == "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def test_planned_quote_times_do_not_match_series_05_polls() -> None:
    plan = _load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    polls = _load(TELEGRAM / "quiz/lordchrist-quiz-series-05-runtime.json")
    poll_times = {item["scheduled_at"][:16] for item in polls["items"]}
    quote_times = {f"{entry['date']}T{plan['slots'][entry['slot']]}" for entry in plan["entries"] if "date" in entry}
    assert not (quote_times & poll_times)
