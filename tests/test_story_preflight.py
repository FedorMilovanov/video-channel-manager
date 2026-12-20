from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from video_channel_manager.cli.app import app
from video_channel_manager.cli.stories import caption_metrics, image_metrics, stories_app


def test_unicode_counts_and_boundaries() -> None:
    report = caption_metrics("я" * 2027 + "a" * 483, 2048)
    assert (report["code_points"], report["utf8_bytes"], report["utf16_units"]) == (2510, 4537, 2510)
    assert report["remaining"] == -462 and report["utf8_byte_difference"] == 2489
    assert report["status"] == "FAIL"
    assert caption_metrics("я" * 2047, 2048)["status"] == "PASS"
    assert caption_metrics("я" * 2048, 2048)["status"] == "PASS"
    assert caption_metrics("я" * 2049, 2048)["status"] == "FAIL"
    assert caption_metrics("я" * 2047 + "😀", 2048)["code_points"] == 2048
    assert caption_metrics("я" * 2047 + "😀", 2048)["utf16_units"] == 2049
    assert caption_metrics("я" * 2048 + "😀", 2048)["status"] == "FAIL"


def test_unicode_normalization_is_not_implicit_and_controls_are_reported() -> None:
    source = "ё😀e\u0301\r\n👨‍👩‍👧‍👦 ✈️\u00a0\u2060\u200b\u200c\u2800\ufeff\n#тег"
    final = source.replace("\r\n", "\n")
    report = caption_metrics(source, 2048)
    assert report["code_points"] == len(final)
    assert report["utf16_units"] == len(final.encode("utf-16-le")) // 2
    assert report["utf8_bytes"] == len(final.encode("utf-8"))
    assert report["sha256"] == hashlib.sha256(final.encode("utf-8")).hexdigest()
    assert report["line_endings_normalized"] is True
    assert report["watched_characters"] == {
        "U+00A0": 1,
        "U+200B": 1,
        "U+200C": 1,
        "U+200D": 3,
        "U+2060": 1,
        "U+2800": 1,
        "U+FEFF": 1,
        "U+FE0F": 1,
    }
    assert report["review_controls"] is True
    assert report["control_characters"]["U+200D"] == 3
    assert report["unbalanced_pairs"] == []
    assert report["review_punctuation"] is False
    assert "é" not in final


def test_caption_warns_on_whitespace_markup_quotes_and_punctuation() -> None:
    report = caption_metrics(" **сырой** текст  \n«Незакрытая фраза , !!!", 2048)
    assert report["review_whitespace"] is True
    assert report["review_markup"] is True
    assert report["unbalanced_pairs"] == ["unclosed «"]
    assert report["review_punctuation"] is True
    assert caption_metrics(" \n", 2048)["status"] == "FAIL"
    assert caption_metrics("»лишняя", 2048)["unbalanced_pairs"] == ["unexpected »"]


@pytest.mark.parametrize("caption", ["текст\0ещё", "\x01", "\u200e", "\u202e", " \u2066\u2069\n"])
def test_nul_or_controls_without_visible_content_fail(caption: str) -> None:
    assert caption_metrics(caption, 2048)["status"] == "FAIL"


def test_image_hold_without_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert image_metrics(b"image", 1080, 1920)["status"] == "HOLD"


def test_image_decoder_contract_without_optional_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    """Exercise the adapter boundary, not real PNG decoding; the Pillow test covers actual bytes."""
    first = MagicMock()
    first.__enter__.return_value = first
    first.format = "PNG"
    first.size = (12, 16)
    first.n_frames = 1
    second = MagicMock()
    second.__enter__.return_value = second
    decoder = SimpleNamespace(
        open=MagicMock(side_effect=[first, second]),
        DecompressionBombWarning=RuntimeWarning,
        DecompressionBombError=RuntimeError,
    )
    monkeypatch.setitem(sys.modules, "PIL", SimpleNamespace(Image=decoder))

    payload = b"decoder test fixture"
    report = image_metrics(payload, 12, 16)
    assert report["status"] == "PASS"
    assert (report["format"], report["width"], report["height"]) == ("PNG", 12, 16)
    assert report["sha256"] == hashlib.sha256(payload).hexdigest()
    assert report["bytes"] == len(payload)
    first.verify.assert_called_once_with()
    second.load.assert_called_once_with()
    assert decoder.open.call_count == 2

    decoder.open.reset_mock(side_effect=True)
    decoder.open.return_value = first
    first.verify.reset_mock()
    assert image_metrics(payload, 16, 12)["status"] == "FAIL"
    assert decoder.open.call_count == 1
    first.verify.assert_not_called()

    decoder.open.reset_mock()
    first.n_frames = 2
    assert image_metrics(payload, 12, 16)["status"] == "FAIL"
    assert decoder.open.call_count == 1
    first.verify.assert_not_called()

    decoder.open.side_effect = OSError("broken image")
    assert image_metrics(payload, 12, 16)["status"] == "FAIL"


