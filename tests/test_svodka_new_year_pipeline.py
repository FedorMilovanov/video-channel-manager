"""Offline pipeline tests for svodka_new_year prepare/send/apply seams.

All Telegram and HTTP edges are faked; these tests prove the durable-intent
bookkeeping (intent fields, ledger transitions, media recheck) without any
provider access.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_channel_manager import svodka_new_year as ny
from video_channel_manager.svodka_new_year import (
    apply_outcome,
    load_ledger,
    load_release,
    media_proof,
    new_ledger,
    prepare,
    release_digest,
)
from video_channel_manager.telegram_channel_profile import load_channel_profile
from video_channel_manager.telegram_multichannel_transport import GenericTargetProof

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / "content/telegram/svodka/new-year-2027/release-svodka-new-year-2027.json"
FIRST_ID = "svodka-rich-ny-akitu"
FIRST_SCHEDULED = datetime.fromisoformat("2026-12-31T10:00:00+03:00")
IN_WINDOW = FIRST_SCHEDULED + timedelta(minutes=10)


class _FixedDateTime(datetime):
    @classmethod
    def now(cls, tz=None):  # type: ignore[override]
        return IN_WINDOW.astimezone(tz) if tz is not None else IN_WINDOW


@pytest.fixture(scope="module")
def release() -> dict:
    return load_release(RELEASE_PATH, ROOT)


def _target_proof(tmp_path: Path) -> Path:
    profile = load_channel_profile(ROOT / "content/telegram/channels/svodka.json")
    proof = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key=profile.project_key,
        channel_username=profile.channel_username,
        profile_sha256=profile.digest,
        bot_id=8716602202,
        bot_username="preaching_mp3_bot",
        chat_id=-1003527567039,
        chat_username="deep_info_life",
        chat_title="СВОДКА",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=IN_WINDOW,
    )
    path = tmp_path / "target-proof.json"
    path.write_text(proof.model_dump_json(indent=2), encoding="utf-8")
    return path


class _FakeReader:
    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    def fetch(self, url: str) -> tuple[int, str, bytes]:
        return 200, "image/jpeg", b"\xff\xd8\xff" + b"x" * 64

    def close(self) -> None:
        pass


def test_media_proof_fetches_and_hashes_bytes(release: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ny, "SvodkaNewYearMediaProofReader", _FakeReader)
    item = release["items"][0]
    proof = media_proof(ROOT, release, item)
    assert proof["publication_id"] == FIRST_ID
    assert len(proof["items"]) == 1
    assert proof["items"][0]["content_sha256"].startswith("sha256:")
    assert proof["provider_write_performed"] is False
    # Recheck with the same proof passes; tampered expectation fails closed.
    again = media_proof(ROOT, release, item, expected=proof)
    assert again["items"] == proof["items"]
    tampered = dict(proof)
    tampered["items"] = []
    with pytest.raises(ValueError, match="changed after durable intent"):
        media_proof(ROOT, release, item, expected=tampered)


def test_media_proof_text_only_item_has_no_evidence(release: dict) -> None:
    item = release["items"][1]
    proof = media_proof(ROOT, release, item)
    assert proof["items"] == []


def test_prepare_writes_intent_and_marks_ledger(release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ny, "datetime", _FixedDateTime)
    monkeypatch.setattr(ny, "SvodkaNewYearMediaProofReader", _FakeReader)
    ledger = new_ledger(release)
    proof_path = _target_proof(tmp_path)
    media = media_proof(ROOT, release, release["items"][0])
    intent, ledger = prepare(
        ROOT,
        release,
        ledger,
        FIRST_ID,
        proof_path,
        media,
        "FedorMilovanov/video-channel-manager",
        "a" * 40,
        "4242",
        "1",
    )
    assert intent["publication_id"] == FIRST_ID
    assert intent["dispatch_mode"] == "manual"
    assert intent["mutation_request_limit"] == 1
    assert intent["blind_retry_allowed"] is False
    assert intent["release_sha256"] == release_digest(release)
    entry = ledger["entries"][FIRST_ID]
    assert entry["state"] == "intent"
    assert entry["provider_effect"] == "impossible"
    assert entry["document_sha256"] == intent["document_sha256"]


def test_prepare_rejects_wrong_repository_and_stale_media(
    release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ny, "datetime", _FixedDateTime)
    ledger = new_ledger(release)
    proof_path = _target_proof(tmp_path)
    media = media_proof(ROOT, release, release["items"][1])
    with pytest.raises(ValueError, match="intent inputs differ"):
        prepare(
            ROOT,
            release,
            ledger,
            FIRST_ID,
            proof_path,
            media,
            "someone-else/repo",
            "a" * 40,
            "1",
            "1",
        )


def _intent_and_ledger(release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict, dict]:
    monkeypatch.setattr(ny, "datetime", _FixedDateTime)
    monkeypatch.setattr(ny, "SvodkaNewYearMediaProofReader", _FakeReader)
    ledger = new_ledger(release)
    proof_path = _target_proof(tmp_path)
    media = media_proof(ROOT, release, release["items"][0])
    intent, ledger = prepare(
        ROOT,
        release,
        ledger,
        FIRST_ID,
        proof_path,
        media,
        "FedorMilovanov/video-channel-manager",
        "b" * 40,
        "777",
        "1",
    )
    return intent, ledger


def test_apply_outcome_verified_may_exist_and_failed(
    release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for effect, expected_state in (
        ("verified", "published"),
        ("may_exist", "may_exist"),
        ("confirmed_absent", "failed_no_effect"),
    ):
        intent, ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
        outcome = SimpleNamespace(
            provider_effect=effect,
            publication_id=intent["publication_id"],
            project_key=ny.PROJECT,
            channel_username=ny.CHANNEL,
            expected_chat_id=ny.CHAT_ID,
            expected_bot_id=ny.BOT_ID,
            target_proof_sha256=intent["target_proof_sha256"],
            document_sha256=intent["document_sha256"],
            message_id=42 if effect == "verified" else None,
            message_url="https://t.me/deep_info_life/42" if effect == "verified" else None,
            error=None if effect == "verified" else "boom",
        )
        updated = apply_outcome(ledger, intent, outcome)  # type: ignore[arg-type]
        entry = updated["entries"][FIRST_ID]
        assert entry["state"] == expected_state
        if effect == "verified":
            assert entry["message_id"] == 42
            assert entry["published_at_utc"]


def test_apply_rejects_outcome_without_intent(release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    intent, ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
    outcome = SimpleNamespace(
        provider_effect="verified",
        document_sha256="sha256:" + "0" * 64,
        message_id=1,
        message_url="https://t.me/deep_info_life/1",
        error=None,
    )
    with pytest.raises(ValueError, match="no exact durable intent"):
        apply_outcome(ledger, intent, outcome)  # type: ignore[arg-type]


def test_send_happy_path_archives_outcome(release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    intent, _ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
    proof_path = _target_proof(tmp_path)
    media = intent["media_proof"]

    class _FakeProvider:
        def __init__(self, token: str = "") -> None:
            self.token = token

        def close(self) -> None:
            pass

    def _fake_publish(document, proof, provider, archiver, *, profile, state_mutation=None, now=None, timeout=None):
        outcome = SimpleNamespace(
            provider_effect="verified",
            document_sha256=document.document_sha256,
            message_id=43,
            message_url="https://t.me/deep_info_life/43",
            error=None,
            archive_bytes=b"{}",
            outcome_sha256="sha256:" + hashlib.sha256(b"{}").hexdigest(),
        )
        archiver.archive(b"{}", outcome_sha256=outcome.outcome_sha256)
        return SimpleNamespace(outcome=outcome)

    monkeypatch.setattr(ny, "HttpxTelegramRichMutationProvider", _FakeProvider)
    monkeypatch.setattr(ny, "publish_rich_once", _fake_publish)
    outcome_path = tmp_path / "outcome.json"
    outcome = ny.send(ROOT, release, intent, proof_path, media, outcome_path, "token")
    assert outcome.provider_effect == "verified"
    assert outcome_path.read_bytes() == b"{}"


def test_send_rejects_tampered_media_recheck(release: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    intent, _ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
    proof_path = _target_proof(tmp_path)
    tampered = {"items": []}
    with pytest.raises(ValueError, match="recheck mismatch"):
        ny.send(ROOT, release, intent, proof_path, tampered, tmp_path / "o.json", "token")


def test_cli_preview_status_ensure_ledger(release: dict, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    ledger_path = tmp_path / "ledger.json"
    assert (
        ny.main(["ensure-ledger", "--release", str(RELEASE_PATH), "--root", str(ROOT), "--ledger", str(ledger_path)])
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["entries"] == 12
    assert ny.main(["status", "--release", str(RELEASE_PATH), "--root", str(ROOT), "--ledger", str(ledger_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["states"] == {"pending": 12}
    assert ny.main(["preview", "--release", str(RELEASE_PATH), "--root", str(ROOT)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["items"]) == 12
    loaded = load_ledger(ledger_path, release)
    assert loaded["release_sha256"] == release_digest(release)


def test_load_release_rejects_tampered_header(release: dict, tmp_path: Path) -> None:
    bad = dict(release)
    bad["approved"] = False
    path = tmp_path / "bad-release.json"
    path.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(ValueError, match="invalid Svodka New Year release header"):
        load_release(path, ROOT)


def test_bind_media_missing_slot_raises(release: dict) -> None:
    from video_channel_manager.svodka_rich_loader import load_svodka_rich_article

    article = load_svodka_rich_article(ROOT / release["items"][1]["article"]["path"])
    override = dict(release["items"][0]["media_override"])
    with pytest.raises(ValueError, match="missing from article"):
        ny._bind_item_media(article, override)


def test_resolve_pre_send_absent_marks_not_dispatched_and_rejects_partial_evidence(
    release: dict,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import subprocess

    monkeypatch.setattr(ny, "datetime", _FixedDateTime)
    monkeypatch.setattr(ny, "SvodkaNewYearMediaProofReader", _FakeReader)

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    subprocess.run(["git", "-C", str(state_dir), "init"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_dir), "config", "user.name", "test"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(state_dir), "config", "user.email", "test@example.com"], check=True, capture_output=True
    )

    ledger = new_ledger(release)
    proof_path = _target_proof(tmp_path)
    media = media_proof(ROOT, release, release["items"][0])
    intent, ledger = prepare(
        ROOT,
        release,
        ledger,
        FIRST_ID,
        proof_path,
        media,
        "FedorMilovanov/video-channel-manager",
        "a" * 40,
        "4242",
        "1",
    )

    ledger_path = state_dir / "ledger.json"
    ledger_path.write_text(json.dumps(ledger, indent=2) + "\n", encoding="utf-8")
    ev_dir = state_dir / "dispatches" / "4242-1"
    ev_dir.mkdir(parents=True)
    intent_path = ev_dir / "intent.json"
    intent_path.write_text(json.dumps(intent, indent=2) + "\n", encoding="utf-8")
    (ev_dir / "target-proof.json").write_text(proof_path.read_text(encoding="utf-8"), encoding="utf-8")
    (ev_dir / "media-proof.json").write_text(json.dumps(media, indent=2) + "\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(state_dir), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_dir), "commit", "-m", "intent"], check=True, capture_output=True)
    intent_sha = subprocess.run(
        ["git", "-C", str(state_dir), "rev-parse", "HEAD"], check=True, text=True, capture_output=True
    ).stdout.strip()

    # Refuses if outcome.json already exists on disk.
    outcome_disk = ev_dir / "outcome.json"
    outcome_disk.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="already exists"):
        ny.resolve_pre_send_absent(
            ROOT,
            release,
            ledger,
            intent,
            proof_path,
            expected_intent_sha=intent_sha,
            evidence_dir=ev_dir,
            error="pre-send failed",
        )
    outcome_disk.unlink()

    # Happy path via CLI writes not_dispatched outcome and transitions ledger out of 'intent'.
    out_file = tmp_path / "outcome.json"
    rc = ny.main(
        [
            "resolve-pre-send-absent",
            "--release",
            str(RELEASE_PATH),
            "--root",
            str(ROOT),
            "--ledger",
            str(ledger_path),
            "--intent",
            str(intent_path),
            "--target-proof",
            str(proof_path),
            "--outcome",
            str(out_file),
            "--expected-intent-sha",
            intent_sha,
            "--evidence-dir",
            str(ev_dir),
        ]
    )
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["state"] == "failed_no_effect"
    assert cli_out["provider_effect"] == "not_dispatched"
    saved_ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    assert saved_ledger["entries"][FIRST_ID]["state"] == "failed_no_effect"
    assert saved_ledger["entries"][FIRST_ID]["provider_effect"] == "not_dispatched"
    saved_outcome = json.loads(out_file.read_text(encoding="utf-8"))
    assert saved_outcome["provider_effect"] == "not_dispatched"
    assert saved_outcome["mutation_request_count"] == 0


def test_svodka_new_year_git_run_enforces_timeout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import subprocess

    def _timeout(*_a: object, **kw: object) -> object:
        assert kw.get("timeout") == 60
        raise subprocess.TimeoutExpired(["git", "status"], 60)

    monkeypatch.setattr(ny.subprocess, "run", _timeout)
    with pytest.raises(ValueError, match="git command timed out"):
        ny._git_run(tmp_path, ["status"])


def test_cli_media_proof_and_send_dispatch_without_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: media-proof/send parsers have no --ledger; main must not touch args.ledger."""

    def _fake_media_proof(root: Path, release: dict, item: dict, expected: dict | None = None) -> dict:
        return {"items": [{"media_id": "x"}], "publication_id": item["publication_id"]}

    monkeypatch.setattr(ny, "media_proof", _fake_media_proof)
    out = tmp_path / "proof.json"
    assert (
        ny.main(
            [
                "media-proof",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--publication-id",
                FIRST_ID,
                "--output",
                str(out),
            ]
        )
        == 0
    )
    assert json.loads(out.read_text(encoding="utf-8"))["publication_id"] == FIRST_ID

    def _fake_send(
        root: Path, release: dict, intent: dict, target_path: Path, recheck: dict, outcome_path: Path, token: str
    ):
        return SimpleNamespace(provider_effect="verified", message_id=4242)

    monkeypatch.setattr(ny, "send", _fake_send)
    intent_path = tmp_path / "intent.json"
    intent_path.write_text("{}", encoding="utf-8")
    recheck_path = tmp_path / "recheck.json"
    recheck_path.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("SVODKA_TELEGRAM_BOT_TOKEN", "test-token")
    assert (
        ny.main(
            [
                "send",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--intent",
                str(intent_path),
                "--target-proof",
                str(tmp_path / "target.json"),
                "--media-recheck",
                str(recheck_path),
                "--outcome",
                str(tmp_path / "outcome.json"),
            ]
        )
        == 0
    )


