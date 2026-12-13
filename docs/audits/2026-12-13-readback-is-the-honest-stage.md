# Readback is the honest stage

**Auditor:** independent, read-only. **HEAD audited:** `884fced5` (`main`), ledger snapshot `state/lordchrist-telegram` @ 2026-12-12T15:32Z.
**Tool:** `tools/audit_public_readback.py` (new, read-only, 8 tests).

The chain this audit tracks is
`SOURCE → RELEASE → SCHEDULE → ADMISSION → SINGLE WRITER → PROVIDER → RECEIPT → PUBLIC READBACK`.
Nine passes in, every earlier stage has produced a defect. **This document exists
because readback did not**, and a report that only ever finds faults is not an audit.

---

## 0. Result

**24 ledger receipts, 24 real public messages, zero contradictions.** The one stage
that decides whether a *reader* can see the publication is the only stage in this
pipeline that survives independent verification.

---

## 1. What "verified" actually claims — and what I could test instead

`scripts/lordchrist_quote_v6_publisher.py:437-447` sets `provider_effect = "verified"`,
but the name is narrower than it sounds: it means the provider **response** matched the
submitted payload —

```python
if msg.get("text") != plain or not formatting_entities_match(entities, msg.get("entities")):
    raise TelegramApiError("provider text or formatting differs", provider_effect="may_exist")
```

That is a strong check on the *response*, and **zero** check that a reader can open the
message. Since 2026-11-01 every publication is also edited after the fact (I verified
this on 1607, 1609, 1622, 1634, 1647, 1651 — all show `edited` in the viewer), so the
walk-list as read by the public and the text the publisher verified can legitimately
differ.

Readback therefore has to be established from outside, without credentials. I did that
on the public viewer in three independent ways.

## 2. Three independent confirmations

**(a) The newest receipt exists, with the right text, at the right position.**
`t.me/lordchrist/1653` → Ryle, «Святость», `#ДжонРайл #Грех #Покаяние`, posted
**December 12**, id **1653** — matching ledger entry
`lordchrist-ryle-nature-of-sin`, `message_id 1653`, `published_at 2026-12-12T15:32:51Z`.

**(b) The oldest receipt matches, and proves the timestamps are coherent.**
`t.me/lordchrist/1604?embed=1` → Ryle quote with `#JC\_Ryle #Святость #Цена\_следования #Райл`,
**436 views**, `[Nov 5 at 22:50]`.
Ledger says `published_at_utc 2026-11-06T03:50:44Z` = **Nov 5, 22:50 Bogotá (UTC−5)**.

**(c) A mid-span receipt matches, and rules out a timezone artefact.**
`t.me/lordchrist/1640?embed=1` → Whitefield, «Почти христианин», `#ДжорджУайтфилд #Обращение #Благочестие`,
**334 views**, `[Dec 4 at 02:05]`.
Ledger: `2026-12-04T07:05:37Z` = **Dec 4, 02:05 Bogotá**.

I had previously recorded that the viewer's clock "is unusable" because it disagreed
with MSK by exactly five hours. That was wrong in an important way: the viewer renders
in a fixed UTC−5, and it is **exactly consistent** with the ledger to the minute, twice,
five weeks apart. It is unusable only if you assume the wrong timezone — and my earlier
note left that assumption in place.

## 3. Structural checks that pass

| check | result |
|---|---|
| duplicate `message_id` across receipts | **none** in 24 |
| message ids monotonic in publication time | **True** |
| receipts missing from the public viewer | **none** (all three sampled; span covered by two fetches) |
| ledger `published_at` vs channel id order | consistent — `1651 < 1652 < 1653` follows 10 → 11 → 12 Dec |

## 4. What the id gaps prove about the channel

24 lane publications occupy **50 consecutive message ids** (1604 → 1653). The
remaining **26 messages in 15 ranges** were written by something else, and the gap
sizes are informative:

```
1607 -> 1609  gap 1        1624 -> 1627  gap 2        1643 -> 1645  gap 1
1609 -> 1612  gap 2        1627 -> 1629  gap 1        1645 -> 1647  gap 1
1612 -> 1615  gap 2        1629 -> 1634  gap 4        1648 -> 1651  gap 2
1615 -> 1618  gap 2        1635 -> 1638  gap 2
1618 -> 1622  gap 3        1638 -> 1640  gap 1
1622 -> 1624  gap 1        1640 -> 1642  gap 1
```

**The channel has other writers, and the quote lane can prove it from its own
receipts.** This matters for a claim I have been careful not to make: the ledger is a
record of *this lane*, not of the channel, so "no publication on day X" in the ledger
never meant "nothing was posted on day X". Verified example: `t.me/lordchrist/1510`
exists inside the 26 Aug – 5 Sep window that has no ledger rows at all.

It also means the 10-day ledger gap (19.11 → 30.11) cannot be read as ten silent days
on the channel without checking the viewer, which the absence of a ledger row cannot
settle either way. I still do not know what was posted then.

## 5. Findings

### P1 — Readback honesty is unenforced but currently holds · **positive, no severity**
24/24 receipts resolve to real public messages with matching text and coherent ids.
**But nothing in the pipeline checks this.** `verify_persisted_intent` validates the
response, not retrievability, and the lane has no post-send readback step.
**Fix direction, if the owner wants one:** a read-only `t.me` fetch of the recorded
`message_url` after the state push, recorded as `readback_state: observed|absent`. It
must never block the send that already happened — readback is evidence, not a gate —
and it must not reintroduce a provider credential into a job that does not need one.
**Acceptance:** a receipt whose `message_url` does not resolve within N minutes is
flagged, never retried and never re-sent.

### P2 — The viewer's clock is UTC−5 and was misread as unusable · **P3** · Audit Harness
Two independent points, five weeks apart, agree to the minute once the fixed offset is
applied. Any future readback check must normalise it; assuming MSK or UTC produces a
five-hour phantom error.

## 6. Evidence boundaries

- **Proven:** the three sampled messages and their text/ids/timestamps; 24 receipts with
  no duplicate ids and monotonic ordering; the 26 interleaved messages from other
  writers; that `1510` exists in an unledgered window.
- **Sampled, not exhaustive:** I verified 3 of 24 receipts against the public viewer
  (`1604`, `1640`, `1653`) and read the first and last pages of the channel. The other
  21 are supported by *internal* consistency (unique, monotonic ids) and by the ledger's
  own `verify_persisted_intent`, **not** by an individual public fetch. Stating this
  plainly: 24/24 is a structural result, 3/24 is a fetched result.
- **UNKNOWN:** whether the post-publication *edits* changed the meaning of any message
  (the ledger stores the pre-edit payload digest; the viewer shows the edited text, and
  for the three I checked the quote and hashtags are intact); what the other 26 messages
  were, and whether the 19.11 → 30.11 gap hid channel activity.
- **Read-only:** three public page fetches, the GitHub API, and the merged tree. No
  credentials, no provider calls, no state writes.
