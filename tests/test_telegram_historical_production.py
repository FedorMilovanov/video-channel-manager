from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager.telegram_historical_editorial import build_historical_rich_document
from video_channel_manager.telegram_historical_production import (
    _guard_unresolved,
    _validate_second_pass,
    bind_successor_cycle,
    build_document,
    coverage_status,
    decide_scheduled,
    load_release,
    new_ledger,
    release_digest,
)

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2026-09-cycle-01.json"
WORKFLOW_PATH = ROOT / ".github/workflows/lordchrist-telegram-poster.yml"
MOSCOW = ZoneInfo("Europe/Moscow")


def _loaded():
    release, queue, registry, profile_path, aux = load_release(RELEASE_PATH, ROOT)
    return release, queue, registry, profile_path, aux


def _successor_manifest(tmp_path: Path) -> Path:
    relative = Path("content/telegram/lordchrist/historical-editorial/v1")
    shutil.copytree(ROOT / relative, tmp_path / relative)
    manifest_path = tmp_path / relative / "cycles/2026-09-cycle-01/manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["cycle_id"] = "history-cycle-2026-10-01"
    manifest["series_id"] = "series-history-2026-10-cycle-01"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def test_historical_production_release_is_exact_and_second_pass_is_50_urls() -> None:
    release, queue, registry, profile_path, aux = _loaded()

    assert release["owning_issue"] == 561
    assert release["provider_writes_authorized"] is True
    assert release["activation_policy"] == "verified_canary_then_exact_schedule"
    assert release["max_provider_attempts_per_publication"] == 1
    assert release["blind_mutation_retries"] == 0
    assert release["backfill_policy"] == "none"
    assert release["media_policy"] == "text_only_until_exact_transport_bytes_are_bound"
    assert tuple(release["publication_ids"]) == tuple(post.publication_id for post in queue.posts)
    assert len(queue.posts) == 9
    assert len(registry.sources) == 52
    verification = aux["verification"]
    assert verification["second_pass_reviewed_urls"] == 50
    assert verification["second_pass_unique_urls"] == 50
    assert len(verification["entries"]) == 50
    assert len({entry["url"] for entry in verification["entries"]}) == 50
    assert verification["impact_counts"] == {"confirm": 31, "deepen": 16, "qualify": 3}
    assert tuple(aux["planned_dates"]) == (
        "2026-09-07",
        "2026-09-09",
        "2026-09-12",
        "2026-09-14",
        "2026-09-16",
        "2026-09-19",
        "2026-09-21",
        "2026-09-23",
        "2026-09-26",
    )
    assert profile_path.name == "lordchrist-rich.json"


def test_second_pass_fails_closed_on_duplicate_or_unreviewed_url() -> None:
    release, _queue, _registry, _profile_path, aux = _loaded()
    publication_ids = tuple(release["publication_ids"])
    verification = json.loads(json.dumps(aux["verification"]))
    verification["entries"][1]["url"] = verification["entries"][0]["url"]
    with pytest.raises(ValueError, match="not unique"):
        _validate_second_pass(verification, publication_ids)

    verification = json.loads(json.dumps(aux["verification"]))
    verification["entries"][0]["review_status"] = "discovery_only"
    with pytest.raises(ValueError, match="below A/B\\+ or not reviewed"):
        _validate_second_pass(verification, publication_ids)


def test_first_historical_rich_document_uses_existing_transport_without_media() -> None:
    release, queue, registry, profile_path, aux = _loaded()
    sealed_queue_digest = queue.digest
    post = queue.posts[0]
    assert post.images
    assert post.images[0].production_ready is False

    editorial_document = build_historical_rich_document(queue, post, registry)
    assert editorial_document.media == ()
    assert tuple(slot.slot_id for slot in editorial_document.media_slots) == tuple(
        image.asset_id for image in post.images
    )

    document, render = build_document(
        ROOT,
        release,
        queue,
        registry,
        profile_path,
        aux["target_binding_path"],
        release["canary_publication_id"],
    )

    assert queue.digest == sealed_queue_digest
    assert document.publication_id == "lordchrist-history-spurgeon-down-grade"
    assert document.target.chat_id == -1001295216957
    assert document.target.bot_id == 8716602202
    assert document.provider_assigned_media_paths == ()
    assert document.expected_media_sha256 is None
    assert render.media_placeholders == ()
    assert render.provider_assigned_media == ()
    assert render.render_sha256.startswith("sha256:")


