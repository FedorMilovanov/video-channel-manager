"""Read-only quote builders must reject ambiguous bytes before digest checks."""

from pathlib import Path

import pytest

from scripts import lordchrist_quote_v6_native_readonly as native
from scripts import lordchrist_quote_v6_restyle as restyle
from video_channel_manager import telegram_quote_depth as depth
from video_channel_manager import telegram_quote_successor as successor
from video_channel_manager import telegram_successor_editorial as editorial

ROOT = Path(__file__).resolve().parents[1]
INPUTS = (
    native.SOURCE_PATH,
    restyle.MANIFEST_PATH,
    native.BILINGUAL_V3_PREVIEW_PATH,
    native.DUTCH_V4_RETRANSLATION_PATH,
    native.QUOTE_ONLY_V5_CANDIDATE_PATH,
    native.SPACING_V6_CANDIDATE_PATH,
)


@pytest.mark.parametrize("target", INPUTS, ids=lambda path: path.name)
def test_spacing_queue_rejects_shadowed_sequence_at_each_layer(tmp_path, target):
    for path in INPUTS:
        text = (ROOT / path).read_text(encoding="utf-8")
        if path == target:
            # The real value is last, so a permissive decoder still produces the sealed digest.
            assert '"sequence":' in text
            text = text.replace('"sequence":', r'"sequ\u0065nce": 999, "sequence":', 1)
        dest = tmp_path / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key: sequence"):
        native.build_attribution_spacing_v6_queue(tmp_path)


def test_both_historical_source_readers_reject_the_same_nested_collision(tmp_path):
    path = tmp_path / "source.json"
    path.write_text(
        '{"posts":[{"sequence":1,"quote_ru":"Первый.","quote_ru":"Второй.","source":{"exact_fragment":"original"}}]}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate JSON key: quote_ru"):
        depth._raw_source_first_sentence(path, 1)
    with pytest.raises(ValueError, match="duplicate JSON key: quote_ru"):
        successor.load_raw_successor_corpus(path)


@pytest.mark.parametrize(
    "read",
    [
        depth.load_depth_audit,
        depth.load_depth_replacements,
        depth.load_depth_release,
        depth.load_depth_activation,
        depth.load_depth_restore,
        successor.load_translation_ledger,
        successor.load_integrity_amendments,
        editorial.load_successor_editorial_layer,
    ],
)
def test_historical_quote_inputs_check_duplicates_before_model_validation(tmp_path, read):
    path = tmp_path / "evidence.json"
    path.write_text('{"entries":[{"id":"same","id":"same"}]}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key: id"):
        read(path)


def test_ambiguous_release_cannot_select_a_schema(tmp_path):
    path = tmp_path / "release.json"
    path.write_text('{"schema_version":1,"schema_version":2}', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON key: schema_version"):
        successor.load_successor_release(path, tmp_path / "candidate", tmp_path / "translations")
