from __future__ import annotations

import hashlib
import json
from pathlib import Path

from video_channel_manager.lordchrist_quote_batch import validate_format_a_html


ROOT = Path(__file__).resolve().parents[1]
DRAFTS = ROOT / "content/research/lordchrist-golden-quotes-20261217/a21-a65-unverified-drafts-intake.json"


def _sha256(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def test_research_previews_bind_exact_text_but_never_authorize_release() -> None:
    data = json.loads(DRAFTS.read_text(encoding="utf-8"))
    assert data["release_state"] == "research_drafts_not_a_queue"
    assert data["release_authorized"] is False
    assert data["provider_writes_authorized"] is False
    assert data["formal_rights_clearance"] is False
    assert [item["research_id"] for item in data["items"]] == [
        "A21",
        "A24",
        "A27",
        "A28",
        "A30",
        "A31",
        "A32",
        "A34",
        "A38",
        "A64",
        "A65",
    ]
    for item in data["items"]:
        assert item["source_url"].startswith("https://")
        assert item["source_excerpt_sha256"] == _sha256(item["source_excerpt"])
        assert item["translation_draft_sha256"] == _sha256(item["translation_draft"])
        assert item["html_preview_sha256"] == _sha256(item["html_preview"])
        preview = validate_format_a_html(item["html_preview"])
        assert preview.body_text == item["translation_draft"]
        assert preview.utf16_length == item["rendered_utf16_units"]
        assert item["hold_reason"]
        assert item["formal_rights_clearance"] is False
        assert item["independent_review"] is None
        assert item["release_authorized"] is False
        assert item["provider_writes_authorized"] is False