def test_scheduler_is_inert_until_canary_is_verified() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned = tuple(aux["planned_dates"])
    ledger = new_ledger(release, queue, planned)
    assert ledger["cycle_id"] == release["cycle_id"]
    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        tuple(release["publication_ids"]),
        planned,
        now=datetime(2026, 9, 9, 19, 20, tzinfo=MOSCOW),
    )
    assert decision.active is False
    assert decision.reason == "canary_not_verified"


def test_scheduler_uses_exact_slot_and_never_backfills_stale_run() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned = tuple(aux["planned_dates"])
    ids = tuple(release["publication_ids"])
    ledger = new_ledger(release, queue, planned)
    ledger["canary_verified_at_utc"] = "2026-09-07T09:30:00+00:00"
    ledger["entries"][ids[0]].update(
        {
            "state": "published",
            "provider_effect": "verified",
            "published_at_utc": "2026-09-07T09:30:00+00:00",
            "message_id": 2000,
            "message_url": "https://t.me/lordchrist/2000",
        }
    )

    active = decide_scheduled(
        ROOT,
        release,
        ledger,
        ids,
        planned,
        now=datetime(2026, 9, 9, 19, 20, tzinfo=MOSCOW),
    )
    assert active.active is True
    assert active.publication_id == ids[1]
    assert active.reason == "active_exact_historical_slot"

    stale = decide_scheduled(
        ROOT,
        release,
        ledger,
        ids,
        planned,
        now=datetime(2026, 9, 9, 21, 18, tzinfo=MOSCOW),
    )
    assert stale.active is False
    assert stale.publication_id == ids[1]
    assert stale.reason == "slot_expired_no_backfill"


def test_unresolved_historical_effect_blocks_every_follow_on() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    ledger = new_ledger(release, queue, tuple(aux["planned_dates"]))
    first = release["publication_ids"][0]
    ledger["entries"][first].update({"state": "may_exist", "provider_effect": "may_exist"})
    with pytest.raises(ValueError, match="unresolved historical provider state blocks writer"):
        _guard_unresolved(ledger)


def test_confirmed_no_effect_is_terminal_for_identity_but_not_global_writer_block() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    ledger = new_ledger(release, queue, tuple(aux["planned_dates"]))
    second = release["publication_ids"][1]
    ledger["entries"][second].update(
        {
            "state": "failed_no_effect",
            "provider_effect": "confirmed_absent",
            "error": "provider proved no effect",
        }
    )

    _guard_unresolved(ledger)
    assert ledger["entries"][second]["state"] == "failed_no_effect"


def test_replenishment_gate_uses_reproved_durable_successor_without_mutating_release(tmp_path: Path) -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned = tuple(aux["planned_dates"])
    ids = tuple(release["publication_ids"])
    ledger = new_ledger(release, queue, planned)
    ledger["canary_verified_at_utc"] = "2026-09-07T09:30:00+00:00"
    for index, publication_id in enumerate(ids[:-1], start=1):
        ledger["entries"][publication_id].update(
            {
                "state": "published",
                "provider_effect": "verified",
                "published_at_utc": f"2026-09-{7 + index:02d}T10:00:00+00:00",
                "message_id": 2000 + index,
                "message_url": f"https://t.me/lordchrist/{2000 + index}",
            }
        )

    original_release_digest = release_digest(release)
    coverage = coverage_status(ROOT, release, ledger)
    assert coverage["pending_count"] == 1
    assert coverage["exhaustion_block_active"] is True

    blocked = decide_scheduled(
        ROOT,
        release,
        ledger,
        ids,
        planned,
        now=datetime(2026, 9, 26, 19, 20, tzinfo=MOSCOW),
    )
    assert blocked.active is False
    assert blocked.reason == "successor_cycle_required_before_exhaustion"

    successor_manifest = _successor_manifest(tmp_path)
    bind_successor_cycle(
        tmp_path,
        release,
        ledger,
        successor_manifest,
        verified_by="test-suite",
        now=datetime(2026, 9, 24, 10, 0, tzinfo=ZoneInfo("UTC")),
    )
    unblocked = decide_scheduled(
        tmp_path,
        release,
        ledger,
        ids,
        planned,
        now=datetime(2026, 9, 26, 19, 20, tzinfo=MOSCOW),
    )
    assert unblocked.active is True
    assert unblocked.publication_id == ids[-1]
    assert release_digest(release) == original_release_digest
    assert coverage_status(tmp_path, release, ledger)["successor_cycle_verified"] is True

    successor_manifest.write_text(successor_manifest.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="successor manifest Git blob differs"):
        coverage_status(tmp_path, release, ledger)


