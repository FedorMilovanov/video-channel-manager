"""Offline checks for the optional editorial inventory. No Telegram credentials required."""

import gzip
import hashlib
import json
import re
from datetime import date
from pathlib import Path

import pytest

from video_channel_manager.telegram_custom_emoji_catalog import suggest_draft_heading
from video_channel_manager.telegram_rich_models import RichBlockHeading, iter_text_fragments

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


def test_original_emoji_artwork_is_complete_and_separate_from_telegram_ids() -> None:
    root = REGISTRY.parent / "telegram-emoji-art/ink-and-lyre"
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert index["status"] == "unpublished"
    assert index["provider_write_performed"] is False
    assert "custom_emoji_id" not in json.dumps(index)
    formats = {"line": "tgs", "cut": "tgs", "duet": "tgs", "animated": "webm", "static": "webp"}
    assert set(index["styles"]) == set(formats)
    assert len({item["key"] for item in index["items"]}) == len(index["items"]) > 0
    digests = set()
    for item in index["items"]:
        assert set(item["files"]) == set(formats)
        for style, version in item["files"].items():
            ext = formats[style]
            key = re.escape(item["key"])
            assert re.fullmatch(rf"{style}/[0-9]+-{key}\.{ext}", version["path"])
            data = (root / version["path"]).read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            assert digest == version["sha256"] and digest not in digests
            digests.add(digest)
            if ext == "tgs":
                assert len(data) <= 64 * 1024
                doc = json.loads(gzip.decompress(data))
                assert (doc["w"], doc["h"], doc["fr"]) == (512, 512, 60)
                assert 0 < doc["op"] - doc["ip"] <= 3 * doc["fr"]
                assert not doc["assets"] and all(layer["ty"] == 4 for layer in doc["layers"])
            elif ext == "webm":
                assert data.startswith(b"\x1a\x45\xdf\xa3") and len(data) <= 256 * 1024
            else:
                assert data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def test_duet_project_collections_are_distinct_unpublished_vector_loops() -> None:
    root = REGISTRY.parent / "telegram-emoji-art/duet-2"
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    assert index["status"] == "unpublished"
    assert index["provider_write_performed"] is False
    assert "custom_emoji_id" not in json.dumps(index)
    assert {row["project"] for row in index["items"]} == set(index["projects"]) == {"gb", "tlp"}
    seen = set()
    hashes = set()
    listed = set()
    for row in index["items"]:
        project, key = row["project"], row["key"]
        assert re.fullmatch(r"[a-z]+(?:-[a-z]+)*", key)
        assert (project, key) not in seen
        seen.add((project, key))
        assert all(row[field].strip() for field in ("title", "role", "example", "suggested_emoji"))
        file = row["files"]["duet"]
        assert re.fullmatch(rf"{project}/[0-9]+-{key}\.tgs", file["path"])
        listed.add(file["path"])
        data = (root / file["path"]).read_bytes()
        assert len(data) == file["bytes"] <= 64 * 1024
        digest = hashlib.sha256(data).hexdigest()
        assert digest == file["sha256"] and digest not in hashes
        hashes.add(digest)
        doc = json.loads(gzip.decompress(data))
        assert (doc["tgs"], doc["w"], doc["h"], doc["fr"]) == (1, 512, 512, 60)
        assert doc["nm"] == f"{project}-{key}"
        assert 0 < doc["op"] - doc["ip"] <= 3 * doc["fr"]
        assert not doc["assets"] and doc["layers"]
        assert all(layer["ty"] == 4 and layer["shapes"] for layer in doc["layers"])
    assert listed == {path.relative_to(root).as_posix() for path in root.rglob("*.tgs")}


CUES = REGISTRY.parent / "telegram-emoji-art/duet-2/draft-cues.json"


def test_heading_suggestions_use_only_matching_artwork_and_plain_text() -> None:
    data = json.loads(CUES.read_text(encoding="utf-8"))
    index = json.loads(CUES.with_name("index.json").read_text(encoding="utf-8"))
    artwork = {(row["project"], row["key"]): row["suggested_emoji"] for row in index["items"]}
    assert "custom_emoji_id" not in json.dumps(data)
    assert set(data["targets"]) == {"@lordchrist", "@thelegendarypoet"}
    for channel, rules in data["targets"].items():
        project = rules["project"]
        seen: set[str] = set()
        for row in rules["sections"]:
            assert row["unicode"] == artwork[project, row["key"]]
            for label in row["headings"]:
                assert label.strip() and label not in seen
                seen.add(label)
                cue = suggest_draft_heading(
                    CUES, channel=channel, headings=("О книге", label, "Об авторе"), format_allows_emoji=True
                )
                assert cue is not None and cue.index == 1
                assert cue.artwork_key == f"{project}/{row['key']}"
                block = RichBlockHeading(block_id="test", text=cue.unicode_heading, size=2)
                assert "".join(iter_text_fragments(block.text)) == f"{row['unicode']} {label}"
                assert "custom_emoji" not in block.model_dump_json()
        assert seen


def test_heading_suggestions_fail_closed_and_never_rewrite_prose(tmp_path: Path) -> None:
    labels = ("Об авторе",)
    assert suggest_draft_heading(CUES, channel="@lordchrist", headings=labels) is None
    assert suggest_draft_heading(CUES, channel="@other", headings=labels, format_allows_emoji=True) is None
    assert (
        suggest_draft_heading(
            CUES, channel="@lordchrist", headings=labels, format_allows_emoji=True, already_marked=True
        )
        is None
    )
    assert (
        suggest_draft_heading(
            CUES,
            channel="@lordchrist",
            headings=("Об авторе говорят", "ℹ️ Об авторе", "Смотреть клип"),
            format_allows_emoji=True,
        )
        is None
    )
    invalid = tmp_path / "wrong.json"
    invalid.write_text(
        CUES.read_text(encoding="utf-8").replace('"project": "gb"', '"project": "tlp"'), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="unexpected editorial cue scope"):
        suggest_draft_heading(invalid, channel="@lordchrist", headings=labels, format_allows_emoji=True)


def test_owner_packs_separate_regular_stickers_from_inline_emoji() -> None:
    data = json.loads((REGISTRY.parent / "telegram-owner-packs.json").read_text(encoding="utf-8"))
    assert not data["sender_eligibility_verified"] and not data["bot_api_verified"]
    assert not data["provider_write_performed"]
    packs = {item["short_name"]: item for item in data["sets"]}
    assert set(packs) == {"TheLegendaryPort", "TheLegendaryPoet", "BibleLife_by_fStikBot"}
    assert packs["TheLegendaryPort"]["kind"] == "regular" and "entries" not in packs["TheLegendaryPort"]
    ids: set[str] = set()
    for name, pack in packs.items():
        assert not pack["management_verified"]
        assert pack["project"] == ("gb" if name == "BibleLife_by_fStikBot" else "tlp")
        route = "addstickers" if name == "TheLegendaryPort" else "addemoji"
        assert pack["url"] == f"https://t.me/{route}/{name}"
        if route == "addemoji":
            assert pack["kind"] == "custom_emoji" and pack["entries"]
            for row in pack["entries"]:
                value = row["custom_emoji_id"]
                assert re.fullmatch(r"[1-9][0-9]{9,21}", value) and value not in ids
                ids.add(value)
    owner = packs["BibleLife_by_fStikBot"]
    assert _registry()["owner_collection"]["pack_url"] == owner["url"]
    fallback = {row["custom_emoji_id"]: row["fallback"] for row in owner["entries"]}
    assert all(fallback[value] == "🌟" for value in OWNER_IDS.values())
