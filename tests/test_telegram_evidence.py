"""Durable ledger evidence must not lose a repeated key.

`json.loads` keeps only the last value of a repeated key. For a publication or
dispatch ledger that is a silent evidence loss: an earlier `provider_effect` or
`message_id` would vanish and a retry decision could be made from a rewritten
history. `unique_json_object` turns that rewrite into a hard error, and
`parse_evidence` applies it to raw evidence before model validation.
"""

import json

import pytest

from video_channel_manager.telegram_evidence import parse_evidence, unique_json_object


def test_repeated_key_is_an_error_not_a_silent_overwrite() -> None:
    # Baseline: the default decoder loses the first value.
    assert json.loads('{"a": 1, "a": 2}') == {"a": 2}

    with pytest.raises(ValueError, match="duplicate JSON key: a"):
        parse_evidence('{"a": 1, "a": 2}')


def test_repeated_key_is_rejected_in_nested_evidence() -> None:
    # A guard that only inspected the top level would pass this and still lose data.
    # The innermost repeated key is the one reported, so assert on that, not the wrapper.
    with pytest.raises(ValueError, match="duplicate JSON key: chat_id"):
        parse_evidence('{"envelope": {"target": {"chat_id": 1, "chat_id": 2}}}')


def test_unambiguous_evidence_still_decodes() -> None:
    parsed = parse_evidence('{"chat_id": 1, "ok": true, "ids": [1, 2, 3]}')
    assert parsed == {"chat_id": 1, "ok": True, "ids": [1, 2, 3]}


def test_hook_is_usable_where_json_decoding_is_not_json_text() -> None:
    # scripts load ledgers with json.loads(..., object_pairs_hook=unique_json_object),
    # so the hook must be a plain callable taking pairs.
    pairs = [("k", 1), ("k", 2)]
    with pytest.raises(ValueError, match="duplicate JSON key: k"):
        unique_json_object(pairs)
    assert unique_json_object([("k", 1)]) == {"k": 1}
