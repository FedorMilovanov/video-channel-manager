"""Exact TLP URL preservation; no dispatch authorization."""

from __future__ import annotations

import re
from typing import Any

from video_channel_manager.editorial._project_profiles import PROJECT_LINK_PROFILES
from video_channel_manager.platforms.youtube.lord_god_source_preservation import source_preservation_issues

_URL = re.compile(r"https?://[^\s<>]+", re.I)

TLP_EN_US_EXCLUDED_VIDEO_IDS = frozenset({"Qrdr0CfJAkY", "95lUWX6CCPk"})


def require_tlp_locale_write_allowed(*, video_id: str, language: str) -> None:
    """Honor exact owner exceptions without removing any existing localization."""
    if language == "en-US" and video_id in TLP_EN_US_EXCLUDED_VIDEO_IDS:
        raise ValueError(f"Owner excludes en-US localization changes for {video_id}; no PUT sent.")


def require_tlp_source_preservation(*, video_id: str, primary: str, before: str, after: str, evidence: Any) -> None:
    if not isinstance(evidence, list):
        raise ValueError("Invalid URL removal evidence.")
    old, new, primary_urls = (_URL.findall(t) for t in (before, after, primary))
    expected = list(old)
    seen: set[str] = set()
    for entry in evidence:
        if not isinstance(entry, dict) or set(entry) != {"video_id", "url", "kind", "retained_url"}:
            raise ValueError("Invalid URL evidence shape.")
        if entry["video_id"] != video_id:
            raise ValueError("URL evidence target mismatch.")
        url, kind, retained = entry["url"], entry["kind"], entry["retained_url"]
        if not isinstance(url, str) or url in seen or old.count(url) != 1 or url in new or url in primary_urls:
            raise ValueError("Invalid or ambiguous URL removal.")
        if kind == "truncated_registered_duplicate":
            if not isinstance(retained, str) or retained not in PROJECT_LINK_PROFILES["legendary-poet"]:
                raise ValueError("Retained URL must be registered.")
            if retained not in primary_urls or retained not in old or retained not in new:
                raise ValueError("Complete URL missing in primary or localized descriptions.")
            if not (
                (url == "https://rutube.ru/chan" and retained == "https://rutube.ru/channel/74579453/")
                or (url.startswith("https://www.youtube.com/playlist?list=") and retained == url + "-")
            ):
                raise ValueError("Unrecognized registered duplicate truncation.")
        elif kind == "incomplete_terminal_source":
            if (
                retained is not None
                or url != "https://www.yo"
                or not re.search(r"(?:^|\n)Additional references:\r?\n- Research source: https://www\.yo\s*\Z", before)
            ):
                raise ValueError("Unrecognized terminal source truncation.")
        else:
            raise ValueError("Unknown URL removal evidence kind.")
        seen.add(url)
        expected.remove(url)
    if new != expected:
        raise ValueError("Localized URL sequence or multiplicity changed.")
    issues = set(source_preservation_issues(before, after))
    if seen:
        issues -= {"original_playlist_link_not_preserved", "original_source_or_related_link_not_preserved"}
    if issues:
        raise ValueError("Localized source-preservation gate failed: " + ", ".join(sorted(issues)))
