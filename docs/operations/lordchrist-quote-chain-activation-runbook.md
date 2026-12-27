# LordChrist quote chain activation runbook (v10 → v11 → v12 → v13)

The chained quote batches v10, v11, v12 and v13 become live only when their exact
activation triples (`quote-batch-vNNN-queue.json`, `-review.json`,
`-activation.json`) are committed to `main`. A successor queue binds the
SHA-256 of its predecessor's **terminal** protected ledger bytes, so an
activation triple can only be materialized after the predecessor batch is
fully published/verified. Materializing early fails closed by design — that
is expected, not a bug.

## Windows (Europe/Moscow slots 10:00 / 20:00)

| Track | Materialize after | Before first slot | Successor slots |
| --- | --- | --- | --- |
| v10 | v9 terminal (last v9 slot 2026-12-30 20:00 MSK) | 2026-12-31 10:00 MSK | Dec 31: A18-alt (am), A33-alt (pm) |
| v11 | v10 terminal (2026-12-31 20:00 MSK slot verified) | 2027-01-01 10:00 MSK | Jan 1–3: A04, A08, A05, A10-ext, A06, A11 |
| v12 | v11 terminal (2027-01-03 20:00 MSK slot verified) | 2027-01-04 10:00 MSK | Jan 4–6: A07, A14-full, A19, A15, A20, A16 |

"Terminal" means every entry of the predecessor ledger on
`state/lordchrist-telegram` is `published/verified` (or `skipped/impossible`)
— the materializer proves this itself and refuses otherwise.

## Procedure (per track)

1. Check out the state branch read-only, e.g.
   `git worktree add /tmp/vcm-state origin/state/lordchrist-telegram`
   (fetch first), and inspect
   `content/telegram/lordchrist/quote-batch-vNNN-publication-ledger.json`
   (predecessor track) until all entries are terminal.
2. Dry-run from the main checkout root (must be at current `main` with green
   CI; use the repo `.venv`):

   ```bash
   PYTHONPATH=. .venv/bin/python -m scripts.lordchrist_quote_chain_materialize \
     --track v11 \
     --predecessor-ledger /tmp/vcm-state/content/telegram/lordchrist/quote-batch-v10-publication-ledger.json
   ```

   Expect exit 0 with predecessor published counts covering the whole
   predecessor batch and `mode: dry_run`. Any `ValueError` means the
   predecessor is not terminal yet or inputs drifted — stop, do not force.
3. Re-run with `--write`. The tool writes exactly the three activation
   files, refuses to overwrite an existing activation, and re-loads them
   through the publisher inspector (`roundtrip: ok`).
4. Commit **only** the three generated files, push, open/merge the PR, and
   wait for green CI on the exact merged `main` SHA (the scheduled writer
   revalidates exact-main CI under lock).
5. Confirm the first slot: the scheduled publisher run at the slot time
   (`lordchrist-quote-v6-publisher.yml`, scheduled-admission preview →
   candidate for the expected `publication_id`, `needs_initialization: true`
   on the first card), then the Telegram message appears and the state
   ledger records `published/verified`.

## Sources and bindings

- v10 derives posts/calendar from the inert staged candidate
  `quote-batch-v10-candidate.json`; review fields come from its provenance
  plus the A18/A33 research artifacts under
  `content/research/lordchrist-golden-quotes-20261217/christmas-first-edition-review/`.
- v11/v12 derive posts from the inert continuation proposals
  (`quote-batch-v11-proposal.json`, `quote-batch-v12-proposal.json`) joined
  to their exact verified intake entries (format code and review fields);
  the publisher inspector re-derives the same posts and rejects any drift.
- Review registers follow the established owner-authorized preaccepted
  shape (v8/v9): `candidate_state=owner_authorized_preaccepted`,
  `intake_acceptance` cites the owner MAX SOLO directive of 2026-12-26
  covering quotes V9–V13.
- The cloud-dispatch read-only mirror (`scripts/lordchrist_cloud_dispatch.py`)
  evaluates the same chain (v10–v13); it never sends and never gates the
  publisher, but its dry-run workflow should report the chained track.

## Automatic successor preparation (scheduled writer)

Owner directive 2026-12-26/27: no series may require manual activation and no
chain may stall silently. The scheduled quote publisher therefore prepares
successors itself:

- Read-only admission (`scheduled-admission`) calls
  `publisher.successor_preparation(root)`. When the active chained track's
  protected ledger proves terminal and the immediate successor activation is
  absent from both checkouts, admission requests the shared writer with
  `writer_kind=prepare-successor` and the successor track name.
- The writer (same `lordchrist-telegram-publisher` lock, exact green `main`)
  revalidates preparation under lock, runs the materializer CLI with
  `--write` (terminal proof rechecked by the tool), and commits **only** the
  three exact triple paths into the protected state checkout, pushes it, and
  byte-compares the pushed files against the materialized outputs before
  reporting success. It never sends in a preparation run.
- On later scheduled runs, publisher inspectors and the cloud mirror accept
  the triple from protected state when it is absent from `main`: inspectors
  re-derive queue posts/slots from the main-tracked proposal or candidate
  plus exact intakes and reject any drift, tracked-input checks require each
  input tracked in the exact checkout that holds it, and the state checkout
  must be clean. Main landing the triple via PR remains welcome archival
  hygiene but is no longer on the publication critical path — protected
  `main` (required checks, no bypass) cannot be pushed by workflow tokens,
  while the state branch is the writer's sanctioned push target.
- Double-publication protection is unchanged: preparation never initializes
  a ledger or sends; the first publish still goes through the exact-SHA,
  tracked-input, ancestor no-replay, claim and receipt path under lock.

If preparation is needed but the writer step fails, the run fails loudly and
the next scheduled admission retries preparation automatically. Manual
materialization below remains the supported fallback and produces identical
bytes (same digests).

## If a window is missed

Do not hand-edit ledgers, queues or reviews to "catch up", and do not
re-date slots ad hoc. The publisher is strict-next by calendar: a late
activation is evaluated at the next slot run; reconcile from the actual
ledger state and the runbook above, and record the outcome in
`docs/operations/current-state.md`.
