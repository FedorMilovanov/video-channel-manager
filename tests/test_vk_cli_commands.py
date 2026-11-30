from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from typer.testing import CliRunner

import video_channel_manager.cli.vk as vk_cli
from video_channel_manager.platforms.vk import (
    VkAccessToken,
    VkAccount,
    VkCommunityIdentity,
    VkTokenStore,
    VkUserIdentity,
    milovi_issue323_continue,
    milovi_school_wall_publisher,
)
from video_channel_manager.platforms.vk.milovi_issue323_status_probe import MiloviStatusProbeBlocked

runner = CliRunner()


def _fake_settings(data_dir: Path) -> SimpleNamespace:
    return SimpleNamespace(data_dir=data_dir, vk_api_version="5.199")


class _FakeAuditPackage:
    def __init__(self, channel_id: str = "60805374") -> None:
        self.channel = SimpleNamespace(ref=SimpleNamespace(channel_id=channel_id))
        self.videos = [SimpleNamespace(id="v1"), SimpleNamespace(id="v2")]
        self.collections = [
            SimpleNamespace(metadata={"is_system": True}),
            SimpleNamespace(metadata={"is_system": False}),
        ]
        self.memberships = [SimpleNamespace(id="m1")]

    def model_dump_json(self, indent: int = 2) -> str:
        return json.dumps(
            {
                "channel_id": self.channel.ref.channel_id,
                "video_count": len(self.videos),
                "collection_count": len(self.collections),
            },
            indent=indent,
        )


def test_vk_accounts_handles_empty_populated_and_corrupted_registry(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vk_cli, "get_settings", lambda: _fake_settings(tmp_path))

    empty = runner.invoke(vk_cli.vk_app, ["accounts"])
    assert empty.exit_code == 0, empty.output
    assert "No VK accounts are registered" in empty.output

    store = VkTokenStore(tmp_path)
    alias = "reviewed-operator"
    store.save_token(alias, VkAccessToken(access_token="offline-synthetic-token"))
    store.save_account(
        VkAccount(
            alias=alias,
            token_file=str(store.token_path(alias)),
            user=VkUserIdentity(user_id=101, display_name="Operator User", screen_name="operator"),
            communities=[
                VkCommunityIdentity(
                    community_id=60805374,
                    title="Lord God Strength",
                    screen_name="thelordgodismystrength",
                    url="https://vk.com/thelordgodismystrength",
                )
            ],
            updated_at=datetime(2026, 11, 30, 12, 0, tzinfo=UTC),
        )
    )

    populated = runner.invoke(vk_cli.vk_app, ["accounts"])
    assert populated.exit_code == 0, populated.output
    assert "VK user-token accounts" in populated.output
    assert "present" in populated.output
    assert "Operator User" in populated.output
    assert "Lord God" in populated.output

    monkeypatch.setattr(
        VkTokenStore,
        "list_accounts",
        lambda _self: (_ for _ in ()).throw(ValueError("corrupted account registry")),
    )
    corrupted = runner.invoke(vk_cli.vk_app, ["accounts"])
    assert corrupted.exit_code == 2
    assert "Cannot read VK account registry" in corrupted.output


def test_vk_communities_lists_and_persists_managed_records(monkeypatch: Any, tmp_path: Path) -> None:
    store = VkTokenStore(tmp_path)
    alias = "reviewed-operator"
    user = VkUserIdentity(user_id=202, display_name="Operator", screen_name="op")
    community = VkCommunityIdentity(
        community_id=60805374,
        title="Lord God Strength",
        screen_name="thelordgodismystrength",
        url="https://vk.com/thelordgodismystrength",
    )

    class _FakeClient:
        def __init__(self, items: list[VkCommunityIdentity]) -> None:
            self._items = items

        def get_current_user(self) -> VkUserIdentity:
            return user

        def list_managed_communities(self) -> list[VkCommunityIdentity]:
            return self._items

    monkeypatch.setattr(vk_cli, "_components", lambda _account: (store, _FakeClient([community])))
    ok = runner.invoke(vk_cli.vk_app, ["communities", "--account", alias])
    assert ok.exit_code == 0, ok.output
    assert "Lord God Strength" in ok.output
    assert "60805374" in ok.output
    assert [item.alias for item in store.list_accounts()] == [alias]

    monkeypatch.setattr(vk_cli, "_components", lambda _account: (store, _FakeClient([])))
    empty = runner.invoke(vk_cli.vk_app, ["communities", "--account", alias])
    assert empty.exit_code == 0, empty.output
    assert "No managed communities were returned." in empty.output

    def _broken_components(_account: str) -> Any:
        raise ValueError("offline token failure")

    monkeypatch.setattr(vk_cli, "_components", _broken_components)
    failed = runner.invoke(vk_cli.vk_app, ["communities", "--account", alias])
    assert failed.exit_code == 2
    assert "Cannot read VK communities" in failed.output


