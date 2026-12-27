"""Quote-batch effect barrier for Charnock new sends, not receipt recovery.

The caller must hold the channel writer lock. This read-only check cannot prove
content admission or authorize either track. A missing batch is acceptable only
when complete protected Git history proves that no batch state ever existed.
"""

from __future__ import annotations

import argparse
import json
import stat
from pathlib import Path

from video_channel_manager.lordchrist_cross_track_effect_guard import (
    QUOTE_BATCH_V11_DISPATCH_SUBDIR,
    QUOTE_BATCH_V11_LEDGER_FILENAME,
    QUOTE_BATCH_V12_DISPATCH_SUBDIR,
    QUOTE_BATCH_V13_DISPATCH_SUBDIR,
    QUOTE_BATCH_V12_LEDGER_FILENAME,
    QUOTE_BATCH_V13_LEDGER_FILENAME,
    unresolved_provider_effect_ids,
)
from video_channel_manager.lordchrist_quote_batch import QuoteBatchLedger
from video_channel_manager.telegram_evidence import unique_json_object
from video_channel_manager.telegram_multichannel_cli import _require_state_origin, _state_git

_LEDGER = Path("content/telegram/lordchrist/quote-batch-publication-ledger.json")
_EVIDENCE = Path("content/telegram/lordchrist/dispatches/quote-batch")
_V8_LEDGER = Path("content/telegram/lordchrist/quote-batch-v8-publication-ledger.json")
_V8_EVIDENCE = Path("content/telegram/lordchrist/dispatches/quote-batch-v8")
_V9_LEDGER = Path("content/telegram/lordchrist/quote-batch-v9-publication-ledger.json")
_V9_EVIDENCE = Path("content/telegram/lordchrist/dispatches/quote-batch-v9")
_V10_LEDGER = Path("content/telegram/lordchrist/quote-batch-v10-publication-ledger.json")
_V10_EVIDENCE = Path("content/telegram/lordchrist/dispatches/quote-batch-v10")
_V11_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V11_LEDGER_FILENAME
_V11_EVIDENCE = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V11_DISPATCH_SUBDIR
_V12_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V12_LEDGER_FILENAME
_V12_EVIDENCE = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V12_DISPATCH_SUBDIR
_V13_LEDGER = Path("content/telegram/lordchrist") / QUOTE_BATCH_V13_LEDGER_FILENAME
_V13_EVIDENCE = Path("content/telegram/lordchrist/dispatches") / QUOTE_BATCH_V13_DISPATCH_SUBDIR
_REF = "refs/heads/state/lordchrist-telegram"


def require_clear_quote_batch_for_charnock(state_root: Path) -> None:
    """Fail closed on unresolved, missing-historical, redirected or stale batch state."""
    root = state_root.absolute()
    if root.resolve() != root or Path(_state_git(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Charnock quote guard requires the canonical protected checkout")
    _require_state_origin(root)
    if _state_git(root, "rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("Charnock quote guard requires complete protected history")
    if _state_git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("Charnock quote guard requires clean protected state")
    head = _state_git(root, "rev-parse", "HEAD")
    if _state_git(root, "ls-remote", "--exit-code", "origin", _REF).split() != [head, _REF]:
        raise ValueError("Charnock quote guard requires exact current remote state")
    for rel_ledger, rel_evidence in (
        (_LEDGER, _EVIDENCE),
        (_V8_LEDGER, _V8_EVIDENCE),
        (_V9_LEDGER, _V9_EVIDENCE),
        (_V10_LEDGER, _V10_EVIDENCE),
        (_V11_LEDGER, _V11_EVIDENCE),
        (_V12_LEDGER, _V12_EVIDENCE),
        (_V13_LEDGER, _V13_EVIDENCE),
    ):
        ledger_path = root / rel_ledger
        evidence_path = root / rel_evidence
        if ledger_path.resolve() != ledger_path or evidence_path.resolve() != evidence_path:
            raise ValueError("Charnock quote batch state is redirected")
        try:
            info = ledger_path.lstat()
        except FileNotFoundError:
            # No inference from a missing file if it or any dispatch existed before.
            if _state_git(root, "log", "--format=%H", head, "--", rel_ledger.as_posix(), rel_evidence.as_posix()):
                raise ValueError("quote batch state existed in history; reconcile its absence") from None
        except OSError as exc:
            raise ValueError("cannot inspect quote batch state") from exc
        else:
            if not stat.S_ISREG(info.st_mode):
                raise ValueError("quote batch ledger is not a regular file")
            if _state_git(root, "ls-files", "-v", "--", rel_ledger.as_posix()) != f"H {rel_ledger.as_posix()}":
                raise ValueError("quote batch ledger must be tracked at exact protected state")
            try:
                raw = ledger_path.read_bytes()
                ledger = QuoteBatchLedger.model_validate(json.loads(raw, object_pairs_hook=unique_json_object))
            except (OSError, ValueError) as exc:
                raise ValueError("invalid protected quote batch ledger") from exc
            if rel_ledger == _V9_LEDGER and ledger.release_id != "lordchrist-quote-v9-christmas-2026":
                raise ValueError("invalid protected quote batch v9 release identity")
            if rel_ledger == _V10_LEDGER and ledger.release_id != "lordchrist-quote-v10-christmas-2026":
                raise ValueError("invalid protected quote batch v10 release identity")
            if rel_ledger == _V11_LEDGER and ledger.release_id != "lordchrist-quote-v11-christmas-2026":
                raise ValueError("invalid protected quote batch v11 release identity")
            if rel_ledger == _V12_LEDGER and ledger.release_id != "lordchrist-quote-v12-christmas-2027":
                raise ValueError("invalid protected quote batch v12 release identity")
            if rel_ledger == _V13_LEDGER and ledger.release_id != "lordchrist-quote-v13-christmas-2027":
                raise ValueError("invalid protected quote batch v13 release identity")
            blocked = unresolved_provider_effect_ids(ledger.entries.values())
            if blocked:
                raise ValueError("unresolved quote batch effect blocks Charnock: " + ",".join(blocked))
    if _state_git(root, "ls-remote", "--exit-code", "origin", _REF).split() != [head, _REF]:
        raise ValueError("protected state advanced while checking quote batch")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check quote batch state before a new Charnock send")
    parser.add_argument("--state-root", type=Path, required=True)
    args = parser.parse_args()
    require_clear_quote_batch_for_charnock(args.state_root)


if __name__ == "__main__":
    main()
