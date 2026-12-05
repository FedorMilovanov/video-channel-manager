from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from video_channel_manager.cli.stories import caption_metrics, image_metrics, stories_app


def test_unicode_and_regression_counts() -> None:
    report = caption_metrics("я" * 2027 + "a" * 483, 2048)
    assert (report["code_points"], report["utf8_bytes"], report["utf16_units"]) == (2510, 4537, 2510)
    assert report["remaining"] == -462 and report["utf8_byte_difference"] == 2489
    assert report["status"] == "FAIL"
    report = caption_metrics("ё😀e\u0301\r\n\u2800\n#тег", 2048)
    final = "ё😀e\u0301\n\u2800\n#тег"
    assert report["code_points"] == len(final)
    assert report["utf16_units"] == len(final) + 1
    assert report["utf8_bytes"] == len(final.encode())
    assert report["sha256"] == hashlib.sha256(final.encode()).hexdigest()
    assert report["watched_characters"] == {"U+2800": 1}
    assert report["line_endings_normalized"] is True
    assert caption_metrics("я" * 2048, 2048)["status"] == "PASS"
    assert caption_metrics("я" * 2049, 2048)["status"] == "FAIL"
    assert caption_metrics("я" * 2047, 2048)["status"] == "PASS"
    assert caption_metrics(" \n", 2048)["status"] == "FAIL"
    assert caption_metrics("**x**  y", 2048)["review_markup"] is True
    assert caption_metrics("**x**  y", 2048)["review_whitespace"] is True


def test_image_hold_without_pillow(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert image_metrics(b"image", 1080, 1920)["status"] == "HOLD"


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
    assert report["ready_for_manual_story"] is False
    assert report["caption"]["utf8_bytes"] == 4096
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
