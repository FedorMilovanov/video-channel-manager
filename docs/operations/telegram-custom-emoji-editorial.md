# Telegram Premium / Custom Emoji — shared editorial rules

The [shared registry](telegram-custom-emoji-registry.json) is an optional editorial reference. The project’s contract takes precedence. Leave emoji-free formats unchanged.

## Existing owner packs

Use the [owner pack inventory](telegram-owner-packs.json) to distinguish the three links supplied by the owner. The [TLP sticker set](https://t.me/addstickers/TheLegendaryPort) contains regular stickers. The [TLP emoji set](https://t.me/addemoji/TheLegendaryPoet) and [BiblicalBot](https://t.me/addemoji/BibleLife_by_fStikBot) are inline emoji sets. The catalog snapshot lists 1 and 19 emoji respectively. It is not a live count. All six original owner IDs match BiblicalBot. The inventory is for comparison and deduplication only. A matching name, ID, or fallback does not authorize writes.

Do not create a replacement set, upload via the shared posting bot, or assume edit rights from a public link. An authenticated owner or the creating bot must manage the appropriate set. Never merge regular stickers into the inline registry.

## Original artwork awaiting Telegram IDs

[Перо и лира](telegram-emoji-art/ink-and-lyre/index.json) contains nine motifs. Each has three native vector animations ([Линия](telegram-emoji-art/ink-and-lyre/line), [Оттиск](telegram-emoji-art/ink-and-lyre/cut), [Дуэт](telegram-emoji-art/ink-and-lyre/duet)) plus an enamel version in [animated WebM](telegram-emoji-art/ink-and-lyre/animated) and [static WebP](telegram-emoji-art/ink-and-lyre/static). Choose one visual treatment for a post. The vector files use 512 × 512 at 60 fps for 2.4 seconds. The enamel files use 100 × 100, with silent video at 30 fps for 2.8 seconds.

[Дуэт · 02](telegram-emoji-art/duet-2/index.json) adds two sets of native 2.4-second loops. The [ГБ folder](telegram-emoji-art/duet-2/gb) includes reactions, editorial cues and symbols of faith. [The Legendary Poet](telegram-emoji-art/duet-2/tlp) includes the hood, raven, maple leaf, music and film motifs. Look up the project and intended use before choosing a sign. Portraits based on the owner’s production art stay in the private preview package.

All files are unpublished editorial assets. The suggested Unicode associations are for review only. The index records local file digests and contains no Telegram IDs. Only after a separately authorized upload can a confirmed Telegram ID, pack and actual fallback enter the shared registry. Never pass a local key or file hash to a renderer as an ID. See [Telegram’s emoji specifications](https://core.telegram.org/stickers).

## Drafts for @lordchrist and @thelegendarypoet

When preparing a **new draft**, consult the channel and series rules first. Never decorate emoji-free formats (including «Чарнок»), Scripture, poetry, lyrics, quotations, source lines or author credits. Never edit approved, queued or sent material through this step.

1. For a draft that permits emoji, pass only eligible section headings in reading order to `suggest_draft_heading`. Use the [channel map](telegram-emoji-art/duet-2/draft-cues.json). Set `already_marked=True` if a sign already serves this purpose. Skip the suggestion whenever the heading reads better on its own.
2. Apply at most one suggestion from this map to the draft. The same heading may need a different symbol by channel. For example, «Об авторе» suggests ℹ️ for ГБ and 🪶 for The Legendary Poet. Keep the heading text unchanged. If plain Unicode is unsuitable, omit the sign. Do not send raw markup to the reader.
3. Keep the artwork key in editorial notes only. Both collections currently lack Telegram IDs. A custom entity requires a separately verified link from the exact artwork to its Telegram set, numeric string ID and actual fallback, plus eligibility for the sender, destination and message format. Do not infer identity from array order, file name or fallback glyph. The shared bot’s Svodka check is not sufficient evidence for either channel.
4. After registration, match each uploaded file to its exact returned sticker, verify it with `getCustomEmojiStickers`, and record separate ID and rendering evidence. Only a supported sender can use the existing rich-text custom emoji node. Keep the guarded release workflow unchanged.

From the checkout, a drafting agent can review a suggestion offline:

```python
from pathlib import Path
from video_channel_manager.telegram_custom_emoji_catalog import suggest_draft_heading

proposal = suggest_draft_heading(
    Path("docs/operations/telegram-emoji-art/duet-2/draft-cues.json"),
    channel="@lordchrist",
    headings=("О книге", "Об авторе", "Слушать гимн"),
    format_allows_emoji=True,
)
# proposal.index == 1, proposal.unicode_heading == "ℹ️ Об авторе"
```

## Choosing an icon

Pick one useful cue per section at most. Start with the heading alone. If an icon helps, match the subject and keep a consistent visual style. The blue outlines from [tgmacicons](https://t.me/addemoji/tgmacicons) work together. The white archive box from [TgAndroidIcons](https://t.me/addemoji/TgAndroidIcons) needs a contrasting background.

| Heading or context | Registry key | When to use it |
| --- | --- | --- |
| Справка об авторе | `INFO` | Brief factual context |
| История гимна | `OPEN_BOOK` | A historical note or a reading |
| Музыка | `NOTES` | Melody, composer or arrangement |
| Слушать запись | `MICROPHONE` | A performance or recorded talk |
| Содержание | `PIN` | A pinned index or navigation aid |
| Готово | `CHECK_CIRCLE` | A confirmed result only |
| Из архива | `ARCHIVE` | Historical documents on a dark background |
| Дата встречи | `CALENDAR` | Укажите день, время и часовой пояс встречи. |
| Архивная фотография | `PHOTO` | Подпишите место съёмки, год и имя фотографа. |
| Первоисточник | `SOURCE` | Дайте ссылку на оригинальное издание или полный текст. |
| Об авторе текста | `AUTHOR` | Отделите имя автора слов от имени переводчика. |
| Материалы к занятию | `STUDY` | Соберите вопросы и отрывки для самостоятельного чтения. |
| Для размышления | `IDEA` | Выделите один вопрос к прочитанному отрывку. |
| Место встречи | `LOCATION` | Добавьте адрес и ориентир для тех, кто придёт впервые. |
| Скачать ноты | `DOWNLOAD` | Укажите формат и размер файла рядом с прямой ссылкой. |
| Хронология | `TIMELINE` | Покажите, в каком порядке появились текст, мелодия и перевод. |
| Смотреть запись | `VIDEO` | Дайте ссылку на полную видеозапись исполнения. |

For a hymn post, «История гимна» and «Слушать запись» already work as plain text. If the history section is hard to find, try one book beside its heading. Leave the lyrics and attribution clean.

## Owner direction

- Use an emoji only when it improves meaning, hierarchy or navigation.
- Prefer restrained, stylish, minimalist artwork. Ordinary Unicode emoji or no emoji are equally valid.
- The owner-supplied BiblicalBot collection is available when it fits, but has no automatic priority.
- Additional third-party collections may be considered across information, history, music, navigation, decorative and status roles. Admit an entry only after its exact ID, pack provenance, fallback and artwork have been inspected.
- Avoid clutter, repetitive icons, excessive animation and decoration that competes with Scripture, poetry or the main message.
- Do not use specifically Orthodox devotional iconography or denominational symbols as decoration in Christian publications.

## Existing catalogs are not interchangeable

VCM already contains a separate Svodka-specific catalog at `content/telegram/svodka/custom-emoji-catalog.json`. It contains 67 IDs harvested from four public channel exemplars and validated through Telegram Bot API `getCustomEmojiStickers`. Its source scope, role mapping and historical verification must remain intact. This shared owner registry is a separate cross-project collection. Do not merge, overwrite or relabel the Svodka catalog.

The six BiblicalBot entries come from owner-supplied Bot API message entities. Their numeric IDs are preserved exactly, but the supplied updates report 🌟 as the entity fallback. Their IDs and reported fallback match the listed pack. Individual client rendering has not been independently verified. Every entry therefore remains `render_verified: false`.

For entries with a `listing_url`, the ID and fallback come from the public pack table at that link. Each thumbnail was inspected separately at the exact ID in `preview_url`. These two views come from one catalog. Earlier public entries were cross-checked with [TGDirectory](https://telegramchannels.io/telegram-chat-id/custom-emoji-id). The fallback is the glyph reported in the listing. It can differ visually from the artwork. For example, `NOTES` shows two connected notes but the listed fallback is 🎵. Only static thumbnails were inspected. Animation, sender eligibility and Telegram client rendering remain untested.

## Rendering and capability gates

- Before using a public candidate, check the exact ID, set name and associated emoji with [getCustomEmojiStickers](https://core.telegram.org/bots/api#getcustomemojistickers). Resolve any discrepancy in the source data first. Use plain text if the artwork, sender or fallback is unsuitable. In particular, do not automatically replace each BiblicalBot drawing with a star.
- Bot API HTML may represent an entity as `<tg-emoji emoji-id="ID">FALLBACK</tg-emoji>`, but the fallback must be the actual associated emoji.
- Raw HTML or Markdown pasted into Telegram does not itself create a custom-emoji entity.
- The current VCM Svodka bot cannot emit `custom_emoji` entities in channel posts because it has no Fragment username. In that path, use the existing verified Unicode fallback catalog. Do not claim a custom entity was rendered.
- A different sender or target must be independently checked for eligibility and exact client/target support before any custom-emoji write.
- Registry presence, API ID validation, sender eligibility, returned entity identity and visual rendering are separate states. Never collapse them into one PASS.
- Do not alter live messages or send a canary merely to test appearance. A visible test requires explicit owner authorization and the existing guarded publication workflow.
- Preserve exact UTF-16 entity offsets/lengths when using explicit entities. Keep the plain-text message semantically complete.

## Adding entries

Store IDs as decimal strings, never floating-point numbers. Require a stable unique key, category, actual fallback, collection/pack identity, public pack URL where available, evidence source and date. Deduplicate by ID, preserve provenance, inspect the artwork and mark render verification separately. Never invent IDs, pack URLs, visual descriptions or fallback glyphs. If a candidate cannot be verified, keep it outside the canonical registry.

For a public pack, add its short name and public links to `public_packs`. Match the thumbnail by ID, never by its position in the pack. Record the intended use and exact preview URL. Keep verification flags false until there is separate evidence. Run `python -m pytest tests/test_telegram_custom_emoji_registry.py` offline.
