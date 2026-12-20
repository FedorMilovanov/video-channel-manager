"""Cross-lane serialization contract, not a provider-effect reconciliation proof."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def _read(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _require_shared_lock(concurrency: dict) -> None:
    assert concurrency["group"] == "lordchrist-telegram-publisher"
    assert concurrency["cancel-in-progress"] is False
    assert concurrency["queue"] == "max"


def test_quote_writer_and_charnock_writer_share_lossless_lock() -> None:
    quote = _read("lordchrist-quote-v6-publisher.yml")
    charnock = _read("lordchrist-charnock-scheduled-reissue.yml")
    _require_shared_lock(quote["jobs"]["quote-v6"]["concurrency"])

    # Historical V3 used workflow-level concurrency; current V4 scopes the same
    # lock to its real writer job and gives the rejection diagnostic its own.
    if "scheduled-reissue" in charnock["jobs"]:
        _require_shared_lock(charnock["jobs"]["scheduled-reissue"]["concurrency"])
    else:
        assert "schedule-only" in charnock["jobs"]
        _require_shared_lock(charnock["concurrency"])
