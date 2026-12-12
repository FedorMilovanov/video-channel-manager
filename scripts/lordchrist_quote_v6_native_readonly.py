"""Native, entirely provider-inert bridge for the source-bound thirty quote-v6 cards.

The v6 candidate is not a signed production release.  This module gives the
existing Telegram presentation and immutable-ledger code exact, typed inputs
while deliberately refusing to convey execution authority.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from video_channel_manager.telegram_models import SHA256_PATTERN

SOURCE_PATH = Path("docs/audits/2026-11-06-lordchrist-quote-v6-provider-payload-candidate-inert.json")
NATIVE_SCHEMA = "video-channel-manager.telegram-quote-v6-native-queue"
RENDER_RE = re.compile(r"\A<blockquote>(.*?)</blockquote>\n<i>(.*?)</i>\n\n(.*)\Z", re.DOTALL)
ID_RE = re.compile(r"^lordchrist-[a-z0-9][a-z0-9-]{4,100}$")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()


class QuoteV6Source(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    author: str = Field(min_length=2, max_length=160)
    work: str = Field(min_length=2, max_length=320)
    url: str = Field(pattern=r"^https://")
    original_english_span_sha256: str = Field(pattern=SHA256_PATTERN)
    original_ru_quote_sha256: str = Field(pattern=SHA256_PATTERN)


class QuoteV6NativePost(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = Field(ge=1, le=30)
    publication_id: str = Field(pattern=ID_RE.pattern)
    title: str = Field(min_length=2, max_length=160)
    text: str = Field(min_length=100, max_length=4096)
    quote_text: str = Field(min_length=50, max_length=3000)
    attribution_line: str = Field(min_length=8, max_length=300)
    hashtags: str = Field(min_length=5, max_length=400)
    html_text: str = Field(min_length=100)
    source_payload_sha256: str = Field(pattern=SHA256_PATTERN)
    render_html_sha256: str = Field(pattern=SHA256_PATTERN)
    source: QuoteV6Source
    presentation_style: Literal[
        "legacy_blockquote",
        "inline_emphasis",
        "editorial_short_v3",
        "editorial_l1_v3",
        "editorial_short_v6",
    ] = "legacy_blockquote"

    @model_validator(mode="after")
    def exact_render_binding(self) -> "QuoteV6NativePost":
        if self.quote_text != self.quote_text.strip():
            raise ValueError("quote contains unreviewed leading/trailing whitespace")
        if self.presentation_style in {"editorial_short_v3", "editorial_l1_v3", "editorial_short_v6"}:
            return _validate_editorial_v3(self)
        if not self.quote_text.startswith("«") or not self.quote_text.endswith("»"):
            raise ValueError("quote boundaries missing")
        if self.attribution_line != self.attribution_line.strip() or not self.attribution_line.startswith("— "):
            raise ValueError("attribution must be a single reviewed line prefixed with em dash")
        if "\n" in self.attribution_line:
            raise ValueError("attribution must occupy one line")
        if not self.attribution_line.removeprefix("— ").startswith(self.source.author + ","):
            raise ValueError("source author and reader attribution differ")
        if self.presentation_style == "inline_emphasis":
            return _validate_inline_emphasis(self)
        expected_html = (
            "<blockquote>"
            + html.escape(self.quote_text, quote=True)
            + "</blockquote>\n<i>"
            + html.escape(self.attribution_line, quote=True)
            + "</i>\n\n"
            + html.escape(self.hashtags, quote=True)
        )
        if self.html_text != expected_html or self.render_html_sha256 != _sha(expected_html):
            raise ValueError("v6 provider HTML differs from source-bound candidate")
        if self.text != self.quote_text + "\n" + self.attribution_line + "\n\n" + self.hashtags:
            raise ValueError("v6 plain text differs from provider HTML")
        if any(not tag.startswith("#") for tag in self.hashtags.split()) or not 2 <= len(self.hashtags.split()) <= 8:
            raise ValueError("unreviewed v6 hashtag structure")
        if len(self.text.encode("utf-16-le")) // 2 > 4096:
            raise ValueError("Telegram UTF-16 limit exceeded")
        payload = {
            "publication_id": self.publication_id,
            "project_key": "lord-god-strength",
            "channel_username": "@lordchrist",
            "html_text": self.html_text,
            "parse_mode": "HTML",
            "link_preview_disabled": True,
        }
        if self.source_payload_sha256 != _sha(_canonical(payload)):
            raise ValueError("v6 provider payload SHA does not bind exact HTML and target")
        if self.source.original_ru_quote_sha256 != _sha(self.quote_text[1:-1]):
            raise ValueError("quoted Russian words differ from source proof")
        return self

    @property
    def payload_sha256(self) -> str:
        return self.source_payload_sha256


class QuoteV6NativeQueue(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-quote-v6-native-queue"]
    schema_version: Literal[1]
    project_key: Literal["lord-god-strength"]
    channel_username: Literal["@lordchrist"]
    release_state: Literal["provider_inert_candidate"]
    provider_writes_authorized: Literal[False]
    candidate_digest: str = Field(pattern=SHA256_PATTERN)
    posts: tuple[QuoteV6NativePost, ...]

    @model_validator(mode="after")
    def exact_queue_binding(self) -> "QuoteV6NativeQueue":
        if len(self.posts) != 30 or [post.sequence for post in self.posts] != list(range(1, 31)):
            raise ValueError("v6 must have thirty contiguous source-bound cards")
        ids = [post.publication_id for post in self.posts]
        if len(set(ids)) != 30:
            raise ValueError("duplicate v6 publication IDs")
        digest_input = [
            {
                "publication_id": post.publication_id,
                "candidate_payload_sha256": post.payload_sha256,
                "quoted_russian_sha256": post.source.original_ru_quote_sha256,
            }
            for post in self.posts
        ]
        if self.candidate_digest != _sha(_canonical(digest_input)):
            raise ValueError("candidate digest changed after source review")
        return self

    @property
    def digest(self) -> str:
        # This is a review candidate identity, explicitly NOT a signed release identity.
        return self.candidate_digest

    @property
    def post_ids(self) -> frozenset[str]:
        return frozenset(post.publication_id for post in self.posts)

    @property
    def post_by_id(self) -> dict[str, QuoteV6NativePost]:
        return {post.publication_id: post for post in self.posts}


def build_quote_v6_native_queue(source_path: Path) -> QuoteV6NativeQueue:
    """In-memory adapter only: no file/state/API writes and no approval promotion."""

    raw = json.loads(source_path.read_text(encoding="utf-8"))
    if (
        raw.get("schema_name") != "video-channel-manager.lordchrist-quote-v6-payload-candidate-inert"
        or raw.get("project_key") != "lord-god-strength"
        or raw.get("channel_username") != "@lordchrist"
        or raw.get("new_release_digest") is not None
        or raw.get("read_only") is not True
        or raw.get("live_schedule_enabled") is not False
        or raw.get("provider_write_authorization") is not False
        or raw.get("approved_new_queue") is not False
        or raw.get("rights_review_complete") is not False
        or raw.get("full_bilingual_review_complete") is not False
        or raw.get("responsible_editor_approval") is not False
        or raw.get("historical_v4_replay_authorized") is not False
    ):
        raise ValueError("v6 candidate changed its immutable provider-inert review boundary")
    items = raw.get("items")
    if not isinstance(items, list) or len(items) != 30:
        raise ValueError("exactly thirty candidate records required")
    posts: list[QuoteV6NativePost] = []
    for index, item in enumerate(items, start=1):
        if item.get("sequence") != index or item.get("provider_write_authorization") is not False:
            raise ValueError("v6 card identity or authorization changed")
        if item.get("rights_review_complete") is not False or item.get("responsible_editor_approval") is not False:
            raise ValueError("v6 card did not retain the rights/editorial hold")
        match = RENDER_RE.fullmatch(item["html_text"])
        if match is None:
            raise ValueError("v6 candidate contains unparseable provider HTML")
        quoted, attribution, hashtags = (html.unescape(v) for v in match.groups())
        author, separator, work = attribution.removeprefix("— ").partition(", ")
        if not separator or not author or not work:
            raise ValueError("v6 reader attribution is incomplete")
        post = QuoteV6NativePost(
            sequence=index,
            publication_id=item["publication_id"],
            title=author,
            text=quoted + "\n" + attribution + "\n\n" + hashtags,
            quote_text=quoted,
            attribution_line=attribution,
            hashtags=hashtags,
            html_text=item["html_text"],
            source_payload_sha256=item["candidate_payload_sha256"],
            render_html_sha256=item["source_render_html_sha256"],
            source=QuoteV6Source(
                author=author,
                work=work,
                url=item["source_url"],
                original_english_span_sha256=item["historical_english_span_sha256"],
                original_ru_quote_sha256=item["quoted_russian_sha256"],
            ),
        )
        if item["visible_utf16_units"] != len(post.text.encode("utf-16-le")) // 2:
            raise ValueError("v6 UTF-16 length does not agree with source review")
        posts.append(post)
    return QuoteV6NativeQueue(
        schema_name=NATIVE_SCHEMA,
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        release_state="provider_inert_candidate",
        provider_writes_authorized=False,
        candidate_digest=raw["candidate_digest"],
        posts=tuple(posts),
    )


def main(argv: list[str] | None = None) -> int:
    """Read-only executable proof that every v6 payload binds the canonical queue."""

    import argparse

    parser = argparse.ArgumentParser(description="Check exact 30 quote-v6 native records without any provider")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    queue = build_quote_v6_native_queue(args.root / SOURCE_PATH)
    print(
        _canonical(
            {
                "project_key": queue.project_key,
                "channel_username": queue.channel_username,
                "candidate_digest": queue.digest,
                "posts": len(queue.posts),
                "first_publication_id": queue.posts[0].publication_id,
                "last_publication_id": queue.posts[-1].publication_id,
                "provider_writes_authorized": queue.provider_writes_authorized,
                "release_state": queue.release_state,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


def _validate_inline_emphasis(post: QuoteV6NativePost) -> QuoteV6NativePost:
    """Proof for a restyled pending card; source bytes remain separate and immutable."""
    match = re.fullmatch(r"([\s\S]+)\n<i>([\s\S]*?)</i>\n\n([^<>]+)", post.html_text)
    if match is None:
        raise ValueError("restyled message must be body, italic attribution, hashtag footer")
    body_html, attribution, tags = match.groups()
    bold_count, italic_count = body_html.count("<b>"), body_html.count("<i>")
    if (
        "<blockquote" in body_html.lower()
        or not 1 <= bold_count + italic_count <= 2
        or bold_count > 1
        or italic_count > 1
        or body_html.count("</b>") != bold_count
        or body_html.count("</i>") != italic_count
    ):
        raise ValueError("restyle requires one or two balanced, meaning-led emphasis spans; no blockquote")
    body_stripped = re.sub(r"</?(?:b|i)>", "", body_html)
    if "<" in body_stripped or ">" in body_stripped:
        raise ValueError("restyled body contains unsupported markup")
    body = html.unescape(body_stripped)
    if body not in post.quote_text[1:-1] or post.quote_text[1:-1].count(body) != 1:
        raise ValueError("restyled quote must be one exact contiguous passage")
    if body.startswith("«") and body.endswith("»"):
        raise ValueError("restyled quote has duplicate outer quotation marks")
    if html.unescape(attribution) != post.attribution_line or html.unescape(tags) != post.hashtags:
        raise ValueError("reviewed author/hashtags differ from rendered text")
    if "_" in post.hashtags or not 2 <= len(post.hashtags.split()) <= 6:
        raise ValueError("new hashtags must use CamelCase, not underscores")
    if post.text != body + "\n" + post.attribution_line + "\n\n" + post.hashtags:
        raise ValueError("restyled visible text differs from rendered HTML")
    if post.render_html_sha256 != _sha(post.html_text):
        raise ValueError("restyled HTML hash changed")
    payload = {
        "publication_id": post.publication_id,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "html_text": post.html_text,
        "parse_mode": "HTML",
        "link_preview_disabled": True,
    }
    if post.source_payload_sha256 != _sha(_canonical(payload)):
        raise ValueError("restyled provider payload hash does not bind exact HTML")
    if post.source.original_ru_quote_sha256 != _sha(post.quote_text[1:-1]):
        raise ValueError("original source quotation hash is not preserved")
    if len(post.text.encode("utf-16-le")) // 2 > 4096:
        raise ValueError("Telegram UTF-16 limit exceeded")
    return post


def build_restyled_quote_v6_native_queue(root: Path, *, manifest_path: Path | None = None) -> QuoteV6NativeQueue:
    """Build a new digest-bound queue while keeping all published payloads verbatim.

    This function does not modify a state ledger; the matching protected state
    migration is required before any sender can use the new digest.
    """
    from scripts.lordchrist_quote_v6_restyle import build_restyle_preview

    original = build_quote_v6_native_queue(root / SOURCE_PATH)
    proposed = build_restyle_preview(root, **({"manifest_path": manifest_path} if manifest_path is not None else {}))
    if proposed["original_queue_digest"] != original.digest:
        raise ValueError("restyle is not bound to the source queue")
    pending = {item["publication_id"]: item for item in proposed["items"]}
    posts = []
    for post in original.posts:
        if post.publication_id not in pending:
            posts.append(post)
            continue
        card = pending[post.publication_id]
        raw = post.model_dump(mode="json")
        raw.update(
            {
                "presentation_style": "inline_emphasis",
                "text": card["text"],
                "html_text": card["html_text"],
                "hashtags": card["text"].split("\n\n")[-1],
                "source_payload_sha256": card["provider_payload_sha256"],
                "render_html_sha256": card["render_html_sha256"],
            }
        )
        posts.append(QuoteV6NativePost.model_validate(raw))
    return QuoteV6NativeQueue(
        schema_name=NATIVE_SCHEMA,
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        release_state="provider_inert_candidate",
        provider_writes_authorized=False,
        candidate_digest=proposed["prospective_queue_digest"],
        posts=tuple(posts),
    )


BILINGUAL_V3_PREVIEW_PATH = Path(
    "docs/audits/2026-11-20-lordchrist-quote-v6-18-bilingual-lexical-and-format-previews-inert.json"
)


def _strip_supported_html(markup: str) -> str:
    stripped = re.sub(r"</?(?:b|i|blockquote)>", "", markup)
    if "<" in stripped or ">" in stripped:
        raise ValueError("editorial v3 body contains unsupported HTML markup")
    return html.unescape(stripped)


def _validate_editorial_v3(post: QuoteV6NativePost) -> QuoteV6NativePost:
    """Validate source-collated editorial v3 short or L1 post while keeping published history untouched."""
    if post.quote_text.startswith("«") or post.quote_text.endswith("»"):
        raise ValueError("editorial v3 quote_text must not wrap the entire quote in outer guillemets")
    if post.attribution_line != post.attribution_line.strip() or not post.attribution_line.startswith("— "):
        raise ValueError("attribution must be a single reviewed line prefixed with em dash")
    if "\n" in post.attribution_line:
        raise ValueError("attribution must occupy one line")
    if not post.attribution_line.removeprefix("— ").startswith(post.source.author + ","):
        raise ValueError("source author and reader attribution differ")
    tags = post.hashtags.split()
    if (
        "_" in post.hashtags
        or not 2 <= len(tags) <= 6
        or any(not t.startswith("#") or not t[1:].isalnum() for t in tags)
    ):
        raise ValueError("editorial v3 hashtags must use CamelCase without underscores")
    if len(set(tags)) != len(tags):
        raise ValueError("duplicate editorial v3 hashtags")

    markup = post.html_text
    if markup.count("<b>") != markup.count("</b>") or markup.count("<i>") != markup.count("</i>"):
        raise ValueError("unbalanced bold/italic HTML tags in editorial v3 post")
    if markup.count("<blockquote>") != markup.count("</blockquote>"):
        raise ValueError("unbalanced blockquote HTML tags in editorial v3 post")

    separator = "\n\n" if post.presentation_style == "editorial_short_v6" else "\n"
    expected_tail = (
        separator
        + "<i>"
        + html.escape(post.attribution_line, quote=True)
        + "</i>\n\n"
        + html.escape(post.hashtags, quote=True)
    )
    if not markup.endswith(expected_tail):
        raise ValueError("editorial v3 HTML must end with italic attribution and hashtag footer")
    body_markup = markup[: -len(expected_tail)]

    if post.presentation_style in {"editorial_short_v3", "editorial_short_v6"}:
        if "<blockquote" in body_markup.lower() or "\u2060" in body_markup:
            raise ValueError("editorial_short_v3 forbids blockquote and U+2060 spacer")
        bold_count, italic_count = body_markup.count("<b>"), body_markup.count("<i>")
        if not 1 <= bold_count + italic_count <= 2 or bold_count > 1 or italic_count > 1:
            raise ValueError("editorial_short_v3 requires one or two balanced emphasis spans")
        if _strip_supported_html(body_markup) != post.quote_text:
            raise ValueError("editorial_short_v3 rendered quote text differs from quote_text")
    else:
        if body_markup.count("<blockquote>") != 1:
            raise ValueError("editorial_l1_v3 requires exactly one native blockquote entity")
        head_intro, sep, quote_part = body_markup.partition("\n\n\u2060\n<blockquote>")
        if not sep or not quote_part.endswith("</blockquote>"):
            raise ValueError("editorial_l1_v3 requires title/intro, U+2060 spacer, and blockquote")
        quote_inner = quote_part[: -len("</blockquote>")]
        if not head_intro.startswith("<b>") or "</b>\n\n" not in head_intro:
            raise ValueError("editorial_l1_v3 requires uppercase bold title followed by editor intro")
        if _strip_supported_html(quote_inner) != post.quote_text:
            raise ValueError("editorial_l1_v3 blockquote text differs from quote_text")

    plain = _strip_supported_html(markup)
    if post.presentation_style == "editorial_short_v6" and plain != (
        post.quote_text + "\n\n" + post.attribution_line + "\n\n" + post.hashtags
    ):
        raise ValueError("editorial_short_v6 requires exactly one empty line before attribution and tags")
    if post.text != plain:
        raise ValueError("editorial v3 plain text differs from HTML rendering")
    if post.render_html_sha256 != _sha(post.html_text):
        raise ValueError("editorial v3 render_html_sha256 mismatch")
    payload = {
        "publication_id": post.publication_id,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "html_text": post.html_text,
        "parse_mode": "HTML",
        "link_preview_disabled": True,
    }
    if post.source_payload_sha256 != _sha(_canonical(payload)):
        raise ValueError("editorial v3 payload hash does not bind exact HTML")
    if post.source.original_ru_quote_sha256 != _sha(post.quote_text):
        raise ValueError("editorial v3 Russian quote hash does not match quote_text")
    if len(post.text.encode("utf-16-le")) // 2 > 4096:
        raise ValueError("Telegram UTF-16 limit exceeded")
    return post


def build_editorial_v3_quote_v6_native_queue(
    root: Path,
    *,
    bilingual_preview_path: Path = BILINGUAL_V3_PREVIEW_PATH,
) -> QuoteV6NativeQueue:
    """Build the 30-card queue preserving all 12 published payloads verbatim and binding the 18 PR #1148 candidates."""
    from scripts.lordchrist_quote_v6_restyle import MANIFEST_PATH as V2_MANIFEST_PATH

    v2_queue = build_restyled_quote_v6_native_queue(root, manifest_path=V2_MANIFEST_PATH)
    preview = json.loads((root / bilingual_preview_path).read_text(encoding="utf-8"))
    entries = preview.get("entries")
    if (
        preview.get("schema_name") != "lordchrist-v6-18-pending-selected-lexical-checkpoints-and-format-previews"
        or not isinstance(entries, list)
        or len(entries) != 18
    ):
        raise ValueError("invalid 18-card bilingual preview source for editorial v3")
    by_id = {entry["publication_id"]: entry for entry in entries}
    if len(by_id) != 18:
        raise ValueError("duplicate publication IDs in 18-card bilingual preview")

    posts: list[QuoteV6NativePost] = []
    for base_post in v2_queue.posts:
        entry = by_id.get(base_post.publication_id)
        if entry is None:
            posts.append(base_post)
            continue
        if (
            entry.get("sequence") != base_post.sequence
            or entry.get("original_source_url") != base_post.source.url
            or entry.get("historical_english_span_sha256") != base_post.source.original_english_span_sha256
        ):
            raise ValueError(f"editorial v3 provenance mismatch for {base_post.publication_id}")
        lane = entry.get("format_lane")
        if lane == "quote_v6_short_draft":
            style = "editorial_short_v3"
        elif lane == "separate_L1_editorial_article_not_quote_v6":
            style = "editorial_l1_v3"
        else:
            raise ValueError(f"unsupported editorial v3 format lane: {lane}")
        html_text = entry["telegram_html_preview_inert"]
        plain_text = _strip_supported_html(html_text)
        quote_ru = entry["proposed_quote_text_ru"]
        attribution = entry["attribution_ru"]
        hashtags = entry["hashtags_ru"]
        work = attribution.removeprefix("— ").partition(", ")[2]
        payload = {
            "publication_id": base_post.publication_id,
            "project_key": "lord-god-strength",
            "channel_username": "@lordchrist",
            "html_text": html_text,
            "parse_mode": "HTML",
            "link_preview_disabled": True,
        }
        posts.append(
            QuoteV6NativePost(
                sequence=base_post.sequence,
                publication_id=base_post.publication_id,
                title=base_post.title,
                text=plain_text,
                quote_text=quote_ru,
                attribution_line=attribution,
                hashtags=hashtags,
                html_text=html_text,
                source_payload_sha256=_sha(_canonical(payload)),
                render_html_sha256=_sha(html_text),
                presentation_style=style,
                source=QuoteV6Source(
                    author=base_post.source.author,
                    work=work,
                    url=base_post.source.url,
                    original_english_span_sha256=base_post.source.original_english_span_sha256,
                    original_ru_quote_sha256=_sha(quote_ru),
                ),
            )
        )

    if len(posts) - len(by_id) != 12:
        raise ValueError("editorial v3 must preserve exactly 12 published historical entries")
    digest_input = [
        {
            "publication_id": post.publication_id,
            "candidate_payload_sha256": post.payload_sha256,
            "quoted_russian_sha256": post.source.original_ru_quote_sha256,
        }
        for post in posts
    ]
    return QuoteV6NativeQueue(
        schema_name=NATIVE_SCHEMA,
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        release_state="provider_inert_candidate",
        provider_writes_authorized=False,
        candidate_digest=_sha(_canonical(digest_input)),
        posts=tuple(posts),
    )


