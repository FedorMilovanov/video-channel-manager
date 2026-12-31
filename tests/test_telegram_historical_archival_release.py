from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from video_channel_manager import telegram_historical_production_core as production_core
from video_channel_manager.telegram_historical_archival_release import (
    EXPECTED_DATES,
    EXPECTED_PUBLICATION_IDS,
    _expected_cadence_dates,
    sync_external_canary,
)
from video_channel_manager.telegram_historical_production import (
    build_document,
    decide_scheduled,
    load_ledger,
    load_release,
    new_ledger,
)

ROOT = Path(__file__).resolve().parents[1]
RELEASE_PATH = (
    ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2026-09-cycle-02-v3-archival.json"
)
DECEMBER_RELEASE_PATH = (
    ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2026-12-cycle-02-v3-archival.json"
)
DECEMBER_DATES = (
    "2026-12-28",
    "2026-12-30",
    "2027-01-02",
    "2027-01-04",
    "2027-01-06",
    "2027-01-09",
    "2027-01-11",
    "2027-01-13",
)
LEGACY_RELEASE_PATH = (
    ROOT / "content/telegram/lordchrist/historical-editorial/v1/production-release-2026-09-cycle-02.json"
)
WORKFLOW_PATH = ROOT / ".github/workflows/lordchrist-telegram-poster.yml"
MOSCOW = ZoneInfo("Europe/Moscow")

LEGACY_CANARY_ID = "lordchrist-history-spurgeon-down-grade-1887-v2"
LEGACY_RECURRING_IDS = (
    "lordchrist-history-bunyan-bedford-prison-v2",
    "lordchrist-history-judson-burmese-bible-v2",
    "lordchrist-history-spurgeon-cholera-1854-v2",
    "lordchrist-history-carey-enquiry-missions-v2",
    "lordchrist-history-fuller-gospel-worthy-v2",
    "lordchrist-history-tyndale-new-testament-1526-v2",
    "lordchrist-history-stam-china-december-1934-v2",
    "lordchrist-history-sattler-schleitheim-1527-v2",
)


def _loaded():
    return load_release(RELEASE_PATH, ROOT)


def _legacy_v2_ledger() -> dict[str, object]:
    entries: dict[str, object] = {
        LEGACY_CANARY_ID: {
            "publication_id": LEGACY_CANARY_ID,
            "sequence": 1,
            "scheduled_date_moscow": "2026-09-07",
            "state": "published",
            "provider_effect": "verified",
            "dispatch_mode": "manual_canary",
            "workflow_run_id": "34161758154",
            "workflow_run_attempt": "1",
            "github_sha": "9eb93e63f1b987c9e141bbb8377189f6baad313f",
            "document_sha256": "sha256:" + "1" * 64,
            "intent_created_at_utc": "2026-09-07T21:05:16+00:00",
            "published_at_utc": "2026-09-07T21:05:22+00:00",
            "message_id": 1515,
            "message_url": "https://t.me/lordchrist/1515",
            "error": None,
        }
    }
    for index, (publication_id, scheduled_date) in enumerate(
        zip(LEGACY_RECURRING_IDS, EXPECTED_DATES, strict=True),
        start=2,
    ):
        entries[publication_id] = {
            "publication_id": publication_id,
            "sequence": index,
            "scheduled_date_moscow": scheduled_date,
            "state": "pending",
            "provider_effect": "impossible",
            "dispatch_mode": None,
            "workflow_run_id": None,
            "workflow_run_attempt": None,
            "github_sha": None,
            "document_sha256": None,
            "intent_created_at_utc": None,
            "published_at_utc": None,
            "message_id": None,
            "message_url": None,
            "error": None,
        }
    return {
        "schema_name": "video-channel-manager.telegram-historical-production-ledger",
        "schema_version": 1,
        "release_id": "lordchrist-history-cycle-2026-09-14-human-v2-live-v1",
        "release_sha256": "sha256:" + "2" * 64,
        "owning_issue": 561,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "cycle_id": "history-cycle-2026-09-14-v2",
        "canary_publication_id": LEGACY_CANARY_ID,
        "canary_verified_at_utc": None,
        "successor_cycle_binding": None,
        "entries": entries,
    }


