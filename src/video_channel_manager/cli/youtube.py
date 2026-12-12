from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from contextlib import ExitStack, nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console
from rich.table import Table

from video_channel_manager.config import get_settings
from video_channel_manager.domain.models import ChannelRecord
from video_channel_manager.editorial._project_profiles import (
    CHANNEL_ID_TO_PROJECT_KEY,
    PROJECT_LINK_PROFILES,
    require_youtube_project_identity,
)
from video_channel_manager.platforms.youtube import (
    AccountNotFoundError,
    ChannelIdentity,
    InstalledClientConfig,
    InstalledOAuthFlow,
    OAuthFlowError,
    OAuthToken,
    TokenStore,
    YOUTUBE_FORCE_SSL_SCOPE,
    YOUTUBE_READONLY_SCOPE,
    YouTubeAccount,
    YouTubeApiClient,
    YouTubeApiError,
    YouTubeDescriptionWriter,
    YouTubeCommentWriter,
    comments_equivalent,
    YouTubeInventoryService,
    YouTubeWriteError,
)
from video_channel_manager.platforms.youtube.lord_god_presentation import (
    presentation_issues,
    require_lord_god_youtube_presentation,
)
from video_channel_manager.platforms.youtube.lord_god_source_preservation import source_preservation_issues
from video_channel_manager.platforms.youtube.lord_god_source_preservation import LORD_GOD_OWNER_CHANNEL
from video_channel_manager.platforms.youtube.copy_execution import (
    preflight_copy_operations,
    reconcile_copy_operations,
    verify_copy_operations,
    verify_exact_description_postflight,
)
from video_channel_manager.platforms.youtube.chapter_release import require_chapter_release
from video_channel_manager.platforms.youtube.panorama_format_release import (
    FORMAT_RULESET,
    format_intent_path,
    persist_format_intent,
    require_no_format_intent,
)
from video_channel_manager.platforms.youtube.copy_plan import validate_copy_plan
from video_channel_manager.platforms.youtube.comment_plan import validate_comment_plan
from video_channel_manager.platforms.youtube.copy_output_safety import (
    prepare_windows_youtube_console,
    reserve_youtube_copy_journals,
)
from video_channel_manager.platforms.youtube.privacy import (
    CandidateOAuthTokenStore,
    PRIVACY_POLICY_BLOB as _PRIVACY_POLICY_BLOB,
    PRIVACY_POLICY_URL as _PRIVACY_POLICY_URL,
    privacy_receipt_path as _privacy_receipt_path,
    require_current_privacy_consent,
)
from video_channel_manager.platforms.youtube.retention import inspect_owner_audit_export
from video_channel_manager.platforms.youtube.tlp_localization_source import require_tlp_source_preservation
from video_channel_manager.platforms.youtube.store import ProjectQuotaGuard, YouTubeQuotaBlocked
from video_channel_manager.platforms.youtube.write_lock import local_youtube_write_lock
from video_channel_manager.youtube_release_provider import (
    YouTubeReleaseProvider,
    YouTubeReleaseProviderError,
    playlist_rename_target,
)

from video_channel_manager.youtube_provider_semantics import (
    canonical_srt_sha256,
    manual_caption_ids,
    validate_caption_identity,
)

console = Console()
youtube_app = typer.Typer(no_args_is_help=True, help="YouTube OAuth, inventory, and guarded description fixes.")


def _is_youtube_quota_exhaustion(exc: BaseException) -> bool:
    """Only classify an explicit YouTube 403 quota rejection; never infer from an arbitrary failure."""

    if not isinstance(exc, YouTubeWriteError):
        return False
    if isinstance(exc.__cause__, YouTubeQuotaBlocked):
        return True
    message = str(exc).casefold()
    return "youtube api 403" in message and ("quota" in message or "dailylimitexceeded" in message)


def _components(
    account: str, client_secret: Path | None = None
) -> tuple[TokenStore, InstalledClientConfig, YouTubeApiClient]:
    settings = get_settings()
    secret_path = client_secret or settings.youtube_client_secret_file
    config = InstalledClientConfig.from_file(secret_path)
    store = TokenStore(settings.data_dir)
    client = YouTubeApiClient(client_config=config, token_store=store, account_alias=account)
    return store, config, client


def _writer_components(
    account: str,
    client_secret: Path | None = None,
) -> tuple[TokenStore, InstalledClientConfig, YouTubeDescriptionWriter]:
    settings = get_settings()
    secret_path = client_secret or settings.youtube_client_secret_file
    config = InstalledClientConfig.from_file(secret_path)
    store = TokenStore(settings.data_dir)
    writer = YouTubeDescriptionWriter(client_config=config, token_store=store, account_alias=account)
    return store, config, writer


