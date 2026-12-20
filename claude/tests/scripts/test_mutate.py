"""Tests for claude/scripts/mutate.py.

Principles: 原則2「作業役自身に評価をさせない」

Each case builds a throwaway repo with a function and its test, runs the
script on mutations of it and reads the exit code and the survivors.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from .test_check_scope import git, write

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "mutate.py")
TEST = f"{sys.executable} -m unittest -q test_lib"


class MutateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(self.repo)
        git(self.repo, "init", "-q", "-b", "main")
        write(self.repo, "lib.py", "def ge(a, b):\n    return a >= b\n")
        write(self.repo, "test_lib.py", "import unittest\nfrom lib import ge\n\n\nclass T(unittest.TestCase):\n"
              "    def test_ge(self):\n        self.assertTrue(ge(2, 1))\n        self.assertFalse(ge(1, 2))\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, mutations, repo=None):
        write(self.tmp, "mutations.json", json.dumps([dict(m, test=m.get("test", TEST)) for m in mutations]))
        r = subprocess.run(
            [sys.executable, SCRIPT, "--repo", repo or self.repo, "--tmp", self.tmp, os.path.join(self.tmp, "mutations.json")],
            capture_output=True, text=True,
        )
        survived = r.stdout.split("survived", 1)[-1].splitlines()[1:]
        return r.returncode, [s.strip() for s in survived], r

    def test_a_survivor_fails_and_is_listed(self):
        code, survived, _ = self.run_script([
            {"file": "lib.py", "before": "a >= b", "after": "a < b"},
            {"file": "lib.py", "before": "a >= b", "after": "a > b"},
        ])
        self.assertEqual((code, survived), (1, [f"2. lib.py: 'a >= b' -> 'a > b' ({TEST})"]))

    def test_all_caught_passes(self):
        code, survived, _ = self.run_script([{"file": "lib.py", "before": "a >= b", "after": "a < b"}])
        self.assertEqual((code, survived), (0, []))

    def test_the_repository_is_left_as_it_was(self):
        # Why: the mutations go to clones; the reviewer's working tree must not change.
        write(self.repo, "lib.py", "def ge(a, b):\n    return a >= b  # uncommitted\n")
        before = [git(self.repo, *args) for args in (("rev-parse", "HEAD"), ("status", "--porcelain"), ("diff",))]
        self.run_script([{"file": "lib.py", "before": "a >= b", "after": "a > b"}])
        after = [git(self.repo, *args) for args in (("rev-parse", "HEAD"), ("status", "--porcelain"), ("diff",))]
        self.assertEqual(before, after)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["mutations.json", "repo"])

    def test_a_branch_checked_out_in_another_worktree_is_cloned(self):
        worktree = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", "-b", "work", worktree)
        write(worktree, "lib.py", "def ge(a, b):\n    return not a < b\n")
        git(worktree, "commit", "-q", "-am", "work")
        code, survived, _ = self.run_script([{"file": "lib.py", "before": "not a < b", "after": "a > b"}], repo=worktree)
        self.assertEqual((code, len(survived)), (1, 1))

    def test_a_failing_baseline_or_a_missing_before_is_an_error(self):
        cases = {
            "baseline": {"file": "lib.py", "before": "a >= b", "after": "a < b", "test": "false"},
            "missing before": {"file": "lib.py", "before": "a == b", "after": "a < b"},
            "ambiguous before": {"file": "lib.py", "before": " b", "after": " 0"},
        }
        for name, mutation in cases.items():
            with self.subTest(name):
                code, _, r = self.run_script([mutation])
                self.assertEqual(code, 2, r.stderr)
