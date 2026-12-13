"""Read-only reconciliation of ledger receipts against public message ids.

Why this exists
---------------
A publication is only real if a reader can open it. The ledger records
`provider_effect: verified`, but "Telegram accepted the POST" and "the message is
publicly retrievable" are different claims, and only the second one can be checked
from outside without credentials.

This module reconciles the two halves that are checkable read-only:

* the ledger's numeric message ids, which must be unique and monotonic in time;
* the public viewer's message ids, which come from *observed* markup.

It deliberately does not fetch anything. Scraping is a runner concern; the rules
that decide whether two observations agree belong here and can be tested.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

# `[10:18](https://t.me/lordchrist/1651)` — the viewer's per-post permalink.
_POST_LINK = re.compile(r"https://t\.me/[A-Za-z0-9_]+/(\d{1,12})")


@dataclass(frozen=True)
class Receipt:
    """One ledger row that claims a public message."""

    publication_id: str
    message_id: int
    published_at_utc: str


def parse_public_ids(markup: str) -> list[int]:
    """Message ids visible in a viewer page, in page order.

    Duplicates are collapsed: the viewer repeats a post's link in the quote
    header and the permalink footer, and counting both would fabricate a
    second message.
    """
    seen: dict[int, None] = {}
    for raw in _POST_LINK.findall(markup):
        seen.setdefault(int(raw), None)
    return list(seen)


def duplicate_receipts(receipts: Iterable[Receipt]) -> list[int]:
    """Message ids claimed by more than one publication.

    Two publications cannot share one message id. When they do, at least one
    ledger row is wrong, and the lane cannot tell which — so it must fail loudly
    rather than pick one.
    """
    counts: dict[int, int] = {}
    for receipt in receipts:
        counts[receipt.message_id] = counts.get(receipt.message_id, 0) + 1
    return sorted(mid for mid, count in counts.items() if count > 1)


def id_order_matches_time(receipts: Sequence[Receipt]) -> bool:
    """Whether message ids increase together with publication time.

    Telegram assigns ids monotonically, so a receipt whose id runs backwards
    relative to its timestamp proves the row was written from a different
    message than the one it names.
    """
    ordered = sorted(receipts, key=lambda r: r.published_at_utc)
    ids = [r.message_id for r in ordered]
    return ids == sorted(ids)


def missing_public(receipts: Iterable[Receipt], public_ids: Iterable[int]) -> list[int]:
    """Receipts the public viewer does not show.

    Only meaningful for a viewer page that actually covers the receipt's range;
    a receipt outside the fetched window is not missing, it is unobserved. The
    caller is responsible for passing an adequate window, which is why this
    function takes ids rather than fetching them.
    """
    visible = set(public_ids)
    return sorted(r.message_id for r in receipts if r.message_id not in visible)


def gaps(public_ids: Sequence[int]) -> list[tuple[int, int, int]]:
    """Ranges of ids between two observed messages.

    Each gap is a message the quote lane did not write. Sizing those gaps is how
    a lane proves it is not the only writer of its channel — a claim no ledger
    can make about itself.
    """
    ordered = sorted(set(public_ids))
    return [(a, b, b - a - 1) for a, b in zip(ordered, ordered[1:], strict=False) if b - a > 1]
