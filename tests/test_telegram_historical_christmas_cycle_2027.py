from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from video_channel_manager.telegram_historical_bundle import (
    materialize_historical_bundle,
    preflight_historical_bundle_manifest,
)
from video_channel_manager.telegram_historical_editorial import build_historical_rich_document
from video_channel_manager.telegram_rich_validation import plain_text

ROOT = Path(__file__).resolve().parents[1]
CYCLE_DIR = ROOT / "content/telegram/lordchrist/historical-editorial/v1/cycles/2027-01-christmas-cycle"
MANIFEST = CYCLE_DIR / "manifest.json"

BANNED_READER_PHRASES = (
    "Что установлено источниками",
    "Богословская оценка",
    "От истории к оценке",
    "Источники и границы уверенности",
    "где заканчивается документ",
    "в этой версии цикла",
    "современное исследование",
    "исследования показывают",
    "исследователи обычно",
    "по принятой исторической реконструкции",
    "академическая реконструкция",
)

POST_FILES = (
    "01-spurgeon-emmanuel-1854.json",
    "02-spurgeon-first-carol-1857.json",
    "03-watson-born-of-virgin-1692.json",
    "04-calvin-god-man-institutes.json",
    "05-booth-reign-grace-infinite.json",
    "06-dionysius-anno-domini.json",
    "07-augustine-march-to-december.json",
    "08-julian-calendar-shift.json",
    "09-december25-theories.json",
)

CONCRETE_MARKERS = (
    "1854",
    "1857",
    "1692",
    "II.12.2",
    "Царство благодати",
    "525",
    "Августин",
    "Юлиан",
    "354",
)


def _materialized():
    return materialize_historical_bundle(MANIFEST, repo_root=ROOT)


def test_christmas_cycle_all_nine_posts_pass_sealed_evidence_contract() -> None:
    _manifest, queue, _registry, _theology = _materialized()

    assert tuple(post.sequence for post in queue.posts) == tuple(range(1, 10))
    assert tuple(post.release_offset_days for post in queue.posts) == (0, 2, 5, 7, 9, 12, 14, 16, 19)
    assert len({post.publication_id for post in queue.posts}) == 9
    assert all(post.editorial_status == "ready" for post in queue.posts)
    assert all(post.fact_check_status == "accepted" for post in queue.posts)
    assert queue.state == "provider_inert"
    assert queue.schedule.provider_writes_authorized is False
    assert queue.live_eligible is False


def test_christmas_cycle_preflight_passes_and_is_provider_inert() -> None:
    preflight = preflight_historical_bundle_manifest(MANIFEST, repo_root=ROOT)

    assert preflight.status == "PASS"
    assert preflight.provider_writes_authorized is False
    assert preflight.live_eligible is False
    assert preflight.claim_count == 40
    assert preflight.direct_quote_count == 4
    assert preflight.controversy_post_count == 1
    assert preflight.martyrdom_post_count == 0
    assert preflight.source_count == 68


def test_christmas_cycle_direct_quotes_are_hash_bound_grade_a() -> None:
    _manifest, queue, registry, _theology = _materialized()
    by_id = {source.source_id: source for source in registry.sources}

    quoted = [claim for post in queue.posts for claim in post.claims if claim.direct_quote]
    assert len(quoted) == 4
    for claim in quoted:
        source = by_id[claim.quoted_fragment_source_id]
        assert source.grade == "A"
        assert claim.certainty == "exact"
        assert claim.locator


def test_christmas_cycle_reader_copy_hides_internal_audit_language() -> None:
    _manifest, queue, registry, _theology = _materialized()

    for post in queue.posts:
        article = build_historical_rich_document(queue, post, registry)
        visible = plain_text(article)
        assert all(phrase.casefold() not in visible.casefold() for phrase in BANNED_READER_PHRASES)


