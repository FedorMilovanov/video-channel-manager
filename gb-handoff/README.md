# GB Emmanuel delivery handoff (2026-12-28)

Status: **ready, undelivered**. The Arena sandbox token is scoped to
`video-channel-manager` only (`push` to `gb-is-my-strength` → 403 even
though the permissions API reports `push: true`), so this article cannot be
pushed to the GB remote from here. Everything needed for a one-command
owner delivery is in this directory.

## Files

- `gb-veni-emmanuel-article-v2-corrected.patch` — audited v2 article as a
  single commit on top of GB `main` **f99910d** (2026-12-28 11:00Z),
  52,872 bytes, sha256 `fabdad7af4497f2cfc83cd992b4791aed7dc83e0adf828f996ef712cffac5d0b`.
  Verified on that exact base: `astro:build` green (116 pages incl.
  `/articles/veni-emmanuel/`), `migration:metadata:check` green,
  `npm run validate` 0 errors.
- `veni-emmanuel-gb-article.mdx` — the article source alone, for manual
  application if the patch conflicts after further GB main movement.

## Owner delivery (5 minutes, any machine with GB write access)

```bash
git clone https://github.com/FedorMilovanov/gb-is-my-strength.git
cd gb-is-my-strength
git checkout -b arena/veni-emmanuel-article
git am /path/to/gb-veni-emmanuel-article-v2-corrected.patch   # or: git apply <patch>
npm run astro:build        # expect: 116 pages, exit 0 (Node >= 22.23.4)
npm run migration:metadata:check
git push -u origin arena/veni-emmanuel-article
gh pr create --fill
```

Then merge the PR and verify the live page `/articles/veni-emmanuel/`
after deploy. If `git am` conflicts (GB main moved since f99910d), apply
`veni-emmanuel-gb-article.mdx` manually per the v1 route profile pattern
of neighbouring articles, or regenerate: the md5 of the audited text is
the file above.

Content notes (from the VCM-side audit, already applied in v2): neutral
historical framing in the main text, theology kept in a separate block;
Psalteriolum dating 1633/1710, Cäcilia 1874, Hymnal Noted 1855/1856, Neale
1851, Knox 1939 — supersedes the stale draft dates. Research basis:
Research repo PHOS-009 (Veni Emmanuel dossier, PR #706 merged same day).
