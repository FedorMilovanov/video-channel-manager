"""Offline structural checks for the non-executable editorial review package."""

import hashlib
import json
import re
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path("content/research/lordchrist-golden-quotes-20261217")
PACKAGE = ROOT / "christmas-first-edition-review"


class PayloadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.text = ""

    def handle_starttag(self, tag, attrs):
        assert tag in {"b", "i", "blockquote"} and not attrs
        assert not self.stack
        self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag

    def handle_data(self, data):
        self.text += data


def digest(value):
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


def test_first_edition_is_consistent_and_inert():
    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    source = (ROOT / "README.md").read_text()
    w27 = {item["research_id"]: item for item in json.loads((ROOT / "W27-successor-intake.json").read_text())["items"]}
    assert manifest["schema"] == "editorial-review-only-not-vcm-import"
    assert manifest["status"] == "HOLD_NOT_READY_FOR_UPLOAD"
    assert manifest["calendar_is_active"] is manifest["provider_writes_authorized"] is False
    cards = manifest["cards"]
    ids = [card["id"] for card in cards]
    assert len(ids) == len(set(ids)) == 12
    assert not set(ids) & set(manifest["reserve"])
    assert len(manifest["reserve"]) == len(set(manifest["reserve"])) == 8
    calendar = manifest["calendar"]
    assert [slot["id"] for slot in calendar] == ids
    assert [(slot["day"], slot["slot"], slot["time_moscow"]) for slot in calendar] == [
        (day, slot, time) for day in range(1, 7) for slot, time in (("утро", "10:00"), ("вечер", "20:00"))
    ]
    payloads = set()
    for card in cards:
        assert card["ready_for_upload"] is False and len(card["open_gates"]) >= 3
        text, payload = card["russian_working_text"], card["telegram_html_proposed"]
        assert card["translation_sha256"] == digest(text)
        assert card["html_sha256"] == digest(payload)
        assert payload not in payloads
        payloads.add(payload)
        parser = PayloadParser()
        parser.feed(payload)
        parser.close()
        assert not parser.stack and len(parser.text) <= 4096
        assert parser.text.startswith(text + "\n\n— ")
        assert "</i>\n\n#" in payload
        assert re.search(r"<b>.+?</b>", payload)
        assert "<blockquote>" not in payload  # all selected excerpts are single-paragraph
        if card["id"] in w27:
            assert text == w27[card["id"]]["russian_translation"]
            assert payload == w27[card["id"]]["html_preview"]
        else:
            block = re.search(rf"(?ms)^### {card['id']} [^\n]*\n(.*?)(?=^### |^## |\Z)", source)
            assert block
            assert re.search(r"^RU(?: working(?: from[^:]*)?)?: (.+)$", block[1], re.M)[1] == text
    triage = (PACKAGE / "triage.md").read_text()
    assert re.findall(r"^\| (A\d\d) \|", triage, re.M) == [f"A{number:02}" for number in range(1, 66)]
    assert "EX-001" not in ids


def test_additional_source_observations_bind_exact_review_bytes():
    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    evidence = json.loads((PACKAGE / "additional-source-observations.json").read_text())
    cards = {card["id"]: card for card in manifest["cards"]}
    assert evidence["status"] == "HOLD"
    assert manifest["calendar_requires_reselection"] is True
    entries = evidence["entries"]
    assert {entry["id"] for entry in entries} == {"A03", "A18", "A21", "A25", "A33", "A50", "A52", "A61"}
    withdrawn = {card["id"]: card for card in manifest["withdrawn_cards"]}
    assert set(withdrawn) == {"A61"}
    for entry in entries:
        card = cards.get(entry["id"]) or withdrawn[entry["id"]]
        assert entry["source_url"] == card["source_url"]
        assert entry["source_span_sha256"] == digest(entry["source_span"])
        assert entry["russian_translation_sha256"] == card["translation_sha256"]
        assert entry["html_sha256"] == card["html_sha256"]
        assert not entry["independent_review"]
        assert not entry["formal_rights_clearance"]
        assert not entry["admitted"]
    assert any("HOLD_MEANING" in item for item in cards["A03"]["open_gates"])
    assert any("HOLD_MEANING" in item for item in cards["A18"]["open_gates"])
    assert any("HOLD_TRANSLATION" in item for item in cards["A21"]["open_gates"])
    assert any("HOLD_TRANSLATION" in item for item in cards["A23"]["open_gates"])
    assert any("HOLD_TRANSLATION" in item for item in cards["A33"]["open_gates"])
    assert any("HOLD_THEME" in item for item in withdrawn["A61"]["open_gates"])
    assert [slot["id"] for slot in manifest["calendar"][-2:]] == ["A25", "A50"]
    assert "A25" not in manifest["reserve"]


