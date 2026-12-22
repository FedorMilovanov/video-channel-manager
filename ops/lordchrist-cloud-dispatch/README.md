# Independent Linux/Cloud Trigger for `@lordchrist` (No Windows, No Third Engine)

This is an **opt-in deployment template**, not an active service. It is intended to trigger the exact existing shared-writer `main` workflows (`lordchrist-quote-v6-publisher.yml` and `lordchrist-charnock-scheduled-reissue.yml`); it never sends to Telegram or Telegraph itself. **No measured GitHub schedule lag or delivery SLA is claimed here**: run-creation timestamps alone do not establish the scheduled event's due time or delivery delay.

**Reliability boundary:** The Linux timer is an independent clock only. The dispatch request, GitHub-hosted runner, concurrency group, and downstream writer remain in GitHub Actions; a GitHub API, Actions queue, or runner failure can still prevent execution. This is not an independent execution provider or a delivery guarantee. Adding another workflow or cron in the same GitHub repository does not change that boundary.

- **No Windows** — runs on a Linux host with `systemd` 252+ and Python 3.11+.
- **No third publishing engine** — the dispatcher does not hold or use `LORDCHRIST_TELEGRAM_BOT_TOKEN`.
- **Single-host scope** — `flock` and the local journal do not coordinate separate hosts; never install multiple active copies.
- **Replay-safety activation gate** — do not enable until the exact current `main` validates journal schema and records, fsyncs the journal file and containing directory before POST, handles the real ledger/calendar, and passes lost-response tests for both lanes. The local journal is single-host suppression, not a distributed lock or delivery proof.
- **No catch-up** — `Persistent=false` prevents replaying missed windows after host downtime.
- **Quiz** — Series 04 is expired and never dispatched. With no future-series activation the lane is inert. The future selector targets the existing shared writer, but rejects the current execution HOLD before recording any dispatch. Future-series outcome reconciliation is implemented in the proposed shared-writer path, but is not deployed or independently accepted. Exact authorization, independent review and both execution boundaries remain required; this trigger is not editorial approval or provider authority.

## Minimal Operator Handoff

1. **Prerequisite (external owner/operator):**
   - Dedicated Linux host with synchronized UTC clock (`timedatectl status`).
   - Fine-grained GitHub PAT scoped **only** to `FedorMilovanov/video-channel-manager` with `actions: write` and `contents: read` (do **not** grant Telegram/Telegraph secrets).
   - Store PAT as root-only file `/etc/vcm-cloud-dispatch/github-dispatch` (mode `0600`).
