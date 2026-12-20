"""Inert rendering preserves the exact previously staged W27 quote payloads."""

from __future__ import annotations

import html
import json
import subprocess
from pathlib import Path

from video_channel_manager.lordchrist_quote_batch import validate_format_a_html, validate_w27_intake_manifest

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "content/research/lordchrist-golden-quotes-20261217"
PREVIEW = ROOT / "content/telegram/lordchrist/quote-christmas-w27-preview-inert.md"


def _git_blob(path: Path) -> str:
    return subprocess.check_output(["git", "hash-object", str(path)], text=True).strip()


def _markdown_payload(raw: str) -> str:
    body, attribution, tags = raw.rsplit("\n\n", 2)
    if body.startswith("<blockquote>"):
        assert body.endswith("</blockquote>")
        body = body[len("<blockquote>") : -len("</blockquote>")]
        body = "\n".join("> " + line if line else ">" for line in body.split("\n"))

    def convert(value: str) -> str:
        return html.unescape(value.replace("<b>", "**").replace("</b>", "**").replace("<i>", "*").replace("</i>", "*"))

    return "\n\n".join((convert(body), convert(attribution), tags))


def test_inert_w27_snapshot_matches_pinned_research_and_is_not_authorization() -> None:
    expected_blobs = {
        "W21-admission-preview.json": "b029c6716237a415c46903dfb47490398e111847",
        "W23-admission-preview.json": "ffc93156b1b794430092f9adb1706bd39cbfd9f5",
        "W26-rights-and-reserve-evidence.json": "bdded3171748e652284a4b0d482945a557a4a2e4",
        "W27-successor-intake.json": "8065b8201bb4ba541c848871586ebf13583923eb",
    }
    for name, blob in expected_blobs.items():
        assert _git_blob(EVIDENCE / name) == blob
    data = json.loads((EVIDENCE / "W27-successor-intake.json").read_text(encoding="utf-8"))
    report = validate_w27_intake_manifest(data)
    assert (report.total_items, report.hash_verified_count, report.admitted_count) == (9, 9, 0)
    assert report.formal_rights_cleared_count == report.independent_approval_count == 0
    assert report.advisory_only and not report.source_provenance_verified
    assert data["release_authorized"] is False and data["provider_writes_authorized"] is False
    for source in data["source_refs"]:
        assert _git_blob(ROOT / source["path"]) == source["blob"]


def test_each_displayed_quote_preserves_the_exact_prepared_text_and_format() -> None:
    data = json.loads((EVIDENCE / "W27-successor-intake.json").read_text(encoding="utf-8"))
    preview = PREVIEW.read_text(encoding="utf-8")
    assert "Черновик, не к отправке" in preview and "не активная очередь" in preview
    for item in data["items"]:
        rid = item["research_id"]
        start, end = f"<!-- W27:{rid} START -->", f"<!-- W27:{rid} END -->"
        assert preview.count(start) == preview.count(end) == 1
        shown = preview.split(start, 1)[1].split(end, 1)[0].strip()
        result = validate_format_a_html(item["html_preview"])
        assert result.body_text == item["russian_translation"]
        assert shown == _markdown_payload(item["html_preview"])
        assert item["admitted"] is False and item["formal_rights_clearance"] is False
        assert item["provider_writes_authorized"] is False


def test_inert_candidate_binds_exact_eight_w27_cards_without_authorizing_dispatch() -> None:
    from video_channel_manager.lordchrist_quote_batch import QuoteBatchAdmissionError, QuoteBatchQueue, sha256_prefixed
    import pytest

    intake = json.loads((EVIDENCE / "W27-successor-intake.json").read_text(encoding="utf-8"))
    source = {item["research_id"]: item for item in intake["items"]}
    folder = EVIDENCE / "christmas-candidate-inert"
    queue = QuoteBatchQueue.model_validate_json((folder / "queue.json").read_text(encoding="utf-8"))
    raw_review = (folder / "review.json").read_bytes()
    review = json.loads(raw_review)
    snapshot = json.loads((folder / "snapshot.json").read_text(encoding="utf-8"))
    assert len(queue.posts) == len(review["items"]) == 8
    assert [post.research_id for post in queue.posts] == snapshot["selected_research_ids"]
    assert snapshot["reserve_research_ids"] == ["A02"]
    assert queue.digest == review["queue_digest"] == snapshot["queue_digest"]
    assert sha256_prefixed(raw_review) == snapshot["review_bytes_sha256"]
    assert queue.predecessor_queue_digest == snapshot["predecessor_queue_digest"]
    assert queue.predecessor_ledger_sha256 == snapshot["predecessor_ledger_sha256"]
    assert review["calendar"] is None and not queue.provider_writes_authorized
    assert review["release_authorized"] is False and review["provider_writes_authorized"] is False
    from video_channel_manager.lordchrist_quote_batch import require_successor_item_admission

    for post, row in zip(queue.posts, review["items"], strict=True):
        original = source[post.research_id]
        assert row["runtime_publication_id"] == post.publication_id
        assert row["html_preview"] == post.html_text == original["html_preview"]
        assert row["source_span"] == original["source_span"]
        assert row["russian_translation"] == original["russian_translation"]
        assert row["admitted"] is False and row["formal_rights_clearance"] is False
        assert row["provider_writes_authorized"] is False and row["editorial_verdict"] == "REVIEW_REQUIRED"
        with pytest.raises(QuoteBatchAdmissionError, match="not admitted"):
            require_successor_item_admission(row, expected_release_id=queue.release_id)
