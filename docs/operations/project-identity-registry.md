# Project identity registry

Updated: 2026-11-17 (VK legacy-credential quarantine and API/browser identity guidance aligned; historical checkpoints retained)

This repository operates three separate media projects owned by Fedor Milovanov. They are never aliases of one project and must not be mixed in descriptions, comments, playlists, manifests, API writes, reports, ledgers, results, or public footer links.

Every provider operation declares one `project_key` and binds exact provider identities. Credential aliases are labels, not project identities.

## Credential model

### YouTube

YouTube uses channel-specific local OAuth aliases:

| Project | OAuth alias | Exact channel ID |
| --- | --- | --- |
| `lord-god-strength` | `fedor-milovanov` | `UCeSJsC6go2c9pdJCuUI1BYA` |
| `legendary-poet` | `legendary-poet` | `UC-78ys2S3cQ3lpqgXfo-SvQ` |
| `milovi-cake` | `milovi-cake` | `UCMDnxfGZiBqcDzgUV1zjFpw` |

Every scan or write verifies the exact returned channel ID. Reauthorizing one alias never substitutes another project.

### VK

**Historical credential, not current authority:** one VK user access token was previously shared across the managed communities under local aliases `legendary-poet` and `default`. Both aliases refer to the **quarantined legacy credential** (issue [#662](https://github.com/FedorMilovanov/video-channel-manager/issues/662)); it must not be used for any API read/write, login/`--force`, flood retry, alias rotation, or as a fallback when another project's credential is unavailable. No valid successor **user** token is implied by this registry. A reviewed community access key may enable only its independently proven permissions/target: `vk-lord-god-community-key` is the Lord God **wall** credential, not generic VK Video or a user-token replacement. See [VK quarantine policy](vk-credential-quarantine.md).

The same rule applies to browser authentication. The same already-authorized VK browser profile/session may be reused across all VK communities currently registered in this repository because they are managed by the same owner/admin account. In particular, a working VK session previously used for The Legendary Poet may also be used for Milovi Cake; a separate browser profile is not required merely to isolate projects.

A browser profile/session is authentication context, not target identity. Prefer reusing a known-working authorized profile instead of creating another profile or forcing another VK login. Before any `browser_ui_write`, still prove the exact `project_key`, `community_id`, and `owner_id` in the active target surface before file selection or any provider mutation. If the session lacks management rights or exact target proof fails, stop before the write.

Project isolation requires exact:

- `project_key`;
- `community_id`;
- `owner_id`;
- project link profile;
- manifest, plan, journal, result, and postflight.

Never select a community by VK alias, browser profile, display order, remembered context, or vanity route alone.

### Instagram

Instagram production publishing uses an exact Instagram Professional account ID as the provider target. Authentication mode, token type, Page ownership and display names are not substitutes for target identity.

For the currently proven `legendary-poet` Facebook Login compatibility route, the externally stored Page Access Token authenticates Graph access while the exact Instagram Professional account ID `17841435926122104` and username assertion `the.legendary.poet` select and verify the provider target. The linked Facebook Page is `The Legendary Poet`, Page ID `1299632476567433`.

The Page Access Token is secret material and is never stored in this registry or committed to Git. The local runtime must keep it in ignored `.env` / approved secret storage. Any future Instagram project binding must be registered separately with exact IDs before provider mutation.

## Project 1: Господь Бог — Сила Моя

- Project key: `lord-god-strength`
- Content: Scripture study, theology, sermons, translations, biographies, apologetics

### YouTube

- Handle: `@fedormilovanov`
- Public channel: https://www.youtube.com/@fedormilovanov
- Videos: https://www.youtube.com/@fedormilovanov/videos
- Shorts: https://www.youtube.com/@fedormilovanov/shorts
- Channel ID: `UCeSJsC6go2c9pdJCuUI1BYA`
- OAuth alias: `fedor-milovanov`

A guarded write requires write scope and exact resolution to `UCeSJsC6go2c9pdJCuUI1BYA`. Alias `legendary-poet` must never be substituted.

### VK

- Community: `† Господь Бог - Сила Моя! †`
- Canonical public URL: https://vk.ru/the_lord_god_is_my_strength
- Compatibility URL: https://vk.com/the_lord_god_is_my_strength
- VK Video: https://vkvideo.ru/@the_lord_god_is_my_strength
- Community ID: `60805374`
- API owner ID: `-60805374`
- Historical shared VK **user-token** alias: `legendary-poet` (**quarantined; no VK API calls**)

- Separately reviewed **wall-only** community-key alias: `vk-lord-god-community-key` (exact community `60805374`; not a blanket video-upload permission)

Historical `gospod_bog` routes are operational references, not canonical viewer-facing links, unless freshly verified and registered.

### Instagram

- Professional username: `thelordgodismystrength`
- Professional account ID: `17841433845016161`
- Linked Facebook Page ID: `1457892317403899`
- Verified Graph host: `https://graph.facebook.com`

The exact Page-token owner and `instagram_business_account` binding were checked via independent GET-only Graph verification in November 2026 (Issue #869 and `scripts/instagram/lord_god_reels_readback_cloud_20261112.py`). This records **target identity only**, not Reel delivery, credential validity for future dates, approval of source rights, or authorization to publish. The Nov 11–13 failed Reels and the Nov 14 scheduled release remain subject to their individual immutable provider-effect and owner-authority gates.

### Other registered links

- Website: https://gospod-bog.ru/
- Telegram: https://t.me/lordchrist
- Rutube: https://rutube.ru/channel/1876662/
- Odnoklassniki: https://ok.ru/christjesus
- Facebook: https://facebook.com/groups/116164165395881

Default compact footer: website, Telegram, canonical VK, VK Video, and Rutube only.

## Project 2: The Legendary Poet — Легендарный Поэт

- Project key: `legendary-poet`
- Content: poetry, literary history, music, AI-assisted creative experiments

### YouTube

- Handle: `@TheLegendaryPoet`
- Public channel: https://www.youtube.com/@TheLegendaryPoet
- Videos: https://www.youtube.com/@TheLegendaryPoet/videos
- Shorts: https://www.youtube.com/@TheLegendaryPoet/shorts
- Channel ID: `UC-78ys2S3cQ3lpqgXfo-SvQ`
- OAuth alias: `legendary-poet`

Every write binds exactly `UC-78ys2S3cQ3lpqgXfo-SvQ`. The Lord God alias/channel must never be substituted.

### VK

- Community: `The Legendary Poet - Легендарный Поэт`
- Canonical public URL: https://vk.ru/thelegendarypoet
- Compatibility URL: https://vk.com/thelegendarypoet
- Public Clips route: https://vkvideo.ru/@thelegendarypoet/clips
- Community ID: `235216998`
- API owner ID: `-235216998`
- Historical shared VK **user-token** alias: `legendary-poet` (**quarantined; no VK API calls**)

Operational/admin routes are not public links:

- https://cabinet.vkvideo.ru/dashboard/@thelegendarypoet
- https://cabinet.vkvideo.ru/dashboard/@thelegendarypoet?filterPreset=published&section=video_my_content&subsection=video_my_content_clips

### Instagram

- Professional username: `the.legendary.poet`
- Professional account ID: `17841435926122104`
- Linked Facebook Page: `The Legendary Poet`
- Facebook Page ID: `1299632476567433`
- Proven compatibility login mode: `facebook`
- Proven Graph host: `https://graph.facebook.com`

Read-only provider evidence on 2026-09-09 resolved the Facebook Page's `instagram_business_account` exactly to ID `17841435926122104` / username `the.legendary.poet`; direct identity read and `content_publishing_limit` also succeeded with the externally stored Page Access Token. The Graph API version used for that checkpoint was `v26.0`; it is evidence, not a permanent hard-coded version.

Every Instagram write must bind exact account ID `17841435926122104`; username is an additional assertion, not a replacement for the numeric ID. The Facebook Page ID and token authenticate/bridge the compatibility route but do not change the Instagram mutation target.

### RUTUBE

- Public channel: https://rutube.ru/channel/74579453/
- Exact registered channel ID: `74579453`
- Preferred YouTube source: `UC-78ys2S3cQ3lpqgXfo-SvQ`
- Preferred migration path: owner-operated first-party YouTube transfer in RUTUBE Studio; see [native transfer runbook](windows-isolated-headless-browser.md#rutube-migration-route-legendary-poet).

The retained Studio snapshot contains 69 video cards and 53 Shorts cards, but does not establish a complete, exact-owner catalog. Treat those counts as historical evidence only. Reconcile existing target content before the first bulk transfer; never assume the native importer deduplicates older manual uploads. Custom scripts, crawlers, or automated Studio interaction require the separate special permission described in Appendix D, clause 22 of the RUTUBE agreement.

### Other registered links

- Website: https://thelegendarypoet.ru/
- Telegram: https://t.me/thelegendarypoet
- Telegram channel ID: `-1003345085810` (read-only discovery, 18 November 2026)
- Shared posting bot: `@preaching_mp3_bot` / `8716602202`, administrator with `can_post_messages=true` on this exact channel (verified in Issue #1036). Credential reuse does not authorize dispatch; profile and state are separate.
- Rutube: https://rutube.ru/channel/74579453/

Default public footer: website, Telegram, canonical VK, and Rutube. Add the public Clips route only when the target text specifically promotes short-form material. Never put `cabinet.vkvideo.ru` in public output.

## Project 3: Milovi Cake

- Project key: `milovi-cake`
- Content: author cakes, bento cakes, wedding/children's/3D cakes and handmade desserts
- Exact provider identity was re-proved by a read-only operator snapshot on 2026-08-10 under Issue #257.

### YouTube

- Handle: `@milovi_cake`
- Public channel: https://www.youtube.com/@milovi_cake
- Channel ID: `UCMDnxfGZiBqcDzgUV1zjFpw`
- OAuth alias: `milovi-cake`

The read-only provider snapshot returned channel title `Milovi Cake`, `customUrl=@milovi_cake`, and exact channel ID `UCMDnxfGZiBqcDzgUV1zjFpw`. A handle must never substitute the exact channel ID in operational identity.

### VK

- Community: `Milovi Cake - Торты и Десерты - Санкт-Петербург`
- Canonical public URL: https://vk.ru/milovi_cake
- Compatibility URL: https://vk.com/milovi_cake
- Community ID: `68859909`
- API owner ID: `-68859909`
- Historical shared VK **user-token** alias: `legendary-poet` (**quarantined; no VK API calls**)

The former shared alias is historical and **must not be reused for API calls**. A separately reviewed credential is authentication only, never proof of the target. The target is selected by `project_key=milovi-cake`, `community_id=68859909`, and `owner_id=-68859909`. The Milovi Issue #323 resolver considers `milovi-cake` and `shared-vk-user` candidate aliases, but their names alone are **not** proof of provenance, current privileges or authority to mutate.

The same VK browser session used for the other registered Fedor-managed communities is valid for Milovi Cake when that session has the required admin rights. Do not require a Milovi-specific browser login/profile solely because the target project is Milovi; prove the exact Milovi target immediately before any UI mutation instead.

### Instagram

- Professional username: `milovi_cake`
- Professional account ID: `17841407843933779`
- Linked Facebook Page ID: **not independently verified in the current registry checkpoint**; do not infer one from the Instagram account ID or from another project's Page.

The exact Instagram Professional account/username were confirmed by read-only Graph preflight recorded in Issue #790 (November 2026). This identity checkpoint does **not** imply approval of every Reel, a successful Meta upload, a publishable video, or standing permission to write. Continue to use the separately reviewed immutable release and per-attempt provider guards.

### Other registered links

- Website: https://milovicake.ru/
- Telegram: https://t.me/MiloviCake
- Dzen: https://dzen.ru/milovicake.ru

Only cake content belongs to Milovi cake-transfer queues. Personal/family/non-cake channel material is always out of scope unless a separate reviewed operation explicitly says otherwise.

## Mandatory isolation rules

1. Every plan, journal, report, backup, and manifest includes `project_key`.
2. Every YouTube operation binds exact expected channel ID, not only alias/title.
3. Every VK operation binds exact community and owner IDs, not token alias, browser profile, or vanity URL.
4. Every Instagram operation binds exact Instagram Professional account ID; Page ID, username, login mode and credential never substitute for it.
5. Each plan uses only the selected project's registered link profile.
6. Cross-project promotion is forbidden by default and requires an explicit per-operation exception.
7. Unknown links, handles, routes, or IDs fail closed.
8. Preflight prints/resolves the exact project/provider identities applicable to the operation and rejects mismatches.
9. The quarantined **VK API token** aliases `legendary-poet` / `default` are never valid API authority. The existing, separately authorized **isolated VK browser session** may be reused across communities only after exact `project_key`/community/owner proof; authentication context alone never determines the project.
10. Public and admin routes remain distinct.
11. Source-code profiles and validators stay synchronized with this registry; documentation alone never authorizes writes.
12. Only one exact project-bound owning issue may authorize the next operation.
13. Milovi Cake read-only reconciliation is owned by Issue #257; that issue does not authorize provider writes or deletion.
14. Reuse of an already-authorized VK browser profile is preferred over creating per-project browser profiles; exact target proof remains mandatory before every browser write.
15. Instagram credentials authenticate only; a valid Page Access Token or green preflight is never standing execution authority for a new publication.

## Required identity checks

Lord God:

```text
project_key: lord-god-strength
YouTube OAuth alias: fedor-milovanov
YouTube channel ID: UCeSJsC6go2c9pdJCuUI1BYA
VK community ID: 60805374
VK owner ID: -60805374
```

Legendary Poet:

```text
project_key: legendary-poet
YouTube OAuth alias: legendary-poet
YouTube channel ID: UC-78ys2S3cQ3lpqgXfo-SvQ
VK community ID: 235216998
VK owner ID: -235216998
Instagram Professional username: the.legendary.poet
Instagram Professional account ID: 17841435926122104
Facebook Page: The Legendary Poet
Facebook Page ID: 1299632476567433
```

Milovi Cake:

```text
project_key: milovi-cake
YouTube OAuth alias: milovi-cake
YouTube channel ID: UCMDnxfGZiBqcDzgUV1zjFpw
VK community ID: 68859909
VK owner ID: -68859909
```

Only separately reviewed, nonquarantined credentials or an already-authorized isolated browser session may authenticate supported operations. Exact numeric IDs and `project_key` still decide the target; no login, scan, write or account substitution is permitted when provenance/target cannot be proven.
