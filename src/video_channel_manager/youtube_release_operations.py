from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from video_channel_manager.youtube_release_plan import (
    build_release_plan,
    load_json_object,
    validate_absence_evidence,
    validate_release_plan,
)
from video_channel_manager.youtube_release_state import (
    build_release_state,
    child_by_id,
    mark_existing_target_absent,
    mark_existing_target_adopted,
    next_release_child,
    prepare_child,
    transition_child,
    validate_release_state,
)
from video_channel_manager.youtube_stable_state import (
    read_json,
    stable_key_mutation_lock,
    write_json_atomic,
    write_new_json,
)
from video_channel_manager.youtube_upload_plan import (
    JOURNAL_SCHEMA,
    JOURNAL_VERSION,
    UploadPlanError,
    adopted_journal,
    canonical_sha256,
    journal_path,
    require_adoption_allowed,
    validate_intent,
    validate_journal,
    validate_live_state_evidence,
)


class ReadOnlyVideo(Protocol):
    title: str
    privacy_status: str | None
    revision: str
    ref: Any


class ReadOnlyYouTubeClient(Protocol):
    def get_video(self, video_id: str) -> ReadOnlyVideo: ...

    def close(self) -> None: ...


def build_readonly_client(account_alias: str) -> ReadOnlyYouTubeClient:
    """Load OAuth material only after the caller proves canonical project identity."""

    from video_channel_manager.config import get_settings
    from video_channel_manager.platforms.youtube import (
        InstalledClientConfig,
        TokenStore,
        YouTubeApiClient,
    )

    settings = get_settings()
    config = InstalledClientConfig.from_file(settings.youtube_client_secret_file)
    store = TokenStore(settings.data_dir)
    return YouTubeApiClient(
        client_config=config,
        token_store=store,
        account_alias=account_alias,
    )


def verify_remote_against_evidence(
    *,
    evidence: dict[str, Any],
    remote: ReadOnlyVideo,
) -> None:
    video = evidence.get("video")
    if not isinstance(video, dict):
        raise UploadPlanError("Live-state evidence video object is required.")
    expected_title = video.get("title")
    if isinstance(expected_title, str) and expected_title and remote.title != expected_title:
        raise UploadPlanError("Provider video title does not match immutable live-state evidence.")
    expected_privacy = video.get("privacy_status")
    if isinstance(expected_privacy, str) and expected_privacy and remote.privacy_status != expected_privacy:
        raise UploadPlanError(
            f"Provider privacy mismatch: evidence={expected_privacy} provider={remote.privacy_status}."
        )


def adopt_existing(
    args: argparse.Namespace,
    *,
    client_builder: Callable[[str], ReadOnlyYouTubeClient] = build_readonly_client,
) -> int:
    evidence_path = Path(args.evidence).resolve()
    data_dir = Path(args.data_dir).resolve()
    output = Path(args.output).resolve()
    if output.exists():
        raise UploadPlanError(f"Refusing to overwrite immutable adoption evidence: {output}")

    evidence = read_json(evidence_path)
    identity = validate_live_state_evidence(evidence)
    # Canonical identity is proven above before client/config/token material is loaded.
    client = client_builder(identity["account_alias"])
    try:
        remote = client.get_video(identity["video_id"])
    finally:
        client.close()
    if remote.ref.channel_id != identity["target_channel_id"]:
        raise UploadPlanError(
            f"Provider channel mismatch: expected {identity['target_channel_id']} got {remote.ref.channel_id}."
        )
    if remote.ref.remote_id != identity["video_id"]:
        raise UploadPlanError(f"Provider video mismatch: expected {identity['video_id']} got {remote.ref.remote_id}.")
    verify_remote_against_evidence(evidence=evidence, remote=remote)

    proposed = adopted_journal(
        evidence,
        remote_video_id=remote.ref.remote_id,
        remote_channel_id=remote.ref.channel_id,
        remote_revision=remote.revision,
    )
    stable_journal = journal_path(data_dir, identity["upload_key_sha256"])
    with stable_key_mutation_lock(stable_journal):
        current = read_json(stable_journal) if stable_journal.is_file() else None
        write_needed = require_adoption_allowed(current, proposed=proposed)
        if write_needed:
            write_json_atomic(stable_journal, proposed)
            durable = proposed
        else:
            if current is None:
                raise UploadPlanError("Idempotent adoption unexpectedly lacks an existing durable journal.")
            durable = current

    result = {
        "schema_name": "video-manager.youtube-existing-target-adoption-result",
        "schema_version": 2,
        "project_key": identity["project_key"],
        "account_alias": identity["account_alias"],
        "target_channel_id": identity["target_channel_id"],
        "media_sha256": identity["media_sha256"],
        "upload_key_sha256": identity["upload_key_sha256"],
        "remote_video_id": remote.ref.remote_id,
        "remote_revision": remote.revision,
        "source_evidence_sha256": canonical_sha256(evidence),
        "journal_sha256": canonical_sha256(durable),
        "journal_path": str(stable_journal),
        "provider_reads": 1,
        "provider_writes": 0,
        "provider_effect": "verified",
        "adopted_existing_target": True,
        "journal_write_performed": write_needed,
    }
    write_new_json(output, result)
    print("YOUTUBE EXISTING TARGET ADOPTED — READ ONLY; PROVIDER WRITES 0.")
    print(f"Video ID: {remote.ref.remote_id}")
    print(f"Stable upload key: {identity['upload_key_sha256']}")
    print(f"Journal: {stable_journal}")
    return 0


