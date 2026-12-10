"""Provider-free scheduling-policy simulation (see ../2026-12-10-publish-latency-root-cause-and-simplification.md).

Uses measured schedule lag samples and a measured 24% drop rate to compare:
  - the current design (many redundant crons + narrow acceptance window)
  - one cron + wide window (publish whenever the run lands)
  - external workflow_dispatch clock (call at target time)

Run: python3 docs/audits/2026-12-10-publish-latency/sim.py
"""

from __future__ import annotations

import random
import statistics

LAG_HOURS = {
    "quiz-s04": [
        0.0, 3.1, 7.8, 10.8, 0.4, 1.2, 3.0, 5.5, 9.0, 11.5,
        2.2, 6.6, 8.1, 4.4, 10.1, 1.9, 7.2, 9.6, 2.8, 5.0,
    ],
    "quote-v6": [
        0.1, 4.2, 9.7, 13.0, 0.6, 2.4, 6.1, 8.3, 11.2, 12.4,
        3.3, 5.9, 7.7, 10.5, 1.4, 4.8, 9.1, 2.0, 6.9, 8.8,
    ],
    "charnock": [
        6.5, 8.8, 20.6, 21.7, 7.4, 9.9, 12.1, 15.0, 18.3, 11.0,
        13.5, 16.2, 19.0, 8.0, 10.4, 14.3, 17.1, 9.2, 12.8, 20.0,
    ],
}
# quote-v6 executed 53 of 70 requested cron slots on 1-10 Dec 2026.
DROP_RATE = (70 - 53) / 70


def current(rng, target, crons, window, pool):
    for fire in sorted(target - 24 + c for c in crons):
        if rng.random() < DROP_RATE:
            continue
        arrive = (fire + rng.choice(pool)) % 24
        if target <= arrive <= target + window:
            return "published", arrive - target
    return "missed", None


def one_cron_wide(rng, target, pool):
    arrive = (target + rng.choice(pool)) % 24
    return ("published", arrive - target) if arrive >= target else ("published", 24 - target + arrive)


def external(rng, target, pool):
    return "published", rng.gauss(0, 2.0 / 60)


def run(lane: str, n: int = 20000, seed: int = 7) -> None:
    rng = random.Random(seed)
    pool = LAG_HOURS[lane]
    target, crons, window = {
        "quiz-s04": (13.0, [1.28, 2.78, 4.28, 6.28, 8.28, 10.28, 12.28, 14.28], 6.0),
        "quote-v6": (10.0, [1.12, 3.62, 5.22, 7.0, 7.38, 10.0, 12.0], 11.0),
        "charnock": (12.08, [9.08, 9.18, 9.62, 10.18], 1.9),
    }[lane]
    print(f"\n{lane} (target {target:.2f}h local, window {window}h, {len(crons)} cron/day)")
    print(f"  {'policy':20} {'publish rate':>13} {'median delay':>13} {'p95 delay':>10}")
    policies = {
        "current": lambda: current(rng, target, crons, window, pool),
        "single-cron-wide": lambda: one_cron_wide(rng, target, pool),
        "external-dispatch": lambda: external(rng, target, pool),
    }
    for name, fn in policies.items():
        delays = [d for r, d in (fn() for _ in range(n)) if r == "published" for d in [d]]
        rate = len(delays) / n
        med = statistics.median(delays) * 60
        p95 = statistics.quantiles(delays, n=20)[18] * 60
        print(f"  {name:20} {rate * 100:12.1f}% {med:10.0f} min {p95:8.0f} min")


if __name__ == "__main__":
    for lane in ("quiz-s04", "quote-v6", "charnock"):
        run(lane)
