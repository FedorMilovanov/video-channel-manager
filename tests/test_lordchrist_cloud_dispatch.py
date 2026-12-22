from __future__ import annotations

import base64
import json
import urllib.error
from email.message import Message
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import pytest

from scripts import lordchrist_cloud_dispatch as cd

ROOT = Path(__file__).resolve().parents[1]
MSK = ZoneInfo("Europe/Moscow")
MAIN_SHA = "a" * 40


def _b64_content(payload: dict[str, Any]) -> dict[str, Any]:
    return {"encoding": "base64", "content": base64.b64encode(json.dumps(payload).encode("utf-8")).decode("ascii")}


def test_repo_json_reader_accepts_github_line_wrapped_base64() -> None:
    payload = {"text": "quote evidence " * 20}
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    wrapped = "\n".join(encoded[index : index + 60] for index in range(0, len(encoded), 60))

    class ContentsClient:
        def get_json(self, path: str) -> Any:
            assert path == "contents/fixture.json?ref=" + MAIN_SHA
            return {"encoding": "base64", "content": wrapped}

        def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
            raise AssertionError("contents decoding must not dispatch a workflow")

    parsed, decoded_raw = cd._read_repo_json_with_raw(ContentsClient(), "fixture.json", ref=MAIN_SHA)

    assert parsed == payload
    assert decoded_raw == raw


def test_repo_json_reader_rejects_non_whitespace_base64_garbage() -> None:
    raw = json.dumps({"safe": True}).encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii") + "!"

    class ContentsClient:
        def get_json(self, path: str) -> Any:
            return {"encoding": "base64", "content": encoded}

        def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
            raise AssertionError("contents decoding must not dispatch a workflow")

    with pytest.raises(ValueError):
        cd._read_repo_json_with_raw(ContentsClient(), "fixture.json", ref=MAIN_SHA)


