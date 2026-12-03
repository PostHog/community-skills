#!/usr/bin/env python3
"""Vendor third-party skills into skills/ from a pinned upstream commit.

vendored.yml lists each vendored skill: the upstream repo, a full commit SHA, the upstream SKILL.md,
and the upstream files to bundle. This script copies the upstream instructions unchanged, writes
this catalog's frontmatter and a credit section around them, and records a SHA-256 of every upstream
and generated file in vendored.lock.json.

Usage: python scripts/vendor_skills.py [--adopt SLUG ...] [--check | --verify-upstream]
  (no flag)          Fetch every skill at its pinned commit, rewrite skills/<slug>/ and the lock.
  --adopt SLUG       With no other flag: let the sync replace an existing skills/SLUG that was
                     added by hand, so it becomes a vendored skill.
  --check            Offline. Fail if a vendored skill directory differs from the lock.
  --verify-upstream  Fetch again and fail if upstream or the generated files differ from the lock.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"
MANIFEST_PATH = ROOT / "vendored.yml"
LOCK_PATH = ROOT / "vendored.lock.json"

SLUG_PATTERN = re.compile(r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+$")
# A full SHA only. A branch or tag can move, so it does not pin anything.
COMMIT_PATTERN = re.compile(r"^[0-9a-f]{40}$")
HANDLE_PATTERN = re.compile(r"^[a-zA-Z0-9](?:-?[a-zA-Z0-9]){0,38}$")
FRONTMATTER_RE = re.compile(r"^---\n(.*?)\n---\n?(.*)$", re.DOTALL)

# Licenses that allow redistribution with only a notice requirement.
ALLOWED_LICENSES = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "ISC"}
MAX_FILE_BYTES = 256 * 1024  # matches build_registry.py
FETCH_TIMEOUT_SECONDS = 30
RAW_HOST = "https://raw.githubusercontent.com"

SKILL_KEYS = {"slug", "name", "description", "tags", "author_handle", "author_name", "license", "note", "source"}
SOURCE_KEYS = {"repo", "commit", "version", "skill_md", "files"}


class VendorError(Exception):
    pass


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_relative_path(value: Any, label: str) -> str:
    """Return a normalized relative POSIX path, rejecting anything that could leave its root."""
    if not isinstance(value, str) or not value:
        raise VendorError(f"{label} must be a non-empty string")
    path = PurePosixPath(value)
    if path.is_absolute() or "\\" in value or any(part in ("", ".", "..") for part in path.parts):
        raise VendorError(f"{label} '{value}' must be a relative path without '.' or '..' segments")
    if path.as_posix() != value:
        raise VendorError(f"{label} '{value}' is not normalized")
    return value


def _text(container: dict[str, Any], key: str, label: str, *, required: bool = True) -> str:
    value = container.get(key)
    if value is None and not required:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise VendorError(f"{label}: '{key}' must be a non-empty string")
    return value.strip()


def _validate_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise VendorError("each entry under 'skills' must be a map")
    slug = entry.get("slug")
    if not isinstance(slug, str) or not SLUG_PATTERN.fullmatch(slug) or "--" in slug or len(slug) > 64:
        raise VendorError(f"invalid slug '{slug}'")
    unknown = set(entry) - SKILL_KEYS
    if unknown:
        raise VendorError(f"{slug}: unknown keys {sorted(unknown)}")

    source = entry.get("source")
    if not isinstance(source, dict):
        raise VendorError(f"{slug}: 'source' must be a map")
    unknown = set(source) - SOURCE_KEYS
    if unknown:
        raise VendorError(f"{slug}: unknown source keys {sorted(unknown)}")

    repo = _text(source, "repo", slug)
    if not REPO_PATTERN.fullmatch(repo):
        raise VendorError(f"{slug}: source.repo '{repo}' must be 'owner/name'")
    commit = _text(source, "commit", slug)
    if not COMMIT_PATTERN.fullmatch(commit):
        raise VendorError(f"{slug}: source.commit must be a full 40-character commit SHA")

    license_id = _text(entry, "license", slug)
    if license_id not in ALLOWED_LICENSES:
        raise VendorError(f"{slug}: license '{license_id}' is not one of {sorted(ALLOWED_LICENSES)}")

    author_handle = _text(entry, "author_handle", slug)
    if not HANDLE_PATTERN.fullmatch(author_handle):
        raise VendorError(f"{slug}: author_handle '{author_handle}' is not a GitHub handle")

    tags = entry.get("tags", [])
    if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
        raise VendorError(f"{slug}: 'tags' must be a list of strings")

    raw_files = source.get("files")
    if not isinstance(raw_files, dict) or not raw_files:
        raise VendorError(f"{slug}: source.files must map upstream paths to bundled paths")
    files: dict[str, str] = {}
    for upstream_path, bundled_path in raw_files.items():
        upstream = _safe_relative_path(upstream_path, f"{slug}: upstream path")
        bundled = _safe_relative_path(bundled_path, f"{slug}: bundled path")
        if bundled == "SKILL.md":
            raise VendorError(f"{slug}: SKILL.md is generated and cannot be a bundled file")
        if bundled in files.values():
            raise VendorError(f"{slug}: bundled path '{bundled}' is listed twice")
        files[upstream] = bundled
    # The upstream license requires its notice to travel with every copy.
    if not any(PurePosixPath(bundled).name.upper().startswith("LICENSE") for bundled in files.values()):
        raise VendorError(f"{slug}: source.files must bundle the upstream LICENSE file")

    return {
        "slug": slug,
        "name": _text(entry, "name", slug),
        "description": " ".join(_text(entry, "description", slug, required=False).split()),
        "tags": tags,
        "author_handle": author_handle,
        "author_name": _text(entry, "author_name", slug),
        "license": license_id,
        "note": " ".join(_text(entry, "note", slug, required=False).split()),
        "repo": repo,
        "commit": commit,
        "version": _text(source, "version", slug, required=False),
        "skill_md": _safe_relative_path(source.get("skill_md"), f"{slug}: source.skill_md"),
        "files": files,
    }


def load_manifest() -> list[dict[str, Any]]:
    raw = yaml.safe_load(MANIFEST_PATH.read_text()) or {}
    if not isinstance(raw, dict) or not isinstance(raw.get("skills"), list):
        raise VendorError("vendored.yml must contain a 'skills' list")
    entries = [_validate_entry(entry) for entry in raw["skills"]]
    slugs = [entry["slug"] for entry in entries]
    duplicates = sorted({slug for slug in slugs if slugs.count(slug) > 1})
    if duplicates:
        raise VendorError(f"duplicate vendored slugs: {duplicates}")
    return entries


def load_lock() -> dict[str, Any]:
    if not LOCK_PATH.exists():
        return {}
    lock = json.loads(LOCK_PATH.read_text())
    return lock.get("skills", {})


def _fetch(repo: str, commit: str, path: str) -> bytes:
    url = f"{RAW_HOST}/{repo}/{commit}/{path}"
    request = urllib.request.Request(url, headers={"User-Agent": "community-skills-vendor"})
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            data = response.read(MAX_FILE_BYTES + 1)
    except urllib.error.URLError as exc:
        raise VendorError(f"could not fetch {url}: {exc}") from exc
    if len(data) > MAX_FILE_BYTES:
        raise VendorError(f"{url} is over the {MAX_FILE_BYTES}-byte per-file limit")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise VendorError(f"{url} is not UTF-8 text; only text files may be vendored") from exc
    return data


def _join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _render_skill_md(entry: dict[str, Any], upstream_skill_md: bytes) -> bytes:
    slug = entry["slug"]
    match = FRONTMATTER_RE.match(upstream_skill_md.decode("utf-8"))
    if not match:
        raise VendorError(f"{slug}: upstream SKILL.md has no YAML frontmatter block")
    upstream_frontmatter = yaml.safe_load(match.group(1)) or {}
    body = match.group(2).strip("\n")

    description = entry["description"] or " ".join(str(upstream_frontmatter.get("description", "")).split())
    if not description:
        raise VendorError(f"{slug}: no description in vendored.yml or in the upstream SKILL.md")

    source_url = f"https://github.com/{entry['repo']}/blob/{entry['commit']}/{entry['skill_md']}"
    license_files = sorted(
        bundled for bundled in entry["files"].values() if PurePosixPath(bundled).name.upper().startswith(("LICENSE", "NOTICE"))
    )
    metadata = {
        "vendored_from": source_url,
        "vendored_commit": entry["commit"],
        "vendored_sha256": _sha256(upstream_skill_md),
    }
    if entry["version"]:
        metadata["vendored_version"] = entry["version"]
    frontmatter = {
        "name": entry["name"],
        "description": description,
        "trust_tier": "community",
        "tags": entry["tags"],
        "author_handle": entry["author_handle"],
        "license": f"{entry['license']}. {_join(license_files)} {'has' if len(license_files) == 1 else 'have'} complete terms",
        "metadata": metadata,
    }
    rendered_frontmatter = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True, width=100)

    credit = [
        f"This skill was written by [{entry['author_name']}]({source_url}).",
        f"It is vendored here from commit `{entry['commit'][:12]}` under the {entry['license']} license.",
        "The instructions above are unchanged from upstream.",
        "Only the frontmatter was written for this catalog.",
    ]
    if entry["note"]:
        credit.append(entry["note"])
    verb = "has" if len(license_files) == 1 else "have"
    credit.append(f"The bundled {_join([f'`{name}`' for name in license_files])} {verb} the full terms.")

    return f"---\n{rendered_frontmatter}---\n\n{body}\n\n## Credit\n\n{' '.join(credit)}\n".encode()


def _build_skill(entry: dict[str, Any]) -> tuple[dict[str, str], dict[str, bytes]]:
    """Fetch one skill and return (upstream hashes by upstream path, generated files by bundled path)."""
    upstream_skill_md = _fetch(entry["repo"], entry["commit"], entry["skill_md"])
    upstream_hashes = {entry["skill_md"]: _sha256(upstream_skill_md)}
    output = {"SKILL.md": _render_skill_md(entry, upstream_skill_md)}
    for upstream_path, bundled_path in entry["files"].items():
        data = _fetch(entry["repo"], entry["commit"], upstream_path)
        upstream_hashes[upstream_path] = _sha256(data)
        output[bundled_path] = data
    return upstream_hashes, output


def _lock_entry(entry: dict[str, Any], upstream_hashes: dict[str, str], output: dict[str, bytes]) -> dict[str, Any]:
    return {
        "repo": entry["repo"],
        "commit": entry["commit"],
        "upstream": upstream_hashes,
        "files": {path: _sha256(data) for path, data in output.items()},
    }


def _files_on_disk(skill_dir: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(skill_dir.rglob("*")):
        rel = path.relative_to(skill_dir).as_posix()
        if path.is_symlink():
            raise VendorError(f"{skill_dir.name}: symlinks are not allowed ('{rel}')")
        if path.is_file():
            files[rel] = path.read_bytes()
    return files


def sync(adopt: set[str]) -> None:
    entries = load_manifest()
    previous = load_lock()
    lock: dict[str, Any] = {}
    for entry in entries:
        slug = entry["slug"]
        skill_dir = SKILLS_DIR / slug
        if skill_dir.exists() and slug not in previous and slug not in adopt:
            raise VendorError(
                f"{slug}: skills/{slug} already exists and is not a vendored skill; pass --adopt {slug} to replace it"
            )
        upstream_hashes, output = _build_skill(entry)
        locked = previous.get(slug)
        # A pinned commit is immutable, so a different hash for the same commit means the fetch
        # returned something other than what was reviewed. Refuse to overwrite the lock with it.
        if locked and locked["repo"] == entry["repo"] and locked["commit"] == entry["commit"]:
            for path, digest in upstream_hashes.items():
                if path in locked["upstream"] and locked["upstream"][path] != digest:
                    raise VendorError(f"{slug}: upstream '{path}' changed without a new commit SHA")
        if skill_dir.is_symlink():
            raise VendorError(f"{slug}: skill directories must not be symlinks")
        if skill_dir.exists():
            shutil.rmtree(skill_dir)
        for path, data in output.items():
            target = skill_dir / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        lock[slug] = _lock_entry(entry, upstream_hashes, output)
        print(f"vendored {slug} from {entry['repo']}@{entry['commit'][:12]} ({len(output)} file(s))")

    removed = sorted(set(previous) - set(lock))
    for slug in removed:
        print(f"note: {slug} is no longer in vendored.yml; delete skills/{slug} if it should go", file=sys.stderr)
    LOCK_PATH.write_text(json.dumps({"version": 1, "skills": lock}, indent=2, sort_keys=True) + "\n")


def _compare(slug: str, expected: dict[str, str], actual: dict[str, bytes], what: str) -> list[str]:
    problems = []
    for path in sorted(set(expected) | set(actual)):
        if path not in actual:
            problems.append(f"{slug}: {what} '{path}' is missing")
        elif path not in expected:
            problems.append(f"{slug}: {what} '{path}' is not in vendored.lock.json")
        elif _sha256(actual[path]) != expected[path]:
            problems.append(f"{slug}: {what} '{path}' does not match vendored.lock.json")
    return problems


def check(*, verify_upstream: bool) -> list[str]:
    entries = load_manifest()
    lock = load_lock()
    problems: list[str] = []
    for slug in sorted(set(lock) - {entry["slug"] for entry in entries}):
        problems.append(f"{slug}: in vendored.lock.json but not in vendored.yml")
    for entry in entries:
        slug = entry["slug"]
        locked = lock.get(slug)
        if not locked:
            problems.append(f"{slug}: not in vendored.lock.json")
            continue
        if locked["repo"] != entry["repo"] or locked["commit"] != entry["commit"]:
            problems.append(f"{slug}: vendored.yml pins a different repo or commit than vendored.lock.json")
            continue
        skill_dir = SKILLS_DIR / slug
        if skill_dir.is_symlink() or not skill_dir.is_dir():
            problems.append(f"{slug}: skills/{slug} is missing or is a symlink")
            continue
        on_disk = _files_on_disk(skill_dir)
        problems.extend(_compare(slug, locked["files"], on_disk, "file"))
        if verify_upstream:
            upstream_hashes, output = _build_skill(entry)
            if upstream_hashes != locked["upstream"]:
                problems.append(f"{slug}: upstream content at the pinned commit does not match vendored.lock.json")
            # Regenerating also catches a manifest edit (name, tags, note) that was not synced.
            if {path: _sha256(data) for path, data in output.items()} != locked["files"]:
                problems.append(f"{slug}: files generated from vendored.yml do not match vendored.lock.json")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adopt", action="append", default=[], metavar="SLUG", help="Replace a hand-added skill.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Offline: fail if vendored skills differ from the lock.")
    group.add_argument("--verify-upstream", action="store_true", help="Fetch again and compare with the lock.")
    args = parser.parse_args()

    try:
        if not (args.check or args.verify_upstream):
            sync(set(args.adopt))
            return 0
        problems = check(verify_upstream=args.verify_upstream)
    except VendorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if problems:
        print("Vendored skills are out of sync — run: python scripts/vendor_skills.py", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("Vendored skills match vendored.lock.json." + (" Upstream verified." if args.verify_upstream else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
