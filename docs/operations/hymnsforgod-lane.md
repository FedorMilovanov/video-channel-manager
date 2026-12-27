# HymnsForGod channel lane (@hymnsforgod)

Operational home for the "Гимны и Песни Хвалы" hymn-study lane: for each hymn — its
history, a literal (word-for-word, non-singing) translation, and word-by-word notes,
in Russian.

## Stage 1 — authored, awaiting exact target binding (landed with this change)

- Channel profile: `content/telegram/channels/hymnsforgod.json` (promoted
  byte-identically from its staging path on 2026-12-27; digest
  `sha256:5463b82b…`). The live write-authority flag for every bound channel is
  owned solely by `docs/operations/channel-write-authority.json`.
- Authored cycle: `content/telegram/hymnsforgod/cycle-2027-01-christmas/` (posts + big article;
  live release in `cycle-2027-01-redated/` — re-dated 2026-12-27, see Stage 2)
  (manifest + six posts): «Тихая ночь» (1818), «Придите, верные» (Adeste Fideles),
  «Слушайте! Ангелы вещают» (Hark! The Herald Angels Sing, 1739),
  «О малый град Вифлеем» (1868), «Ангелы, к нам весть дошла» (Les Anges dans nos
  campagnes), «Радуйся, мир!» (Joy to the World, 1719). Status in the manifest:
  authored, pending target binding. No slot dates are frozen yet.
- Big article: `content/telegram/hymnsforgod/cycle-2027-01-christmas/articles/hymnsforgod-veni-emmanuel-big-article.md`
  — «Приди, приди, Эммануил» (Veni Emmanuel) as a separate long-form study
  (Latin textual history, the funeral-procession tune, English and Russian
  translation drift, and a theological block on the Israel addressee of the
  Latin refrain), Telegraph-ready. Research by Еммануил; edited and
  fact-checked for this lane. Registered in the manifest under
  `big_articles`; publication route decided at Stage 2.
- Read-only discovery workflow: `hymnsforgod-generic-target-discovery.yml`
  (manual dispatch, main only; proves bot identity via getMe, resolves the public
  username to its numeric chat id via getChat, checks administrator posting
  permission, and freezes an immutable binding candidate as a workflow artifact).

Why staged: a profile under `content/telegram/channels/` may only land together
with its frozen target binding and its authority-snapshot / runbook rows (enforced
by the channel write-authority tests). The binding values (numeric chat id, bot
id) do not exist until discovery runs against the real bot, so the profile waits
at the staging path above.

## Owner steps (one time, cannot be automated from the sandbox)

1. Make a bot an administrator of @hymnsforgod with the post-messages permission:
   either reuse the existing ministry bot (add it to the channel's administrator
   list) or create a dedicated bot via @BotFather and add that one.
2. No new secret is needed: one bot token authenticates the bot in every
   channel where it is an administrator, so discovery reuses the existing
   `LORDCHRIST_TELEGRAM_BOT_TOKEN` repository secret (the same arrangement the
   rich-text profile of the main channel already uses). Channels are kept
   apart by their frozen target bindings (numeric chat ids), not by secrets.
   Only if a brand-new dedicated bot is preferred would its token have to be
   added — silently rotating the shared secret value is out of scope here.
3. Dispatch discovery from `main`, naming the staging profile and the bot:

   ```bash
   gh workflow run hymnsforgod-generic-target-discovery.yml --ref main \
     -f profile_path=content/telegram/channels/hymnsforgod.json \
     -f expected_bot_id=<numeric bot id> \
     -f expected_bot_username=<bot username without @>
   ```

   Then share the run link or the uploaded
   `hymnsforgod-generic-target-binding-<sha>` artifact content.

## Stage 2 — agent-side, after the discovery artifact arrives

1. Promote the staging profile byte-identically to
   `content/telegram/channels/hymnsforgod.json`; commit the frozen binding as
   `content/telegram/channels/hymnsforgod-target-binding.json`; add the matching
   authority-snapshot row and runbook table row (real discovered ids only —
   nothing is guessed or hand-derived).
2. **Done 2026-12-27.** Release queue built from the six authored posts
   (`release-2027.json`, daily 19:30 Europe/Moscow from 2026-12-27, strict
   order, `daily_verified_limit=1`, window = until next slot) and the scheduled
   poster lane `.github/workflows/hymnsforgod-scheduled-poster.yml` added on
   the shared writer lock `lordchrist-telegram-publisher` with its own ledger
   in protected state (`content/telegram/hymnsforgod/cycle-2027-01-christmas/ledger.json`).
   As with every generic-channel lane, the first send is a manual canary
   (provider-verified receipt required by the runtime before any scheduled
   dispatch); the agent performs it under MAX SOLO, no owner step.
3. **Done in the same PR.** Write authority flipped only via the reviewed
   snapshot/profile change (profile digest unchanged — the flag is not part of
   the digest; the snapshot file hash was recomputed). No owner activation
   step exists at any point.
4. **Fact-correction re-authorization (2026-12-27).** The six posts and the
   Emmanuel article were corrected against the external audit corrections
   report (2026-12-27) and independent source checks (autograph witnesses,
   first-print layers, Whitefield 1753 couplet, Chadwick 1862, ANTIOCH/COMFORT
   1832/33, Psalteriolum Koeln 1633/1710, Hymnal Noted 1855/1856); the release
   was rebuilt and re-authorized with a new digest (see
   `cycle-2027-01-redated/manifest.json`), the poster workflow `RELEASE_DIGEST`
   updated to match, and a **fresh ledger** must be initialized for the
   corrected digest before the manual canary (`INITIALIZE:<new digest>`) —
   the pre-correction release/ledger must not be dispatched. No slot has been
   published from the corrected release yet; the first send remains the
   manual canary for slot 1 inside its window.
5. **Re-date +1 day and scheduled-admission repair (2026-12-27 evening).**
   The 2026-12-27 first slot crossed its 360-minute freshness deadline
   (22:30Z) while the correction PR merge and main CI completed, so the
   release was rebuilt/re-authorized with all six slots shifted to
   2026-12-28..2027-01-02 (digests in the manifests; the 2026-12-27 digest
   must not be dispatched; fresh ledger required). The same change fixes
   the scheduled admission grep (the freshness CLI emits `requires_writer`,
   not `action`), adds `--recover-stale-predecessors` to exact manual
   prepares, and adds in-window crons (16:31Z/19:31Z).
6. **Fresh state directory for the corrected digest (2026-12-27 evening).**
   The earlier `cycle-2027-01-redated/` ledger in protected state belongs
   to the superseded pre-correction digest and never dispatched; the
   workflow refuses to initialize into a non-empty dir, so the corrected
   release uses `cycle-2027-01-redated-v2/` in protected state
   (`RELEASE_RELATIVE_DIR`, canonical claim paths in
   `telegram_dispatch_claim.py`). The repo-side release file stays in
   `cycle-2027-01-redated/`.