def test_vk_scan_exports_audit_package_and_validates_ambiguous_community(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vk_cli, "get_settings", lambda: _fake_settings(tmp_path))
    store = VkTokenStore(tmp_path)
    single_community = VkCommunityIdentity(
        community_id=60805374,
        title="Lord God Strength",
        screen_name="thelordgodismystrength",
        url="https://vk.com/thelordgodismystrength",
    )

    class _FakeClient:
        def __init__(self, communities: list[VkCommunityIdentity]) -> None:
            self._communities = communities

        def list_managed_communities(self) -> list[VkCommunityIdentity]:
            return self._communities

    class _FakeInventoryService:
        def __init__(self, _client: Any) -> None:
            pass

        def build_audit_package(self, community: str) -> _FakeAuditPackage:
            return _FakeAuditPackage(channel_id=community)

    monkeypatch.setattr(vk_cli, "VkInventoryService", _FakeInventoryService)
    monkeypatch.setattr(vk_cli, "_components", lambda _account: (store, _FakeClient([single_community])))

    auto_out = runner.invoke(vk_cli.vk_app, ["scan", "--account", "reviewed-operator"])
    assert auto_out.exit_code == 0, auto_out.output
    assert "Exported AuditPackage ->" in auto_out.output
    assert "Videos: 2 | Albums: 2 (1 system) | Memberships: 1" in auto_out.output
    exported_files = list((tmp_path / "exports").glob("vk-reviewed-operator-60805374-*.json"))
    assert len(exported_files) == 1

    monkeypatch.setattr(vk_cli, "_components", lambda _account: (store, _FakeClient([])))
    ambiguous = runner.invoke(vk_cli.vk_app, ["scan", "--account", "reviewed-operator"])
    assert ambiguous.exit_code == 2
    assert "VK scan failed:" in ambiguous.output
    assert "Specify --community" in ambiguous.output


def test_vk_clips_scan_and_owner_probe_export_snapshots_and_warnings(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vk_cli, "get_settings", lambda: _fake_settings(tmp_path))
    store = VkTokenStore(tmp_path)
    monkeypatch.setattr(vk_cli, "_components", lambda _account: (store, object()))
    monkeypatch.setattr(vk_cli, "VkApiClient", lambda **_kwargs: object())

    monkeypatch.setattr(
        vk_cli,
        "build_vk_clips_audit_snapshot",
        lambda *_args, **_kwargs: {
            "project_key": "lord-god-strength",
            "coverage": {
                "search_candidate_count": 4,
                "clip_count": 2,
                "filter_noise_count": 1,
                "required_remote_ids_returned_non_clip": ["-60805374_1"],
                "required_remote_ids_missing_from_search": ["-60805374_2"],
            },
        },
    )
    clips_out = tmp_path / "clips-scan.json"
    clips_result = runner.invoke(
        vk_cli.vk_app,
        [
            "clips-scan",
            "--project",
            "lord-god-strength",
            "--community",
            "60805374",
            "--owner-id",
            "-60805374",
            "--account",
            "reviewed-operator",
            "--require-remote-id",
            "-60805374_1",
            "--output",
            str(clips_out),
        ],
    )
    assert clips_result.exit_code == 0, clips_result.output
    assert clips_out.is_file()
    normalized_clips_out = " ".join(clips_result.output.split())
    assert "Exported VK short-filter discovery snapshot ->" in normalized_clips_out
    assert "not as type=short_video" in normalized_clips_out
    assert "absent from the bounded short-filter search" in normalized_clips_out

    monkeypatch.setattr(
        vk_cli,
        "build_vk_owner_clips_probe_snapshot",
        lambda *_args, **_kwargs: {
            "project_key": "lord-god-strength",
            "provider_probe": {
                "status": "provider_error",
                "provider_reported_total": 0,
                "retrieved_raw_item_count": 0,
            },
            "coverage": {
                "clip_count": 0,
                "required_remote_ids_missing_from_probe": ["-60805374_9"],
            },
        },
    )
    probe_result = runner.invoke(
        vk_cli.vk_app,
        [
            "clips-owner-probe",
            "--project",
            "lord-god-strength",
            "--community",
            "60805374",
            "--owner-id",
            "-60805374",
            "--account",
            "reviewed-operator",
        ],
    )
    assert probe_result.exit_code == 0, probe_result.output
    normalized_probe_out = " ".join(probe_result.output.split())
    assert "Exported VK owner Clips experimental probe ->" in normalized_probe_out
    assert "undocumented owner endpoint returned an error" in normalized_probe_out
    assert "absent from this experimental endpoint response" in normalized_probe_out

    monkeypatch.setattr(
        vk_cli,
        "build_vk_clips_audit_snapshot",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("invalid owner id")),
    )
    clips_err = runner.invoke(
        vk_cli.vk_app,
        [
            "clips-scan",
            "--project",
            "lord-god-strength",
            "--community",
            "60805374",
            "--owner-id",
            "-60805374",
            "--account",
            "reviewed-operator",
        ],
    )
    assert clips_err.exit_code == 2
    assert "VK Clips scan failed:" in clips_err.output

    monkeypatch.setattr(
        vk_cli,
        "build_vk_owner_clips_probe_snapshot",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(ValueError("probe blocked")),
    )
    probe_err = runner.invoke(
        vk_cli.vk_app,
        [
            "clips-owner-probe",
            "--project",
            "lord-god-strength",
            "--community",
            "60805374",
            "--owner-id",
            "-60805374",
            "--account",
            "reviewed-operator",
        ],
    )
    assert probe_err.exit_code == 2
    assert "VK owner Clips probe failed before evidence export:" in probe_err.output


