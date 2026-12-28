# Telegram custom emoji discovery backlog

Not an approved registry. Catalog claims are discovery evidence only; do not render these IDs until official metadata and artwork checks pass.

Sources checked 2026-12-28:
- https://ehub.tg/ — searchable previews and packs; implementation https://github.com/TGlimmer/tg-emoji-hub
- https://github.com/Zulut30/premium-telegram-emoji — style families and search
- https://github.com/abbosahmad/telegram-premium-emojis — published ID catalog
- https://github.com/aCUMaKunS/telegram-custom-emoji-id-bot — pack-link extraction helper; third-party service, send only public pack links or selected emoji, never private messages or secrets.

## Shortlist (unverified)
Source: abbosahmad catalog README, 2026-12-28. Pack membership and visual style unknown.

| Role | Reported fallback | Reported ID |
|---|---|---|
| Information | ℹ️ | 5258503720928288433 |
| Document | 📄 | 5258477770735885832 |
| Folder | 📁 | 5875206779196935950 |
| Back | ⬅️ | 5877536313623711363 |
| Confirm | ✅ | 5920052658743283381 |
| Warning | ⚠️ | 5258474669769497337 |
| Settings | ⚙️ | 5258420634785947640 |
| Download | ⬇️ | 5258336354642697821 |
| Upload | ⬆️ | 5260652420052032852 |
| Star | ⭐️ | 5874948844935974490 |

Reject ambiguous catalog mappings pending resolution: the same README reports 5807868868886009920 for both home and crown. Do not infer the correct fallback.

## Verification route
Official https://core.telegram.org/bots/api#getstickerset returns pack stickers; https://core.telegram.org/bots/api#getcustomemojistickers resolves up to 200 IDs per request. Match responses by ID, not position. Check type, set_name, emoji, actual artwork and suitability. MTProto https://core.telegram.org/api/custom-emoji requires exact associated alt emoji. Preserve IDs as strings. No provider writes needed for discovery; use existing authorized read transport only. No external code installation or credential disclosure.

Prioritize information, documents, books, music, candles, quills, neutral separators, arrows and restrained status symbols. Do not import entire catalogs into the approved registry.