def test_presentation_blocks_match_manifest_and_archive_filter():
    import html

    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    readme = (PACKAGE / "README.md").read_text()
    blocks = re.findall(r"(?ms)^### (A\d\d) — [^\n]*\n\n```html\n(.*?)\n```", readme)
    assert blocks == [(c["id"], c["telegram_html_proposed"]) for c in manifest["cards"]]
    archives = [
        Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json"),
        Path("content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"),
        Path("content/telegram/lordchrist/verified-30-posts.json"),
    ]

    def words(text):
        plain = html.unescape(re.sub(r"<[^>]+>", " ", text))
        return re.findall(r"[^\W_]+", plain.lower().replace("ё", "е"), re.UNICODE)

    def fivegrams(tokens):
        return set(zip(*(tokens[i:] for i in range(5)), strict=False))

    rows = []
    for path in archives:
        data = json.loads(path.read_text())
        rows.extend(data.get("items", data.get("posts", [])))
    assert len(rows) == 90
    for card in manifest["cards"]:
        text = words(card["russian_working_text"])
        for row in rows:
            archived = words(row.get("text", row.get("html_text", "")))
            if archived:
                assert " ".join(text) not in " ".join(archived)
                assert not (fivegrams(text) & fivegrams(archived))
            assert card["source_url"] != row.get("source_url")


def test_saved_vcm_draft_is_inert_and_matches_editorial_bytes():
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue

    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    queue = QuoteBatchQueue.model_validate_json((PACKAGE / "vcm-inert/queue.json").read_text())
    review = json.loads((PACKAGE / "vcm-inert/review.json").read_text())
    assert queue.provider_writes_authorized is False
    assert queue.digest == review["queue_digest"]
    assert review["calendar"] is None
    assert review["release_authorized"] is review["provider_writes_authorized"] is False
    assert [post.research_id for post in queue.posts] == [card["id"] for card in manifest["cards"]]
    for post, card, row in zip(queue.posts, manifest["cards"], review["items"], strict=True):
        assert post.html_text == card["telegram_html_proposed"] == row["html_preview"]
        assert row["admitted"] is row["formal_rights_clearance"] is False
        assert row["contiguous_source_span_verified"] is False
        assert row["open_gates"] == card["open_gates"]


def test_owner_delegated_calendar_is_bound_but_not_activated():
    from datetime import date, timedelta

    from video_channel_manager.lordchrist_quote_batch import (
        QuoteBatchCalendar,
        QuoteBatchQueue,
        validate_batch_calendar,
    )

    folder = PACKAGE / "vcm-inert"
    queue = QuoteBatchQueue.model_validate_json((folder / "queue.json").read_text())
    calendar = QuoteBatchCalendar.model_validate_json((folder / "calendar-draft.json").read_text())
    review = json.loads((folder / "review.json").read_text())
    validate_batch_calendar(calendar, queue)
    assert review["calendar"] is None and review["provider_writes_authorized"] is False
    assert [(item.scheduled_on, item.slot) for item in calendar.slots] == [
        (date(2026, 12, 20) + timedelta(days=day), slot) for day in range(6) for slot in ("morning", "evening")
    ]


