from __future__ import annotations

import hashlib
import json
from pathlib import Path

from video_channel_manager.lordchrist_quote_batch import validate_format_a_html

ROOT = Path(__file__).resolve().parents[1]
CHANNEL = ROOT / "content/telegram/lordchrist"
RESEARCH = ROOT / "content/research/lordchrist-golden-quotes-20261217"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_v12_is_inert_and_bound_to_predecessor_and_planned_slots() -> None:
    data = load(CHANNEL / "quote-batch-v12-proposal.json")
    assert data["release_state"] == "provider_inert_proposal_not_a_queue"
    assert data["release_authorized"] is data["provider_writes_authorized"] is False
    assert data["predecessor_release_id"] == "lordchrist-quote-v11-proposal-2026"
    assert data["predecessor_queue_digest"] is data["predecessor_ledger_sha256"] is None
    plan = load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    planned = [item for item in plan["entries"] if item["state"] == "proposed_unbound"][6:12]
    posts = data["posts"]
    assert [p["research_id"] for p in posts] == ["A07", "A14", "A19", "A15", "A20", "A16"]
    assert len({p["research_id"] for p in posts}) == len({p["publication_id"] for p in posts}) == 6
    assert [p["sequence"] for p in posts] == list(range(1, 7))
    for post, slot in zip(posts, planned, strict=True):
        assert (post["research_id"], post["scheduled_on"], post["slot"]) == (slot["id"], slot["date"], slot["slot"])
        assert post["provider_writes_authorized"] is False
        assert post["preview_html_sha256"] == slot["candidate_html_sha256"]


def test_v12_post_bytes_match_original_intakes_and_format() -> None:
    data = load(CHANNEL / "quote-batch-v12-proposal.json")
    for post in data["posts"]:
        path = ROOT / post["intake_path"]
        assert path.parent == CHANNEL
        original = next(item for item in load(path)["items"] if item["research_id"] == post["research_id"])
        assert original["status"] == post["intake_status"] == "PROVIDER_INERT_VERIFIED_INTAKE"
        assert original["provider_writes_authorized"] is False
        for key in (
            "publication_id",
            "author",
            "work",
            "source_url",
            "source_span_sha256",
            "translation_sha256",
            "html_text",
            "preview_html_sha256",
        ):
            assert post[key] == original[key]
        assert digest(original["source_span"]) == post["source_span_sha256"]
        assert digest(original["russian_text"]) == post["translation_sha256"]
        assert digest(post["html_text"]) == post["preview_html_sha256"]
        assert validate_format_a_html(post["html_text"]).utf16_length == original["rendered_chars"]


def test_v12_does_not_repeat_predecessor_ids_or_collide_with_quiz() -> None:
    data = load(CHANNEL / "quote-batch-v12-proposal.json")
    existing = set()
    for filename in (
        "quote-batch-v8-queue.json",
        "quote-batch-v9-candidate.json",
        "quote-batch-v10-candidate.json",
        "quote-batch-v11-proposal.json",
    ):
        existing.update(item["research_id"] for item in load(CHANNEL / filename)["posts"])
    assert not existing.intersection(post["research_id"] for post in data["posts"])
    plan = load(RESEARCH / "a01-a65-schedule-plan-20261221.json")
    quiz = load(CHANNEL / "quiz/lordchrist-quiz-series-05-runtime.json")
    poll_times = {item["scheduled_at"][:16] for item in quiz["items"]}
    quote_times = {f"{p['scheduled_on']}T{plan['slots'][p['slot']]}" for p in data["posts"]}
    assert len(quote_times) == len(data["posts"])
    assert not quote_times.intersection(poll_times)
