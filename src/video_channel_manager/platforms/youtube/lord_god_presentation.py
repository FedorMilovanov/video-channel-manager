"""Fail-closed presentation gate for Lord God YouTube description releases.

Only invoked for exact Lord God owner-channel description copy plans.
Deliberately does NOT import The Legendary Poet's project links, playlist
ordering or fixed longform word counts. Uses the common YouTube rendering
validator for syntax while implementing this project's content constraints.
"""

from __future__ import annotations

import copy
import re
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from video_channel_manager.editorial import validate_youtube_description
from video_channel_manager.editorial.youtube_copy import BOLD_SPAN_RE, ITALIC_SPAN_RE
from video_channel_manager.platforms.youtube.copy_plan import canonical_sha256, sha256_text, validate_copy_plan
from video_channel_manager.platforms.youtube.lord_god_source_preservation import (
    LORD_GOD_OWNER_CHANNEL,
    source_preservation_issues,
)


_RETIRED_CONTENT: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("obsolete_shelf_navigation", re.compile(r"(?:[?&]shelf_id=)", re.I)),
    (
        "retired_personal_contact",
        re.compile(r"t\.me/fedormilovanov|facebook\.com/fedor\.milovanov|vk\.com/curtmf", re.I),
    ),
    (
        "retired_translator_recruitment",
        re.compile(
            r"некоторые проповеди получается перевести|"
            r"всегда есть нужда в переводах|"
            r"помочь\s+с\s+переводами|"
            r"навыками переводчика",
            re.I,
        ),
    ),
    (
        "retired_fundraising_or_payment",
        re.compile(
            r"(?:new\.)?donatepay\.ru|"
            r"^\s*Сбербанк\s*:\s*[\d ]{8,}|"
            r"^\s*Яндекс\s+кошел[её]к\s*:\s*[\d ]+|"
            r"app5727453_-60805374|"
            r"если\s+кто\s+хочет\s+поддержать\s+служение\s+"
            r"распространения\s+и\s+переводов|"
            r"поддержать\s+служение\s+финансово|"
            # Retired bank-card appeals were inherited in seven approved
            # ShepCon 2020 descriptions because the bank was named AFTER the
            # 16-digit card number, not as a leading "Сбербанк:" label.
            r"^(?=[^\n]*(?:сбербанк|поддержать|пожертвован\w*))"
            r"[^\n]*(?<!\d)(?:\d[ -]?){15}\d(?!\d)[^\n]*$",
            re.I | re.M,
        ),
    ),
    (
        "cross_project_identity",
        re.compile(r"thelegendarypoet\.ru|milovicake\.ru|t\.me/thelegendarypoet", re.I),
    ),
)

# An owner-API audit found the old spelling "Макартур" inside current copy.
# Whole-word matching missed joined social hashtags such as #ДжонМакартур.
# Inspect prose/hashtags, but never rewrite or reject immutable source URLs.
_MACARTHUR_OCCURRENCE_RE = re.compile(r"макартур[а-яё]*", re.I)
_PUBLIC_URL_RE = re.compile(r"https?://[^\s<>]+", re.I)


def _has_noncanonical_macarthur_spelling(description: str) -> bool:
    """Check inflected and joined mentions; preserve original source URLs."""
    prose = _PUBLIC_URL_RE.sub("", description)
    return any(not match.group().startswith("МакАртур") for match in _MACARTHUR_OCCURRENCE_RE.finditer(prose))


def _registered_project_destination(url: str) -> str | None:
    """Only classify exact owner homepage routes, never source posts or queries."""
    parsed = urlsplit(url.rstrip(".,;!?)]}»"))
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    if host == "gospod-bog.ru" and not path:
        return "site"
    if host == "t.me" and path == "/lordchrist":
        return "telegram"
    if host in {"vk.com", "vk.ru"} and path == "/the_lord_god_is_my_strength":
        return "vk"
    if host == "vkvideo.ru" and path == "/@the_lord_god_is_my_strength":
        return "vkvideo"
    if host == "rutube.ru" and path == "/channel/1876662":
        return "rutube"
    return None