DUTCH_V4_RETRANSLATION_PATH = Path("content/telegram/lordchrist/quote-v6-dutch-primary-retranslation-v4.json")


def build_editorial_v4_quote_v6_native_queue(
    root: Path,
    *,
    dutch_manifest_path: Path = DUTCH_V4_RETRANSLATION_PATH,
) -> QuoteV6NativeQueue:
    """Build the 30-card queue preserving 28 v3 cards verbatim and rebinding #28/#29 to 1908 Dutch originals."""
    v3_queue = build_editorial_v3_quote_v6_native_queue(root)
    manifest = json.loads((root / dutch_manifest_path).read_text(encoding="utf-8"))
    entries = manifest.get("entries")
    if (
        manifest.get("schema_name") != "lordchrist-quote-v6-dutch-primary-retranslation-manifest"
        or manifest.get("previous_queue_digest") != v3_queue.digest
        or not isinstance(entries, list)
        or len(entries) != 2
    ):
        raise ValueError("invalid Dutch primary retranslation manifest for editorial v4")
    by_id = {entry["publication_id"]: entry for entry in entries}
    if set(by_id) != {"lordchrist-kuyper-near-unto-god", "lordchrist-bavinck-revelation"}:
        raise ValueError("editorial v4 must target only Kuyper (#28) and Bavinck (#29)")

    posts: list[QuoteV6NativePost] = []
    for base_post in v3_queue.posts:
        entry = by_id.get(base_post.publication_id)
        if entry is None:
            posts.append(base_post)
            continue
        if entry.get("sequence") != base_post.sequence or entry.get("author") != base_post.source.author:
            raise ValueError(f"editorial v4 provenance mismatch for {base_post.publication_id}")
        html_text = entry["html_text"]
        plain_text = _strip_supported_html(html_text)
        quote_ru = entry["quote_text_ru"]
        dutch_span = entry["primary_dutch_span"]
        if len(dutch_span.strip()) < 200:
            raise ValueError("primary Dutch source span is incomplete")
        attribution = entry["attribution_ru"]
        hashtags = entry["hashtags_ru"]
        work = attribution.removeprefix("— ").partition(", ")[2]
        payload = {
            "publication_id": base_post.publication_id,
            "project_key": "lord-god-strength",
            "channel_username": "@lordchrist",
            "html_text": html_text,
            "parse_mode": "HTML",
            "link_preview_disabled": True,
        }
        posts.append(
            QuoteV6NativePost(
                sequence=base_post.sequence,
                publication_id=base_post.publication_id,
                title=base_post.title,
                text=plain_text,
                quote_text=quote_ru,
                attribution_line=attribution,
                hashtags=hashtags,
                html_text=html_text,
                source_payload_sha256=_sha(_canonical(payload)),
                render_html_sha256=_sha(html_text),
                presentation_style="editorial_short_v3",
                source=QuoteV6Source(
                    author=base_post.source.author,
                    work=work,
                    url=entry["primary_dutch_url"],
                    original_english_span_sha256=_sha(dutch_span),
                    original_ru_quote_sha256=_sha(quote_ru),
                ),
            )
        )

    digest_input = [
        {
            "publication_id": post.publication_id,
            "candidate_payload_sha256": post.payload_sha256,
            "quoted_russian_sha256": post.source.original_ru_quote_sha256,
        }
        for post in posts
    ]
    return QuoteV6NativeQueue(
        schema_name=NATIVE_SCHEMA,
        schema_version=1,
        project_key="lord-god-strength",
        channel_username="@lordchrist",
        release_state="provider_inert_candidate",
        provider_writes_authorized=False,
        candidate_digest=_sha(_canonical(digest_input)),
        posts=tuple(posts),
    )


