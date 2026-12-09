"""Offline native-provider compatibility proof for all 30 quote-v6 cards."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_native_readonly as native
from video_channel_manager.telegram_presentation import _RenderBuilder
from video_channel_manager.telegram_state import initialize_ledger, strict_next_post

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / native.SOURCE_PATH


def _candidate() -> dict:
    return json.loads(FILE.read_text(encoding="utf-8"))


def test_native_v6_identity_and_ledger_adapter_are_deterministic() -> None:
    queue = native.build_quote_v6_native_queue(FILE)
    assert queue.schema_name == native.NATIVE_SCHEMA
    assert queue.release_state == "provider_inert_candidate"
    assert queue.provider_writes_authorized is False
    assert queue.digest == "sha256:a1d865277e794aa5d47ea8248bfab9406b05a44e0ec822400650ed3f580e06f0"
    assert len(queue.posts) == 30
    assert [p.sequence for p in queue.posts] == list(range(1, 31))
    assert len({p.publication_id for p in queue.posts}) == 30
    assert queue.posts[0].publication_id == "lordchrist-ryle-religion-cost"
    assert queue.posts[-1].publication_id == "lordchrist-whitefield-self-denial"

    ledger = initialize_ledger(queue)
    assert ledger.queue_digest == queue.digest
    assert all(x.state == "pending" and x.provider_effect == "impossible" for x in ledger.entries.values())
    next_post, reason = strict_next_post(queue, ledger)
    assert next_post is not None and next_post.publication_id == queue.posts[0].publication_id
    assert reason == "next pending publication"
    # This is an in-memory simulation. No real state branch, intent or provider action is created.


def test_all_thirty_source_frozen_html_payloads_match_shared_telegram_renderer() -> None:
    queue = native.build_quote_v6_native_queue(FILE)
    original = _candidate()["items"]
    for post, source in zip(queue.posts, original, strict=True):
        builder = _RenderBuilder()
        builder.append_styled(post.quote_text, "blockquote")
        builder.append("\n")
        builder.append_styled(post.attribution_line, "italic")
        builder.append("\n\n")
        builder.append(post.hashtags)
        assert builder.html_text == post.html_text == source["html_text"]
        assert builder.text == post.text
        assert tuple(e.type for e in builder.entities) == ("blockquote", "italic")
        assert post.payload_sha256 == source["candidate_payload_sha256"]
        assert post.source.original_english_span_sha256 == source["historical_english_span_sha256"]
        assert post.source.original_ru_quote_sha256 == source["quoted_russian_sha256"]
        assert post.source.url == source["source_url"]
        assert len(post.text.encode("utf-16-le")) // 2 <= 4096
        assert "Контекст:" not in post.text
        assert "Примечание редакции:" not in post.text


@pytest.mark.parametrize(
    "modified",
    (
        lambda d: d["items"][0].__setitem__("html_text", d["items"][0]["html_text"] + "\n"),
        lambda d: d["items"][0].__setitem__("candidate_payload_sha256", "sha256:" + "0" * 64),
        lambda d: d["items"][0].__setitem__("historical_english_span_sha256", "INVALID"),
        lambda d: d["items"][0].__setitem__("publication_id", d["items"][1]["publication_id"]),
        lambda d: d.__setitem__("provider_write_authorization", True),
        lambda d: d.__setitem__("rights_review_complete", True),
        lambda d: d.__setitem__("new_release_digest", "sha256:" + "1" * 64),
    ),
)
def test_unreviewed_tampering_or_authorization_claim_is_rejected(tmp_path: Path, modified: object) -> None:
    data = copy.deepcopy(_candidate())
    modified(data)
    source = tmp_path / "tampered.json"
    source.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        native.build_quote_v6_native_queue(source)


def test_cli_remains_inert_and_emits_source_bound_identity(capsys: pytest.CaptureFixture[str]) -> None:
    assert native.main(["--root", str(ROOT)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["posts"] == 30
    assert result["provider_writes_authorized"] is False
    assert result["release_state"] == "provider_inert_candidate"
    assert result["candidate_digest"] == _candidate()["candidate_digest"]


def test_v5_candidate_replaces_only_six_l1_payloads_and_preserves_history() -> None:
    from scripts.lordchrist_quote_v6_publisher import make_rendered, release_and_queue

    previous = native.build_editorial_v4_quote_v6_native_queue(ROOT)
    candidate = native.build_editorial_v5_quote_v6_native_queue(ROOT)
    manifest = json.loads((ROOT / native.QUOTE_ONLY_V5_CANDIDATE_PATH).read_text(encoding="utf-8"))
    by_id = {row["publication_id"]: row for row in manifest["entries"]}
    assert previous.digest == manifest["previous_queue_digest"]
    assert candidate.digest == manifest["candidate_digest"]
    assert candidate.digest == "sha256:125d6164a455046c82b58fc19c4f154dd402d12e64a1d3e8ec696b53a95c6b61"
    assert candidate.release_state == "provider_inert_candidate"
    assert candidate.provider_writes_authorized is False
    assert len(candidate.posts) == 30
    assert release_and_queue(ROOT) == candidate
    changed = set()
    for old, new in zip(previous.posts, candidate.posts, strict=True):
        assert old.publication_id == new.publication_id
        assert old.sequence == new.sequence
        assert old.source.author == new.source.author
        if new.publication_id not in by_id:
            assert new == old
            continue
        row = by_id[new.publication_id]
        changed.add(new.publication_id)
        assert old.presentation_style == "editorial_l1_v3"
        assert new.presentation_style == "editorial_short_v3"
        assert old.payload_sha256 == row["old_payload_sha256"] != new.payload_sha256
        assert new.payload_sha256 == row["candidate_payload_sha256"]
        assert new.source.original_english_span_sha256 == row["source_span_sha256"]
        assert new.source.original_ru_quote_sha256 == row["russian_quote_sha256"]
        assert new.text == new.quote_text + "\n" + new.attribution_line + "\n\n" + new.hashtags
        assert row["reader_review_note_ru"] not in new.text
        assert "<blockquote>" not in new.html_text
        rich, plain, entities = make_rendered(new)
        assert rich == new.html_text
        assert plain == new.text
        assert {entity.type for entity in entities} <= {"bold", "italic"}
        assert len(plain.encode("utf-16-le")) // 2 <= 4096
    assert changed == native.QUOTE_ONLY_V5_REPLACEMENTS
    # The already published #15 L1 payload remains historical evidence.
    assert candidate.posts[14] == previous.posts[14]
    assert candidate.posts[14].presentation_style == "editorial_l1_v3"
    assert sum(post.presentation_style == "editorial_l1_v3" for post in candidate.posts) == 1


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("source_span_en", "tampered source"),
        ("source_url", "https://ccel.org/ccel/other/work.html"),
        ("source_locator", ""),
        ("translation_provenance", ""),
        ("quote_text_ru", "Редакторское дополнение. " * 20),
        ("old_payload_sha256", "sha256:" + "0" * 64),
        ("candidate_payload_sha256", "sha256:" + "0" * 64),
        ("publication_id", "lordchrist-matthew-henry-heart-work"),
    ],
)
def test_v5_candidate_refuses_unbound_replacements(tmp_path: Path, field: str, value: str) -> None:
    manifest = json.loads((ROOT / native.QUOTE_ONLY_V5_CANDIDATE_PATH).read_text(encoding="utf-8"))
    manifest["entries"][0][field] = value
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError):
        native.build_editorial_v5_quote_v6_native_queue(ROOT, manifest_path=path)


@pytest.mark.parametrize("flag", ["provider_writes_authorized", "release_authorized"])
def test_v5_candidate_cannot_claim_activation(tmp_path: Path, flag: str) -> None:
    manifest = json.loads((ROOT / native.QUOTE_ONLY_V5_CANDIDATE_PATH).read_text(encoding="utf-8"))
    manifest[flag] = True
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid or activated"):
        native.build_editorial_v5_quote_v6_native_queue(ROOT, manifest_path=path)


def test_v5_reader_review_note_is_not_a_payload_input(tmp_path: Path) -> None:
    manifest = json.loads((ROOT / native.QUOTE_ONLY_V5_CANDIDATE_PATH).read_text(encoding="utf-8"))
    manifest["entries"][0]["reader_review_note_ru"] = "Служебное пояснение не является цитатой."
    path = tmp_path / "candidate.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    assert native.build_editorial_v5_quote_v6_native_queue(ROOT, manifest_path=path) == (
        native.build_editorial_v5_quote_v6_native_queue(ROOT)
    )


def test_v5_candidate_matches_owner_source_first_boundaries_and_translations() -> None:
    manifest = json.loads((ROOT / native.QUOTE_ONLY_V5_CANDIDATE_PATH).read_text(encoding="utf-8"))
    by_id = {entry["publication_id"]: entry for entry in manifest["entries"]}

    ryle = by_id["lordchrist-ryle-sanctification-three-necessaries"]
    assert ryle["source_span_en"].startswith("(a) Justification is the reckoning")
    assert ryle["source_span_en"].endswith("and labour.")
    assert not ryle["source_span_en"].startswith("Such are the points")
    assert ryle["quote_text_ru"].startswith("Оправдание — это признание человека праведным")
    assert "Таковы пункты" not in ryle["quote_text_ru"]

    soldier = by_id["lordchrist-ryle-christian-is-a-soldier"]
    assert soldier["source_span_en"].startswith("The principal fight of the Christian")
    assert soldier["source_span_en"].endswith("or be lost.")
    assert "\n" not in soldier["source_span_en"]
    assert soldier["quote_text_ru"].startswith("Главная брань христианина — против мира, плоти и дьявола.")
    assert "Не с другими христианами" not in soldier["quote_text_ru"]

    assurance = by_id["lordchrist-ryle-assurance"]
    assert assurance["source_span_en"].startswith("A person may have saving faith in Christ")
    assert assurance["source_span_en"].endswith("I think this ought never to be forgotten.")

    watson = by_id["lordchrist-watson-contentment-nature"]
    assert watson["source_span_en"].startswith("Contentment is an intrinsical thing")
    assert watson["source_span_en"].endswith("in the midst of a deluge.")
    assert "сокровищнице сердца" in watson["quote_text_ru"]
    assert "тайнике сердца" not in watson["quote_text_ru"]

    flavel = by_id["lordchrist-flavel-keeping-the-heart"]
    assert flavel["source_span_en"].startswith("Leave trifling studies")
    assert flavel["source_span_en"].endswith("the sweetest influence to your last hour.")
    assert "золотые частицы всего вашего времени" in flavel["quote_text_ru"]
    assert flavel["quote_text_ru"].endswith("на ваш последний час.")

    bunyan = by_id["lordchrist-bunyan-pilgrim-celestial-city"]
    assert bunyan["source_span_en"].startswith("Now I saw in my dream")
    assert bunyan["source_span_en"].endswith("in all their pilgrimage.")
    assert "1853 edition" in bunyan["source_locator"]


def test_owner_attribution_spacing_candidate_changes_only_pending_separator() -> None:
    candidate = json.loads(
        (ROOT / "content/telegram/lordchrist/quote-v6-attribution-spacing-v6-candidate.json").read_text(
            encoding="utf-8"
        )
    )
    previous = native.build_editorial_v5_quote_v6_native_queue(ROOT)
    assert candidate["schema_name"] == "lordchrist-quote-v6-attribution-spacing-v6-candidate"
    assert candidate["previous_queue_digest"] == previous.digest
    assert candidate["provider_writes_authorized"] is False
    assert candidate["release_authorized"] is False
    assert candidate["published_count"] == 21
    assert candidate["pending_count"] == 9
    by_id = {entry["publication_id"]: entry for entry in candidate["entries"]}
    assert len(by_id) == len(candidate["entries"]) == 9
    assert set(by_id) == {
        "lordchrist-spurgeon-resurrection-of-the-dead",
        "lordchrist-ryle-nature-of-sin",
        "lordchrist-ryle-christian-is-a-soldier",
        "lordchrist-ryle-assurance",
        "lordchrist-ryle-practical-holiness",
        "lordchrist-watson-contentment-nature",
        "lordchrist-whitefield-method-of-grace-peace",
        "lordchrist-bunyan-pilgrim-celestial-city",
        "lordchrist-whitefield-self-denial",
    }

    digest_input = []
    unchanged = 0
    for old in previous.posts:
        entry = by_id.get(old.publication_id)
        new_payload_sha = old.payload_sha256
        if entry is None:
            unchanged += 1
        else:
            assert old.presentation_style == "editorial_short_v3"
            assert entry["sequence"] == old.sequence
            assert entry["old_payload_sha256"] == old.payload_sha256
            assert entry["quoted_russian_sha256"] == old.source.original_ru_quote_sha256
            assert old.text == f"{old.quote_text}\n{old.attribution_line}\n\n{old.hashtags}"
            body, separator, attribution_and_tags = old.html_text.rpartition("\n<i>")
            assert separator and not body.endswith("\n")
            expected_html = body + "\n\n<i>" + attribution_and_tags
            assert entry["html_text"] == expected_html
            assert entry["text"] == f"{old.quote_text}\n\n{old.attribution_line}\n\n{old.hashtags}"
            assert native._strip_supported_html(expected_html) == entry["text"]
            assert entry["utf16_units"] == len(entry["text"].encode("utf-16-le")) // 2 <= 4096
            assert len(entry["text"]) == len(old.text) + 1
            assert entry["render_html_sha256"] == native._sha(expected_html)
            new_payload_sha = native._sha(
                native._canonical(
                    {
                        "publication_id": old.publication_id,
                        "project_key": previous.project_key,
                        "channel_username": previous.channel_username,
                        "html_text": expected_html,
                        "parse_mode": "HTML",
                        "link_preview_disabled": True,
                    }
                )
            )
            assert new_payload_sha == entry["candidate_payload_sha256"] != old.payload_sha256
        digest_input.append(
            {
                "publication_id": old.publication_id,
                "candidate_payload_sha256": new_payload_sha,
                "quoted_russian_sha256": old.source.original_ru_quote_sha256,
            }
        )

    assert unchanged == 21
    assert native._sha(native._canonical(digest_input)) == candidate["candidate_digest"]
    assert candidate["candidate_digest"] != previous.digest


def test_active_spacing_queue_renders_exact_html_and_utf16_entities() -> None:
    from scripts.lordchrist_quote_v6_publisher import active_release_and_queue, make_rendered, require_quote_only

    previous = native.build_editorial_v5_quote_v6_native_queue(ROOT)
    current = active_release_and_queue(ROOT)
    assert current.digest == native.SPACING_V6_DIGEST
    changed = set()
    for old, new in zip(previous.posts, current.posts, strict=True):
        if new.publication_id not in native.SPACING_V6_IDS:
            assert new == old
            continue
        changed.add(new.publication_id)
        require_quote_only(new)
        rich, plain, entities = make_rendered(new)
        assert rich == new.html_text
        assert plain == new.text
        assert new.source == old.source
        assert new.quote_text == old.quote_text
        assert plain == f"{old.quote_text}\n\n{old.attribution_line}\n\n{old.hashtags}"
        _, _, before = make_rendered(old)
        assert len(entities) == len(before)
        for previous_entity, entity in zip(before, entities, strict=True):
            assert entity.type == previous_entity.type
            assert entity.length == previous_entity.length
            assert entity.offset == previous_entity.offset + (
                1 if previous_entity.offset >= len(old.quote_text.encode("utf-16-le")) // 2 else 0
            )
    assert changed == native.SPACING_V6_IDS
