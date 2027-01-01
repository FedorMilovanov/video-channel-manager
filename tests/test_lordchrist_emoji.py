import json
from pathlib import Path

import pytest

from video_channel_manager.lordchrist_emoji import CATALOG, draft_marker, load_catalog


def marker(key: str, motion: bool = False) -> str:
    return draft_marker(
        key, channel="@lordchrist", placement="l1_section",
        variant="motion" if motion else "static", custom_html=True,
    )


def test_inventory() -> None:
    data = load_catalog()
    assert len(data) == 105
    assert len({k for k, _ in data}) == 62
    assert sum((k, "motion") in data for k, v in data if v == "static") == 43
    assert data["amen_motion", "motion"].set_name == "BibleLife_by_fStikBot"
    assert marker("amen_motion", True) == '<tg-emoji emoji-id="5314406564281493240">👍</tg-emoji>'


def test_distinct_fallbacks() -> None:
    assert ">📖<" in marker("pulpit")
    assert ">✝️<" in marker("pulpit", True)
    assert marker("bible") != marker("pulpit")
    assert draft_marker("pulpit", channel="@lordchrist", placement="announcement") == "📖"


def test_no_guessing() -> None:
    assert not marker("faith")
    assert not marker("lion", True)
    assert not marker("unknown")
    assert not marker("praise_photo")
    assert not draft_marker("cross", channel="@lordchrist", placement="l2")
    assert not draft_marker("cross", channel="@deep_info_life", placement="announcement")


def test_order_independent(tmp_path: Path) -> None:
    raw = json.loads(CATALOG.read_text(encoding="utf-8"))
    raw["items"].reverse()
    path = tmp_path / "reordered.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    assert load_catalog(path) == load_catalog()


@pytest.mark.parametrize("field", ["custom_emoji_id", "key"])
def test_collisions(tmp_path: Path, field: str) -> None:
    raw = json.loads(CATALOG.read_text(encoding="utf-8"))
    raw["items"][0][field] = raw["items"][1][field]
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        load_catalog(path)
