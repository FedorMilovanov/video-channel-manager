"""Cloud-dispatch chained quote tracks (v10-v12) selection routing.

The cloud dispatcher is a read-only mirror of the publisher chain. These
tests pin the highest-activated-track selection order and the fail-closed
predecessor requirements without exercising Telegram dispatch.
"""

from __future__ import annotations

import base64
import json
import urllib.error
from datetime import datetime, UTC
from typing import Any

from scripts import lordchrist_cloud_dispatch as cd

MAIN_SHA = "a" * 40
NOW = datetime(2027, 1, 1, 7, 30, tzinfo=UTC)  # 10:30 MSK, inside the morning window


def _b64(payload: dict[str, Any]) -> dict[str, Any]:
    return {"encoding": "base64", "content": base64.b64encode(json.dumps(payload).encode()).decode()}


class _DictClient:
    def __init__(self, files: dict[Any, dict[str, Any]]) -> None:
        self.files = files

    def get_json(self, path: str) -> Any:
        if path == "git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": {"sha": MAIN_SHA, "type": "commit"}}
        assert path.startswith("contents/")
        relative, _, query = path[len("contents/") :].partition("?")
        ref = urllib.parse.parse_qs(query).get("ref", [None])[0]
        if (relative, ref) in self.files:
            return _b64(self.files[(relative, ref)])
        if relative in self.files:
            return _b64(self.files[relative])
        raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]

    def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
        raise AssertionError("read-only evaluation must not dispatch")


def _activation(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_name": cd.QUOTE_ACTIVATION_SCHEMA,
        "schema_version": 2,
        "channel_username": "@lordchrist",
        "automatic_execution": True,
        "intake_schema": "preaccepted-v1",
    }
    payload.update(overrides)
    return payload


def _evaluate(files: dict[str, dict[str, Any]]) -> cd.DispatchDecision:
    return cd._evaluate_quote_batch(_DictClient(files), main_sha=MAIN_SHA, now_utc=NOW, journal={})


def test_v12_activation_wins_over_v10_and_fails_closed_on_schema() -> None:
    decision = _evaluate(
        {
            cd.QUOTE_V10_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V10_RELEASE_ID),
            cd.QUOTE_V12_ACTIVATION_PATH: _activation(
                schema_name="video-channel-manager.other", release_id=cd.QUOTE_V12_RELEASE_ID
            ),
        }
    )
    assert decision.action == "evidence_unknown"
    assert decision.reason == "invalid_v12_activation_schema"


def test_v11_disabled_automatic_execution_blocks() -> None:
    decision = _evaluate(
        {cd.QUOTE_V11_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V11_RELEASE_ID, automatic_execution=False)}
    )
    assert decision.action == "blocked"
    assert decision.reason == "v11_automatic_execution_disabled"


def test_v10_requires_active_v9_predecessor() -> None:
    decision = _evaluate({cd.QUOTE_V10_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V10_RELEASE_ID)})
    assert decision.action == "evidence_unknown"
    assert decision.reason == "v10_requires_active_v9_activation"


def test_v11_requires_active_v10_predecessor() -> None:
    decision = _evaluate({cd.QUOTE_V11_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V11_RELEASE_ID)})
    assert decision.action == "evidence_unknown"
    assert decision.reason == "v11_requires_active_v10_activation"


def test_v13_activation_wins_over_v12_and_fails_closed_on_schema() -> None:
    decision = _evaluate(
        {
            cd.QUOTE_V12_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V12_RELEASE_ID),
            cd.QUOTE_V13_ACTIVATION_PATH: _activation(
                schema_name="video-channel-manager.other", release_id=cd.QUOTE_V13_RELEASE_ID
            ),
        }
    )
    assert decision.action == "evidence_unknown"
    assert decision.reason == "invalid_v13_activation_schema"


def test_v13_requires_active_v12_predecessor() -> None:
    decision = _evaluate({cd.QUOTE_V13_ACTIVATION_PATH: _activation(release_id=cd.QUOTE_V13_RELEASE_ID)})
    assert decision.action == "evidence_unknown"
    assert decision.reason == "v13_requires_active_v12_activation"