def test_revision_proposals_keep_exact_sources_and_do_not_promote():
    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    observations = json.loads((PACKAGE / "additional-source-observations.json").read_text())
    w27 = json.loads((ROOT / "W27-successor-intake.json").read_text())
    proposal = json.loads((PACKAGE / "revision-proposals.json").read_text())
    cards = {item["id"]: item for item in manifest["cards"]}
    sources = {item["id"]: item for item in observations["entries"]}
    sources.update({item["research_id"]: item for item in w27["items"]})
    assert proposal["status"] == "INERT_NOT_FOR_PUBLICATION"
    assert {item["id"] for item in proposal["items"]} == {"A03", "A18", "A21", "A23"}
    for item in proposal["items"]:
        card, source = cards[item["id"]], sources[item["id"]]
        assert item["source_span"] in source["source_span"]
        assert item["source_parent_span_sha256"] == source["source_span_sha256"]
        assert item["source_span_sha256"] == digest(item["source_span"])
        assert item["source_url"] == card["source_url"]
        assert item["previous_translation_sha256"] == card["translation_sha256"]
        assert item["candidate_translation_sha256"] == digest(item["candidate_translation"])
        assert item["status"] == "DRAFT_NOT_REVIEWED_NOT_FOR_UPLOAD"
        assert card["ready_for_upload"] is False
        if item["id"] in {"A03", "A18"}:
            assert item["candidate_translation"] == card["russian_working_text"]
            assert item["lead_sha256"] == digest(item["editorial_lead_not_author_quote"])
        else:
            assert item["editorial_lead_not_author_quote"] is None
            assert item["candidate_translation"] != card["russian_working_text"]


def test_next_wave_intake_is_hash_bound_format_a_and_provider_inert():
    from video_channel_manager.lordchrist_quote_batch import validate_format_a_html

    intake = json.loads(Path("content/telegram/lordchrist/quote-batch-next-wave-intake.json").read_text())
    assert intake["schema_name"] == "video-channel-manager.lordchrist-quote-next-wave-intake"
    assert intake["schema_version"] == 1
    assert intake["release_state"] == "provider_inert_intake"
    assert intake["release_authorized"] is intake["provider_writes_authorized"] is False
    assert intake["does_not_modify"] == [
        "content/telegram/lordchrist/quote-batch-v8-queue.json",
        "content/telegram/lordchrist/quote-batch-v9-candidate.json",
        "content/telegram/lordchrist/quote-batch-v10-candidate.json",
    ]
    assert intake["counts"] == {
        "total": 8,
        "christmas_reserve": 4,
        "incarnation_fixed": 1,
        "next_season_redemption_and_temptation": 3,
    }
    items = intake["items"]
    assert [item["research_id"] for item in items] == ["A05", "A22", "A26", "A36", "A10", "A07", "A08", "A14"]
    assert len({item["publication_id"] for item in items}) == len(items)
    for item in items:
        assert item["status"] == "PROVIDER_INERT_VERIFIED_INTAKE"
        assert item["source_span_sha256"] == digest(item["source_span"])
        assert item["translation_sha256"] == digest(item["russian_text"])
        assert item["preview_html_sha256"] == digest(item["html_text"])
        rendered = validate_format_a_html(item["html_text"])
        assert rendered.body_text == item["russian_text"]
        assert rendered.utf16_length == item["rendered_chars"]
        assert item["formal_rights_clearance"] is False
        assert item["dedup_checked_corpora"] == 540
        assert item["dedup_text_hits"] == item["dedup_id_hits"] == 0
        assert item["dedup_state_ref"] == "d9f0eaf06e2eef43d90c90d2b7205ed9aba0d702"
        assert item["manual_channel_export_status"] == "UNAVAILABLE_OUTSIDE_GIT"
        assert item["release_authorized"] is item["provider_writes_authorized"] is False

    a10 = next(item for item in items if item["research_id"] == "A10")
    assert a10["source_span"].endswith("Wonderful art thou O Jesus, and that shall be thy name for ever.")
    assert "the reputed son of Joseph" in a10["source_span"]
    assert "считавшийся сыном Иосифа" in a10["russian_text"]