def _load_copy_fix_plan(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read copy-fix plan: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("schema_name") != "video-manager.youtube-copy-fix-plan":
        raise ValueError("Expected a video-manager.youtube-copy-fix-plan JSON object.")
    operations = payload.get("operations")
    if not isinstance(operations, list) or not all(isinstance(item, dict) for item in operations):
        raise ValueError("Copy-fix plan operations must be a list of objects.")
    return payload


def _require_lord_god_copy_execute_confirmation(
    payload: dict[str, Any],
    operations: list[dict[str, Any]],
    *,
    execute: bool,
    confirm_channel: str,
    confirm_target: str,
    confirm_after_sha256: str,
) -> None:
    """Block accidental Lord God description PUT before OAuth/API or file journals.

    Operator flags are separate from a frozen plan, but are NOT evidence of
    fresh human authorization. That permission must be established outside code.
    Other registered projects retain their existing CLI write contract.
    """
    if not execute:
        return
    targets_lord_god = (
        confirm_channel == LORD_GOD_OWNER_CHANNEL
        or payload.get("target_channel_id") == LORD_GOD_OWNER_CHANNEL
        or any(operation.get("channel_id") == LORD_GOD_OWNER_CHANNEL for operation in operations)
    )
    if not targets_lord_god:
        return
    if (
        payload.get("project_key") != "lord-god-strength"
        or payload.get("target_channel_id") != LORD_GOD_OWNER_CHANNEL
        or confirm_channel != LORD_GOD_OWNER_CHANNEL
        or len(operations) != 1
        or operations[0].get("channel_id") != LORD_GOD_OWNER_CHANNEL
    ):
        raise ValueError("Lord God descriptions require one exact owner-bound operation per execution")
    operation = operations[0]
    video_id = operation.get("video_id")
    after = operation.get("after_description")
    if not isinstance(video_id, str) or not video_id or not isinstance(after, str):
        raise ValueError("Lord God operation lacks an exact video ID or new description")
    expected_sha = "sha256:" + hashlib.sha256(after.encode("utf-8")).hexdigest()
    if confirm_target != video_id or confirm_after_sha256 != expected_sha:
        raise ValueError(
            "Lord God copy execution requires independent --confirm-target VIDEO_ID "
            "and --confirm-after-sha256 matching the reviewed new description."
        )


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Durable atomic JSON replacement with a unique, exclusive temporary file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            stream.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _show_oauth_storage(store: TokenStore) -> None:
    """Expose the actual credential location without logging credential contents."""
    console.print(f"[dim]YouTube OAuth token directory: {store.token_dir.resolve()}[/dim]", soft_wrap=True)
    if not store.data_dir.is_absolute():
        console.print(
            "[yellow]VCM_DATA_DIR is relative to the current working directory. "
            "A command launched from another folder uses a DIFFERENT OAuth token store. "
            "Pin VCM_DATA_DIR to an absolute path for operator workflows.[/yellow]"
        )


class _CandidateOAuthTokenStore(CandidateOAuthTokenStore):
    """In-memory candidate grant: do not replace a real alias until identity matches."""

    def __init__(
        self,
        token: OAuthToken,
        *,
        account_alias: str = "default",
        accepted_at: str | None = None,
    ) -> None:
        super().__init__(
            get_settings().data_dir,
            token,
            account_alias=account_alias,
            accepted_at=accepted_at,
        )


def _read_candidate_oauth_channels(
    *,
    config: InstalledClientConfig,
    account: str,
    token: OAuthToken,
    accepted_at: str,
) -> list[ChannelRecord]:
    """Read only the owner-channel identity after explicit consent, before persistence."""
    ephemeral = _CandidateOAuthTokenStore(token, account_alias=account, accepted_at=accepted_at)
    client = YouTubeApiClient(client_config=config, token_store=ephemeral, account_alias=account)
    try:
        return client.list_my_channels()
    finally:
        client.close()


def _prompt_privacy_acceptance() -> str:
    """Explicit application consent, separate from Google's OAuth grant."""
    console.print("Video Channel Manager Privacy Policy:")
    console.print(_PRIVACY_POLICY_URL)
    try:
        accepted = typer.confirm("I have read and accept the Video Channel Manager Privacy Policy", default=False)
    except typer.Abort:
        accepted = False
    if not accepted:
        console.print("[yellow]Privacy policy not accepted. Google authorization was not started.[/yellow]")
        raise typer.Exit(code=2)
    return datetime.now(UTC).isoformat()


def _record_privacy_acceptance(store: TokenStore, account: str, channel_ids: set[str], accepted_at: str) -> None:
    if not channel_ids or any(not channel_id for channel_id in channel_ids):
        raise ValueError("Cannot record privacy consent without exact channel identity")
    _write_json(
        _privacy_receipt_path(store, account),
        {
            "schema_version": 1,
            "account_alias": account,
            "channel_ids": sorted(channel_ids),
            "policy_git_blob": _PRIVACY_POLICY_BLOB,
            "policy_url": _PRIVACY_POLICY_URL,
            "accepted_at": accepted_at,
        },
    )


@youtube_app.command("privacy-accept")
def privacy_accept(
    account: Annotated[str, typer.Option("--account", "-a")],
    channel: Annotated[str, typer.Option("--channel", help="Exact existing registered channel ID")],
) -> None:
    """Record consent for an existing single-channel alias without Google calls or token changes."""
    store = TokenStore(get_settings().data_dir)
    try:
        account = store.validate_alias(account)
        registered = store.get_account(account)
        channel_ids = {item.channel_id for item in registered.channels}
        if channel_ids != {channel} or not channel or not store.token_exists(account):
            raise ValueError("Existing account, token and exact single-channel registry binding are required")
        accepted_at = _prompt_privacy_acceptance()
        _record_privacy_acceptance(store, account, channel_ids, accepted_at)
    except (AccountNotFoundError, OSError, ValueError) as exc:
        console.print(f"[red]Privacy consent not recorded:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    console.print("[green]Privacy consent recorded locally. No Google API request was made.[/green]")


@youtube_app.command("privacy-status")
def privacy_status(
    account: Annotated[str, typer.Option("--account", "-a")],
) -> None:
    """Check local consent against the exact registry identity and current policy; no Google calls."""
    store = TokenStore(get_settings().data_dir)
    try:
        require_current_privacy_consent(store, account)
    except (AccountNotFoundError, OSError, ValueError) as exc:
        console.print(f"[red]Current privacy consent not verified:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    console.print("[green]Current local privacy consent verified.[/green] No Google API request was made.")


@youtube_app.command("privacy-audit-export")
def privacy_audit_export(
    account: Annotated[str, typer.Option("--account", "-a")],
    channel: Annotated[str, typer.Option("--channel")],
    file: Annotated[Path, typer.Option("--file", help="Exact existing owner AuditPackage JSON")],
) -> None:
    """Inspect one export's retention evidence locally; never refresh or delete it."""
    store = TokenStore(get_settings().data_dir)
    try:
        account = store.validate_alias(account)
        registered = store.get_account(account)
        if channel not in {item.channel_id for item in registered.channels}:
            raise ValueError("Exact registered YouTube channel is required")
        result = inspect_owner_audit_export(file, account=account, channel=channel, now=datetime.now(UTC))
    except (AccountNotFoundError, OSError, ValueError) as exc:
        # Never echo an input payload or its Pydantic validation details.
        console.print("[red]Cannot verify export retention evidence.[/red]")
        raise typer.Exit(code=2) from exc
    console.print(f"Retention evidence: {result.status}")
    if result.deadline is not None:
        console.print(f"Conservative refresh/delete deadline (UTC): {result.deadline.isoformat()}")
    console.print("Local evidence only; current Google authorization and actual data refresh are not verified.")
    if result.status != "within_recorded_window":
        raise typer.Exit(code=2)


@youtube_app.command("login")
def login(
    account: Annotated[str, typer.Option("--account", "-a", help="Local alias, e.g. legendary-poet")] = "default",
    client_secret: Annotated[
        Path | None,
        typer.Option("--client-secret", help="Downloaded Google Desktop OAuth JSON file"),
    ] = None,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing token for this alias")] = False,
    write: Annotated[
        bool,
        typer.Option("--write", help="Request guarded YouTube description write access"),
    ] = False,
) -> None:
    """Authorize one Google/YouTube account; read-only unless --write is explicit."""

    settings = get_settings()
    secret_path = client_secret or settings.youtube_client_secret_file
    try:
        config = InstalledClientConfig.from_file(secret_path)
        store = TokenStore(settings.data_dir)
        account = store.validate_alias(account)
    except (ValueError, OSError) as exc:
        console.print(f"[red]YouTube configuration error:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    _show_oauth_storage(store)
    try:
        registered = next((item for item in store.list_accounts() if item.alias == account), None)
    except (OSError, ValueError) as exc:
        console.print(f"[red]YouTube account registry unavailable:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    expected_channel_ids = {channel.channel_id for channel in registered.channels} if registered else set()
    if (registered and not expected_channel_ids) or (store.token_exists(account) and not registered):
        console.print(
            "[red]Existing OAuth alias has no trusted channel identity; refusing replacement. "
            "Repair the account registry before reauthorization.[/red]"
        )
        raise typer.Exit(code=2)
    if store.token_exists(account) and not force:
        console.print(
            f"[yellow]Account '{account}' is already authorized.[/yellow] "
            "Use --force only when you intentionally want to replace its token."
        )
        raise typer.Exit(code=2)

    accepted_at = _prompt_privacy_acceptance()

    # force-ssl already permits owner reads and writes; requesting a second
    # optional read-only consent can silently produce an unusable partial grant.
    scopes = (YOUTUBE_FORCE_SSL_SCOPE,) if write else (YOUTUBE_READONLY_SCOPE,)
    flow = InstalledOAuthFlow(config, scopes=scopes)
    console.print("[bold]Opening Google authorization in your browser…[/bold]")
    if write:
        console.print(
            "[yellow]Write access requested.[/yellow] The application still writes only through explicit "
            "description-guarded commands with backups, a local process lock, and --execute."
        )
    else:
        console.print("Only the read-only YouTube scope is requested. No channel changes can be made.")
    try:
        token = flow.authorize(
            timeout_seconds=settings.youtube_oauth_timeout_seconds,
            force_consent=True,
            on_authorization_url=lambda url: console.print(
                f"If the browser does not open, copy this URL:\n[link={url}]{url}[/link]"
            ),
        )
        missing_scopes = set(scopes).difference(token.scopes)
        if missing_scopes:
            requested_access = (
                "YouTube write access" if YOUTUBE_FORCE_SSL_SCOPE in missing_scopes else "YouTube read access"
            )
            raise OAuthFlowError(
                f"Google did not grant the requested {requested_access}. "
                "Review the requested permissions on the Google consent screen. "
                "No account token was saved or replaced."
            )
        if not token.refresh_token:
            raise OAuthFlowError(
                "Google did not issue an offline refresh token. The existing YouTube account token was not replaced."
            )
        channels = _read_candidate_oauth_channels(
            config=config,
            account=account,
            token=token,
            accepted_at=accepted_at,
        )
        actual_channel_ids = {item.ref.remote_id for item in channels}
        if expected_channel_ids and actual_channel_ids != expected_channel_ids:
            raise OAuthFlowError(
                "Google authorized a different YouTube channel than the existing alias. "
                f"Expected {sorted(expected_channel_ids)!r}; received {sorted(actual_channel_ids)!r}. "
                "Neither the original token nor the account registry was changed."
            )
        if not channels:
            raise OAuthFlowError(
                "Google authorization returned no owned YouTube channels; "
                "neither the original token nor the account registry was changed."
            )
        account_record = YouTubeAccount(
            alias=account,
            token_file=str(store.token_path(account)),
            channels=[
                ChannelIdentity(channel_id=item.ref.remote_id, title=item.title, url=item.url or "")
                for item in channels
            ],
        )
        # Only an exact provider-confirmed channel and complete scope grant can replace
        # a trusted alias. The previous token stays untouched on every failed preflight.
        # Record the explicit consent for the exact identity before replacing the grant.
        _record_privacy_acceptance(store, account, actual_channel_ids, accepted_at)
        store.save_token(account, token)
        store.save_account(account_record)
    except (OAuthFlowError, YouTubeApiError, ValueError, OSError) as exc:
        console.print(f"[red]YouTube authorization failed:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    access = "guarded write" if YOUTUBE_FORCE_SSL_SCOPE in token.scopes else "read-only"
    console.print(f"[green]Authorized YouTube account alias '{account}' ({access}).[/green]")
    if not channels:
        console.print("[yellow]No YouTube channel was returned for the selected Google identity.[/yellow]")
        return
    table = Table(title="Authorized YouTube channels")
    table.add_column("Title")
    table.add_column("Channel ID")
    table.add_column("URL")
    for channel in channels:
        table.add_row(channel.title, channel.ref.remote_id, channel.url or "")
    console.print(table)


@youtube_app.command("accounts")
def accounts() -> None:
    """List locally registered OAuth accounts without calling Google."""

    settings = get_settings()
    store = TokenStore(settings.data_dir)
    _show_oauth_storage(store)
    try:
        registered = store.list_accounts()
    except (OSError, ValueError) as exc:
        console.print(f"[red]Cannot read account registry:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    if not registered:
        console.print("No YouTube accounts are registered. Run: video-manager youtube login")
        return
    table = Table(title="YouTube OAuth accounts")
    table.add_column("Alias")
    table.add_column("Token")
    table.add_column("Access")
    table.add_column("Channels")
    table.add_column("Updated")
    for item in registered:
        channel_titles = ", ".join(channel.title for channel in item.channels) or "none"
        access = "missing"
        if store.token_exists(item.alias):
            try:
                token = store.load_token(item.alias)
                access = "write" if YOUTUBE_FORCE_SSL_SCOPE in token.scopes else "read-only"
            except (OSError, ValueError):
                access = "invalid"
        table.add_row(
            item.alias,
            "present" if store.token_exists(item.alias) else "missing",
            access,
            channel_titles,
            item.updated_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        )
    console.print(table)


@youtube_app.command("channels")
def channels(
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Fetch channels currently available to one authorized account."""

    try:
        store, _, client = _components(account, client_secret)
        records = client.list_my_channels()
        store.save_account(
            YouTubeAccount(
                alias=account,
                token_file=str(store.token_path(account)),
                channels=[
                    ChannelIdentity(channel_id=item.ref.remote_id, title=item.title, url=item.url or "")
                    for item in records
                ],
            )
        )
    except (AccountNotFoundError, OAuthFlowError, OSError, ValueError, YouTubeApiError) as exc:
        console.print(f"[red]Cannot read YouTube channels:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    table = Table(title=f"YouTube channels for '{account}'")
    table.add_column("Title")
    table.add_column("Channel ID")
    table.add_column("URL")
    for item in records:
        table.add_row(item.title, item.ref.remote_id, item.url or "")
    console.print(table)
    if not records:
        console.print("[yellow]No channels returned. Verify which Google or Brand Account was selected.[/yellow]")


def _local_quota_guard(client_secret: Path | None) -> ProjectQuotaGuard:
    settings = get_settings()
    config = InstalledClientConfig.from_file(client_secret or settings.youtube_client_secret_file)
    guard = ProjectQuotaGuard.for_client(settings.data_dir, config.client_id, "quota-operator")
    if guard is None:
        raise ValueError("Cannot derive the Google Cloud project number from the installed OAuth client.")
    return guard


@youtube_app.command("release-status")
def release_status(
    plan: Annotated[Path, typer.Option("--plan", help="Exact immutable release plan JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
) -> None:
    """Read the release journal without provider access or write authority."""
    from video_channel_manager.youtube_release_operations import read_release_status
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        report = read_release_status(plan, data_dir)
    except (OSError, ValueError, UploadPlanError) as exc:
        typer.echo(f"Release status failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc
    typer.echo(json.dumps(report, ensure_ascii=True, indent=2))


def _require_absolute_release_data_dir(data_dir: Path, operation_label: str) -> Path:
    if not data_dir.is_absolute():
        raise ValueError(f"{operation_label} requires an explicit absolute data directory.")
    return data_dir


@youtube_app.command("release-prepare-plan")
def release_prepare_plan(
    intent: Annotated[Path, typer.Option("--intent", help="Exact immutable upload intent JSON")],
    output: Annotated[Path, typer.Option("--output", help="New output path for immutable release plan JSON")],
    thumbnail: Annotated[Path | None, typer.Option("--thumbnail", help="Reviewed thumbnail file")] = None,
    playlist: Annotated[list[str] | None, typer.Option("--playlist", help="Target playlist ID (repeatable)")] = None,
    final_privacy: Annotated[str, typer.Option("--final-privacy", help="Final privacy status")] = "public",
    comment_file: Annotated[
        Path | None, typer.Option("--comment-file", help="Reviewed top-level comment UTF-8 file")
    ] = None,
    manual_pin: Annotated[bool, typer.Option("--manual-pin", help="Require manual pin evidence child")] = False,
) -> None:
    """Build an immutable local/provider-inert YouTube release plan from an exact upload intent."""
    import argparse

    from video_channel_manager.youtube_release_operations import prepare_plan
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        prepare_plan(
            argparse.Namespace(
                intent=intent,
                output=output,
                thumbnail=thumbnail,
                playlist=playlist,
                final_privacy=final_privacy,
                comment_file=comment_file,
                manual_pin=manual_pin,
            )
        )
    except (OSError, ValueError, UploadPlanError) as exc:
        typer.echo(f"Release plan preparation failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("release-adopt-existing")
def release_adopt_existing(
    evidence: Annotated[Path, typer.Option("--evidence", help="Exact immutable live-state evidence JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
    output: Annotated[Path, typer.Option("--output", help="New output path for adoption receipt JSON")],
) -> None:
    """Adopt an existing verified YouTube target into the stable journal via read-only GET (zero writes)."""
    import argparse

    from video_channel_manager.youtube_release_operations import adopt_existing, build_readonly_client
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        checked_dir = _require_absolute_release_data_dir(data_dir, "Release adoption")
        adopt_existing(
            argparse.Namespace(evidence=evidence, data_dir=checked_dir, output=output),
            client_builder=build_readonly_client,
        )
    except (OSError, ValueError, UploadPlanError, YouTubeApiError) as exc:
        typer.echo(f"Release adoption failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("release-init")
def release_init(
    plan: Annotated[Path, typer.Option("--plan", help="Exact immutable release plan JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
    output: Annotated[Path, typer.Option("--output", help="New output path for initialization receipt JSON")],
    intent: Annotated[
        Path | None, typer.Option("--intent", help="Exact immutable upload intent JSON for new uploads")
    ] = None,
    absence_evidence: Annotated[
        Path | None,
        typer.Option("--absence-evidence", help="Exact reviewed absence evidence JSON for new uploads"),
    ] = None,
) -> None:
    """Initialize durable YouTube release state in the stable journal without provider writes."""
    import argparse

    from video_channel_manager.youtube_release_operations import initialize_release
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        checked_dir = _require_absolute_release_data_dir(data_dir, "Release initialization")
        initialize_release(
            argparse.Namespace(
                plan=plan,
                data_dir=checked_dir,
                output=output,
                intent=intent,
                absence_evidence=absence_evidence,
            )
        )
    except (OSError, ValueError, UploadPlanError) as exc:
        typer.echo(f"Release initialization failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("release-record-manual-evidence")
def release_record_manual_evidence(
    plan: Annotated[Path, typer.Option("--plan", help="Exact immutable release plan JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
    child: Annotated[str, typer.Option("--child", help="Exact release child ID allowing manual evidence")],
    evidence: Annotated[Path, typer.Option("--evidence", help="Reviewed manual verification evidence JSON")],
) -> None:
    """Record reviewed manual verification evidence for an eligible release child without provider writes."""
    import argparse

    from video_channel_manager.youtube_release_operations import record_manual_evidence
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        checked_dir = _require_absolute_release_data_dir(data_dir, "Release manual-evidence recording")
        record_manual_evidence(argparse.Namespace(plan=plan, data_dir=checked_dir, child=child, evidence=evidence))
    except (OSError, ValueError, UploadPlanError) as exc:
        typer.echo(f"Release manual-evidence recording failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("release-execute-next")
def release_execute_next(
    plan: Annotated[Path, typer.Option("--plan", help="Exact immutable release plan JSON")],
    approval: Annotated[Path, typer.Option("--approval", help="Exact child-bound execution approval JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
    execute: Annotated[
        bool,
        typer.Option("--execute", help="Explicit provider execution confirmation in addition to --approval"),
    ] = False,
) -> None:
    """Execute at most one next approved YouTube release child under the stable-key lock."""
    import argparse

    import video_channel_manager.youtube_release_execution as release_exec
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        checked_dir = _require_absolute_release_data_dir(data_dir, "Release execution")
        release_exec.execute_next(
            argparse.Namespace(
                plan=plan,
                approval=approval,
                data_dir=checked_dir,
                execute=execute,
            ),
            provider_builder=release_exec.build_release_provider,
        )
    except (OSError, ValueError, UploadPlanError, YouTubeReleaseProviderError, YouTubeQuotaBlocked) as exc:
        typer.echo(f"Release execution failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("release-reconcile")
def release_reconcile(
    plan: Annotated[Path, typer.Option("--plan", help="Exact immutable release plan JSON")],
    data_dir: Annotated[Path, typer.Option("--data-dir", help="Explicit absolute canonical data directory")],
) -> None:
    """Reconcile one ambiguous (may_exist) YouTube release child read-only without blind replay."""
    import argparse

    import video_channel_manager.youtube_release_execution as release_exec
    from video_channel_manager.youtube_upload_plan import UploadPlanError

    try:
        checked_dir = _require_absolute_release_data_dir(data_dir, "Release reconciliation")
        release_exec.reconcile(
            argparse.Namespace(plan=plan, data_dir=checked_dir),
            provider_builder=release_exec.build_release_provider,
        )
    except (OSError, ValueError, UploadPlanError, YouTubeReleaseProviderError, YouTubeQuotaBlocked) as exc:
        typer.echo(f"Release reconciliation failed: {exc}", err=True)
        raise typer.Exit(code=2) from exc


@youtube_app.command("quota-status")
def quota_status(
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Report local quota accounting without contacting Google."""
    try:
        guard = _local_quota_guard(client_secret)
        console.print_json(data={"project_number": guard.path.stem, **guard.budget_status()})
    except (OSError, ValueError, YouTubeQuotaBlocked) as exc:
        console.print(f"[red]Quota status failed:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("quota-configure")
def quota_configure(
    project_number: Annotated[str, typer.Option("--confirm-project-number")],
    day: Annotated[str, typer.Option("--pacific-day")],
    shared: Annotated[int, typer.Option("--shared", min=0)],
    search: Annotated[int, typer.Option("--search", min=0)],
    uploads: Annotated[int, typer.Option("--uploads", min=0)],
    evidence: Annotated[
        str, typer.Option("--evidence", help="Non-secret reference to reviewed Cloud Console evidence")
    ],
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Enable one immutable daily LOCAL allowance, not a Google quota grant."""
    try:
        guard = _local_quota_guard(client_secret)
        if project_number != guard.path.stem:
            raise ValueError("Google Cloud project number mismatch; no local allowance changed.")
        guard.configure_day(
            day=day, allowances={"shared": shared, "search": search, "uploads": uploads}, evidence=evidence
        )
        console.print_json(data={"project_number": guard.path.stem, **guard.budget_status()})
    except (OSError, ValueError, YouTubeQuotaBlocked) as exc:
        console.print(f"[red]Quota configuration failed:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("recent")
def recent(
    account: Annotated[str, typer.Option("--account", "-a")],
    channel_id: Annotated[str, typer.Option("--channel", help="Exact YouTube owner channel ID")],
    limit: Annotated[int, typer.Option("--limit", min=1, max=50)] = 10,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Read one bounded uploads page for exact-ID candidate discovery, without writes."""

    prepare_windows_youtube_console()
    try:
        _, _, client = _components(account, client_secret)
        with client:
            if channel_id not in {item.ref.remote_id for item in client.list_my_channels()}:
                raise ValueError("Requested --channel does not belong to the authenticated --account.")
            records = client.list_recent_videos(channel_id, limit=limit)
        console.print_json(
            data={
                "scope": "bounded_recent_upload_candidates_not_full_inventory",
                "channel_id": channel_id,
                "limit": limit,
                "items": [
                    {
                        "video_id": item.ref.remote_id,
                        "title": item.title,
                        "duration_seconds": item.duration_seconds,
                        "published_at": item.published_at.isoformat() if item.published_at else None,
                        "privacy_status": item.privacy_status,
                        "file_details": item.metadata.get("fileDetails"),
                    }
                    for item in records
                ],
            }
        )
    except (AccountNotFoundError, OAuthFlowError, OSError, ValueError, YouTubeApiError) as exc:
        console.print(f"[red]YouTube recent lookup failed:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("scan")
def scan(
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    channel_id: Annotated[str | None, typer.Option("--channel", help="Exact YouTube channel ID")] = None,
    output: Annotated[Path | None, typer.Option("--output", "-o")] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Export a complete read-only AuditPackage for videos, playlists, and memberships."""

    # The AuditPackage is already durable when the completion receipt prints.
    # A cp1252/cp866 Windows terminal must not turn that successful scan into
    # a misleading nonzero result when the receipt contains a Unicode arrow
    # or a Cyrillic operator-selected output path.
    prepare_windows_youtube_console()
    settings = get_settings()
    try:
        _, _, client = _components(account, client_secret)
        available_channels = client.list_my_channels()
        if channel_id is None:
            if len(available_channels) != 1:
                choices = ", ".join(item.ref.remote_id for item in available_channels) or "none"
                raise ValueError(
                    f"Specify --channel because this account has {len(available_channels)} choices: {choices}"
                )
            channel_id = available_channels[0].ref.remote_id
        elif channel_id not in {item.ref.remote_id for item in available_channels}:
            raise ValueError(
                "Requested --channel does not belong to the authenticated --account; "
                "select the matching YouTube/Brand Account."
            )
        with console.status("Reading YouTube channel inventory…"):
            package = YouTubeInventoryService(client).build_audit_package(channel_id)
    except (AccountNotFoundError, OAuthFlowError, OSError, ValueError, YouTubeApiError) as exc:
        console.print(f"[red]YouTube scan failed:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    if output is None:
        timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
        output = settings.data_dir / "exports" / f"youtube-{account}-{channel_id}-{timestamp}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(package.model_dump_json(indent=2), encoding="utf-8")
    console.print(
        f"[green]Exported AuditPackage → {output}[/green]\n"
        f"Videos: {len(package.videos)} | Playlists: {len(package.collections)} | "
        f"Memberships: {len(package.memberships)}"
    )


@youtube_app.command("captions")
def captions(
    video_id: Annotated[str, typer.Argument(help="Exact existing video ID")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    download_track: Annotated[str | None, typer.Option("--download-track", help="Exact existing caption ID")] = None,
    output: Annotated[Path | None, typer.Option("--output", help="New SRT file; never overwritten")] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """List exact owner caption tracks, optionally download one; no provider writes."""
    prepare_windows_youtube_console()
    try:
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None or not video_id.strip():
            raise ValueError("Registered channel and exact video ID are required.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        if (download_track is None) != (output is None):
            raise ValueError("Use --download-track and --output together.")
        if output is not None and (output.suffix.lower() != ".srt" or output.exists() or output.is_symlink()):
            raise ValueError("Output must be a new SRT path.")
        store, config, api = _components(account, client_secret)
        provider = YouTubeReleaseProvider(client_config=config, token_store=store, account_alias=account)
        try:
            channels = api.list_my_channels()
            if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                raise ValueError("OAuth owner does not match the requested channel.")
            video = api.get_video(video_id)
            if video.ref.channel_id != confirm_channel or video.ref.remote_id != video_id:
                raise ValueError("Video does not belong to the requested channel.")
            tracks = provider.read_caption_inventory(video_id)
            report = {"video_id": video_id, "channel_id": confirm_channel, "tracks": tracks, "provider_writes": 0}
            if download_track is not None and output is not None:
                if download_track not in tracks:
                    raise ValueError("Caption ID is not in the exact video inventory.")
                data = provider.download_caption_srt(download_track)
                with output.open("xb") as stream:
                    stream.write(data)
                report["download"] = {
                    "caption_id": download_track,
                    "path": str(output),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "bytes": len(data),
                }
            console.print_json(data=report)
        finally:
            provider.close()
            api.close()
    except (OSError, ValueError, AccountNotFoundError, YouTubeApiError, YouTubeReleaseProviderError) as exc:
        console.print(f"[red]Caption read stopped:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("add-caption")
def add_caption(
    video_id: Annotated[str, typer.Argument(help="Exact existing video ID")],
    srt: Annotated[Path, typer.Option("--srt", help="Reviewed source-aligned UTF-8 SRT")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    language: Annotated[str, typer.Option("--language")],
    name: Annotated[str, typer.Option("--name")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Preview or add one manual subtitle; never replace or replay an existing track."""
    prepare_windows_youtube_console()
    try:
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None or not video_id.strip():
            raise ValueError("Registered channel and exact video ID are required.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        validate_caption_identity(language, name)
        if srt.suffix.lower() != ".srt" or srt.stat().st_size > 100_000_000:
            raise ValueError("Use a reviewed SRT within the provider's 100 MB limit.")
        data = srt.read_bytes()
        digest = canonical_srt_sha256(data)
        root = get_settings().data_dir
        if execute and not root.is_absolute():
            raise ValueError("Use the verified absolute VCM_DATA_DIR.")
        store, config, api = _components(account, client_secret)
        provider = YouTubeReleaseProvider(client_config=config, token_store=store, account_alias=account)
        lock = root / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        reports = root / "reports"
        identity = [confirm_channel, video_id, language.casefold()]
        key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        prefix = f"youtube-caption-insert-{key}-"
        try:
            with (
                local_youtube_write_lock(lock, account=account, channel_id=confirm_channel)
                if execute
                else nullcontext()
            ):
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                    raise ValueError("OAuth owner does not match the requested channel.")
                video = api.get_video(video_id)
                if video.ref.channel_id != confirm_channel or video.ref.remote_id != video_id:
                    raise ValueError("Video does not belong to the requested channel.")
                if not video.duration_seconds:
                    raise ValueError("Exact video duration is required.")
                canonical_srt_sha256(data, duration_seconds=video.duration_seconds)
                tracks = provider.read_caption_inventory(video_id)
                for path in sorted(reports.glob(f"{prefix}*.json")):
                    prior = _read_optional_youtube_recovery_json(path)
                    if (
                        prior is None
                        or prior.get("identity") != identity
                        or prior.get("status") not in {"pending_reconciliation", "verified", "confirmed_absent"}
                        or not isinstance(prior.get("name"), str)
                        or not isinstance(prior.get("srt_sha256"), str)
                        or not isinstance(prior.get("before_track_ids"), list)
                        or not all(isinstance(track_id, str) for track_id in prior["before_track_ids"])
                    ):
                        raise ValueError("Invalid caption journal; reconcile without replay.")
                    if prior["status"] == "verified":
                        if prior["name"] == name and not manual_caption_ids(tracks, language, name):
                            raise ValueError(
                                "Previously verified caption is missing; no replay. Reconcile its removal."
                            )
                        continue
                    if prior["status"] != "pending_reconciliation":
                        continue
                    verified = provider.verified_caption_id(
                        tracks,
                        language=language,
                        name=prior["name"],
                        srt_sha256=prior["srt_sha256"],
                        expected_id=prior.get("caption_id"),
                    )
                    if verified is None or not set(prior["before_track_ids"]) <= set(tracks):
                        raise ValueError("Earlier caption insertion is unresolved; no POST sent.")
                    if execute:
                        _write_json(path, {**prior, "status": "verified", "caption_id": verified})
                existing = manual_caption_ids(tracks, language, name)
                if existing:
                    verified = provider.verified_caption_id(tracks, language=language, name=name, srt_sha256=digest)
                    if verified is None:
                        raise ValueError("Existing manual caption differs or is not serving; no replacement.")
                    console.print_json(data={"status": "already_verified", "caption_id": verified})
                    return
                if not execute:
                    console.print_json(
                        data={
                            "status": "dry_run_ready",
                            "video_id": video_id,
                            "srt_sha256": digest,
                            "provider_writes": 0,
                        }
                    )
                    return
                path = reports / f"{prefix}{uuid.uuid4().hex}.json"
                record = {
                    "identity": identity,
                    "name": name,
                    "srt_sha256": digest,
                    "source_sha256": hashlib.sha256(data).hexdigest(),
                    "before_track_ids": sorted(tracks),
                    "status": "pending_reconciliation",
                }
                result = provider.insert_caption_srt(
                    video_id=video_id,
                    channel_id=confirm_channel,
                    language=language,
                    name=name,
                    srt=data,
                    expected_before=tracks,
                    before_dispatch=lambda: _write_json(path, record),
                )
                if path.exists():
                    status = (
                        result.provider_effect
                        if result.provider_effect in {"verified", "confirmed_absent"}
                        else "pending_reconciliation"
                    )
                    _write_json(
                        path, {**record, "status": status, "caption_id": result.remote_id, "evidence": result.evidence}
                    )
                console.print_json(data={"provider_effect": result.provider_effect, "caption_id": result.remote_id})
                if result.provider_effect != "verified":
                    raise typer.Exit(code=2)
        finally:
            provider.close()
            api.close()
    except (
        OSError,
        ValueError,
        AccountNotFoundError,
        YouTubeApiError,
        YouTubeWriteError,
        YouTubeReleaseProviderError,
    ) as exc:
        console.print(f"[red]Caption insertion stopped:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("rename-playlist")
def rename_playlist(
    playlist_id: Annotated[str, typer.Argument(help="Exact existing playlist ID")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    title: Annotated[str, typer.Option("--title", help="Requested new primary title")],
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Preview or rename one owned playlist without touching videos or membership."""
    prepare_windows_youtube_console()
    try:
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None or not playlist_id.strip() or not title.strip():
            raise ValueError("Registered channel, exact playlist ID and nonblank title are required.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        root = get_settings().data_dir
        if execute and not root.is_absolute():
            raise ValueError("Use the verified absolute VCM_DATA_DIR.")
        store, config, api = _components(account, client_secret)
        provider = YouTubeReleaseProvider(client_config=config, token_store=store, account_alias=account)
        lock = root / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        reports = root / "reports"
        key = hashlib.sha256(json.dumps([confirm_channel, playlist_id]).encode()).hexdigest()
        prefix = f"youtube-playlist-rename-{key}-"
        try:
            with (
                local_youtube_write_lock(lock, account=account, channel_id=confirm_channel)
                if execute
                else nullcontext()
            ):
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                    raise ValueError("OAuth owner does not match the requested channel.")
                before = provider.read_playlist_metadata(playlist_id, channel_id=confirm_channel)
                after = playlist_rename_target(before, title)
                for path in sorted(reports.glob(f"{prefix}*.json")):
                    prior = _read_optional_youtube_recovery_json(path)
                    if (
                        prior is None
                        or prior.get("playlist_id") != playlist_id
                        or prior.get("channel_id") != confirm_channel
                        or prior.get("status") not in {"pending_reconciliation", "verified", "confirmed_absent"}
                    ):
                        raise ValueError("Invalid playlist rename journal; reconcile without replay.")
                    if prior["status"] != "pending_reconciliation":
                        continue
                    if before != prior.get("after"):
                        raise ValueError("Earlier playlist rename effect is unresolved; no PUT sent.")
                    if execute:
                        _write_json(path, {**prior, "status": "verified", "verified_by": "independent_readback"})
                if not execute or before == after:
                    console.print_json(
                        data={
                            "playlist_id": playlist_id,
                            "before_title": before["snippet"]["title"],
                            "after_title": title,
                            "status": "already_verified" if before == after else "dry_run_ready",
                            "provider_writes": 0,
                        }
                    )
                    return
                path = reports / f"{prefix}{uuid.uuid4().hex}.json"
                record = {
                    "playlist_id": playlist_id,
                    "channel_id": confirm_channel,
                    "before": before,
                    "after": after,
                    "status": "pending_reconciliation",
                }
                result = provider.rename_playlist(
                    playlist_id=playlist_id,
                    channel_id=confirm_channel,
                    expected_before=before,
                    new_title=title,
                    before_dispatch=lambda: _write_json(path, record),
                )
                if path.exists():
                    status = (
                        result.provider_effect
                        if result.provider_effect in {"verified", "confirmed_absent"}
                        else "pending_reconciliation"
                    )
                    _write_json(path, {**record, "status": status, "evidence": result.evidence})
                console.print_json(data={"playlist_id": playlist_id, "provider_effect": result.provider_effect})
                if result.provider_effect != "verified":
                    raise typer.Exit(code=2)
        finally:
            provider.close()
            api.close()
    except (
        OSError,
        ValueError,
        AccountNotFoundError,
        YouTubeApiError,
        YouTubeWriteError,
        YouTubeReleaseProviderError,
    ) as exc:
        console.print(f"[red]Playlist rename stopped:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("apply-copy-fixes")
def apply_copy_fixes(
    plan: Annotated[Path, typer.Argument(help="JSON plan created by scripts/autofix_youtube_copy.py")],
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    confirm_channel: Annotated[
        str,
        typer.Option("--confirm-channel", help="Exact channel ID that every operation must target"),
    ] = "",
    execute: Annotated[
        bool,
        typer.Option("--execute", help="Apply changes after a successful full preflight"),
    ] = False,
    confirm_target: Annotated[
        str,
        typer.Option("--confirm-target", help="Lord God one-video write: type exact YouTube VIDEO_ID"),
    ] = "",
    confirm_after_sha256: Annotated[
        str,
        typer.Option("--confirm-after-sha256", help="Lord God write: type reviewed SHA of new description"),
    ] = "",
    max_operations: Annotated[
        int,
        typer.Option("--max-operations", min=1, max=500, help="Safety cap for one run"),
    ] = 100,
    backup_output: Annotated[Path | None, typer.Option("--backup-output")] = None,
    result_output: Annotated[Path | None, typer.Option("--result-output")] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
    confirm_chapter_review_sha256: Annotated[
        str, typer.Option("--confirm-chapter-review-sha256", help="Exact approved chapter review file SHA-256")
    ] = "",
) -> None:
    """Preflight or apply description-guarded fixes with retries, postflight, and rollback."""

    prepare_windows_youtube_console()
    settings = get_settings()
    try:
        payload = _load_copy_fix_plan(plan)
        exact_format = payload.get("ruleset") == FORMAT_RULESET
        # Project-bound YouTube display/retired-contact rules run BEFORE any OAuth or API use.
        require_lord_god_youtube_presentation(payload)
        raw_operations = payload["operations"]
        operations = [item for item in raw_operations if isinstance(item, dict)]
        if not operations:
            raise ValueError("Copy-fix plan has no operations.")
        if len(operations) > max_operations:
            raise ValueError(f"Plan has {len(operations)} operations, above --max-operations {max_operations}.")
        if not confirm_channel:
            raise ValueError("--confirm-channel with the exact YouTube channel ID is required.")
        _require_lord_god_copy_execute_confirmation(
            payload,
            operations,
            execute=execute,
            confirm_channel=confirm_channel,
            confirm_target=confirm_target,
            confirm_after_sha256=confirm_after_sha256,
        )
        require_chapter_release(payload, execute=execute, confirm_review_sha256=confirm_chapter_review_sha256)
        intent_path = None
        if exact_format and execute:
            if account != "fedor-milovanov":
                raise ValueError("Historical format execution requires the canonical Lord God OAuth alias")
            intent_path = format_intent_path(settings.data_dir, operations[0]["video_id"])
            require_no_format_intent(intent_path)
        store, _, writer = _writer_components(account, client_secret)
    except (AccountNotFoundError, OSError, ValueError) as exc:
        console.print(f"[red]Cannot load copy-fix plan:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    lock_path = settings.data_dir / "locks" / f"youtube-{account}-{confirm_channel}.lock"
    lock_context = (
        local_youtube_write_lock(lock_path, account=account, channel_id=confirm_channel) if execute else nullcontext()
    )

    quota_context = writer.reserve_exact_description_execution() if exact_format and execute else nullcontext()
    try:
        with lock_context, quota_context:
            if intent_path is not None:
                require_no_format_intent(intent_path)
            try:
                with console.status(f"Preflighting {len(operations)} descriptions against live YouTube…"):
                    preflight = preflight_copy_operations(
                        operations,
                        confirm_channel=confirm_channel,
                        writer=writer,
                        **({"require_exact_state": True} if payload.get("ruleset") == FORMAT_RULESET else {}),
                        require_plan_title=(
                            payload.get("target_channel_id") == LORD_GOD_OWNER_CHANNEL
                            and payload.get("project_key") == "lord-god-strength"
                        ),
                    )
            except (ValueError, YouTubeWriteError) as exc:
                console.print(f"[red]Preflight failed; nothing was changed:[/red] {exc}")
                raise typer.Exit(code=2) from exc

            console.print(
                f"[green]Preflight passed.[/green] Ready: {len(preflight.prepared)} | "
                f"Already applied: {preflight.already_applied} | "
                f"Revision drift tolerated: {preflight.revision_drift_tolerated} | "
                f"Channel: {confirm_channel}"
            )
            if not execute:
                if exact_format:
                    console.print(
                        "Exact historical dry-run only; independent approval and reviewed shared quota required."
                    )
                else:
                    console.print("Dry-run only. Re-run with --execute after authorizing --write access.")
                return

            try:
                token = store.load_token(account)
            except (OSError, ValueError) as exc:
                console.print(f"[red]Cannot read OAuth token:[/red] {exc}")
                raise typer.Exit(code=2) from exc
            if YOUTUBE_FORCE_SSL_SCOPE not in token.scopes:
                console.print(
                    "[red]Stored OAuth token is read-only.[/red] Run:\n"
                    f"video-manager youtube login --account {account} --write --force"
                )
                raise typer.Exit(code=2)

            if not preflight.prepared:
                console.print("[bold green]Nothing to change; every operation is already applied.[/bold green]")
                return

            timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
            if backup_output is None:
                backup_output = settings.data_dir / "reports" / f"youtube-copy-backup-{timestamp}.json"
            if result_output is None:
                result_output = settings.data_dir / "reports" / f"youtube-copy-apply-{timestamp}.json"

            # The exact approved chapter artifact may have changed during preflight.
            try:
                require_chapter_release(payload, execute=True, confirm_review_sha256=confirm_chapter_review_sha256)
            except (OSError, ValueError) as exc:
                console.print(f"[red]Chapter release blocked; no YouTube write:[/red] {exc}")
                raise typer.Exit(code=2) from exc

            # Before dispatching a YouTube write, reserve both unique journal
            # paths and prove that their volume has sufficient free space.
            # Existing backups/results are immutable recovery evidence.
            try:
                reserve_youtube_copy_journals(
                    plan_path=plan,
                    backup_output=backup_output,
                    result_output=result_output,
                )
            except (OSError, ValueError) as exc:
                console.print(f"[red]Output safety preflight failed; no YouTube write:[/red] {exc}")
                raise typer.Exit(code=2) from exc

            backup_payload = {
                "schema_name": "video-manager.youtube-copy-backup",
                "schema_version": 2,
                "created_at": datetime.now(UTC).isoformat(),
                "source_plan": str(plan),
                "account": account,
                "channel_id": confirm_channel,
                "already_applied": preflight.already_applied,
                "revision_drift_tolerated": preflight.revision_drift_tolerated,
                "operations": preflight.prepared,
            }
            _write_json(backup_output, backup_payload)
            console.print(f"Backup written before mutation → {backup_output}")

            attempted: list[dict[str, Any]] = []
            applied: list[dict[str, Any]] = []
            rollback_results: list[dict[str, Any]] = []
            result: dict[str, Any] = {
                "schema_name": "video-manager.youtube-copy-apply-result",
                "schema_version": 2,
                "started_at": datetime.now(UTC).isoformat(),
                "source_plan": str(plan),
                "backup": str(backup_output),
                "account": account,
                "channel_id": confirm_channel,
                "status": "running",
                "summary": {
                    "planned": len(operations),
                    "prepared": len(preflight.prepared),
                    "already_applied": preflight.already_applied,
                    "revision_drift_tolerated": preflight.revision_drift_tolerated,
                    "attempted": 0,
                    "applied": 0,
                    "postflight_verified": 0,
                    "rollback_safe_original": 0,
                    "rollback_failed": 0,
                },
                "attempted": attempted,
                "applied": applied,
                "postflight_failures": [],
                "rollback": rollback_results,
            }
            _write_json(result_output, result)

            failure: str | None = None
            interrupted: BaseException | None = None
            quota_reconciliation_pending = False
            try:
                for operation in preflight.prepared:
                    attempt_record = {
                        "video_id": operation["video_id"],
                        "title": operation["title"],
                        "started_at": datetime.now(UTC).isoformat(),
                        "status": "attempting",
                    }
                    attempted.append(attempt_record)
                    result["summary"]["attempted"] = len(attempted)
                    _write_json(result_output, result)

                    if intent_path is not None:
                        persist_format_intent(
                            intent_path, payload, result_path=result_output, backup_path=backup_output
                        )
                        # The immutable marker is retained even when the next GET fails.
                    verified = writer.replace_description(
                        **({"require_exact_state": True} if exact_format else {}),
                        video_id=str(operation["video_id"]),
                        expected_channel_id=str(operation["channel_id"]),
                        expected_revision=str(operation["expected_revision"]),
                        expected_description=str(operation["before_description"]),
                        new_description=str(operation["after_description"]),
                    )
                    attempt_record["status"] = "verified"
                    attempt_record["finished_at"] = datetime.now(UTC).isoformat()
                    applied.append(
                        {
                            **operation,
                            "after_revision": verified.revision,
                            "verified": True,
                        }
                    )
                    result["summary"]["applied"] = len(applied)
                    _write_json(result_output, result)
                    console.print(f"[green]Updated and verified[/green] {verified.video_id} — {verified.title}")

                if exact_format:
                    verify_exact_description_postflight(
                        preflight.prepared[0], confirm_channel=confirm_channel, writer=writer, verified=verified
                    )
                    postflight_failures = []
                else:
                    postflight_failures = verify_copy_operations(
                        preflight.prepared,
                        confirm_channel=confirm_channel,
                        writer=writer,
                    )
                result["postflight_failures"] = postflight_failures
                if postflight_failures:
                    failed_ids = ", ".join(item["video_id"] for item in postflight_failures)
                    raise YouTubeWriteError(f"Final batch postflight failed for: {failed_ids}")
                result["summary"]["postflight_verified"] = len(preflight.prepared)
            except BaseException as exc:  # preserve journal even on Ctrl+C or unexpected runtime failures
                interrupted = exc
                failure = f"{type(exc).__name__}: {exc}"
                # Quota may disappear AFTER YouTube has accepted and verified the PUT.
                # An immediate rollback would use another quota-costly PUT and could
                # undo a successful change. Persist the unknown terminal state instead.
                quota_reconciliation_pending = bool(attempted) and (exact_format or _is_youtube_quota_exhaustion(exc))
                if quota_reconciliation_pending:
                    console.print(
                        "[yellow]YouTube write result requires reconciliation; "
                        "no rollback or replay. Fresh owner reconciliation is required.[/yellow]"
                    )
                else:
                    console.print(f"[red]Apply failed; starting guarded rollback:[/red] {exc}")

            if failure is not None:
                if quota_reconciliation_pending:
                    result["status"] = "pending_reconciliation"
                    result["error"] = failure
                else:
                    for operation in reversed(preflight.prepared[: len(attempted)]):
                        video_id = str(operation["video_id"])
                        try:
                            restored = writer.restore_description_if_current(
                                video_id=video_id,
                                expected_channel_id=str(operation["channel_id"]),
                                expected_current_description=str(operation["after_description"]),
                                restore_description=str(operation["before_description"]),
                            )
                            rollback_results.append(
                                {
                                    "video_id": video_id,
                                    "status": "safe_original",
                                    "revision": restored.revision,
                                }
                            )
                            console.print(f"[yellow]Rollback safe/original[/yellow] {video_id}")
                        except YouTubeWriteError as rollback_exc:
                            rollback_results.append(
                                {"video_id": video_id, "status": "failed", "error": str(rollback_exc)}
                            )
                            console.print(f"[red]Rollback failed[/red] {video_id}: {rollback_exc}")
                        result["summary"]["rollback_safe_original"] = sum(
                            item["status"] == "safe_original" for item in rollback_results
                        )
                        result["summary"]["rollback_failed"] = sum(
                            item["status"] == "failed" for item in rollback_results
                        )
                        _write_json(result_output, result)

                    rollback_failed = int(result["summary"]["rollback_failed"])
                    result["status"] = "failed_rolled_back" if rollback_failed == 0 else "failed_partial_rollback"
                    result["error"] = failure
            else:
                result["status"] = "owner_verified_public_qa_pending" if exact_format else "completed"

            result["finished_at"] = datetime.now(UTC).isoformat()
            _write_json(result_output, result)
            console.print(f"Result log → {result_output}")

            if failure is not None:
                if isinstance(interrupted, KeyboardInterrupt):
                    raise interrupted
                raise typer.Exit(code=2)
            if exact_format:
                console.print(
                    "[green]Exact owner postflight verified; public chapter recognition remains pending.[/green]"
                )
            else:
                console.print(
                    f"[bold green]Completed {len(applied)} verified description updates; "
                    f"final postflight verified the whole batch.[/bold green]"
                )
    except (YouTubeWriteError, ValueError, OSError) as exc:
        console.print(f"[red]YouTube write safety error:[/red] {exc}")
        raise typer.Exit(code=2) from exc


def _read_optional_youtube_recovery_json(path: Path) -> dict[str, Any] | None:
    """An absent journal is a reported uncertainty; a corrupt one is an error."""

    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read YouTube recovery evidence at {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"YouTube recovery evidence at {path} is not a JSON object.")
    return value


def _reply_retirement_evidence(plan: dict[str, Any]) -> dict[str, Any]:
    """Bind retirement to the frozen reply, not to an inferred provider outcome."""
    if validate_comment_plan(plan) or plan.get("mode") != "reviewed-comment-reply":
        raise ValueError("Exact reviewed reply plan required for retirement.")
    operation = plan["operations"][0]
    key = hashlib.sha256(
        json.dumps(
            [
                plan["channel_id"],
                operation["video_id"],
                ["reply", operation["expected_comment_id"], operation["comment_sha256"]],
            ]
        ).encode("utf-8")
    ).hexdigest()
    return {
        "status": "retired_no_replay",
        "provider_outcome": "unknown",
        "provider_writes": 0,
        "effect_key": key,
        "plan_sha256": plan["plan_sha256"],
        "channel_id": plan["channel_id"],
        "video_id": operation["video_id"],
        "parent_comment_id": operation["expected_comment_id"],
        "observed_owner_replies": operation["expected_owned_comments"],
        "observation": "two_complete_unchanged_inventories_without_matching_reply",
    }


def _require_safe_comment_history(
    reports: Path, *, channel_id: str, video_id: str, first: bool, reply_parent_id: str | None = None
) -> None:
    """Under the channel write lock, preserve earlier intent across edited plans."""
    for path in sorted(reports.glob("youtube-comment-add-*-intent.json")):
        prior = _read_optional_youtube_recovery_json(path)
        if prior is None:
            raise ValueError("Comment intent disappeared during reconciliation; no POST sent.")
        prior_plan = prior.get("plan")
        if not isinstance(prior_plan, dict) or not prior_plan.get("channel_id"):
            raise ValueError(f"Unidentifiable comment intent requires reconciliation: {path.name}")
        if prior_plan["channel_id"] != channel_id:
            continue
        operations = prior_plan.get("operations")
        if (
            not isinstance(operations, list)
            or len(operations) != 1
            or not isinstance(operations[0], dict)
            or not operations[0].get("video_id")
        ):
            raise ValueError(f"Unidentifiable comment intent requires reconciliation: {path.name}")
        operation = operations[0]
        if operation["video_id"] != video_id:
            continue
        if first and operation.get("action") != "reply":
            # A prior top-level attempt cannot be superseded by another first create.
            raise ValueError("Earlier comment intent for this video requires reconciliation; no first POST sent.")
        result_path = path.with_name(path.name.removesuffix("-intent.json") + "-result.json")
        result = _read_optional_youtube_recovery_json(result_path)
        # A retired ambiguous reply is still unknown. Only an independent new
        # reply to another parent can proceed; same-parent and non-reply writes
        # retain the original conservative guard. A positive receipt, if later
        # recovered, follows the existing validation path.
        if (
            result is None
            and reply_parent_id
            and operation.get("action") == "reply"
            and operation.get("expected_comment_id") != reply_parent_id
        ):
            retirement = _read_optional_youtube_recovery_json(
                path.with_name(path.name.removesuffix("-intent.json") + "-retirement.json")
            )
            if retirement is not None:
                evidence = _reply_retirement_evidence(prior_plan)
                if (
                    prior.get("status") == "may_exist"
                    and prior.get("effect_key") == evidence["effect_key"]
                    and path.name == f"youtube-comment-add-{evidence['effect_key']}-intent.json"
                    and retirement == evidence
                ):
                    continue
        if (
            result is None
            or validate_comment_plan(prior_plan)
            or result.get("status") != "verified"
            or result.get("channel_id") != channel_id
            or result.get("video_id") != video_id
            or not result.get("comment_id")
            or result.get("comment_sha256") != operation.get("comment_sha256")
            or (
                operation.get("action") == "update" and result.get("comment_id") != operation.get("expected_comment_id")
            )
            or (
                operation.get("action") == "reply"
                and result.get("parent_comment_id") != operation.get("expected_comment_id")
            )
            or (
                operation.get("action") == "reply_update"
                and (
                    result.get("comment_id") != operation.get("expected_reply_id")
                    or result.get("parent_comment_id") != operation.get("expected_comment_id")
                )
            )
            or result.get("plan_sha256") != prior_plan.get("plan_sha256")
        ):
            raise ValueError("Earlier unresolved comment intent for this video requires reconciliation; no POST sent.")


@youtube_app.command("retire-comment-reply")
def retire_comment_reply(
    plan: Annotated[Path, typer.Argument(help="Original frozen uncertain reply plan")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")],
    record: Annotated[
        bool, typer.Option("--record", help="Retire the exact attempt locally without asserting a provider outcome")
    ] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Stop pursuing an uncertain reply; preserve its intent and prohibit replay."""
    prepare_windows_youtube_console()
    try:
        payload = json.loads(plan.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Expected a comment plan object.")
        evidence = _reply_retirement_evidence(payload)
        if (
            payload["account_alias"] != account
            or evidence["channel_id"] != confirm_channel
            or evidence["plan_sha256"] != confirm_plan_sha256
        ):
            raise ValueError("Exact original reply plan and identity required.")
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None:
            raise ValueError("Unregistered YouTube channel.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        operation = payload["operations"][0]
        video_id = operation["video_id"]
        root = get_settings().data_dir
        if not root.is_absolute():
            raise ValueError("Use the verified absolute VCM_DATA_DIR.")
        effect_key = evidence["effect_key"]
        intent = root / "reports" / f"youtube-comment-add-{effect_key}-intent.json"
        receipt = intent.with_name(intent.name.removesuffix("-intent.json") + "-result.json")
        retirement = intent.with_name(intent.name.removesuffix("-intent.json") + "-retirement.json")
        lock = root / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        store, config, api = _components(account, client_secret)
        writer = YouTubeCommentWriter(client_config=config, token_store=store, account_alias=account)
        try:
            with local_youtube_write_lock(lock, account=account, channel_id=confirm_channel):
                prior = _read_optional_youtube_recovery_json(intent)
                if (
                    prior is None
                    or prior.get("status") != "may_exist"
                    or prior.get("plan") != payload
                    or prior.get("effect_key") != effect_key
                    or receipt.exists()
                ):
                    raise ValueError("Exact unresolved frozen reply intent required.")
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                    raise ValueError("OAuth owner does not match the reviewed channel.")
                identity = writer.read_video_identity(video_id)
                if (
                    identity.video_id != video_id
                    or identity.channel_id != confirm_channel
                    or identity.privacy_status != "public"
                    or identity.title != operation["video_title"]
                ):
                    raise ValueError("Exact public video identity or reviewed title mismatch.")

                def inventory() -> dict[str, str]:
                    rows = [
                        item
                        for item in writer.read_reply_context(
                            parent_id=operation["expected_comment_id"],
                            video_id=video_id,
                            channel_id=confirm_channel,
                            expected_parent_author=operation["expected_parent_author_channel_id"],
                            expected_parent_text=operation["expected_comment_text"],
                            max_pages=10,
                            require_can_reply=False,
                        )
                        if item.author_channel_id == confirm_channel
                    ]
                    current = {item.comment_id: item.text_sha256 for item in rows}
                    if len(current) != len(rows) or any(
                        comments_equivalent(item.text, operation["comment_text"]) for item in rows
                    ):
                        raise ValueError("Matching or duplicate reply requires positive reconciliation.")
                    return current

                if (
                    inventory() != evidence["observed_owner_replies"]
                    or inventory() != evidence["observed_owner_replies"]
                ):
                    raise ValueError("Reviewed owner reply inventory changed; no retirement recorded.")
                existing = _read_optional_youtube_recovery_json(retirement)
                if existing is not None and existing != evidence:
                    raise ValueError("Conflicting retirement evidence; no record written.")
                if record and existing is None:
                    with retirement.open("x", encoding="utf-8") as handle:
                        json.dump(evidence, handle, ensure_ascii=False, indent=2)
                        handle.flush()
                        os.fsync(handle.fileno())
                console.print_json(data={**evidence, "retirement_recorded": record or existing is not None})
        finally:
            writer.close()
            api.close()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        TimeoutError,
        AccountNotFoundError,
        YouTubeApiError,
        YouTubeWriteError,
    ) as exc:
        console.print(f"[red]Read-only reply retirement stopped:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("reconcile-comment-add")
def reconcile_comment_add(
    plan: Annotated[Path, typer.Argument(help="Original frozen additional-comment plan")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")],
    comment_id: Annotated[str, typer.Option("--comment-id")],
    current_title: Annotated[str, typer.Option("--current-title")],
    confirm_owner_map_sha256: Annotated[str, typer.Option("--confirm-owner-map-sha256")],
    record: Annotated[
        bool, typer.Option("--record", help="Persist a local positive reconciliation receipt only")
    ] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Reconcile a positive additional-comment effect after a concurrent owner edit; no provider writes."""
    from video_channel_manager.platforms.youtube.copy_plan import canonical_sha256

    prepare_windows_youtube_console()
    try:
        payload = json.loads(plan.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or validate_comment_plan(payload):
            raise ValueError("Invalid original comment plan.")
        if (
            payload["mode"] != "reviewed-additional-comment"
            or payload["account_alias"] != account
            or payload["channel_id"] != confirm_channel
            or payload["plan_sha256"] != confirm_plan_sha256
        ):
            raise ValueError("Exact original additional-comment plan and identity required.")
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None:
            raise ValueError("Unregistered YouTube channel.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        operation = payload["operations"][0]
        video_id = operation["video_id"]
        expected = operation["expected_owned_comments"]
        if not expected or not comment_id.strip() or comment_id in expected:
            raise ValueError("Expected a newly created additional comment, not an earlier owner comment.")
        root = get_settings().data_dir
        if not root.is_absolute():
            raise ValueError("Use the verified absolute VCM_DATA_DIR.")
        effect_key = hashlib.sha256(
            json.dumps([confirm_channel, video_id, operation["comment_sha256"]]).encode("utf-8")
        ).hexdigest()
        intent = root / "reports" / f"youtube-comment-add-{effect_key}-intent.json"
        receipt = intent.with_name(intent.name.removesuffix("-intent.json") + "-result.json")
        lock = root / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        store, config, api = _components(account, client_secret)
        writer = YouTubeCommentWriter(client_config=config, token_store=store, account_alias=account)
        try:
            with local_youtube_write_lock(lock, account=account, channel_id=confirm_channel):
                prior = _read_optional_youtube_recovery_json(intent)
                if (
                    prior is None
                    or prior.get("status") != "may_exist"
                    or prior.get("plan") != payload
                    or prior.get("effect_key") != effect_key
                    or receipt.exists()
                ):
                    raise ValueError("Exact unresolved frozen intent required; no reconciliation replay.")
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                    raise ValueError("OAuth owner does not match the reviewed channel.")
                identity = writer.read_video_identity(video_id)
                if (
                    identity.video_id != video_id
                    or identity.channel_id != confirm_channel
                    or identity.privacy_status != "public"
                    or identity.title != current_title
                ):
                    raise ValueError("Exact current owner video identity differs.")

                def inventory() -> dict[str, str]:
                    rows = [
                        item
                        for item in writer.list_top_level_comments(
                            video_id, strict_moderation=True, max_pages_per_status=10
                        )
                        if item.author_channel_id == confirm_channel
                    ]
                    result = {item.comment_id: item.text_sha256 for item in rows}
                    if len(result) != len(rows):
                        raise ValueError("Duplicate owner comment IDs; reconcile manually.")
                    return result

                live = inventory()
                if (
                    set(live) != set(expected) | {comment_id}
                    or live.get(comment_id) != operation["comment_sha256"]
                    or list(live.values()).count(operation["comment_sha256"]) != 1
                    or canonical_sha256(live) != confirm_owner_map_sha256
                ):
                    raise ValueError("Exact reviewed current owner map differs; no receipt written.")
                verified = writer.read_comment(comment_id, video_id=video_id, channel_id=confirm_channel)
                if (
                    verified.comment_id != comment_id
                    or verified.author_channel_id != confirm_channel
                    or verified.video_id != video_id
                    or verified.text_sha256 != operation["comment_sha256"]
                    or not comments_equivalent(verified.text, operation["comment_text"])
                    or inventory() != live
                ):
                    raise ValueError("Independent positive effect verification failed.")
                data = {
                    "status": "verified",
                    "video_id": video_id,
                    "channel_id": confirm_channel,
                    "comment_id": comment_id,
                    "comment_sha256": verified.text_sha256,
                    "plan_sha256": payload["plan_sha256"],
                    "existing_preserved": sorted(cid for cid in expected if live[cid] == expected[cid]),
                    "existing_changed": {
                        cid: {"before_sha256": expected[cid], "observed_sha256": live[cid]}
                        for cid in expected
                        if live[cid] != expected[cid]
                    },
                    "previous_title": operation["video_title"],
                    "current_title": current_title,
                    "current_owner_map_sha256": confirm_owner_map_sha256,
                    "reconciliation_mode": "positive-effect-current-owner-map-v1",
                    "provider_writes": 0,
                }
                if record:
                    with receipt.open("x", encoding="utf-8") as handle:
                        json.dump(data, handle, ensure_ascii=False, indent=2)
                        handle.flush()
                        os.fsync(handle.fileno())
                console.print_json(data={**data, "receipt_recorded": record})
        finally:
            writer.close()
            api.close()
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        TimeoutError,
        AccountNotFoundError,
        YouTubeApiError,
        YouTubeWriteError,
    ) as exc:
        console.print(f"[red]Read-only comment reconciliation stopped:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("apply-comment-add")
def apply_comment_add(
    plan: Annotated[Path, typer.Argument(help="Reviewed single first or additional comment plan")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Create one reviewed first or additional comment; never replace comments or replay an uncertain POST."""
    _apply_reviewed_comment(
        plan,
        account=account,
        confirm_channel=confirm_channel,
        confirm_plan_sha256=confirm_plan_sha256,
        execute=execute,
        client_secret=client_secret,
        update_only=False,
    )


@youtube_app.command("apply-comment-update")
def apply_comment_update(
    plan: Annotated[Path, typer.Argument(help="Reviewed single existing-comment update plan")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Update one exact reviewed existing comment through the same guarded journal and lock."""
    _apply_reviewed_comment(
        plan,
        account=account,
        confirm_channel=confirm_channel,
        confirm_plan_sha256=confirm_plan_sha256,
        execute=execute,
        client_secret=client_secret,
        update_only=True,
    )


@youtube_app.command("apply-comment-reply")
def apply_comment_reply(
    plan: Annotated[Path, typer.Argument(help="Reviewed exact parent and owner reply inventory")],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Reply once to an exact existing comment using the shared journal and channel lock."""
    _apply_reviewed_comment(
        plan,
        account=account,
        confirm_channel=confirm_channel,
        confirm_plan_sha256=confirm_plan_sha256,
        execute=execute,
        client_secret=client_secret,
        update_only=False,
        reply_only=True,
    )


@youtube_app.command("apply-comment-reply-update")
def apply_comment_reply_update(
    plan: Annotated[
        Path, typer.Argument(help="Reviewed exact parent, existing owner reply and complete reply inventory")
    ],
    account: Annotated[str, typer.Option("--account", "-a")],
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")],
    confirm_plan_sha256: Annotated[str, typer.Option("--confirm-plan-sha256")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Update one exact owner-authored reply in place; never create a replacement reply."""
    _apply_reviewed_comment(
        plan,
        account=account,
        confirm_channel=confirm_channel,
        confirm_plan_sha256=confirm_plan_sha256,
        execute=execute,
        client_secret=client_secret,
        update_only=False,
        reply_update_only=True,
    )


def _apply_reviewed_comment(
    plan: Path,
    *,
    account: str,
    confirm_channel: str,
    confirm_plan_sha256: str,
    execute: bool,
    client_secret: Path | None,
    update_only: bool,
    reply_only: bool = False,
    reply_update_only: bool = False,
) -> None:
    prepare_windows_youtube_console()
    try:
        payload = json.loads(plan.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("Expected a comment plan object.")
        errors = validate_comment_plan(payload)
        if errors:
            raise ValueError("; ".join(errors))
        mode = payload.get("mode")
        allowed_modes = (
            ("reviewed-comment-reply-update",)
            if reply_update_only
            else ("reviewed-comment-reply",)
            if reply_only
            else ("reviewed-comment-update",)
            if update_only
            else ("reviewed-first-comment", "reviewed-additional-comment")
        )
        if mode not in allowed_modes:
            raise ValueError(f"Expected plan mode: {', '.join(allowed_modes)}.")
        if payload["channel_id"] != confirm_channel or payload["account_alias"] != account:
            raise ValueError("Plan channel/account confirmation mismatch.")
        project = CHANNEL_ID_TO_PROJECT_KEY.get(confirm_channel)
        if project is None:
            raise ValueError("Unregistered YouTube channel.")
        require_youtube_project_identity(project_key=project, account_alias=account, channel_id=confirm_channel)
        operation = payload["operations"][0]
        video_id = operation["video_id"]
        text = operation["comment_text"]
        expected = operation["expected_owned_comments"]
        if execute and payload["plan_sha256"] != confirm_plan_sha256:
            raise ValueError("Execution requires the exact reviewed --confirm-plan-sha256.")
        settings = get_settings()
        root = settings.data_dir
        if execute and not root.is_absolute():
            raise ValueError("Use the verified absolute VCM_DATA_DIR for comment writes.")
        inventory_pages = 10
        first = mode == "reviewed-first-comment"
        update = mode == "reviewed-comment-update"
        reply = mode == "reviewed-comment-reply"
        reply_update = mode == "reviewed-comment-reply-update"
        # First creation is a single channel/video effect, regardless of edited text.
        # All mutations share the same journal namespace and unresolved-video guard.
        effect_subject: str | list[str] = "first-comment" if first else operation["comment_sha256"]
        if update:
            effect_subject = [
                "update",
                operation["expected_comment_id"],
                operation["expected_comment_sha256"],
                operation["comment_sha256"],
            ]
        if reply:
            effect_subject = ["reply", operation["expected_comment_id"], operation["comment_sha256"]]
        if reply_update:
            effect_subject = [
                "reply-update",
                operation["expected_comment_id"],
                operation["expected_reply_id"],
                operation["expected_reply_sha256"],
                operation["comment_sha256"],
            ]
        effect_key = hashlib.sha256(json.dumps([confirm_channel, video_id, effect_subject]).encode("utf-8")).hexdigest()
        reports = root / "reports"
        intent = reports / f"youtube-comment-add-{effect_key}-intent.json"
        receipt = reports / f"youtube-comment-add-{effect_key}-result.json"
        legacy_key = (
            effect_key
            if update or reply or reply_update
            else hashlib.sha256(
                json.dumps([confirm_channel, video_id, operation["comment_sha256"]]).encode("utf-8")
            ).hexdigest()
        )
        legacy_intent = reports / f"youtube-comment-add-{legacy_key}-intent.json"
        legacy_receipt = reports / f"youtube-comment-add-{legacy_key}-result.json"
        lock = root / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        store, config, api = _components(account, client_secret)
        writer = YouTubeCommentWriter(client_config=config, token_store=store, account_alias=account)

        def owned() -> list[Any]:
            if reply or reply_update:
                return [
                    item
                    for item in writer.read_reply_context(
                        parent_id=operation["expected_comment_id"],
                        video_id=video_id,
                        channel_id=confirm_channel,
                        expected_parent_author=operation["expected_parent_author_channel_id"],
                        expected_parent_text=operation["expected_comment_text"],
                        max_pages=inventory_pages,
                        require_can_reply=not reply_update,
                    )
                    if item.author_channel_id == confirm_channel
                ]
            return [
                item
                for item in writer.list_top_level_comments(
                    video_id, strict_moderation=True, max_pages_per_status=inventory_pages
                )
                if item.author_channel_id == confirm_channel
            ]

        def persist(path: Path, data: dict[str, Any]) -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as handle:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())

        def verify_and_record(comment_id: str, output: Path) -> None:
            verified = writer.read_comment(comment_id, video_id=video_id, channel_id=confirm_channel)
            if (
                verified.comment_id != comment_id
                or verified.author_channel_id != confirm_channel
                or verified.video_id != video_id
                or not comments_equivalent(verified.text, text)
                or verified.text_sha256 != operation["comment_sha256"]
                or (
                    (reply or reply_update)
                    and (
                        verified.raw.get("snippet", {}).get("parentId") != operation["expected_comment_id"]
                        or not isinstance(verified.raw.get("snippet", {}).get("textOriginal"), str)
                        or (reply and verified.comment_id in expected)
                        or (reply_update and verified.comment_id != operation["expected_reply_id"])
                    )
                )
            ):
                raise ValueError("Independent comment verification failed; reconcile without replay.")
            after_map = {item.comment_id: item.text_sha256 for item in owned()}
            if after_map != {**expected, verified.comment_id: operation["comment_sha256"]}:
                raise ValueError("Owner comment set changed; reconcile without replay.")
            persist(
                output,
                {
                    "status": "verified",
                    "video_id": video_id,
                    "channel_id": confirm_channel,
                    "comment_id": verified.comment_id,
                    "comment_sha256": verified.text_sha256,
                    "existing_preserved": sorted(
                        cid
                        for cid in expected
                        if cid
                        != (
                            operation["expected_comment_id"]
                            if update
                            else operation["expected_reply_id"]
                            if reply_update
                            else ""
                        )
                    ),
                    "plan_sha256": payload["plan_sha256"],
                    **({"parent_comment_id": operation["expected_comment_id"]} if reply or reply_update else {}),
                },
            )

        try:
            with local_youtube_write_lock(lock, account=account, channel_id=confirm_channel):
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.channel_id != confirm_channel:
                    raise ValueError("OAuth owner does not match reviewed channel.")
                reservation = (
                    (
                        writer.reserve_guarded_reply_update_wave(max_pages=inventory_pages)
                        if reply_update
                        else writer.reserve_guarded_reply_wave(max_pages=inventory_pages)
                        if reply
                        else writer.reserve_guarded_comment_wave(max_pages_per_status=inventory_pages)
                    )
                    if execute
                    else nullcontext()
                )
                with reservation:
                    identity = writer.read_video_identity(video_id)
                    if (
                        identity.video_id != video_id
                        or identity.channel_id != confirm_channel
                        or identity.privacy_status != "public"
                        or identity.title != operation["video_title"]
                    ):
                        raise ValueError("Exact public video identity or reviewed title mismatch.")
                    before = owned()
                    matches = [item for item in before if comments_equivalent(item.text, text)]
                    if len(matches) > 1:
                        raise ValueError("Duplicate matching owner comments require review; no POST sent.")
                    if matches:
                        match = matches[0]
                        if update and match.comment_id != operation["expected_comment_id"]:
                            raise ValueError("Matching text belongs to a different comment; no PUT sent.")
                        if reply_update and match.comment_id != operation["expected_reply_id"]:
                            raise ValueError("Matching text belongs to a different reply; no PUT sent.")
                        if {item.comment_id: item.text_sha256 for item in before} != {
                            **expected,
                            match.comment_id: match.text_sha256,
                        }:
                            raise ValueError(
                                "Existing match but reviewed owner comment state differs; reconcile without POST."
                            )
                        # Recover only a positive exact match against the original frozen intent.
                        # Dry-run never changes evidence; neither path can dispatch a second POST.
                        if execute:
                            pending = [
                                (path, result)
                                for path, result in dict.fromkeys(((intent, receipt), (legacy_intent, legacy_receipt)))
                                if path.exists() and not result.exists()
                            ]
                            if len(pending) > 1:
                                raise ValueError("Multiple unresolved comment intents require reconciliation.")
                            if pending:
                                prior_path, result_path = pending[0]
                                prior = _read_optional_youtube_recovery_json(prior_path)
                                if (
                                    prior is None
                                    or prior.get("status") != "may_exist"
                                    or prior.get("plan") != payload
                                    or prior.get("effect_key")
                                    != prior_path.name.removeprefix("youtube-comment-add-").removesuffix("-intent.json")
                                ):
                                    raise ValueError("Use the original frozen comment intent for reconciliation.")
                                verify_and_record(match.comment_id, result_path)
                                console.print(f"Reconciled: {match.comment_id}. Result: {result_path}")
                        console.print(f"Already present: {match.comment_id}. No new mutation sent.")
                        return
                    if intent.exists() or receipt.exists() or (first and legacy_receipt.exists()):
                        raise ValueError(
                            "Existing intent/result requires reconciliation; never replay an uncertain POST."
                        )
                    _require_safe_comment_history(
                        reports,
                        channel_id=confirm_channel,
                        video_id=video_id,
                        first=first,
                        reply_parent_id=operation["expected_comment_id"] if reply else None,
                    )
                    if {item.comment_id: item.text_sha256 for item in before} != expected:
                        raise ValueError("Reviewed owner comment state changed; no POST sent.")
                    console.print(f"Exact reviewed comment: {video_id}; existing comments preserved: {len(before)}.")
                    if not execute:
                        console.print("Dry-run only. No POST sent.")
                        return

                    def reserve_intent() -> None:
                        persist(intent, {"status": "may_exist", "plan": payload, "effect_key": effect_key})

                    if update:
                        result = writer.update_top_level_comment(
                            comment_id=operation["expected_comment_id"],
                            video_id=video_id,
                            expected_channel_id=confirm_channel,
                            expected_text=operation["expected_comment_text"],
                            new_text=text,
                            expected_owned_comments=expected,
                            strict_inventory_max_pages=inventory_pages,
                            before_dispatch=reserve_intent,
                            expected_video_title=operation["video_title"],
                            expected_privacy_status="public",
                        )
                        if result.comment_id != operation["expected_comment_id"]:
                            raise ValueError("Unexpected update comment ID; reconcile without replay.")
                    elif reply_update:
                        result = writer.update_reply(
                            parent_id=operation["expected_comment_id"],
                            reply_id=operation["expected_reply_id"],
                            video_id=video_id,
                            expected_channel_id=confirm_channel,
                            expected_video_title=operation["video_title"],
                            expected_parent_author=operation["expected_parent_author_channel_id"],
                            expected_parent_text=operation["expected_comment_text"],
                            expected_reply_text=operation["expected_reply_text"],
                            expected_owned_replies=expected,
                            new_text=text,
                            max_pages=inventory_pages,
                            before_dispatch=reserve_intent,
                        )
                        if result.comment_id != operation["expected_reply_id"]:
                            raise ValueError("Unexpected updated reply ID; reconcile without replay.")
                    elif reply:
                        result = writer.create_reply(
                            parent_id=operation["expected_comment_id"],
                            video_id=video_id,
                            expected_channel_id=confirm_channel,
                            expected_video_title=operation["video_title"],
                            expected_parent_author=operation["expected_parent_author_channel_id"],
                            expected_parent_text=operation["expected_comment_text"],
                            expected_owned_replies=expected,
                            text=text,
                            max_pages=inventory_pages,
                            before_dispatch=reserve_intent,
                        )
                    else:
                        result = writer.create_top_level_comment(
                            video_id=video_id,
                            expected_channel_id=confirm_channel,
                            text=text,
                            # First creates use the existing strict missing-only writer branch.
                            expected_owned_comments=None if first else expected,
                            strict_inventory_max_pages=inventory_pages,
                            before_dispatch=reserve_intent,
                            expected_video_title=operation["video_title"],
                            expected_privacy_status="public",
                        )
                    verify_and_record(result.comment_id, receipt)
                    console.print(f"Verified: {result.comment_id}. Result: {receipt}")
        finally:
            writer.close()
            api.close()
    except (OSError, ValueError, YouTubeWriteError, YouTubeApiError) as exc:
        console.print(f"Reviewed comment blocked or pending reconciliation: {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("apply-localization-fix")
def apply_localization_fix(
    plan: Annotated[Path, typer.Argument(help="Frozen one-video non-default-language correction JSON")],
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    confirm_target: Annotated[
        str, typer.Option("--confirm-target", help="Type exact VIDEO_ID@LOCALE for this one write")
    ] = "",
    confirm_after_sha256: Annotated[
        str, typer.Option("--confirm-after-sha256", help="Type exact reviewed SHA of the proposed new locale")
    ] = "",
    backup_output: Annotated[Path | None, typer.Option("--backup-output")] = None,
    result_output: Annotated[Path | None, typer.Option("--result-output")] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Guard one existing locale correction; never replay or auto-rollback."""
    prepare_windows_youtube_console()

    def sha(value: str) -> str:
        return "sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest()

    try:
        plan_bytes = plan.read_bytes()
        plan_digest = "sha256:" + hashlib.sha256(plan_bytes).hexdigest()
        payload = json.loads(plan_bytes)
        if not isinstance(payload, dict):
            raise ValueError("Expected localization plan object.")
        version = payload.get("schema_version")
        if (
            payload.get("schema_name") != "video-manager.youtube-localization-fix-plan"
            or type(version) is not int
            or version not in (1, 2)
        ):
            raise ValueError("Unsupported localization-fix plan schema.")
        tlp = version == 2
        if tlp:
            if payload.get("project_key") != "legendary-poet" or payload.get("channel_id") != confirm_channel:
                raise ValueError("Exact Legendary Poet project/channel confirmation required.")
            require_youtube_project_identity(
                project_key="legendary-poet", account_alias=account, channel_id=confirm_channel
            )
            if account != "legendary-poet" or confirm_channel != "UC-78ys2S3cQ3lpqgXfo-SvQ":
                raise ValueError("Canonical exact identity required.")
        else:
            if payload.get("project_key") != "lord-god-strength":
                raise ValueError("Incorrect project identity.")
            if payload.get("channel_id") != LORD_GOD_OWNER_CHANNEL or confirm_channel != LORD_GOD_OWNER_CHANNEL:
                raise ValueError("Exact Lord God channel confirmation required.")
        video_id = payload["video_id"]
        language = payload["language"]
        from video_channel_manager.platforms.youtube.tlp_metadata_policy import english_metadata_forbidden

        if tlp and english_metadata_forbidden(account, language):
            raise ValueError(
                "The Legendary Poet English metadata plans are retired by owner directive 2026-12-10. No OAuth or dispatch."
            )
        expected_title = payload["expected_title"]
        before_primary = payload["expected_primary_description"]
        expected_locales = payload["expected_localizations"]
        before_locale = payload["expected_localized_description"]
        after_locale = payload["after_description"]
        expected_snippet = payload["expected_snippet_fields"]
        expected_privacy = payload["expected_privacy"]
        expected_duration = payload["expected_duration"]
        if not all(
            isinstance(v, str) and v
            for v in (
                video_id,
                language,
                expected_title,
                before_primary,
                before_locale,
                after_locale,
                expected_privacy,
                expected_duration,
            )
        ):
            raise ValueError("Incomplete localization plan.")
        protected = ("title", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")
        absent = payload.get("absent_snippet_fields", []) if tlp else []
        if absent not in ([], ["defaultAudioLanguage"]):
            raise ValueError("Invalid absent snippet field declaration.")
        if not isinstance(expected_snippet, dict) or set(expected_snippet) != set(protected) - set(absent):
            raise ValueError("Incomplete expected snippet fields.")
        if tlp and (
            not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
            or language != "en-US"
            or expected_snippet.get("defaultLanguage") != "ru"
        ):
            raise ValueError("Exact video ID, Russian master and en-US target required.")
        if expected_snippet["title"] != expected_title or language == expected_snippet["defaultLanguage"]:
            raise ValueError("Only an existing non-default locale may be corrected.")
        if not isinstance(expected_locales, dict) or language not in expected_locales:
            raise ValueError("Missing frozen localization map.")
        if not all(
            isinstance(k, str)
            and k
            and isinstance(v, dict)
            and set(v) == {"title", "description"}
            and isinstance(v["title"], str)
            and v["title"]
            and isinstance(v["description"], str)
            for k, v in expected_locales.items()
        ):
            raise ValueError("Invalid frozen localization map.")
        if before_locale != expected_locales[language]["description"]:
            raise ValueError("Inconsistent target locale.")
        if (
            sha(before_primary) != payload.get("expected_primary_sha256")
            or sha(before_locale) != payload.get("before_sha256")
            or sha(after_locale) != payload.get("after_sha256")
        ):
            raise ValueError("Plan text SHA-256 mismatch.")
        if len(after_locale.encode("utf-8")) > 5000:
            raise ValueError("Localized description over 5,000 UTF-8 bytes.")
        new_title = expected_locales[language]["title"]
        before_title = new_title
        if tlp:
            new_title = payload["after_title"]
            if not isinstance(new_title, str) or not new_title.strip() or len(new_title.encode("utf-16-le")) // 2 > 100:
                raise ValueError("Invalid localized title.")
            if payload.get("before_title_sha256") != sha(before_title) or payload.get("after_title_sha256") != sha(
                new_title
            ):
                raise ValueError("Title SHA-256 mismatch.")
            fields = payload.get("fields")
            changed = [
                k
                for k, changed in (("title", before_title != new_title), ("description", before_locale != after_locale))
                if changed
            ]
            if not isinstance(fields, list) or fields != changed or not changed:
                raise ValueError("Exact changed field scope required.")
            if re.search(r"[\u0400-\u04ff]", new_title + after_locale):
                raise ValueError("English locale contains Cyrillic.")
            # Narrow URL evidence is separately checked and bound to review.
            after_urls = re.findall(r"https?://[^\s]+", after_locale)
            url_evidence = payload.get("url_removal_evidence", [])
            require_tlp_source_preservation(
                video_id=video_id,
                primary=before_primary,
                before=before_locale,
                after=after_locale,
                evidence=url_evidence,
            )
            foreign = {
                u.rstrip("/").lower()
                for key, values in PROJECT_LINK_PROFILES.items()
                if key != "legendary-poet"
                for u in values
            }
            if any(u.rstrip("/").lower() in foreign or "cabinet.vkvideo.ru" in u.lower() for u in after_urls):
                raise ValueError("Foreign project or private cabinet link.")
            if expected_locales.get("ru") != {"title": expected_title, "description": before_primary}:
                raise ValueError("Russian mirror mismatch.")
            # Review is independently supplied and hash-bound. The file is evidence
            # of the operator's review, not proof of legal rights by itself.
            if execute:
                review_path = Path(payload["review_path"])
                if not review_path.is_absolute() or not review_path.is_file():
                    raise ValueError("Absolute review evidence path required.")
                review_bytes = review_path.read_bytes()
                if payload.get("review_sha256") != "sha256:" + hashlib.sha256(review_bytes).hexdigest():
                    raise ValueError("Review evidence digest mismatch.")
                review = json.loads(review_bytes)
                expected_review = {
                    "schema": "tlp-localization-review-v1",
                    "project_key": "legendary-poet",
                    "channel_id": confirm_channel,
                    "video_id": video_id,
                    "locale": language,
                    "before_title_sha256": sha(before_title),
                    "after_title_sha256": sha(new_title),
                    "before_description_sha256": sha(before_locale),
                    "after_description_sha256": sha(after_locale),
                    "editorial_review": "APPROVED",
                    "rights_review": "APPROVED",
                }
                if not isinstance(review, dict) or any(review.get(k) != v for k, v in expected_review.items()):
                    raise ValueError("Exact editorial and rights review evidence required.")
                if review.get("url_removal_evidence", []) != url_evidence:
                    raise ValueError("URL removal evidence is not bound to review.")
                if not isinstance(review.get("reviewer"), str) or not review["reviewer"].strip():
                    raise ValueError("Review attribution required.")
                if datetime.fromisoformat(review["reviewed_at"]).utcoffset() is None:
                    raise ValueError("Offset-aware review time required.")
        elif source_preservation_issues(before_locale, after_locale) or presentation_issues(after_locale):
            raise ValueError("Localized editorial/source-preservation gate failed.")
        if execute and payload.get("provider_mutation_authorized") is not True:
            raise ValueError("This frozen plan has no explicit provider-write authorization.")
        confirmation_digest = plan_digest if tlp else sha(after_locale)
        if execute and (confirm_target != f"{video_id}@{language}" or confirm_after_sha256 != confirmation_digest):
            raise ValueError(
                "Executing localization requires independent --confirm-target VIDEO_ID@LOCALE "
                "and --confirm-after-sha256 matching the reviewed new text."
            )
        if expected_locales.get(expected_snippet["defaultLanguage"], {}).get("description") != before_primary:
            raise ValueError("Default-language locale differs from primary text; cannot safely PUT.")
        settings = get_settings()
        intent_path = None
        if tlp and execute:
            if not settings.data_dir.is_absolute():
                raise ValueError("Absolute canonical data directory required.")
            intent_path = (
                settings.data_dir / "youtube" / "localization-intents" / confirm_channel / f"{video_id}@{language}.json"
            )
            if intent_path.exists() or intent_path.is_symlink():
                raise ValueError("Existing same-target intent; reconcile independently, do not replay.")
            if backup_output is None or result_output is None:
                raise ValueError("Separate backup and result paths required.")
            if len({x.resolve() for x in (plan, review_path, intent_path, backup_output, result_output)}) != 5:
                raise ValueError("Plan/review/intent/output paths must be distinct.")
        store, config, writer = _writer_components(account, client_secret)
    except (OSError, KeyError, TypeError, ValueError, AccountNotFoundError) as exc:
        console.print(f"[red]Localization plan rejected; no provider write:[/red] {exc}")
        raise typer.Exit(code=2) from exc

    lock_path = settings.data_dir / "locks" / f"youtube-{account}-{confirm_channel}.lock"
    lock = (
        local_youtube_write_lock(lock_path, account=account, channel_id=confirm_channel) if execute else nullcontext()
    )
    try:
        with lock, ExitStack() as stack:
            try:
                if intent_path is not None and (intent_path.exists() or intent_path.is_symlink()):
                    raise ValueError("Existing same-target intent; reconcile independently, do not replay.")
                api = YouTubeApiClient(client_config=config, token_store=store, account_alias=account)
                channels = api.list_my_channels()
                if len(channels) != 1 or channels[0].ref.remote_id != confirm_channel:
                    raise ValueError("OAuth owner-channel proof failed.")
                # Owner proof uses a separate reader; reserve after it so the
                # writer's own shared reservation covers every following GET.
                if tlp and execute:
                    stack.enter_context(writer.reserve_localization_execution())
                current = writer.read_description(video_id)
                sn = current.raw.get("snippet") or {}

                def snippet_fields(value: dict[str, Any]) -> dict[str, Any]:
                    return (
                        {k: value[k] for k in protected if k in value} if tlp else {k: value.get(k) for k in protected}
                    )

                conditions = {
                    "video_id": current.video_id == video_id,
                    "owner": current.channel_id == confirm_channel,
                    "title": current.title == expected_title,
                    "primary_description": current.description == before_primary,
                    "snippet_metadata": snippet_fields(sn) == expected_snippet,
                    "privacy": (current.raw.get("status") or {}).get("privacyStatus") == expected_privacy,
                    "duration": (current.raw.get("contentDetails") or {}).get("duration") == expected_duration,
                    "localized_map": current.raw.get("localizations") == expected_locales,
                    "language": sn.get("defaultLanguage") != language and (tlp or bool(sn.get("defaultAudioLanguage"))),
                }
                if not all(conditions.values()):
                    raise ValueError(
                        f"Live localization preflight drift: {[k for k, v in conditions.items() if not v]}"
                    )
            except (ValueError, YouTubeWriteError, YouTubeApiError) as exc:
                console.print(f"[red]Localization preflight failed, no PUT:[/red] {exc}")
                raise typer.Exit(code=2) from exc
            if before_locale == after_locale and new_title == before_title:
                console.print("[green]Identical localized text, no provider action required.[/green]")
                return
            console.print(f"[green]Localization preflight passed.[/green] {video_id} | {language} | {confirm_channel}")
            if not execute:
                console.print("Dry-run only. An explicit --execute and fresh owner check are required.")
                return
            try:
                if YOUTUBE_FORCE_SSL_SCOPE not in store.load_token(account).scopes:
                    raise ValueError("OAuth write scope not granted.")
                if backup_output is None or result_output is None:
                    raise ValueError("Explicit separate --backup-output and --result-output required.")
                reserve_youtube_copy_journals(plan_path=plan, backup_output=backup_output, result_output=result_output)
                before_record = {
                    "schema_name": "video-manager.youtube-localization-before",
                    "video_id": video_id,
                    "channel_id": confirm_channel,
                    "locale": language,
                    "source_plan": str(plan),
                    "created_at": datetime.now(UTC).isoformat(),
                    "snapshot": current.raw,
                }
                _write_json(backup_output, before_record)
                record = {
                    "schema_name": "video-manager.youtube-localization-result",
                    "schema_version": 1,
                    "source_plan": str(plan),
                    "backup": str(backup_output),
                    "video_id": video_id,
                    "channel_id": confirm_channel,
                    "locale": language,
                    "started_at": datetime.now(UTC).isoformat(),
                    "status": "pending_reconciliation",
                    "provider_dispatch": "may_exist",
                    "before_sha256": sha(before_locale),
                    "after_sha256": sha(after_locale),
                }
                if tlp:
                    record.update(
                        plan_sha256=plan_digest,
                        before_title_sha256=sha(before_title),
                        after_title_sha256=sha(new_title),
                        review_sha256=payload["review_sha256"],
                    )
                _write_json(result_output, record)
                if intent_path is not None:
                    intent_path.parent.mkdir(parents=True, exist_ok=True)
                    with intent_path.open("x", encoding="utf-8") as stream:
                        json.dump(
                            {
                                "schema": "tlp-localization-one-shot-intent-v1",
                                "status": "dispatch_intent_no_replay",
                                "channel_id": confirm_channel,
                                "video_id": video_id,
                                "locale": language,
                                "plan_sha256": plan_digest,
                                "review_sha256": payload["review_sha256"],
                                "backup": str(backup_output.resolve()),
                                "result": str(result_output.resolve()),
                            },
                            stream,
                        )
                        stream.flush()
                        os.fsync(stream.fileno())
            except (OSError, ValueError) as exc:
                console.print(f"[red]Localization output safety failed; no PUT:[/red] {exc}")
                raise typer.Exit(code=2) from exc
            try:
                writer.replace_localized_description(
                    project_key="legendary-poet" if tlp else None,
                    new_title=new_title if tlp and new_title != before_title else None,
                    absent_snippet_fields=tuple(absent) if tlp else (),
                    video_id=video_id,
                    expected_channel_id=confirm_channel,
                    expected_title=expected_title,
                    expected_primary_description=before_primary,
                    expected_snippet_fields=expected_snippet,
                    expected_privacy=expected_privacy,
                    expected_duration=expected_duration,
                    expected_localizations=expected_locales,
                    language=language,
                    expected_localized_description=before_locale,
                    new_description=after_locale,
                )
                independent = writer.read_description(video_id)
                new_map = dict(expected_locales)
                new_map[language] = {"title": new_title, "description": after_locale}
                if (
                    independent.video_id != video_id
                    or independent.channel_id != confirm_channel
                    or independent.title != expected_title
                    or independent.description != before_primary
                    or (independent.raw.get("contentDetails") or {}).get("duration") != expected_duration
                    or independent.raw.get("localizations") != new_map
                    or (independent.raw.get("status") or {}).get("privacyStatus") != expected_privacy
                    or snippet_fields(independent.raw.get("snippet") or {}) != expected_snippet
                ):
                    raise YouTubeWriteError("Independent localized postflight mismatch; no replay.")
                record["status"] = "completed"
                record["provider_dispatch"] = "verified"
                record["verified_at"] = datetime.now(UTC).isoformat()
                record["verified_locale_sha256"] = sha(independent.raw["localizations"][language]["description"])
                if tlp:
                    record["verified_title_sha256"] = sha(independent.raw["localizations"][language]["title"])
                _write_json(result_output, record)
                console.print(f"[green]Localization updated and independently verified:[/green] {video_id} {language}")
            except BaseException as exc:
                record["status"] = "pending_reconciliation"
                record["provider_dispatch"] = "may_exist"
                for key in ("verified_at", "verified_locale_sha256", "verified_title_sha256"):
                    record.pop(key, None)
                record["error"] = f"{type(exc).__name__}: {exc}"
                try:
                    _write_json(result_output, record)
                except OSError as journal_error:
                    # The prior durable pending record and immutable intent
                    # remain authoritative; never retry the provider write.
                    console.print(
                        f"[red]Result journal unavailable; retain intent and reconcile by GET: {journal_error}[/red]"
                    )
                console.print(
                    f"[red]Localization outcome requires read-only reconciliation; do not replay:[/red] {exc}"
                )
                raise typer.Exit(code=2) from exc
    except TimeoutError as exc:
        console.print(f"[red]YouTube writer lock is busy; nothing dispatched:[/red] {exc}")
        raise typer.Exit(code=2) from exc
    except YouTubeWriteError as exc:
        console.print(
            f"[red]Localization quota or cleanup failed; inspect journal and intent before any action:[/red] {exc}"
        )
        raise typer.Exit(code=2) from exc


@youtube_app.command("reconcile-localization-fix")
def reconcile_localization_fix(
    plan: Annotated[Path, typer.Argument(help="Exact frozen v2 plan, read only")],
    backup: Annotated[Path, typer.Option("--backup")],
    result: Annotated[Path, typer.Option("--result")],
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")] = "",
    report_output: Annotated[Path | None, typer.Option("--report-output")] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Observe current owner metadata; never retry, roll back or remove intent."""
    from video_channel_manager.platforms.youtube.tlp_localization_reconcile import (
        classify_localization,
        load_reconciliation,
    )

    prepare_windows_youtube_console()
    try:
        settings = get_settings()
        frozen, snapshot, receipt, intent = load_reconciliation(
            plan, backup, result, data_dir=settings.data_dir, account=account, channel=confirm_channel
        )
        if report_output is not None and (
            report_output.exists()
            or report_output.is_symlink()
            or report_output.resolve()
            in {p.resolve() for p in (plan, backup, result, intent, Path(frozen["review_path"]))}
        ):
            raise ValueError("Report must be a new separate file.")
        # Same writer lock prevents a local mutation between evidence read and GET.
        lock_path = settings.data_dir / "locks" / f"youtube-{account}-{confirm_channel}.lock"
        with local_youtube_write_lock(lock_path, account=account, channel_id=confirm_channel):
            frozen, snapshot, receipt, intent = load_reconciliation(
                plan, backup, result, data_dir=settings.data_dir, account=account, channel=confirm_channel
            )
            store, config, writer = _writer_components(account, client_secret)
            try:
                api = YouTubeApiClient(client_config=config, token_store=store, account_alias=account)
                try:
                    channels = api.list_my_channels()
                    if len(channels) != 1 or channels[0].ref.remote_id != confirm_channel:
                        raise ValueError("OAuth owner-channel proof failed.")
                    live = writer.read_description(frozen["video_id"])
                    report = classify_localization(frozen, snapshot, live.raw, receipt["state"])
                finally:
                    api.close()
            finally:
                writer.close()
            report.update(
                schema="tlp-localization-readonly-reconciliation-v1",
                observed_at=datetime.now(UTC).isoformat(),
                plan_sha256=receipt["plan_sha256"],
            )
            if report_output is not None:
                report_output.parent.mkdir(parents=True, exist_ok=True)
                with report_output.open("x", encoding="utf-8") as stream:
                    json.dump(report, stream, indent=2)
                    stream.flush()
                    os.fsync(stream.fileno())
            console.print(f"Read-only localization state: {report['state']}; no replay authority.")
    except (OSError, KeyError, TypeError, ValueError, TimeoutError, YouTubeWriteError, YouTubeApiError) as exc:
        console.print(f"[red]Localization reconciliation blocked:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("reconcile-copy-fixes")
def reconcile_copy_fixes(
    plan: Annotated[Path, typer.Argument(help="Existing signed v3 copy plan; read only")],
    backup: Annotated[Path, typer.Option("--backup", help="Exact existing backup path; not modified")],
    result: Annotated[Path, typer.Option("--result", help="Exact existing apply-result path; not modified")],
    account: Annotated[str, typer.Option("--account", "-a")] = "default",
    confirm_channel: Annotated[str, typer.Option("--confirm-channel", help="Exact owner YouTube channel ID")] = "",
    report_output: Annotated[
        Path | None, typer.Option("--report-output", help="Optional new JSON evidence path; never overwrite")
    ] = None,
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Read-only owner reconciliation. Never dispatch, repeat, or roll back a write."""

    prepare_windows_youtube_console()
    try:
        payload = _load_copy_fix_plan(plan)
        validate_copy_plan(payload)
        exact_format = payload.get("ruleset") == FORMAT_RULESET
        # Historical signed plans may predate today's publication/source-preservation
        # gate. They must remain readable for no-replay incident reconciliation.
        # This command performs owner GET only; the apply command retains the
        # strict publication guard before any provider preflight or mutation.
        if not confirm_channel or payload["target_channel_id"] != confirm_channel:
            raise ValueError("Signed plan target_channel_id differs from --confirm-channel.")
        if len({plan.resolve(), backup.resolve(), result.resolve()}) != 3:
            raise ValueError("Plan, backup, and result paths must be distinct.")
        if report_output is not None:
            if report_output.resolve() in {plan.resolve(), backup.resolve(), result.resolve()}:
                raise ValueError("Read-only report output cannot overwrite a plan, backup, or result.")
            if report_output.exists():
                raise FileExistsError(f"Read-only report already exists: {report_output}")
        back = _read_optional_youtube_recovery_json(backup)
        receipt = _read_optional_youtube_recovery_json(result)
        expected_operations: dict[str, dict[str, Any]] = {str(op["video_id"]): op for op in payload["operations"]}
        backup_ids: list[str] = []
        if back is None:
            backup_state = "missing"
        elif back.get("schema_name") == "video-manager.youtube-copy-output-reservation":
            backup_state = "reserved_only"
        elif back.get("schema_name") == "video-manager.youtube-copy-backup":
            if back.get("channel_id") != confirm_channel or back.get("account") != account:
                raise ValueError("Backup account or channel does not match the requested owner.")
            if Path(str(back.get("source_plan", ""))).resolve() != plan.resolve():
                raise ValueError("Backup source_plan does not match the signed plan path.")
            back_operations = back.get("operations")
            if not isinstance(back_operations, list):
                raise ValueError("Backup operations must be an array.")
            for operation in back_operations:
                if not isinstance(operation, dict):
                    raise ValueError("Backup operation must be an object.")
                video_id = str(operation.get("video_id", ""))
                expected = expected_operations.get(video_id)
                if expected is None:
                    raise ValueError(f"Backup contains an unapproved video: {video_id}")
                if video_id in backup_ids:
                    raise ValueError(f"Backup repeats a video ID: {video_id}")
                backup_ids.append(video_id)
                if any(
                    operation.get(key) != expected.get(key)
                    for key in ("channel_id", "before_description", "after_description")
                ):
                    raise ValueError(f"Backup before/after evidence differs from signed plan: {video_id}")
            backup_state = "bound_backup"
        else:
            raise ValueError("Backup file does not contain a supported YouTube copy backup or reservation.")

        if receipt is None:
            receipt_state = "missing"
        elif receipt.get("schema_name") == "video-manager.youtube-copy-output-reservation":
            receipt_state = "reserved_only"
        elif receipt.get("schema_name") == "video-manager.youtube-copy-apply-result":
            if receipt.get("account") != account or receipt.get("channel_id") != confirm_channel:
                raise ValueError("Result account or channel does not match the requested owner.")
            if Path(str(receipt.get("source_plan", ""))).resolve() != plan.resolve():
                raise ValueError("Result source_plan does not match signed plan path.")
            if Path(str(receipt.get("backup", ""))).resolve() != backup.resolve():
                raise ValueError("Result backup path differs from the supplied backup.")
            receipt_state = str(receipt.get("status") or "invalid_missing_status")
            if receipt_state not in {
                "running",
                "completed",
                "failed_rolled_back",
                "failed_partial_rollback",
                "pending_reconciliation",
                "owner_verified_public_qa_pending",
            }:
                raise ValueError("Unsupported or missing result terminal/intermediate status.")
            for field in ("attempted", "applied"):
                entries = receipt.get(field)
                if not isinstance(entries, list) or any(
                    not isinstance(entry, dict) or str(entry.get("video_id", "")) not in expected_operations
                    for entry in entries
                ):
                    raise ValueError(f"Result contains invalid {field} entries.")
        else:
            raise ValueError("Result is not a supported YouTube copy receipt or reservation.")

        _, _, writer = _writer_components(account, client_secret)
        rows = reconcile_copy_operations(
            payload["operations"],
            confirm_channel=confirm_channel,
            writer=writer,
            **({"require_exact_state": True} if exact_format else {}),
        )
        live_states = [str(row["state"]) for row in rows]
        if any(state == "live_third_state" for state in live_states):
            outcome = "manual_or_concurrent_description_conflict"
        elif all(state == "live_after" for state in live_states):
            if exact_format:
                outcome = "historical_format_live_after_public_qa_pending"
            elif receipt_state == "completed" and backup_state == "bound_backup" and receipt is not None:
                summary = receipt.get("summary")
                complete = (
                    isinstance(summary, dict)
                    and summary.get("postflight_verified") == len(rows)
                    and summary.get("applied") == len(rows)
                    and summary.get("attempted") == len(rows)
                    and set(backup_ids) == set(expected_operations)
                    and len(backup_ids) == len(rows)
                    and len(receipt["applied"]) == len(rows)
                    and len(receipt["attempted"]) == len(rows)
                    and {str(entry["video_id"]) for entry in receipt["applied"]} == set(expected_operations)
                    and {str(entry["video_id"]) for entry in receipt["attempted"]} == set(expected_operations)
                )
                outcome = "completed_live_verified" if complete else "live_after_receipt_not_terminally_verified"
            else:
                outcome = "live_after_receipt_not_terminally_verified"
        else:
            outcome = "live_before_or_partial_unknown_no_replay"

        report: dict[str, Any] = {
            "schema_name": "video-manager.youtube-copy-readonly-reconciliation",
            "schema_version": 1,
            "checked_at_utc": datetime.now(UTC).isoformat(),
            "plan_sha256": payload["plan_sha256"],
            "channel_id": confirm_channel,
            "account": account,
            "backup_state": backup_state,
            "receipt_state": receipt_state,
            "outcome": outcome,
            "terminally_verified": outcome == "completed_live_verified",
            "safe_to_replay": False,
            "provider_writes": 0,
            "rows": rows,
        }
        console.print(json.dumps(report, ensure_ascii=True, indent=2))
        if report_output is not None:
            report_output.parent.mkdir(parents=True, exist_ok=True)
            with report_output.open("x", encoding="utf-8") as handle:
                handle.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            console.print(f"Read-only evidence saved to {report_output}")

        if not report["terminally_verified"]:
            raise typer.Exit(code=2)
    except (AccountNotFoundError, OSError, ValueError, YouTubeWriteError) as exc:
        console.print(f"[red]YouTube reconciliation stopped without provider writes:[/red] {exc}")
        raise typer.Exit(code=2) from exc


@youtube_app.command("apply-panorama-russian-metadata")
def apply_panorama_russian_metadata(
    bundle: Annotated[Path, typer.Argument(help="JSON containing exact owner, playlist and candidate evidence")],
    account: Annotated[str, typer.Option("--account", "-a")] = "fedor-milovanov",
    confirm_channel: Annotated[str, typer.Option("--confirm-channel")] = "",
    execute: Annotated[bool, typer.Option("--execute")] = False,
    confirm_target: Annotated[str, typer.Option("--confirm-target")] = "",
    confirm_after_sha256: Annotated[str, typer.Option("--confirm-after-sha256")] = "",
    review_file: Annotated[Path | None, typer.Option("--review")] = None,
    confirm_review_sha256: Annotated[str, typer.Option("--confirm-review-sha256")] = "",
    client_secret: Annotated[Path | None, typer.Option("--client-secret")] = None,
) -> None:
    """Offline review by default; one approved locale-map reduction with no replay."""
    from video_channel_manager.platforms.youtube.copy_plan import canonical_sha256
    from video_channel_manager.platforms.youtube.lord_god_presentation import (
        plan_panorama_russian_metadata,
        require_panorama_russian_metadata_approval,
    )

    prepare_windows_youtube_console()
    try:
        payload = json.loads(bundle.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or not all(
            isinstance(payload.get(key), dict) for key in ("owner", "playlist", "candidate")
        ):
            raise ValueError("Missing exact Panorama evidence bundle.")
        owner, playlist, candidate = (payload[key] for key in ("owner", "playlist", "candidate"))
        video_id = candidate.get("video_id")
        if not isinstance(video_id, str):
            raise ValueError("Missing exact candidate video ID.")
        if candidate != plan_panorama_russian_metadata(owner, playlist, video_id=video_id):
            raise ValueError("Candidate does not match the exact evidence.")
        if account != "fedor-milovanov" or confirm_channel != LORD_GOD_OWNER_CHANNEL:
            raise ValueError("Exact canonical Panorama owner account/channel required.")
        if not execute:
            console.print(
                json.dumps(
                    {
                        "video_id": video_id,
                        "disposition": candidate["disposition"],
                        "removed_locale_keys": candidate["removed_locale_keys"],
                        "after_sha256": candidate["after_sha256"],
                        "provider_reads": 0,
                        "provider_writes": 0,
                    },
                    ensure_ascii=True,
                )
            )
            return
        if review_file is None or review_file.resolve() == bundle.resolve():
            raise ValueError("Separate independent approval file required.")
        review = json.loads(review_file.read_text(encoding="utf-8-sig"))
        if not isinstance(review, dict) or canonical_sha256(review) != confirm_review_sha256:
            raise ValueError("Exact independently reviewed SHA-256 required.")
        require_panorama_russian_metadata_approval(
            candidate,
            owner,
            playlist,
            review,
            confirm_video_id=confirm_target,
            confirm_after_sha256=confirm_after_sha256,
        )
        _, _, writer = _writer_components(account, client_secret)
        try:
            receipt = writer.reduce_panorama_localizations(
                candidate=candidate,
                owner=owner,
                playlist=playlist,
                review=review,
                confirm_video_id=confirm_target,
                confirm_after_sha256=confirm_after_sha256,
            )
        finally:
            writer.close()
        console.print(json.dumps(receipt, ensure_ascii=True, indent=2))
    except (AccountNotFoundError, OSError, ValueError, YouTubeWriteError) as exc:
        console.print(
            f"[red]Panorama reduction blocked or requires read-only reconciliation; never replay:[/red] {exc}"
        )
        raise typer.Exit(code=2) from exc