def prepare_plan(args: argparse.Namespace) -> int:
    intent = read_json(Path(args.intent).resolve())
    validate_intent(intent)
    comment: str | None = None
    if args.comment_file:
        comment = Path(args.comment_file).resolve().read_text(encoding="utf-8")
    plan = build_release_plan(
        intent,
        thumbnail_path=Path(args.thumbnail).resolve() if args.thumbnail else None,
        playlist_ids=list(args.playlist or []),
        final_privacy_status=args.final_privacy,
        top_level_comment=comment,
        manual_pin_evidence_required=bool(args.manual_pin),
    )
    output = Path(args.output).resolve()
    write_new_json(output, plan)
    print("YOUTUBE RELEASE PLAN READY — LOCAL/PROVIDER-INERT.")
    print(f"Release plan SHA: {plan['release_plan_sha256']}")
    return 0


def release_from_journal(
    journal: dict[str, Any],
    *,
    plan: dict[str, Any],
) -> dict[str, Any]:
    release = journal.get("release")
    if not isinstance(release, dict):
        raise UploadPlanError("Stable journal has no initialized release state.")
    validate_release_state(release)
    if release.get("release_plan_sha256") != plan.get("release_plan_sha256"):
        raise UploadPlanError("Release state does not bind the exact release plan.")
    if release.get("upload_key_sha256") != plan.get("upload_key_sha256"):
        raise UploadPlanError("Release state stable identity differs from release plan.")
    return release


def video_id_from_release(journal: dict[str, Any], release: dict[str, Any]) -> str:
    upload = child_by_id(release, "upload")
    value = str(upload.get("remote_id") or journal.get("remote_video_id") or "").strip()
    if not value:
        raise UploadPlanError("Release has no verified provider video ID yet.")
    return value


def persist_release(
    stable_journal: Path,
    journal: dict[str, Any],
    release: dict[str, Any],
) -> None:
    journal["release"] = release
    write_json_atomic(stable_journal, journal)