class FakeGitHubClient:
    def __init__(
        self,
        *,
        quote_queue: dict[str, Any] | None = None,
        quote_review: dict[str, Any] | None = None,
        quote_ledger: dict[str, Any] | None = None,
        charnock_calendar: dict[str, Any] | None = None,
        charnock_ledger: dict[str, Any] | None = None,
        active_workflows: set[str] | None = None,
        main_sha: str = MAIN_SHA,
    ) -> None:
        self.quote_queue = quote_queue or {
            "posts": [
                {"sequence": 1, "publication_id": "lordchrist-christmas-a01"},
                {"sequence": 2, "publication_id": "lordchrist-christmas-a47"},
            ]
        }
        self.quote_review = quote_review or {
            "calendar": {
                "slots": [
                    {"scheduled_on": "2026-12-20", "slot": "evening", "publication_id": "lordchrist-christmas-a01"},
                    {"scheduled_on": "2026-12-21", "slot": "morning", "publication_id": "lordchrist-christmas-a47"},
                ]
            }
        }
        self.quote_ledger = quote_ledger or {
            "entries": {
                "lordchrist-christmas-a01": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "published_at_utc": None,
                },
                "lordchrist-christmas-a47": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "published_at_utc": None,
                },
            }
        }
        self.charnock_calendar = charnock_calendar or {
            "schema_version": 4,
            "calendar_status": "scheduled",
            "slots": [
                {"publication_id": "lordchrist-telegraph-charnock-11", "scheduled_on_moscow": "2026-12-22"},
                {"publication_id": "lordchrist-telegraph-charnock-12", "scheduled_on_moscow": "2026-12-25"},
            ],
        }
        self.charnock_ledger = charnock_ledger or {"entries": {}}
        self.active_workflows = active_workflows or set()
        self.main_sha = main_sha
        self.dispatches: list[tuple[str, dict[str, str]]] = []

    def get_json(self, path: str) -> Any:
        if path == "git/ref/heads/main":
            return {"ref": "refs/heads/main", "object": {"sha": self.main_sha, "type": "commit"}}
        if path.startswith(f"contents/{cd.QUOTE_V8_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
        if path.startswith(f"contents/{cd.QUOTE_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "Not Found", None, None)  # type: ignore[arg-type]
        if path.startswith(f"contents/{cd.QUOTE_QUEUE_PATH}?"):
            return _b64_content(self.quote_queue)
        if path.startswith(f"contents/{cd.QUOTE_REVIEW_PATH}?"):
            return _b64_content(self.quote_review)
        if path.startswith(f"contents/{cd.QUOTE_LEDGER_PATH}?"):
            return _b64_content(self.quote_ledger)
        if path.startswith(f"contents/{cd.CHARNOCK_CALENDAR_V4_PATH}?"):
            return _b64_content(self.charnock_calendar)
        if path.startswith(f"contents/{cd.CHARNOCK_LEDGER_PATH}?"):
            return _b64_content(self.charnock_ledger)
        for workflow in (cd.QUOTE_WORKFLOW, cd.CHARNOCK_WORKFLOW):
            if path.startswith(f"actions/workflows/{workflow}/runs?"):
                status = "in_progress" if workflow in self.active_workflows else "completed"
                return {"workflow_runs": [{"status": status}]}
        if path.startswith(f"contents/{cd.QUIZ_ACTIVATION_PATH}?"):
            raise urllib.error.HTTPError(path, 404, "not found", Message(), None)
        raise AssertionError(f"unexpected GET {path}")

    def dispatch_workflow(self, workflow_file: str, inputs: dict[str, str]) -> int:
        self.dispatches.append((workflow_file, inputs))
        return 204


def _lane(report: dict[str, Any], name: str) -> dict[str, Any]:
    return cast(dict[str, Any], next(row for row in report["lanes"] if row["lane"] == name))


def test_duplicate_json_keys_in_repo_evidence_fail_closed_before_dispatch(tmp_path: Path) -> None:
    client = FakeGitHubClient()
    original_get_json = client.get_json
    valid_calendar = json.dumps(client.quote_review["calendar"], ensure_ascii=False).encode("utf-8")
    duplicate_review = b'{"calendar":{"slots":[]},"calendar":' + valid_calendar + b"}"

    def get_json(path: str) -> Any:
        if path.startswith(f"contents/{cd.QUOTE_REVIEW_PATH}?"):
            return {
                "encoding": "base64",
                "content": base64.b64encode(duplicate_review).decode("ascii"),
            }
        return original_get_json(path)

    client.get_json = get_json  # type: ignore[method-assign]
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)

    assert _lane(report, "quote-batch")["action"] == "evidence_unknown"
    assert client.dispatches == []


def test_quote_batch_open_evening_slot_dry_run_then_dispatch_once(tmp_path: Path) -> None:
    client = FakeGitHubClient()
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)

    journal_path = tmp_path / "cloud-dispatch-journal.json"
    journal_before = b'{"schema_version":1,"dispatches":{}}\n'
    journal_path.write_bytes(journal_before)

    dry = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=False)
    assert client.dispatches == []
    assert _lane(dry, "quote-batch")["action"] == "dispatch"
    assert _lane(dry, "quote-batch")["dispatched"] is False
    assert _lane(dry, "quiz") == {
        "lane": "quiz",
        "action": "noop",
        "reason": "no_future_series_activation",
        "dispatched": False,
    }
    assert journal_path.read_bytes() == journal_before

    live = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(live, "quote-batch")["dispatched"] is True
    assert client.dispatches == [
        (
            cd.QUOTE_WORKFLOW,
            {
                "action": "publish-batch",
                "publication_id": "lordchrist-christmas-a01",
                "confirm": "PUBLISH-BATCH:lordchrist-christmas-a01",
            },
        )
    ]

    # Repeated tick inside the same open slot must NOT dispatch again.
    second = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(second, "quote-batch")["reason"] == "already_dispatched_in_local_journal"
    assert len(client.dispatches) == 1


def test_dry_run_reads_existing_journal_without_mutating_it(tmp_path: Path) -> None:
    client = FakeGitHubClient()
    now_utc = datetime(2026, 12, 20, 20, 5, tzinfo=MSK).astimezone(UTC)
    journal_path = tmp_path / "cloud-dispatch-journal.json"
    journal_key = "quote-batch:lordchrist-christmas-a01:2026-12-20:evening"
    journal_before = (
        json.dumps(
            {"schema_version": 1, "dispatches": {journal_key: {"status": "dispatched"}}},
            separators=(",", ":"),
        )
        + "\n"
    ).encode("utf-8")
    journal_path.write_bytes(journal_before)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=False)
    quote = _lane(report, "quote-batch")

    assert quote["action"] == "noop"
    assert quote["reason"] == "already_dispatched_in_local_journal"
    assert quote["publication_id"] == "lordchrist-christmas-a01"
    assert quote["slot_key"] == "2026-12-20:evening"
    assert quote["dispatched"] is False
    assert client.dispatches == []
    assert journal_path.read_bytes() == journal_before


