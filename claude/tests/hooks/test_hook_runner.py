"""Tests for hook_runner.location_cases: it makes every pair of place and
spelling, each place is what its name says, and each spelling names, for git,
the repository the command runs in.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import shlex
import subprocess
import tempfile
import unittest

from .hook_runner import PLACES, SPELLINGS, git, has_branch, location_cases


class LocationCasesTest(unittest.TestCase):
    def test_every_spelling_names_the_repository_from_every_place(self):
        with tempfile.TemporaryDirectory() as base:
            cases = location_cases(base)
            self.assertEqual([(p.name, s) for p, s, _ in cases], [(p, s) for p in PLACES for s in SPELLINGS])
            env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
            for i, (place, spelling, target) in enumerate(cases):
                with self.subTest(place=place.name, spelling=spelling):
                    self.assertTrue(os.path.realpath(place.cwd).startswith(os.path.realpath(base)))
                    r = subprocess.run(f"{place.git} push -q {shlex.quote(target)} HEAD:refs/heads/b{i}", shell=True,
                                       cwd=place.cwd, capture_output=True, text=True, env=env)
                    # In a bare repository .git is a folder inside it, which git does not find.
                    self.assertEqual(has_branch(place.repo, f"b{i}"), (place.name, spelling) != ("bare", ".git"), r.stderr)
            places = {p.name: p for p, _, _ in cases}
            where = {name: p.cwd if name != "-C" else os.path.join(base, "r", "sub") for name, p in places.items()}
            self.assertEqual(git(where["sub"], "rev-parse", "--show-prefix"), "sub/")
            self.assertEqual(git(where["-C"], "rev-parse", "--show-prefix"), "sub/")
            self.assertNotEqual(subprocess.run(["git", "-C", base, "rev-parse"], capture_output=True).returncode, 0)
            self.assertNotEqual(git(where["worktree"], "rev-parse", "--git-dir"), git(where["worktree"], "rev-parse", "--git-common-dir"))
            self.assertEqual(git(where["bare"], "rev-parse", "--is-bare-repository"), "true")