def test_christmas_cycle_posts_carry_concrete_history() -> None:
    _manifest, queue, _registry, _theology = _materialized()

    for post, marker in zip(queue.posts, CONCRETE_MARKERS, strict=True):
        reader_text = " ".join(
            [post.title, post.lead, *(paragraph for section in post.sections for paragraph in section.paragraphs)]
        )
        assert marker in reader_text
        assert len(post.sections) >= 3
        assert len(reader_text) >= 1800


def test_christmas_cycle_covers_both_topic_groups() -> None:
    _manifest, queue, _registry, _theology = _materialized()
    ids = {post.publication_id for post in queue.posts}

    # Preachers group
    assert "lordchrist-history-spurgeon-emmanuel-1854" in ids
    assert "lordchrist-history-spurgeon-first-carol-1857" in ids
    assert "lordchrist-history-watson-born-of-virgin-1692" in ids
    assert "lordchrist-history-calvin-god-man-institutes" in ids
    assert "lordchrist-history-booth-reign-grace-infinite" in ids
    # Calendar-history group
    assert "lordchrist-history-dionysius-anno-domini" in ids
    assert "lordchrist-history-augustine-march-to-december" in ids
    assert "lordchrist-history-julian-calendar-shift" in ids
    assert "lordchrist-history-december25-theories" in ids


def test_christmas_cycle_manifest_binds_sealed_digests() -> None:
    payload = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert payload["state"] == "provider_inert"
    assert payload["verification"]["checked_on"] == "2026-12-26"
    assert [post["sequence"] for post in payload["posts"]] == list(range(1, 10))


def test_christmas_cycle_verification_checked_on_bounds_sources() -> None:
    _manifest, queue, registry, theology = _materialized()
    checked_on = date(2026, 12, 26)
    assert queue.verification.checked_on == checked_on
    assert all(source.checked_on <= checked_on for source in registry.sources)
    assert theology.checked_on <= checked_on


PRODUCTION_RELEASE = (
    ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2027-01-christmas-cycle.json"
)


def test_christmas_cycle_production_release_loads_as_exact_scheduled_canary_lane() -> None:
    from video_channel_manager.telegram_historical_production import load_release

    release, queue, _registry, _profile, aux = load_release(PRODUCTION_RELEASE, ROOT)
    assert release["release_id"] == "lordchrist-history-cycle-2027-01-christmas-live-v1"
    assert release["canary_publication_id"] == "lordchrist-history-spurgeon-emmanuel-1854"
    assert aux["planned_dates"][0] == "2026-12-27"
    assert aux["planned_dates"][1:] == (
        "2027-01-18",
        "2027-01-20",
        "2027-01-23",
        "2027-01-25",
        "2027-01-27",
        "2027-01-30",
        "2027-02-01",
        "2027-02-03",
    )
    assert aux["recurring_scheduled_dates_moscow"] == aux["planned_dates"][1:]
    assert aux["recurring_publication_ids"] == tuple(post.publication_id for post in queue.posts[1:])
    assert release["canary_not_before_moscow"] == "2026-12-27T19:00:00+03:00"
    assert release["canary_not_after_moscow"] == "2027-01-17T18:30:00+03:00"
    assert aux["verification"]["verification_id"].startswith("lordchrist-history-cycle-2027-01-christmas")
    assert aux["verification"]["second_pass_reviewed_urls"] == 21


def test_christmas_second_pass_covers_every_post_with_three_unique_anchors() -> None:
    from video_channel_manager.telegram_historical_production_core import _validate_second_pass

    payload = json.loads(
        (
            ROOT
            / "content/telegram/lordchrist/historical-editorial/v1/verification/second-pass-christmas-2026-12-26.json"
        ).read_text(encoding="utf-8")
    )
    _manifest, queue, _registry, _theology = _materialized()
    ids = tuple(post.publication_id for post in queue.posts)
    _validate_second_pass(payload, ids)
    assert payload["second_pass_reviewed_urls"] == 21
    assert payload["second_pass_unique_urls"] == 21
    assert payload["post_coverage"]["lordchrist-history-watson-born-of-virgin-1692"] == 3
    assert payload["post_coverage"]["lordchrist-history-booth-reign-grace-infinite"] == 3
