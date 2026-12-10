"""Tests that the layers above and beside the principles name them the way
claude/README.md's 参照の向き says: by name, not by path, and with names that
exist. Any kebab-case code span must be a principle, a skill, an agent or one
of OTHER_NAMES, so a misspelled name or one left behind by a rename fails.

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
# kebab-case names that are neither principles, skills nor agents: tools, script subcommands, labels.
OTHER_NAMES = {
    "ai-search", "claude-in-chrome", "daily-task-logs", "feedback-triage", "general-purpose", "new-comments",
    "no-figure", "notion-get-users", "notion-search", "pr-review", "query-data-sources", "since-review", "skill-name",
}
LAYERS = ["CLAUDE.md", "README.md", "guides/*.md", "roles/*.md", "agents/*.md", "skills/*/SKILL.md", "skills/*/references/*.md"]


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
                        elif KEBAB.match(span) and span not in known | OTHER_NAMES:
                            problems.append(f"{rel}:{number} names {span}, which is no principle, skill or agent (other names go in OTHER_NAMES)")
    return problems


class PrincipleNamesTest(unittest.TestCase):
    def test_current_tree_passes(self):
        self.assertEqual(name_problems(REPO), [])

    def test_paths_and_unknown_names_are_reported(self):
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "claude", "principles"))
        os.makedirs(os.path.join(root, "claude", "skills", "some-skill", "references"))
        open(os.path.join(root, "claude", "principles", "prove-it-works.md"), "w").close()
        with open(os.path.join(root, "claude", "skills", "some-skill", "references", "x.md"), "w", encoding="utf-8") as f:
            f.write(
                "`prove-it-works`に従う。\n"
                "`~/dotfiles/claude/principles/prove-it-works.md`に従う。\n"
                "`prove-it-work`に従う。\n"
                "`laziness-protocol`は改名で消えた原則。\n"
                "`some-skill`と`new-comments`は原則ではないが、スキルとOTHER_NAMESにあるので見ない。\n"
            )
        self.assertEqual(name_problems(root), [
            "claude/skills/some-skill/references/x.md:2 gives the principle path ~/dotfiles/claude/principles/prove-it-works.md; name it instead",
            "claude/skills/some-skill/references/x.md:3 names prove-it-work, which is no principle, skill or agent (other names go in OTHER_NAMES)",
            "claude/skills/some-skill/references/x.md:4 names laziness-protocol, which is no principle, skill or agent (other names go in OTHER_NAMES)",
        ])


if __name__ == "__main__":
    unittest.main()