def test_contextual_l1_drafts_keep_editorial_text_out_of_quote_and_out_of_quote_sender():
    import pytest

    from video_channel_manager.lordchrist_quote_batch import validate_format_a_html

    class ArticleParser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.stack = []
            self.plain = ""
            self.quote = ""
            self.quotes = 0

        def handle_starttag(self, tag, attrs):
            assert tag in {"b", "i", "blockquote"} and not attrs
            self.stack.append(tag)
            if tag == "blockquote":
                self.quotes += 1

        def handle_endtag(self, tag):
            assert self.stack and self.stack.pop() == tag

        def handle_data(self, data):
            self.plain += data
            if "blockquote" in self.stack:
                self.quote += data

    manifest = json.loads((PACKAGE / "review-manifest.json").read_text())
    cards = {card["id"]: card for card in manifest["cards"]}
    source = json.loads((PACKAGE / "additional-source-observations.json").read_text())
    observations = {item["id"]: item for item in source["entries"]}
    draft = json.loads((PACKAGE / "contextual-article-preview.json").read_text())
    assert draft["not_quote_v6"] is True and draft["status"] == "INERT_DRAFT"
    assert {item["id"] for item in draft["items"]} == {"A03", "A18"}
    for item in draft["items"]:
        card, observation = cards[item["id"]], observations[item["id"]]
        parser = ArticleParser()
        parser.feed(item["html_preview"])
        parser.close()
        assert not parser.stack and parser.quotes == 1
        assert parser.quote == item["author_quote"] == card["russian_working_text"]
        assert item["editorial_lead"] in parser.plain and item["editorial_lead"] not in parser.quote
        assert item["source_span_sha256"] == observation["source_span_sha256"]
        assert item["author_quote_sha256"] == card["translation_sha256"]
        assert item["html_preview_sha256"] == digest(item["html_preview"])
        assert item["plain_text_sha256"] == digest(parser.plain)
        assert item["plain_text_utf16_length"] == len(parser.plain.encode("utf-16-le")) // 2 < 4096
        assert item["status"] == "DRAFT_NOT_FOR_SENDING" and item["provider_writes_authorized"] is False
        with pytest.raises(ValueError):
            validate_format_a_html(item["html_preview"])
    assert any("HOLD_SOURCE_VARIANT" in gate for gate in cards["A03"]["open_gates"])


def test_a18_continuous_alternative_is_hashed_and_inert():
    draft = json.loads((PACKAGE / "a18-continuous-alternative.json").read_text())
    assert draft["id"] == "A18"
    assert draft["status"] == "INERT_TRANSLATION_AND_MEANING_REVIEW"
    assert draft["source_span_sha256"] == digest(draft["source_span"])
    assert draft["russian_sha256"] == digest(draft["russian_proposed"])
    assert "Jesus had that name on earth" in draft["source_span"]
    assert "Иисус носил это имя на земле" in draft["russian_proposed"]
    assert draft["quote_sender_payload"] is False and draft["queue_modified"] is False
    assert {"HOLD_TRANSLATION", "HOLD_MEANING"} <= set(draft["gates"])


def test_a18_historical_dates_calendar_consistency():
    from datetime import date

    assert date(1854, 12, 24).weekday() == 6
    assert date(1894, 12, 23).weekday() == 6
    assert date(1891, 12, 23).weekday() == 2


def test_a33_alternative_is_independent_inert_and_hashed():
    draft = json.loads((PACKAGE / "a33-continuous-alternative.json").read_text())
    assert draft["id"] == "A33"
    assert draft["kind"] == "alternative_continuous_source_span_not_original_a33"
    assert draft["source_span_sha256"] == digest(draft["source_span"])
    assert draft["russian_sha256"] == digest(draft["russian_proposed"])
    assert "everlasting life and salvation" in draft["source_span"]
    assert draft["quote_sender_payload"] is False and draft["queue_modified"] is False
    assert {"HOLD_TRANSLATION", "HOLD_MEANING"} <= set(draft["gates"])


