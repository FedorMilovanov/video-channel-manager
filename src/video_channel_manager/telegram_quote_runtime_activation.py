from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from video_channel_manager.telegram_models import SHA256_PATTERN, TelegramLedger
from video_channel_manager.telegram_presentation import load_presentation_policy
from video_channel_manager.telegram_publisher import load_ledger
from video_channel_manager.telegram_quote_depth import (
    DEPTH_QUEUE_DIGEST,
    DEPTH_RELEASE_ID,
    DEPTH_V3_QUEUE_DIGEST,
    DEPTH_V3_RELEASE_ID,
    build_depth_runtime_queue,
    build_depth_v3_runtime_queue,
)
from video_channel_manager.telegram_quote_presentation_migration import validate_migration
from video_channel_manager.telegram_quote_progress import validate_quote_progress
from video_channel_manager.telegram_quote_runtime import SuccessorRuntimeQueue
from video_channel_manager.telegram_quote_source_audit import (
    assert_future_exact_source_coverage,
    load_source_web_audit,
)

RUNTIME_ACTIVATION_FILENAME = "successor-depth-runtime-activation-v5.json"
DEPTH_RESTORE_FILENAME = "successor-depth-restore-v1.json"
SOURCE_PROBE_OUTCOMES = frozenset(
    {"retrieved", "transport_failure", "bot_protection", "stale_url_relocated", "not_found", "insufficient_evidence"}
)
EXPECTED_TOTAL = 60
SEALED_HANDOFF_PREFIX = 14
V4_ERA_BOUNDARY = 15
V5_ERA_BOUNDARY = 17


class RuntimeActivation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_name: Literal["video-channel-manager.telegram-successor-depth-runtime-activation"]
    schema_version: Literal[1, 2, 3]
    progress_policy: Literal["exact_checkpoint", "verified_prefix"] = "exact_checkpoint"
    published_history_sha256: str | None = Field(default=None, pattern=SHA256_PATTERN)
    project_key: Literal["lord-god-strength"]
    channel_username: Literal["@lordchrist"]
    release_id: Literal["lordchrist-successor-depth-v2", "lordchrist-successor-depth-v3"]
    queue_digest: str = Field(pattern=SHA256_PATTERN)
    sealed_handoff_published_prefix: Literal[14]
    required_published_prefix: int = Field(ge=SEALED_HANDOFF_PREFIX, le=EXPECTED_TOTAL)
    required_pending_suffix: int = Field(ge=0, le=EXPECTED_TOTAL)
    presentation_policy_id: Literal["lordchrist-quote-v4", "lordchrist-quote-v5"]
    presentation_policy_sha256: str = Field(pattern=SHA256_PATTERN)
    state_ledger_relative_path: Literal[
        "content/telegram/lordchrist/successor-depth-v2-publication-ledger.json",
        "content/telegram/lordchrist/successor-depth-v3-publication-ledger.json",
    ]
    source_web_audit: Literal["quote-source-web-audit-v2.json"]
    source_live_probe: Literal["quote-source-live-probe-v1.json", "quote-source-live-probe-v2.json"]
    presentation_migration: Literal[
        "successor-depth-presentation-migration-v1.json", "successor-depth-presentation-migration-v2.json"
    ]
    provider_writes_authorized: bool
    note: str = Field(min_length=120, max_length=1200)

    @model_validator(mode="after")
    def exact_runtime_identity(self) -> "RuntimeActivation":
        if self.schema_version == 3:
            if self.release_id != DEPTH_V3_RELEASE_ID or self.queue_digest != DEPTH_V3_QUEUE_DIGEST:
                raise ValueError("runtime activation differs from the sealed depth-v3 restore queue identity")
        elif self.release_id != DEPTH_RELEASE_ID or self.queue_digest != DEPTH_QUEUE_DIGEST:
            raise ValueError("runtime activation differs from the sealed depth-v2 queue identity")
        if self.required_published_prefix + self.required_pending_suffix != EXPECTED_TOTAL:
            raise ValueError("runtime activation checkpoint must cover all 60 positional slots")
        if self.required_published_prefix < self.sealed_handoff_published_prefix:
            raise ValueError("runtime activation cannot move behind the sealed 14/46 handoff")
        if self.schema_version == 1:
            if self.progress_policy != "exact_checkpoint" or self.published_history_sha256 is not None:
                raise ValueError("schema-v1 runtime activation remains an exact checkpoint")
        elif self.schema_version == 2:
            if (
                self.progress_policy != "verified_prefix"
                or self.published_history_sha256 is None
                or self.required_published_prefix != V4_ERA_BOUNDARY
                or self.presentation_policy_id != "lordchrist-quote-v4"
                or self.presentation_migration != "successor-depth-presentation-migration-v1.json"
            ):
                raise ValueError(
                    "schema-v2 activation requires verified-prefix progress and exact accepted 15-post history"
                )
        elif (
            self.progress_policy != "verified_prefix"
            or self.published_history_sha256 is None
            or self.required_published_prefix != V5_ERA_BOUNDARY
            or self.release_id != DEPTH_V3_RELEASE_ID
            or self.presentation_policy_id != "lordchrist-quote-v5"
            or self.presentation_migration != "successor-depth-presentation-migration-v2.json"
            or self.state_ledger_relative_path
            != "content/telegram/lordchrist/successor-depth-v3-publication-ledger.json"
        ):
            raise ValueError(
                "schema-v3 activation requires verified-prefix progress, the depth-v3 restore release, the "
                "quote-v5 presentation policy, the v2 presentation migration and the exact accepted 16-post history"
            )
        return self

    def authority_evidence(self) -> dict[str, bool]:
        """Historical activation is evidence, never present-day send authority."""
        return {
            "provider_writes_authorized": False,
            "historical_provider_writes_authorized": self.provider_writes_authorized,
        }


