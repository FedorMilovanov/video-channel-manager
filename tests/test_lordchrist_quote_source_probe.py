from __future__ import annotations

import json
from pathlib import Path

from video_channel_manager.telegram_quote_source_audit import load_source_web_audit

ROOT = Path(__file__).resolve().parents[1]
CONTENT = ROOT / "content/telegram/lordchrist"
AUDIT_PATH = CONTENT / "quote-source-web-audit-v2.json"
PROBE_PATH = CONTENT / "quote-source-live-probe-v2.json"


def test_durable_classified_probe_matches_the_reviewed_inventory() -> None:
    audit = load_source_web_audit(AUDIT_PATH)
    probe = json.loads(PROBE_PATH.read_text(encoding="utf-8"))

    assert probe["schema_version"] == 2
    assert [entry["url"] for entry in probe["results"]] == list(audit.research_pages)
    assert probe["classification_counts"]["retrieved"] == probe["urls_fetched_successfully"] >= 50
