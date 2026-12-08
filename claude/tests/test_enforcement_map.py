"""Tests that claude/rules/enforcement-map.md follows the hooks and tests: every
file its "強制しているもの" column names exists under claude/, and every hook
script and test module appears in that column outside the leak notes.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re
import unittest

from test_skill_lint import REPO

CLAUDE = os.path.join(REPO, "claude")
MAP = os.path.join(CLAUDE, "rules", "enforcement-map.md")
COLUMN = "強制しているもの"
PATH = re.compile(r"[\w./-]+\.(?:py|sh|json|md)")

# Not enforcement on their own: a module the hooks import, and a terminal tab indicator.
NOT_ENFORCING = {"shell_commands.py", "git_ops_state.py", "wezterm-tab-state.sh"}


def enforcing_cells(path: str) -> list[str]:
    """The cells of the column named COLUMN, one per table row."""
    with open(path, encoding="utf-8") as f:
        rows = [line.strip().strip("|").split("|") for line in f if line.lstrip().startswith("|")]
    if not rows:
        return []
    header = [cell.strip() for cell in rows[0]]
    index = header.index(COLUMN)
    return [row[index] for row in rows[2:] if len(row) == len(header)]


def named_paths(cells: list[str]) -> list[str]:
    return [p for cell in cells for code in re.findall(r"`([^`]*)`", cell) for p in PATH.findall(code)]


def enforcing_paths(cells: list[str]) -> list[str]:
    """Paths named before a cell's leak note, which starts at a full-width "("."""
    return named_paths([cell.split("(", 1)[0] for cell in cells])


def expected_paths() -> set[str]:
    hooks = {
        f"hooks/{name}"
        for name in os.listdir(os.path.join(CLAUDE, "hooks"))
        if name.endswith((".py", ".sh")) and name not in NOT_ENFORCING
    }
    tests = {os.path.relpath(p, CLAUDE) for p in glob.glob(os.path.join(CLAUDE, "tests", "test_*.py"))}
    return hooks | tests


class EnforcementMapTest(unittest.TestCase):
    def setUp(self):
        self.cells = enforcing_cells(MAP)
        self.assertTrue(self.cells, f"no table rows read from {MAP}")

    def test_named_files_exist(self):
        missing = [p for p in named_paths(self.cells) if not os.path.isfile(os.path.join(CLAUDE, p))]
        self.assertEqual(missing, [])

    def test_every_hook_and_test_is_listed(self):
        self.assertEqual(expected_paths() - set(enforcing_paths(self.cells)), set())


if __name__ == "__main__":
    unittest.main()
