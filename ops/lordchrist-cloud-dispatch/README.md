# Independent Linux/Cloud Trigger for `@lordchrist` (No Windows, No Third Engine)

This is an **opt-in deployment template**, not an active service. It is intended to trigger the exact existing shared-writer `main` workflows (`lordchrist-quote-v6-publisher.yml` and `lordchrist-charnock-scheduled-reissue.yml`); it never sends to Telegram or Telegraph itself. **No measured GitHub schedule lag or delivery SLA is claimed here**: run-creation timestamps alone do not establish the scheduled event's due time or delivery delay.

- **No Windows** — runs on a Linux host with `systemd` 252+ and Python 3.11+.
- **No third publishing engine** — the dispatcher does not hold or use `LORDCHRIST_TELEGRAM_BOT_TOKEN`.
- **Single-host scope** — `flock` and the local journal do not coordinate separate hosts; never install multiple active copies.
- **Replay-safety activation gate** — do not enable until the exact current `main` validates journal schema and records, fsyncs the journal file and containing directory before POST, handles the real ledger/calendar, and passes lost-response tests for both lanes. The local journal is single-host suppression, not a distributed lock or delivery proof.
- **No catch-up** — `Persistent=false` prevents replaying missed windows after host downtime.
- **Quiz Series 04** — expired `2026-12-15`; always reports `series_04_expired_no_authority` and never dispatches.

## Minimal Operator Handoff

1. **Prerequisite (external owner/operator):**
   - Dedicated Linux host with synchronized UTC clock (`timedatectl status`).
   - Fine-grained GitHub PAT scoped **only** to `FedorMilovanov/video-channel-manager` with `actions: write` and `contents: read` (do **not** grant Telegram/Telegraph secrets).
   - Store PAT as root-only file `/etc/vcm-cloud-dispatch/github-dispatch` (mode `0600`).
2. **Install (read-only checkout of `main`):**
   - Create or verify the non-login account and primary group required by the unit: `getent passwd vcm-cloud-dispatch || sudo useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin vcm-cloud-dispatch`; confirm `getent group vcm-cloud-dispatch` succeeds.
   - Clone `main` into `/opt/vcm-cloud-dispatch/repo` and create `/opt/vcm-cloud-dispatch/venv` with `requirements/telegram-publisher.txt`. Keep the checkout and venv root-owned and read/execute-only for the service account; the unit's `StateDirectory` supplies its writable state directory.
   - Copy `vcm-cloud-dispatch.service` and `vcm-cloud-dispatch.timer` to `/etc/systemd/system/`.
   - Validate the installed unit files only: `systemd-analyze verify vcm-cloud-dispatch.service vcm-cloud-dispatch.timer` (this does not authorize activation).
3. **Dry-run verification (read-only GitHub GETs; no workflow-dispatch POST):**
   - The CLI requires `GH_TOKEN` even in dry-run mode. Read it from the root-only credential file without putting the token in shell history or command arguments:
     ```sh
     sudo sh -ec '
       cd /opt/vcm-cloud-dispatch/repo
       GH_TOKEN="$(cat /etc/vcm-cloud-dispatch/github-dispatch)"
       test -n "$GH_TOKEN"
       export GH_TOKEN PYTHONPATH=src:.
       exec /opt/vcm-cloud-dispatch/venv/bin/python -B -m scripts.lordchrist_cloud_dispatch --state-dir /tmp/vcm-dry
     '
     ```
   - Do not add `--dispatch` for this check. Expected JSON lists `quote-batch`, `charnock-v4`, and `quiz` with `"dispatched": false`.
4. **Pre-activation gate — keep the timer disabled until every check passes:**
   - Verify the exact deployed `main` SHA validates journal schema and every dispatch record; fsyncs the journal file and containing directory before POST; recognizes untouched quote-batch `pending/impossible` entries; and selects by the reviewed calendar's exact date/slot and daily cap.
   - Run the lost-response regression for both quote-batch and Charnock: simulate an accepted POST whose response is lost, then verify a subsequent local tick blocks pending reconciliation and does not issue another POST.
   - Require green CI for that exact `main` SHA and a read-only dry run. A successful dry run is not activation approval.
   - This README intentionally provides **no timer-enable command** until these conditions are independently verified. Do not weaken either workflow's `github.actor == 'FedorMilovanov'` guard; any future owner-authorized deployment must use the owner account.
5. **Rollback (if an operator already enabled it):**
   - `systemctl disable --now vcm-cloud-dispatch.timer` and revoke the fine-grained PAT. Protected ledgers on `state/lordchrist-telegram` remain untouched.
