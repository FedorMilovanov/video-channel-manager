# Telegram premium emoji — editorial registry

Canonical inventory: [telegram-custom-emoji-registry.json](telegram-custom-emoji-registry.json). Applies to Telegram editorial preparation across VCM projects, subject to each project's own presentation and provider rules.

## Owner direction (2026-12-28)
Use custom emoji only where they improve meaning, hierarchy or readability. The owner's BiblicalBot pack is available, not mandatory or preferred by default. Mix suitable packs when visually coherent; ordinary emoji or no emoji are equally valid. Prefer restrained, stylish, minimalist symbols, including secular information, history, music, navigation, decorative and status icons. For Christian projects avoid specifically Orthodox devotional iconography or denominational symbols unless the subject explicitly calls for them. Do not equate decorative style with theology. Avoid clutter, repeated icons, excessive animation and decoration that distracts from Scripture or hymn text.

Discovery sources and unverified shortlist: [candidate backlog](telegram-custom-emoji-candidates.md).

## Inventory maintenance
Append exact IDs as decimal strings (never floating-point numbers), unique stable keys, human labels, category, pack short name and public pack URL, actual fallback, evidence and date. Preserve provenance and distinguish owner collections from third-party packs. Owner-supplied Bot API custom_emoji entities establish the reported ID; visual identity and live availability are separate checks. Public catalog candidates are not verified entries: validate through official getCustomEmojiStickers/getStickerSet or authorized MTProto and inspect the actual artwork before use. Do not invent IDs or store raw private messages, user IDs, credentials or tokens. Deduplicate by custom_emoji_id, not appearance; retain stable keys. If unavailable, use suitable ordinary text/emoji or omit; never silently substitute a different custom ID.

## Rendering and release
For supported Bot API HTML, use `<tg-emoji emoji-id="ID">FALLBACK</tg-emoji>`; the fallback is the actual emoji associated with the entity. The initial six owner entries all report 🌟. For explicit entities use UTF-16 offsets and lengths, preserving the exact final text. Keep plain text semantically complete; where custom entities cannot be used, choose meaningful ordinary symbols rather than a row of identical stars. Raw HTML/Markdown pasted into Telegram is not a custom emoji. Verify the actual sender's eligibility and exact target/client support; registry membership is not permission to publish. Existing guarded publication and editorial workflows remain authoritative. Do not alter live messages or send a canary without authorization. On authorized test, read back exact entity IDs and inspect rendered appearance; distinguish ID evidence from render verification. Stories and manual clipboard routes require their own verification.

References: [Bot API](https://core.telegram.org/bots/api#formatting-options), [custom emoji](https://core.telegram.org/api/custom-emoji).

Initial inventory: six IDs supplied by owner, not independently rendered or API-resolved. No third-party candidates admitted yet. Next step: expand with verified packs and assess existing renderer support before any runtime integration.