QUOTE_ONLY_V5_CANDIDATE_PATH = Path("content/telegram/lordchrist/quote-v6-quote-only-editorial-v5-candidate.json")
QUOTE_ONLY_V5_REPLACEMENTS = frozenset(
    {
        "lordchrist-ryle-sanctification-three-necessaries",
        "lordchrist-ryle-christian-is-a-soldier",
        "lordchrist-ryle-assurance",
        "lordchrist-watson-contentment-nature",
        "lordchrist-flavel-keeping-the-heart",
        "lordchrist-bunyan-pilgrim-celestial-city",
    }
)


def build_editorial_v5_quote_v6_native_queue(
    root: Path,
    *,
    manifest_path: Path = QUOTE_ONLY_V5_CANDIDATE_PATH,
) -> QuoteV6NativeQueue:
    """Build the inert quote-only recovery candidate; do not activate or mutate state."""
    from video_channel_manager.telegram_presentation import _RenderBuilder

    previous = build_editorial_v4_quote_v6_native_queue(root)
    manifest = json.loads((root / manifest_path).read_text(encoding="utf-8"))
    entries = manifest.get("entries")
    if (
        manifest.get("schema_name") != "lordchrist-quote-v6-quote-only-editorial-v5-candidate"
        or manifest.get("schema_version") != 1
        or manifest.get("editorial_revision") != 5
        or manifest.get("project_key") != previous.project_key
        or manifest.get("channel_username") != previous.channel_username
        or manifest.get("previous_queue_digest") != previous.digest
        or manifest.get("provider_writes_authorized") is not False
        or manifest.get("release_authorized") is not False
        or not isinstance(entries, list)
        or len(entries) != len(QUOTE_ONLY_V5_REPLACEMENTS)
    ):
        raise ValueError("invalid or activated quote-only v5 candidate manifest")
    by_id = {entry["publication_id"]: entry for entry in entries}
    if set(by_id) != QUOTE_ONLY_V5_REPLACEMENTS:
        raise ValueError("v5 candidate must replace exactly the six affected pending publication IDs")

    posts: list[QuoteV6NativePost] = []
    for old in previous.posts:
        entry = by_id.get(old.publication_id)
        if entry is None:
            posts.append(old)
            continue
        if (
            old.presentation_style != "editorial_l1_v3"
            or entry.get("sequence") != old.sequence
            or entry.get("old_payload_sha256") != old.payload_sha256
            or entry.get("source_url") != old.source.url
            or not isinstance(entry.get("source_locator"), str)
            or not entry["source_locator"].strip()
            or not isinstance(entry.get("translation_provenance"), str)
            or not entry["translation_provenance"].strip()
            or not isinstance(entry.get("rights_note"), str)
            or not entry["rights_note"].strip()
            or entry.get("review_status") != "source_collated_candidate_not_activated"
        ):
            raise ValueError(f"quote-only v5 predecessor, source, or review mismatch: {old.publication_id}")
        source = entry["source_span_en"]
        if not isinstance(source, str) or source != source.strip() or len(source) < 200:
            raise ValueError("v5 source span must be a complete contiguous historical transcription")
        quote = entry["quote_text_ru"]
        attribution = entry["attribution_ru"]
        tags = entry["hashtags_ru"]

        # Build presentation from one authoritative Russian quote, never from
        # a separately editable HTML article or the reader-review notes.
        spans = []
        for style, key in (("bold", "highlight_bold_ru"), ("italic", "highlight_italic_ru")):
            phrase = entry.get(key)
            if phrase:
                if quote.count(phrase) != 1:
                    raise ValueError(f"v5 emphasis must occur exactly once: {key}")
                start = quote.index(phrase)
                spans.append((start, start + len(phrase), style))
        builder = _RenderBuilder()
        cursor = 0
        for start, end, style in sorted(spans):
            if start < cursor:
                raise ValueError("v5 emphasis spans overlap")
            builder.append(quote[cursor:start])
            builder.append_styled(quote[start:end], style)
            cursor = end
        builder.append(quote[cursor:])
        builder.append("\n")
        builder.append_styled(attribution, "italic")
        builder.append("\n\n")
        builder.append(tags)
        payload = {
            "publication_id": old.publication_id,
            "project_key": previous.project_key,
            "channel_username": previous.channel_username,
            "html_text": builder.html_text,
            "parse_mode": "HTML",
            "link_preview_disabled": True,
        }
        if (
            _sha(source) != entry.get("source_span_sha256")
            or _sha(quote) != entry.get("russian_quote_sha256")
            or _sha(_canonical(payload)) != entry.get("candidate_payload_sha256")
        ):
            raise ValueError(f"quote-only v5 source or payload digest changed: {old.publication_id}")
        posts.append(
            QuoteV6NativePost(
                sequence=old.sequence,
                publication_id=old.publication_id,
                title=old.title,
                text=builder.text,
                quote_text=quote,
                attribution_line=attribution,
                hashtags=tags,
                html_text=builder.html_text,
                source_payload_sha256=_sha(_canonical(payload)),
                render_html_sha256=_sha(builder.html_text),
                presentation_style="editorial_short_v3",
                source=QuoteV6Source(
                    author=old.source.author,
                    work=attribution.removeprefix("— ").partition(", ")[2],
                    url=entry["source_url"],
                    original_english_span_sha256=_sha(source),
                    original_ru_quote_sha256=_sha(quote),
                ),
            )
        )

    digest_input = [
        {
            "publication_id": post.publication_id,
            "candidate_payload_sha256": post.payload_sha256,
            "quoted_russian_sha256": post.source.original_ru_quote_sha256,
        }
        for post in posts
    ]
    digest = _sha(_canonical(digest_input))
    if digest != manifest.get("candidate_digest"):
        raise ValueError("quote-only v5 candidate queue digest changed")
    return QuoteV6NativeQueue(
        schema_name=NATIVE_SCHEMA,
        schema_version=1,
        project_key=previous.project_key,
        channel_username=previous.channel_username,
        release_state="provider_inert_candidate",
        provider_writes_authorized=False,
        candidate_digest=digest,
        posts=tuple(posts),
    )


