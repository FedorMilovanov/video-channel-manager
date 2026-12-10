from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic import BaseModel

from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import (
    render_message_payload,
    render_photo_payload,
    render_poll_payload,
    render_rich_photo_payload,
)
from video_channel_manager.telegram_state_ref import StateRefError
from video_channel_manager.telegram_writer_runtime import (
    canonical_content_sha256,
    refresh_state_checkout_for_ledger,
    sha256_evidence,
    state_artifact_bytes,
    writer_attempt_path,
    writer_receipt_path,
)

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_channel_profile(ROOT / "content/telegram/channels/svodka.json")


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout.strip()


def test_message_content_hash_ignores_queue_identity_but_preserves_formatting() -> None:
    first = render_message_payload(PROFILE, publication_id="svodka-test-one", html_text="<b>Same</b>")
    second = render_message_payload(PROFILE, publication_id="svodka-test-two", html_text="<b>Same</b>")
    plain = render_message_payload(PROFILE, publication_id="svodka-test-three", html_text="Same")
    assert canonical_content_sha256(first) == canonical_content_sha256(second)
    assert canonical_content_sha256(first) != canonical_content_sha256(plain)


def test_photo_content_hash_uses_media_bytes_not_local_path() -> None:
    first = render_photo_payload(
        PROFILE,
        publication_id="svodka-photo-one",
        caption="A caption",
        media_path="assets/first.jpg",
        media_sha256="sha256:" + "a" * 64,
        media_byte_size=1234,
        media_filename="first.jpg",
    )
    second = render_photo_payload(
        PROFILE,
        publication_id="svodka-photo-two",
        caption="A caption",
        media_path="assets/second.jpg",
        media_sha256="sha256:" + "a" * 64,
        media_byte_size=1234,
        media_filename="second.jpg",
    )
    changed_media = render_photo_payload(
        PROFILE,
        publication_id="svodka-photo-three",
        caption="A caption",
        media_path="assets/second.jpg",
        media_sha256="sha256:" + "b" * 64,
        media_byte_size=1234,
        media_filename="second.jpg",
    )
    assert canonical_content_sha256(first) == canonical_content_sha256(second)
    assert canonical_content_sha256(first) != canonical_content_sha256(changed_media)


def test_rich_photo_and_poll_payloads_have_stable_content_identity() -> None:
    rich = render_rich_photo_payload(
        PROFILE,
        publication_id="svodka-rich-one",
        html_caption='<a href="https://example.com">Title</a>',
        media_path="assets/cover.jpg",
        media_sha256="sha256:" + "c" * 64,
        media_byte_size=100,
        media_filename="cover.jpg",
    )
    rich_again = render_rich_photo_payload(
        PROFILE,
        publication_id="svodka-rich-two",
        html_caption='<a href="https://example.com">Title</a>',
        media_path="assets/cover2.jpg",
        media_sha256="sha256:" + "c" * 64,
        media_byte_size=100,
        media_filename="cover2.jpg",
    )
    assert canonical_content_sha256(rich) == canonical_content_sha256(rich_again)

    poll = render_poll_payload(
        PROFILE,
        publication_id="svodka-poll-one",
        question="Question?",
        options=("A", "B"),
        poll_type="regular",
    )
    poll_again = render_poll_payload(
        PROFILE,
        publication_id="svodka-poll-two",
        question="Question?",
        options=("A", "B"),
        poll_type="regular",
    )
    assert canonical_content_sha256(poll) == canonical_content_sha256(poll_again)


def test_generic_payload_fallback_and_evidence_serialization() -> None:
    class OtherPayload(BaseModel):
        schema_name: str
        schema_version: int
        title: str
        media_path: str
        provider_payload_sha256: str

    first = OtherPayload(
        schema_name="other",
        schema_version=1,
        title="Title",
        media_path="C:/temp/a.bin",
        provider_payload_sha256="sha256:" + "a" * 64,
    )
    second = first.model_copy(update={"media_path": "D:/temp/b.bin", "provider_payload_sha256": "sha256:" + "b" * 64})
    assert canonical_content_sha256(first) == canonical_content_sha256(second)
    assert sha256_evidence({"b": 2, "a": 1}) == sha256_evidence({"a": 1, "b": 2})
    assert state_artifact_bytes({"b": 2, "a": 1}) == b'{"a":1,"b":2}\n'


def test_writer_paths_validate_target_and_attempt_identity() -> None:
    attempt = "1" * 32
    assert writer_attempt_path(-100123, attempt) == f"telegram-writer/v1/100123/attempts/{attempt}.json"
    assert writer_receipt_path(-100123, attempt) == f"telegram-writer/v1/100123/receipts/{attempt}.json"
    with pytest.raises(ValueError):
        writer_attempt_path(100123, attempt)
    with pytest.raises(ValueError):
        writer_receipt_path(-100123, "bad")


def test_refresh_state_checkout_fast_forwards_and_preserves_ignored_artifacts(tmp_path: Path) -> None:
    remote = tmp_path / "remote.git"
    checkout = tmp_path / "state-checkout"
    update = tmp_path / "writer-update"
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "clone", str(remote), str(checkout)], check=True, capture_output=True)
    _git(checkout, "config", "user.name", "VCM Test")
    _git(checkout, "config", "user.email", "test@example.invalid")
    _git(checkout, "checkout", "-b", "state/test")
    ledger = checkout / "content/telegram/test/ledger.json"
    ledger.parent.mkdir(parents=True)
    ledger.write_text('{"state":"dispatching"}\n', encoding="utf-8")
    (checkout / ".gitignore").write_text(".dispatch-claims/\n", encoding="utf-8")
    _git(checkout, "add", ".")
    _git(checkout, "commit", "-m", "seed state")
    _git(checkout, "push", "origin", "HEAD:refs/heads/state/test")

    local_artifact = checkout / ".dispatch-claims/cache.json"
    local_artifact.parent.mkdir(parents=True)
    local_artifact.write_text("local-only", encoding="utf-8")

    subprocess.run(["git", "clone", str(remote), str(update)], check=True, capture_output=True)
    _git(update, "config", "user.name", "VCM Writer")
    _git(update, "config", "user.email", "writer@example.invalid")
    _git(update, "checkout", "-b", "state/test", "origin/state/test")
    (update / "writer-claim.json").write_text('{"state":"verified"}\n', encoding="utf-8")
    _git(update, "add", "writer-claim.json")
    _git(update, "commit", "-m", "persist writer receipt")
    _git(update, "push", "origin", "HEAD:refs/heads/state/test")

    assert refresh_state_checkout_for_ledger(ledger, "state/test") is True
    assert _git(checkout, "rev-parse", "HEAD") == _git(update, "rev-parse", "HEAD")
    assert (checkout / "writer-claim.json").read_text(encoding="utf-8") == '{"state":"verified"}\n'
    assert local_artifact.read_text(encoding="utf-8") == "local-only"

    ledger.write_text('{"state":"dirty"}\n', encoding="utf-8")
    with pytest.raises(StateRefError, match="dirty"):
        refresh_state_checkout_for_ledger(ledger, "state/test")


def test_refresh_state_checkout_rejects_non_state_branch_and_non_state_ledger(tmp_path: Path) -> None:
    ledger = tmp_path / "repo/content/telegram/test/ledger.json"
    ledger.parent.mkdir(parents=True)
    assert refresh_state_checkout_for_ledger(ledger, "state/test") is False
    with pytest.raises(ValueError, match="state/ namespace"):
        refresh_state_checkout_for_ledger(ledger, "main")