def load_runtime_activation(path: Path) -> RuntimeActivation:
    try:
        return RuntimeActivation.model_validate_json(path.read_text(encoding="utf-8"))
    except (OSError, ValidationError) as exc:
        raise ValueError(f"invalid LordChrist runtime activation {path}: {exc}") from exc


def _validate_live_probe(path: Path, *, audit_page_count: int) -> dict[str, int]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid LordChrist quote source live probe {path}: {exc}") from exc

    if payload.get("schema_name") != "video-channel-manager.telegram-quote-source-live-probe":
        raise ValueError("live source probe schema identity is invalid")
    if payload.get("schema_version") not in {1, 2}:
        raise ValueError("live source probe schema version is invalid")
    if payload.get("release_id") != DEPTH_RELEASE_ID or payload.get("queue_digest") != DEPTH_QUEUE_DIGEST:
        raise ValueError("live source probe differs from the exact depth-v2 release identity")
    if payload.get("web_audit_file") != "quote-source-web-audit-v2.json":
        raise ValueError("live source probe is not bound to the reviewed web-audit inventory")

    attempted = int(payload.get("urls_attempted", -1))
    succeeded = int(payload.get("urls_fetched_successfully", -1))
    failed = int(payload.get("fetch_failures", -1))
    if attempted != audit_page_count:
        raise ValueError("live source probe URL count differs from the reviewed web-audit inventory")
    if succeeded + failed != attempted:
        raise ValueError("live source probe success/failure accounting is inconsistent")
    if succeeded < 50:
        raise ValueError("live source probe did not independently fetch at least 50 reviewed source URLs")
    semantics = str(payload.get("failure_semantics", ""))
    if "not evidence that the source URL is dead" not in semantics:
        raise ValueError("live source probe must preserve retrieval-failure semantics")

    version = payload.get("schema_version")
    if version == 2:
        results = payload.get("results")
        if not isinstance(results, list) or len(results) != attempted:
            raise ValueError("classified live source probe must record one entry per reviewed URL")
        counts: dict[str, int] = {}
        seen: set[str] = set()
        for entry in results:
            if not isinstance(entry, dict):
                raise ValueError("classified live source probe entries must be objects")
            outcome = entry.get("outcome")
            if outcome not in SOURCE_PROBE_OUTCOMES:
                raise ValueError(f"classified live source probe uses an unknown outcome: {outcome!r}")
            url = str(entry.get("url", ""))
            if not url.startswith("https://") or url in seen:
                raise ValueError("classified live source probe URLs must be unique public HTTPS URLs")
            seen.add(url)
            counts[str(outcome)] = counts.get(str(outcome), 0) + 1
        recomputed_retrieved = counts.get("retrieved", 0)
        if recomputed_retrieved != succeeded or attempted - recomputed_retrieved != failed:
            raise ValueError("classified live source probe counts disagree with its own entries")
        reported = payload.get("classification_counts")
        if reported != counts:
            raise ValueError("classified live source probe classification summary disagree with its entries")
        if counts.get("retrieved", 0) < 50:
            raise ValueError("classified live source probe did not independently retrieve 50 reviewed source URLs")
    else:
        failed_urls = payload.get("failed_urls")
        if not isinstance(failed_urls, list) or len(failed_urls) != failed or len(failed_urls) != len(set(failed_urls)):
            raise ValueError("live source probe failure inventory is inconsistent")
    return {"attempted": attempted, "succeeded": succeeded, "failed": failed}