def test_non_slot_day_is_provider_inert() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned = tuple(aux["planned_dates"])
    ledger = new_ledger(release, queue, planned)
    ledger["canary_verified_at_utc"] = "2026-09-07T09:30:00+00:00"
    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        tuple(release["publication_ids"]),
        planned,
        now=datetime(2026, 9, 10, 19, 20, tzinfo=MOSCOW),
    )
    assert decision.active is False
    assert decision.reason == "no_historical_slot_today"


def test_historical_lane_is_routed_through_existing_single_writer_workflow() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "group: lordchrist-telegram-publisher" in workflow
    assert workflow.count("group: lordchrist-telegram-publisher") == 1
    assert '- cron: "0 7 * * *"' not in workflow  # retired old quote-v4
    assert workflow.count('- cron: "17 16 * * 1,3,6"') == 1  # archival successor lane (owner-approved 2026-12-26)
    assert '- cron: "0 18 * * 2,5,0"' not in workflow  # retired old quote-v4
    assert "historical-rich:" in workflow
    assert "telegram_historical_production prepare" in workflow
    assert "telegram_historical_production send" in workflow
    assert "telegram_historical_production apply" in workflow
    assert "inputs.publication_id == 'lordchrist-history-spurgeon-down-grade-1887-v3'" in workflow
    assert '[[ "$EVENT_NAME" == "workflow_dispatch" ]]' in workflow
    assert "Persist historical intent before sendRichMessage" in workflow
    assert "Archive exact historical provider outcome before durable result mutation" in workflow
    assert "blind retry is forbidden" in workflow.lower()