@pytest.mark.parametrize(
    ("calendar_slots", "expected_reason"),
    [
        (
            [
                {"scheduled_on": "2026-12-21", "slot": "midday", "publication_id": "lordchrist-christmas-a01"},
                {"scheduled_on": "2026-12-21", "slot": "evening", "publication_id": "lordchrist-christmas-a47"},
            ],
            "partial_start_requires_adjacent_calendar_and_verified_morning_receipt",
        ),
        (
            [
                {"scheduled_on": "2026-12-21", "slot": "morning", "publication_id": "lordchrist-christmas-a01"},
                {"scheduled_on": "2026-12-21", "slot": "midday", "publication_id": "lordchrist-christmas-a47"},
            ],
            "partial_end_requires_adjacent_calendar_and_evening_plan",
        ),
    ],
    ids=["standalone-midday-evening", "unproved-morning-midday-end"],
)
def test_quote_dispatcher_blocks_unproved_partial_midday_boundaries(
    tmp_path: Path,
    calendar_slots: list[dict[str, str]],
    expected_reason: str,
) -> None:
    client = FakeGitHubClient(quote_review={"calendar": {"slots": calendar_slots}})
    now_utc = datetime(2026, 12, 21, 15, 5, tzinfo=MSK).astimezone(UTC)

    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)

    quote = _lane(report, "quote-batch")
    assert quote["action"] == "blocked"
    assert quote["reason"] == expected_reason
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("terminal_entry", "state"),
    [
        (
            {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "message_id": 1663,
                "published_at_utc": "2026-12-20T17:00:00Z",
            },
            "published",
        ),
        (
            {
                "state": "skipped",
                "provider_effect": "impossible",
                "intent_id": None,
                "attempted_at_utc": None,
                "published_at_utc": None,
            },
            "skipped",
        ),
    ],
    ids=["published-after-pending", "skipped-after-pending"],
)
def test_quote_batch_blocks_terminal_entries_after_pending_head(
    tmp_path: Path, terminal_entry: dict[str, Any], state: str
) -> None:
    client = FakeGitHubClient(
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {
                    "state": "pending",
                    "provider_effect": "impossible",
                    "published_at_utc": None,
                },
                "lordchrist-christmas-a47": terminal_entry,
            }
        }
    )
    now_utc = datetime(2026, 12, 20, 20, 10, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    assert quote["action"] == "blocked"
    assert quote["reason"] == f"terminal_entry_after_pending:lordchrist-christmas-a47:{state}"
    assert client.dispatches == []


@pytest.mark.parametrize(
    ("terminal_entry", "state"),
    [
        (
            {
                "state": "published",
                "provider_effect": "verified",
                "dispatch_mode": "scheduled",
                "message_id": None,
                "published_at_utc": "2026-12-20T17:00:00Z",
            },
            "published",
        ),
        (
            {"state": "skipped", "provider_effect": "impossible", "intent_id": "old-intent"},
            "skipped",
        ),
        (
            {
                "state": "skipped",
                "provider_effect": "impossible",
                "attempted_at_utc": "2026-12-20T16:59:00Z",
            },
            "skipped",
        ),
    ],
    ids=["published-without-message-id", "skipped-with-residual-intent", "skipped-with-attempt-time"],
)
def test_quote_batch_rejects_corrupt_orphan_terminal_history(
    tmp_path: Path, terminal_entry: dict[str, Any], state: str
) -> None:
    client = FakeGitHubClient(
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {"state": "pending", "provider_effect": "impossible"},
                "lordchrist-christmas-a47": {"state": "pending", "provider_effect": "impossible"},
                "lordchrist-christmas-stray": terminal_entry,
            }
        }
    )
    now_utc = datetime(2026, 12, 20, 20, 10, tzinfo=MSK).astimezone(UTC)

    quote = _lane(cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True), "quote-batch")

    if state == "published":
        assert quote["action"] == "evidence_unknown"
        assert quote["reason"] == "invalid_published_message_id:lordchrist-christmas-stray"
    else:
        assert quote["action"] == "blocked"
        assert (
            quote["reason"]
            == f"unresolved_out_of_queue_entry:lordchrist-christmas-stray:{state}:{terminal_entry['provider_effect']}"
        )
    assert client.dispatches == []