def validate_runtime_checkpoint(
    *,
    activation_path: Path,
    presentation_policy_path: Path,
    v3_policy_path: Path,
    v4_policy_path: Path | None = None,
    migration_path: Path,
    source_web_audit_path: Path,
    source_live_probe_path: Path,
    ledger_path: Path,
    candidate_path: Path,
    translation_ledger_path: Path,
    integrity_amendment_path: Path,
    depth_audit_path: Path,
    replacements_path: Path,
    restore_path: Path | None = None,
    require_provider_writes: bool = False,
) -> dict[str, object]:
    activation = load_runtime_activation(activation_path)
    policy = load_presentation_policy(presentation_policy_path)
    if activation.presentation_policy_id != policy.policy_id:
        raise ValueError("runtime activation presentation policy id differs from the loaded policy")
    if activation.presentation_policy_sha256 != policy.digest:
        raise ValueError("runtime activation presentation policy digest differs from the loaded policy")
    if require_provider_writes:
        raise ValueError("quote provider writes are not authorized: successor depth runtime is retired")

    if activation.schema_version == 3:
        restore_path = restore_path or candidate_path.with_name(DEPTH_RESTORE_FILENAME)
        queue = build_depth_v3_runtime_queue(
            candidate_path=candidate_path,
            translation_ledger_path=translation_ledger_path,
            integrity_amendment_path=integrity_amendment_path,
            restore_path=restore_path,
        )
    else:
        queue = build_depth_runtime_queue(
            candidate_path=candidate_path,
            translation_ledger_path=translation_ledger_path,
            integrity_amendment_path=integrity_amendment_path,
            audit_path=depth_audit_path,
            replacements_path=replacements_path,
        )
    if not isinstance(queue, SuccessorRuntimeQueue):
        raise ValueError("runtime activation requires the exact successor runtime queue")
    if queue.release_id != activation.release_id or queue.digest != activation.queue_digest:
        raise ValueError("runtime queue differs from the rolling activation identity")

    ledger: TelegramLedger = load_ledger(ledger_path, queue)
    initial_boundary = activation.required_published_prefix
    boundary = validate_quote_progress(
        queue,
        ledger,
        minimum_published=initial_boundary,
        allow_progress=activation.progress_policy == "verified_prefix",
        history_digest=activation.published_history_sha256,
        policy=policy,
        evidence_root=ledger_path.parent / "dispatches",
    )

    if activation.schema_version == 3:
        if v4_policy_path is None:
            raise ValueError("schema-v3 activation validation requires the immutable quote-v4 policy path")
        migration_source_policy_path = v4_policy_path
    else:
        migration_source_policy_path = v3_policy_path
    migration = validate_migration(
        migration_path=migration_path,
        from_policy_path=migration_source_policy_path,
        to_policy_path=presentation_policy_path,
        ledger_path=ledger_path,
        candidate_path=candidate_path,
        translation_ledger_path=translation_ledger_path,
        integrity_amendment_path=integrity_amendment_path,
        allow_verified_progress=activation.progress_policy == "verified_prefix",
    )
    if migration["published_boundary"] != initial_boundary:
        raise ValueError("presentation migration boundary differs from the rolling activation checkpoint")
    if migration["to_policy_id"] != policy.policy_id:
        raise ValueError("presentation migration target differs from the rolling activation policy")

    web_audit = load_source_web_audit(source_web_audit_path)
    exact_sources = assert_future_exact_source_coverage(
        web_audit,
        candidate_path=candidate_path,
        translation_ledger_path=translation_ledger_path,
        integrity_amendment_path=integrity_amendment_path,
        depth_audit_path=depth_audit_path,
        replacements_path=replacements_path,
    )
    live_probe = _validate_live_probe(source_live_probe_path, audit_page_count=web_audit.research_pages_reviewed)

    next_post = queue.posts[boundary] if boundary < len(queue.posts) else None
    return {
        "release_id": activation.release_id,
        "queue_digest": activation.queue_digest,
        "presentation_policy_id": policy.policy_id,
        "published_verified": boundary,
        "pending_pristine": len(queue.posts) - boundary,
        "initial_published_prefix": initial_boundary,
        "queue_complete": boundary == len(queue.posts),
        "next_sequence": next_post.sequence if next_post is not None else None,
        "next_publication_id": next_post.publication_id if next_post is not None else None,
        "exact_future_source_urls": len(set(exact_sources.values())),
        "web_pages_reviewed": web_audit.research_pages_reviewed,
        "live_urls_succeeded": live_probe["succeeded"],
        **activation.authority_evidence(),
    }


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Validate the rolling LordChrist quote runtime activation checkpoint.")
    root.add_argument("--activation", type=Path, required=True)
    root.add_argument("--presentation-policy", type=Path, required=True)
    root.add_argument("--v3-policy", type=Path, required=True)
    root.add_argument("--v4-policy", type=Path, default=None)
    root.add_argument("--migration", type=Path, required=True)
    root.add_argument("--source-web-audit", type=Path, required=True)
    root.add_argument("--source-live-probe", type=Path, required=True)
    root.add_argument("--ledger", type=Path, required=True)
    root.add_argument("--candidate", type=Path, required=True)
    root.add_argument("--translation-ledger", type=Path, required=True)
    root.add_argument("--integrity-amendment", type=Path, required=True)
    root.add_argument("--depth-audit", type=Path, required=True)
    root.add_argument("--replacements", type=Path, required=True)
    root.add_argument("--restore", type=Path, default=None)
    root.add_argument("--require-provider-writes", action="store_true")
    root.add_argument("--output", type=Path)
    return root


def main() -> int:
    args = parser().parse_args()
    result = validate_runtime_checkpoint(
        activation_path=args.activation,
        presentation_policy_path=args.presentation_policy,
        v3_policy_path=args.v3_policy,
        v4_policy_path=args.v4_policy,
        migration_path=args.migration,
        source_web_audit_path=args.source_web_audit,
        source_live_probe_path=args.source_live_probe,
        ledger_path=args.ledger,
        candidate_path=args.candidate,
        translation_ledger_path=args.translation_ledger,
        integrity_amendment_path=args.integrity_amendment,
        depth_audit_path=args.depth_audit,
        replacements_path=args.replacements,
        restore_path=args.restore,
        require_provider_writes=args.require_provider_writes,
    )
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