def initialize_release(args: argparse.Namespace) -> int:
    plan = load_json_object(Path(args.plan).resolve())
    validate_release_plan(plan, verify_files=False)
    stable_journal = journal_path(
        Path(args.data_dir).resolve(),
        str(plan["upload_key_sha256"]),
    )
    output = Path(args.output).resolve()
    if output.exists():
        raise UploadPlanError(f"Refusing to overwrite immutable release initialization evidence: {output}")

    with stable_key_mutation_lock(stable_journal):
        if not stable_journal.is_file():
            raise UploadPlanError("Release initialization requires an existing planned or adopted stable journal.")
        journal = read_json(stable_journal)
        existing_release = journal.get("release")
        if isinstance(existing_release, dict):
            validate_release_state(existing_release)
            if existing_release.get("release_plan_sha256") != plan["release_plan_sha256"]:
                raise UploadPlanError("Stable journal already contains a different immutable release plan.")
            release = existing_release
            absence_sha = journal.get("release_absence_evidence_sha256")
        else:
            release = build_release_state(
                upload_key_sha256=str(plan["upload_key_sha256"]),
                release_plan_sha256=str(plan["release_plan_sha256"]),
                playlist_ids=[str(item) for item in plan["playlist_ids"]],
            )
            if journal.get("adopted_existing_target") is True and journal.get("provider_effect") == "verified":
                remote_video_id = str(journal.get("remote_video_id") or "")
                remote_revision = str(journal.get("remote_revision") or "")
                if not remote_video_id or not remote_revision:
                    raise UploadPlanError("Adopted stable journal lacks exact remote video/revision evidence.")
                release = mark_existing_target_adopted(
                    release,
                    video_id=remote_video_id,
                    remote_revision=remote_revision,
                    evidence={"adopted_journal_sha256": canonical_sha256(journal)},
                )
                absence_sha = None
            else:
                if not args.intent or not args.absence_evidence:
                    raise UploadPlanError(
                        "New upload initialization requires --intent and exact reviewed --absence-evidence."
                    )
                intent = read_json(Path(args.intent).resolve())
                validate_intent(intent)
                validate_journal(journal, intent=intent)
                if plan.get("source_intent_sha256") != intent.get("intent_sha256"):
                    raise UploadPlanError("Release plan does not bind the exact planned upload intent.")
                validate_release_plan(plan, verify_files=True)
                absence = read_json(Path(args.absence_evidence).resolve())
                absence_sha = validate_absence_evidence(absence, plan=plan)
                release = mark_existing_target_absent(release, evidence=absence)
            journal["release"] = release
            journal["release_plan_sha256"] = plan["release_plan_sha256"]
            journal["release_absence_evidence_sha256"] = absence_sha
            write_json_atomic(stable_journal, journal)

    result = {
        "schema_name": "video-manager.youtube-release-initialization-result",
        "schema_version": 1,
        "upload_key_sha256": plan["upload_key_sha256"],
        "release_plan_sha256": plan["release_plan_sha256"],
        "release_state_sha256": canonical_sha256(release),
        "existing_target_mode": ("adopted" if journal.get("adopted_existing_target") else "confirmed_absent"),
        "existing_target_absence_evidence_sha256": absence_sha,
        "provider_writes": 0,
        "journal_path": str(stable_journal),
    }
    write_new_json(output, result)
    print("YOUTUBE RELEASE STATE INITIALIZED — PROVIDER WRITES 0.")
    return 0


