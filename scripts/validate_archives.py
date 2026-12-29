#!/usr/bin/env python3
"""Check the Git index after staging generated monthly archives, before publishing.

Existing untouched hubs may have historical missing links: recovery is separate.
Newly generated archives/shards must be staged, and changed hubs must have all
their advertised monthly files and source shards in the index.
Fail closed if a generated publication removes existing archive records, source
memberships, or navigable months. Historical reconciliation is a separate task.
The same checks can compare the rebased commit against origin/main.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path, PurePosixPath

MONTH = r"\d{4}-(?:0[1-9]|1[0-2])"
LINK = re.compile(rf"^- \[({MONTH})\]\(([^)]+)\) \(\d+ papers?\)$", re.MULTILINE)
SHARD = re.compile(rf"docs/data/{MONTH}\.json")
ARCHIVE = re.compile(rf"docs/[^/]+/{MONTH}\.md")
HUB = re.compile(r"docs/[^/]+\.md")
PAPER_ROW = re.compile(r"^\|\s*\d{4}-\d{2}-\d{2}\s*\|")
ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-zA-Z0-9.-]+/\d{7})(?:v\d+)?")
ARXIV_LINK = re.compile(
    r"\[([^\]]+)\]\(https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/([^\s)]+)\)"
)


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True)


def paths(output: str) -> set[str]:
    return set(output.rstrip("\0").split("\0")) - {""}


def base_id(value: str) -> str:
    """Compare paper identity, not version or enrichment metadata."""
    return re.sub(r"v\d+$", "", value) if ARXIV_ID.fullmatch(value) else value


def archive_ids(content: str) -> set[str]:
    ids = set()
    for lineno, line in enumerate(content.splitlines(), 1):
        if not PAPER_ROW.match(line):
            continue
        # The generated PDF cell uses the arXiv ID as its link label.
        # Ignore other links, e.g. a code URL or one embedded in a title.
        matches = {
            base_id(label) for label, href in ARXIV_LINK.findall(line)
            if ARXIV_ID.fullmatch(label)
            and base_id(label) == base_id(href.removesuffix(".pdf"))
        }
        if len(matches) != 1:
            raise ValueError(f"cannot identify paper row at line {lineno}")
        ids.update(matches)
    return ids


def shard_ids(content: str) -> set[tuple[str, str]]:
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("expected a topic mapping")
    memberships = set()
    for topic, records in data.items():
        if not isinstance(records, dict):
            raise ValueError(f"expected paper mapping for topic {topic!r}")
        memberships.update((topic, base_id(paper_id)) for paper_id in records)
    return memberships


def missing_records(path: str, before: set, after: set) -> list[str]:
    missing = sorted(before - after)
    if not missing:
        return []
    sample = ", ".join(map(str, missing[:5]))
    return [f"{path}: archive continuity violation: {len(missing)} existing "
            f"record(s) removed (examples: {sample})"]


def validate(root: Path, base: str = "HEAD", candidate: str | None = None) -> list[str]:
    """Validate staged publication by default, or a committed candidate against base."""
    base_paths = paths(git(root, "ls-tree", "-r", "--name-only", "-z", base))
    if candidate is None:
        indexed = paths(git(root, "ls-files", "-z"))
        changed = paths(git(root, "diff", "--cached", "--no-renames", "--name-only", "-z", base))
        prefix = ""
    else:
        indexed = paths(git(root, "ls-tree", "-r", "--name-only", "-z", candidate))
        changed = paths(git(root, "diff", "--no-renames", "--name-only", "-z", base, candidate))
        prefix = candidate
    errors = []

    def proposed(path: str) -> str:
        return git(root, "show", f"{prefix}:{path}")

    # Untracked generated files can be silently omitted by git add if an ignore
    # pattern matches them. Scan the working tree for the staged check only.
    if candidate is None:
        for pattern, matcher in (("data/*.json", SHARD), ("*/*.md", ARCHIVE)):
            for file in (root / "docs").glob(pattern):
                path = file.relative_to(root).as_posix()
                if file.is_file() and matcher.fullmatch(path) and path not in indexed:
                    errors.append(f"Generated file not staged: {path}")

    # Do not require a complete historical store just to update it. Compare
    # changed paths against their last published bytes, including orphaned
    # archives whose canonical JSON is already missing. A nonempty new shard
    # must not replace the old Markdown with a successful-looking subset.
    deleted = base_paths - indexed
    for path in sorted(changed):
        parser = archive_ids if ARCHIVE.fullmatch(path) else shard_ids if SHARD.fullmatch(path) else None
        if parser:
            if path in deleted:
                errors.append(f"{path}: archive continuity violation: existing file removed")
                continue
            if path not in indexed:
                continue
            try:
                after = parser(proposed(path))
                if path in base_paths:
                    before = parser(git(root, "show", f"{base}:{path}"))
                    errors.extend(missing_records(path, before, after))
            except ValueError as exc:
                errors.append(f"{path}: cannot validate archive continuity: {exc}")
        elif HUB.fullmatch(path) and path in base_paths:
            old = git(root, "show", f"{base}:{path}")
            if "## Monthly Archives\n" not in old:
                continue
            # Protect previously navigable months even if the old source shard
            # was absent. A legacy link to a nonexistent archive is not evidence
            # of published records and need not be retained by this guard.
            prior_months = {
                month for month, href in LINK.findall(old)
                if f"docs/{PurePosixPath(path).stem}/{month}.md" in base_paths
                and href == f"{PurePosixPath(path).stem}/{month}.md"
            }
            new = proposed(path) if path in indexed else ""
            current_months = {
                month for month, href in LINK.findall(new)
                if href == f"{PurePosixPath(path).stem}/{month}.md"
            } if "## Monthly Archives\n" in new else set()
            for month in sorted(prior_months - current_months):
                errors.append(f"{path}: archive continuity violation: existing navigation month {month} removed")

    # Also catch deleted targets referenced by a previously unchanged hub.
    for hub in sorted(p for p in indexed if HUB.fullmatch(p)):
        content = proposed(hub)
        if "## Monthly Archives\n" not in content:
            continue
        for month, href in LINK.findall(content):
            expected = f"{PurePosixPath(hub).stem}/{month}.md"
            target = f"docs/{expected}"
            shard = f"docs/data/{month}.json"
            # Only gate new/changed hubs or a removal of a dependency.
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="HEAD", help="trusted prior Git revision")
    parser.add_argument("--candidate", help="compare a committed revision instead of the Git index")
    args = parser.parse_args()
    root = Path(git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
    errors = validate(root, base=args.base, candidate=args.candidate)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        print("Publication blocked; preserve prior archive IDs and investigate before retrying.")
        return 1
    print("Monthly archive commit validation passed." if args.candidate
          else "Monthly archive staging validation passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
