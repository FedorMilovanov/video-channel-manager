"""JSON object hook for durable state: repeated keys must not erase earlier evidence."""

import json
from typing import Any


def unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key}")
        result[key] = value
    return result


def parse_evidence(raw: str) -> Any:
    """Decode once before model validation, including nested target and receipt objects."""
    return json.loads(raw, object_pairs_hook=unique_json_object)