def test_a21_latin_full_boundary_is_normalized_hashed_and_inert():
    draft = json.loads((PACKAGE / "a21-latin-complete-alternative.json").read_text())
    assert draft["id"] == "A21"
    assert draft["latin_normalized_sha256"] == digest(draft["latin_normalized"])
    assert draft["russian_sha256"] == digest(draft["russian_proposed"])
    assert draft["latin_normalized"].startswith("Id etiam clarius fiet")
    assert draft["russian_proposed"].startswith("Это станет ещё яснее")
    assert draft["quote_sender_payload"] is False and draft["queue_modified"] is False
    assert {"HOLD_TRANSLATION", "HOLD_MEANING"} <= set(draft["gates"])


def test_a23_early_and_later_witnesses_are_hashed_and_inert():
    draft = json.loads((PACKAGE / "a23-early-witness-collation.json").read_text())
    assert draft["id"] == "A23"
    assert draft["early_span_normalized_sha256"] == digest(draft["early_span_normalized"])
    assert draft["later_span_sha256"] == digest(draft["later_span"])
    assert draft["russian_proposal_sha256"] == digest(draft["russian_proposal"])
    assert "Love was incarnate, Love walked" in draft["early_span_normalized"]
    assert "love was incarnate. Love walked" in draft["later_span"]
    assert draft["queue_modified"] is False and draft["quote_sender_payload"] is False
    assert {"HOLD_TRANSLATION", "HOLD_MEANING"} <= set(draft["gates"])


def test_a03_reserve_option_reuses_w27_and_does_not_activate():
    proposal = json.loads((PACKAGE / "a03-reserve-swap-proposal.json").read_text())
    intake = json.loads((ROOT / "W27-successor-intake.json").read_text())
    candidate = next(item for item in intake["items"] if item["research_id"] == "A02")
    assert proposal["candidate"] == "A02" and proposal["replaces"] == "A03"
    for key in ("source_span_sha256", "translation_sha256", "html_preview_sha256"):
        assert proposal[key] == candidate[key]
    assert proposal["archive_rows"] == 90 and proposal["archive_hits"] == 0
    assert proposal["queue_modified"] is False and proposal["calendar_modified"] is False
    assert "HOLD_SEMANTIC_OVERLAP_A23" in proposal["pending"]
    assert candidate["admitted"] is False


def test_reserve_pair_remains_inert_and_retains_a09_holds():
    pair = json.loads((PACKAGE / "reserve-pair-comparison.json").read_text())
    assert pair["status"] == "INERT_COMPARISON_NOT_SCHEDULED"
    assert pair["swaps"] == [{"from": "A03", "to": "A02"}, {"from": "A23", "to": "A09"}]
    assert pair["a09_source_sha256"] == digest(pair["a09_source_span"])
    assert pair["a09_russian_sha256"] == digest(pair["a09_russian"])
    assert pair["archive_rows"] == 90 and pair["archive_hits"] == 0
    assert pair["queue_modified"] is False and pair["calendar_modified"] is False
    assert {"A09_HOLD_MEANING", "A09_HOLD_TRANSLATION"} <= set(pair["pending"])


def test_new_spurgeon_carol_excerpt_is_not_assigned_a09_or_activated():
    draft = json.loads((PACKAGE / "spurgeon-carol-new-excerpt.json").read_text())
    assert draft["research_relation"] == "NEW_EXCERPT_SAME_SERMON_AS_A09_NOT_A09"
    assert draft["source_span_sha256"] == digest(draft["source_span"])
    assert draft["russian_sha256"] == digest(draft["russian_proposed"])
    assert "Jesus who was born in the manger" in draft["source_span"]
    assert draft["archive_rows"] == 90 and draft["archive_hits"] == []
    assert draft["queue_modified"] is False and draft["calendar_modified"] is False
    assert draft["provider_writes_authorized"] is False
    assert {"HOLD_MEANING", "HOLD_TRANSLATION"} <= set(draft["pending"])


