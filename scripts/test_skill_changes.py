"""The pull request report on changes to existing skills and their allowed_tools.

Run: python -m unittest discover -s scripts
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from skill_changes import MARKER, SkillSnapshot, allowed_tools, collect, compare, render


def skill_md(tools: str = "") -> str:
    return f"---\nname: Demo\ndescription: Demo skill.\n{tools}---\n\n# Demo\n"


def snapshot(*files: str, tools: str = "") -> SkillSnapshot:
    return SkillSnapshot(files=frozenset({"SKILL.md", *files}), skill_md=skill_md(tools))


class TestAllowedTools(unittest.TestCase):
    def test_reads_the_list(self) -> None:
        self.assertEqual(allowed_tools(skill_md("allowed_tools:\n  - query\n")), ["query"])

    def test_missing_or_empty_is_none(self) -> None:
        self.assertIsNone(allowed_tools(skill_md()))
        self.assertIsNone(allowed_tools(skill_md("allowed_tools: []\n")))
        self.assertIsNone(allowed_tools(None))
        self.assertIsNone(allowed_tools("# No frontmatter\n"))

    def test_keeps_a_value_that_is_not_a_list(self) -> None:
        self.assertEqual(allowed_tools(skill_md("allowed_tools: query\n")), "query")

    def test_invalid_yaml_is_reported_not_raised(self) -> None:
        self.assertEqual(allowed_tools("---\nname: [\n---\n"), "(frontmatter is not valid YAML)")


class TestCompare(unittest.TestCase):
    def test_new_skill_without_tools_needs_no_attention(self) -> None:
        change = compare("demo", None, snapshot("references/a.md"))
        self.assertFalse(change.existed_on_base)
        self.assertEqual(change.deleted_files, [])
        self.assertFalse(change.needs_attention)

    def test_new_skill_with_tools_is_flagged(self) -> None:
        change = compare("demo", None, snapshot(tools="allowed_tools: [query]\n"))
        self.assertTrue(change.tools_changed)
        self.assertTrue(change.needs_attention)

    def test_existing_skill_lists_deleted_files(self) -> None:
        change = compare("demo", snapshot("references/a.md", "references/b.md"), snapshot("references/b.md"))
        self.assertTrue(change.existed_on_base)
        self.assertEqual(change.deleted_files, ["references/a.md"])
        self.assertFalse(change.tools_changed)
        self.assertTrue(change.needs_attention)

    def test_deleted_skill_lists_every_file(self) -> None:
        change = compare("demo", snapshot("references/a.md"), None)
        self.assertFalse(change.exists_on_head)
        self.assertEqual(change.deleted_files, ["SKILL.md", "references/a.md"])

    def test_widened_tools(self) -> None:
        change = compare(
            "demo", snapshot(tools="allowed_tools: [query]\n"), snapshot(tools="allowed_tools: [query, sql]\n")
        )
        self.assertEqual((change.tools_before, change.tools_after), (["query"], ["query", "sql"]))
        self.assertTrue(change.tools_changed)


class TestRender(unittest.TestCase):
    def test_empty_when_only_new_skills_without_tools(self) -> None:
        self.assertEqual(render([compare("demo", None, snapshot())]), "")
        self.assertEqual(render([]), "")

    def test_reports_existing_skill_deletions_and_tools(self) -> None:
        report = render([
            compare("demo", snapshot("references/a.md"), snapshot(tools="allowed_tools: [query]\n")),
            compare("fresh", None, snapshot()),
        ])
        self.assertTrue(report.startswith(MARKER))
        self.assertIn("**`demo`**: existing skill, changed", report)
        self.assertIn("- Deletes 1 file(s): `references/a.md`", report)
        self.assertIn("- `allowed_tools` added: none → `query`", report)
        self.assertNotIn("fresh", report)

    def test_reports_removed_and_changed_tools(self) -> None:
        removed = render([compare("demo", snapshot(tools="allowed_tools: [query]\n"), snapshot())])
        self.assertIn("- `allowed_tools` removed: `query` → none", removed)
        changed = render(
            [compare("demo", snapshot(tools="allowed_tools: [a]\n"), snapshot(tools="allowed_tools: [a, b]\n"))]
        )
        self.assertIn("- `allowed_tools` changed: `a` → `a`, `b`", changed)

    def test_reports_a_deleted_skill(self) -> None:
        self.assertIn("**`demo`**: existing skill, deleted", render([compare("demo", snapshot(), None)]))

    def test_untrusted_text_stays_inside_code_spans(self) -> None:
        tools = 'allowed_tools: ["`@someone` <img src=x>", "a\\nb"]\n'
        report = render([compare("demo", None, snapshot(tools=tools))])
        self.assertIn("`` `@someone` <img src=x> ``", report)
        self.assertIn("`a?b`", report)

    def test_caps_the_deleted_file_list(self) -> None:
        many = [f"references/{i:03}.md" for i in range(60)]
        report = render([compare("demo", snapshot(*many), snapshot())])
        self.assertIn("- Deletes 60 file(s): ", report)
        self.assertIn(", and 10 more", report)
        self.assertNotIn("references/059.md", report)


class TestCollect(unittest.TestCase):
    """Runs against a throwaway git repository, the way the workflow runs against the PR checkout."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)
        self.env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        self.git("init", "-q", "-b", "main")
        self.committed = False

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, text=True
        ).stdout.strip()

    def write(self, path: str, content: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def commit(self) -> None:
        # Plumbing rather than `git commit`, so commit hooks and signing settings cannot interfere.
        self.git("add", "-A")
        tree = self.git("write-tree")
        parent = ["-p", "HEAD"] if self.committed else []
        self.git("update-ref", "HEAD", self.git("commit-tree", tree, *parent, "-m", "change"))
        self.committed = True

    def test_compares_the_branch_with_its_merge_base(self) -> None:
        self.write("skills/kept/SKILL.md", skill_md("allowed_tools: [query]\n"))
        self.write("skills/kept/references/old.md", "old\n")
        self.write("skills/untouched/SKILL.md", skill_md())
        self.write("README.md", "readme\n")
        self.commit()

        self.git("checkout", "-q", "-b", "pr")
        self.write("skills/kept/SKILL.md", skill_md("allowed_tools: [query, sql]\n"))
        (self.repo / "skills/kept/references/old.md").unlink()
        self.write("skills/fresh/SKILL.md", skill_md())
        self.write("README.md", "changed\n")
        self.commit()

        # A skill added on main after the branch point is not part of this pull request.
        self.git("checkout", "-q", "main")
        self.write("skills/later/SKILL.md", skill_md())
        self.commit()

        changes = {change.slug: change for change in collect("main", "pr", repo=self.repo)}
        self.assertEqual(sorted(changes), ["fresh", "kept"])
        self.assertTrue(changes["kept"].existed_on_base)
        self.assertEqual(changes["kept"].deleted_files, ["references/old.md"])
        self.assertEqual((changes["kept"].tools_before, changes["kept"].tools_after), (["query"], ["query", "sql"]))
        self.assertFalse(changes["fresh"].needs_attention)


if __name__ == "__main__":
    unittest.main()
