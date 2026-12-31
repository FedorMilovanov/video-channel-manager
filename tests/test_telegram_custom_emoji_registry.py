"""Offline checks for the optional editorial inventory. No Telegram credentials required."""

import json
import re
from datetime import date
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / "docs/operations/telegram-custom-emoji-registry.json"
OWNER_IDS = {
    "PRAYER": "5283055583648323465",
    "MAN_AT_CROSS": "5283180056095527519",
    "BIBLE": "5283043763898328413",
    "PULPIT": "5429446249692559517",
    "WOODEN_CROSS": "5282749678897631303",
    "AMEN": "5388588182856040085",
}


def _registry() -> dict:
    return json.loads(REGISTRY.read_text(encoding="utf-8"))


def test_registry_identity_and_provenance() -> None:
    data = _registry()
    rows = data["emojis"]
    assert data["schema_name"] == "video-channel-manager.telegram-custom-emoji-registry"
    assert len({row["key"] for row in rows}) == len(rows)
    assert len({row["custom_emoji_id"] for row in rows}) == len(rows)
    for row in rows:
        assert re.fullmatch(r"[A-Z][A-Z0-9_]*", row["key"])
        assert re.fullmatch(r"[1-9][0-9]{9,21}", row["custom_emoji_id"])
        assert row["category"] in data["categories"]
        assert row["label"].strip() and row["fallback_emoji"].strip()
        assert date.fromisoformat(row["recorded_on"]).isoformat() == row["recorded_on"]
        assert row["render_verified"] is False
        assert row["sender_eligibility_verified"] is False


def test_original_owner_entities_preserve_ids_and_reported_fallback() -> None:
    data = _registry()
    by_key = {row["key"]: row for row in data["emojis"]}
    for key, expected_id in OWNER_IDS.items():
        row = by_key[key]
        assert row["collection"] == data["owner_collection"]["key"]
        assert row["custom_emoji_id"] == expected_id
        assert row["fallback_emoji"] == "🌟"
        assert row["evidence"] == "owner_supplied_telegram_bot_api_message_entity"


def test_public_previews_match_exact_pack_and_id() -> None:
    data = _registry()
    packs = {pack["key"]: pack for pack in data["public_packs"]}
    assert len(packs) == len(data["public_packs"])
    assert data["owner_collection"]["key"] not in packs
    public = [row for row in data["emojis"] if row["collection"] != data["owner_collection"]["key"]]
    assert {"information", "history", "music", "navigation", "status"} <= {row["category"] for row in public}
    for row in public:
        pack = packs[row["collection"]]
        assert pack["pack_url"] == f"https://t.me/addemoji/{pack['key']}"
        assert row["preview_url"].endswith(f"/{pack['key']}/{row['custom_emoji_id']}")
        assert row["preview_url"].startswith("https://")
        assert row["usage_ru"].strip()
        assert row["evidence"] == "public_pack_listing_and_id_matched_thumbnail"
        assert row["bot_api_verified"] is False
