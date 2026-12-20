# Independent Linux/Cloud Trigger for `@lordchrist` (No Windows, No Third Engine)

This is an **opt-in deployment template**, not an active service in the repository. It eliminates GitHub Actions cron lag (`+6h..+9h` measured on `2026-12-20`) by firing `workflow_dispatch` on the **exact existing shared-writer `main` workflows** (`lordchrist-quote-v6-publisher.yml` and `lordchrist-charnock-scheduled-reissue.yml`).

- **No Windows** — runs on any Linux VPS/cloud VM with `systemd` 252+ and Python 3.11+.
- **No third publishing engine** — never calls Telegram or Telegraph directly; never holds `LORDCHRIST_TELEGRAM_BOT_TOKEN`.
- **No blind retry** — reads `state/lordchrist-telegram` before every dispatch, refuses `claimed`/`sent`/`unknown`/`uncertain` entries, checks active workflow runs, and writes an atomic local journal (`flock` + UUID temp file) so each `(lane, publication_id, slot_key)` is dispatched at most once.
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
   - Verify before enabling: `systemd-analyze verify vcm-cloud-dispatch.service vcm-cloud-dispatch.timer`.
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
4. **Enable & verify:**
   - `systemctl daemon-reload && systemctl enable --now vcm-cloud-dispatch.timer`
   - `systemctl list-timers vcm-cloud-dispatch.timer`
   - Note: `workflow_dispatch` on both workflows checks `github.actor == 'FedorMilovanov'`, so the fine-grained PAT must belong to the repository owner account (expected safety constraint; do not weaken workflow actor guards).
5. **Rollback:**
   - `systemctl disable --now vcm-cloud-dispatch.timer` and revoke the fine-grained PAT. Protected ledgers on `state/lordchrist-telegram` remain untouched.
