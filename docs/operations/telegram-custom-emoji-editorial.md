# Telegram Premium / Custom Emoji — shared editorial rules

Canonical cross-project owner collection: [telegram-custom-emoji-registry.json](telegram-custom-emoji-registry.json).

This is an optional editorial reference, not a publication dependency and not a mandate to decorate every post.

## Owner direction

- Use an emoji only when it improves meaning, hierarchy or navigation.
- Prefer restrained, stylish, minimalist artwork; ordinary Unicode emoji or no emoji are equally valid.
- The owner-supplied BiblicalBot collection is available when it fits, but has no automatic priority.
- Additional third-party collections may be considered across information, history, music, navigation, decorative and status roles. Admit an entry only after its exact ID, pack provenance, fallback and artwork have been inspected.
- Avoid clutter, repetitive icons, excessive animation and decoration that competes with Scripture, poetry or the main message.
- Do not use specifically Orthodox devotional iconography or denominational symbols in Christian publications unless the subject itself calls for them.

## Existing catalogs are not interchangeable

VCM already contains a separate Svodka-specific catalog at `content/telegram/svodka/custom-emoji-catalog.json`: 67 IDs harvested from four public channel exemplars and validated through Telegram Bot API `getCustomEmojiStickers`. Its source scope, role mapping and historical verification must remain intact. This shared owner registry is a separate cross-project collection; do not merge, overwrite or relabel the Svodka catalog.

The six entries here come from owner-supplied Bot API message entities. Their numeric IDs are preserved exactly, but the supplied updates report 🌟 as the entity fallback. Artwork inspection and live rendering have not been independently verified; every entry therefore remains `render_verified: false`.

## Rendering and capability gates

- Bot API HTML may represent an entity as `<tg-emoji emoji-id="ID">FALLBACK</tg-emoji>`, but the fallback must be the actual associated emoji.
- Raw HTML or Markdown pasted into Telegram does not itself create a custom-emoji entity.
- The current VCM Svodka bot/channel path has a documented capability limitation: this bot cannot emit `custom_emoji` entities in channel posts because it has no Fragment username. In that path, use the existing verified Unicode fallback catalog; do not claim a custom entity was rendered.
- A different sender or target must be independently checked for eligibility and exact client/target support before any custom-emoji write.
- Registry presence, API ID validation, sender eligibility, returned entity identity and visual rendering are separate states. Never collapse them into one PASS.
- Do not alter live messages or send a canary merely to test appearance. A visible test requires explicit owner authorization and the existing guarded publication workflow.
- Preserve exact UTF-16 entity offsets/lengths when using explicit entities. Keep the plain-text message semantically complete.

## Adding entries

Store IDs as decimal strings, never floating-point numbers. Require a stable unique key, category, actual fallback, collection/pack identity, public pack URL where available, evidence source and date. Deduplicate by ID, preserve provenance, inspect the artwork and mark render verification separately. Never invent IDs, pack URLs, visual descriptions or fallback glyphs. If a candidate cannot be verified, keep it outside the canonical registry.

Project-specific editorial contracts take precedence. For example, a project lane that explicitly prohibits emoji remains emoji-free; this registry does not override such restrictions.

Initial state: six owner-supplied IDs; no third-party packs admitted; no live rendering or provider write performed.
