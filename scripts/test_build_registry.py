"""How build_registry reads the optional publisher_key from a skill's frontmatter.

Run: python -m unittest discover -s scripts
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from build_registry import _parse_skill


def _parse(frontmatter_extra: str = "") -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        skill_dir = Path(tmp) / "example-skill"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text(
            f"---\nname: Example skill\ndescription: Does a thing. Use when you need it.\n{frontmatter_extra}---\n\nBody.\n"
        )
        return _parse_skill(skill_dir)


class TestPublisherKey(unittest.TestCase):
    def test_absent_key_is_an_empty_string(self) -> None:
        self.assertEqual(_parse()["publisher_key"], "")

    def test_valid_key_is_carried_into_the_entry(self) -> None:
        for key in ("3f9a1c0e", "0123abcd", "a" * 16, "f" * 64):
            with self.subTest(key=key):
                self.assertEqual(_parse(f'publisher_key: "{key}"\n')["publisher_key"], key)

    def test_malformed_key_is_rejected(self) -> None:
        for raw in (
            '"3F9A1C0E"',  # uppercase
            '"3f9a1c0"',  # too short
            f'"{"a" * 65}"',  # too long
            '"3f9a1c0g"',  # not hex
            '"3f9a-1c0e"',  # punctuation
            '"3f9a1c0e\\n"',  # trailing newline
            '""',  # empty
            "12345678",  # unquoted, so YAML reads an integer
            "[3f9a1c0e]",  # a list
            "true",
        ):
            with self.subTest(raw=raw):
                with self.assertRaisesRegex(ValueError, "'publisher_key' must be"):
                    _parse(f"publisher_key: {raw}\n")


if __name__ == "__main__":
    unittest.main()
