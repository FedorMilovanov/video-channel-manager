import subprocess
import sys

mods = [
    "video_channel_manager.lordchrist_quiz",
    "video_channel_manager.telegram_editorial_hold",
    "video_channel_manager.telegram_multichannel_audio",
    "video_channel_manager.telegram_multichannel_payloads",
    "video_channel_manager.telegram_multichannel_release",
    "video_channel_manager.telegram_multichannel_state",
    "video_channel_manager.telegram_multichannel_transport",
    "video_channel_manager.telegram_multichannel_video",
    "video_channel_manager.telegram_publication_freshness",
    "video_channel_manager.telegram_release_review",
    "video_channel_manager.telegram_target_binding",
    "video_channel_manager.platforms.youtube.chapter_release",
    "video_channel_manager.platforms.youtube.writer",
    "video_channel_manager.editorial",
    "video_channel_manager.editorial.youtube_copy_safe",
    "video_channel_manager.telegram_publisher",
    "video_channel_manager.telegram_quote_runtime",
    "video_channel_manager.lordchrist_shorts",
    "video_channel_manager.lordchrist_shorts_snapshot_readiness",
]
for m in mods:
    code = f"import {m}; print('OK')"
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"},
        check=False,
    )
    status = "OK" if r.returncode == 0 else "FAIL"
    err = (r.stderr.strip().splitlines() or [""])[-1]
    print(f"{status:4} {m} {err[:120]}")
