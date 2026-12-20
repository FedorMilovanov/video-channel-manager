# Unified Editorial Standard

## Purpose

YouTube and VK use one editorial record and one evidence boundary. Platform differences belong in renderers and guarded executors, not in duplicated authoring schemas.

For the **Lord God long-form YouTube description repair** workflow, apply the channel-specific human-facing style and source-link labels in `docs/operations/lord-god-youtube-description-wave.md` before drafting or signing. In particular, do not add redundant `Выступающий:`, `Формат:` or `Тема:` cards; label a verified English original simply `Англоязычная запись:` with a bare URL on the next line (no duration); and use the playlist's actual subject (e.g. `Вопросы и ответы:`), never the misleading `Исторические плейлисты` merely because a URL was copied from an old description. This is prospective guidance only; it does not authorize mass retroactive edits.

The canonical schema is `video-manager.editorial-content` version 1. Existing `video-manager.youtube-comment-content` version 2 records remain supported and are parsed as canonical records without reauthoring.

## Canonical record

A record contains:

- `content_id`: stable editorial identity independent of a platform rendering;
- `profile`: `long_form_poetry`, `short_form`, `essay`, `historical`, `music_cover`, or a supported legacy equivalent;
- `variation_key`: a stable, work-specific editorial angle;
- `fact.heading`, `fact.text`, `fact.fact_type`, and evidence `fact.source_ids`;
- an optional `question` only when genuinely called for by the material or expressly requested by the owner (never needed to manufacture engagement);
- compact semantic `links` (`site`, `playlist`, `vk`, `vk_album`, `primary_text`, `full_version`, and related kinds);
- a complete `sources` ledger;
- `rendering_metadata`, `platform_suitability`, and optional `platform_targets`.

The record stores meaning and evidence. It does not store a separate VK copy and YouTube copy unless a human explicitly decides that two different facts are required.

`platform_suitability` is an allow-list, not a suggestion. A renderer must report an error when asked to produce a surface absent from that allow-list. `rendering_metadata` may control presentation such as platform-specific link order, but it cannot bypass evidence, required-link, suitability, or length rules.

## Evidence and anti-hallucination rules

Every factual paragraph must map to one or more source IDs. Every source ID must exist in the ledger. Public URLs must be source-backed or belong to the approved project-link map.

Do not generate or approve:

- invented biographical details;
- unsupported dates, publication claims, quotations, motives, or anecdotes;
- mystical or prophetic framing presented as fact;
- phrases such as “поэт предсказал”, “поэты-пророки”, “шедевр на все времена”, or equivalent generic hype;
- automatic literary interpretation disguised as documentary fact.

Interpretation may appear only when clearly framed as an editorial reading and when the wording does not convert interpretation into biography or history.

For `profile=historical` only, check the source’s genre, purpose and audience. Before drawing an inference from silence, ask whether the author could have known the fact and would likely have mentioned it. Assess how much of the relevant text survives. Check terms and institutions against the time and place. Treat intent as a hypothesis unless separate evidence supports it after considering alternatives.

## Editorial quality

A record must provide a substantial, work-specific fact rather than a replaceable compliment. A question is optional, must be answerable from the material when present, and must never be appended as a generic engagement prompt. Links must be relevant to the work and must not become a fixed spam footer.

Variation is controlled by `variation_key`. A batch is invalid when it repeats a variation key, content ID, or final rendered text.

## Markers and tone

Allowed contextual markers include `📌`, `🎧`, `📚`, `📖`, `📝`, `🕯️`, `⚔️`, `❄️`, `🌊`, and `🎼`. Colored circles such as `🔵`, `🔴`, `🟢`, `🟡`, `🟣`, `⚪`, and `⚫` are forbidden.

Use compact literary prose, precise nouns and dates, restrained emphasis, and readable mobile paragraphs. Avoid slogans, inflated claims, aggressive calls to action, and copy-paste headings.

## Planning and execution boundary

Only `approved` records with an explicit review timestamp may enter a mutation plan. A generic editorial plan must bind to an immutable source snapshot by ID/path, timezone-aware generation timestamp, and SHA-256 digest.

The common core renders, validates, previews, signs, and performs offline preflight classification. It does not perform remote writes. YouTube and VK writes remain in their existing platform-specific guarded executors with exact confirmations, target locks, locked live re-preflight, journals, and postflight verification.

Missing state is never evidence of absence. A `create` operation becomes ready only when a complete read-only state artifact explicitly records `exists: false` for that exact platform, surface, and target.

## Compatibility and migration

Legacy YouTube comment schema v2 already contains the canonical semantic fields. The migration path is therefore additive:

1. keep the existing file and validate it through the canonical parser;
2. preview it for YouTube and VK;
3. add `content_id`, `platform_suitability`, `rendering_metadata`, or `platform_targets` only when needed;
4. rename the schema to `video-manager.editorial-content` version 1 when the record becomes cross-platform-owned.

The canonical YouTube community label is `*Сообщество проекта в VK:*`. Existing approved records that still store `*Сообщество проекта VK:*` remain valid migration input, but every YouTube renderer, preview, and signed plan emits the canonical wording. New records must not use the historical label.

No mass rewrite of approved YouTube records is required.