def test_carol_corpus_comparison_covers_each_record_and_matches_evidence():
    comparison = json.loads((PACKAGE / "spurgeon-carol-corpus-comparison.json").read_text())
    draft = json.loads((PACKAGE / "spurgeon-carol-new-excerpt.json").read_text())
    source = (ROOT / "README.md").read_text()
    ids = re.findall(r"(?m)^### (A\d\d) ", source)
    assert len(ids) == len(set(ids)) == comparison["records_checked"] == 65
    assert comparison["readme_sha256"] == digest(source)
    assert comparison["candidate_source_sha256"] == draft["source_span_sha256"]
    assert comparison["candidate_translation_sha256"] == draft["russian_sha256"]
    assert comparison["missing_russian"] == []
    assert comparison["same_explicit_source_url"] == ["A09"]
    assert comparison["provider_writes_authorized"] is False


def test_alternative_queue_is_distinct_inert_and_preserves_unmodified_cards():
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchQueue

    old = QuoteBatchQueue.model_validate_json((PACKAGE / "vcm-inert/queue.json").read_text())
    folder = PACKAGE / "vcm-alternative-inert"
    queue = QuoteBatchQueue.model_validate_json((folder / "queue.json").read_text())
    review = json.loads((folder / "review.json").read_text())
    editorial = json.loads((folder / "editorial.json").read_text())
    observations = json.loads((folder / "observations.json").read_text())
    assert queue.digest == review["queue_digest"] != old.digest
    assert queue.provider_writes_authorized is False
    assert review["calendar"] is None and review["candidate_state"] == "inert_not_approved"
    assert review["release_authorized"] is review["provider_writes_authorized"] is False
    assert len(queue.posts) == len(review["items"]) == 12
    assert [item.research_id for item in queue.posts] == [item["id"] for item in editorial["cards"]]
    assert queue.posts[0].research_id == "A02" and queue.posts[4].research_id == "A09"
    for index, (post, previous, row, card) in enumerate(
        zip(queue.posts, old.posts, review["items"], editorial["cards"], strict=True)
    ):
        assert row["admitted"] is row["formal_rights_clearance"] is False
        assert row["provider_writes_authorized"] is row["contiguous_source_span_verified"] is False
        assert row["open_gates"] == card["open_gates"]
        assert post.html_text == card["telegram_html_proposed"] == row["html_preview"]
        if index not in {0, 4}:
            assert post == previous
    source = next(item for item in observations["entries"] if item["id"] == "A09")
    assert digest(source["source_span"]) == source["source_span_sha256"] == queue.posts[4].source_span_sha256
    assert source["source_span"].startswith("when the newborn King")
    assert any("HOLD_MEANING" in gate for gate in review["items"][4]["open_gates"])
    assert set(editorial["reserve"]) >= {"A03", "A23"}


def test_a09_boundary_collation_remains_bound_and_inert():
    comparison = json.loads((PACKAGE / "a09-boundary-collation.json").read_text())
    folder = PACKAGE / "vcm-alternative-inert"
    editorial = json.loads((folder / "editorial.json").read_text())
    observations = json.loads((folder / "observations.json").read_text())
    card = next(item for item in editorial["cards"] if item["id"] == "A09")
    source = next(item for item in observations["entries"] if item["id"] == "A09")
    assert comparison["source_sentence_span"] == "But, now, " + source["source_span"]
    assert comparison["current_selected_span"] == source["source_span"]
    assert comparison["current_selected_span_sha256"] == source["source_span_sha256"]
    for name in ("source_sentence_span", "current_selected_span", "current_russian", "candidate_russian"):
        assert digest(comparison[name]) == comparison[f"{name}_sha256"]
    assert comparison["current_russian"] == card["russian_working_text"]
    assert comparison["candidate_russian"] != card["russian_working_text"]
    assert comparison["status"] == "HOLD_NOT_FOR_PUBLICATION"
    assert comparison["independent_review"] is comparison["admitted"] is False
    assert comparison["provider_writes_authorized"] is False