@pytest.mark.parametrize("state,effect", [("claimed", "none"), ("sent", "may_exist"), ("unknown", "uncertain")])
def test_quote_batch_refuses_blind_retry_on_unresolved_entry(tmp_path: Path, state: str, effect: str) -> None:
    client = FakeGitHubClient(
        quote_ledger={
            "entries": {
                "lordchrist-christmas-a01": {"state": state, "provider_effect": effect, "published_at_utc": None},
                "lordchrist-christmas-a47": {"state": "pending", "provider_effect": "none", "published_at_utc": None},
            }
        }
    )
    now_utc = datetime(2026, 12, 20, 20, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=now_utc, state_dir=tmp_path, execute=True)
    assert _lane(report, "quote-batch")["action"] == "blocked"
    assert "unresolved_no_retry" in _lane(report, "quote-batch")["reason"]
    assert client.dispatches == []


def test_quote_batch_skips_when_workflow_run_is_active_or_outside_window(tmp_path: Path) -> None:
    active = FakeGitHubClient(active_workflows={cd.QUOTE_WORKFLOW})
    inside = datetime(2026, 12, 20, 20, 15, tzinfo=MSK).astimezone(UTC)
    assert (
        _lane(cd.evaluate_and_dispatch(active, now_utc=inside, state_dir=tmp_path, execute=True), "quote-batch")[
            "reason"
        ]
        == "workflow_run_active"
    )
    assert active.dispatches == []

    idle = FakeGitHubClient()
    for hour, minute in ((19, 59), (21, 0)):
        outside = datetime(2026, 12, 20, hour, minute, tzinfo=MSK).astimezone(UTC)
        assert (
            _lane(cd.evaluate_and_dispatch(idle, now_utc=outside, state_dir=tmp_path, execute=True), "quote-batch")[
                "reason"
            ]
            == "outside_open_quote_slot"
        )
    assert idle.dispatches == []


def test_charnock_v4_window_exclusions_and_no_blind_retry(tmp_path: Path) -> None:
    client = FakeGitHubClient()
    assert (
        _lane(
            cd.evaluate_and_dispatch(
                client,
                now_utc=datetime(2026, 12, 22, 12, 4, tzinfo=MSK).astimezone(UTC),
                state_dir=tmp_path,
                execute=True,
            ),
            "charnock-v4",
        )["reason"]
        == "outside_v4_window"
    )
    assert (
        _lane(
            cd.evaluate_and_dispatch(
                client,
                now_utc=datetime(2026, 12, 22, 14, 0, tzinfo=MSK).astimezone(UTC),
                state_dir=tmp_path,
                execute=True,
            ),
            "charnock-v4",
        )["reason"]
        == "outside_v4_window"
    )
    assert client.dispatches == []

    due = datetime(2026, 12, 22, 12, 10, tzinfo=MSK).astimezone(UTC)
    report = cd.evaluate_and_dispatch(client, now_utc=due, state_dir=tmp_path, execute=True)
    assert _lane(report, "charnock-v4")["dispatched"] is True
    assert client.dispatches == [
        (
            cd.CHARNOCK_WORKFLOW,
            {"publication_id": "lordchrist-telegraph-charnock-11", "confirm": cd.CHARNOCK_DISPATCH_CONFIRM},
        )
    ]

    # Existing reissue entry blocks blind retry even with a fresh journal.
    retry_client = FakeGitHubClient(
        charnock_ledger={"entries": {"lordchrist-telegraph-charnock-11": {"scheduled_reissue": {"state": "unknown"}}}}
    )
    blocked = cd.evaluate_and_dispatch(retry_client, now_utc=due, state_dir=tmp_path / "fresh", execute=True)
    assert _lane(blocked, "charnock-v4")["action"] == "blocked"
    assert _lane(blocked, "charnock-v4")["reason"] == "existing_reissue_no_retry:unknown"
    assert retry_client.dispatches == []

    # Excluded IDs (09 verified, 13 held) are never dispatched.
    bad_cal = FakeGitHubClient(
        charnock_calendar={
            "schema_version": 4,
            "calendar_status": "scheduled",
            "slots": [{"publication_id": "lordchrist-telegraph-charnock-13", "scheduled_on_moscow": "2026-12-22"}],
        }
    )
    excluded = cd.evaluate_and_dispatch(bad_cal, now_utc=due, state_dir=tmp_path / "excl", execute=True)
    assert _lane(excluded, "charnock-v4")["reason"] == "disallowed_charnock_publication_id"
    assert bad_cal.dispatches == []


