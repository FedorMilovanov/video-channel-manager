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
REVISION = PACK.parent / "2026-12-14-lordchrist-quote-reserve-v2"
REVISED_RAW = (REVISION / "evidence.json").read_bytes()
REVISED = json.loads(REVISED_RAW)["cards"]


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def test_reserve_is_a_frozen_review_not_a_release():
    assert digest(RAW) == "b65dd47e9d69881d537b25020c1e795c2c8a5984ebfdfcd3d44b313667c0fb12"
    assert digest(SECOND_RAW) == "63a0ff8336a7d78e0196ecc4774b152b2fa3a5acd872b09009d8c8b6cb2893f0"
    assert SECOND["status"] == "HOLD"
    assert [card["id"] for card in SECOND["cards"]] == list("DEF")
    assert DATA["status"] == "HOLD"
    assert [card["id"] for card in DATA["cards"]] == list("ABC")


def test_revision_preserves_exact_predecessor_and_only_extends_muller():
    assert digest(REVISED_RAW) == "f24f548072942a9817f9bc1e0b53ee68bc36c30fc364cea5708af2fc4a0b785e"
    assert json.loads(REVISED_RAW) == {"status": "HOLD", "revision": 2, "cards": REVISED}
    for old, new in zip(CARDS, REVISED, strict=True):
        assert old["id"] == new["id"]
        assert old["preview_sha256"] == new["previous_preview_sha256"]
        assert old["translation_sha256"] != new["translation_sha256"]
        name = f"{old['id']}.md"
        assert (PACK / name).read_bytes().split(b"\n\n")[1:] == (REVISION / name).read_bytes().split(b"\n\n")[1:]
        for field in ("file_sha256", "git_blob", "byte_end_exclusive"):
            assert old[field] == new[field]
        if new["id"] == "C":
            assert new["source_url"] == old["source_url"].replace("#L1814-", "#L1807-")
            assert new["byte_start"] == 113449 < old["byte_start"]
            assert new["source_span"].endswith(old["source_span"])
        else:
            for field in ("source_url", "byte_start", "source_span", "span_sha256"):
                assert old[field] == new[field]


@pytest.mark.parametrize(
    ("folder", "card"),
    [(folder, card) for folder, cards in [(PACK, CARDS), (REVISION, REVISED)] for card in cards],
    ids=[f"{version}-{key}" for version in ("v1", "v2") for key in "ABCDEF"],
)
def test_exact_bilingual_pair_and_reader_copy(folder, card):
    assert card["rights"] == "HOLD" and card["independent_review"] is None
    assert card["editorial_verdict"] == "REVIEW_REQUIRED" and card["translation"] == "new_draft"
    anchor = card["source_span"].encode("utf-8" if card["id"] in "DF" else "ascii")
    assert digest(anchor) == card["span_sha256"]
    assert len(anchor) == card["byte_end_exclusive"] - card["byte_start"]
    assert re.fullmatch(r"https://github.com/GITenberg/[\w.-]+/blob/[0-9a-f]{40}/[\w.-]+#L\d+-L\d+", card["source_url"])
    raw = (folder / f"{card['id']}.md").read_bytes()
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


@pytest.mark.parametrize("folder", [PACK, REVISION], ids=["v1", "v2"])
def test_review_screen_against_library_and_quote_sources(folder):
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
        ("archived-old-queues/verified-30-posts.json", "posts", "text"),
    ]:
        for row in json.loads((CONTENT / file).read_text(encoding="utf-8"))[section]:
            known.update(windows(row[field]))
    for post in build_attribution_spacing_v6_queue(ROOT).posts:
        known.update(windows(post.quote_text))
    for key in "ABCDEF":
        draft = windows((folder / f"{key}.md").read_text(encoding="utf-8").split("\n\n")[0])
        assert draft and not draft & known
        known.update(draft)


def english_windows(text, size=10):
    words = re.findall("[a-z]+", text.lower())
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


@pytest.mark.parametrize("cards", [CARDS, REVISED], ids=["v1", "v2"])
def test_original_passages_against_archived_english_excerpts(cards):
    sources = list((CONTENT / "verified-sources").glob("*-en.txt"))
    assert len(sources) >= 30
    known = set()
    for path in sources:
        known.update(english_windows(path.read_text(encoding="utf-8")))
    for card in cards:
        draft = english_windows(card["source_span"])
        assert draft and not draft & known
        known.update(draft)


def source_matches(fragment, passage):
    # A complete short anchor is a review hint too. Never join a start and an
    # end across an unverified gap or lower the threshold for longer excerpts.
    size = min(10, len(re.findall("[a-z]+", fragment.lower())))
    assert size > 0
    return english_windows(fragment, size) & english_windows(passage, size)


@pytest.mark.parametrize(
    ("file", "section", "count", "fields"),
    [
        ("quote-depth-replacements-v1.json", "entries", 21, ("exact_fragment",)),
        ("successor-quotes-v1.json", "posts", 60, ("exact_fragment",)),
        ("archived-old-queues/verified-30-posts.json", "posts", 30, ("anchor_start", "anchor_end")),
        ("verified-30-posts.json", "posts", 30, ("anchor_start", "anchor_end")),
    ],
)
def test_reserve_against_english_source_registers(file, section, count, fields):
    rows = json.loads((CONTENT / file).read_text(encoding="utf-8"))[section]
    assert len(rows) == count
    for row in rows:
        source = row["source"]
        assert source["original_language"] == "en"
        for field in fields:
            for card in CARDS + REVISED:
                matches = source_matches(source[field], card["source_span"])
                assert not matches, (card["id"], source["url"], field, matches)


def test_same_source_can_escape_russian_word_windows():
    # Historical control: same opening sentence in two translations (#1566 / #1606).
    rows = json.loads((CONTENT / "quote-depth-replacements-v1.json").read_text(encoding="utf-8"))["entries"]
    older = next(row for row in rows if row["replacement_key"] == "spurgeon-sovereignty-comfort")
    queue = build_attribution_spacing_v6_queue(ROOT)
    newer = next(post for post in queue.posts if post.publication_id == "lordchrist-spurgeon-divine-sovereignty")
    assert windows(older["quote_ru"]) and windows(newer.text)
    assert not windows(older["quote_ru"]) & windows(newer.text)
    posts = json.loads((CONTENT / "verified-30-posts.json").read_text(encoding="utf-8"))["posts"]
    source = next(row["source"] for row in posts if row["publication_id"] == newer.publication_id)
    assert older["source"]["url"] == source["url"] == newer.source.url
    assert older["source"]["exact_fragment"] == source["anchor_start"]
    passage = (CONTENT / "verified-sources/03-spurgeon-divine-sovereignty-en.txt").read_text(encoding="utf-8")
    assert source_matches(older["source"]["exact_fragment"], passage)
    short = next(row for row in rows if row["replacement_key"] == "ryle-cost-nothing")["source"]["exact_fragment"]
    assert not english_windows(short)
    assert source_matches(short, f"Before. {short.upper()} After.")
    assert not source_matches(short, short.replace("worth", "costs"))
