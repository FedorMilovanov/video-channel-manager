"""Provider-inert atomic state-ref transactions for local and hosted writers.

A successful transaction changes several files in one non-force Git ref update.
It is not a provider lock until every writer uses the same claim protocol.
Never retry an uncertain update as a new provider operation.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4
from collections.abc import Mapping


# Stable service identity for state transactions, not evidence of operator
# approval. The operation's authenticated caller and runtime SHA are recorded
# separately in the writer claim.
STATE_COMMIT_NAME = "VCM Telegram state[bot]"
STATE_COMMIT_EMAIL = "vcm-telegram-state@users.noreply.github.com"


class StateRefError(RuntimeError):
    """State is unavailable or invalid; never infer a missing claim."""


class StateRefConflict(StateRefError):
    """The snapshot is stale before any push was attempted."""


class StateRefUncertain(StateRefError):
    """A push or its readback was not proven; reconcile candidate first."""

    def __init__(self, candidate: str) -> None:
        super().__init__(f"State update not proven; reconcile commit {candidate}")
        self.candidate = candidate


@dataclass(frozen=True)
class StateSnapshot:
    ref: str
    tip: str


def _state_path(path: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", path):
        raise ValueError("Invalid state path")
    if any(part.casefold() in {"", ".", "..", ".git"} for part in path.split("/")):
        raise ValueError("Invalid state path segment")
    return path


def _oid(value: bytes) -> str:
    result = value.decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}", result):
        raise StateRefError("Expected one SHA-1 object ID")
    return result


class GitStateRef:
    """Use the existing state ref; never modify the caller's checkout/index."""

    def __init__(self, repo: Path, branch: str, *, workflow_auth: bool = False) -> None:
        if not branch.startswith("state/") or branch == "state/":
            raise ValueError("Only existing state branches are supported")
        _state_path(branch)
        self.repo = repo.resolve()
        self.workflow_auth = workflow_auth
        self.ref = f"refs/heads/{branch}"
        self._git("check-ref-format", self.ref)

    def _git(
        self,
        *args: str,
        data: bytes | None = None,
        env: dict[str, str] | None = None,
    ) -> bytes:
        # Actions checkouts may deliberately omit persistent credentials.
        # The scoped gh helper reads GH_TOKEN from the job environment; no
        # credential is put into a command argument or repository config.
        options: list[str] = []
        if self.workflow_auth:
            options = [
                "-c",
                "credential.helper=",
                "-c",
                "credential.https://github.com.helper=!gh auth git-credential",
            ]
            env = dict(os.environ if env is None else env)
            env["GIT_TERMINAL_PROMPT"] = "0"
        try:
            result = subprocess.run(
                ["git", *options, "-C", str(self.repo), *args],
                input=data,
                capture_output=True,
                check=True,
                timeout=60,
                env=env,
            )
        except (OSError, subprocess.SubprocessError):
            # Git stderr may contain authenticated remote URLs. Do not expose it.
            raise StateRefError(f"Git state operation failed: {args[0]}") from None
        return result.stdout

    def _remote_tip(self) -> str:
        fields = self._git("ls-remote", "--exit-code", "--refs", "origin", self.ref).split()
        if len(fields) != 2 or fields[1] != self.ref.encode("ascii"):
            raise StateRefError("Expected one exact remote state ref")
        return _oid(fields[0])

    def snapshot(self) -> StateSnapshot:
        tip = self._remote_tip()
        self._git("fetch", "--no-tags", "--no-write-fetch-head", "origin", self.ref)
        self._git("cat-file", "-e", f"{tip}^{{commit}}")
        return StateSnapshot(self.ref, tip)

    def _check_snapshot(self, snapshot: StateSnapshot) -> None:
        if snapshot.ref != self.ref or not re.fullmatch(r"[0-9a-f]{40}", snapshot.tip):
            raise ValueError("Snapshot does not bind this state ref")

    def read_file(self, snapshot: StateSnapshot, path: str) -> bytes | None:
        self._check_snapshot(snapshot)
        path = _state_path(path)
        entry = self._git("ls-tree", "-z", snapshot.tip, "--", path)
        if not entry:
            return None
        if not entry.endswith(b"\0") or entry.count(b"\0") != 1:
            raise StateRefError("Ambiguous state file")
        metadata, name = entry[:-1].split(b"\t", 1)
        mode, kind, blob = metadata.split()
        if name != path.encode("ascii") or mode not in {b"100644", b"100755"} or kind != b"blob":
            raise StateRefError("State path is not a regular file")
        return self._git("cat-file", "blob", _oid(blob))

    def compare_and_swap(self, snapshot: StateSnapshot, files: Mapping[str, bytes]) -> StateSnapshot:
        """Commit exact bytes on the captured parent, then prove remote readback.

        A competing update rejects the non-force push. If a push was attempted
        but its result is uncertain, expose the candidate for reconciliation.
        There is deliberately no rebase, retry, force push, or provider call.
        """
        self._check_snapshot(snapshot)
        if not files:
            raise ValueError("State transaction cannot be empty")
        for path, data in files.items():
            _state_path(path)
            if not isinstance(data, bytes):
                raise TypeError("State values must be exact bytes")
        for path in files:
            parts = path.split("/")
            for depth in range(1, len(parts)):
                ancestor = "/".join(parts[:depth])
                if ancestor in files:
                    raise ValueError("State transaction contains conflicting file paths")
                entry = self._git("ls-tree", "-z", snapshot.tip, "--", ancestor)
                if entry and not entry.startswith(b"040000 tree "):
                    raise StateRefError("State path has a non-directory ancestor")
        if self._remote_tip() != snapshot.tip:
            raise StateRefConflict("State snapshot changed before push")

        with tempfile.TemporaryDirectory(prefix="vcm-state-index-") as directory:
            env = dict(os.environ)
            env["GIT_INDEX_FILE"] = str(Path(directory) / "index")
            self._git("read-tree", snapshot.tip, env=env)
            for path, data in sorted(files.items()):
                # Refuse replacing directories, symlinks, or gitlinks.
                self.read_file(snapshot, path)
                blob = _oid(self._git("hash-object", "-w", "--stdin", data=data))
                self._git("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}", env=env)
            tree = _oid(self._git("write-tree", env=env))
        if tree == _oid(self._git("rev-parse", f"{snapshot.tip}^{{tree}}")):
            raise ValueError("State transaction has no changes")
        # Set an explicit service identity only for commit-tree. Never depend
        # on or change the operator's Git configuration, and do not conflate
        # this metadata with the authenticated push or operation authority.
        commit_env = dict(os.environ)
        commit_env.update(
            GIT_AUTHOR_NAME=STATE_COMMIT_NAME,
            GIT_AUTHOR_EMAIL=STATE_COMMIT_EMAIL,
            GIT_COMMITTER_NAME=STATE_COMMIT_NAME,
            GIT_COMMITTER_EMAIL=STATE_COMMIT_EMAIL,
        )
        candidate = _oid(
            self._git(
                "commit-tree",
                tree,
                "-p",
                snapshot.tip,
                data=f"VCM atomic state transaction {uuid4().hex} [skip ci]\n".encode("ascii"),
                env=commit_env,
            )
        )
        try:
            self._git("push", "--porcelain", "origin", f"{candidate}:{self.ref}")
            if self._remote_tip() != candidate:
                raise StateRefUncertain(candidate)
        except StateRefError:
            raise StateRefUncertain(candidate) from None
        return StateSnapshot(self.ref, candidate)