def test_vk_community_key_capabilities_validates_binding_and_wall_scope(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vk_cli, "get_settings", lambda: _fake_settings(tmp_path))
    store = VkTokenStore(tmp_path)
    alias = "vk-lord-god-community-key"
    store.save_token(alias, VkAccessToken(access_token="offline-synthetic-community-key"))

    closed: list[bool] = []

    class _FakeCommunityClient:
        def __init__(self, *, mask: int, perms: tuple[str, ...], channel_id: str) -> None:
            self._mask = mask
            self._perms = perms
            self._channel_id = channel_id

        def get_community_token_permissions(self) -> tuple[int, tuple[str, ...]]:
            return self._mask, self._perms

        def get_community(self, _community: int) -> Any:
            return SimpleNamespace(title="Lord God Strength", ref=SimpleNamespace(channel_id=self._channel_id))

        def close(self) -> None:
            closed.append(True)

    monkeypatch.setattr(
        vk_cli,
        "VkApiClient",
        lambda **_kwargs: _FakeCommunityClient(mask=8192, perms=("wall",), channel_id="60805374"),
    )
    ok = runner.invoke(
        vk_cli.vk_app,
        ["community-key-capabilities", "--community", "60805374", "--account", alias],
    )
    assert ok.exit_code == 0, ok.output
    normalized_ok = " ".join(ok.output.split())
    assert "VK community key capabilities" in normalized_ok
    assert "Provider writes: 0." in normalized_ok
    assert closed == [True]

    monkeypatch.setattr(
        vk_cli,
        "VkApiClient",
        lambda **_kwargs: _FakeCommunityClient(mask=0, perms=(), channel_id="60805374"),
    )
    missing_wall = runner.invoke(
        vk_cli.vk_app,
        ["community-key-capabilities", "--community", "60805374", "--account", alias],
    )
    assert missing_wall.exit_code == 2
    assert "missing the required 'wall' permission" in " ".join(missing_wall.output.split())

    monkeypatch.setattr(
        vk_cli,
        "VkApiClient",
        lambda **_kwargs: _FakeCommunityClient(mask=8192, perms=("wall",), channel_id="999999"),
    )
    wrong_comm = runner.invoke(
        vk_cli.vk_app,
        ["community-key-capabilities", "--community", "60805374", "--account", alias],
    )
    assert wrong_comm.exit_code == 2
    assert "does not belong to the requested community" in " ".join(wrong_comm.output.split())

    bad_comm = runner.invoke(
        vk_cli.vk_app,
        ["community-key-capabilities", "--community", "0", "--account", alias],
    )
    assert bad_comm.exit_code != 0


