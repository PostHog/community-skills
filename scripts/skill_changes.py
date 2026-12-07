#!/usr/bin/env python3
"""Report what a pull request changes in skills that already exist, for the reviewer.

Validation treats every skill the same way, so a pull request that replaces a listed skill passes the
same checks as one that adds a new skill. This script compares the pull request with its base and
prints a Markdown report, per skill directory the pull request touches:

- whether the directory already existed on the base,
- which files the pull request deletes from it,
- whether `allowed_tools` was added, changed, or removed, with the old and the new value.

It prints nothing when the pull request only adds new skill directories that set no `allowed_tools`.

Usage: python scripts/skill_changes.py --base REF [--head REF]
  --base  The branch the pull request merges into (for example origin/main). The comparison starts
          at the merge base of --base and --head, so commits that landed on the base later are not
          counted as changes.
  --head  The pull request's commit. Default: HEAD.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from build_registry import FRONTMATTER_RE

ROOT = Path(__file__).resolve().parent.parent
SKILLS_PREFIX = "skills/"

# Hidden first line of the report. The workflow finds its earlier comment by it and edits that one.
MARKER = "<!-- skill-changes-report -->"
# Keeps the comment well under GitHub's size limit when a pull request deletes a lot of files.
MAX_LISTED_FILES = 50
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_BACKTICK_RUN = re.compile(r"`+")


@dataclass(frozen=True)
class SkillSnapshot:
    """One skill directory at one commit: its file paths (relative to the directory) and SKILL.md."""

    files: frozenset[str]
    skill_md: str | None


@dataclass
class SkillChange:
    slug: str
    existed_on_base: bool
    exists_on_head: bool
    deleted_files: list[str] = field(default_factory=list)
    tools_before: Any = None
    tools_after: Any = None

    @property
    def tools_changed(self) -> bool:
        return self.tools_before != self.tools_after

    @property
    def needs_attention(self) -> bool:
        return self.existed_on_base or self.tools_changed


def allowed_tools(skill_md: str | None) -> Any:
    """The `allowed_tools` value from a SKILL.md, or None when it is missing or empty.

    The value is returned as written, even when it is not a list: validation rejects that shape
    separately, and the reviewer still needs to see what the pull request tried to set.
    """
    if skill_md is None:
        return None
    match = FRONTMATTER_RE.match(skill_md)
    if not match:
        return None
    try:
        frontmatter = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return "(frontmatter is not valid YAML)"
    if not isinstance(frontmatter, dict):
        return None
    return frontmatter.get("allowed_tools") or None


def compare(slug: str, base: SkillSnapshot | None, head: SkillSnapshot | None) -> SkillChange:
    base_files = base.files if base else frozenset()
    head_files = head.files if head else frozenset()
    return SkillChange(
        slug=slug,
        existed_on_base=base is not None,
        exists_on_head=head is not None,
        deleted_files=sorted(base_files - head_files),
        tools_before=allowed_tools(base.skill_md if base else None),
        tools_after=allowed_tools(head.skill_md if head else None),
    )


def _code(text: str) -> str:
    """Render untrusted text as an inline code span, so it cannot add Markdown, HTML, or mentions."""
    text = _CONTROL_CHARS.sub("?", text)
    longest = max((len(run) for run in _BACKTICK_RUN.findall(text)), default=0)
    fence = "`" * (longest + 1)
    pad = " " if text.startswith("`") or text.endswith("`") or not text.strip() else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def _tools(value: Any) -> str:
    if value is None:
        return "none"
    if isinstance(value, list):
        return ", ".join(_code(str(item)) for item in value) or "none"
    return _code(str(value))


def render(changes: list[SkillChange]) -> str:
    """The Markdown report, or an empty string when no change needs a reviewer's attention."""
    flagged = [change for change in changes if change.needs_attention]
    if not flagged:
        return ""

    lines = [
        MARKER,
        "### Skill changes to review",
        "",
        "This pull request changes existing skills or their `allowed_tools`. "
        "`allowed_tools` are pre-approved for the agent of everyone who installs the skill. "
        "This comment is updated on each push.",
    ]
    for change in flagged:
        if not change.existed_on_base:
            status = "new skill"
        elif change.exists_on_head:
            status = "existing skill, changed"
        else:
            status = "existing skill, deleted"
        lines += ["", f"**{_code(change.slug)}**: {status}"]

        if change.deleted_files:
            listed = change.deleted_files[:MAX_LISTED_FILES]
            files = ", ".join(_code(path) for path in listed)
            more = len(change.deleted_files) - len(listed)
            if more:
                files += f", and {more} more"
            lines.append(f"- Deletes {len(change.deleted_files)} file(s): {files}")
        if change.tools_changed:
            if change.tools_before is None:
                verb = "added"
            elif change.tools_after is None:
                verb = "removed"
            else:
                verb = "changed"
            lines.append(
                f"- `allowed_tools` {verb}: {_tools(change.tools_before)} → {_tools(change.tools_after)}"
            )
    return "\n".join(lines) + "\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True, encoding="utf-8", errors="replace"
    ).stdout


def _snapshot(repo: Path, ref: str, slug: str) -> SkillSnapshot | None:
    directory = f"{SKILLS_PREFIX}{slug}/"
    paths = [p for p in _git(repo, "ls-tree", "-r", "-z", "--name-only", ref, "--", directory).split("\0") if p]
    if not paths:
        return None
    files = frozenset(path[len(directory):] for path in paths)
    skill_md = _git(repo, "show", f"{ref}:{directory}SKILL.md") if "SKILL.md" in files else None
    return SkillSnapshot(files=files, skill_md=skill_md)


def touched_slugs(repo: Path, base: str, head: str) -> list[str]:
    changed = _git(repo, "diff", "--name-only", "-z", "--no-renames", base, head, "--", SKILLS_PREFIX).split("\0")
    # A file directly under skills/ is not a skill directory, so only paths with a slug segment count.
    return sorted({path.split("/")[1] for path in changed if path.count("/") >= 2})


def collect(base_ref: str, head_ref: str, repo: Path = ROOT) -> list[SkillChange]:
    base = _git(repo, "merge-base", base_ref, head_ref).strip()
    head = _git(repo, "rev-parse", "--verify", f"{head_ref}^{{commit}}").strip()
    return [
        compare(slug, _snapshot(repo, base, slug), _snapshot(repo, head, slug))
        for slug in touched_slugs(repo, base, head)
    ]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True, help="Branch the pull request merges into.")
    parser.add_argument("--head", default="HEAD", help="The pull request's commit (default: HEAD).")
    args = parser.parse_args()

    try:
        changes = collect(args.base, args.head)
    except subprocess.CalledProcessError as exc:
        print(f"git {' '.join(exc.cmd[1:])} failed:\n{exc.stderr}", file=sys.stderr)
        return 1
    sys.stdout.write(render(changes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