def test_build_document_has_no_literal_html_and_premium_digit_glyphs(release: dict) -> None:
    """Regression: NY rich documents must never carry literal HTML tags in
    block text (Telegram renders them verbatim), and numbered section
    headings use premium-style circled digit glyphs, not flat keycaps."""
    item = next(entry for entry in release["items"] if entry["publication_id"] == FIRST_ID)
    document, _render, _article = ny.build_document(ROOT, release, item)
    serialized = json.dumps(document.input_rich_message, ensure_ascii=False)
    assert "<b>" not in serialized
    assert "<i>" not in serialized
    assert '"bold"' in serialized
    assert "❶" in serialized
    assert "1️⃣" not in serialized


def test_expiry_commits_only_with_exact_intent_after_proof(release, tmp_path, monkeypatch):
    monkeypatch.setattr(ny, "SvodkaNewYearMediaProofReader", _FakeReader)
    now = datetime.fromisoformat(release["items"][2]["scheduled_at"]) + timedelta(minutes=2)
    monkeypatch.setitem(globals(), "IN_WINDOW", now)
    monkeypatch.setattr(ny, "datetime", _FixedDateTime)
    ledger = new_ledger(release)
    skip = tuple(item["publication_id"] for item in release["items"][:2])
    fresh = release["items"][2]
    target = _target_proof(tmp_path)
    proof = media_proof(ROOT, release, fresh)
    args = (ROOT, release, ledger, fresh["publication_id"], target, proof, ny.REPOSITORY, "a" * 40, "5544")
    with pytest.raises(ValueError, match="fresh run"):
        prepare(*args, "2", skip_expired=skip)
    with pytest.raises(ValueError, match="intent inputs"):
        prepare(*args[:5], {}, *args[6:], "1", skip_expired=skip)
    assert ledger == new_ledger(release)
    intent, updated = prepare(*args, "1", skip_expired=skip)
    assert intent["expired_without_dispatch"] == list(skip)
    for pid in skip:
        row = updated["entries"][pid]
        assert row["state"] == "skipped" and row["provider_effect"] == "impossible"
        assert row["workflow_run_id"] is None and "before dispatch" in row["error"]
    assert updated["entries"][fresh["publication_id"]]["state"] == "intent"
    with pytest.raises(ValueError, match="durable blocker"):
        ny.select(release, updated, fresh["publication_id"], now=now)