def _duplicate_owner_link_issues(description: str) -> list[str]:
    seen: set[str] = set()
    duplicate: set[str] = set()
    for match in _PUBLIC_URL_RE.finditer(description):
        destination = _registered_project_destination(match.group())
        if destination is None:
            continue
        if destination in seen:
            duplicate.add(destination)
        seen.add(destination)
    return [f"duplicate_registered_{destination}_link" for destination in sorted(duplicate)]


def presentation_issues(description: str) -> list[str]:
    """Return deterministic issue codes; never changes the source copy."""
    if not isinstance(description, str):
        return ["description_not_text"]
    issues = [
        f"youtube_{finding.code}"
        for finding in validate_youtube_description(description)
        if finding.severity == "error"
    ]
    # videos.update snippet.description is limited to 5000 UTF-8 BYTES,
    # not 5000 Python characters (Cyrillic and emoji are multibyte).
    if len(description.encode("utf-8")) > 5000:
        issues.append("description_over_5000_utf8_bytes")
    # All new Lord God Shorts and long-form descriptions need two plain raw
    # lines for share previews; only bold/italic styling is length-dependent.
    # The two raw nonempty Studio lines are consumed by repost/share
    # previews. A plain first *paragraph* alone is not sufficient:
    # a later bold heading on line two can leak literal markup.
    preview_lines = [line.strip() for line in description.splitlines() if line.strip()]
    if len(preview_lines) < 2 or any(
        len(line) < 15
        or re.search(r"https?://|[*_`]", line, re.I)
        or any(needle in line.lower() for needle in ("www.", "t.me/", "vk.com/", "vk.ru/"))
        or line[0] in "#>-•‣◦⁃"
        or 0x1F000 <= ord(line[0]) <= 0x1FAFF
        or 0x2600 <= ord(line[0]) <= 0x27BF
        or line.startswith("<")
        for line in preview_lines[:2]
    ):
        issues.append("share_preview_first_two_lines_not_plain")
    if len(description) >= 350:
        # Normal-length sermons and lectures must have selective *bold* and
        # _italic_. Shorts/very short clips may intentionally remain plain.
        if BOLD_SPAN_RE.search(description) is None:
            issues.append("missing_youtube_bold")
        if ITALIC_SPAN_RE.search(description) is None:
            issues.append("missing_youtube_italic")
    if re.search(r"\*\*[^*\n]+\*\*", description):
        issues.append("markdown_double_asterisks")
    for code, pattern in _RETIRED_CONTENT:
        if pattern.search(description):
            issues.append(code)
    if _has_noncanonical_macarthur_spelling(description):
        issues.append("noncanonical_macarthur_spelling")
    issues.extend(_duplicate_owner_link_issues(description))
    return sorted(set(issues))


_REDUNDANT_EDITORIAL_FIELD_RE = re.compile(r"^\s*[*_]*(?:выступающий|формат|тема|автор)\s*:\s*[*_]*", re.I)
_NON_SUBJECT_PLAYLIST_HEADING_RE = re.compile(
    r"^\s*[*_]*(?:исторические плейлисты|архивные плейлисты|архивная навигация"
    r"|плейлисты из исходного описания|архивные серии(?: канала)?"
    r"|другие архивные подборки|проверенные серии канала|серии, содержащие этот ролик)\b",
    re.I,
)
_TEMPLATE_SUMMARY_HEADING_RE = re.compile(
    r"^\s*\*(?:главная мысль|важная мысль|содержание|проект)\s*:?\*\s*$",
    re.I,
)
_ENGLISH_RECORDING_LABEL_RE = re.compile(r"^\s*[*_]*англоязычная запись\b", re.I)
_PLAIN_ENGLISH_RECORDING_LABEL = "Англоязычная запись:"
_BARE_SOURCE_URL_RE = re.compile(r"https?://\S+\Z")