def _canary_witness(*, approved: bool, message_id: int = 1516) -> dict[str, object]:
    approved_at = "2026-09-10T09:00:00+00:00" if approved else None
    return {
        "schema_name": "video-channel-manager.telegram-historical-production-ledger",
        "schema_version": 1,
        "release_id": "lordchrist-history-spurgeon-down-grade-1887-v3-media-live-v1",
        "owning_issue": 561,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "cycle_id": "history-cycle-spurgeon-v3-media-canary-2026-09-08",
        "canary_publication_id": "lordchrist-history-spurgeon-down-grade-1887-v3",
        "canary_verified_at_utc": approved_at,
        "successor_cycle_binding": None,
        "entries": {
            "lordchrist-history-spurgeon-down-grade-1887-v3": {
                "publication_id": "lordchrist-history-spurgeon-down-grade-1887-v3",
                "state": "published",
                "provider_effect": "verified",
                "message_id": message_id,
            }
        },
        "canary_transport_verified_at_utc": "2026-09-08T18:20:49.312774+00:00",
        "canary_editorial_approved_at_utc": approved_at,
        "canary_editorial_approved_by": "owner" if approved else None,
    }


def test_archival_v3_release_is_exact_and_canary_is_outside_recurring_queue() -> None:
    release, queue, registry, profile_path, aux = _loaded()

    assert release["schema_name"] == "video-channel-manager.telegram-historical-archival-live-release"
    assert release["provider_writes_authorized"] is True
    assert release["external_editorial_approval_required"] is True
    assert release["canary_publication_id"] == "lordchrist-history-spurgeon-down-grade-1887-v3"
    assert release["replenishment_guard_remaining"] == 1
    assert tuple(release["publication_ids"]) == EXPECTED_PUBLICATION_IDS
    assert tuple(release["recurring_publication_ids"]) == EXPECTED_PUBLICATION_IDS
    assert tuple(aux["planned_dates"]) == EXPECTED_DATES
    assert release["canary_publication_id"] not in release["publication_ids"]
    assert len(queue.posts) == 8
    assert tuple(post.publication_id for post in queue.posts) == EXPECTED_PUBLICATION_IDS
    assert set(registry.packages) == set(EXPECTED_PUBLICATION_IDS)
    assert all(len(package.archival_media) == 2 for package in registry.packages.values())
    assert profile_path.name == "lordchrist-rich.json"

    document, render = build_document(
        ROOT,
        release,
        queue,
        registry,
        profile_path,
        aux["target_binding_path"],
        EXPECTED_PUBLICATION_IDS[0],
    )
    assert document.publication_id == EXPECTED_PUBLICATION_IDS[0]
    assert len(document.provider_assigned_media_paths) == 2
    assert document.expected_media_sha256 is not None
    assert render.media_placeholders == ()
    assert len(render.provider_assigned_media) == 2
    assert "Граница доказательств" not in render.visible_text
    assert "Богословская оценка" not in render.visible_text
    assert queue.posts[0].evidence_boundary not in render.visible_text
    assert queue.posts[0].theology_review.editorial_evaluation in render.visible_text
    assert registry.sources[EXPECTED_PUBLICATION_IDS[0]][0].title in render.visible_text


