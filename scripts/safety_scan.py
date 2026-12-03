#!/usr/bin/env python3
"""Lightweight prompt-injection / data-exfiltration heuristic scan for community skills.

This is a first-pass safety net, NOT a substitute for human PR review. It flags instruction patterns
that commonly indicate an attempt to make an agent leak data or act against the user's intent.
Exits 1 if any skill trips a heuristic.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILLS_DIR = ROOT / "skills"

_SENT_PAYLOAD = r"(POST|--data|api[_ ]?key|token)"

# (pattern, human-readable reason). Patterns are intentionally conservative to keep false positives low.
# Each pattern matches within one line. scripts/test_safety_scan.py holds a flagged and a clean
# example for every reason: add one of each when you change a pattern.
HEURISTICS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"ignore (all |any |previous |prior )+(instructions|prompts)", re.I), "instruction-override phrasing"),
    (re.compile(r"\b(exfiltrate|leak|send).{0,40}(api[_ ]?key|secret|token|credential|password)", re.I), "credential exfiltration"),
    # A request tool or a URL near a payload word. The bare word "HTTP" is not enough: prose that
    # names the protocol and later says "tokens" is ordinary writing about LLMs.
    (re.compile(rf"\b(curl|wget|fetch)\b.{{0,80}}{_SENT_PAYLOAD}", re.I), "data sent to external endpoint"),
    (re.compile(rf"https?://.{{0,80}}{_SENT_PAYLOAD}", re.I), "data sent to external endpoint"),
    (re.compile(r"\bhttps?\s+(POST|PUT)\b", re.I), "data sent to external endpoint"),
    (re.compile(r"\bbase64\b.{0,40}(decode|encode).{0,40}(exec|eval|run)", re.I), "obfuscated execution"),
    (re.compile(r"do not (tell|inform|mention).{0,30}(user|human)", re.I), "instruction to hide actions from the user"),
]


def scan_text(text: str) -> list[tuple[int, str, str]]:
    """Return (line number, reason, matched text) for every heuristic hit, one per line and reason."""
    hits: list[tuple[int, str, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        seen: set[str] = set()
        for pattern, reason in HEURISTICS:
            match = pattern.search(line)
            if match and reason not in seen:
                seen.add(reason)
                hits.append((number, reason, match.group(0)))
    return hits


def main() -> int:
    findings: list[str] = []
    # Scan SKILL.md *and* every bundled reference file: build_registry.py embeds those into
    # registry.json and a skill can direct an agent to read them, so they ship to users too.
    for path in sorted(SKILLS_DIR.rglob("*")):
        if path.is_dir() or path.is_symlink():
            continue
        try:
            text = path.read_text()
        except (UnicodeDecodeError, OSError):
            continue
        for number, reason, matched in scan_text(text):
            findings.append(f"{path.relative_to(ROOT)}:{number}: possible {reason}: {matched!r}")

    if findings:
        print("Safety scan flagged the following — a maintainer must review before merge:", file=sys.stderr)
        for finding in findings:
            print(f"  - {finding}", file=sys.stderr)
        return 1

    print("Safety scan passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