SPACING_V6_CANDIDATE_PATH = Path("content/telegram/lordchrist/quote-v6-attribution-spacing-v6-candidate.json")
SPACING_V6_DIGEST = "sha256:789607e1ba2c01fd43638ecaaf44e12aa690f90c845290b20de22badf515256f"
SPACING_V6_PREDECESSOR_DIGEST = "sha256:125d6164a455046c82b58fc19c4f154dd402d12e64a1d3e8ec696b53a95c6b61"
SPACING_V6_IDS = frozenset(
    {
        "lordchrist-spurgeon-resurrection-of-the-dead",
        "lordchrist-ryle-nature-of-sin",
        "lordchrist-ryle-christian-is-a-soldier",
        "lordchrist-ryle-assurance",
        "lordchrist-ryle-practical-holiness",
        "lordchrist-bunyan-pilgrim-celestial-city",
        "lordchrist-whitefield-self-denial",
    }
)


def build_attribution_spacing_v6_queue(root: Path) -> QuoteV6NativeQueue:
    """Rebuild the exact whitespace-only revision; no provider or ledger operations."""
    previous = build_editorial_v5_quote_v6_native_queue(root)
    manifest = json.loads((root / SPACING_V6_CANDIDATE_PATH).read_text(encoding="utf-8"))
    entries = manifest.get("entries")
    if (
        previous.digest != SPACING_V6_PREDECESSOR_DIGEST
        or manifest.get("schema_name") != "lordchrist-quote-v6-attribution-spacing-v6-candidate"
        or manifest.get("schema_version") != 1
        or manifest.get("project_key") != previous.project_key
        or manifest.get("channel_username") != previous.channel_username
        or manifest.get("previous_queue_digest") != previous.digest
        or manifest.get("candidate_digest") != SPACING_V6_DIGEST
        or manifest.get("published_count") != 23
        or manifest.get("pending_count") != 7
        or manifest.get("provider_writes_authorized") is not False
        or manifest.get("release_authorized") is not False
        or not isinstance(entries, list)
        or len(entries) != 7
    ):
        raise ValueError("invalid attribution-spacing v6 candidate")
    by_id = {entry["publication_id"]: entry for entry in entries}
    if set(by_id) != SPACING_V6_IDS:
        raise ValueError("spacing candidate must bind exactly seven pending IDs")
    posts = []
    for old in previous.posts:
        entry = by_id.get(old.publication_id)
        if entry is None:
            posts.append(old)
            continue
        body, separator, tail = old.html_text.rpartition("\n<i>")
        if (
            old.presentation_style != "editorial_short_v3"
            or old.text != old.quote_text + "\n" + old.attribution_line + "\n\n" + old.hashtags
            or not separator
            or body.endswith("\n")
        ):
            raise ValueError("spacing candidate predecessor is not the reviewed short quotation")
        rich = body + "\n\n<i>" + tail
        plain = old.quote_text + "\n\n" + old.attribution_line + "\n\n" + old.hashtags
        payload_sha = _sha(
            _canonical(
                {
                    "publication_id": old.publication_id,
                    "project_key": previous.project_key,
                    "channel_username": previous.channel_username,
                    "html_text": rich,
                    "parse_mode": "HTML",
                    "link_preview_disabled": True,
                }
            )
        )
        expected = {
            "sequence": old.sequence,
            "old_payload_sha256": old.payload_sha256,
            "quoted_russian_sha256": old.source.original_ru_quote_sha256,
            "candidate_payload_sha256": payload_sha,
            "render_html_sha256": _sha(rich),
            "html_text": rich,
            "text": plain,
            "utf16_units": len(plain.encode("utf-16-le")) // 2,
        }
        if any(entry.get(key) != value for key, value in expected.items()):
            raise ValueError("spacing revision changed more than one LF: " + old.publication_id)
        raw = old.model_dump(mode="json")
        raw.update(
            presentation_style="editorial_short_v6",
            html_text=rich,
            text=plain,
            source_payload_sha256=payload_sha,
            render_html_sha256=_sha(rich),
        )
        posts.append(QuoteV6NativePost.model_validate(raw))
    raw_queue = previous.model_dump(mode="json")
    raw_queue.update(posts=posts, candidate_digest=SPACING_V6_DIGEST)
    return QuoteV6NativeQueue.model_validate(raw_queue)
