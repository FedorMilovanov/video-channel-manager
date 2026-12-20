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
from video_channel_manager.lordchrist_charnock_reschedule import OWNER_DISPATCH_CONFIRM, OWNER_DISPATCH_IDS
payload=json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text(encoding="utf-8"))
inputs=payload.get("inputs") or {}
if (inputs.get("confirm") != OWNER_DISPATCH_CONFIRM or
        inputs.get("publication_id") != os.environ.get("PUBLICATION_ID") or
        os.environ.get("PUBLICATION_ID") not in OWNER_DISPATCH_IDS):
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
  git -C "$state_dir" add -- "$ledger_rel"
  if git -C "$state_dir" diff --cached --quiet; then
    echo "Charnock incident state has no new record: $1" >&2
    exit 3
  fi
  git -C "$state_dir" commit -m "chore(lordchrist): Charnock scheduled reissue $PUBLICATION_ID ($1)"
  local attempt
  for attempt in 1 2; do
    if git -C "$state_dir" push origin HEAD:state/lordchrist-telegram; then
      local local_sha remote_sha
      local_sha="$(git -C "$state_dir" rev-parse HEAD)"
      remote_sha="$(git ls-remote origin refs/heads/state/lordchrist-telegram | cut -f1)"
      if [[ "$local_sha" == "$remote_sha" ]]; then
        return 0
      fi
    fi
    # Re-base the exact local receipt onto the competing remote head and retry
    # once. The receipt bytes are never rewritten; a conflict aborts the retry
    # and leaves the local evidence for the always() artifact upload.
    git -C "$state_dir" fetch -q origin state/lordchrist-telegram || true
    if git -C "$state_dir" rebase FETCH_HEAD; then
      continue
    fi
    git -C "$state_dir" rebase --abort || true
    echo "Charnock receipt push conflict for $1; local ledger preserved for evidence recovery" >&2
    exit 3
  done
  echo "Charnock receipt push failed for $1; local ledger preserved for evidence recovery" >&2
  exit 3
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

stage prepare
persist "prepare"
current_main_ci
stage send
persist "provider-receipt"
sleep 10
stage verify
persist "public-readback"
