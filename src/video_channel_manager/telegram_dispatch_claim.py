"""One-shot consumption of a dispatch intent on its existing protected Git ref."""

from __future__ import annotations

import os
import re
import secrets
from collections.abc import Callable
from pathlib import Path

Git = Callable[..., str]
REMOTE_CLAIM_INTENT_PREFIX = "protected-git-v1-"


def _remote_head(root: Path, branch: str, git: Git) -> str:
    ref = f"refs/heads/{branch}"
    fields = git(root, "ls-remote", "--exit-code", "origin", ref).split()
    if len(fields) != 2 or fields[1] != ref:
        raise ValueError("dispatch state remote ref is missing or ambiguous")
    return fields[0]


def consume_dispatch_claim(
    root: Path, branch: str, claim: Path, envelope_json: str, expected_head: str, git: Git
) -> str:
    """Win the protected-state update before entering any provider adapter.

    The caller must validate the exact canonical origin, ledger and committed
    envelope before entering this transaction. A lost push, stale checkout or
    interrupted witness is not authority to send, even if a claim now exists.
    The claim is immutable attempt evidence, not a second publication ledger.
    """
    root = root.resolve()
    relative = claim.relative_to(root).as_posix()
    if claim.resolve() != claim or not relative.endswith(".json"):
        raise ValueError("dispatch claim path is redirected or invalid")
    base = git(root, "rev-parse", "HEAD")
    if base != expected_head:
        raise ValueError("dispatch state changed after intent validation")
    if git(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("dispatch state checkout must be clean")
    if _remote_head(root, branch, git) != base:
        raise ValueError("dispatch state checkout is not the exact current remote state")
    outcome = claim.with_name("outcome.json")
    if (
        outcome.exists()
        or outcome.is_symlink()
        or git(root, "ls-tree", "--name-only", base, "--", outcome.relative_to(root).as_posix())
    ):
        raise ValueError("Telegram outcome already recorded; reconcile without replay")
    if claim.exists() or git(root, "ls-tree", "--name-only", base, "--", relative):
        raise ValueError("Telegram intent already claimed; reconcile existing outcome, never resend")
    claim.parent.mkdir(parents=True, exist_ok=True)
    try:
        with claim.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(envelope_json + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError as exc:
        raise ValueError("Telegram intent already claimed; reconcile existing outcome, never resend") from exc
    git(root, "add", "--", relative)
    # Distinct competing commits must not collapse into an identical no-op push.
    nonce = secrets.token_hex(16)
    git(
        root,
        "-c",
        "user.name=telegram-dispatch-state",
        "-c",
        "user.email=telegram-dispatch-state@users.noreply.github.com",
        "commit",
        "--only",
        "-m",
        f"Consume Telegram dispatch intent {nonce}",
        "--",
        relative,
    )
    committed = git(root, "rev-parse", "HEAD")
    parents = git(root, "rev-list", "--parents", "-n", "1", committed).split()
    changed = git(root, "diff-tree", "--no-commit-id", "--name-only", "-r", committed).splitlines()
    if parents != [committed, base] or changed != [relative]:
        raise ValueError("dispatch claim transaction differs from the exact intent base")
    if git(root, "show", f"{committed}:{relative}") != envelope_json:
        raise ValueError("committed dispatch claim differs from exact envelope")
    git(root, "push", "--no-force", "--no-follow-tags", "origin", f"{committed}:refs/heads/{branch}")
    if _remote_head(root, branch, git) != committed or git(root, "rev-parse", "HEAD") != committed:
        raise ValueError("remote dispatch claim was not verified; reconcile before retrying")
    return committed


def dispatch_state_paths(
    project: str, branch: str, release_id: str, publication_id: str, run_id: str, run_attempt: str
) -> tuple[Path, Path]:
    """Resolve existing non-audio ledger and evidence locations, never a new ledger."""
    if not run_id.isascii() or not run_id.isdecimal() or not run_attempt.isascii() or not run_attempt.isdecimal():
        raise ValueError("dispatch state requires numeric workflow run provenance")
    if run_attempt.startswith("0") or run_id.startswith("0"):
        raise ValueError("dispatch state requires positive workflow run provenance")
    run = f"{run_id}-{run_attempt}"
    if project == "lord-god-strength" and branch == "state/lordchrist-telegram":
        root = Path("content/telegram/lordchrist")
        if release_id in {"lordchrist-quiz-series-04-v1", "lordchrist-quiz-series-04-v2"}:
            return root / "quiz/lordchrist-quiz-series-04-ledger.json", root / "quiz-series-dispatches" / run
        waves = {"lordchrist-shorts-v1-20261106": "v1", "lordchrist-shorts-v2-20261106": "v2"}
        if release_id in waves:
            wave = waves[release_id]
            return root / f"shorts-{wave}-publication-ledger.json", root / "dispatches" / f"shorts-{wave}" / run
    if project == "svodka" and branch == "state/svodka-telegram":
        root = Path("content/telegram/svodka")
        return root / "publication-ledger.json", root / "dispatches" / run
    if project == "milovi-cake" and branch == "state/milovi-cake-telegram" and release_id == publication_id:
        root = Path("content/telegram/milovi-cake")
        if re.fullmatch(r"milovi-feed-[0-9]{8}-[0-9]{3}", publication_id):
            return root / "feed" / f"{publication_id}.json", root / "feed-dispatches" / run
    if project == "legendary-poet" and branch == "state/legendary-poet-telegram":
        if release_id == "legendary-poet-borodino-mamluks-quiz-20261209":
            root = Path("content/telegram/legendary-poet/quiz-releases") / release_id
            return root / "ledger.json", root / "dispatches" / run
    raise ValueError("dispatch has no reviewed canonical protected state lane")
