#!/usr/bin/env python3
"""Check the Git index after staging generated monthly archives, before publishing.

Existing untouched hubs may have historical missing links: recovery is separate.
Newly generated archives/shards must be staged, and changed hubs must have all
their advertised monthly files and source shards in the index.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path, PurePosixPath

MONTH = r"\d{4}-(?:0[1-9]|1[0-2])"
LINK = re.compile(rf"^- \[({MONTH})\]\(([^)]+)\) \(\d+ papers?\)$", re.MULTILINE)
SHARD = re.compile(rf"docs/data/{MONTH}\.json")
ARCHIVE = re.compile(rf"docs/[^/]+/{MONTH}\.md")
HUB = re.compile(r"docs/[^/]+\.md")


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def paths(output: str) -> set[str]:
    return set(output.rstrip("\0").split("\0")) - {""}


def validate(root: Path) -> list[str]:
    indexed = paths(git(root, "ls-files", "-z"))
    changed = paths(git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"))
    errors = []

    # Untracked generated files can be silently omitted by git add if an ignore
    # pattern matches them. Scan the working tree, not just staged changes.
    for pattern, matcher in (("data/*.json", SHARD), ("*/*.md", ARCHIVE)):
        for file in (root / "docs").glob(pattern):
            path = file.relative_to(root).as_posix()
            if file.is_file() and matcher.fullmatch(path) and path not in indexed:
                errors.append(f"Generated file not staged: {path}")

    # Also catch deleted targets referenced by a previously unchanged hub.
    deleted = paths(git(root, "diff", "--cached", "--name-only", "--diff-filter=D", "-z"))
    for hub in sorted(p for p in indexed if HUB.fullmatch(p)):
        content = git(root, "show", f":{hub}")
        if "## Monthly Archives\n" not in content:
            continue
        for month, href in LINK.findall(content):
            expected = f"{PurePosixPath(hub).stem}/{month}.md"
            target = f"docs/{expected}"
            shard = f"docs/data/{month}.json"
            # Only gate new/changed hubs or a staged removal of a dependency.
            # Untouched legacy broken links are deliberately not a global gate.
            if hub not in changed and target not in deleted and shard not in deleted:
                continue
            if href != expected:
                errors.append(f"{hub}: invalid archive link {href!r}; expected {expected!r}")
            if target not in indexed:
                errors.append(f"{hub}: missing staged archive {target}")
            if shard not in indexed:
                errors.append(f"{hub}: missing staged source shard {shard}")
    return sorted(set(errors))


def main() -> int:
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    errors = validate(root)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print("Monthly archive staging validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
