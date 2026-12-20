"""OMEGA III VERITAS mutation-killer and invariant certification suite."""

from __future__ import annotations

import copy
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from video_channel_manager import lordchrist_charnock_reschedule as charnock
from video_channel_manager import telegram_multichannel_cli as cli
from video_channel_manager.lordchrist_cross_track_effect_guard import (
    require_no_cross_track_unresolved_effects,
    require_no_unresolved_provider_effects_across_tracks,
    unresolved_provider_effect_ids,
)
from video_channel_manager.platforms.vk.flood_control import (
    VkFloodControlEntry,
    VkFloodControlGate,
)
from video_channel_manager.telegram_multichannel_release import load_release
from video_channel_manager.telegram_multichannel_state import save_ledger
from video_channel_manager.telegram_publication_freshness import publication_deadline

ROOT = Path(__file__).resolve().parents[1]
AUDIT_DIR = ROOT / "docs/audits/2026-12-19-omega-ii"


def test_m1_m15_cross_track_guard_flags_may_exist_and_honors_retired_filter() -> None:
    """Kill M1 (drop provider_effect=='may_exist') and M15 (ignore retired filter)."""
    pending_ambiguous = SimpleNamespace(
        publication_id="pub-ambiguous",
        state="pending",
        provider_effect="may_exist",
    )
    retired_ambiguous = SimpleNamespace(
        publication_id="pub-retired",
        state="pending",
        provider_effect="may_exist",
    )
    clean_published = SimpleNamespace(
        publication_id="pub-ok",
        state="published",
        provider_effect="verified",
    )

    # M1: non-dispatching entry with provider_effect='may_exist' must still block.
    assert unresolved_provider_effect_ids([clean_published, pending_ambiguous]) == ("pub-ambiguous",)
    with pytest.raises(ValueError, match="pub-ambiguous"):
        require_no_unresolved_provider_effects_across_tracks(tracks={"track-a": [clean_published, pending_ambiguous]})

    # M15: explicitly retired entries must be excluded without clearing non-retired ones.
    assert (
        unresolved_provider_effect_ids(
            [retired_ambiguous],
            retired_publication_ids=frozenset({"pub-retired"}),
        )
        == ()
    )
    assert unresolved_provider_effect_ids(
        [retired_ambiguous, pending_ambiguous],
        retired_publication_ids=frozenset({"pub-retired"}),
    ) == ("pub-ambiguous",)


