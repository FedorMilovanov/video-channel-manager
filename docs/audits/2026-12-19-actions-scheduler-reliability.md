# GitHub Actions schedule reliability: observed limits and safe response

**Snapshot date:** 2026-12-19 (UTC)
**Repository:** `FedorMilovanov/video-channel-manager`
**Read-only baseline:** `origin/main` at `a25819b6aa9e195129048c31efc2c526cacbbcc9`
**Scope:** scheduled GitHub Actions for the existing LordChrist Charnock and quote-v6 writers. No provider writes, workflow dispatches, timer activation, or inspection of repository secret values/provider credentials was performed.

## Finding

GitHub Actions is not a punctual or guaranteed-delivery clock. Several cron entries in one workflow can increase the number of opportunities to get a run inside a reviewed window, and an owner-only `workflow_dispatch` can provide a manual fallback. They all still depend on GitHub's schedule/event service, repository workflow availability, Actions queue, and hosted-runner capacity. They are not an independent backup provider.

## Platform limits checked against GitHub's documentation

- GitHub says scheduled events can be delayed during high Actions load, including at the start of an hour, and sufficiently high load can cause queued scheduled jobs to be dropped. The documentation recommends avoiding the top of the hour; it does not promise a delivery SLA. [Scheduled events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- Scheduled workflows run only from the default branch. This repository is public and its default branch is `main`; GitHub also documents automatic disabling of scheduled workflows in a public repository after 60 days without repository activity. [Scheduled events](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- `workflow_dispatch` requires the workflow file to exist on the default branch. A manual fallback in the same repository therefore remains dependent on the same GitHub Actions control plane and available runners. [Manual workflow dispatch](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch)
- A concurrency group serializes its writer but does not create deadline guarantees. With `queue: max`, GitHub permits up to 100 pending runs in a group; further runs are canceled. Runs are processed according to when they began waiting, and their ordering is not guaranteed by dispatch time. [Concurrency](https://docs.github.com/en/actions/concepts/workflows-and-actions/concurrency)

These constraints rule out treating extra same-GitHub cron triggers as independent redundancy. They also explain why a safe mutex can protect state while still allowing a due run to wait beyond its useful window.

## Repository configuration observed on the snapshot

- `.github/workflows/lordchrist-charnock-scheduled-reissue.yml` has seven Tue/Fri writer-attempt crons plus a daily receipt-readback cron. It retains one shared `lordchrist-telegram-publisher` concurrency group with `cancel-in-progress: false` and `queue: max`, exact date/window checks, and an owner-only same-day manual fallback.
- `.github/workflows/lordchrist-quote-v6-publisher.yml` has ten schedule expressions. Its guarded writer uses the same `lordchrist-telegram-publisher` concurrency group with `cancel-in-progress: false` and `queue: max`; its manual actions remain in the same workflow.
- Both workflows put `github.event_name` and the actual `github.event.schedule` cron expression in `run-name`. This is useful for classifying a run after it exists, but the cron string identifies a rule, not the nominal timestamp of the occurrence that created that run.

The existing exact identity, time-window, protected-ledger, and no-replay gates must remain. Widening a window or replaying an uncertain attempt to compensate for scheduler delay would trade availability for duplicate/late provider effects and is not a safe scheduler fix.

## Evidence and measurement caveat

The historical aggregate at [`scheduler-lag-2026-summary.json`](2026-12-19-omega-ii/scheduler-lag-2026-summary.json), captured at `2026-12-19T21:37:10Z`, reports 713 schedule runs, 250 cron-matched runs, p50 380.43 minutes, p90 910.15 minutes, and 206/250 (82.4%) above 115 minutes; its Charnock subset reports 53/53 above 115 minutes. Those figures are retained as a directional warning, not an exact service-level measurement.

Reason: the aggregate has no per-run rows or reproducible calculation, and GitHub's scheduled-event documentation does not provide a nominal scheduled-occurrence timestamp. `created_at` or workflow-level `run_started_at` cannot alone establish exact schedule delivery lag. The separate queue component is observable from workflow-job timestamps: [run `48923910607`](https://github.com/FedorMilovanov/video-channel-manager/actions/runs/48923910607) was created and marked started at `03:14:16Z`, while its job began at `04:58:27Z`—a 6,251-second wait before a 13-second job. That is measured queue wait, not cron-to-run delay. The aggregate now records this distinction and the limitation explicitly.

## Safe improvement completed in this change

Added `tests/test_github_schedule_observability.py` to preserve the existing run-name contract: both scheduled writers must keep the event name and cron expression visible in Actions history. This improves diagnosis without creating a second writer, changing release gates, or claiming that telemetry can detect a schedule event that GitHub never creates.

No additional workflow was added: another workflow in the same GitHub Actions service would not solve the independent-scheduler problem.

## Independent fallback boundary and acceptance status

A timer on an external Linux host could provide an independent *clock* and submit a `workflow_dispatch` request, but the run and provider effect would still depend on GitHub Actions. That is not an independent execution provider. A genuinely independent executor would require a separately reviewed runtime, state/writer coordination, credentials, and no-replay design; none is deployed or verified here.

No external host/timer or independent execution provider is recorded as deployed or accepted. The one-shot timer-triggered dry-run acceptance remains **not performed**. No recurring timer was enabled, no workflow-dispatch POST was sent, and no Telegram/Telegraph publication was attempted. This report does not request the user to search for a host or SSH target.
