from __future__ import annotations

from pathlib import Path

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