def test_image_exact_decode_and_format() -> None:
    image_module = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    image_module.new("RGB", (12, 16)).save(buffer, format="PNG")
    data = buffer.getvalue()
    report = image_metrics(data, 12, 16)
    assert report["status"] == "PASS"
    assert report["sha256"] == hashlib.sha256(data).hexdigest()
    assert report["bytes"] == len(data)
    assert image_metrics(data, 16, 12)["status"] == "FAIL"
    assert image_metrics(data[:16], 12, 16)["status"] == "FAIL"
    jpeg = io.BytesIO()
    image_module.new("RGB", (12, 16)).save(jpeg, format="JPEG")
    assert image_metrics(jpeg.getvalue(), 12, 16)["status"] == "FAIL"


@pytest.mark.parametrize("default_image", [False, True])
def test_multiframe_png_is_rejected(default_image: bool) -> None:
    image_module = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    first = image_module.new("RGB", (12, 16), "red")
    second = image_module.new("RGB", (12, 16), "blue")
    first.save(buffer, format="PNG", save_all=True, default_image=default_image, append_images=[second])
    with image_module.open(io.BytesIO(buffer.getvalue())) as decoded:
        assert decoded.format == "PNG"
        assert decoded.n_frames == 2
    assert image_metrics(buffer.getvalue(), 12, 16)["status"] == "FAIL"


def test_cli_never_certifies_device_or_provider(tmp_path: Path) -> None:
    image_module = pytest.importorskip("PIL.Image")
    caption = tmp_path / "caption.txt"
    caption.write_bytes("я".encode() * 2048)
    image = tmp_path / "story.png"
    image_module.new("RGB", (12, 16)).save(image)
    runner = CliRunner()
    result = runner.invoke(stories_app, [str(caption), str(image), "--width", "12", "--height", "16"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.output)
    assert report["status"] == "HOLD" and report["technical_status"] == "PASS"
    assert report["length_preflight"] == "PASS" and report["server_acceptance"] == "not_tested"
    assert report["manifest_status"] == "HOLD"
    assert report["ready_for_manual_story"] is False
    assert report["caption"]["utf8_bytes"] == 4096
    assert report["caption"]["file_sha256"] == hashlib.sha256(caption.read_bytes()).hexdigest()
    assert report["device_copy_qa"] == "HOLD" and report["provider_writes_authorized"] is False
    assert report["effective_limit_qa"] == "HOLD"
    assert report["limit_source"] == "documented_baseline"
    result = runner.invoke(
        stories_app,
        [str(caption), str(image), "--limit", "2047", "--width", "12", "--height", "16"],
    )
    assert result.exit_code == 2
    assert json.loads(result.output)["limit_source"] == "operator_supplied"


def test_cli_invalid_input(tmp_path: Path) -> None:
    result = CliRunner().invoke(stories_app, [str(tmp_path / "missing"), str(tmp_path / "missing.png")])
    assert result.exit_code == 2
    assert json.loads(result.output)["status"] == "FAIL"


def test_cli_missing_decoder_holds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    caption = tmp_path / "caption.txt"
    caption.write_text("История", encoding="utf-8")
    image = tmp_path / "story.png"
    image.write_bytes(b"not verified")
    result = CliRunner().invoke(stories_app, [str(caption), str(image)])
    assert result.exit_code == 2
    report = json.loads(result.output)
    assert report["status"] == "HOLD" and report["technical_status"] == "HOLD"
    assert report["image"]["status"] == "HOLD"


def test_stories_command_is_registered_in_main_cli() -> None:
    result = CliRunner().invoke(app, ["content", "stories", "check", "--help"])
    assert result.exit_code == 0, result.output
    assert "Observed Story limit" in result.output


@pytest.mark.parametrize(
    "blank",
    ["\u115f", "\u1160", "\u3164", "\uffa0", "\u2800", "\u0301", "\u093e", "\u20dd", "\ufe0e", "\U000e0100", "\ue000"],
)
def test_story_requires_a_base_character_without_stripping_marks(blank: str) -> None:
    assert caption_metrics(blank * 3 + "\n", 2048)["status"] == "FAIL"
    for base in ("한", "7", "!", "😀"):
        text = base + blank
        report = caption_metrics(text, 2048)
        assert report["status"] == "PASS"
        assert report["sha256"] == hashlib.sha256(text.encode()).hexdigest()
