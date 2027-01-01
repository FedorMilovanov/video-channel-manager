"""Offline lookups for explicitly permitted @lordchrist draft markers."""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

CATALOG = Path(__file__).resolve().parents[2] / "content/telegram/lordchrist/custom-emoji-catalog.json"


@dataclass(frozen=True)
class Emoji:
    key: str
    label: str
    custom_emoji_id: str
    fallback_emoji: str
    set_name: str
    format: str
    position: int

    @property
    def variant(self) -> str:
        return "static" if self.format == "webp" else "motion"


def load_catalog(path: Path = CATALOG) -> dict[tuple[str, str], Emoji]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if (raw["schema_name"], raw["schema_version"], raw["channel_username"]) != (
        "video-channel-manager.lordchrist-custom-emoji-catalog",
        1,
        "@lordchrist",
    ):
        raise ValueError("Wrong LordChrist catalog")
    index: dict[tuple[str, str], Emoji] = {}
    ids: set[str] = set()
    for data in raw["items"]:
        item = Emoji(**data)
        slot = (item.key, item.variant)
        if (
            item.set_name not in {"GBMoveEmoji", "BibleLife_by_fStikBot"}
            or item.format not in {"webp", "webm", "tgs"}
            or not re.fullmatch(r"[a-z][a-z0-9_]*", item.key)
            or not re.fullmatch(r"[0-9]{10,22}", item.custom_emoji_id)
            or not item.fallback_emoji.strip()
            or not item.label.strip()
            or item.position < 1
            or slot in index
            or item.custom_emoji_id in ids
        ):
            raise ValueError(f"Invalid or duplicate emoji {slot}")
        ids.add(item.custom_emoji_id)
        index[slot] = item
    if not index:
        raise ValueError("Empty catalog")
    return index


def draft_marker(
    key: str,
    *,
    channel: str,
    placement: str,
    variant: Literal["static", "motion"] = "static",
    custom_html: bool = False,
) -> str:
    """Return one optional marker. Never infer a key from text, order or Unicode."""
    if channel != "@lordchrist" or placement not in {"l1_section", "announcement"}:
        return ""
    if key in {"praise_photo", "bowed", "praise_light"}:
        return ""
    item = load_catalog().get((key, variant))
    if item is None:
        return ""
    if not custom_html:
        return item.fallback_emoji
    fallback = html.escape(item.fallback_emoji, quote=False)
    return f'<tg-emoji emoji-id="{item.custom_emoji_id}">{fallback}</tg-emoji>'
