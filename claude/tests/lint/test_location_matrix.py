"""Lint that every hook working out which repository a command acts on is tested
from every place and spelling hook_runner.location_cases makes.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

A hook is a file in claude/hooks with an `if __name__ == "__main__":` block. It
counts when it has the string --show-toplevel or calls a git_ops_state helper
that asks git where a repository is (LOCATORS), as an attribute of any name or
imported by name under any alias. Hooks that run other rev-parse options
themselves, such as --git-common-dir (backup-uncommitted, block-discard-changes),
are left out by decision. A hook's tests are the files test_*.py in
claude/tests/hooks that name it, and one of them must call location_cases or
location_places.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import ast
import glob
import os
import re
import tempfile
import unittest

from .test_skill_lint import REPO

LOCATORS = {"repo_root", "common_dir", "pushes_into_itself"}
USES_MATRIX = re.compile(r"\blocation_(?:cases|places)\(")


def read(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def is_script(tree: ast.Module) -> bool:
    return any(isinstance(n, ast.If) and ast.dump(n.test) == ast.dump(ast.parse('__name__ == "__main__"', mode="eval").body)
               for n in tree.body)


def locates(tree: ast.Module) -> bool:
    helpers = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module == "git_ops_state"
               for a in n.names if a.name in LOCATORS}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and "--show-toplevel" in n.value:
            return True
        if isinstance(n, ast.Call):
            f = n.func
            if isinstance(f, ast.Name) and f.id in helpers:
                return True
            if isinstance(f, ast.Attribute) and f.attr in LOCATORS:
                return True
    return False


def untested_hooks(hooks: str, tests: str) -> list[str]:
    test_texts = [read(p) for p in glob.glob(os.path.join(tests, "test_*.py"))]
    missing = []
    for path in sorted(glob.glob(os.path.join(hooks, "*.py"))):
        tree, name = ast.parse(read(path)), os.path.basename(path)
        if is_script(tree) and locates(tree):
            if not any(name in t and USES_MATRIX.search(t) for t in test_texts):
                missing.append(name)
    return missing


class LocationMatrixLintTest(unittest.TestCase):
    def test_hooks_that_locate_a_repository_are_tested_in_every_place(self):
        self.assertEqual(untested_hooks(os.path.join(REPO, "claude", "hooks"), os.path.join(REPO, "claude", "tests", "hooks")), [])

    def test_a_hook_tested_without_the_matrix_is_found(self):
        main = 'if __name__ == "__main__":\n    pass\n'
        for hook in ['git("rev-parse", "--show-toplevel")\n' + main,
                     "import git_ops_state as state\nstate.repo_root(cwd)\n" + main,
                     "import git_ops_state as gs\ngs.repo_root(cwd)\n" + main,
                     "from git_ops_state import repo_root\nrepo_root(cwd)\n" + main,
                     "state.repo_root(cwd)\nif __name__ == '__main__':\n    pass\n"]:
            with self.subTest(hook=hook), tempfile.TemporaryDirectory() as d:
                for name, text in [("h.py", hook), ("test_h.py", "HOOK = 'h.py'\n")]:
                    with open(os.path.join(d, name), "w") as f:
                        f.write(text)
                self.assertEqual(untested_hooks(d, d), ["h.py"])

