"""Event-matrix test for the secret-scan range selector (MAX W26 ask #3).

Run under bash. Builds a throwaway repo with a known commit topology and asserts
what each GITHUB_EVENT_NAME would scan.
"""
import os, subprocess, sys, tempfile, pathlib

SELECTOR = r'''
case "$GITHUB_EVENT_NAME" in
  pull_request) range="origin/${GITHUB_BASE_REF}..HEAD" ;;
  schedule|workflow_dispatch) range="--all" ;;
  push)
    if [[ "${GITHUB_EVENT_BEFORE}" =~ ^0+$ ]]; then range="--all"
    else range="${GITHUB_EVENT_BEFORE}..${GITHUB_SHA}"; fi ;;
  *) range="-1" ;;
esac
printf '%s' "$range"
'''

def sh(cmd, cwd, **env):
    e = {**os.environ, **env}
    return subprocess.run(cmd, cwd=cwd, shell=True, capture_output=True, text=True, env=e).stdout.strip()

def make_repo(tmp):
    d = pathlib.Path(tmp) / "r"; d.mkdir()
    g = lambda c: subprocess.run(c, cwd=d, shell=True, capture_output=True, text=True, check=True)
    g("git init -q -b main && git config user.email a@b && git config user.name t")
    for n in ("a", "b"):
        (d / f"{n}.txt").write_text(n); g(f"git add . && git commit -q -m {n}")
    g("git checkout -q -b feat && git checkout -q main")
    g("git update-ref refs/remotes/origin/main $(git rev-parse main)")
    return d

def scanned(repo, range_):
    if range_ == "-1":
        r = subprocess.run("git rev-list -1 HEAD | wc -l", cwd=repo, shell=True, capture_output=True, text=True)
        return int(r.stdout.strip() or 0)
    r = subprocess.run(f"git rev-list {range_} 2>/dev/null | wc -l", cwd=repo, shell=True,
                       capture_output=True, text=True)
    return int(r.stdout.strip() or 0)

def selector(repo, **env):
    script = pathlib.Path(repo) / "_sel.sh"
    script.write_text("#!/usr/bin/env bash\n" + SELECTOR)
    return subprocess.run(["bash", str(script)], cwd=repo, capture_output=True,
                          text=True, env={**os.environ, **env}).stdout.strip()

results = []
def check(name, got, want):
    ok = got == want
    results.append(ok)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}: got={got} want={want}")

with tempfile.TemporaryDirectory() as tmp:
    repo = make_repo(tmp)
    g = lambda c: subprocess.run(c, cwd=repo, shell=True, capture_output=True, text=True, check=True)
    base = sh("git rev-parse main", repo)
    g("git checkout -q feat")
    for n in ("c", "d", "e"):
        (repo / f"{n}.txt").write_text(n); g(f"git add . && git commit -q -m {n}")
    tip = sh("git rev-parse HEAD", repo)

    print("event matrix:")
    # 1. pull_request: base..head -> the 3 feature commits
    r = selector(repo, GITHUB_EVENT_NAME="pull_request", GITHUB_BASE_REF="main")
    check("pull_request range", r, "origin/main..HEAD")
    check("pull_request scanned", scanned(repo, r), 3)

    # 2. schedule: --all -> every commit across refs (2 main + 3 feat = 5)
    r = selector(repo, GITHUB_EVENT_NAME="schedule")
    check("schedule range", r, "--all")
    check("schedule scanned", scanned(repo, r), 5)

    # 3. push, multi-commit: before..sha -> the 3 pushed commits
    r = selector(repo, GITHUB_EVENT_NAME="push", GITHUB_EVENT_BEFORE=base, GITHUB_SHA=tip)
    check("push multi range", r, f"{base}..{tip}")
    check("push multi scanned", scanned(repo, r), 3)

    # 4. push, single commit: before..sha -> exactly 1
    g("git checkout -q main && git merge -q --no-ff feat -m merged")
    pre = sh("git rev-parse main^1", repo); post = sh("git rev-parse main", repo)
    r = selector(repo, GITHUB_EVENT_NAME="push", GITHUB_EVENT_BEFORE=pre, GITHUB_SHA=post)
    check("push merged scanned", scanned(repo, r), 4)   # 3 side commits + merge

    # 5. push, branch creation: all-zero BEFORE -> --all
    z = "0" * 40
    r = selector(repo, GITHUB_EVENT_NAME="push", GITHUB_EVENT_BEFORE=z, GITHUB_SHA=post)
    check("push zero-before range", r, "--all")
    check("push zero-before scanned", scanned(repo, r), 6)

    # 6. the OLD behaviour for comparison: -1 on a two-parent merge
    r = selector(repo, GITHUB_EVENT_NAME="pushish")
    check("legacy fallback range", r, "-1")
    check("legacy fallback scanned on merge", scanned(repo, "-1"), 1)

print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
