from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_charnock_workflow_archives_receipt_with_always_condition() -> None:
    workflow = yaml.safe_load(
        (ROOT / ".github/workflows/lordchrist-charnock-scheduled-reissue.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["scheduled-reissue"]["steps"]
    archive_steps = [
        s for s in steps if isinstance(s, dict) and s.get("name") == "Archive Charnock receipt evidence before job exit"
    ]
    assert len(archive_steps) == 1
    step = archive_steps[0]
    assert "always()" in str(step["if"])
    assert "steps.due.outputs.publication_id != ''" in str(step["if"])
    assert step["with"]["path"] == ".runtime/charnock-receipts"
    assert step["with"]["if-no-files-found"] == "ignore"


def test_charnock_reschedule_preserves_receipt_when_persist_push_conflicts(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "t@t"], check=True)
    ledger_rel = "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    (seed / Path(ledger_rel).parent).mkdir(parents=True, exist_ok=True)
    (seed / ledger_rel).write_text(json.dumps({"entries": []}), encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/state/lordchrist-telegram"],
        check=True,
        capture_output=True,
    )
    main_sha = subprocess.run(
        ["git", "-C", str(seed), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/main"],
        check=True,
        capture_output=True,
    )

    runner = tmp_path / "runner"
    subprocess.run(["git", "clone", str(bare), str(runner)], check=True, capture_output=True)
    (runner / "scripts").mkdir(parents=True, exist_ok=True)
    (runner / "scripts" / "lordchrist_charnock_reschedule.sh").write_text(
        (ROOT / "scripts" / "lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/usr/bin/env bash\necho '{main_sha}'\n", encoding="utf-8")
    os.chmod(bin_dir / "gh", 0o755)
    (bin_dir / "python").write_text(
        f"""#!/usr/bin/env python3
import json, subprocess, sys
from pathlib import Path

args = sys.argv[1:]
if "telegram_github_quality_gate" in " ".join(args):
    sys.exit(0)
if "lordchrist_charnock_reschedule" in " ".join(args):
    stage = args[2]
    ledger_path = Path(".state/lordchrist/{ledger_rel}")
    data = json.loads(ledger_path.read_text())
    if stage == "prepare":
        data["entries"].append({{"publication_id": "charnock-10", "state": "claimed"}})
        ledger_path.write_text(json.dumps(data))
    elif stage == "send":
        racer = Path({str(tmp_path / "racer")!r})
        subprocess.run(["git", "clone", "-b", "state/lordchrist-telegram", {str(bare)!r}, str(racer)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(racer), "config", "user.name", "r"], check=True)
        subprocess.run(["git", "-C", str(racer), "config", "user.email", "r@r"], check=True)
        (racer / "quote.txt").write_text("concurrent quote commit")
        subprocess.run(["git", "-C", str(racer), "add", "quote.txt"], check=True)
        subprocess.run(["git", "-C", str(racer), "commit", "-m", "concurrent"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(racer), "push", "origin", "HEAD:state/lordchrist-telegram"], check=True, capture_output=True)
        data["entries"][0].update({{"state": "sent", "new_message_id": 8888}})
        ledger_path.write_text(json.dumps(data))
        print(json.dumps({{"stage": "sent", "publication_id": "charnock-10", "message_id": 8888, "presentation_status": "matched"}}))
sys.exit(0)
""",
        encoding="utf-8",
    )
    os.chmod(bin_dir / "python", 0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "GITHUB_RUN_ID": "9001",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
            "GITHUB_SHA": main_sha,
            "PUBLICATION_ID": "charnock-10",
            "LEDGER_PATH": f".state/lordchrist/{ledger_rel}",
            "RECOVERY_MODE": "send",
            "RECOVERY_READBACK_ONLY": "false",
        }
    )
    proc = subprocess.run(
        ["bash", "scripts/lordchrist_charnock_reschedule.sh"],
        cwd=runner,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3
    receipt = runner / ".runtime/charnock-receipts/charnock-10-9001-1.json"
    ledger_snap = runner / ".runtime/charnock-receipts/charnock-10-9001-1-provider-receipt-ledger.json"
    assert receipt.is_file()
    assert ledger_snap.is_file()
    assert json.loads(receipt.read_text(encoding="utf-8"))["message_id"] == 8888
    assert json.loads(ledger_snap.read_text(encoding="utf-8"))["entries"][0]["new_message_id"] == 8888


def test_charnock_reschedule_preserves_ledger_when_send_stage_exits_nonzero(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "t@t"], check=True)
    ledger_rel = "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    (seed / Path(ledger_rel).parent).mkdir(parents=True, exist_ok=True)
    (seed / ledger_rel).write_text(json.dumps({"entries": []}), encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/state/lordchrist-telegram"],
        check=True,
        capture_output=True,
    )
    main_sha = subprocess.run(
        ["git", "-C", str(seed), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/main"], check=True, capture_output=True)

    runner = tmp_path / "runner"
    subprocess.run(["git", "clone", str(bare), str(runner)], check=True, capture_output=True)
    (runner / "scripts").mkdir(parents=True, exist_ok=True)
    (runner / "scripts" / "lordchrist_charnock_reschedule.sh").write_text(
        (ROOT / "scripts" / "lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/usr/bin/env bash\necho '{main_sha}'\n", encoding="utf-8")
    os.chmod(bin_dir / "gh", 0o755)
    (bin_dir / "python").write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path

args = sys.argv[1:]
if "telegram_github_quality_gate" in " ".join(args):
    sys.exit(0)
if "lordchrist_charnock_reschedule" in " ".join(args):
    stage = args[2]
    ledger_path = Path(".state/lordchrist/{ledger_rel}")
    data = json.loads(ledger_path.read_text())
    if stage == "prepare":
        data["entries"].append({{"publication_id": "charnock-10", "state": "claimed"}})
        ledger_path.write_text(json.dumps(data))
    elif stage == "send":
        data["entries"][0].update({{"state": "sent", "new_message_id": 9999}})
        ledger_path.write_text(json.dumps(data))
        print(json.dumps({{"stage": "sent", "publication_id": "charnock-10", "message_id": 9999}}))
        sys.exit(1)
sys.exit(0)
""",
        encoding="utf-8",
    )
    os.chmod(bin_dir / "python", 0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "GITHUB_RUN_ID": "9002",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
            "GITHUB_SHA": main_sha,
            "PUBLICATION_ID": "charnock-10",
            "LEDGER_PATH": f".state/lordchrist/{ledger_rel}",
            "RECOVERY_MODE": "send",
            "RECOVERY_READBACK_ONLY": "false",
        }
    )
    proc = subprocess.run(
        ["bash", "scripts/lordchrist_charnock_reschedule.sh"],
        cwd=runner,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3
    receipt = runner / ".runtime/charnock-receipts/charnock-10-9002-1.json"
    post_send = runner / ".runtime/charnock-receipts/charnock-10-9002-1-post-send-ledger.json"
    assert receipt.is_file()
    assert post_send.is_file()
    assert json.loads(receipt.read_text(encoding="utf-8"))["message_id"] == 9999
    assert json.loads(post_send.read_text(encoding="utf-8"))["entries"][0]["new_message_id"] == 9999


def test_charnock_reschedule_aborts_prepare_when_pre_send_ci_reproof_fails(tmp_path: Path) -> None:
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)

    seed = tmp_path / "seed"
    subprocess.run(["git", "init", str(seed)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.name", "t"], check=True)
    subprocess.run(["git", "-C", str(seed), "config", "user.email", "t@t"], check=True)
    ledger_rel = "content/telegram/lordchrist/telegraph-v1/publication-ledger.json"
    (seed / Path(ledger_rel).parent).mkdir(parents=True, exist_ok=True)
    (seed / ledger_rel).write_text(json.dumps({"entries": []}), encoding="utf-8")
    subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(seed), "commit", "-m", "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/state/lordchrist-telegram"],
        check=True,
        capture_output=True,
    )
    main_sha = subprocess.run(
        ["git", "-C", str(seed), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(["git", "-C", str(seed), "push", str(bare), "HEAD:refs/heads/main"], check=True, capture_output=True)

    runner = tmp_path / "runner"
    subprocess.run(["git", "clone", str(bare), str(runner)], check=True, capture_output=True)
    (runner / "scripts").mkdir(parents=True, exist_ok=True)
    (runner / "scripts" / "lordchrist_charnock_reschedule.sh").write_text(
        (ROOT / "scripts" / "lordchrist_charnock_reschedule.sh").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/usr/bin/env bash\necho '{main_sha}'\n", encoding="utf-8")
    os.chmod(bin_dir / "gh", 0o755)
    counter_file = tmp_path / "gate_calls.txt"
    (bin_dir / "python").write_text(
        f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path

args = sys.argv[1:]
counter = Path({str(counter_file)!r})
if "telegram_github_quality_gate" in " ".join(args):
    n = int(counter.read_text()) if counter.exists() else 0
    counter.write_text(str(n + 1))
    sys.exit(0 if n == 0 else 1)
if "lordchrist_charnock_reschedule" in " ".join(args):
    stage = args[2]
    ledger_path = Path(".state/lordchrist/{ledger_rel}")
    data = json.loads(ledger_path.read_text())
    if stage == "prepare":
        data["entries"].append({{"publication_id": "charnock-10", "state": "claimed"}})
        ledger_path.write_text(json.dumps(data))
    elif stage == "abort-prepare":
        data["entries"].clear()
        ledger_path.write_text(json.dumps(data))
    elif stage == "send":
        raise SystemExit("send must not execute after failed pre-send reproof")
sys.exit(0)
""",
        encoding="utf-8",
    )
    os.chmod(bin_dir / "python", 0o755)

    env = os.environ.copy()
    env.update(
        {
            "PATH": f"{bin_dir}:{env['PATH']}",
            "GITHUB_RUN_ID": "9003",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "schedule",
            "GITHUB_REPOSITORY": "FedorMilovanov/video-channel-manager",
            "GITHUB_SHA": main_sha,
            "PUBLICATION_ID": "charnock-10",
            "LEDGER_PATH": f".state/lordchrist/{ledger_rel}",
            "RECOVERY_MODE": "send",
            "RECOVERY_READBACK_ONLY": "false",
        }
    )
    proc = subprocess.run(
        ["bash", "scripts/lordchrist_charnock_reschedule.sh"],
        cwd=runner,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 3

    verify = tmp_path / "verify"
    subprocess.run(
        ["git", "clone", "-b", "state/lordchrist-telegram", str(bare), str(verify)],
        check=True,
        capture_output=True,
    )
    assert json.loads((verify / ledger_rel).read_text(encoding="utf-8"))["entries"] == []
