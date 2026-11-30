from __future__ import annotations

from pathlib import Path

import pytest

from video_channel_manager.telegram_quote_depth import build_depth_runtime_queue
from video_channel_manager.telegram_quote_standalone_review import (
    ReviewedStandaloneSuffix,
    assert_reviewed_standalone_suffix,
    load_standalone_review,
    near_duplicate_quotations,
    reviewed_title_resolutions,
)

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"
REVIEW_PATH = CONTENT / "quote-standalone-review-v1.json"


def _reviewed() -> ReviewedStandaloneSuffix:
    reviewed = load_standalone_review(REVIEW_PATH)
    assert isinstance(reviewed, ReviewedStandaloneSuffix)
    return reviewed


def _queue():
    return build_depth_runtime_queue(
        candidate_path=CONTENT / "successor-quotes-v1.json",
        translation_ledger_path=CONTENT / "successor-translation-ledger-v1.json",
        integrity_amendment_path=CONTENT / "successor-integrity-amendments-v1.json",
    )


def test_reviewed_standalone_suffix_matches_depth_runtime_queue_without_mutating_prefix() -> None:
    queue = _queue()
    reviewed = _reviewed()
    published_before = tuple(post.model_dump(mode="json") for post in queue.posts[:15])

    assert_reviewed_standalone_suffix(reviewed, queue.posts, published_boundary=15)

    assert len(reviewed_title_resolutions(reviewed)) == 3
    assert tuple(post.model_dump(mode="json") for post in queue.posts[:15]) == published_before


def test_reviewed_standalone_suffix_rejects_tampered_payload_or_missing_entry() -> None:
    queue = _queue()
    reviewed = _reviewed()
    entry = reviewed.entries[0]

    tampered = reviewed.model_copy(
        update={
            "entries": (
                entry.model_copy(update={"payload_sha256": "sha256:" + "0" * 64}),
                *reviewed.entries[1:],
            )
        }
    )
    with pytest.raises(ValueError, match="bound to different content"):
        assert_reviewed_standalone_suffix(tampered, queue.posts, published_boundary=15)

    truncated = reviewed.model_copy(update={"entries": reviewed.entries[:-1]})
    with pytest.raises(ValueError, match="is missing pending publication"):
        assert_reviewed_standalone_suffix(truncated, queue.posts, published_boundary=15)

    mismatch_quote = reviewed.model_copy(
        update={
            "entries": (
                entry.model_copy(update={"quotation_sha256": "sha256:" + "f" * 64}),
                *reviewed.entries[1:],
            )
        }
    )
    with pytest.raises(ValueError, match="quotation differs from the reviewed text"):
        assert_reviewed_standalone_suffix(mismatch_quote, queue.posts, published_boundary=15)

    duplicated_post = queue.posts[16].model_copy(
        update={
            "text": queue.posts[15].text.replace(
                f"— {queue.posts[15].attribution_text}",
                f"— {queue.posts[16].attribution_text}",
            ),
        }
    )
    duplicated_entries = list(reviewed.entries)
    duplicated_entries[1] = duplicated_entries[1].model_copy(
        update={
            "payload_sha256": duplicated_post.payload_sha256,
            "quotation_sha256": duplicated_entries[0].quotation_sha256,
        }
    )
    with pytest.raises(ValueError, match="near-duplicate pending quotations"):
        assert_reviewed_standalone_suffix(
            reviewed.model_copy(update={"entries": tuple(duplicated_entries)}),
            (*queue.posts[:16], duplicated_post, *queue.posts[17:]),
            published_boundary=15,
        )


def test_near_duplicate_pending_quotations_are_detected_and_absent_from_runtime_suffix() -> None:
    assert near_duplicate_quotations({}) == ()
    duplicated = near_duplicate_quotations(
        {
            "a": "Нет свойства Бога более утешительного для Его детей, чем учение о Божественном суверенитете.",
            "b": "Нет свойства Бога более утешительного для Его детей, чем учение о суверенитете Бога.",
            "c": "Сам Бог есть удел святых.",
        }
    )
    assert duplicated and duplicated[0][0] == "a" and duplicated[0][1] == "b"

    queue = _queue()
    quotations: dict[str, str] = {}
    for post in queue.posts[15:]:
        blocks = [block.strip() for block in post.text.split("\n\n") if block.strip()]
        attribution_index = blocks.index(f"— {post.attribution_text}")
        quotations[post.publication_id] = "\n\n".join(blocks[:attribution_index]).strip()
    assert near_duplicate_quotations(quotations) == ()
