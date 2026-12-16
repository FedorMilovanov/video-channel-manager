from __future__ import annotations

import base64
import copy
import importlib.util
from pathlib import Path

import pytest

SRC = Path(__file__).parents[1] / "scripts" / "tlp_remove_english_metadata.py"
SPEC = importlib.util.spec_from_file_location("tlp_remove_english_metadata", SRC)
assert SPEC and SPEC.loader
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)

VID = "xLxvXNbVxN8"
BASE = f"https://i9.ytimg.com/vi/{VID}/maxresdefault.jpg"


def signed(expiry: int, signature: str = "AOn4CLexample1") -> str:
    wire = bytearray([8])
    while expiry >= 128:
        wire.append((expiry & 127) | 128)
        expiry >>= 7
    wire.append(expiry)
    sqp = base64.urlsafe_b64encode(wire).decode("ascii").rstrip("=")
    return f"{BASE}?sqp={sqp}&rs={signature}"


def raw(url: str) -> dict:
    return {
        "id": VID,
        "snippet": {
            "channelId": module.TLP_CHANNEL,
            "defaultLanguage": "ru",
            "defaultAudioLanguage": "ru",
            "title": "Original",
            "description": "",
            "tags": ["test"],
            "categoryId": "10",
            "thumbnails": {"maxres": {"url": url, "width": 1280, "height": 720}},
        },
        "status": {"privacyStatus": "private", "publishAt": "2026-12-16T14:00:00Z"},
        "contentDetails": {"hasCustomThumbnail": True, "duration": "PT3M27S"},
        "localizations": {
            "ru": {"title": "Original", "description": ""},
            "en-US": {"title": "English", "description": ""},
        },
    }


def test_observed_signed_format_and_rotation():
    first = raw(signed(1797420600))
    second = raw(signed(1797424200, "AOn4CLexample2"))
    assert "sqp=CLjsidkG" in first["snippet"]["thumbnails"]["maxres"]["url"]
    before = copy.deepcopy(first)
    target = module.remove_english_metadata(first["localizations"])
    assert module.migration_state(second, first, target) == "before"
    second["localizations"] = target
    assert module.migration_state(second, first, target) == "after"
    assert first == before  # evidence never mutated


@pytest.mark.parametrize(
    "change",
    [
        lambda u: u.replace("/maxresdefault.jpg", "/hqdefault.jpg"),
        lambda u: u.replace("i9.ytimg.com", "i8.ytimg.com"),
        lambda u: u.replace("ytimg.com", "example.com"),
        lambda u: u.replace(VID, "AAAAAAAAAAA"),
        lambda u: u + "&extra=1",
        lambda u: u + "&rs=duplicate",
        lambda u: u.replace("CLjsidkG", "CLjsidkGEAE"),
        lambda u: u.replace("CLjsidkG", "bad"),
        lambda u: u.replace("AOn4CLexample1", "unknown"),
        lambda u: BASE,
    ],
)
def test_unknown_or_semantic_url_drift_blocks(change):
    before = raw(signed(1797420600))
    live = raw(change(before["snippet"]["thumbnails"]["maxres"]["url"]))
    assert (
        module.migration_state(live, before, module.remove_english_metadata(before["localizations"]))
        == "protected_drift"
    )


@pytest.mark.parametrize("field", ["width", "title", "tags", "publishAt", "hasCustomThumbnail", "thumbnail_key"])
def test_other_protected_state_remains_strict(field):
    before = raw(signed(1797420600))
    live = raw(signed(1797424200))
    if field == "width":
        live["snippet"]["thumbnails"]["maxres"]["width"] = 640
    elif field == "publishAt":
        live["status"]["publishAt"] = "2026-12-17T14:00:00Z"
    elif field == "hasCustomThumbnail":
        live["contentDetails"][field] = False
    elif field == "thumbnail_key":
        live["snippet"]["thumbnails"]["high"] = live["snippet"]["thumbnails"].pop("maxres")
    else:
        live["snippet"][field] = "changed"
    assert (
        module.migration_state(live, before, module.remove_english_metadata(before["localizations"]))
        == "protected_drift"
    )


def test_non_english_locale_drift_still_blocks():
    before = raw(signed(1797420600))
    live = raw(signed(1797424200))
    live["localizations"]["ru"]["description"] = "manual edit"
    assert module.migration_state(live, before, module.remove_english_metadata(before["localizations"])) == "map_drift"
