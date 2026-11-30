from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.telegram_custom_emoji_catalog import (
    build_capability_canary_html,
    load_custom_emoji_catalog,
    render_digit,
    render_role,
)

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "content/telegram/svodka/custom-emoji-catalog.json"


def test_catalog_preserves_all_verified_ids_and_curated_number_sets() -> None:
    catalog = load_custom_emoji_catalog(CATALOG_PATH)

    assert len(catalog.items) == 67
    assert catalog.source_message_ids == (12, 17, 20, 23)
    assert catalog.verification_comment_id == 5243872092
    assert catalog.provider_write_performed is False
    assert catalog.item_for_digit(1).custom_emoji_id == "5426972640587853090"
    assert catalog.item_for_digit(1, style="alternate").custom_emoji_id == "5305763715692377402"
    assert catalog.item_for_digit(1, style="compact").custom_emoji_id == "5280847291853326996"
    assert catalog.item_for_role("science.microscope").custom_emoji_id == "5379679518740978720"
    assert catalog.item_for_role("history.scroll").custom_emoji_id == "5458834606365092343"
    assert len(catalog.check_variants) == 4


def test_catalog_renders_exact_tg_emoji_fallbacks() -> None:
    catalog = load_custom_emoji_catalog(CATALOG_PATH)

    assert render_digit(catalog, 1) == ('<tg-emoji emoji-id="5426972640587853090">1️⃣</tg-emoji>')
    assert render_role(catalog, "science.microscope") == ('<tg-emoji emoji-id="5379679518740978720">🔬</tg-emoji>')
    html = build_capability_canary_html(catalog)
    assert html.count("<tg-emoji ") == 3
    assert "<b>СВОДКА — проверка оформления</b>" in html
    assert "<i>Исторический акцент</i>" in html


def test_catalog_digest_is_content_addressed_and_lookup_helpers_agree() -> None:
    catalog = load_custom_emoji_catalog(CATALOG_PATH)

    assert catalog.digest.startswith("sha256:") and len(catalog.digest) == len("sha256:") + 64
    assert load_custom_emoji_catalog(CATALOG_PATH).digest == catalog.digest
    assert catalog.by_id["5426972640587853090"] is catalog.item_for_digit(1)
    assert catalog.item_for_digit(5, style="compact").fallback_emoji.startswith("5")
    with pytest.raises(ValueError, match="unknown custom emoji role"):
        catalog.item_for_role("science.unknown")


def test_catalog_rejects_digit_outside_verified_number_sets() -> None:
    catalog = load_custom_emoji_catalog(CATALOG_PATH)

    with pytest.raises(ValueError, match="between 0 and 9"):
        catalog.item_for_digit(10)
    with pytest.raises(ValueError, match="unavailable in number style 'compact'"):
        catalog.item_for_digit(6, style="compact")
    with pytest.raises(ValueError, match="unavailable in number style 'wide'"):
        catalog.item_for_digit(1, style="wide")


def test_catalog_integrity_rejects_drift_from_the_verified_exemplars(tmp_path: Path) -> None:
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

    def mutated(change) -> Path:
        candidate = json.loads(json.dumps(payload))
        change(candidate)
        path = tmp_path / "catalog.json"
        path.write_text(json.dumps(candidate, ensure_ascii=False), encoding="utf-8")
        return path

    with pytest.raises(ValueError, match="exactly the 67"):
        load_custom_emoji_catalog(mutated(lambda data: data["items"].pop()))
    with pytest.raises(ValueError, match="four verified historical exemplars"):
        load_custom_emoji_catalog(mutated(lambda data: data["source_message_ids"].append(99)))
    with pytest.raises(ValueError, match="crosses sticker-set identity"):
        load_custom_emoji_catalog(
            mutated(lambda data: data["number_sets"]["primary"]["digits"].update({"1": "5305763715692377402"}))
        )
    with pytest.raises(ValueError, match="references unknown custom emoji"):
        load_custom_emoji_catalog(mutated(lambda data: data["roles"].update({"science.unknown": "0"})))
    with pytest.raises(ValueError, match="verified check-mark"):
        load_custom_emoji_catalog(mutated(lambda data: data["check_variants"].__setitem__(0, "5426972640587853090")))
    with pytest.raises(ValueError, match="invalid Svodka custom emoji catalog"):
        load_custom_emoji_catalog(tmp_path / "missing.json")