def test_historical_production_cli_and_guard_prepare_send_apply_lifecycle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from datetime import UTC

    import video_channel_manager.telegram_historical_production as prod
    import video_channel_manager.telegram_historical_production_core as core
    from video_channel_manager.telegram_multichannel_transport import GenericTargetProof
    from video_channel_manager.telegram_rich_provider import TelegramRichProviderResponse

    release, queue, registry, profile_path, aux = _loaded()
    ledger_path = tmp_path / "historical-ledger.json"

    # Set up clean state_root with verified rich canary & empty legacy ledger
    state_root = tmp_path / "state_root"
    rich_canary_ledger = state_root / core.RICH_CANARY_LEDGER_RELATIVE
    rich_canary_ledger.parent.mkdir(parents=True, exist_ok=True)
    rich_canary_ledger.write_text(
        json.dumps(
            {
                "entries": {
                    "canary-1": {
                        "state": "published",
                        "provider_effect": "verified",
                        "published_at_utc": "2026-08-19T00:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    legacy_ledger = state_root / core.LEGACY_LEDGER_RELATIVE
    legacy_ledger.parent.mkdir(parents=True, exist_ok=True)
    legacy_ledger.write_text(
        json.dumps(
            {
                "entries": {
                    "q-1": {
                        "state": "published",
                        "provider_effect": "verified",
                        "published_at_utc": "2026-08-10T10:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(core, "require_no_cross_track_unresolved_effects", lambda **_kw: {"clear": True})

    # 1. CLI preview, ensure-ledger, guard, coverage, status
    assert prod.main(["preview", "--release", str(RELEASE_PATH), "--root", str(ROOT)]) == 0
    assert json.loads(capsys.readouterr().out)["provider_write_performed"] is False

    assert (
        prod.main(
            [
                "ensure-ledger",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["created"] is True

    assert (
        prod.main(
            [
                "guard",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
                "--state-root",
                str(state_root),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["clear"] is True

    assert (
        prod.main(
            [
                "coverage",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["pending_count"] == 9

    assert (
        prod.main(
            [
                "status",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # 2. Target proof + preflight CLI
    canary_id = str(release["canary_publication_id"])
    document, _render = build_document(
        ROOT, release, queue, registry, profile_path, Path(aux["target_binding_path"]), canary_id
    )
    now_canary = datetime.fromisoformat(str(release["canary_not_before_moscow"]))
    target_proof = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="lord-god-strength",
        channel_username=document.target.channel_username,
        profile_sha256=document.target.profile_sha256,
        bot_id=document.target.bot_id,
        bot_username=document.target.bot_username,
        chat_id=document.target.chat_id,
        chat_username=document.target.chat_username,
        chat_title="LordChrist",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now_canary.astimezone(UTC),
    )
    target_path = tmp_path / "target-proof.json"
    monkeypatch.setenv("LORDCHRIST_TELEGRAM_BOT_TOKEN", "offline-token")
    monkeypatch.setattr(core, "run_preflight", lambda *_a, **_kw: target_proof)
    assert (
        prod.main(
            [
                "preflight",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--output",
                str(target_path),
            ]
        )
        == 0
    )
    capsys.readouterr()

    # Scheduled prepare before canary is verified returns exit code 3
    intent_path = tmp_path / "intent.json"
    assert (
        prod.main(
            [
                "prepare",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
                "--state-root",
                str(state_root),
                "--mode",
                "scheduled",
                "--target-proof",
                str(target_path),
                "--github-repository",
                core.REPOSITORY,
                "--github-sha",
                "b" * 40,
                "--run-id",
                "99",
                "--run-attempt",
                "1",
                "--intent-output",
                str(intent_path),
            ]
        )
        == 3
    )
    assert json.loads(capsys.readouterr().out)["prepared"] is False

    # Direct prepare in manual_canary window + CLI send + CLI apply
    ledger = prod.load_ledger(ledger_path, release, queue, tuple(aux["planned_dates"]))
    intent, updated_ledger, reason = prod.prepare(
        ROOT,
        state_root,
        release,
        queue,
        registry,
        profile_path,
        Path(aux["target_binding_path"]),
        Path(aux["legacy_profile_path"]),
        tuple(aux["planned_dates"]),
        ledger,
        target_path,
        mode="manual_canary",
        expected_publication_id=canary_id,
        repository=core.REPOSITORY,
        sha="b" * 40,
        run_id="100",
        attempt="1",
        now=now_canary,
    )
    assert intent is not None and reason == "prepared"
    core._write(intent_path, intent)
    core._write(ledger_path, updated_ledger)

    # Exercise the historical canary at its original time, including the last
    # check after getMe. Never make an expired release current by refreshing its target.
    from unittest.mock import patch
    import video_channel_manager.telegram_rich_provider as rich

    class CanaryClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now_canary.astimezone(tz)

    # Keep the original target and exact intent.

    class StubHistProvider:
        def __init__(self, **_kw: object) -> None:
            return

        def get_me(self, **_kw: object) -> TelegramRichProviderResponse:
            return TelegramRichProviderResponse(
                status_code=200,
                body={
                    "ok": True,
                    "result": {
                        "id": document.target.bot_id,
                        "is_bot": True,
                        "username": document.target.bot_username,
                    },
                },
            )

        def send_rich_message(self, **_kw: object) -> TelegramRichProviderResponse:
            return TelegramRichProviderResponse(
                status_code=200,
                body={
                    "ok": True,
                    "result": {
                        "message_id": 1515,
                        "chat": {
                            "id": document.target.chat_id,
                            "username": document.target.chat_username,
                            "type": "channel",
                        },
                    },
                },
            )

        def close(self) -> None:
            return

    monkeypatch.setattr(core, "HttpxTelegramRichMutationProvider", StubHistProvider)
    outcome_path = tmp_path / "outcome.json"
    with patch.object(core, "datetime", CanaryClock), patch.object(rich, "datetime", CanaryClock):
        assert (
            prod.main(
                [
                    "send",
                    "--release",
                    str(RELEASE_PATH),
                    "--root",
                    str(ROOT),
                    "--intent",
                    str(intent_path),
                    "--target-proof",
                    str(target_path),
                    "--outcome",
                    str(outcome_path),
                ]
            )
            == 0
        )
    capsys.readouterr()

    assert (
        prod.main(
            [
                "apply",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(ROOT),
                "--ledger",
                str(ledger_path),
                "--intent",
                str(intent_path),
                "--outcome",
                str(outcome_path),
            ]
        )
        == 0
    )
    applied_row = json.loads(capsys.readouterr().out)
    assert applied_row["state"] == "may_exist"

    # Also exercise core.apply verified & failed_no_effect branches + bind-successor CLI
    outcome_model = core.TelegramRichProviderOutcome.model_validate_json(outcome_path.read_text(encoding="utf-8"))
    ledger_v = new_ledger(release, queue, tuple(aux["planned_dates"]))
    ledger_v["entries"][canary_id]["state"] = "intent"
    ledger_v["entries"][canary_id]["document_sha256"] = intent["document_sha256"]
    core.apply(
        ledger_v,
        release,
        intent,
        outcome_model.model_copy(
            update={
                "provider_effect": "verified",
                "message_id": 1515,
                "message_url": "https://t.me/lordchrist/1515",
                "error": None,
            }
        ),
    )
    assert ledger_v["canary_verified_at_utc"] is not None

    ledger_f = new_ledger(release, queue, tuple(aux["planned_dates"]))
    ledger_f["entries"][canary_id]["state"] = "intent"
    ledger_f["entries"][canary_id]["document_sha256"] = intent["document_sha256"]
    core.apply(
        ledger_f,
        release,
        intent,
        outcome_model.model_copy(update={"provider_effect": "impossible", "error": None}),
    )
    assert ledger_f["entries"][canary_id]["state"] == "failed_no_effect"

    succ_root = tmp_path / "succ_repo"
    shutil.copytree(
        ROOT / "content/telegram/lordchrist/historical-editorial/v1",
        succ_root / "content/telegram/lordchrist/historical-editorial/v1",
    )
    shutil.copytree(ROOT / "content/telegram/channels", succ_root / "content/telegram/channels")
    succ_manifest = (
        succ_root / "content/telegram/lordchrist/historical-editorial/v1/cycles/2026-10-cycle-01/manifest.json"
    )
    shutil.copytree(
        succ_root / "content/telegram/lordchrist/historical-editorial/v1/cycles/2026-09-cycle-01",
        succ_manifest.parent,
    )
    manifest_obj = json.loads(succ_manifest.read_text(encoding="utf-8"))
    manifest_obj["cycle_id"] = "history-cycle-2026-10-01"
    manifest_obj["series_id"] = "series-history-2026-10-cycle-01"
    succ_manifest.write_text(json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    succ_ledger_path = tmp_path / "succ-ledger.json"
    core._write(succ_ledger_path, new_ledger(release, queue, tuple(aux["planned_dates"])))
    assert (
        prod.main(
            [
                "bind-successor",
                "--release",
                str(RELEASE_PATH),
                "--root",
                str(succ_root),
                "--ledger",
                str(succ_ledger_path),
                "--successor-manifest",
                str(succ_manifest),
                "--verified-by",
                "offline-test",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["successor_cycle_id"] == "history-cycle-2026-10-01"


def test_historical_production_editorial_gate_and_release_validation_guards(tmp_path: Path) -> None:
    import video_channel_manager.telegram_historical_production as prod
    import video_channel_manager.telegram_historical_production_core as core

    # _editorial_approval_required, _expected_recurring_dates, _release_payload
    with pytest.raises(ValueError, match="must be boolean"):
        prod._editorial_approval_required({"editorial_approval_required": "yes"})
    with pytest.raises(ValueError, match="must start on Monday"):
        prod._expected_recurring_dates("2026-09-08", 3)  # Tuesday
    with pytest.raises(ValueError, match="invalid historical production release"):
        prod._release_payload(tmp_path / "missing.json", tmp_path)
    arr_path = tmp_path / "arr.json"
    arr_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a JSON object"):
        prod._release_payload(arr_path, tmp_path)

    # _validate_editorial_gate fail-closed branches
    rel_req = {"editorial_approval_required": True, "canary_publication_id": "pub-canary"}
    with pytest.raises(ValueError, match="missing explicit editorial canary gate fields"):
        prod._validate_editorial_gate({}, rel_req)

    base_gate = {
        prod.TRANSPORT_VERIFIED_FIELD: "2026-09-07T09:00:00",
        prod.EDITORIAL_APPROVED_FIELD: None,
        prod.EDITORIAL_APPROVED_BY_FIELD: None,
        "canary_verified_at_utc": None,
        "entries": {"pub-canary": {"state": "published", "provider_effect": "verified", "message_id": 1515}},
    }
    with pytest.raises(ValueError, match="timezone-aware"):
        prod._validate_editorial_gate(base_gate, rel_req)

    base_gate[prod.TRANSPORT_VERIFIED_FIELD] = "2026-09-07T09:00:00+00:00"
    with pytest.raises(ValueError, match="cannot be armed before explicit editorial approval"):
        prod._validate_editorial_gate({**base_gate, prod.EDITORIAL_APPROVED_BY_FIELD: "op"}, rel_req)

    with pytest.raises(ValueError, match="requires prior transport verification"):
        prod._validate_editorial_gate(
            {
                **base_gate,
                prod.TRANSPORT_VERIFIED_FIELD: None,
                prod.EDITORIAL_APPROVED_FIELD: "2026-09-07T10:00:00+00:00",
                prod.EDITORIAL_APPROVED_BY_FIELD: "op",
                "canary_verified_at_utc": "2026-09-07T10:00:00+00:00",
            },
            rel_req,
        )

    with pytest.raises(ValueError, match="requires approved_by"):
        prod._validate_editorial_gate(
            {
                **base_gate,
                prod.EDITORIAL_APPROVED_FIELD: "2026-09-07T10:00:00+00:00",
                prod.EDITORIAL_APPROVED_BY_FIELD: "  ",
                "canary_verified_at_utc": "2026-09-07T10:00:00+00:00",
            },
            rel_req,
        )

    with pytest.raises(ValueError, match="must equal exact editorial approval timestamp"):
        prod._validate_editorial_gate(
            {
                **base_gate,
                prod.EDITORIAL_APPROVED_FIELD: "2026-09-07T10:00:00+00:00",
                prod.EDITORIAL_APPROVED_BY_FIELD: "op",
                "canary_verified_at_utc": "2026-09-07T11:00:00+00:00",
            },
            rel_req,
        )

    with pytest.raises(ValueError, match="requires an exact verified canary publication"):
        prod._validate_editorial_gate(
            {
                **base_gate,
                prod.EDITORIAL_APPROVED_FIELD: "2026-09-07T10:00:00+00:00",
                prod.EDITORIAL_APPROVED_BY_FIELD: "op",
                "canary_verified_at_utc": "2026-09-07T10:00:00+00:00",
                "entries": {"pub-canary": {"state": "pending", "provider_effect": "impossible", "message_id": None}},
            },
            rel_req,
        )

    # _safe_archival_ledger_migration guards
    archival_rel = {
        "schema_name": prod._archival.ARCHIVAL_RELEASE_SCHEMA,
        "release_id": "archival-v3",
    }
    assert prod._safe_archival_ledger_migration(tmp_path / "none.json", archival_rel, None, (), create=False) is None
    bad_pred = tmp_path / "bad-pred.json"
    bad_pred.write_text('{"release_id": "unknown-release"}', encoding="utf-8")
    with pytest.raises(ValueError, match="neither the exact release nor the safe v2 predecessor"):
        prod._safe_archival_ledger_migration(bad_pred, archival_rel, None, (), create=False)

    # Core helper, second-pass, and successor-binding validation guards
    arr_core = tmp_path / "core-arr.json"
    arr_core.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON root must be an object"):
        core._read(arr_core)

    with pytest.raises(ValueError, match="does not exist"):
        core._verify_blob(tmp_path, {"path": "missing.json", "git_blob_sha": "a" * 40}, label="doc")
    real_doc = tmp_path / "doc.json"
    real_doc.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Git blob differs"):
        core._verify_blob(tmp_path, {"path": "doc.json", "git_blob_sha": "0" * 40}, label="doc")

    with pytest.raises(ValueError, match="remain inside the repository"):
        core._repo_relative(tmp_path / "sub", tmp_path / "outside.json")

    with pytest.raises(ValueError, match="Monday/Wednesday/Saturday"):
        core._planned_dates({"cycle_start_date_moscow": "2026-09-07"}, (1,))

    pubs = tuple(f"pub-{i}" for i in range(1, 10))
    base_sp = {
        "schema_name": core.SECOND_PASS_SCHEMA,
        "schema_version": 1,
        "owning_issue": core.OWNING_ISSUE,
        "project_key": core.PROJECT,
        "channel_username": core.CHANNEL,
        "second_pass_reviewed_urls": 50,
        "second_pass_unique_urls": 50,
        "provider_write_performed": False,
        "entries": [
            {
                "sequence": i,
                "url": f"https://example.org/src-{i}",
                "grade_assessment": "A",
                "review_status": "reviewed",
                "impact": "confirm",
                "publication_ids": list(pubs),
            }
            for i in range(1, 51)
        ],
        "impact_counts": {"confirm": 50, "deepen": 0, "qualify": 0},
        "post_coverage": dict.fromkeys(pubs, 50),
        "conclusions": dict.fromkeys(pubs, "verified"),
    }
    core._validate_second_pass(base_sp, pubs)
    for sp_patch, msg in (
        ({"schema_version": 99}, "invalid historical second-pass verification header"),
        ({"entries": []}, "must contain reviewed URL records"),
        ({"second_pass_reviewed_urls": 49}, "header counts must match"),
        ({"second_pass_unique_urls": 49}, "header counts must match"),
        ({"impact_counts": {"confirm": 0, "deepen": 0, "qualify": 0}}, "impact summary differs"),
        ({"post_coverage": {}}, "coverage differs"),
        ({"conclusions": {}}, "conclusions differ"),
        ({"post_coverage": dict.fromkeys(pubs, 2)}, "at least three second-pass anchors"),
    ):
        with pytest.raises(ValueError, match=msg):
            core._validate_second_pass({**base_sp, **sp_patch}, pubs)

    for entry_override, msg in (
        ({"sequence": 99}, "not contiguous"),
        ({"url": "http://insecure.example"}, "not exact HTTPS"),
        ({"impact": "bogus"}, "impact is invalid"),
        ({"publication_ids": ["other-pub"]}, "not bound to this exact cycle"),
    ):
        bad_entries = [dict(e) for e in base_sp["entries"]]  # type: ignore[union-attr]
        bad_entries[0].update(entry_override)
        with pytest.raises(ValueError, match=msg):
            core._validate_second_pass({**base_sp, "entries": bad_entries}, pubs)

    rel_stub = {"release_id": "r1", "cycle_id": "c1"}
    with pytest.raises(ValueError, match="must be an object or null"):
        core._validate_successor_binding("bad", rel_stub)
    with pytest.raises(ValueError, match="unexpected fields"):
        core._validate_successor_binding({"extra": 1}, rel_stub)
    valid_succ_keys = {
        "schema_name": core.SUCCESSOR_BINDING_SCHEMA,
        "schema_version": 1,
        "current_release_id": "r1",
        "current_release_sha256": core.release_digest(rel_stub),
        "current_cycle_id": "c1",
        "successor_cycle_id": "c2",
        "successor_manifest_path": "manifest.json",
        "successor_manifest_git_blob_sha": "a" * 40,
        "successor_queue_sha256": "sha256:" + "b" * 64,
        "successor_source_registry_sha256": "sha256:" + "c" * 64,
        "successor_theology_profile_sha256": "sha256:" + "d" * 64,
        "verified_at_utc": "2026-09-07T10:00:00",
        "verified_by": "op",
        "provider_write_performed": False,
    }
    with pytest.raises(ValueError, match="timestamp must be timezone-aware"):
        core._validate_successor_binding(valid_succ_keys, rel_stub)
    with pytest.raises(ValueError, match="binding is invalid"):
        core._validate_successor_binding({**valid_succ_keys, "successor_cycle_id": "c1"}, rel_stub)


def test_historical_resolve_pre_send_absent_cli_and_fail_closed_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess
    from datetime import UTC

    import video_channel_manager.telegram_historical_production as prod
    import video_channel_manager.telegram_historical_production_core as core
    from video_channel_manager.telegram_multichannel_transport import GenericTargetProof

    release, queue, registry, profile_path, aux = prod.load_release(RELEASE_PATH, ROOT)
    planned_dates = tuple(aux["planned_dates"])
    state_root = tmp_path / "state_root"
    rich_canary_ledger = state_root / core.RICH_CANARY_LEDGER_RELATIVE
    rich_canary_ledger.parent.mkdir(parents=True, exist_ok=True)
    rich_canary_ledger.write_text(
        json.dumps(
            {
                "entries": {
                    "canary-1": {
                        "state": "published",
                        "provider_effect": "verified",
                        "published_at_utc": "2026-08-19T00:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    legacy_ledger = state_root / core.LEGACY_LEDGER_RELATIVE
    legacy_ledger.parent.mkdir(parents=True, exist_ok=True)
    legacy_ledger.write_text(
        json.dumps(
            {
                "entries": {
                    "q-1": {
                        "state": "published",
                        "provider_effect": "verified",
                        "published_at_utc": "2026-08-10T10:00:00Z",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(core, "require_no_cross_track_unresolved_effects", lambda **_kw: {"clear": True})

    ledger_path = state_root / core.HISTORICAL_LEDGER_RELATIVE
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger = prod.load_ledger(ledger_path, release, queue, planned_dates, create=True)
    core._write(ledger_path, ledger)

    canary_id = str(release["canary_publication_id"])
    document, _render = build_document(
        ROOT, release, queue, registry, profile_path, Path(aux["target_binding_path"]), canary_id
    )
    now_canary = datetime.fromisoformat(str(release["canary_not_before_moscow"]))
    target_proof = GenericTargetProof(
        schema_name="video-channel-manager.telegram-generic-target-proof",
        schema_version=1,
        project_key="lord-god-strength",
        channel_username=document.target.channel_username,
        profile_sha256=document.target.profile_sha256,
        bot_id=document.target.bot_id,
        bot_username=document.target.bot_username,
        chat_id=document.target.chat_id,
        chat_username=document.target.chat_username,
        chat_title="LordChrist",
        chat_type="channel",
        member_status="administrator",
        can_post_messages=True,
        checked_at_utc=now_canary.astimezone(UTC),
    )
    target_path = tmp_path / "target-proof.json"
    core._write(target_path, target_proof.model_dump(mode="json"))

    intent, prepared_ledger, reason = prod.prepare(
        ROOT,
        state_root,
        release,
        queue,
        registry,
        profile_path,
        Path(aux["target_binding_path"]),
        Path(aux["legacy_profile_path"]),
        planned_dates,
        ledger,
        target_path,
        mode="manual_canary",
        expected_publication_id=canary_id,
        repository=core.REPOSITORY,
        sha="b" * 40,
        run_id="901",
        attempt="1",
        now=now_canary,
    )
    assert reason == "prepared" and intent is not None
    core._write(ledger_path, prepared_ledger)
    intent_path = tmp_path / "intent.json"
    core._write(intent_path, intent)

    evidence_dir = state_root / "content/telegram/lordchrist/historical-editorial/dispatches/901-1"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    core._write(evidence_dir / "intent.json", intent)

    subprocess.run(["git", "init", str(state_root)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_root), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(state_root), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(state_root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(state_root), "commit", "-m", "intent"], check=True, capture_output=True)
    intent_sha = subprocess.run(
        ["git", "-C", str(state_root), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()

    monkeypatch.setattr(core, "_require_target", lambda *_a, **_kw: None)
    outcome_path = tmp_path / "outcome.json"
    assert (
        prod.main(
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
                str(target_path),
                "--expected-intent-sha",
                intent_sha,
                "--evidence-dir",
                str(evidence_dir),
                "--outcome",
                str(outcome_path),
                "--error",
                "CI reprove failed pre-send",
            ]
        )
        == 0
    )
    out = json.loads(capsys.readouterr().out)
    assert out["state"] == "failed_no_effect"
    assert out["provider_effect"] == "not_dispatched"
    saved_outcome = json.loads(outcome_path.read_text(encoding="utf-8"))
    assert saved_outcome["provider_effect"] == "not_dispatched"
    assert saved_outcome["provider_call_count"] == 0
    assert saved_outcome["mutation_request_count"] == 0

    # Dirty checkout refuses a second resolution.
    with pytest.raises(ValueError, match="dirty protected state checkout"):
        core.resolve_pre_send_absent(
            ROOT,
            release,
            queue,
            registry,
            profile_path,
            Path(aux["target_binding_path"]),
            prepared_ledger,
            intent,
            target_path,
            expected_intent_sha=intent_sha,
            evidence_dir=evidence_dir,
            error="dirty",
            now=now_canary,
        )
