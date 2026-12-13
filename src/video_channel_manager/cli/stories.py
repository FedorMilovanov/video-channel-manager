"""Local-only preflight for personal Telegram Stories, not publication authority."""

from __future__ import annotations

import hashlib
import io
import json
import re
import unicodedata
import warnings
from collections import Counter
from pathlib import Path
from typing import Annotated

import typer

stories_app = typer.Typer(no_args_is_help=True, help="Prepare and check personal Telegram Stories offline.")
BASELINE_LIMIT = 2048
WATCH_CHARACTERS = "\u00a0\u200b\u200c\u200d\u2060\u2800\ufeff\ufe0f"


def caption_metrics(text: str, limit: int) -> dict[str, object]:
    final = text.replace("\r\n", "\n").replace("\r", "\n")
    encoded = final.encode("utf-8")
    count = len(final)
    watched = Counter(f"U+{ord(char):04X}" for char in final if char in WATCH_CHARACTERS)
    controls = Counter(
        f"U+{ord(char):04X}" for char in final if char != "\n" and unicodedata.category(char) in {"Cc", "Cf", "Cs"}
    )
    pairs = (("«", "»"), ("“", "”"), ("(", ")"), ("[", "]"))
    unbalanced_pairs: list[str] = []
    for opening, closing in pairs:
        depth = 0
        for char in final:
            if char == opening:
                depth += 1
            elif char == closing:
                depth -= 1
                if depth < 0:
                    unbalanced_pairs.append(f"unexpected {closing}")
                    break
        if depth > 0:
            unbalanced_pairs.append(f"unclosed {opening}")
    suspicious_punctuation = bool(re.search(r"\s+[,.!?;:]", final) or re.search(r"[!?]{2,}", final) or unbalanced_pairs)
    return {
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "code_points": count,
        "utf8_bytes": len(encoded),
        "utf16_units": len(final.encode("utf-16-le")) // 2,
        "limit": limit,
        "remaining": limit - count,
        "utf8_byte_difference": len(encoded) - limit,
        "status": (
            "PASS"
            if 0 < count <= limit
            and "\x00" not in final
            and any(
                not char.isspace()
                and char not in WATCH_CHARACTERS
                and unicodedata.category(char) not in {"Cc", "Cf", "Cs"}
                for char in final
            )
            else "FAIL"
        ),
        "watched_characters": dict(sorted(watched.items())),
        "control_characters": dict(sorted(controls.items())),
        "unbalanced_pairs": unbalanced_pairs,
        "review_controls": bool(controls),
        "review_whitespace": any(line != line.strip() or "  " in line for line in final.split("\n")) or "\t" in final,
        "review_markup": any(marker in final for marker in ("*", "__", "<b>", "<i>", "</b>", "</i>", "<a ")),
        "review_punctuation": suspicious_punctuation,
        "line_endings_normalized": final != text,
    }


def image_metrics(data: bytes, width: int, height: int) -> dict[str, object]:
    result: dict[str, object] = {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    try:
        from PIL import Image
    except ImportError:
        return {**result, "status": "HOLD", "reason": "Pillow is required to decode and verify the PNG."}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                actual_format = image.format
                size = image.size
                if actual_format != "PNG" or size != (width, height):
                    return {
                        **result,
                        "format": actual_format,
                        "width": size[0],
                        "height": size[1],
                        "status": "FAIL",
                    }
                if getattr(image, "n_frames", 1) != 1:
                    return {**result, "status": "FAIL", "reason": "A single-frame PNG is required."}
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
    except (
        OSError,
        ValueError,
        SyntaxError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ):
        return {**result, "status": "FAIL", "reason": "Image could not be decoded and verified."}
    return {
        **result,
        "format": actual_format,
        "width": size[0],
        "height": size[1],
        "status": "PASS",
    }


@stories_app.command("check")
def check_story(
    caption: Path,
    image: Path,
    limit: Annotated[int | None, typer.Option(min=1, help="Observed Story limit; omit for baseline.")] = None,
    width: Annotated[int, typer.Option(min=1)] = 1080,
    height: Annotated[int, typer.Option(min=1)] = 1920,
) -> None:
    """Report exact local artifact identity and caption metrics; never post anything."""
    try:
        raw = caption.read_bytes()
        caption_report = caption_metrics(raw.decode("utf-8"), limit if limit is not None else BASELINE_LIMIT)
        caption_report["file_sha256"] = hashlib.sha256(raw).hexdigest()
        image_report = image_metrics(image.read_bytes(), width, height)
    except (OSError, UnicodeError) as exc:
        typer.echo(json.dumps({"status": "FAIL", "reason": str(exc)}, ensure_ascii=False))
        raise typer.Exit(2) from exc
    technical = (caption_report["status"], image_report["status"])
    status = "FAIL" if "FAIL" in technical else "HOLD" if "HOLD" in technical else "PASS"
    report = {
        "status": "FAIL" if status == "FAIL" else "HOLD",
        "technical_status": status,
        "length_preflight": caption_report["status"],
        "server_acceptance": "not_tested",
        "manifest_status": "HOLD",
        "ready_for_manual_story": False,
        "caption_path": str(caption.resolve()),
        "image_path": str(image.resolve()),
        "caption": caption_report,
        "image": image_report,
        "limit_source": "operator_supplied" if limit is not None else "documented_baseline",
        "effective_limit_qa": "HOLD",
        "source_provenance": "HOLD",
        "rights_qa": "HOLD",
        "design_qa": "HOLD",
        "device_copy_qa": "HOLD",
        "device_visual_qa": "HOLD",
        "owner_publication": "not_confirmed",
        "provider_writes_authorized": False,
    }
    typer.echo(json.dumps(report, ensure_ascii=False, indent=2))
    if status != "PASS":
        raise typer.Exit(2)
