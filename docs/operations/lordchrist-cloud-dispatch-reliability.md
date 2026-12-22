# Lordchrist cloud-dispatch reliability boundaries

## Scope

This note covers the independent cloud dispatcher only. The quote writer and quiz publisher are separate executors and remain unchanged. The read-only preflight workflow evaluates the dispatcher contract but is not a publisher, does not grant publication authority, is not an independent fallback, and does not test systemd.

## Existing GitHub execution

- The repository already has GitHub-hosted scheduled workflows for the individual publishers. They are the existing scheduling path, not an independent scheduler outside GitHub Actions.
- `ops/lordchrist-cloud-dispatch/vcm-cloud-dispatch.timer` is an opt-in 10-minute systemd timer template (`Persistent=false`); the paired service runs the dispatcher with `--dispatch`. The README's installation and activation gates still apply. A template in Git is not a provisioned or running timer.
- This change adds a PR/manual **read-only** preflight. Its command uses the CLI default (absence of `--dispatch`); it deliberately has no recurring schedule.

## Schedule-delay evidence and limits

A scheduled workflow run proves that GitHub created a run for a `schedule` event. It does not, by itself, identify which cron expression caused the run or how late the event was delivered. In the pre-2026-12-20 history, the quote and Charnock run titles are generic; for those runs, `created_at` and `run_started_at` usually being close only measures queue/start latency after run creation. The workflow comments describing approximately six-hour tolerance are not independently established by those generic run records.

The GitHub API snapshot available while preparing this note also returned schedule-specific run titles with `github.event.schedule`, which allow a same-date comparison:

| Run | Event cron (UTC) | API `created_at` | Apparent delay from that day's cron |
| --- | --- | --- | --- |
| [Quote #51000709424](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51000709424) | `7 1 * * *` | 2026-12-22 07:29:58Z | 6h 22m 58s |
| [Quote #50849071457](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/50849071457) | `0 7 * * *` | 2026-12-21 16:42:26Z | 9h 42m 26s |
| [Charnock #51028829480](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/51028829480) | `7 3 * * 2,5` | 2026-12-22 10:01:30Z | 6h 54m 30s (run started 7h 03m 04s after cron) |

These records show **apparent** multi-hour schedule-to-run delays in the returned API data; they do not define an SLA or prove that every scheduled event is delayed. There is a time-provenance conflict: the API records above are dated after the trusted session date (2026-12-19). Treat them as anomalous until that discrepancy is reconciled; do not use them to promise a production delivery window. The defensible conclusion for the time-consistent generic history is that schedule runs occurred, but the exact delay is not measurable from those titles alone.

## Why the preflight is not hourly

An hourly observer would add 24 runner starts per day, share the same Actions scheduler that can delay the publisher workflows, and still could not recover a missed dispatch. It would be an observer, not a fallback. The PR/manual workflow provides on-change validation and an explicit safe diagnostic without recurring runner load; it has read-only `actions` and `contents` permissions and makes no workflow-dispatch POST.

## Independent fallback boundary

The systemd design depends on a persistent single host: `flock` and the local dispatch journal coordinate only processes on that host, and the journal is written before any dispatch POST so an ambiguous response can block blind retry. A GitHub-hosted runner is ephemeral; its local journal disappears between runs. An automatic Actions-scheduled `--dispatch` replacement would therefore not preserve the existing durable single-host retry barrier. The cache/artifact mechanisms are not an atomic cross-run lock and are not substituted here.

For the existing systemd fallback, a dedicated persistent Linux host with the documented root-owned credential, synchronized UTC, a pinned green `main` checkout, and a separately verified dry-run is required. A different serverless design would need an already-authorized durable, atomic coordination store and its own lost-response/concurrency proof. Neither is provisioned in this workspace. The current PR deliberately does not enable either path, modify protected state, or touch quote/quiz writers.
