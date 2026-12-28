# Branch disposition: arena/ea542152 (2026-12-28)

Branch `arena/ea542152-video-channel-manager` (tip `86e369f49`, 2026-12-19,
"provider-inert quote successor batch & charnock exit-3 diagnostics") is
**superseded by main**; no port is needed:

- Its quote-successor/batch core (`lordchrist_quote_batch` successor previews,
  successor batch builder) landed on main in evolved form as
  `src/video_channel_manager/lordchrist_quote_batch.py` plus
  `scripts/lordchrist_quote_successor.py` and the chained v7→v13 publisher
  wiring (see PRs #1453/#1458 for the append generalization).
- Its Charnock exit-3 diagnostics (fail-closed guards with explicit
  no-provider-effect messages) are present on main in
  `lordchrist-charnock-scheduled-reissue.yml`, including the
  rejected-manual-dispatch diagnostic job. Staff-mode no-op handling for
  late/stale scheduled attempts was added separately in PR #1458.

The branch is preserved untouched for audit. Do not cherry-pick: its
merge-base predates the chained publisher architecture.