def test_systemd_template_is_hardened_and_no_catchup() -> None:
    service = (ROOT / "ops/lordchrist-cloud-dispatch/vcm-cloud-dispatch.service").read_text(encoding="utf-8")
    timer = (ROOT / "ops/lordchrist-cloud-dispatch/vcm-cloud-dispatch.timer").read_text(encoding="utf-8")
    assert "LoadCredential=github-dispatch:/etc/vcm-cloud-dispatch/github-dispatch" in service
    assert "NoNewPrivileges=true" in service
    assert "ProtectSystem=strict" in service
    assert "LORDCHRIST_TELEGRAM_BOT_TOKEN" not in service
    assert "Persistent=false" in timer
    assert "OnCalendar=*-*-* *:00/10:00 UTC" in timer


def test_operator_handoff_prepares_service_account_and_tokenized_dry_run() -> None:
    readme = (ROOT / "ops/lordchrist-cloud-dispatch/README.md").read_text(encoding="utf-8")
    assert "getent passwd vcm-cloud-dispatch" in readme
    assert "useradd --system --user-group" in readme
    assert "getent group vcm-cloud-dispatch" in readme
    assert 'GH_TOKEN="$(cat /etc/vcm-cloud-dispatch/github-dispatch)"' in readme
    assert "--state-dir /tmp/vcm-dry" in readme
    assert "read-only GitHub GETs; no workflow-dispatch POST" in readme
    assert "Do not add `--dispatch` for this check." in readme
    assert "No measured GitHub schedule lag or delivery SLA is claimed here" in readme
    assert "Single-host scope" in readme
    assert "independent clock only" in readme
    assert "not an independent execution provider" in readme
    assert "Adding another workflow or cron in the same GitHub repository does not change that boundary." in readme
    assert "fsyncs the journal file and containing directory before POST" in readme
    assert "validates journal schema and every dispatch record" in readme
    assert "exact 40-hex `main` commit whose post-merge CI is green" in readme
    assert "Partial-midday boundary calendars remain non-authorizing" in readme
    assert "Until that proof gate is implemented in both the writer and dispatcher" in readme
    assert "After any `main` advance, disable the timer using step 7" in readme
    assert "lost-response regressions cover both quote-batch and Charnock" in readme
    assert "Activation — only after step 5" in readme
    assert "do not create paid infrastructure without approval" in readme
    assert "Previously granted publication authorization does not need to be requested again" in readme
    assert readme.index("Pre-activation gate") < readme.index("systemctl enable --now")
    assert readme.index("read-only GitHub GETs; no workflow-dispatch POST") < readme.index("systemctl enable --now")
    assert "A running timer or accepted workflow-dispatch request is not a publication receipt" in readme
    assert "No blind retry" not in readme


def test_operator_handoff_marks_one_shot_acceptance_unperformed_without_host() -> None:
    readme = (ROOT / "ops/lordchrist-cloud-dispatch/README.md").read_text(encoding="utf-8")
    marker = "4. **One-shot timer-triggered acceptance"
    section = readme.split(marker, maxsplit=1)[1].split("\n5. **Pre-activation gate", maxsplit=1)[0]
    code = section.split("```sh\n", maxsplit=1)[1].split("\n     ```", maxsplit=1)[0]

    assert "Current acceptance status: NOT PERFORMED" in section
    assert "Do not ask the repository owner to search for a host" in section
    assert "infer a target" in section
    assert "connect to the already prepared Linux host" not in section
    assert "Persistent=false" in code
    assert "--on-active=2s" in code
    assert "--wait --collect --pipe" in code
    assert "--dispatch" not in code
    assert "systemctl enable" not in code
    assert "journal_sha256_before" in code
    assert "journal_sha256_after" in code
    assert "Operational journal changed" in code
    assert "cloud-dispatch-journal.json" in code
    assert "/var/lib/vcm-cloud-dispatch" in code
    assert "expected_main=a5cf510cc3fc5b75bec31724bbc189a4563a250f" in code