def test_a17_a50_continuous_alternatives_are_source_bound_and_not_promoted():
    data = json.loads((PACKAGE / "a17-a50-continuous-collation.json").read_text())
    folder = PACKAGE / "vcm-alternative-inert"
    queue = json.loads((folder / "queue.json").read_text())
    review = json.loads((folder / "review.json").read_text())
    by_id = {row["id"]: row for row in data["items"]}
    assert data["status"] == "HOLD_NOT_FOR_PUBLICATION"
    assert set(by_id) == {"A17", "A50"}
    for item in by_id.values():
        assert item["status"] == "DRAFT_NOT_REVIEWED_NOT_FOR_UPLOAD"
        assert item["independent_review"] is item["admitted"] is item["provider_writes_authorized"] is False
        assert digest(item["source_span"]) == item["source_span_sha256"]
        assert digest(item["candidate_russian"]) == item["candidate_russian_sha256"]
        assert item["previous_anchor"] in item["source_span"]
    a50 = next(row for row in review["items"] if row["research_id"] == "A50")
    assert a50["source_span"] == by_id["A50"]["previous_anchor"]
    assert a50["russian_translation"] != by_id["A50"]["candidate_russian"]
    assert "A17" not in {post["research_id"] for post in queue["posts"]}
    assert sum(post["author"] == "Чарльз Сперджен" for post in queue["posts"]) == 6
    assert review["calendar"] is None and review["provider_writes_authorized"] is False


def test_both_inert_reviews_mark_a50_and_a52_meaning_risks():
    for folder, editorial_name in (
        ("vcm-inert", "review-manifest.json"),
        ("vcm-alternative-inert", "vcm-alternative-inert/editorial.json"),
    ):
        review = json.loads((PACKAGE / folder / "review.json").read_text())
        editorial = json.loads((PACKAGE / editorial_name).read_text())
        cards = {card["id"]: card for card in editorial["cards"]}
        rows = {row["research_id"]: row for row in review["items"]}
        for research_id in ("A50", "A52"):
            assert cards[research_id]["open_gates"] == rows[research_id]["open_gates"]
            assert any("HOLD_MEANING" in gate for gate in rows[research_id]["open_gates"])
            assert rows[research_id]["admitted"] is False
        assert review["calendar"] is None and review["provider_writes_authorized"] is False


def test_distinct_booth_excerpt_archive_filter_and_inertness():
    import html

    draft = json.loads((PACKAGE / "booth-distinct-excerpt.json").read_text())
    source = (ROOT / "README.md").read_text()
    assert draft["status"] == "HOLD_NOT_FOR_PUBLICATION"
    assert draft["related_research_id"] == "A52" and draft["is_existing_a52_span"] is False
    assert draft["runtime_publication_id"] is None
    assert draft["admitted"] is draft["independent_review"] is draft["provider_writes_authorized"] is False
    assert digest(draft["source_span"]) == draft["source_span_sha256"]
    assert digest(draft["candidate_russian"]) == draft["candidate_russian_sha256"]
    assert digest(source) == draft["readme_sha256"]
    assert "Jesus the incarnate God" in draft["source_span"]

    def words(value):
        return re.findall(r"[^\W_]+", html.unescape(re.sub(r"<[^>]+>", " ", value)).lower().replace("ё", "е"))

    def matches(a, b):
        x, y = words(a), words(b)
        if not x or not y:
            return False
        x5 = set(zip(*(x[i:] for i in range(5)), strict=False))
        y5 = set(zip(*(y[i:] for i in range(5)), strict=False))
        return " ".join(x) in " ".join(y) or " ".join(y) in " ".join(x) or bool(x5 & y5)

    blocks = re.findall(r"(?ms)^### (A\d\d) [^\n]*\n(.*?)(?=^### |^## |\Z)", source)
    records = {}
    for research_id, body in blocks:
        match = re.search(r"^RU[^\n:]*: (.+)$", body, re.M)
        assert match
        records[research_id] = match[1]
    assert len(records) == len(blocks) == draft["corpus_russian_records_checked"] == 65
    assert (
        [rid for rid, text in records.items() if matches(draft["candidate_russian"], text)]
        == draft["corpus_lexical_matches"]
        == []
    )
    archives = [
        Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json"),
        Path("content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"),
        Path("content/telegram/lordchrist/verified-30-posts.json"),
    ]
    rows = []
    for path in archives:
        data = json.loads(path.read_text())
        rows.extend(data.get("items", data.get("posts", [])))
    assert len(rows) == draft["archive_rows_checked"] == 90
    assert (
        [
            i
            for i, row in enumerate(rows)
            if matches(draft["candidate_russian"], row.get("text", row.get("html_text", "")))
        ]
        == draft["archive_lexical_match_indexes"]
        == []
    )