2. **Install (read-only checkout of `main`):**
   - Create or verify the non-login account and primary group required by the unit: `getent passwd vcm-cloud-dispatch || sudo useradd --system --user-group --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin vcm-cloud-dispatch`; confirm `getent group vcm-cloud-dispatch` succeeds.
   - Check out the exact 40-hex `main` commit whose post-merge CI is green into `/opt/vcm-cloud-dispatch/repo`; do not use a PR or a floating branch checkout. Create `/opt/vcm-cloud-dispatch/venv` with `requirements/telegram-publisher.txt`. Keep the checkout and venv root-owned and read/execute-only for the service account; the unit's `StateDirectory` supplies its writable state directory.
   - After any `main` advance, disable the timer using step 7; update the checkout to the exact new green `main` SHA and repeat the dry run before reactivation.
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
4. **One-shot timer-triggered acceptance (still dry-run; not deployment):**
   - **Current acceptance status: NOT PERFORMED.** No SSH host/alias or access is recorded, and this audit has no authorized Linux host to run it on. Do not ask the repository owner to search for a host, infer a target, or try an unverified connection. Keep this acceptance blocked and the recurring timer disabled unless an already provisioned, owner-authorized host is made available through a separate scope.
   - This creates one unique transient system timer (`Persistent=false`) and one transient service. It does not enable or start the recurring `vcm-cloud-dispatch.timer`; `--dispatch` is deliberately absent. The CLI may create/open `cloud-dispatch.lock` to serialize the check, but the operational JSON journal must remain byte-identical.
   - The SHA below is a fail-closed pin from the last reviewed baseline, not permission to use stale code. Immediately before execution, re-resolve `main` and verify post-merge CI for that exact SHA. If the ref advanced or the commit/check timestamps cannot be reconciled with the synchronized host clock, stop; update the pin only after contemporaneous verification.
     ```sh
     set -euo pipefail
     repo=/opt/vcm-cloud-dispatch/repo
     expected_main=a5cf510cc3fc5b75bec31724bbc189a4563a250f
     venv=/opt/vcm-cloud-dispatch/venv
     journal=/var/lib/vcm-cloud-dispatch/cloud-dispatch-journal.json

     test "$(git -C "$repo" rev-parse HEAD)" = "$expected_main"
     test -z "$(git -C "$repo" status --porcelain)"
     test "$(timedatectl show -p NTPSynchronized --value)" = yes
     getent passwd vcm-cloud-dispatch >/dev/null
     getent group vcm-cloud-dispatch >/dev/null
     sudo test -r /etc/vcm-cloud-dispatch/github-dispatch
     test -x "$venv/bin/python"

     if systemctl --system --quiet is-active vcm-cloud-dispatch.timer; then
       echo "Refusing acceptance: recurring timer is active" >&2
       exit 1
     fi
     if systemctl --system --quiet is-active vcm-cloud-dispatch.service; then
       echo "Refusing acceptance: persistent service is active" >&2
       exit 1
     fi
     timer_state="$(systemctl --system is-enabled vcm-cloud-dispatch.timer 2>/dev/null || true)"
     case "$timer_state" in
       disabled|masked|masked-runtime|not-found|'') ;;
       *) echo "Refusing acceptance: recurring timer state is $timer_state" >&2; exit 1 ;;
     esac

     journal_hash() {
       if sudo test -r "$journal"; then
         sudo sha256sum "$journal" | awk '{print $1}'
       else
         printf 'ABSENT'
       fi
     }
     journal_review() {
       sudo "$venv/bin/python" - "$journal" <<'PY'
     import json
     import sys
     from pathlib import Path

     def unique_object(pairs):
         result = {}
         for key, value in pairs:
             if key in result:
                 raise ValueError(f"duplicate journal key: {key}")
             result[key] = value
         return result

     path = Path(sys.argv[1])
     if not path.exists():
         print("operational_journal=ABSENT")
         raise SystemExit(0)
     data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
     records = data.get("dispatches") if isinstance(data, dict) else None
     if (
         not isinstance(data, dict)
         or type(data.get("schema_version")) is not int
         or data["schema_version"] != 1
         or not isinstance(records, dict)
         or any(not isinstance(record, dict) for record in records.values())
     ):
         raise SystemExit("operational journal has an unsupported schema or record shape")
     print(f"operational_journal_schema={data['schema_version']} records={len(records)}")
     for key, record in sorted(records.items()):
         print(json.dumps({"journal_key": key, "record": record}, ensure_ascii=False, sort_keys=True))
     PY
     }

     printf 'host_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
     printf 'main_sha=%s\n' "$(git -C "$repo" rev-parse HEAD)"
     before="$(journal_hash)"
     printf 'journal_sha256_before=%s\n' "$before"
     journal_review

     unit="vcm-cloud-dispatch-dry-run-$(date -u +%Y%m%dT%H%M%SZ)-$$"
     set +e
     sudo systemd-run --system \
       --unit="$unit" \
       --on-active=2s --timer-property=Persistent=false \
       --wait --collect --pipe \
       --property=Type=oneshot \
       --property=After=network-online.target \
       --property=Wants=network-online.target \
       --property=User=vcm-cloud-dispatch \
       --property=Group=vcm-cloud-dispatch \
       --property=WorkingDirectory=/opt/vcm-cloud-dispatch/repo \
       --property=Environment=PYTHONPATH=src:. \
       --property=LoadCredential=github-dispatch:/etc/vcm-cloud-dispatch/github-dispatch \
       --property=StateDirectory=vcm-cloud-dispatch \
       --property=StateDirectoryMode=0700 \
       --property=TimeoutStartSec=90 \
       --property=NoNewPrivileges=true \
       --property=PrivateTmp=true \
       --property=PrivateDevices=true \
       --property=ProtectSystem=strict \
       --property=ProtectHome=true \
       --property=ProtectKernelTunables=true \
       --property=ProtectKernelModules=true \
       --property=ProtectControlGroups=true \
       --property=RestrictSUIDSGID=true \
       --property=CapabilityBoundingSet= \
       --property=LimitCORE=0 \
       /bin/sh -ec 'GH_TOKEN="$(cat "${CREDENTIALS_DIRECTORY}/github-dispatch")"; test -n "$GH_TOKEN"; export GH_TOKEN; exec /opt/vcm-cloud-dispatch/venv/bin/python -B -m scripts.lordchrist_cloud_dispatch --state-dir /var/lib/vcm-cloud-dispatch'
     run_rc=$?
     set -e

     after="$(journal_hash)"
     printf 'journal_sha256_after=%s\n' "$after"
     journal_review
     if [ "$before" != "$after" ]; then
       echo "Operational journal changed; stop and investigate" >&2
       exit 90
     fi
     printf 'transient_timer_exit=%s\n' "$run_rc"
     exit "$run_rc"
     ```
   - Review the complete JSON output (`mode=dry-run`, every lane `dispatched=false`) and the printed journal records/hashes. A blocked lane or nonzero CLI exit is a fail-closed result, not permission to retry or activate anything. Preserve the output for independent review.
