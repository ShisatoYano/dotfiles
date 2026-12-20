"""Tests for claude/scripts/count_size.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected counts come from the script's docstring: chars by len(), rules as
list items outside fences and frontmatter, files with non-ASCII names kept,
and the same output wherever the script runs from.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import subprocess
import sys
import tempfile
import unittest

from hooks.hook_runner import git

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "count_size.py")

DOC = "# T\n\n- one\n  1. two\n```\n- in a fence\n```\n"
JAPANESE = "---\nname: x\n- in the frontmatter\n---\n* 決まり\n本文\n"
NOTES = """# 失敗メモ
- 2026-12-01 / 古い行(1回目のレビューで不合格) / x / y / z
- 2026-12-20 / 修正(PR 1)で漏れた(1回目のレビューで不合格) / x / y / z
- 2026-12-20 / 修正(PR 1)の修正役が漏れた(再レビューで不合格。直前の行と同じく) / x / y / z
- 2026-12-20 / #12 で落とした(2回目のレビューで不合格。3件目と同じ型) / x / y / z
- 2026-12-21 / 調査で落とした / x / y / z
"""


def run(*args: str, cwd: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, cwd=cwd)


class CountSizeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self._tmp.name, "repo")
        os.makedirs(os.path.join(self.repo, "claude", "tasks"))
        git(self.repo, "init", "-q", "-b", "main")
        for path, text in [("claude/a.md", DOC), ("claude/tasks/検証.md", JAPANESE), ("claude/h.py", "a\nb"), ("top.md", "- x\n")]:
            with open(os.path.join(self.repo, path), "w", encoding="utf-8") as f:
                f.write(text)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        with open(os.path.join(self.repo, "claude", "a.md"), "a", encoding="utf-8") as f:
            f.write("- three\n")
        with open(os.path.join(self.repo, "claude", "h.py"), "w", encoding="utf-8") as f:
            f.write("a\nc\nd\n")
        git(self.repo, "commit", "-q", "-am", "head")

    def tearDown(self):
        self._tmp.cleanup()

    def test_counts_every_document_including_a_japanese_name(self):
        r = run("main~1", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("doc\t46\t6\t1\tclaude/tasks/検証.md", r.stdout.splitlines())
        self.assertIn(f"total doc: files=2 chars={len(DOC) + len(JAPANESE)} lines=13 rules=3", r.stdout)
        self.assertIn("total code: files=1 chars=3 lines=2 rules=0", r.stdout)

    def test_two_refs_add_the_change_and_the_added_lines(self):
        r = run("main~1", "main", cwd=self.repo)
        self.assertIn("doc\t49\t8\t3\t8\t1\t1\t0\tclaude/a.md", r.stdout.splitlines())
        self.assertIn("code\t6\t3\t0\t3\t0\t2\t1\tclaude/h.py", r.stdout.splitlines())
        self.assertIn("total doc: files=2 chars=95 lines=14 rules=4 Δchars=8 Δrules=1 added=1 deleted=0", r.stdout)

    def test_same_result_from_any_directory(self):
        other = os.path.join(self._tmp.name, "other")
        git(self.repo, "worktree", "add", "-q", "--detach", other, "main")
        expected = run("main~1", "main", cwd=self.repo).stdout
        for why, cwd, args in [
            ("a subdirectory", os.path.join(self.repo, "claude", "tasks"), ()),
            ("another worktree", other, ()),
            ("outside, with --repo", self._tmp.name, ("--repo", other)),
        ]:
            with self.subTest(why):
                self.assertEqual(run(*args, "main~1", "main", cwd=cwd).stdout, expected)
        self.assertIn("top.md", run("--path", ".", "main", cwd=os.path.join(self.repo, "claude")).stdout)

    def test_notes_give_failures_per_pr_and_recurrences(self):
        path = os.path.join(self._tmp.name, "notes.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(NOTES)
        out = run("--notes", path, "--since", "2026-12-20", cwd=self._tmp.name).stdout.splitlines()
        self.assertIn("  2026-12-20 PR1\t2", out)
        self.assertIn("  2026-12-20 #12\t1", out)
        self.assertIn("failures=3 prs=2 per_pr=1.50", out)
        self.assertIn("entries=4 recurrences=2", out)


if __name__ == "__main__":
    unittest.main()