_NEW_ENCODING_CORRUPTION_RE = re.compile(r"\?{3,}|\ufffd")


def forward_longform_editorial_issues(before: str, after: str) -> list[str]:
    """Check newly introduced viewer-facing boilerplate, never rewrite legacy copy.

    Inherited exact source-credit and playlist lines remain untouched; a
    publication plan cannot introduce new metadata cards or misleading
    category labels. This is an offline-only editorial gate, not source proof.
    """
    if not isinstance(before, str) or not isinstance(after, str):
        return ["editorial_description_not_text"]

    prior_lines = {line.strip() for line in before.splitlines() if line.strip()}
    after_lines = [line.strip() for line in after.splitlines() if line.strip()]
    issues: set[str] = set()
    # Short clips intentionally bypass the longform formatting threshold.
    # But deleting legacy shelf navigation must not leave a source-only card
    # or an orphan heading that a plain short-description gate would miss.
    if "shelf_id=" in before and "shelf_id=" not in after:
        if len(after_lines) < 2 or any(
            len(line) < 15
            or "http://" in line.lower()
            or "https://" in line.lower()
            or line.startswith(("*", "_", "#", ">", "-"))
            for line in after_lines[:2]
        ):
            issues.add("shelf_cleanup_missing_two_plain_intro_lines")
        if after_lines and after_lines[-1].endswith(":"):
            issues.add("shelf_cleanup_dangling_navigation_heading")
    for index, line in enumerate(after_lines):
        if line in prior_lines:
            # Historical author/source attribution may be obligatory evidence.
            # The forward-only rule must not force a retroactive copy rewrite.
            continue
        if _REDUNDANT_EDITORIAL_FIELD_RE.match(line):
            issues.add("new_redundant_speaker_format_topic_field")
        if _TEMPLATE_SUMMARY_HEADING_RE.match(line):
            issues.add("new_template_summary_or_project_heading")
        if _NEW_ENCODING_CORRUPTION_RE.search(line):
            issues.add("new_text_encoding_corruption")
        if _NON_SUBJECT_PLAYLIST_HEADING_RE.match(line):
            issues.add("new_playlist_heading_misstates_subject")
        if _ENGLISH_RECORDING_LABEL_RE.match(line):
            if line.strip("*_ ") != _PLAIN_ENGLISH_RECORDING_LABEL:
                issues.add("new_english_recording_label_contains_metadata_or_duration")
            elif index + 1 >= len(after_lines) or not _BARE_SOURCE_URL_RE.fullmatch(after_lines[index + 1]):
                issues.add("new_english_recording_url_not_on_own_line")
    return sorted(issues)


def require_lord_god_youtube_presentation(plan: dict[str, Any]) -> None:
    """Reject invalid Lord God plans BEFORE obtaining OAuth or making API calls."""
    if plan.get("target_channel_id") != LORD_GOD_OWNER_CHANNEL:
        return
    validate_copy_plan(plan)
    if (
        plan.get("project_key") != "lord-god-strength"
        or plan.get("link_profile") != "lord-god-strength"
        or len(plan["operations"]) != 1
    ):
        raise ValueError("Lord God presentation gate: wrong project identity or multi-video plan")
    operation = plan["operations"][0]
    if operation.get("channel_id") != LORD_GOD_OWNER_CHANNEL:
        raise ValueError("Lord God presentation gate: operation owner mismatch")
    from video_channel_manager.platforms.youtube.panorama_format_release import (
        FORMAT_RULESET,
        require_format_correction_plan,
    )

    problems = presentation_issues(str(operation.get("after_description", "")))
    if plan.get("ruleset") == FORMAT_RULESET:
        require_format_correction_plan(plan)
        # Re-derivation already proves every non-timestamp byte is preserved.
    else:
        problems.extend(source_preservation_issues(operation["before_description"], operation["after_description"]))
    problems.extend(forward_longform_editorial_issues(operation["before_description"], operation["after_description"]))
    if problems:
        raise ValueError(
            "Lord God YouTube description is NOT cleanly formatted or retains obsolete content: " + ", ".join(problems)
        )


