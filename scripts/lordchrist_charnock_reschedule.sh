#!/usr/bin/env bash
# Scheduled or owner-dispatched SAME-DAY recovery. Never re-create Telegraph.
set -euo pipefail
state_dir=".state/lordchrist"
ledger_rel="content/telegram/lordchrist/telegraph-v1/publication-ledger.json"

current_main_ci() {
  [[ "$GITHUB_RUN_ATTEMPT" == "1" ]] || exit 3
  [[ "$GITHUB_REF" == "refs/heads/main" ]] || exit 3
  if [[ "$GITHUB_EVENT_NAME" == "workflow_dispatch" ]]; then
    [[ "$GITHUB_ACTOR" == "FedorMilovanov" ]] || exit 3
    python - <<'PY'
import json
import os
from pathlib import Path
from video_channel_manager.lordchrist_charnock_reschedule import owner_dispatch_contract
version=int(os.environ.get("RECOVERY_CALENDAR_VERSION", "3"))
dispatch_ids, dispatch_confirm=owner_dispatch_contract(version)
payload=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
inputs=payload.get("inputs") or {}
if (inputs.get("confirm") != dispatch_confirm or
        inputs.get("publication_id") != os.environ.get("PUBLICATION_ID") or
        os.environ.get("PUBLICATION_ID") not in dispatch_ids):
    raise SystemExit("Owner-dispatched recovery identity mismatch")
PY
  elif [[ "$GITHUB_EVENT_NAME" != "schedule" ]]; then
    exit 3
  fi
  [[ "$(gh api "repos/$GITHUB_REPOSITORY/commits/main" --jq .sha)" == "$GITHUB_SHA" ]] || exit 3
  python -m video_channel_manager.telegram_github_quality_gate --workflow ci.yml --sha "$GITHUB_SHA"
}

stage() {
  python -m video_channel_manager.lordchrist_charnock_reschedule "$1" \
    --publication-id "$PUBLICATION_ID" \
    --ledger "$LEDGER_PATH" \
    --run-id "$GITHUB_RUN_ID" \
    --run-attempt "$GITHUB_RUN_ATTEMPT" \
    --github-sha "$GITHUB_SHA" \
    --receipt-sha256 "${EXPECTED_RECEIPT_SHA256:-}"
}

persist() {
  local stage_label="$1"
  local receipt_dir=".runtime/charnock-receipts"
  mkdir -p "$receipt_dir"
  git -C "$state_dir" add -- "$ledger_rel"
  if git -C "$state_dir" diff --cached --quiet; then
    echo "Charnock incident state has no new record: $stage_label" >&2
    exit 3
  fi
  git -C "$state_dir" commit -m "chore(lordchrist): Charnock scheduled reissue $PUBLICATION_ID ($stage_label)"
  if ! git -C "$state_dir" push origin HEAD:state/lordchrist-telegram; then
    cp "$LEDGER_PATH" "$receipt_dir/${PUBLICATION_ID}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}-${stage_label}-ledger.json" || true
    echo "Charnock state push failed during $stage_label; local ledger preserved in $receipt_dir" >&2
    exit 3
  fi
  local local_sha remote_sha
  local_sha="$(git -C "$state_dir" rev-parse HEAD)"
  remote_sha="$(git ls-remote origin refs/heads/state/lordchrist-telegram | cut -f1)"
  if [[ "$local_sha" != "$remote_sha" ]]; then
    cp "$LEDGER_PATH" "$receipt_dir/${PUBLICATION_ID}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}-${stage_label}-ledger.json" || true
    exit 3
  fi
}

current_main_ci
git fetch origin +refs/heads/state/lordchrist-telegram:refs/remotes/origin/state/lordchrist-telegram
git worktree add "$state_dir" origin/state/lordchrist-telegram
test -f "$LEDGER_PATH"
git -C "$state_dir" config user.name "lordchrist-charnock-schedule[bot]"
git -C "$state_dir" config user.email "lordchrist-charnock-schedule@users.noreply.github.com"

if [[ "${RECOVERY_MODE:-send}" == "reconcile" ]]; then
  [[ "${EXPECTED_RECEIPT_SHA256:-}" =~ ^[a-f0-9]{64}$ ]] || exit 3
  [[ "$(git -C "$state_dir" rev-parse HEAD)" == "$(git ls-remote origin refs/heads/state/lordchrist-telegram | cut -f1)" ]] || exit 3
  stage reconcile
  persist "reconciled-public-readback"
  exit 0
fi
[[ "${RECOVERY_MODE:-send}" == "send" && "${RECOVERY_READBACK_ONLY:-false}" != "true" ]] || exit 3

# Only new sends need the cross-lane effect barrier. Receipt-only recovery above
# must remain possible even while a quote batch has an unresolved effect.
if [[ "$(git -C "$state_dir" rev-parse --is-shallow-repository)" == "true" ]]; then
  git -C "$state_dir" fetch --unshallow origin \
    +refs/heads/state/lordchrist-telegram:refs/remotes/origin/state/lordchrist-telegram
fi
# The Python prepare/send stages check the barrier themselves; direct stage
# invocation cannot bypass it, and receipt-only reconciliation remains open.
stage prepare
persist "prepare"
if ! current_main_ci; then
  pre_send_local="$(git -C "$state_dir" rev-parse HEAD)"
  pre_send_remote="$(git ls-remote origin refs/heads/state/lordchrist-telegram | cut -f1)"
  if [[ -n "$pre_send_remote" && "$pre_send_local" == "$pre_send_remote" ]]; then
    stage abort-prepare
    persist "abort-prepare"
  fi
  exit 3
fi
receipt_dir=".runtime/charnock-receipts"
mkdir -p "$receipt_dir"
receipt_file="$receipt_dir/${PUBLICATION_ID}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}.json"
if ! stage send | tee "$receipt_file"; then
  cp "$LEDGER_PATH" "$receipt_dir/${PUBLICATION_ID}-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}-post-send-ledger.json" || true
  exit 3
fi
persist "provider-receipt"
sleep 10
stage verify
persist "public-readback"