def test_calvin_distinct_latin_excerpt_is_inert_and_filter_is_reproducible():
    import html

    data = json.loads((PACKAGE / "calvin-ii12-2-distinct-excerpt.json").read_text())
    source = (ROOT / "README.md").read_text()
    original = json.loads((PACKAGE / "a21-latin-complete-alternative.json").read_text())
    assert data["related_research_id"] == "A21" and data["is_existing_a21_span"] is False
    assert data["runtime_publication_id"] is None and data["status"] == "HOLD_NOT_FOR_PUBLICATION"
    assert data["admitted"] is data["independent_review"] is data["provider_writes_authorized"] is False
    assert digest(data["latin_normalized"]) == data["latin_normalized_sha256"]
    assert digest(data["russian_proposed"]) == data["russian_sha256"]
    assert data["latin_normalized"] != original["latin_normalized"]
    assert data["latin_normalized"].startswith("Adhaec apprime utile fuit")
    assert data["latin_normalized"].endswith("dum nos redemptos voluit.")
    assert {gate.split(":")[0] for gate in data["gates"]} >= {"HOLD_TRANSLATION", "HOLD_MEANING", "HOLD_INTAKE"}

    def words(value):
        return re.findall(r"[^\W_]+", html.unescape(re.sub(r"<[^>]+>", " ", value)).lower().replace("ё", "е"))

    def matches(a, b):
        x, y = words(a), words(b)
        if not x or not y:
            return False
        return (
            " ".join(x) in " ".join(y)
            or " ".join(y) in " ".join(x)
            or bool(
                set(zip(*(x[i:] for i in range(5)), strict=False)) & set(zip(*(y[i:] for i in range(5)), strict=False))
            )
        )

    blocks = re.findall(r"(?ms)^### (A\d\d) [^\n]*\n(.*?)(?=^### |^## |\Z)", source)
    records = {}
    for research_id, body in blocks:
        match = re.search(r"^RU[^\n:]*: (.+)$", body, re.M)
        assert match
        records[research_id] = match[1]
    filt = data["lexical_filter"]
    assert digest(source) == filt["source_readme_sha256"]
    assert len(records) == len(blocks) == filt["source_records"] == 65
    assert (
        [rid for rid, text in records.items() if matches(data["russian_proposed"], text)]
        == filt["corpus_matches"]
        == []
    )
    paths = [
        Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json"),
        Path("content/telegram/lordchrist/archived-old-queues/verified-30-posts.json"),
        Path("content/telegram/lordchrist/verified-30-posts.json"),
    ]
    rows = []
    for path in paths:
        snapshot = json.loads(path.read_text())
        rows.extend(snapshot.get("items", snapshot.get("posts", [])))
    assert len(rows) == filt["archive_rows"] == 90
    assert (
        [
            i
            for i, row in enumerate(rows)
            if matches(data["russian_proposed"], row.get("text", row.get("html_text", "")))
        ]
        == filt["archive_match_indexes"]
        == []
    )
    for folder in ("vcm-inert", "vcm-alternative-inert"):
        review = json.loads((PACKAGE / folder / "review.json").read_text())
        a21 = next(row for row in review["items"] if row["research_id"] == "A21")
        assert a21["russian_translation"] != data["russian_proposed"]
        assert a21["admitted"] is False and review["calendar"] is None