def panorama_owner_revision(raw: dict[str, Any]) -> str:
    """Hash the exact owner resource content, excluding only its volatile API ETag.

    YouTube videos.list returned a different top-level etag on consecutive
    identical reads. The ETag is therefore transport metadata here, not a
    stable content revision. Every other returned field remains revision-bound.
    """
    if not isinstance(raw, dict):
        raise ValueError("Invalid Panorama owner resource for revision")
    return canonical_sha256({key: value for key, value in raw.items() if key != "etag"})


def _panorama_members(playlist: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate the complete canonical membership once for individual and bulk review."""
    from video_channel_manager.platforms.youtube.chapter_release import PANORAMA_PLAYLIST

    members = playlist.get("memberships")
    if (
        playlist.get("schema") != "panorama-current-owner-playlist-v1"
        or playlist.get("playlist_id") != PANORAMA_PLAYLIST
        or playlist.get("owner_channel_id") != LORD_GOD_OWNER_CHANNEL
        or not isinstance(members, list)
        or len(members) != 68
        or not all(
            isinstance(m, dict)
            and type(m.get("position")) is int
            and isinstance(m.get("video_id"), str)
            and re.fullmatch(r"[A-Za-z0-9_-]{11}", m["video_id"])
            and m.get("video_owner") == LORD_GOD_OWNER_CHANNEL
            for m in members
        )
        or {m["position"] for m in members} != set(range(68))
        or len({m["video_id"] for m in members}) != 68
    ):
        raise ValueError("Invalid frozen Panorama owner membership")
    return members


def plan_panorama_russian_metadata(owner: dict[str, Any], playlist: dict[str, Any], *, video_id: str) -> dict[str, Any]:
    """Plan an exact locale-map reduction offline; never grant write authority.

    Scope is proven by the frozen 68-member owner playlist, not a title or URL
    substring. Missing localization data is unknown, not an empty map.
    """
    from video_channel_manager.platforms.youtube.chapter_release import PANORAMA_PLAYLIST

    members = _panorama_members(playlist)
    member = next((m for m in members if m["video_id"] == video_id), None)
    raw = owner.get("raw")
    if member is None or not isinstance(raw, dict):
        raise ValueError("Missing exact Panorama target evidence")
    snippet = raw.get("snippet")
    status = raw.get("status")
    details = raw.get("contentDetails")
    locales = raw.get("localizations")
    if (
        not isinstance(snippet, dict)
        or not isinstance(status, dict)
        or not isinstance(details, dict)
        or not isinstance(locales, dict)
    ):
        raise ValueError("Incomplete owner response; do not infer absent locales")
    title, description = snippet.get("title"), snippet.get("description")
    if (
        owner.get("schema") != "panorama-exact-owner-one-probe-v1"
        or owner.get("status") != "OWNER_READ_SUCCESS"
        or owner.get("read_only") is not True
        or type(owner.get("provider_writes")) is not int
        or owner.get("provider_writes") != 0
        or type(owner.get("api_read_operations")) is not int
        or owner.get("api_read_operations") != 1
        or owner.get("video_id") != video_id
        or owner.get("owner_channel_id_expected") != LORD_GOD_OWNER_CHANNEL
        or owner.get("owner_channel_id") != LORD_GOD_OWNER_CHANNEL
        or raw.get("id") != video_id
        or snippet.get("channelId") != LORD_GOD_OWNER_CHANNEL
        or status.get("privacyStatus") != "public"
        or snippet.get("defaultLanguage") != "ru"
        or snippet.get("defaultAudioLanguage") != "ru"
        or not isinstance(title, str)
        or not title.strip()
        or title != member.get("video_title")
        or title != owner.get("title")
        or not isinstance(description, str)
        or not description.strip()
        or not isinstance(snippet.get("tags"), list)
        or not all(isinstance(tag, str) for tag in snippet["tags"])
        or not isinstance(snippet.get("categoryId"), str)
        or not isinstance(details.get("duration"), str)
        or not details["duration"]
        or owner.get("revision") != panorama_owner_revision(raw)
        or owner.get("description_sha256") != sha256_text(description)
    ):
        raise ValueError("Exact Russian owner evidence mismatch")
    if not all(
        isinstance(key, str)
        and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", key)
        and isinstance(value, dict)
        and set(value) == {"title", "description"}
        and isinstance(value["title"], str)
        and bool(value["title"].strip())
        and isinstance(value["description"], str)
        for key, value in locales.items()
    ):
        raise ValueError("Malformed localization map")
    if len({key.lower() for key in locales}) != len(locales) or owner.get("locale_keys") != sorted(locales):
        raise ValueError("Localization inventory mismatch")
    retained = {key: value for key, value in locales.items() if key.split("-")[0].lower() == "ru"}
    if any(value != {"title": title, "description": description} for value in retained.values()):
        raise ValueError("Russian localization differs from primary Russian metadata; review separately")
    removed = sorted(set(locales) - set(retained))
    return {
        "schema": "panorama-russian-metadata-review-v1",
        "project_key": "lord-god-strength",
        "owner_channel_id": LORD_GOD_OWNER_CHANNEL,
        "playlist_id": PANORAMA_PLAYLIST,
        "episode": member["position"] + 1,
        "video_id": video_id,
        "owner_revision": panorama_owner_revision(raw),
        "playlist_sha256": canonical_sha256(playlist),
        "primary_title_sha256": sha256_text(title),
        "primary_description_sha256": sha256_text(description),
        "before_localizations": copy.deepcopy(locales),
        "after_localizations": copy.deepcopy(retained),
        "before_sha256": canonical_sha256(locales),
        "after_sha256": canonical_sha256(retained),
        "removed_locale_keys": removed,
        "disposition": "REVIEW_REQUIRED" if removed else "NO_CHANGE",
        "captions_action": "PRESERVE",
        "provider_reads": 0,
        "provider_writes": 0,
        "is_executable_plan": False,
        "execution_authorized": False,
    }


def require_panorama_russian_metadata_approval(
    candidate: dict[str, Any],
    owner: dict[str, Any],
    playlist: dict[str, Any],
    review: dict[str, Any],
    *,
    confirm_video_id: str,
    confirm_after_sha256: str,
) -> dict[str, Any]:
    """Shared CLI/writer pre-auth guard; external human authority remains mandatory."""
    expected = plan_panorama_russian_metadata(owner, playlist, video_id=confirm_video_id)
    if (
        candidate != expected
        or expected["disposition"] != "REVIEW_REQUIRED"
        or confirm_after_sha256 != expected["after_sha256"]
        or review.get("schema") != "panorama-russian-metadata-approval-v1"
        or review.get("candidate_sha256") != canonical_sha256(expected)
        or review.get("approved") is not True
        or not isinstance(review.get("reviewer"), str)
        or not review["reviewer"].strip()
        or not isinstance(review.get("reviewed_at"), str)
        or datetime.fromisoformat(review["reviewed_at"]).utcoffset() is None
    ):
        raise ValueError("Exact independent reduction review and confirmation required.")
    return expected


def verify_panorama_russian_metadata_readback(
    candidate: dict[str, Any],
    owner: dict[str, Any],
    playlist: dict[str, Any],
    observed: dict[str, Any],
) -> dict[str, Any]:
    """Re-derive the reduction and verify owner metadata, not execution or captions."""
    from video_channel_manager.platforms.youtube.writer import (
        VideoDescriptionSnapshot,
        localization_postflight_drift,
    )

    video_id = candidate.get("video_id")
    if not isinstance(video_id, str):
        raise ValueError("Missing exact candidate video ID")
    if candidate != plan_panorama_russian_metadata(owner, playlist, video_id=video_id):
        raise ValueError("Russian-first candidate differs from bound owner evidence")
    before = owner["raw"]
    snippet = before["snippet"]
    observed_snippet = observed.get("snippet")
    if not isinstance(observed_snippet, dict):
        raise ValueError("Incomplete readback snippet")
    snapshot = VideoDescriptionSnapshot(
        video_id=observed.get("id", ""),
        channel_id=observed_snippet.get("channelId", ""),
        title=observed_snippet.get("title", ""),
        description=observed_snippet.get("description", ""),
        revision=panorama_owner_revision(observed),
        raw=observed,
    )
    drift = localization_postflight_drift(
        snapshot,
        video_id=video_id,
        channel_id=LORD_GOD_OWNER_CHANNEL,
        title=snippet["title"],
        primary_description=snippet["description"],
        snippet_fields={
            key: snippet[key] for key in ("title", "categoryId", "tags", "defaultLanguage", "defaultAudioLanguage")
        },
        privacy=before["status"]["privacyStatus"],
        duration=before["contentDetails"]["duration"],
        localizations=candidate["after_localizations"],
    )
    # Protect complete returned status and content details, not just privacy and duration.
    for part in ("status", "contentDetails"):
        if observed.get(part) != before[part]:
            drift.append(f"{part}.exact")
    # Localized presentation may change with locale selection; all other snippet fields must survive.
    if {k: v for k, v in observed_snippet.items() if k != "localized"} != {
        k: v for k, v in snippet.items() if k != "localized"
    }:
        drift.append("snippet.exact")
    return {
        "video_id": video_id,
        "candidate_sha256": canonical_sha256(candidate),
        "observed_revision": snapshot.revision,
        "metadata_matches": not drift,
        "drift": sorted(set(drift)),
        "captions_verified": False,
        "public_display_verified": False,
        "execution_authorized": False,
        "provider_reads": 0,
        "provider_writes": 0,
    }


def inventory_panorama_russian_metadata(playlist: dict[str, Any], owners: list[dict[str, Any]]) -> dict[str, Any]:
    """Account for every lecture once; archived clean metadata is not live verification."""
    members = _panorama_members(playlist)
    member_ids = {member["video_id"] for member in members}
    receipts: dict[str, list[dict[str, Any]]] = {}
    for owner in owners:
        video_id = owner.get("video_id")
        if not isinstance(video_id, str) or video_id not in member_ids:
            raise ValueError("Owner receipt outside exact Panorama membership")
        receipts.setdefault(video_id, []).append(owner)

    counts = {"REVIEW_REQUIRED": 0, "NO_CHANGE": 0, "MISSING": 0, "HOLD": 0}
    rows = []
    for member in sorted(members, key=lambda item: item["position"]):
        video_id = member["video_id"]
        matches = receipts.get(video_id, [])
        row: dict[str, Any] = {"video_id": video_id, "episode": member["position"] + 1}
        if not matches:
            row["disposition"] = "MISSING"
        elif len(matches) != 1:
            row.update(disposition="HOLD", reason="duplicate_owner_receipts")
        else:
            try:
                candidate = plan_panorama_russian_metadata(matches[0], playlist, video_id=video_id)
            except ValueError as exc:
                row.update(disposition="HOLD", reason=str(exc))
            else:
                row.update(disposition=candidate["disposition"], candidate=candidate)
        counts[row["disposition"]] += 1
        rows.append(row)
    return {
        "schema": "panorama-russian-metadata-inventory-v1",
        "playlist_sha256": canonical_sha256(playlist),
        "counts": counts,
        "episodes": rows,
        "all_receipts_reviewable": counts["MISSING"] == counts["HOLD"] == 0,
        "live_verified": False,
        "execution_authorized": False,
        "provider_reads": 0,
        "provider_writes": 0,
    }