def record_manual_evidence(args: argparse.Namespace) -> int:
    plan = load_json_object(Path(args.plan).resolve())
    validate_release_plan(plan, verify_files=False)
    stable_journal = journal_path(
        Path(args.data_dir).resolve(),
        str(plan["upload_key_sha256"]),
    )
    evidence = load_json_object(Path(args.evidence).resolve())
    child_id = str(args.child)
    if child_id not in {"manual-pin-evidence", "metadata-status", "thumbnail"}:
        raise UploadPlanError(f"Manual evidence is not allowed for release child {child_id}.")
    if evidence.get("release_plan_sha256") != plan["release_plan_sha256"]:
        raise UploadPlanError("Manual evidence does not bind the exact release plan.")
    if evidence.get("child_id") != child_id or evidence.get("provider_effect") != "verified":
        raise UploadPlanError("Manual evidence must bind the exact child with provider_effect=verified.")
    if not str(evidence.get("reviewed_by") or "").strip() or not str(evidence.get("reviewed_at") or "").strip():
        raise UploadPlanError("Manual evidence requires reviewed_by and reviewed_at.")

    with stable_key_mutation_lock(stable_journal):
        journal = read_json(stable_journal)
        release = release_from_journal(journal, plan=plan)
        child = child_by_id(release, child_id)
        video_id = video_id_from_release(journal, release)
        if child_id == "metadata-status":
            if (
                not isinstance(plan.get("initial_status"), dict)
                or plan["initial_status"].get("containsSyntheticMedia") is not True
            ):
                raise UploadPlanError(
                    "Manual metadata-status evidence requires a plan with containsSyntheticMedia=true."
                )
            if not isinstance(video_id, str) or not video_id.strip() or evidence.get("remote_id") != video_id:
                raise UploadPlanError("Manual metadata-status evidence must bind the exact adopted video ID.")
            existing_target = child_by_id(release, "existing-target")
            if (
                journal.get("adopted_existing_target") is not True
                or journal.get("state") != "verified"
                or journal.get("provider_effect") != "verified"
                or journal.get("remote_video_id") != video_id
                or existing_target.get("provider_effect") != "verified"
                or existing_target.get("remote_id") != video_id
            ):
                raise UploadPlanError(
                    "Manual metadata-status evidence is allowed only for a verified adopted existing target."
                )
            if child.get("provider_effect") != "may_exist" or child.get("remote_id") != video_id:
                raise UploadPlanError(
                    "Manual metadata-status evidence requires a prior unresolved provider update for the exact video."
                )
            runtime = child.get("runtime")
            if not isinstance(runtime, dict) or runtime.get("accepted_response") is not True:
                raise UploadPlanError(
                    "Manual metadata-status evidence requires a previously accepted provider update response."
                )
            metadata_readback = runtime.get("metadata_readback")
            metadata_write_response = runtime.get("metadata_write_response")
            if not isinstance(metadata_readback, dict) or not isinstance(metadata_write_response, dict):
                raise UploadPlanError("Manual metadata-status evidence requires a saved independent metadata readback.")
            write_response_actual = metadata_write_response.get("actual")
            write_response_verdict = metadata_write_response.get("verdict")
            if (
                metadata_write_response.get("expected") is not True
                or (write_response_actual is not None and type(write_response_actual) is not bool)
                or write_response_actual is False
                or write_response_verdict == "mismatch"
                or (write_response_actual is True and write_response_verdict != "verified")
                or (write_response_actual is None and write_response_verdict != "unobserved")
            ):
                raise UploadPlanError(
                    "Manual metadata-status evidence cannot override a contradictory synthetic disclosure write response."
                )
            readback_sha256 = metadata_readback.get("provider_readback_sha256")
            if (
                metadata_readback.get("video_id") != video_id
                or metadata_readback.get("fields_match") is not True
                or metadata_readback.get("self_declared_made_for_kids_match") is not True
                or metadata_readback.get("contains_synthetic_media_verdict") != "unobserved"
                or metadata_readback.get("contains_synthetic_media_actual") is not None
                or not isinstance(readback_sha256, str)
                or not readback_sha256.startswith("sha256:")
                or len(readback_sha256) != 71
                or any(character not in "0123456789abcdef" for character in readback_sha256[7:])
                or evidence.get("provider_readback_sha256") != readback_sha256
            ):
                raise UploadPlanError(
                    "Manual metadata-status evidence can resolve only an unobserved synthetic field after all other "
                    "metadata fields match the same exact-video independent readback."
                )
            if child.get("payload_sha256") is None:
                raise UploadPlanError("Manual metadata-status evidence requires a previously prepared metadata update.")
            if evidence.get("evidence_type") != "youtube_studio_ai_use":
                raise UploadPlanError("Manual metadata-status evidence requires evidence_type=youtube_studio_ai_use.")
            if evidence.get("surface") != "YouTube Studio" or evidence.get("field") != "AI use":
                raise UploadPlanError(
                    "Manual metadata-status evidence must identify YouTube Studio and the AI use field."
                )
            if evidence.get("observed_value") is not True:
                raise UploadPlanError("Manual metadata-status evidence must record the boolean AI use value Yes.")
            observation = evidence.get("manual_observation")
            if not isinstance(observation, str) or not observation.strip():
                raise UploadPlanError("Manual metadata-status evidence requires a non-empty manual_observation.")
        if child.get("payload_sha256") is None:
            release = prepare_child(
                release,
                child_id=child_id,
                payload={"video_id": video_id, "manual_evidence": True},
            )
        release = transition_child(
            release,
            child_id=child_id,
            provider_effect="verified",
            remote_id=str(evidence.get("remote_id") or "") or None,
            evidence=evidence,
        )
        persist_release(stable_journal, journal, release)
    print(f"MANUAL YOUTUBE RELEASE EVIDENCE RECORDED FOR {child_id}; PROVIDER WRITES 0.")
    return 0