def test_m19_cross_track_guard_rejects_partial_predecessor_env(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Kill M19 (allowing only one of LORDCHRIST_PREDECESSOR_QUEUE_PATH / LEDGER_PATH)."""
    dummy = tmp_path / "dummy.json"
    args = {
        "profile_path": dummy,
        "legacy_queue_path": dummy,
        "legacy_ledger_path": dummy,
        "research_ledger_path": dummy,
    }

    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", str(dummy))
    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", raising=False)
    with pytest.raises(ValueError, match="configured together"):
        require_no_cross_track_unresolved_effects(**args)

    monkeypatch.delenv("LORDCHRIST_PREDECESSOR_QUEUE_PATH", raising=False)
    monkeypatch.setenv("LORDCHRIST_PREDECESSOR_LEDGER_PATH", str(dummy))
    with pytest.raises(ValueError, match="configured together"):
        require_no_cross_track_unresolved_effects(**args)


def test_m2_publication_deadline_rejects_lag_above_360_minutes() -> None:
    """Kill M2 (allowing max_lag_minutes > 360 in publication_deadline)."""
    release = load_release(ROOT / "content/telegram/legendary-poet/quiz/borodino-mamluks/release.json")
    pub_id = release.items[0].publication_id

    deadline_360 = publication_deadline(release, pub_id, max_lag_minutes=360)
    assert deadline_360.tzinfo is not None

    for invalid_lag in (361, 720):
        with pytest.raises(ValueError, match="between 1 and 360"):
            publication_deadline(release, pub_id, max_lag_minutes=invalid_lag)


def test_m5_vk_flood_lock_release_never_unlinks_foreign_nonce(tmp_path: Path) -> None:
    """Kill M5 (blind unlink in _mutation_lock finally without checking nonce)."""
    gate = VkFloodControlGate(tmp_path, "lordchrist")
    with gate._mutation_lock(timeout_seconds=1.0):
        # Simulate external takeover where the lock file was replaced with a foreign nonce.
        gate.lock_path.write_text("999999 foreign-nonce\n", encoding="ascii")
    assert gate.lock_path.exists()
    assert gate.lock_path.read_text(encoding="ascii").strip() == "999999 foreign-nonce"


def test_m16_vk_flood_entry_rejects_naive_timestamps() -> None:
    """Kill M16 (skipping tzinfo/utcoffset validation on VK flood-control ISO timestamps)."""
    with pytest.raises(ValueError, match="timezone-aware"):
        VkFloodControlEntry.from_mapping(
            "wall.post",
            {
                "first_observed_at": "2026-12-19T12:00:00",
                "last_observed_at": "2026-12-19T12:05:00+00:00",
                "occurrences": 1,
            },
        )
    with pytest.raises(ValueError, match="timezone-aware"):
        VkFloodControlEntry.from_mapping(
            "wall.post",
            {
                "first_observed_at": "2026-12-19T12:00:00+00:00",
                "last_observed_at": "2026-12-19T12:05:00",
                "occurrences": 1,
            },
        )


def test_m13_charnock_send_rejects_deleted_message_id_reuse(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Kill M13 (skipping new_id == deleted_telegram_message_id check in Charnock send)."""
    from tests.test_lordchrist_charnock_reschedule import CHAT, MESSAGE, URL, setup

    args, ledger, _, _ = setup(monkeypatch, tmp_path, existing_reissue="claimed")
    args.stage = "send"
    snapshot = copy.deepcopy(ledger)

    profile = SimpleNamespace(bot_token_env="TEST_CHARNOCK_TOKEN", bot_id=42, chat_id=CHAT)
    binding = SimpleNamespace(bot_id=42, chat_id=CHAT)
    monkeypatch.setattr(charnock, "load_channel_profile", lambda *_: profile)
    monkeypatch.setattr(charnock, "load_target_binding", lambda *_, **__: binding)
    monkeypatch.setenv("TEST_CHARNOCK_TOKEN", "bot-token-value")
    monkeypatch.setattr(
        charnock,
        "render_channel_post",
        lambda *_: charnock.RenderedChannelPost(
            html_text="<b>Body</b>",
            plain_text="Body",
            visible_char_count=4,
            telegraph_url=URL,
        ),
    )
    monkeypatch.setattr(charnock, "_expected_announcement_entities", lambda *_: [])

    class FakeTransport:
        def read_json(self, url: str, _params: dict[str, object]) -> dict[str, object]:
            if url.endswith("/getMe"):
                return {"ok": True, "result": {"id": 42, "username": "preaching_mp3_bot"}}
            return {
                "ok": True,
                "result": {"id": CHAT, "username": "lordchrist", "type": "channel"},
            }

        def post_json(self, _url: str, _payload: dict[str, object]) -> dict[str, object]:
            # Provider echoes the deleted message id -> must fail closed!
            return {
                "ok": True,
                "result": {"message_id": MESSAGE, "chat": {"id": CHAT}},
            }

    monkeypatch.setattr(charnock, "HttpxLiveTransport", FakeTransport)
    monkeypatch.setattr(charnock, "save_ledger", lambda *_: pytest.fail("Must not save reused message_id"))
    with pytest.raises(RuntimeError, match="mismatched message identity"):
        charnock.execute(args)
    assert ledger == snapshot


def test_m14_multichannel_send_once_rejects_mismatched_outcome_intent_id(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Kill M14 (skipping outcome.intent_id != envelope.intent_id guard in _send_persisted_once)."""
    from tests.test_telegram_multichannel_cli import _prepared_runtime
    from video_channel_manager.telegram_multichannel_outcome import GenericProviderOutcome

    profile, release, ledger, envelope = _prepared_runtime()
    ledger_path = tmp_path / "ledger.json"
    outcome_path = tmp_path / "outcome.json"
    save_ledger(ledger_path, ledger)

    monkeypatch.setattr(cli, "_consume_protected_generic_intent", lambda *_: None)
    monkeypatch.setattr(
        cli,
        "_send_exact_payload",
        lambda *_a, **_kw: GenericProviderOutcome(
            schema_name="video-channel-manager.telegram-generic-provider-outcome",
            schema_version=1,
            publication_id=envelope.publication_id,
            provider_payload_sha256=envelope.provider_payload_sha256,
            intent_id="wrong-intent-id-0000",
            provider_effect="may_exist",
            retryable=False,
            error="mismatched",
        ),
    )

    with pytest.raises(ValueError, match="not bound to the consumed intent"):
        cli._send_persisted_once(profile, release, ledger_path, envelope, outcome_path)
    assert not outcome_path.exists()


def _patch_is_remediated_in_head(patch_name: str) -> bool:
    if patch_name == "patch-1-legendary-poet-quiz.diff":
        wf = (ROOT / ".github/workflows/legendary-poet-illustrated-quiz.yml").read_text(encoding="utf-8")
        return (
            "MAX_PUBLICATION_LAG_MINUTES" in wf
            and "360" in wf
            and "!cancelled() && steps.send.outputs.exit_code != ''" in wf
        )
    if patch_name == "patch-2-vk-flood-control-lock.diff":
        src = (ROOT / "src/video_channel_manager/platforms/vk/flood_control.py").read_text(encoding="utf-8")
        return "_pid_is_running" in src and "nonce" in src
    if patch_name == "patch-3-charnock-receipt-durability.diff":
        wf = (ROOT / ".github/workflows/lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
        sh = (ROOT / "scripts/lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8")
        return "upload-artifact" in wf and ".runtime/charnock-receipts" in wf and ".runtime/charnock-receipts" in sh
    return False


def test_omega_ii_audit_artifacts_and_reference_patches_are_valid() -> None:
    """Verify tracked OMEGA II registries, harnesses, and patch diffs remain valid on HEAD.

    Each reference diff must be a well-formed unified patch and either apply
    cleanly on HEAD (`git apply --check`) or have its equivalent/stronger fix
    already integrated into HEAD (e.g., #1316 / #1315).
    """
    defect_reg = json.loads((AUDIT_DIR / "defect-registry.json").read_text(encoding="utf-8"))
    proof_reg = json.loads((AUDIT_DIR / "proof-registry.json").read_text(encoding="utf-8"))
    assert len(defect_reg["defects"]) == 23
    assert len(proof_reg["proofs"]) >= 8

    patches = sorted((AUDIT_DIR / "patches").glob("*.diff"))
    assert len(patches) == 3
    for patch in patches:
        diff_text = patch.read_text(encoding="utf-8")
        assert "--- a/" in diff_text and "+++ b/" in diff_text and "@@ " in diff_text
        proc = subprocess.run(
            ["git", "apply", "--check", str(patch)],
            check=False,
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0 or _patch_is_remediated_in_head(patch.name), (
            f"{patch.name} neither applies cleanly ({proc.stderr.strip()}) nor is remediated on HEAD"
        )
