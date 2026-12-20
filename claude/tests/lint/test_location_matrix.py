"""Lint that every hook working out which repository a command acts on is tested
from every place and spelling hook_runner.location_cases makes.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

A spelling or a place left out of a hook's tests went unnoticed until review
(a push by .git, or from a subfolder). A hook counts when it asks git where a
repository is: rev-parse --show-toplevel, or the git_ops_state helpers that do
(repo_root, common_dir, pushes_into_itself). A hook is a file in claude/hooks
run as a script; its tests are the files in claude/tests/hooks that name it,
and one of them must call location_cases or location_places.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re
import tempfile
import unittest

from .test_skill_lint import REPO

LOCATES = re.compile(r"--show-toplevel|\bstate\.(?:repo_root|common_dir|pushes_into_itself)\(")
USES_MATRIX = re.compile(r"\blocation_(?:cases|places)\(")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def untested_hooks(hooks: str, tests: str) -> list[str]:
    test_texts = [read(p) for p in glob.glob(os.path.join(tests, "test_*.py"))]
    missing = []
    for path in sorted(glob.glob(os.path.join(hooks, "*.py"))):
        text, name = read(path), os.path.basename(path)
        if '__name__ == "__main__"' in text and LOCATES.search(text):
            if not any(name in t and USES_MATRIX.search(t) for t in test_texts):
                missing.append(name)
    return missing


class LocationMatrixLintTest(unittest.TestCase):
    def test_hooks_that_locate_a_repository_are_tested_in_every_place(self):
        self.assertEqual(untested_hooks(os.path.join(REPO, "claude", "hooks"), os.path.join(REPO, "claude", "tests", "hooks")), [])

    def test_a_hook_tested_without_the_matrix_is_found(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in [("h.py", 'state.repo_root(cwd)\nif __name__ == "__main__":\n'), ("test_h.py", "HOOK = 'h.py'\n")]:
                with open(os.path.join(d, name), "w") as f:
                    f.write(text)
            self.assertEqual(untested_hooks(d, d), ["h.py"])