def test_clock_closes_after_intent_records_no_dispatch(release, tmp_path, monkeypatch):
    intent, ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
    monkeypatch.setitem(globals(), "IN_WINDOW", FIRST_SCHEDULED + timedelta(hours=6))
    monkeypatch.setattr(
        ny, "HttpxTelegramRichMutationProvider", lambda **kwargs: pytest.fail("provider must stay inert")
    )
    result = tmp_path / "outcome.json"
    outcome = ny.send(ROOT, release, intent, tmp_path / "target-proof.json", intent["media_proof"], result, "unused")
    assert outcome.provider_effect == "not_dispatched"
    assert outcome.provider_call_count == outcome.mutation_request_count == 0
    assert ny.TelegramRichProviderOutcome.model_validate_json(result.read_bytes()) == outcome
    assert ny.apply_outcome(ledger, intent, outcome)["entries"][FIRST_ID]["state"] == "failed_no_effect"


def test_skip_requires_exact_manual_confirmation_and_same_args_at_both_gates():
    import yaml

    path = ROOT / ".github/workflows/svodka-new-year-publisher.yml"
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert set(doc[True]) == {"workflow_dispatch"}
    job = doc["jobs"]["control"]
    assert job["concurrency"]["group"] == "svodka-telegram-publisher"
    assert "inputs.skip_expired" in job["env"]["SKIP_EXPIRED"]
    steps = [step.get("run", "") for step in job["steps"]]
    assert sum('--skip-expired "$SKIP_EXPIRED"' in s for s in steps) == 2
    assert any(":SKIP:{skips}" in s and "confirm != expected" in s for s in steps)


def test_receipt_must_match_exact_run_and_target(release, tmp_path, monkeypatch):
    intent, ledger = _intent_and_ledger(release, tmp_path, monkeypatch)
    proof = ny._proof(tmp_path / "target-proof.json")
    doc = ny.build_document(ROOT, release, release["items"][0])[0]
    outcome = ny._base_outcome(
        doc,
        proof,
        provider_effect="not_dispatched",
        provider_call_count=0,
        mutation_request_count=0,
        dispatch_phase="before_request",
        bot_identity_verification="not_checked",
        credential_bot_id=None,
        credential_bot_username=None,
        exact_target_binding_verified=True,
        error="expired",
        proves=("outside window", "no call"),
    )
    for data in [
        dict(intent, workflow_run_id="other"),
        dict(intent, release_sha256="changed"),
        dict(intent, target_proof_sha256="changed"),
    ]:
        with pytest.raises(ValueError, match="no exact durable intent"):
            ny.apply(ledger, data, outcome)
    assert ledger["entries"][FIRST_ID]["state"] == "intent"
