"""Tests that the layers above and beside the principles name them the way
claude/README.md's 参照の向き says: by name, not by path, and with names that
exist. A name one or two letters off a principle is taken for a typo.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re
import tempfile
import unittest

from test_skill_lint import REPO

CODE_SPAN = re.compile(r"`([^`]+)`")
KEBAB = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)+$")
PRINCIPLE_PATH = re.compile(r"principles/[a-z0-9-]+\.md")
LAYERS = ["CLAUDE.md", "README.md", "guides/*.md", "roles/*.md", "agents/*.md", "skills/*/SKILL.md", "skills/*/references/*.md"]


def distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def name_problems(repo: str) -> list[str]:
    claude = os.path.join(repo, "claude")
    principles = {os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(claude, "principles", "*.md"))}
    known = principles | {os.path.basename(d) for d in glob.glob(os.path.join(claude, "skills", "*"))}
    known |= {os.path.splitext(os.path.basename(a))[0] for a in glob.glob(os.path.join(claude, "agents", "*.md"))}
    problems = []
    for pattern in LAYERS:
        for path in sorted(glob.glob(os.path.join(claude, pattern))):
            rel = os.path.relpath(path, repo)
            with open(path, encoding="utf-8") as f:
                for number, line in enumerate(f, 1):
                    for span in CODE_SPAN.findall(line):
                        if PRINCIPLE_PATH.search(span):
                            problems.append(f"{rel}:{number} gives the principle path {span}; name it instead")
                        elif KEBAB.match(span) and span not in known and any(distance(span, p) <= 2 for p in principles):
                            problems.append(f"{rel}:{number} names {span}, which is not a principle")
    return problems


class PrincipleNamesTest(unittest.TestCase):
    def test_current_tree_passes(self):
        self.assertEqual(name_problems(REPO), [])

    def test_paths_and_misspelled_names_are_reported(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "claude", "principles"))
        os.makedirs(os.path.join(root, "claude", "skills", "some-skill", "references"))
        open(os.path.join(root, "claude", "principles", "prove-it-works.md"), "w").close()
        with open(os.path.join(root, "claude", "skills", "some-skill", "references", "x.md"), "w", encoding="utf-8") as f:
            f.write(
                "`prove-it-works`に従う。\n"
                "`~/dotfiles/claude/principles/prove-it-works.md`に従う。\n"
                "`prove-it-work`に従う。\n"
                "`some-skill`と`new-comments`は原則ではないが、原則名に近くないので見ない。\n"
            )
        self.assertEqual(name_problems(root), [
            "claude/skills/some-skill/references/x.md:2 gives the principle path ~/dotfiles/claude/principles/prove-it-works.md; name it instead",
            "claude/skills/some-skill/references/x.md:3 names prove-it-work, which is not a principle",
        ])


if __name__ == "__main__":
    unittest.main()
