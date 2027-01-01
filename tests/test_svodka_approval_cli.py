from __future__ import annotations

import json
from pathlib import Path

import pytest

from video_channel_manager.svodka_approval_cli import (
    load_svodka_release_approval,
    materialize_svodka_approved_release,
)
from video_channel_manager.telegram_multichannel_release import load_release

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PROFILE_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka.json"
QUEUE_PATH = REPOSITORY_ROOT / "content/telegram/svodka/august-tail/draft-10-august-tail.json"
BINDING_PATH = REPOSITORY_ROOT / "content/telegram/channels/svodka-target-binding.json"
APPROVAL_PATH = REPOSITORY_ROOT / "content/telegram/svodka/august-tail/release-approval.json"


def test_exact_review_receipt_materializes_authorized_release(tmp_path: Path) -> None:
    approval = load_svodka_release_approval(APPROVAL_PATH)
    output = tmp_path / "approved-release.json"

    candidate_digest, release_digest = materialize_svodka_approved_release(
        profile_path=PROFILE_PATH,
        queue_path=QUEUE_PATH,
        binding_path=BINDING_PATH,
        approval_path=APPROVAL_PATH,
        output_path=output,
    )
    release = load_release(output)

    assert candidate_digest == approval.candidate_sha256
    assert release_digest == approval.approved_release_sha256
    assert release.digest == approval.approved_release_sha256
    assert release.reviewed_candidate_sha256 == approval.candidate_sha256
    assert release.release_authorized is True
    assert release.release_id == "svodka-august-tail-2026"
    assert len(release.items) == 10
    assert release.items[0].publication_id == "svodka-moon-recedes-38-mm-year"
    assert release.items[0].scheduled_at.isoformat() == "2026-12-31T18:00:00+03:00"
    assert release.items[1].publication_id == "svodka-octopus-three-hearts-blue-blood"
    assert release.items[-1].publication_id == "svodka-dolphins-social-memory-whistles"
    assert release.items[-1].scheduled_at.isoformat() == "2027-01-05T12:00:00+03:00"


def test_stale_candidate_receipt_fails_closed(tmp_path: Path) -> None:
    approval_payload = json.loads(APPROVAL_PATH.read_text(encoding="utf-8"))
    approval_payload["candidate_sha256"] = "sha256:" + "0" * 64
    stale_approval = tmp_path / "stale-approval.json"
    stale_approval.write_text(json.dumps(approval_payload), encoding="utf-8")

    with pytest.raises(ValueError, match="differs from reviewed approval"):
        materialize_svodka_approved_release(
            profile_path=PROFILE_PATH,
            queue_path=QUEUE_PATH,
            binding_path=BINDING_PATH,
            approval_path=stale_approval,
            output_path=tmp_path / "should-not-exist.json",
        )


def test_wrong_approved_release_digest_fails_closed(tmp_path: Path) -> None:
    approval_payload = json.loads(APPROVAL_PATH.read_text(encoding="utf-8"))
    approval_payload["approved_release_sha256"] = "sha256:" + "f" * 64
    bad_approval = tmp_path / "bad-release-digest.json"
    bad_approval.write_text(json.dumps(approval_payload), encoding="utf-8")

    with pytest.raises(ValueError, match="approved release digest mismatch"):
        materialize_svodka_approved_release(
            profile_path=PROFILE_PATH,
            queue_path=QUEUE_PATH,
            binding_path=BINDING_PATH,
            approval_path=bad_approval,
            output_path=tmp_path / "should-not-exist.json",
        )


def test_svodka_approval_cli_main_and_validation_guards(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from video_channel_manager.svodka_approval_cli import main

    output = tmp_path / "cli-release.json"
    rc = main(
        [
            "--profile",
            str(PROFILE_PATH),
            "--queue",
            str(QUEUE_PATH),
            "--binding",
            str(BINDING_PATH),
            "--approval",
            str(APPROVAL_PATH),
            "--output",
            str(output),
        ]
    )
    assert rc == 0
    assert output.is_file()
    out = capsys.readouterr().out
    assert "approved_release_digest=sha256:" in out
    assert "provider_write_performed=false" in out

    naive_payload = json.loads(APPROVAL_PATH.read_text(encoding="utf-8"))
    naive_payload["reviewed_at"] = "2026-12-31T09:44:02"
    naive_path = tmp_path / "naive-approval.json"
    naive_path.write_text(json.dumps(naive_payload), encoding="utf-8")
    with pytest.raises(ValueError, match="timezone-aware"):
        load_svodka_release_approval(naive_path)

    with pytest.raises(ValueError, match="invalid Svodka release approval"):
        load_svodka_release_approval(tmp_path / "missing-approval.json")
