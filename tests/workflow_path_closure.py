"""Resolve a workflow's path filter against the import closure of what it runs.

A `paths:` filter only decides *when* a workflow fires. When the filter names the
entry script but not the modules that script imports, a change to a dependency runs
the ordinary CI suite but skips the workflow that proves the specific behaviour
(issue #1291 for the slot observer, #1297 for five more workflows).

The helpers here are deliberately dependency-free and read the real workflow YAML and
the real import graph, so the test fails the moment either drifts.
"""

from __future__ import annotations

import ast
import fnmatch
from pathlib import Path
from collections.abc import Iterable

import yaml

ROOT = Path(__file__).resolve().parents[1]


def _resolve(root: Path, module: str) -> Path | None:
    for base in ("src/", ""):
        candidate = root / (base + module.replace(".", "/") + ".py")
        if candidate.is_file():
            return candidate
        package = root / base / module.replace(".", "/") / "__init__.py"
        if package.is_file():
            return package
    return None


def _dotted(root: Path, path: Path) -> str:
    parts = list(path.relative_to(root).parts)
    if parts[0] == "src":
        parts = parts[1:]
    return ".".join(parts[:-1])


def imported_modules(path: Path, root: Path) -> set[str]:
    """Every module reference in the file, resolved through relative imports."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    package = _dotted(root, path)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = node.module or ""
            if node.level:
                base = package.split(".")[: max(0, len(package.split(".")) - (node.level - 1))]
                prefix = ".".join(base + ([node.module] if node.module else []))
            names.add(prefix)
            names.update(f"{prefix}.{alias.name}" for alias in node.names if alias.name != "*")
    return names


def import_closure(root: Path, entries: Iterable[Path]) -> set[str]:
    """Repo-relative paths of the entries and every in-repo module they import."""
    seen: set[Path] = set()
    todo = list(entries)
    while todo:
        path = todo.pop()
        if path in seen:
            continue
        seen.add(path)
        for module in imported_modules(path, root):
            if module.startswith(("video_channel_manager", "scripts")):
                resolved = _resolve(root, module)
                if resolved is not None:
                    todo.append(resolved)
    return {path.relative_to(root).as_posix() for path in seen}


def pattern_matches(path: str, patterns: Iterable[str]) -> bool:
    """GitHub Actions `paths:` semantics for the forms used in this repository."""
    for pattern in patterns:
        if pattern.endswith("/**"):
            if path.startswith(pattern[:-2]):
                return True
        elif "*" in pattern:
            # `dir/*.py`, `tests/test_svodka_*.py`, `*.yml`, `**/x` — fnmatch handles `*`,
            # and `**` already short-circuited above.
            if fnmatch.fnmatchcase(path, pattern) or fnmatch.fnmatchcase(path, pattern.replace("**", "*")):
                return True
        elif path == pattern:
            return True
    return False


def workflow_paths(workflow: str, root: Path = ROOT) -> set[str]:
    """Union of every `paths:` list across pull_request and push in the workflow."""
    data = yaml.safe_load((root / ".github/workflows" / workflow).read_text(encoding="utf-8"))
    on = data.get("on") if "on" in data else data.get(True)
    patterns: set[str] = set()
    for trigger in ("pull_request", "push"):
        config = on.get(trigger) or {}
        if isinstance(config, dict):
            patterns.update(config.get("paths") or [])
    return patterns


def entry_points(workflow: str, root: Path = ROOT) -> set[Path]:
    """Modules the workflow invokes via `python -m package.module`."""
    import re

    text = (root / ".github/workflows" / workflow).read_text(encoding="utf-8")
    found: set[Path] = set()
    for module in set(re.findall(r"-m\s+((?:scripts|video_channel_manager)\.[\w.]+)", text)):
        resolved = _resolve(root, module)
        if resolved is not None:
            found.add(resolved)
    return found


def uncovered_for_entries(workflow: str, entries: Iterable[Path], root: Path = ROOT) -> list[str]:
    """Closure gaps for explicit entry files (used when the workflow runs a script, not `-m`)."""
    closure = import_closure(root, entries)
    patterns = workflow_paths(workflow, root)
    return sorted(path for path in closure if not pattern_matches(path, patterns))


def uncovered(workflow: str, root: Path = ROOT) -> list[str]:
    entries = entry_points(workflow, root)
    if not entries:
        return []
    return uncovered_for_entries(workflow, entries, root)