def test_all_sixteen_archival_exhibits_keep_internal_evidence_out_of_visible_text() -> None:
    release, queue, registry, profile_path, aux = _loaded()
    exhibit_count = 0

    for publication_id in EXPECTED_PUBLICATION_IDS:
        _document, render = build_document(
            ROOT,
            release,
            queue,
            registry,
            profile_path,
            aux["target_binding_path"],
            publication_id,
        )
        visible = render.visible_text
        records = registry.media[publication_id]
        exhibit_count += len(records)
        for record in records:
            assert str(record["caption"]) not in visible
            assert str(record["disclosure"]) not in visible
        for source in registry.sources[publication_id]:
            assert source.source_id not in visible
        for forbidden in (
            "Archival exhibit",
            "exact pinned acquisition",
            "claim_boundary",
            "acquisition source",
        ):
            assert forbidden.casefold() not in visible.casefold()

    assert exhibit_count == 16


def test_scheduled_github_event_bridges_legacy_workflow_path_to_archival_v3(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")

    release, queue, registry, _profile_path, aux = load_release(LEGACY_RELEASE_PATH, ROOT)

    assert release["schema_name"] == "video-channel-manager.telegram-historical-archival-live-release"
    assert release["release_id"] == "lordchrist-history-cycle-2026-09-14-v3-archival-live-v1"
    assert tuple(post.publication_id for post in queue.posts) == EXPECTED_PUBLICATION_IDS
    assert tuple(aux["planned_dates"]) == EXPECTED_DATES
    assert set(registry.packages) == set(EXPECTED_PUBLICATION_IDS)


def test_non_schedule_github_event_keeps_legacy_v2_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")

    release, _queue, _registry, _profile_path, _aux = load_release(LEGACY_RELEASE_PATH, ROOT)

    assert release["schema_name"] == "video-channel-manager.telegram-historical-production-release"
    assert release["release_id"] == "lordchrist-history-cycle-2026-09-14-human-v2-live-v1"


def test_v2_state_migrates_only_when_all_recurring_rows_are_provider_inert(tmp_path: Path) -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned_dates = tuple(aux["planned_dates"])
    ledger_path = tmp_path / "publication-ledger.json"
    ledger_path.write_text(json.dumps(_legacy_v2_ledger(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    migrated = load_ledger(ledger_path, release, queue, planned_dates)
    assert migrated["release_id"] == release["release_id"]
    assert migrated["cycle_id"] == release["cycle_id"]
    assert migrated["canary_publication_id"] == "lordchrist-history-spurgeon-down-grade-1887-v3"
    assert migrated["canary_verified_at_utc"] is None
    assert tuple(migrated["entries"]) == EXPECTED_PUBLICATION_IDS
    assert [row["sequence"] for row in migrated["entries"].values()] == list(range(1, 9))
    assert all(row["state"] == "pending" for row in migrated["entries"].values())
    assert all(row["provider_effect"] == "impossible" for row in migrated["entries"].values())

    ledger_path.write_text(json.dumps(migrated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    reloaded = load_ledger(ledger_path, release, queue, planned_dates)
    assert reloaded == migrated

    unsafe = _legacy_v2_ledger()
    first = unsafe["entries"][LEGACY_RECURRING_IDS[0]]
    first["state"] = "published"
    first["provider_effect"] = "verified"
    first["message_id"] = 1517
    ledger_path.write_text(json.dumps(unsafe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no longer safely migratable"):
        load_ledger(ledger_path, release, queue, planned_dates)


def test_december_archival_successor_release_loads_with_future_cadence() -> None:
    release, queue, _registry, _profile_path, aux = load_release(DECEMBER_RELEASE_PATH, ROOT)

    assert release["release_id"] == "lordchrist-history-cycle-2026-12-v3-archival-live-v1"
    assert release["cycle_id"] == "history-cycle-2026-12-v3-archival"
    assert release["cycle_start_date_moscow"] == "2026-12-28"
    assert tuple(release["scheduled_dates_moscow"]) == DECEMBER_DATES
    assert tuple(release["recurring_scheduled_dates_moscow"]) == DECEMBER_DATES
    assert tuple(aux["planned_dates"]) == DECEMBER_DATES
    assert tuple(post.publication_id for post in queue.posts) == EXPECTED_PUBLICATION_IDS


def test_v2_state_migrates_into_december_successor_with_redated_pending_rows(tmp_path: Path) -> None:
    release, queue, _registry, _profile_path, aux = load_release(DECEMBER_RELEASE_PATH, ROOT)
    planned_dates = tuple(aux["planned_dates"])
    ledger_path = tmp_path / "publication-ledger.json"
    ledger_path.write_text(json.dumps(_legacy_v2_ledger(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    migrated = load_ledger(ledger_path, release, queue, planned_dates)
    assert migrated["release_id"] == release["release_id"]
    assert tuple(row["scheduled_date_moscow"] for row in migrated["entries"].values()) == DECEMBER_DATES
    assert tuple(migrated["entries"]) == EXPECTED_PUBLICATION_IDS
    assert all(row["state"] == "pending" for row in migrated["entries"].values())
    assert migrated["canary_verified_at_utc"] is None

    ledger, active = sync_external_canary(migrated, release, _canary_witness(approved=True))
    assert active is True
    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        DECEMBER_DATES,
        now=datetime(2026, 12, 28, 19, 20, tzinfo=MOSCOW),
    )
    assert decision.active is True
    assert decision.publication_id == EXPECTED_PUBLICATION_IDS[0]

    quiet = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        DECEMBER_DATES,
        now=datetime(2026, 12, 29, 19, 20, tzinfo=MOSCOW),
    )
    assert quiet.active is False
    assert quiet.reason == "no_historical_slot_today"


def test_external_canary_message_1516_does_not_arm_schedule_before_editorial_approval() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    ledger = new_ledger(release, queue, tuple(aux["planned_dates"]))

    ledger, active = sync_external_canary(ledger, release, _canary_witness(approved=False))
    assert active is False
    assert ledger["canary_verified_at_utc"] is None

    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        EXPECTED_DATES,
        now=datetime(2026, 9, 14, 19, 20, tzinfo=MOSCOW),
    )
    assert decision.active is False
    assert decision.reason == "canary_not_verified"

    ledger, active = sync_external_canary(ledger, release, _canary_witness(approved=True))
    assert active is True
    assert ledger["canary_verified_at_utc"] == "2026-09-10T09:00:00+00:00"

    decision = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        EXPECTED_DATES,
        now=datetime(2026, 9, 14, 19, 20, tzinfo=MOSCOW),
    )
    assert decision.active is True
    assert decision.publication_id == EXPECTED_PUBLICATION_IDS[0]
    assert decision.reason == "active_exact_historical_slot"


def test_archival_replenishment_blocks_final_slot_until_successor_is_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    planned = tuple(aux["planned_dates"])
    ledger = new_ledger(release, queue, planned)
    ledger["canary_verified_at_utc"] = "2026-09-10T09:00:00+00:00"
    for index, publication_id in enumerate(EXPECTED_PUBLICATION_IDS[:-1], start=1):
        ledger["entries"][publication_id].update(
            {
                "state": "published",
                "provider_effect": "verified",
                "published_at_utc": f"2026-09-{13 + index:02d}T10:00:00+00:00",
                "message_id": 1600 + index,
                "message_url": f"https://t.me/lordchrist/{1600 + index}",
            }
        )

    blocked = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        planned,
        now=datetime(2026, 9, 30, 19, 20, tzinfo=MOSCOW),
    )
    assert blocked.active is False
    assert blocked.publication_id == EXPECTED_PUBLICATION_IDS[-1]
    assert blocked.reason == "successor_cycle_required_before_exhaustion"

    monkeypatch.setattr(production_core, "successor_cycle_is_bound", lambda *_args, **_kwargs: True)
    unblocked = decide_scheduled(
        ROOT,
        release,
        ledger,
        EXPECTED_PUBLICATION_IDS,
        planned,
        now=datetime(2026, 9, 30, 19, 20, tzinfo=MOSCOW),
    )
    assert unblocked.active is True
    assert unblocked.publication_id == EXPECTED_PUBLICATION_IDS[-1]
    assert unblocked.reason == "active_exact_historical_slot"


def test_external_canary_gate_fails_closed_on_wrong_message_identity() -> None:
    release, queue, _registry, _profile_path, aux = _loaded()
    ledger = new_ledger(release, queue, tuple(aux["planned_dates"]))

    with pytest.raises(ValueError, match="message 1516 evidence"):
        sync_external_canary(ledger, release, _canary_witness(approved=True, message_id=1517))


def test_archival_rollout_reuses_existing_single_writer_without_new_workflow() -> None:
    workflow = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert workflow.count("group: lordchrist-telegram-publisher") == 1
    assert "historical-rich:" in workflow
    assert "production-release-2026-09-cycle-02.json" not in workflow
    assert "production-release-spurgeon-v3-media-canary.json" in workflow
    assert "production-release-2026-09-cycle-02-v3-archival.json" not in workflow
    assert "telegram_historical_production prepare" in workflow
    assert "Persist historical intent before sendRichMessage" in workflow
    assert "Archive exact historical provider outcome before durable result mutation" in workflow


def test_archival_transport_media_verification_and_canary_edge_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx
    from video_channel_manager.telegram_historical_archival_release import (
        is_archival_release_payload,
        load_archival_release,
        verify_transport_media_bytes,
    )

    release, queue, registry, _profile_path, aux = _loaded()
    pub_id = EXPECTED_PUBLICATION_IDS[0]
    records_by_url = {str(rec["raw_url"]): rec for rec in registry.media[pub_id]}

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        rec = records_by_url[str(request.url)]
        local_bytes = (ROOT / str(rec["path"])).read_bytes()
        return httpx.Response(
            200,
            headers={"content-type": str(rec["mime"]), "content-length": str(len(local_bytes))},
            content=local_bytes,
        )

    with httpx.Client(transport=httpx.MockTransport(_ok_handler)) as client:
        proofs = verify_transport_media_bytes(ROOT, release, registry, pub_id, client=client)
    assert len(proofs) == 2
    assert all(item["provider_write_performed"] is False for item in proofs)

    # Failure branches in _verify_remote_record
    for handler, match in [
        (lambda _req: httpx.Response(404, content=b""), "HTTP status differs"),
        (
            lambda _req: httpx.Response(200, headers={"content-type": "text/plain"}, content=b"x"),
            "MIME differs",
        ),
        (
            lambda req: httpx.Response(
                200,
                headers={"content-type": str(records_by_url[str(req.url)]["mime"])},
                content=b"short",
            ),
            "byte identity differs",
        ),
        (
            lambda req: httpx.Response(
                200,
                headers={
                    "content-type": str(records_by_url[str(req.url)]["mime"]),
                    "content-length": "9999999",
                },
                content=(ROOT / str(records_by_url[str(req.url)]["path"])).read_bytes(),
            ),
            "Content-Length differs",
        ),
    ]:
        with httpx.Client(transport=httpx.MockTransport(handler)) as bad_client:
            with pytest.raises(ValueError, match=match):
                verify_transport_media_bytes(ROOT, release, registry, pub_id, client=bad_client)

    with pytest.raises(ValueError, match="exact recurring publication"):
        verify_transport_media_bytes(ROOT, release, registry, "unknown-id")

    # Scheduled legacy bridge detection
    legacy_raw = json.loads(LEGACY_RELEASE_PATH.read_text(encoding="utf-8"))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    assert is_archival_release_payload(legacy_raw) is True
    bridged_release, _, _, _, _ = load_archival_release(LEGACY_RELEASE_PATH, ROOT)
    assert bridged_release["schema_name"] == release["schema_name"]

    # sync_external_canary edge guards
    ledger = new_ledger(release, queue, tuple(aux["planned_dates"]))
    unchanged, armed = sync_external_canary(ledger, release, None)
    assert armed is False and unchanged["canary_verified_at_utc"] is None

    armed_ledger = dict(ledger)
    armed_ledger["canary_verified_at_utc"] = "2026-09-10T09:00:00+00:00"
    with pytest.raises(ValueError, match="external canary ledger is missing"):
        sync_external_canary(armed_ledger, release, None)

    unapproved = _canary_witness(approved=False)
    _, armed_unapproved = sync_external_canary(dict(ledger), release, unapproved)
    assert armed_unapproved is False

    predated = _canary_witness(approved=True)
    predated["canary_editorial_approved_at_utc"] = "2026-09-01T00:00:00+00:00"
    predated["canary_verified_at_utc"] = "2026-09-01T00:00:00+00:00"
    with pytest.raises(ValueError, match="predates transport verification"):
        sync_external_canary(dict(ledger), release, predated)

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{bad", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid archival historical release JSON"):
        load_archival_release(bad_json, ROOT)


def test_expected_cadence_dates_derives_monday_wednesday_saturday_sequence() -> None:
    assert _expected_cadence_dates("2026-12-28", 8) == (
        "2026-12-28",
        "2026-12-30",
        "2027-01-02",
        "2027-01-04",
        "2027-01-06",
        "2027-01-09",
        "2027-01-11",
        "2027-01-13",
    )
    with pytest.raises(ValueError, match="must be an ISO date"):
        _expected_cadence_dates("28-12-2026", 8)
    with pytest.raises(ValueError, match="must start on Monday"):
        _expected_cadence_dates("2026-12-29", 8)


def test_december_archival_ledger_migrates_safely_preserving_bunyan_1678(tmp_path: Path) -> None:
    release, queue, _registry, _profile_path, aux = load_release(DECEMBER_RELEASE_PATH, ROOT)
    pre_rewrite_sha = "sha256:55d5a5754f051401fe6c7c03069ab6bce954d4578ce8b0ec2b2ddb6984c0217f"
    entries: dict[str, object] = {
        EXPECTED_PUBLICATION_IDS[0]: {
            "publication_id": EXPECTED_PUBLICATION_IDS[0],
            "sequence": 1,
            "scheduled_date_moscow": DECEMBER_DATES[0],
            "state": "published",
            "provider_effect": "verified",
            "dispatch_mode": "scheduled",
            "workflow_run_id": "52348155683",
            "workflow_run_attempt": "1",
            "github_sha": "5090727a8f6fb979428a9f7daba2b348c9726563",
            "document_sha256": "sha256:0808f7049fe598db150eb3b65dd9ba18ffdd28140758a77ab9480fbbc162c165",
            "intent_created_at_utc": "2026-12-28T17:44:57.668076+00:00",
            "published_at_utc": "2026-12-28T17:45:04.100548+00:00",
            "message_id": 1678,
            "message_url": "https://t.me/lordchrist/1678",
            "error": None,
        }
    }
    for index, (publication_id, scheduled_date) in enumerate(
        zip(EXPECTED_PUBLICATION_IDS[1:], DECEMBER_DATES[1:], strict=True),
        start=2,
    ):
        entries[publication_id] = {
            "publication_id": publication_id,
            "sequence": index,
            "scheduled_date_moscow": scheduled_date,
            "state": "pending",
            "provider_effect": "impossible",
            "dispatch_mode": None,
            "workflow_run_id": None,
            "workflow_run_attempt": None,
            "github_sha": None,
            "document_sha256": None,
            "intent_created_at_utc": None,
            "published_at_utc": None,
            "message_id": None,
            "message_url": None,
            "error": None,
        }

    successor_manifest = (
        ROOT / "content/telegram/lordchrist/historical-editorial/v1/cycles/2027-02-archival-successor/manifest.json"
    )
    from video_channel_manager.telegram_historical_bundle import materialize_historical_bundle

    manifest, s_queue, s_reg, s_theo = materialize_historical_bundle(successor_manifest, repo_root=ROOT)
    ledger_payload = {
        "schema_name": "video-channel-manager.telegram-historical-production-ledger",
        "schema_version": 1,
        "release_id": release["release_id"],
        "release_sha256": pre_rewrite_sha,
        "owning_issue": 561,
        "project_key": "lord-god-strength",
        "channel_username": "@lordchrist",
        "cycle_id": release["cycle_id"],
        "canary_publication_id": release["canary_publication_id"],
        "canary_verified_at_utc": "2026-09-10T11:42:41+00:00",
        "successor_cycle_binding": {
            "schema_name": "video-channel-manager.telegram-historical-successor-cycle-binding",
            "schema_version": 1,
            "current_release_id": release["release_id"],
            "current_release_sha256": pre_rewrite_sha,
            "current_cycle_id": release["cycle_id"],
            "successor_cycle_id": manifest.cycle_id,
            "successor_manifest_path": (
                "content/telegram/lordchrist/historical-editorial/v1/cycles/2027-02-archival-successor/manifest.json"
            ),
            "successor_manifest_git_blob_sha": production_core._blob(successor_manifest.read_bytes()),
            "successor_queue_sha256": s_queue.digest,
            "successor_source_registry_sha256": s_reg.digest,
            "successor_theology_profile_sha256": s_theo.digest,
            "verified_at_utc": "2026-12-28T17:17:54.361768+00:00",
            "verified_by": "test",
            "provider_write_performed": False,
        },
        "entries": entries,
    }
    ledger_path = tmp_path / "publication-ledger.json"
    ledger_path.write_text(json.dumps(ledger_payload, ensure_ascii=False, indent=2), encoding="utf-8")

    migrated = load_ledger(ledger_path, release, queue, tuple(aux["planned_dates"]))
    assert migrated["release_sha256"] == production_core.release_digest(release)
    assert migrated["successor_cycle_binding"]["current_release_sha256"] == production_core.release_digest(release)
    assert migrated["entries"][EXPECTED_PUBLICATION_IDS[0]]["message_id"] == 1678
    assert migrated["entries"][EXPECTED_PUBLICATION_IDS[0]]["state"] == "published"

    decision = decide_scheduled(
        ROOT,
        release,
        migrated,
        EXPECTED_PUBLICATION_IDS,
        tuple(aux["planned_dates"]),
        now=datetime(2026, 12, 30, 19, 30, tzinfo=MOSCOW),
    )
    assert decision.active is True
    assert decision.publication_id == EXPECTED_PUBLICATION_IDS[1]

    # Fail closed if a pending slot was already mutated
    ledger_payload["entries"][EXPECTED_PUBLICATION_IDS[1]]["state"] = "publishing"
    ledger_path.write_text(json.dumps(ledger_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="no longer safely migratable"):
        load_ledger(ledger_path, release, queue, tuple(aux["planned_dates"]))


def test_rewritten_archival_posts_2_to_8_have_clean_russian_prose() -> None:
    import re

    release, queue, registry, profile_path, aux = load_release(DECEMBER_RELEASE_PATH, ROOT)
    forbidden = (
        "v3",
        "V3",
        "новый текст",
        "новом тексте",
        "прежняя формула",
        "мы не утверждаем",
        "direct_quote",
        "evidence_boundary",
    )
    for post in queue.posts:
        _doc, render = build_document(
            ROOT,
            release,
            queue,
            registry,
            profile_path,
            aux["target_binding_path"],
            post.publication_id,
        )
        # Body text before collapsed sources block, stripping internal [media:img-...] placeholder tokens
        body_text = re.sub(r"\[[^\]]*img-[^\]]+\]", "", render.visible_text.rsplit("Источники", 1)[0])
        for token in forbidden:
            assert token not in body_text, f"{post.publication_id} leaked {token!r}"
        expected_refs = f"Писание: {', '.join(post.theology_review.scripture_refs)}"
        assert expected_refs in body_text, f"{post.publication_id} missing scripture refs"
