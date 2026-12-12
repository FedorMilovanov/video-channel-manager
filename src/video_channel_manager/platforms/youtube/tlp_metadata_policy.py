"""Authoritative owner policy for The Legendary Poet metadata (2026-12-10).

English title/description localization is retired; captions are independent.
Existing non-English localizations, including French, must be preserved.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

TLP_ACCOUNT = "legendary-poet"
TLP_CHANNEL = "UC-78ys2S3cQ3lpqgXfo-SvQ"


def is_english_locale(language: object) -> bool:
    return isinstance(language, str) and language.strip().replace("_", "-").casefold().split("-", 1)[0] == "en"


def english_metadata_forbidden(account: str, language: object) -> bool:
    return account == TLP_ACCOUNT and is_english_locale(language)


def english_metadata_write_forbidden(account: str, method: str, resource: str, body: Any) -> bool:
    """Transport boundary: never submit an English video localization for TLP."""
    if account != TLP_ACCOUNT or method.upper() not in {"POST", "PUT", "PATCH"}:
        return False
    if resource.strip("/") != "videos" or not isinstance(body, dict):
        return False
    locales = body.get("localizations")
    return isinstance(locales, dict) and any(is_english_locale(key) for key in locales)


def remove_english_metadata(localizations: object) -> dict[str, dict[str, str]]:
    """Reduce only English locale keys; never infer or recreate missing data."""
    if not isinstance(localizations, dict) or not localizations:
        raise ValueError("Exact nonempty owner localization map required.")
    for key, locale in localizations.items():
        if (
            not isinstance(key, str)
            or not key
            or not isinstance(locale, dict)
            or set(locale) != {"title", "description"}
            or not isinstance(locale["title"], str)
            or not locale["title"].strip()
            or not isinstance(locale["description"], str)
        ):
            raise ValueError("Incomplete owner localization map.")
    return {key: deepcopy(locale) for key, locale in localizations.items() if not is_english_locale(key)}
