"""Frozen editorial evidence only. No release loader, network or provider credentials."""

import hashlib
import json
from pathlib import Path
import re

import pytest

from scripts.lordchrist_quote_v6_native_readonly import build_attribution_spacing_v6_queue

ROOT = Path(__file__).resolve().parents[1]
PACK = ROOT / "docs/audits/2026-12-13-lordchrist-quote-reserve"
CONTENT = ROOT / "content/telegram/lordchrist"
RAW = (PACK / "evidence.json").read_bytes()
DATA = json.loads(RAW)
SECOND_RAW = (PACK / "evidence-DEF.json").read_bytes()
SECOND = json.loads(SECOND_RAW)
CARDS = DATA["cards"] + SECOND["cards"]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def test_reserve_is_a_frozen_review_not_a_release():
    assert digest(RAW) == "b65dd47e9d69881d537b25020c1e795c2c8a5984ebfdfcd3d44b313667c0fb12"
    assert digest(SECOND_RAW) == "63a0ff8336a7d78e0196ecc4774b152b2fa3a5acd872b09009d8c8b6cb2893f0"
    assert SECOND["status"] == "HOLD"
    assert [card["id"] for card in SECOND["cards"]] == list("DEF")
    assert DATA["status"] == "HOLD"
    assert [card["id"] for card in DATA["cards"]] == list("ABC")


@pytest.mark.parametrize("card", CARDS, ids=lambda card: card["id"])
def test_exact_bilingual_pair_and_reader_copy(card):
    assert card["rights"] == "HOLD" and card["independent_review"] is None
    assert card["editorial_verdict"] == "REVIEW_REQUIRED" and card["translation"] == "new_draft"
    anchor = card["source_span"].encode("utf-8" if card["id"] in "DF" else "ascii")
    assert digest(anchor) == card["span_sha256"]
    assert len(anchor) == card["byte_end_exclusive"] - card["byte_start"]
    assert re.fullmatch(r"https://github.com/GITenberg/[\w.-]+/blob/[0-9a-f]{40}/[\w.-]+#L\d+-L\d+", card["source_url"])
    raw = (PACK / f"{card['id']}.md").read_bytes()
    assert digest(raw) == card["preview_sha256"]
    text = raw.decode("utf-8").removesuffix("\n")
    assert "\u2060" not in text and len(text) < 4096
    body, credit, tags = text.split("\n\n")
    assert body.count("**") == 2 and "\n" not in body
    assert digest(body.replace("**", "").encode()) == card["translation_sha256"]
    assert re.fullmatch(r"\*— [^*\n]+\*", credit)
    assert re.fullmatch(r"#[А-ЯЁа-яё]+(?: #[А-ЯЁа-яё]+)+", tags)


def windows(text):
    words = re.findall("[а-я]+", text.lower().replace("ё", "е"))
    return {tuple(words[i : i + 10]) for i in range(len(words) - 9)}


def test_review_screen_against_library_and_quote_sources():
    # Lexical triage only. Keep document boundaries: never concatenate unrelated passages.
    known = set()
    numbers = []
    for file in ("quote-library-107.md", "quote-library-v2-160.md"):
        library = (CONTENT / file).read_text(encoding="utf-8")
        for n, body in re.findall(r"^## (\d+)\. [^\n]+\n(.*?)(?=^## |\Z)", library, re.M | re.S):
            numbers.append(int(n))
            grams = windows(" ".join(re.findall("^> (.+)$", body, re.M)))
            assert grams
            known.update(grams)
    assert sorted(numbers) == list(range(1, 161))
    for file, section, field in [
        ("successor-quotes-v1.json", "posts", "quote_ru"),
        ("quote-depth-replacements-v1.json", "entries", "quote_ru"),
        ("quote-depth-replacements-v2.json", "entries", "quote_ru"),
        ("verified-30-posts.json", "posts", "text"),
    ]:
        for row in json.loads((CONTENT / file).read_text(encoding="utf-8"))[section]:
            known.update(windows(row[field]))
    for post in build_attribution_spacing_v6_queue(ROOT).posts:
        known.update(windows(post.quote_text))
    for key in "ABCDEF":
        draft = windows((PACK / f"{key}.md").read_text(encoding="utf-8").split("\n\n")[0])
        assert draft and not draft & known
        known.update(draft)


def test_original_passages_against_archived_english_excerpts():
    def english_windows(text):
        words = re.findall("[a-z]+", text.lower())
        return {tuple(words[i : i + 10]) for i in range(len(words) - 9)}

    sources = list((CONTENT / "verified-sources").glob("*-en.txt"))
    assert len(sources) >= 30
    known = set()
    for path in sources:
        known.update(english_windows(path.read_text(encoding="utf-8")))
    for card in CARDS:
        draft = english_windows(card["source_span"])
        assert draft and not draft & known
        known.update(draft)
