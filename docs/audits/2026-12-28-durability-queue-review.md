# Durability and queue-sizing review — 2026-12-28

## Scope

Read-only review of current `main` `c94c49f5af817b65e8e5bbe67ab57a8e48a220df`
and open draft PR #1453. No real Telegram/provider call, protected-state write,
activation, ledger registration, or publication was performed. The S06/S07
fail-closed patch in PR #1394 is separate from these follow-up findings.

## Durable attempt and recovery boundaries already present

- `consume_dispatch_claim` persists an exact claim and lease in a protected Git
  commit before entering the provider adapter. A lost push response, stale
  checkout, competing claim, or missing lease does not authorize reentry.
- Existing tests cover fresh/stale clones, two racing claimants, a lost push
  witness, an interrupted claim, exact lease witnesses, and a process crash after
  a fake provider execution. A fresh state clone retains the remote claim and
  rejects a second provider call.
- `describe_claim` can diagnose a proven dead holder as
  `stale_claim_proven_dead_holder`, but always returns `resend_permitted=false`.
  There is no lease-expiry path that turns a stale claim into permission to send
  again. Remote-host and unresolved-holder cases likewise never authorize replay.
- A `may_exist` provider outcome is non-retryable by schema and transitions the
  ledger to `unknown` while retaining the intent binding. This is the intended
  conservative ambiguous-send behavior.

These are existing controls, not new authority granted by this review.

## Receipt-write failure probe

An isolated provider-free pytest probe used the real generic dispatch/claim path
with a fake verified provider outcome and a simulated failure while writing the
canonical `.outcome.json` after provider success.

Observed result:

```text
provider_calls=1 canonical_receipt=False handoff_receipt=False
reentry=blocked ledger=dispatching/may_exist
```

The probe passed (`1 passed`). The second send attempt was rejected before the
provider adapter, so this scenario does **not** demonstrate duplicate publication.
It does demonstrate an unresolved recovery/availability incident: a verified
provider receipt can be lost while the durable claim remains and the ledger stays
`dispatching/may_exist`.

Raw log: `/tmp/vcm-current-main-durability-receipt-probe.log`.
Probe source: `/tmp/vcm-durability-probe-test.py` (outside the repository).

A safe follow-up must reconcile the exact provider attempt or add a durable
receipt-only recovery/outbox mechanism. It must not blindly resend the payload.
The existing process-restart test covers a crash after a fake provider execution;
the probe above specifically covers the later receipt-write boundary. No
production durability change is included in PR #1394.

## Queue sizing and #1453

Open draft #1453 (`193c07f90327b11fe70b37c33dc0bef458fd3a95`) changes the quote
batch and dispatch sequence limits from 60 to 100 and adds an offline append-only
preview. Its own description explicitly says that no refillable live queue or
atomic state transition is wired, and that quiz consolidation, scheduling, provider
sends, and protected-state writes are not implemented.

The current quiz series model has `items` constrained to **8–10** entries and
explicitly forbids padding weak questions to satisfy a fixed count. Therefore the
previously requested quote range of **50–100** and quiz range of **20–50** cannot
be delivered by raising a schema limit. Quiz sizing would require a separately
reviewed content, calendar, release, ledger, and authorization design; it must not
be inferred from #1453 or from the S06/S07 execution fix.

Recommendation: keep queue consolidation and any quiz batch-size change as a
separate owner-coordinated design with #1453's owner. Do not combine that work
with the S06/S07 fail-closed patch or alter existing pinned releases/receipts.
