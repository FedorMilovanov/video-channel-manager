import subprocess
import sys
import textwrap

SCRIPT = textwrap.dedent("""
import sys, json
sys.path.insert(0,'src')
from video_channel_manager.persistence import Database
from sqlalchemy import inspect
db=Database('sqlite:///:memory:')
db.create_schema()
print(json.dumps(sorted(inspect(db.engine).get_table_names())))
""")
for label, imp in [
    ("none", ""),
    ("production", "import video_channel_manager.instagram.production"),
    ("local_resumable", "import video_channel_manager.instagram.local_resumable"),
    ("cli_app", "import video_channel_manager.cli.app"),
]:
    code = (imp + "\n" if imp else "") + SCRIPT
    r = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env={"PYTHONPATH": "src", "PATH": "/usr/bin:/bin"},
        check=False,
    )
    print(
        label,
        r.returncode,
        (r.stdout.strip().splitlines() or [""])[-1],
        r.stderr.strip().splitlines()[-1] if r.returncode else "",
    )