5. **Pre-activation gate — keep the timer disabled until every check passes:**
   - Verify the exact deployed `main` SHA validates journal schema and every dispatch record; fsyncs the journal file and containing directory before POST; recognizes untouched quote-batch `pending/impossible` entries; and selects by the reviewed calendar's exact date/slot and daily cap.
   - Partial-midday boundary calendars remain non-authorizing: first-day `midday + evening` needs the exact adjacent calendar and verified morning receipt; final-day `morning + midday` needs the exact adjacent calendar and evening plan. Until that proof gate is implemented in both the writer and dispatcher, keep these calendars staged and expect a blocked result.
   - Require green CI for that exact `main` SHA and confirm the lost-response regressions cover both quote-batch and Charnock, including a failed directory fsync with zero POSTs.
   - Run the tokenized read-only dry run from step 3 and confirm it makes no workflow-dispatch POST. A successful dry run is not activation approval.
   - Confirm one owner-account PAT and one persistent Linux host only. The timer can trigger both `quote-batch` and `charnock-v4`; it does not publish quiz posts or establish delivery.
6. **Activation — only after step 5:**
   - Use infrastructure already authorized by the owner; do not create paid infrastructure without approval. Previously granted publication authorization does not need to be requested again.
   - Do not weaken either workflow's `github.actor == 'FedorMilovanov'` guard; the PAT must belong to the repository owner.
   - Enable and inspect the timer:
     ```sh
     sudo systemctl daemon-reload
     sudo systemctl enable --now vcm-cloud-dispatch.timer
     sudo systemctl list-timers --all vcm-cloud-dispatch.timer
     sudo systemctl status vcm-cloud-dispatch.timer --no-pager
     ```
   - A running timer or accepted workflow-dispatch request is not a publication receipt. Verify each workflow outcome against its exact protected receipt and required public readback. If an outcome is ambiguous, disable the timer while reconciling; do not clear the journal or replay.
7. **Rollback (if an operator already enabled it):**
   - `sudo systemctl disable --now vcm-cloud-dispatch.timer` and revoke the fine-grained PAT. Protected ledgers on `state/lordchrist-telegram` remain untouched.
