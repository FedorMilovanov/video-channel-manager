# docs/arena — recovery note (2026-12-28)

Recovered verbatim from branch `arena/e0c197c1-video-channel-manager`
(commit `c96353041`, 2026-12-12, "perf(quote-v6): narrow writer critical section"):

- `execution-architecture-improvement.md` — shared-writer-lock architecture review
  (10 publication directions, one lock, disjoint ledgers).
- `root-cause-queue-lag-omissions.md` — analysis of PR #1240 admission/writer split:
  admission result is not handed to the writer, so the full queue/ledger/cross-track
  recomputation repeats under the lock.

NOT recovered here: the branch's `prepare_locked` publisher refactor and its test
(`tests/test_lordchrist_quote_v6_prepare_locked.py`). Main's quote publisher has since
evolved into the chained v6→v13 architecture (2026-12-26/27), so the December refactor
does not apply cleanly. Whether the "minimal mutable re-read under lock" property holds
in the current chained publisher needs a fresh evaluation against today's code before
any port; do not cherry-pick blind. The branch is preserved untouched for audit.