def release_status_summary(release: dict[str, Any]) -> dict[str, Any]:
    """Project validated ledger state into a read-only, secret-free operator report."""
    validate_release_state(release)
    children = release["children"]
    blockers = [child["child_id"] for child in children if child["provider_effect"] == "may_exist"]
    next_child = None if blockers else next_release_child(release)
    if blockers:
        disposition = "reconcile_read_only"
    elif next_child is None:
        disposition = "complete"
    else:
        disposition = "review_pending_child"
    # Runtime is private machine state: even future runtime fields must not
    # automatically become part of operator output (e.g. resumable session URLs).
    return {
        "schema_name": "video-manager.youtube-release-status-summary",
        "schema_version": 1,
        "release_plan_sha256": release["release_plan_sha256"],
        "upload_key_sha256": release["upload_key_sha256"],
        "disposition": disposition,
        "blocking_child_ids": blockers,
        "next_child_id": next_child["child_id"] if next_child else None,
        "verified_child_count": sum(child["provider_effect"] == "verified" for child in children),
        "child_count": len(children),
        "provider_writes_performed": 0,
        "grants_execution_authority": False,
        "children": [
            {
                "child_id": child["child_id"],
                "kind": child["kind"],
                "provider_effect": child["provider_effect"],
                "evidence_sha256": child.get("evidence_sha256"),
                "updated_at": child.get("updated_at"),
            }
            for child in children
        ],
    }


def read_release_status(plan_path: Path, data_dir: Path) -> dict[str, Any]:
    """Inspect an exact local release, without contacting a provider or changing state."""
    if not data_dir.is_absolute():
        raise UploadPlanError("Release status requires an explicit absolute data directory.")
    plan = load_json_object(plan_path.resolve())
    validate_release_plan(plan, verify_files=False)
    stable_journal = journal_path(data_dir.resolve(), str(plan["upload_key_sha256"]))
    journal = read_json(stable_journal)
    expected = {
        "project_key": plan["project_key"],
        "account_alias": plan["account_alias"],
        "target_channel_id": plan["target_channel_id"],
        "upload_key_sha256": plan["upload_key_sha256"],
        "media_sha256": plan["media"]["sha256"],
    }
    for field, value in expected.items():
        if journal.get(field) != value:
            raise UploadPlanError(f"Release status journal identity mismatch: {field}.")
    if journal.get("schema_name") != JOURNAL_SCHEMA or journal.get("schema_version") != JOURNAL_VERSION:
        raise UploadPlanError("Unsupported release status journal schema.")
    if "release" not in journal:
        if (
            journal.get("state") != "planned"
            or journal.get("provider_effect") != "not_dispatched"
            or journal.get("active_intent_sha256") != plan["source_intent_sha256"]
            or "release_plan_sha256" in journal
            or "release_absence_evidence_sha256" in journal
        ):
            raise UploadPlanError("Release status cannot establish an uninitialized planned journal.")
        return {
            "schema_name": "video-manager.youtube-release-status-summary",
            "schema_version": 1,
            "release_plan_sha256": plan["release_plan_sha256"],
            **expected,
            "disposition": "initialization_required",
            "blocking_child_ids": [],
            "next_child_id": None,
            "verified_child_count": 0,
            "child_count": 0,
            "provider_writes_performed": 0,
            "grants_execution_authority": False,
            "children": [],
        }
    release = release_from_journal(journal, plan=plan)
    playlist_ids = [child["target_id"] for child in release["children"] if child["kind"] == "playlist_membership"]
    if playlist_ids != plan["playlist_ids"]:
        raise UploadPlanError("Release status playlist children differ from the exact release plan.")
    return {
        **release_status_summary(release),
        **expected,
    }


def status(args: argparse.Namespace) -> int:
    report = read_release_status(Path(args.plan), Path(args.data_dir))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0