def test_vk_milovi_school_postponed_canary_preview_apply_and_blocked(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(vk_cli, "get_settings", lambda: _fake_settings(tmp_path))
    preview_path = tmp_path / "preview.json"
    editorial_path = tmp_path / "editorial.json"
    journal_path = tmp_path / "journal.json"

    monkeypatch.setattr(
        milovi_school_wall_publisher,
        "load_canary_preview",
        lambda **_kwargs: {
            "community_id": 227203241,
            "source_article_id": "art-01",
            "publish_at_msk": "2026-11-30T10:00:00+03:00",
        },
    )
    preview_only = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-school-postponed-canary",
            "--preview-path",
            str(preview_path),
            "--editorial-path",
            str(editorial_path),
            "--journal-path",
            str(journal_path),
        ],
    )
    assert preview_only.exit_code == 0, preview_only.output
    assert "Milovi Cake editorial canary only" in preview_only.output
    assert "provider writes=0" in preview_only.output

    monkeypatch.setattr(
        milovi_school_wall_publisher,
        "schedule_canary_once",
        lambda **_kwargs: {"post_id": 777, "state": "scheduled"},
    )
    applied = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-school-postponed-canary",
            "--preview-path",
            str(preview_path),
            "--editorial-path",
            str(editorial_path),
            "--journal-path",
            str(journal_path),
            "--data-dir",
            str(tmp_path),
            "--apply",
            "--confirmation",
            "exact-confirmation",
            "--admin-queue-witness",
            "exact-witness",
        ],
    )
    assert applied.exit_code == 0, applied.output
    assert "Milovi VK one-shot acknowledged: post_id=777; state=scheduled" in applied.output

    def _blocked(**_kwargs: Any) -> dict[str, Any]:
        raise milovi_school_wall_publisher.MiloviCanaryBlocked("witness mismatch")

    monkeypatch.setattr(milovi_school_wall_publisher, "schedule_canary_once", _blocked)
    blocked = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-school-postponed-canary",
            "--preview-path",
            str(preview_path),
            "--editorial-path",
            str(editorial_path),
            "--journal-path",
            str(journal_path),
            "--apply",
        ],
    )
    assert blocked.exit_code == 2
    assert "Milovi Cake VK canary blocked; never retry blindly:" in blocked.output


def test_vk_milovi_323_continue_reports_success_non_terminal_and_blocked(monkeypatch: Any, tmp_path: Path) -> None:
    spec = tmp_path / "spec.json"
    promo_journal = tmp_path / "promo-journal.json"
    out = tmp_path / "continue-out.json"

    monkeypatch.setattr(
        milovi_issue323_continue,
        "run_issue_323_continue",
        lambda **_kwargs: {
            "continuation_status": "ready_for_digest_confirmation",
            "promotion_preflight": {"expected_provider_writes": 1},
            "preflight_digest_confirmed": False,
            "provider_dispatch_confirmed": False,
            "provider_writes_executed": 0,
            "promotion_preflight_digest": "a" * 64,
            "provider_dispatch_confirmation_digest": None,
        },
    )
    ready = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-323-continue",
            "--promotion-spec",
            str(spec),
            "--promotion-journal",
            str(promo_journal),
            "--output",
            str(out),
        ],
    )
    assert ready.exit_code == 0, ready.output
    assert "Milovi #323 continuation: ready_for_digest_confirmation" in ready.output
    assert "provider-writes-executed=0" in ready.output

    monkeypatch.setattr(
        milovi_issue323_continue,
        "run_issue_323_continue",
        lambda **_kwargs: {
            "continuation_status": "journal_initialization_required",
            "promotion_preflight": None,
            "preflight_digest_confirmed": False,
            "provider_dispatch_confirmed": False,
            "provider_writes_executed": 0,
            "promotion_preflight_digest": None,
            "provider_dispatch_confirmation_digest": None,
        },
    )
    halted = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-323-continue",
            "--promotion-spec",
            str(spec),
            "--promotion-journal",
            str(promo_journal),
            "--output",
            str(out),
        ],
    )
    assert halted.exit_code == 3
    assert "journal_initialization_required" in halted.output

    monkeypatch.setattr(
        milovi_issue323_continue,
        "run_issue_323_continue",
        lambda **_kwargs: (_ for _ in ()).throw(MiloviStatusProbeBlocked("live state mismatch")),
    )
    blocked = runner.invoke(
        vk_cli.vk_app,
        [
            "milovi-323-continue",
            "--promotion-spec",
            str(spec),
            "--promotion-journal",
            str(promo_journal),
        ],
    )
    assert blocked.exit_code == 3
    assert "STOP: MiloviStatusProbeBlocked" in blocked.output
